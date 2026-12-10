"""
app_settings.py — Application settings (settings.json)
=======================================================

The handful of settings that belong to TVV Man itself rather than to any
one channel: which ports it uses, who may reach the viewer pages, and the
public address to show in links.

They live in settings.json next to this file, and are edited in the app
(Settings, top right). The file is optional — with no file, the defaults
below apply.

WHERE A VALUE COMES FROM, first match wins:
  1. An environment variable (CONSOLE_PORT, VIEWER_PORT, VIEWER_HOST,
     PUBLIC_URL) — for one-off overrides and for running a second copy
     side by side.
  2. settings.json
  3. The default.

Ports are opened when TVV Man starts, so changes take effect on the next
start, not immediately.
"""

import json
import os
from pathlib import Path

from paths import DATA_DIR

SETTINGS_PATH = DATA_DIR / "settings.json"

DEFAULTS = {
    # Port for the console (this app's own controls). Always this machine
    # only: it can edit and stop everything, so it is never offered to
    # other devices.
    "console_port": 9090,

    # Port for viewer pages and streams — the one to share or tunnel.
    "viewer_port": 8080,

    # Who can reach the viewer port:
    #   "127.0.0.1" — this computer only (also right when a tunnel or
    #                 reverse proxy on this machine is what the public uses)
    #   "0.0.0.0"   — any device that can reach this computer
    "viewer_host": "127.0.0.1",

    # The address viewers use from outside, if there is one, e.g.
    # "https://tv.example.com". Only used to build the links shown in the
    # app; it does not make anything public by itself.
    "public_url": "",

    # Start the Cloudflare tunnel (if one is set up) whenever TVV Man starts.
    "tunnel_autostart": False,

    # Let people sign in to the console from a web browser (see access.py).
    # Off: the console is only the app's own window, with no accounts.
    "web_console": False,

    # Folders that accounts which are not administrators may choose media
    # from. Administrators, and the app itself, may choose any folder.
    "media_roots": [],

    # The folder that holds the channel folders. Empty = TVV Man's own data
    # folder (where this settings file is). Chosen on first launch.
    "channels_dir": "",

    # Files sent to a channel with Upload: the largest each kind may be, in
    # megabytes, and how many uploadable files a channel's folder may hold.
    # A channel has one uploaded watermark, replaced each time, so it has a
    # size limit only. These apply to every channel.
    "upload_watermark_mb": 50,
    "upload_picture_mb": 50,
    "upload_video_mb": 2048,
    "upload_sound_mb": 200,
    "upload_font_mb": 20,
    "upload_max_files": 100,
}

# Upload limits: (setting, lowest, highest it may be set to).
UPLOAD_LIMITS = (("upload_watermark_mb", 1, 102400), ("upload_picture_mb", 1, 102400), ("upload_video_mb", 1, 102400),
                 ("upload_sound_mb", 1, 102400), ("upload_font_mb", 1, 102400), ("upload_max_files", 1, 100000))

# What can be uploaded, by kind. The watermark is a picture FFmpeg can overlay.
UPLOAD_KINDS = {
    "picture": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp"),
    "video":   (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts"),
    "sound":   (".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav"),
    "font":    (".ttf", ".otf"),
}
WATERMARK_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def upload_kind(filename: str, watermark: bool = False):
    """Which limit an uploaded file comes under: "watermark", "picture", "video", "sound", "font" or None (not allowed)."""
    suffix = Path(filename).suffix.lower()
    if watermark:
        return "watermark" if suffix in WATERMARK_TYPES else None
    return next((kind for kind, suffixes in UPLOAD_KINDS.items() if suffix in suffixes), None)


def upload_limit(kind: str, settings: dict = None) -> int:
    """The largest a file of that kind may be, in bytes."""
    return int((settings or load_file())[f"upload_{kind}_mb"]) * 1024 * 1024

_ENV = {"console_port": "CONSOLE_PORT", "viewer_port": "VIEWER_PORT",
        "viewer_host": "VIEWER_HOST", "public_url": "PUBLIC_URL"}


def load_file() -> dict:
    """What settings.json says, with defaults filled in. No env overrides."""
    settings = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        settings.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass   # no file, or unreadable: defaults
    return settings


def first_run() -> bool:
    """True until a channels folder has been chosen (the first-launch question)."""
    try:
        return "channels_dir" not in json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True


def channels_dir(settings: dict = None) -> Path:
    """Where channel folders live, per the saved settings."""
    chosen = (settings or load_file()).get("channels_dir") or ""
    return Path(chosen).expanduser() if chosen else DATA_DIR


def load() -> dict:
    """The settings in effect: file values, then environment overrides."""
    settings = load_file()
    for key, variable in _ENV.items():
        if os.getenv(variable):
            settings[key] = os.environ[variable]
    settings["console_port"] = int(settings["console_port"])
    settings["viewer_port"] = int(settings["viewer_port"])
    return settings


def overridden() -> list:
    """Setting names currently fixed by an environment variable."""
    return [key for key, variable in _ENV.items() if os.getenv(variable)]


def validate(candidate: dict) -> tuple:
    """Returns (clean settings, list of problems)."""
    clean, problems = dict(DEFAULTS), []
    for key in ("console_port", "viewer_port"):
        try:
            port = int(candidate.get(key, DEFAULTS[key]))
            if not 1024 <= port <= 65535:
                raise ValueError
            clean[key] = port
        except (TypeError, ValueError):
            problems.append(f"{key.replace('_', ' ').capitalize()} must be a number from 1024 to 65535.")
    if clean["console_port"] == clean["viewer_port"]:
        problems.append("The console and the viewer pages need two different ports.")

    host = str(candidate.get("viewer_host", DEFAULTS["viewer_host"])).strip()
    if host not in ("127.0.0.1", "0.0.0.0"):
        problems.append("Viewer access must be 127.0.0.1 (this computer only) or 0.0.0.0 (other devices too).")
    clean["viewer_host"] = host

    url = str(candidate.get("public_url", "")).strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        problems.append("Public address must start with http:// or https://")
    clean["public_url"] = url

    # Not on the settings form: keep whatever is saved unless told otherwise.
    clean["tunnel_autostart"] = bool(candidate.get("tunnel_autostart", load_file()["tunnel_autostart"]))

    clean["web_console"] = bool(candidate.get("web_console", load_file()["web_console"]))
    roots = candidate.get("media_roots", load_file()["media_roots"])
    roots = [str(r).strip() for r in roots if str(r).strip()] if isinstance(roots, list) else []
    for root in roots:
        if not Path(root).expanduser().is_absolute():
            problems.append(f"'{root}' must be a full path to a folder.")
    clean["media_roots"] = roots

    saved = load_file()
    for key, lowest, highest in UPLOAD_LIMITS:
        try:
            value = int(candidate.get(key, saved[key]))
            if not lowest <= value <= highest:
                raise ValueError
            clean[key] = value
        except (TypeError, ValueError):
            what = "The number of uploaded files per channel" if key == "upload_max_files" else \
                f"The {key.split('_')[1]} upload limit"
            problems.append(f"{what} must be a whole number from {lowest} to {highest}.")

    # Channels folder: must be a full path; created if it doesn't exist yet.
    folder = str(candidate.get("channels_dir", load_file()["channels_dir"]) or "").strip()
    if folder:
        path = Path(folder).expanduser()
        if not path.is_absolute():
            problems.append("Channels folder must be a full path, such as /home/you/Channels or D:\\Channels.")
        else:
            try:
                path.mkdir(parents=True, exist_ok=True)
                probe = path / ".tvvman-write-test"
                probe.write_text("", encoding="utf-8")
                probe.unlink()
                folder = str(path)
            except OSError as e:
                problems.append(f"Can't use that channels folder: {e.strerror or e}.")
    clean["channels_dir"] = folder
    return clean, problems


def save(settings: dict):
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
