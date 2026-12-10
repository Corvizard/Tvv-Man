"""
tvvman.py — TVV Man, as one application
========================================

Run this to use TVV Man. It starts the console and opens it in its own
window. That window is the whole application: channels, preview, schedules,
settings, logs.

    python tvvman.py

HOW IT BEHAVES:
  - TVV Man puts an icon in the system tray. Its menu shows what is
    broadcasting and offers "Open TVV Man" and "Quit TVV Man".
  - Closing the window does not stop anything — TVV Man keeps running in
    the tray. (A broadcast shouldn't die because a window was closed.)
  - Quit — from the tray menu or the button in the window — stops every
    channel and exits.
  - If the tray icon can't be shown (see below), closing the window exits
    when nothing is broadcasting and otherwise leaves channels running;
    run TVV Man again to get the window back.
  - Running TVV Man when it is already running just opens another window
    onto the one that's running — it never starts a second copy.

THE WINDOW:
  The console is a web page, so the window is a browser showing only that
  page, with no tabs or address bar ("app mode"). Any Chromium-family
  browser already on the machine can do this — Chrome, Chromium, Brave,
  Edge — which avoids shipping a browser engine of our own, and guarantees
  the video codecs the preview needs are present. It gets its own profile
  folder (.tvvman-window/) so it is separate from your everyday browsing.
  If none is installed, the console opens as a tab in the default browser.

THE TRAY ICON:
  Needs the "pystray" and "pillow" packages (in requirements.txt). On Linux
  it also needs the desktop's own Python bindings (python-gobject and an
  AppIndicator library), which most desktop installs already have. Without
  them TVV Man still works, just without the icon.

OPTIONS:
  --no-window        Start without opening a window (for a server / headless box).
  --install-shortcut Add TVV Man to the desktop's application menu (Linux).

ENVIRONMENT:
  Same as console.py (CONSOLE_PORT, VIEWER_PORT, ...), plus:
  TVVMAN_BROWSER     Path to the browser to use for the window.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))
from paths import APP_DIR, DATA_DIR, FROZEN

# ---------------------------------------------------------------------------
# Packaged builds only: "tvvman --engine" IS a channel's broadcaster.
# ---------------------------------------------------------------------------
# A packaged build contains no separate Python to run engine/main.py with,
# so the supervisor starts this same program again with --engine (see
# paths.engine_command). That has to be handled here, before anything else:
# the process is a broadcaster, not the application.
if len(sys.argv) > 1 and sys.argv[1] == "--engine":
    import runpy
    # A windowless build can start with no stdout/stderr/stdin objects even
    # though the supervisor handed this process a log file and a command
    # pipe. Reattach them, or the channel would have no log and no controls.
    if sys.stdout is None or sys.stderr is None:
        _log_path = os.getenv("TVV_LOG_PATH")
        _out = open(_log_path, "a", buffering=1, encoding="utf-8", errors="replace") if _log_path else open(os.devnull, "w")
        sys.stdout = sys.stdout or _out
        sys.stderr = sys.stderr or _out
    if sys.stdin is None:
        try:
            sys.stdin = open(0, closefd=False)      # the pipe is still there as handle 0
        except OSError:
            pass
    sys.argv = [str(APP_DIR / "engine" / "main.py")]
    sys.path.insert(0, str(APP_DIR / "engine"))     # the engine's modules import each other by name
    runpy.run_path(sys.argv[0], run_name="__main__")
    sys.exit(0)

# A windowed build (no console) has no screen to print to: Python sets
# stdout and stderr to None there, and anything that writes to them fails.
# Send both to a log file next to your data instead, so messages are kept.
if sys.stdout is None or sys.stderr is None:
    _log = open(DATA_DIR / "tvvman.log", "a", buffering=1, encoding="utf-8", errors="replace")
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log

# Where your channels and settings live. The same folder as the code when
# running from source; "TVV Man" in your home folder in a packaged build.
ROOT = DATA_DIR

import app_settings
PORT = app_settings.load()["console_port"]
URL  = f"http://127.0.0.1:{PORT}/"

# Chromium-family browsers, most likely first. Names for PATH lookup, then
# the usual install locations on Windows, where they are rarely on PATH.
BROWSER_NAMES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
                 "brave", "brave-browser", "microsoft-edge", "microsoft-edge-stable", "msedge", "chrome")
WINDOWS_PATHS = (
    r"Microsoft\Edge\Application\msedge.exe",
    r"Google\Chrome\Application\chrome.exe",
    r"BraveSoftware\Brave-Browser\Application\brave.exe",
)


def find_browser() -> str:
    """Path to a browser that supports app-mode windows, or ''."""
    chosen = os.getenv("TVVMAN_BROWSER")
    if chosen:
        return chosen
    for name in BROWSER_NAMES:
        path = shutil.which(name)
        if path:
            return path
    for base in (os.getenv("PROGRAMFILES"), os.getenv("PROGRAMFILES(X86)"), os.getenv("LOCALAPPDATA")):
        for relative in WINDOWS_PATHS:
            candidate = Path(base or "") / relative
            if base and candidate.exists():
                return str(candidate)
    return ""


def app_token() -> str:
    """
    What marks a request as coming from the app and not from a web browser
    (see access.py). The running console writes it to the data folder.
    """
    try:
        return (ROOT / ".app-token").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def window_url() -> str:
    """
    The console's address for the app's own window: it never asks for a
    login. It carries a one-time ticket, not the token: a browser's command
    line is visible to every user of this machine (see access.py).
    """
    import access
    return f"{URL}?app={access.new_window_ticket()}" if app_token() else URL


def api(path: str, timeout: float = 2):
    """GET a console endpoint; None if the console isn't answering."""
    try:
        request = urllib.request.Request(URL.rstrip("/") + path, headers={"X-TVV-App": app_token()})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as refusal:
        # It answered, if only to refuse. TVV Man refuses in JSON; another
        # program on the port (Prometheus also uses 9090) does not, and must
        # not be taken for a copy of TVV Man that is already running.
        try:
            return {} if isinstance(json.load(refusal), dict) else None
        except ValueError:
            return None
        finally:
            refusal.close()
    except Exception:
        return None


def already_running() -> bool:
    return api("/api/info", timeout=1) is not None


def live_channels() -> list:
    return [ch["name"] for ch in (api("/api/channels") or [])
            if ch.get("broadcaster_status", {}).get("status") == "running"]


_windows = []   # browser processes we started, so Quit can close them


def close_windows():
    for proc in _windows:
        if proc.poll() is None:
            proc.terminate()


def open_window() -> bool:
    """
    Show the console in its own window and wait until it is closed.
    Returns False if no window could be opened that we can wait on.
    """
    browser = find_browser()
    if not browser:
        print(f"No Chrome-family browser found for an app window — opening {URL} in your default browser.")
        webbrowser.open(window_url())
        return False

    command = [
        browser,
        f"--app={window_url()}",
        # Own profile: keeps this window apart from everyday browsing, and
        # makes this a separate browser process that ends when the window
        # closes — which is how we know it was closed.
        f"--user-data-dir={ROOT / '.tvvman-window'}",
        "--no-first-run",
        "--no-default-browser-check",
        "--autoplay-policy=no-user-gesture-required",   # previews play with sound
        "--window-size=1500,1000",
        "--class=tvvman",
    ] + os.getenv("TVVMAN_BROWSER_ARGS", "").split()
    # The browser's own messages go to window.log, so a window that never
    # appears leaves a reason behind.
    log_path = ROOT / "window.log"
    try:
        with open(log_path, "a", encoding="utf-8") as log:
            started = time.monotonic()
            proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _windows.append(proc)
            proc.wait()
    except OSError as e:
        print(f"Could not start {browser}: {e} — opening {URL} in your default browser.")
        webbrowser.open(window_url())
        return False
    if proc.returncode and time.monotonic() - started < 10:
        print(f"The window closed straight away ({browser} exited with code {proc.returncode}); "
              f"its messages are in {log_path}. The console is still at {URL}")
    return True


def tray_image():
    """A small TV, drawn here so there is no image file to ship or lose."""
    from PIL import Image, ImageDraw
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.line((22, 6, 32, 18), fill=(120, 110, 220, 255), width=4)     # antenna
    draw.line((42, 6, 32, 18), fill=(120, 110, 220, 255), width=4)
    draw.rounded_rectangle((4, 16, 60, 58), radius=9, fill=(120, 110, 220, 255))   # body
    draw.rounded_rectangle((11, 23, 53, 51), radius=5, fill=(18, 21, 28, 255))     # screen
    return image


def run_tray(supervisor) -> bool:
    """
    Show the tray icon and block until Quit is chosen from its menu.
    Returns False straight away if a tray icon isn't possible here.
    """
    try:
        import pystray
        import threading
    except Exception as e:
        print(f"No tray icon ({e}).")
        return False

    def status(_item):
        live = live_channels()
        return ("Broadcasting: " + ", ".join(live)) if live else "Nothing is broadcasting"

    def on_open(icon, _item):
        threading.Thread(target=open_window, daemon=True).start()

    def on_quit(icon, _item):
        print("Quit chosen — stopping channels…")
        supervisor.stop_all()
        close_windows()
        icon.stop()

    try:
        icon = pystray.Icon("tvvman", tray_image(), "TVV-Man", menu=pystray.Menu(
            pystray.MenuItem("Open TVV-Man", on_open, default=True),
            pystray.MenuItem(status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit TVV-Man", on_quit),
        ))
    except Exception as e:
        print(f"No tray icon ({e}).")
        return False

    def keep_status_fresh():
        # The menu text is only re-read when asked, so ask now and then.
        while True:
            time.sleep(8)
            try:
                icon.update_menu()
            except Exception:
                return

    threading.Thread(target=keep_status_fresh, daemon=True).start()
    try:
        icon.run()
    except Exception as e:
        print(f"Tray icon stopped ({e}).")
        return False
    return True


def launch_command() -> str:
    """The command that starts TVV Man the way it is running now."""
    if os.getenv("APPIMAGE"):                 # running from an AppImage: point at that file
        return f'"{os.environ["APPIMAGE"]}"'
    if FROZEN:
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{APP_DIR / "tvvman.py"}"'


def install_shortcut():
    """Add a launcher to the application menu (Linux desktops)."""
    if os.name != "posix" or sys.platform == "darwin":
        sys.exit("--install-shortcut is for Linux desktops. On Windows, make a shortcut to:\n"
                 f"  {launch_command()}")
    icon = Path.home() / ".local/share/icons/tvvman.png"
    try:
        icon.parent.mkdir(parents=True, exist_ok=True)
        tray_image().resize((256, 256)).save(icon)
    except Exception:
        icon = ""                              # no Pillow: a shortcut without an icon
    target = Path.home() / ".local/share/applications/tvvman.desktop"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"""[Desktop Entry]
Type=Application
Name=TVV-Man
Comment=Run your own TV channels
Exec={launch_command()}
Path={ROOT}
Icon={icon}
Terminal=false
Categories=AudioVideo;Video;
StartupWMClass=tvvman
""", encoding="utf-8")
    print(f"Shortcut written: {target}\nTVV Man should now appear in your application menu.")


def main():
    if "--install-shortcut" in sys.argv:
        return install_shortcut()
    want_window = "--no-window" not in sys.argv

    # Already running? Then this launch is just "show me the window".
    if already_running():
        print(f"TVV Man is already running — opening its window ({URL}).")
        if want_window:
            open_window()
        return

    import console
    try:
        console.start(background=True)
    except OSError as e:
        sys.exit(f"Could not start on port {PORT}: {e}")

    # Wait for the console to answer before pointing a window at it.
    for _ in range(50):
        if already_running():
            break
        time.sleep(0.1)

    # Normal case: live in the tray. The window opens alongside and can be
    # closed and reopened freely; run_tray() returns when Quit is chosen.
    import threading
    if want_window:
        threading.Thread(target=open_window, daemon=True).start()
    if run_tray(console.supervisor):
        return

    # No tray available: fall back to tying the app's life to the window.
    if want_window:
        time.sleep(1)
    waited = bool(_windows) and want_window
    if waited:
        _windows[-1].wait()

    # The window has been closed (or there never was one we could wait on).
    if waited:
        live = live_channels()
        if not live:
            print("Window closed and nothing is broadcasting — exiting.")
            return      # atexit in console.py stops anything left
        print(f"Window closed. Still broadcasting: {', '.join(live)}.")
        print("Run TVV Man again to reopen the window, or press Ctrl+C here to stop everything.")
    else:
        print(f"TVV Man is running at {URL} — press Ctrl+C to stop everything.")

    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nStopping channels…")


if __name__ == "__main__":
    main()
