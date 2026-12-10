"""
access.py — who may use the console
====================================

THE APP NEVER ASKS FOR A LOGIN. The console in TVV Man's own window is
used by whoever is sitting at the machine, exactly as before.

Signing in exists for one case only: the console opened in a WEB BROWSER,
which is what makes it possible to manage channels from somewhere else.
That is switched off until "Allow signing in from a web browser" is turned
on in Settings. Until then the console is for this machine only: requests
that came through a tunnel or proxy, that name the console by anything
but localhost or an address, or that come from another device without
the app's token (below), are refused.

HOW THE TWO ARE TOLD APART
  Not by address. A request that arrives through a tunnel on this machine
  also comes from 127.0.0.1, so "local" proves nothing. Instead, each time
  TVV Man starts it makes a random token and keeps it in its data folder
  (.app-token). The app opens its window with a one-time ticket that the
  console swaps for the token (a browser's command line is visible to
  every user of the machine); the browser keeps the token as a cookie.
  A request that carries the token is the app.
  Anything else is a web browser, and must sign in.

ACCOUNTS (users.json in the data folder; passwords are stored hashed)
  admin       every channel, application settings, the tunnel, accounts
  otherwise   only the channels listed for the account, through the forms.
              Not the text editors (a channel's settings file can send its
              video anywhere, and a custom page layout is script served to
              viewers), not application settings, the tunnel, Quit or
              accounts. Media folders only inside the folders an admin has
              allowed. Creating channels only if the account says so.
  Accounts are made in the app (Settings), or by an administrator who has
  signed in. There is no "create the first admin" page for a stranger to
  find first: with no accounts, nobody can sign in from the web.

ALSO
  - Anything that changes something must come from the console's own page
    (the Origin and Sec-Fetch-Site headers are checked), sign-in or not, so
    another site open in a browser can't act on the console.
  - Five wrong passwords lock that name from that address for a minute.
  - Through the tunnel (HTTPS), cookies are marked Secure.

Reaching the console from outside needs HTTPS, which TVV Man does not do
itself: point a second hostname of the tunnel at the console port. Without
that, the console is still only on this machine.
"""

import ipaddress
import json
import os
import secrets
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from flask import abort, g, jsonify, redirect, request, session
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash, generate_password_hash

import app_settings
from paths import DATA_DIR

USERS_PATH = DATA_DIR / "users.json"
SECRET_PATH = DATA_DIR / ".console-secret"
APP_TOKEN_PATH = DATA_DIR / ".app-token"
APP_COOKIE = "tvv_app"
WINDOW_TICKET_PATH = DATA_DIR / ".window-ticket"
TICKET_SECONDS = 60
APP_HEADER = "X-TVV-App"

MAX_FAILURES, LOCK_SECONDS = 5, 60
MAX_ADDRESS_FAILURES = 20   # wrong passwords per minute from one address, whatever the names

# A password check is slow on purpose (scrypt). At most this many run at once,
# so a flood of sign-in attempts can't take every thread or starve FFmpeg.
_hashing = threading.BoundedSemaphore(2)
_in_line = threading.BoundedSemaphore(4)   # checking + waiting; the rest are turned away at once,
                                           # so sign-ins never hold more than 4 of the 8 threads
HASH_WAIT = 10              # seconds a sign-in waits for a turn before "busy"
_dummy_hash = None
_failures = {}                      # (address, name) -> [count, time of the last one]

THE_APP = {"app": True, "name": "", "admin": True, "channels": [], "may_create": True,
           "may_fillers": True, "may_watermark": True}

# What an account that is not an admin can be allowed, one tick box each.
PERMISSIONS = ("may_create", "may_fillers", "may_watermark")

# What an account that is not an admin may never do, whatever channel it is
# for: (method or None for any, the end of the path after /api/channels/<name>/).
_ADMIN_ONLY_ON_A_CHANNEL = ((None, "config/env"), (("PUT",), "config/schedule"),
                            (None, "page/layout"), (None, "rebuild"))


# =============================================================================
# SMALL FILES
# =============================================================================

def _private(path: Path, text: str):
    # Made this-user-only from the start, so it is never readable by others
    # even for a moment (no effect on Windows, where the profile folder already is).
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    try:
        os.chmod(path, 0o600)       # a file made before this rule
    except OSError:
        pass


def secret_key() -> str:
    """Signs the sign-in cookie. Made once and kept, so sign-ins survive a restart."""
    try:
        key = SECRET_PATH.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    _private(SECRET_PATH, key)
    return key


def new_app_token() -> str:
    """Make this run's app token. Called once, when the console starts."""
    token = secrets.token_urlsafe(32)
    _private(APP_TOKEN_PATH, token)
    return token


def new_window_ticket() -> str:
    """
    What the app's window opens with instead of the token. A browser's
    command line can be read by every user of the machine (ps), so it
    carries this: good once, for TICKET_SECONDS, then swapped for the
    token as a cookie. Spent by overwriting, not deleting (Windows).
    """
    ticket = secrets.token_urlsafe(32)
    _private(WINDOW_TICKET_PATH, f"{ticket} {time.time():.0f}")
    return ticket


def _take_window_ticket(offered: str) -> bool:
    try:
        ticket, _, made = WINDOW_TICKET_PATH.read_text(encoding="utf-8").strip().partition(" ")
    except OSError:
        return False
    if not ticket or not _same(offered, ticket):
        return False
    _private(WINDOW_TICKET_PATH, "")
    try:
        return time.time() - float(made) < TICKET_SECONDS
    except ValueError:
        return False


def _same(offered: str, secret: str) -> bool:
    """Compare in constant time. As bytes: compare_digest fails on text with accents, and anyone can send some."""
    return secrets.compare_digest(offered.encode("utf-8", "replace"), secret.encode("utf-8"))


def app_token() -> str:
    """This run's app token ('' if none yet)."""
    try:
        return APP_TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# =============================================================================
# ACCOUNTS
# =============================================================================

def load_users() -> dict:
    """{name: {"hash", "admin", "channels": [...], "may_create"}}"""
    try:
        users = json.loads(USERS_PATH.read_text(encoding="utf-8"))
        return users if isinstance(users, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_users(users: dict):
    _private(USERS_PATH, json.dumps(users, indent=2))


def public(name: str, user: dict) -> dict:
    """An account without its password hash."""
    return {"name": name, "admin": bool(user.get("admin")), "channels": list(user.get("channels") or []),
            **{permission: bool(user.get("admin") or user.get(permission)) for permission in PERMISSIONS}}


def _password_problem(password) -> str:
    """What is wrong with a new password, in words, or ""."""
    if not isinstance(password, str) or not _typeable(password):
        return "A password is text; that one has something in it that isn't."
    if len(password) < 10:
        return "A password needs at least 10 characters."
    return ""


def _typeable(text: str) -> bool:
    """Can it be stored as UTF-8? JSON can carry half-characters that can't."""
    try:
        text.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def save_user(name: str, password: str = None, admin: bool = False, channels: list = None,
              may_create: bool = False, may_fillers: bool = False, may_watermark: bool = False) -> str:
    """Add or change an account. Returns a problem in words, or "" when done."""
    name = str(name or "").strip()
    if not (2 <= len(name) <= 40) or not all(c.isalnum() or c in "-_." for c in name):
        return "A name is 2 to 40 letters, numbers, dots, dashes or underscores."
    users = load_users()
    existing = next((n for n in users if n.lower() == name.lower()), None)
    if existing is None and not password:
        return "A new account needs a password."
    if password is not None and password != "" and _password_problem(password):
        return _password_problem(password)
    user = users.pop(existing, {}) if existing else {}
    if password:
        user["hash"] = generate_password_hash(password)
        user["epoch"] = user.get("epoch", 0) + 1          # signs the account out everywhere
    user.update(admin=bool(admin), channels=sorted({str(c) for c in channels or []}), may_create=bool(may_create),
                may_fillers=bool(may_fillers), may_watermark=bool(may_watermark))
    users[name] = user
    _save_users(users)
    return ""


def change_password(name: str, current: str, new: str):
    """
    An account changing its own password. Returns (problem in words or "",
    the account's new epoch). Every other sign-in of the account stops
    working; the caller keeps this one going by taking the new epoch.
    """
    users = load_users()
    user = users.get(name)
    if not user or not _password_matches(user.get("hash", ""), current or ""):
        return "The current password isn't right.", None
    if _password_problem(new or ""):
        return _password_problem(new or ""), None
    if new == current:
        return "The new password is the same as the current one.", None
    user["hash"] = generate_password_hash(new)
    user["epoch"] = user.get("epoch", 0) + 1
    _save_users(users)
    return "", user["epoch"]


def delete_user(name: str):
    users = load_users()
    users.pop(next((n for n in users if n.lower() == str(name).lower()), None), None)
    _save_users(users)


def add_channel_to(name: str, channel: str):
    """A channel an account created becomes one it can manage."""
    users = load_users()
    if name in users and channel not in (users[name].get("channels") or []):
        users[name]["channels"] = sorted(set(users[name].get("channels") or []) | {channel})
        _save_users(users)


# =============================================================================
# WHO IS ASKING
# =============================================================================

def enabled() -> bool:
    return bool(app_settings.load_file().get("web_console"))


def _address() -> str:
    # Through a Cloudflare tunnel the caller's own address is in this header.
    # Only the tunnel, which runs on this machine, is believed: anyone else
    # could send the header with a new address each time and never be locked out.
    here = request.remote_addr or ""
    if here in ("127.0.0.1", "::1"):
        return request.headers.get("CF-Connecting-IP") or here
    return here


# Headers a tunnel or proxy adds on its way here; a browser never sends them itself.
_PROXY_HEADERS = ("CF-Connecting-IP", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "Forwarded")


def _proxied() -> bool:
    return any(header in request.headers for header in _PROXY_HEADERS)


_failures_lock = threading.Lock()


def _attempt(key, limit: int) -> bool:
    """
    Count a password attempt before it is checked, or say no if the limit
    is reached. Counting first, in one locked step, means attempts sent all
    at once can't each read the same count and slip past it. A right
    password takes its attempt back (_forgive). Entries whose minute is over
    are dropped once there are many, so a stranger trying name after name
    can't grow this without end.
    """
    with _failures_lock:
        now = time.time()
        if len(_failures) > 1000:
            for old in [k for k, (_, when) in list(_failures.items()) if now - when >= LOCK_SECONDS]:
                del _failures[old]
        count, last = _failures.get(key, (0, 0))
        if now - last >= LOCK_SECONDS:
            count = 0
        if count >= limit:
            return False
        _failures[key] = (count + 1, now)
        return True


def _forgive(key):
    """Take back one attempt that turned out to be right (or not a password at all)."""
    with _failures_lock:
        count, last = _failures.get(key, (0, 0))
        if count <= 1:
            _failures.pop(key, None)
        else:
            _failures[key] = (count - 1, last)


def _password_matches(stored: str, password: str) -> bool:
    """
    check_password_hash, one or two at a time. A name with no account is
    checked against a dummy hash made once, so it takes as long as a real
    one: neither the time nor the load says which names exist.
    """
    global _dummy_hash
    if not _in_line.acquire(blocking=False):
        raise _Busy()
    if not _hashing.acquire(timeout=HASH_WAIT):
        _in_line.release()
        raise _Busy()
    try:
        if not stored or not _typeable(password):
            password = password if _typeable(password) else ""
            if _dummy_hash is None:
                _dummy_hash = generate_password_hash(secrets.token_hex(16))
            check_password_hash(_dummy_hash, password)
            return False
        return check_password_hash(stored, password)
    finally:
        _hashing.release()
        _in_line.release()


class _Busy(Exception):
    """Too many password checks waiting; the caller says to try again."""


def json_object() -> dict:
    """The request's JSON body if it is an object ({...}), else {}: a list or a number is no form."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _from_this_machine() -> bool:
    try:
        return ipaddress.ip_address(request.remote_addr or "").is_loopback
    except ValueError:
        return False


def _through_https() -> bool:
    return (request.headers.get("X-Forwarded-Proto", "").lower() == "https"
            or '"https"' in request.headers.get("CF-Visitor", ""))


class _Sessions(SecureCookieSessionInterface):
    """Reached over HTTPS through the tunnel, the sign-in cookie only ever goes back over HTTPS."""
    def get_cookie_secure(self, app):
        return _through_https() or super().get_cookie_secure(app)


def _from_another_site() -> bool:
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).netloc != request.host:
        return True
    return request.headers.get("Sec-Fetch-Site") == "cross-site"


def _local_name(host: str) -> bool:
    """
    localhost or an address. Any other name could be a site whose name was
    pointed at this machine after its page loaded (DNS rebinding), which
    would let that page read the console as if it were its own.
    """
    name = urlparse("//" + host).hostname or ""
    if name == "localhost":
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def who() -> dict:
    """The app, an account, or None. Set on every request by the gate below."""
    return getattr(g, "who", None) or THE_APP


def _identify():
    token = app_token()
    offered = request.cookies.get(APP_COOKIE) or request.headers.get(APP_HEADER) or ""
    if token and _same(offered, token):
        return THE_APP
    name = session.get("user")
    user = load_users().get(name) if name else None
    # "epoch" goes up when the account signs out or its password changes,
    # which is what makes every older sign-in cookie stop working.
    if not user or session.get("epoch") != user.get("epoch", 0):
        return None
    return dict(public(name, user), app=False)


def limited() -> bool:
    """Is this request from an account that is not an admin?"""
    return not who()["admin"]


def may(permission: str) -> bool:
    """Has the asker been allowed this ("may_fillers", "may_watermark", ...)? Admins and the app: always."""
    return bool(who()["admin"] or who().get(permission))


def can_see(channel: str) -> bool:
    return who()["admin"] or channel in who()["channels"]


def media_allowed(path) -> bool:
    """May the asker point a channel at this folder? (Admins: anywhere.)"""
    if not limited():
        return True
    try:
        path = Path(path).expanduser().resolve()
    except (OSError, ValueError):
        return False
    for root in app_settings.load_file().get("media_roots") or []:
        root = Path(root).expanduser().resolve()
        if path == root or root in path.parents:
            return True
    return False


def media_roots() -> list:
    return [str(Path(root).expanduser()) for root in app_settings.load_file().get("media_roots") or []]


# =============================================================================
# THE GATE, AND THE SIGN-IN ROUTES
# =============================================================================

def install(app, login_page: str):
    """Put the gate in front of every console route and add the sign-in routes."""
    app.secret_key = secret_key()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_NAME="tvv_session", PERMANENT_SESSION_LIFETIME=timedelta(days=14))
    app.session_interface = _Sessions()

    def refuse(message: str, code: int = 403):
        return jsonify({"ok": False, "error": message}), code

    @app.after_request
    def not_in_a_frame(response):
        # Another site could show the console in a frame, invisibly, and
        # steer clicks onto Quit or Delete (with sign-in off, nothing stops
        # a framed console). The viewer port is a different server: its
        # pages stay embeddable.
        response.headers["X-Frame-Options"] = "DENY"
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        # Nothing the console says may be kept by a cache on the way (a
        # Cloudflare "cache everything" rule would hand one person's answers
        # to the next), and over HTTPS the browser is told to stay on it.
        response.headers["Cache-Control"] = "no-store"
        if _through_https():
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.before_request
    def gate():
        # Through the tunnel over plain http: a password or cookie could be
        # read on the way. Cloudflare says which the visitor used (CF-Visitor);
        # send them to https before anything else happens.
        if _from_this_machine() and '"http"' in request.headers.get("CF-Visitor", ""):
            return redirect(request.url.replace("http://", "https://", 1), 308)
        # The app's window arrives with its token in the address once; keep
        # it as a cookie and tidy the address.
        if request.path == "/" and request.args.get("app"):
            token, offered = app_token(), request.args["app"]
            response = redirect("/")
            # The token itself (the address printed in a terminal) or the window's one-time ticket.
            if token and (_same(offered, token) or _take_window_ticket(offered)):
                response.set_cookie(APP_COOKIE, token, httponly=True, samesite="Strict", secure=_through_https())
            return response

        # Always, sign-in or not: a page on another site can make a browser
        # send requests here, so anything that changes something must come
        # from the console's own page.
        if request.method not in ("GET", "HEAD", "OPTIONS") and _from_another_site():
            return refuse("That request did not come from the console's own page.")

        if not enabled():
            # No web sign-in means the console is for this machine only.
            if _proxied():
                return refuse("The console was reached through a tunnel or proxy. Turn on "
                              "\"Allow signing in from a web browser\" in the app's Settings first.")
            if not _local_name(request.host):
                return refuse("The console answers to its address (such as 127.0.0.1), not to a name.")
            if not _from_this_machine() and _identify() is not THE_APP:
                # Opened to the network (CONSOLE_HOST): another device is
                # nobody in particular, and the console can run programs
                # here (a channel's settings reach the broadcaster).
                return refuse("The console was reached from another device. Turn on \"Allow signing in from "
                              "a web browser\" in the app's Settings, then sign in.")
            g.who = THE_APP             # everything is as it always was
            return None
        g.who = _identify()
        path = request.path

        if g.who is None:
            # Uploads may be large, but not from someone nobody has let in:
            # a stranger's request is read into memory before it is refused.
            try:
                request.max_content_length = 64 * 1024
            except AttributeError:      # Flask before 3.1 has no per-request limit
                pass
            if path in ("/login", "/api/login", "/api/session"):
                return None
            return refuse("Sign in first.", 401) if path.startswith("/api/") else redirect("/login")

        if g.who["admin"]:
            return None

        # ---- an account limited to its own channels ----
        if path in ("/", "/login", "/api/info", "/api/session", "/api/login", "/api/logout", "/api/browse", "/api/media",
                    "/api/font/default", "/api/password"):
            return None                 # (browse and media check the folder themselves)
        if path == "/api/channels":
            if request.method == "GET" or g.who["may_create"]:
                return None
            return refuse("This account can't create channels.")
        channel = (request.view_args or {}).get("name")
        if path.startswith("/api/channels/") and channel:
            if channel not in g.who["channels"]:
                return refuse("This account doesn't manage that channel.")
            rest = path.split(f"/api/channels/{channel}/", 1)[-1]
            for methods, ending in _ADMIN_ONLY_ON_A_CHANNEL:
                if rest == ending and (methods is None or request.method in methods):
                    return refuse("Only an administrator can do that.")
            return None
        return refuse("Only an administrator can do that.")

    @app.route("/login")
    def login_form():
        if not enabled() or _identify():
            return redirect("/")
        return login_page

    @app.route("/api/session")
    def session_info():
        me = _identify() if enabled() else THE_APP
        if me is None:
            return jsonify({"ok": True, "signed_in": False})
        return jsonify({"ok": True, "signed_in": True, "app": me["app"], "name": me["name"], "admin": me["admin"],
                        "channels": me["channels"], **{p: bool(me.get(p)) for p in PERMISSIONS}, "web_console": enabled(),
                        "media_roots": media_roots() if not me["admin"] else []})

    @app.route("/api/login", methods=["POST"])
    def login():
        if not enabled():
            return refuse("Signing in from a web browser is switched off.")
        data = json_object()
        name, password = str(data.get("name") or "").strip(), str(data.get("password") or "")
        key = (_address(), name.lower()[:40])     # no account name is longer
        everyone = (_address(), None)             # the same address, any name
        if not (_attempt(everyone, MAX_ADDRESS_FAILURES) and _attempt(key, MAX_FAILURES)):
            return refuse("Too many wrong passwords. Wait a minute and try again.", 429)
        users = load_users()
        found = next((n for n in users if n.lower() == name.lower()), None)
        try:
            right = _password_matches(users[found].get("hash", "") if found else "", password)
        except _Busy:
            _forgive(key)
            _forgive(everyone)
            return refuse("The console is busy. Try again in a moment.", 503)
        if not (right and found):
            return refuse("That name and password don't match an account.", 401)
        _failures.pop(key, None)
        _forgive(everyone)
        session.clear()
        session["user"], session["epoch"] = found, users[found].get("epoch", 0)
        session.permanent = True
        return jsonify({"ok": True})

    @app.route("/api/logout", methods=["POST"])
    def logout():
        users = load_users()
        if session.get("user") in users:                  # everywhere, not just in this browser
            users[session["user"]]["epoch"] = users[session["user"]].get("epoch", 0) + 1
            _save_users(users)
        session.clear()
        return jsonify({"ok": True})

    @app.route("/api/password", methods=["POST"])
    def own_password():
        """Whoever is signed in changes their own password (needs the current one)."""
        me = who()
        if me["app"]:
            return refuse("The app has no account of its own. Change an account's password in Settings.", 400)
        data = json_object()
        key = (_address(), me["name"].lower())
        if not _attempt(key, MAX_FAILURES):
            return refuse("Too many wrong passwords. Wait a minute and try again.", 429)
        try:
            problem, epoch = change_password(me["name"], str(data.get("current") or ""), str(data.get("new") or ""))
        except _Busy:
            _forgive(key)
            return refuse("The console is busy. Try again in a moment.", 503)
        if problem:
            if not problem.startswith("The current password"):
                _forgive(key)             # a too-short new password is no guess
            return refuse(problem, 400)
        _failures.pop(key, None)
        session["epoch"] = epoch          # this sign-in carries on; every other one of the account is ended
        return jsonify({"ok": True})

    # ---- accounts: the app, or an admin ----

    @app.route("/api/users", methods=["GET"])
    def list_users():
        return jsonify({"ok": True, "users": [public(n, u) for n, u in sorted(load_users().items())]})

    @app.route("/api/users", methods=["POST"])
    def put_user():
        data = json_object()
        problem = save_user(data.get("name"), data.get("password") or None, bool(data.get("admin")),
                            data.get("channels") if isinstance(data.get("channels"), list) else [],
                            bool(data.get("may_create")), bool(data.get("may_fillers")), bool(data.get("may_watermark")))
        if problem:
            return refuse(problem, 400)
        return jsonify({"ok": True})

    @app.route("/api/users/<name>", methods=["DELETE"])
    def remove_user(name):
        if not who()["app"] and name.lower() == who()["name"].lower():
            return refuse("You can't remove the account you are signed in with.", 400)
        delete_user(name)
        return jsonify({"ok": True})


LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>TVV-Man — sign in</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0d1117; color: #e6edf3;
         font: 15px/1.5 system-ui, sans-serif; }
  form { width: min(340px, 90vw); padding: 28px; border: 1px solid #30363d; border-radius: 8px; background: #161b22; }
  h1 { font-size: 20px; margin: 0 0 18px; }
  label { display: block; font-size: 12px; color: #8b949e; margin: 12px 0 4px; }
  input { width: 100%; box-sizing: border-box; padding: 9px 10px; border: 1px solid #30363d; border-radius: 5px;
          background: #0d1117; color: inherit; font: inherit; }
  button { margin-top: 18px; width: 100%; padding: 10px; border: 1px solid #2ea043; border-radius: 5px;
           background: none; color: #3fb950; font: inherit; cursor: pointer; }
  #problem { color: #f85149; font-size: 13px; min-height: 20px; margin-top: 12px; }
</style></head><body>
<form id="form">
  <h1>TVV-Man</h1>
  <label for="name">Name</label><input id="name" autocomplete="username" autofocus>
  <label for="password">Password</label><input id="password" type="password" autocomplete="current-password">
  <button>Sign in</button>
  <div id="problem"></div>
</form>
<script>
document.getElementById('form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const problem = document.getElementById('problem');
  problem.textContent = '';
  try {
    const response = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: document.getElementById('name').value, password: document.getElementById('password').value }) });
    const result = await response.json();
    if (result.ok) { location.href = '/'; return; }
    problem.textContent = result.error || 'Could not sign in.';
  } catch { problem.textContent = 'The console is not answering.'; }
});
</script></body></html>
"""
