"""
console.py — TVV Man Management Console
=========================================

A lightweight Flask web app that provides a browser-based dashboard for
managing your TVV Man channels. Think of it as a remote control for
everything you'd otherwise do in the terminal.

WHAT IT DOES:
  - Discovers channels automatically from the filesystem
  - Runs each channel as a child process (see supervisor.py) and serves the
    streams and player pages on a second port (the viewer, bottom of this
    file). Nothing else to install but FFmpeg. Channels stop when it exits.
  - Start, stop and restart channels; send them commands (rescan, skip,
    pause, resume, restart-file)
  - Edit each channel's settings and schedule, through forms or as text
  - Show each channel's log, history and a dry run of its schedule

WHAT IT DOES NOT DO:
  - Store any state of its own (no database): channels are folders, the
    app's settings are settings.json (app_settings.py)
  - Import the broadcaster to run it: channels are separate processes

ARCHITECTURE:
  It discovers channels by scanning the channels folder (chosen in the app;
  CHANNELS_DIR overrides it) for subdirectories containing a .env file with a
  CHANNEL_NAME entry. No registry, no mapping file — the filesystem IS the
  source of truth.

  (Channels used to run as Docker containers. That runtime was retired; see
  supervisor.py for how its features map onto child processes.)

SETUP:
  pip install -r requirements.txt
  python console.py           (or python tvvman.py for the whole app)

ENVIRONMENT VARIABLES:
  CONSOLE_PORT   — Port for the web UI (default: 9090)
  CONSOLE_HOST   — Bind address (default: 127.0.0.1 — localhost only!)
  CHANNELS_DIR   — Where to find channel directories (overrides the setting;
                   relative to the data folder)
  ENGINE_DIR     — Folder holding main.py etc. (default: engine/)
  VIEWER_PORT    — Port for player pages and streams (default: 8080)
  VIEWER_HOST    — Bind address for the viewer port (default: 127.0.0.1).
                   This is the port to expose publicly or point a tunnel at.
                   Never expose CONSOLE_PORT: it can edit and stop everything.
"""

import atexit
import json
import os
import random
import shutil
import sys
import tempfile
import subprocess
import logging
import threading
import time
from html import escape
from pathlib import Path
from urllib.parse import quote
from flask import Flask, jsonify, request, send_file, send_from_directory, abort

import app_settings
import access
from paths import APP_DIR, DATA_DIR
import schedule_config
import durations
from tunnel import Tunnel, TOKEN_KEY as TUNNEL_TOKEN_KEY, ENV_PATH as TUNNEL_ENV_PATH
from supervisor import Supervisor

# =============================================================================
# CONFIGURATION
# =============================================================================
# All configuration comes from environment variables with safe defaults.
# No config file needed — this is a management tool, not a service.

# Ports and addresses: settings.json (edited in the app), overridable by
# environment variables. See app_settings.py.
SETTINGS     = app_settings.load()
CONSOLE_PORT = SETTINGS["console_port"]
CONSOLE_HOST = os.getenv("CONSOLE_HOST", "127.0.0.1")
# Where the channel folders are: chosen in the app (first launch, or
# Settings). The CHANNELS_DIR environment variable, if set, overrides it for
# this run (relative paths are taken from the data folder).
CHANNELS_DIR_OVERRIDE = os.getenv("CHANNELS_DIR", "")

VIEWER_PORT = SETTINGS["viewer_port"]
VIEWER_HOST = SETTINGS["viewer_host"]
PUBLIC_URL  = SETTINGS["public_url"]

# PARENT_DIR is where channels and settings live (your data). APP_DIR is
# where TVV Man's own files are. Running from source they are the same
# folder; see paths.py.
PARENT_DIR = DATA_DIR

# Where the frontend HTML lives — right next to this script.
CONSOLE_HTML = APP_DIR / "console.html"

# The master viewer page. A channel may override it with its own page.html.
# Your own copy in the data folder wins over the built-in one, so the master
# layout can be customised in a packaged build too.
VIEWER_TEMPLATE = PARENT_DIR / "viewer.html" if (PARENT_DIR / "viewer.html").exists() else APP_DIR / "viewer.html"

# The one copy of the broadcaster code that every channel runs.
ENGINE_DIR = Path(os.getenv("ENGINE_DIR", APP_DIR / "engine")).resolve()

# =============================================================================
# LOGGING
# =============================================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [console] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("console")

# =============================================================================
# FLASK APP
# =============================================================================

app = Flask(__name__)
# Who may use the console: the app always, web browsers only when that is
# switched on and they have signed in. All of it is in access.py.
access.install(app, access.LOGIN_PAGE)

# Keep keys in the order they were written. Flask sorts them alphabetically
# by default, which would shuffle the shows in shows.yaml every time the
# schedule editor saved it.
app.json.sort_keys = False

# The console itself runs the channels.
supervisor = Supervisor(ENGINE_DIR)
atexit.register(supervisor.stop_all)

# Optional Cloudflare tunnel, also run by the console.
tunnel = Tunnel()
atexit.register(tunnel.stop)


# =============================================================================
# HELPERS — Channel Discovery
# =============================================================================
# These functions read the filesystem to find and identify channels.
# No caching — every API call gets fresh state. This keeps things simple
# and means changes on disk (new channels, edited configs) appear immediately.

def parse_env_file(env_path: Path) -> dict:
    """
    Parse a .env file into a dictionary.

    .env files are simple KEY=VALUE pairs, one per line.
    Lines starting with # are comments. Blank lines are ignored.
    Values are NOT shell-expanded — no variable substitution.

    This is intentionally simple: the supervisor passes these values to the
    broadcaster as its environment, exactly as written.
    """
    result = {}
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, value = line.partition("=")
                result[key.strip()] = value.strip()
    except Exception as e:
        logger.warning(f"Could not parse {env_path}: {e}")
    return result


def discover_channels() -> list:
    """
    Scan CHANNELS_DIR for channel directories.

    A directory is considered a channel if it contains a .env file.
    We parse the .env to extract identity info (channel name, output mode,
    picture settings) for display in the dashboard.

    Returns a list of dicts, one per channel, sorted by name.
    """
    channels_path = channels_root()
    if not channels_path.is_dir():
        logger.warning(f"Channels directory not found: {channels_path}")
        return []

    channels = []
    for entry in sorted(channels_path.iterdir()):
        if not entry.is_dir():
            continue

        env_path = entry / ".env"
        if not env_path.exists():
            continue

        env = parse_env_file(env_path)

        # CHANNEL_NAME is the definitive marker of a TVV Man channel.
        # If it's missing, this .env belongs to something else — skip it.
        if "CHANNEL_NAME" not in env:
            continue

        channels.append({
            "name":            env.get("CHANNEL_NAME", entry.name),
            "dir":             str(entry.resolve()),
            "dir_name":        entry.name,
            "output_mode":     output_mode(env),
            "video_bitrate":   env.get("VIDEO_BITRATE", "3000k"),
            "video_preset":    env.get("VIDEO_PRESET", "veryfast"),
            "output_resolution": env.get("OUTPUT_RESOLUTION", ""),
            "video_encoder":   env.get("VIDEO_ENCODER", "libx264"),
        })

    return channels


def output_mode(env: dict) -> str:
    """
    A channel's output mode: OUTPUT_MODE if set; otherwise rtmp/srt when the
    channel names an RTMP_URL/SRT_URL, else hls. Same rule as engine/config.py.
    """
    mode = (env.get("OUTPUT_MODE") or "").strip().lower()
    if mode:
        return mode
    if env.get("RTMP_URL"):
        return "rtmp"
    if env.get("SRT_URL"):
        return "srt"
    return "hls"


def get_channel_dir(channel_name: str) -> Path:
    """
    Resolve a channel name to its directory path.

    Looks up by CHANNEL_NAME in .env, not by directory name. This handles
    cases where the directory is named differently from the channel
    (e.g. directory "my_anime" with CHANNEL_NAME=anime).

    Returns the Path or raises a 404 if not found.
    """
    for ch in discover_channels():
        if ch["name"] == channel_name:
            return Path(ch["dir"])
    abort(404, description=f"Channel '{channel_name}' not found")


# =============================================================================
# CHANNEL COMMANDS
# =============================================================================
# The words a running broadcaster understands on its stdin (engine/main.py,
# COMMANDS). The supervisor writes them; nothing else needs to know how.

CHANNEL_COMMANDS = ("rescan", "skip", "pause", "resume", "restart-file")


# =============================================================================
# API ROUTES — Frontend
# =============================================================================

@app.route("/")
def index():
    """Serve the management console HTML."""
    if not CONSOLE_HTML.exists():
        return "console.html not found — place it next to console.py", 404
    return send_file(CONSOLE_HTML)


def channels_root() -> Path:
    """
    The folder that holds the channel folders. Read from the settings each
    time, so a change made in the app takes effect without a restart.
    """
    if CHANNELS_DIR_OVERRIDE:
        return (DATA_DIR / CHANNELS_DIR_OVERRIDE).resolve()
    return app_settings.channels_dir()


@app.route("/api/info")
def info():
    """What the page needs to know about this console (also how tvvman.py finds a running copy)."""
    return jsonify({
        "viewer_port": VIEWER_PORT,
        # For building the links shown on each channel:
        "lan_address": _lan_address() if VIEWER_HOST == "0.0.0.0" else "",
        "public_url":  PUBLIC_URL,
        # VAAPI is a Linux interface; don't offer it elsewhere.
        "encoders":    [e for e in ENCODERS if e != "h264_vaapi" or sys.platform.startswith("linux")],
        # First launch: the page asks where channels should be kept.
        "first_run":    not CHANNELS_DIR_OVERRIDE and app_settings.first_run(),
        "channels_dir": str(channels_root()),
        # So the page can refuse a file that is too big before sending it.
        "upload_limits": _upload_limits(),
    })


def _lan_address() -> str:
    """
    This machine's address on the local network, for "watch from another
    device" links. Opening a UDP socket towards an outside address makes
    the system choose the network interface it would use; nothing is sent.
    """
    import socket
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        return ""
    finally:
        probe.close()


@app.route("/api/settings", methods=["GET"])
def get_settings():
    """Application settings as saved, plus what is actually in effect now."""
    return jsonify({
        "channels_dir": str(channels_root()),
        "saved":      app_settings.load_file(),
        "running":    {"console_port": CONSOLE_PORT, "viewer_port": VIEWER_PORT,
                       "viewer_host": VIEWER_HOST, "public_url": PUBLIC_URL},
        "overridden": app_settings.overridden(),
    })


@app.route("/api/settings", methods=["PUT"])
def set_settings():
    """Save application settings. Port changes apply on the next start."""
    clean, problems = app_settings.validate(access.json_object())
    if problems:
        return jsonify({"ok": False, "error": " ".join(problems)}), 400

    # Switching folders swaps the whole set of channels. Doing that under a
    # channel that is on air would leave it running but invisible.
    moving = app_settings.channels_dir(clean).resolve() != channels_root().resolve()
    if moving and supervisor:
        live = [ch["name"] for ch in discover_channels() if supervisor.status(ch["name"])["status"] == "running"]
        if live:
            return jsonify({"ok": False, "error": f"Stop {', '.join(live)} before changing the channels folder."}), 400
    try:
        app_settings.save(clean)
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    _apply_upload_ceiling()
    return jsonify({"ok": True, "channels_moved": moving, "restart_needed": any(
        clean[k] != v for k, v in (("console_port", CONSOLE_PORT), ("viewer_port", VIEWER_PORT),
                                   ("viewer_host", VIEWER_HOST), ("public_url", PUBLIC_URL)))})


@app.route("/api/quit", methods=["POST"])
def quit_app():
    """
    Stop every channel and exit the application.

    The reply is sent first; the shutdown happens a moment later on a timer,
    so the page gets its answer before the server disappears.
    """
    def shut_down():
        logger.info("Quit requested — stopping channels")
        supervisor.stop_all()
        tunnel.stop()
        os._exit(0)

    threading.Timer(0.3, shut_down).start()
    return jsonify({"ok": True})


# =============================================================================
# API ROUTES — Infrastructure status
# =============================================================================
# The stream server is part of this process, so it is always running; the
# tunnel is optional. The page's "Infrastructure" panel shows both.

@app.route("/api/infra/status")
def infra_status():
    return jsonify({
        "stream_server": {"status": "running", "since": "", "health": ""},
        "tunnel":        {"status": tunnel.status()["status"], "since": "", "health": ""},
    })


# =============================================================================
# API ROUTES — Channel Discovery & Status
# =============================================================================

@app.route("/api/channels")
def list_channels():
    """
    List all discovered channels with whether each is running.

    This is the main data source for the dashboard. It returns everything
    the frontend needs to render channel cards: identity, config summary,
    and the broadcaster's status.
    """
    channels = [ch for ch in discover_channels() if access.can_see(ch["name"])]
    for ch in channels:
        ch["broadcaster_status"] = supervisor.status(ch["name"])
        ch["lengths"] = length_progress(Path(ch["dir"]))
    return jsonify(channels)


# =============================================================================
# API ROUTES — Creating a Channel
# =============================================================================
# Three small steps, matching the form in the console:
#   1. /api/browse  — pick the media folder (a server-side folder browser,
#                     because a web page can't see real paths on disk)
#   2. /api/media   — list what's in it: shows and intermission types
#   3. POST /api/channels — write the new channel's folder
#
# A channel is created by writing two files (.env and shows.yaml) into a new
# folder. Nothing else records that it exists — discover_channels() will
# find it on the next refresh, same as a folder made by hand.

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm"}   # keep in step with engine/scanner.py
CHANNEL_NAME_RE  = r"[a-z0-9][a-z0-9_-]{0,30}"


def _count_videos(folder: Path, recursive: bool = False) -> int:
    """Video files in a folder, counting a shortcut to a video as one (the broadcaster's own rule: engine/scanner.py)."""
    from scanner import playable, SHORTCUT_EXTENSION
    try:
        entries = folder.rglob("*") if recursive else folder.iterdir()
        return sum(1 for f in entries
                   if (f.suffix.lower() in VIDEO_EXTENSIONS or f.suffix.lower() == SHORTCUT_EXTENSION)
                   and not (recursive and any(part.startswith(".") for part in f.relative_to(folder).parts))
                   and playable(f) is not None)
    except OSError:
        return 0


def _subdirs(folder: Path) -> list:
    try:
        return sorted((d for d in folder.iterdir() if d.is_dir() and not d.name.startswith(".")),
                      key=lambda d: d.name.lower())
    except OSError:
        return []


def inspect_media(media: Path) -> dict:
    """
    Describe a media folder the way the broadcaster will see it:
    every subfolder with video files directly inside is a show; the
    folder named "intermissions" (any capitalization) holds one subfolder
    per intermission type.
    """
    shows, intermission_dir, types = [], "", []
    for d in _subdirs(media):
        if d.name.lower() == "intermissions":
            intermission_dir = d.name
            for t in _subdirs(d):
                files = _count_videos(t, recursive=True)
                if files:
                    # Same rule as engine/scanner.py: each subfolder is a
                    # group; files loose in the type folder are "_ungrouped".
                    groups = [g.name.lower() for g in _subdirs(t) if _count_videos(g, recursive=True)]
                    if _count_videos(t):
                        groups.append("_ungrouped")
                    types.append({"name": t.name.lower(), "files": files, "groups": groups})
            continue
        episodes = _count_videos(d)
        if episodes:
            shows.append({"name": d.name, "episodes": episodes})
    return {"path": str(media), "shows": shows,
            "intermission_dir": intermission_dir, "intermission_types": types}


def build_channel_env(name: str, media: Path, intermission_dir: str,
                      resolution: str, encoder: str) -> str:
    return f"""# =============================================================================
# TVV Man — Channel Configuration
# =============================================================================
# Created by the console. Restart the channel after changing anything here.

CHANNEL_NAME={name}

# ─── Media ───────────────────────────────────────────────────────────────────
# The folder holding your show folders. Change this if the library moves;
# played history is kept.
MEDIA_PATH={media}
INTERMISSION_DIR={intermission_dir or "intermissions"}

# ─── Output ──────────────────────────────────────────────────────────────────
# hls  — played by the console's built-in viewer (recommended)
# rtmp — push to RTMP_URL instead (your own RTMP server, or a streaming site)
OUTPUT_MODE=hls
# RTMP_URL=

# ─── Picture ─────────────────────────────────────────────────────────────────
# Every file is fitted to this frame size. Leave empty to pass sources through.
OUTPUT_RESOLUTION={resolution}

# ─── Starting ────────────────────────────────────────────────────────────────
# yes: this channel starts by itself whenever TVV Man starts.
AUTOSTART=no

# ─── Between programmes ──────────────────────────────────────────────────────
# Seconds of black and silence shown before every show and intermission.
# 0 cuts straight from one file to the next.
GAP_BETWEEN_FILES=0

# ─── Encoding ────────────────────────────────────────────────────────────────
# libx264 (CPU, works everywhere) | h264_qsv (Intel Quick Sync) | h264_vaapi (Linux GPU)
VIDEO_ENCODER={encoder}
# VIDEO_PRESET=veryfast   # ultrafast → veryslow (slower = better quality per bit)
# VIDEO_CRF=23            # HLS quality with libx264: 18 = near-lossless, 28 = lower
# HLS_MAX_BITRATE=4000k   # ceiling on video data per viewer; empty = no limit

# ─── Watermark ───────────────────────────────────────────────────────────────
# A logo in the corner of the picture: the name of an image file in this
# channel's folder. Empty = none.
WATERMARK=
# WATERMARK_POSITION=top-right   # top-left | top-right | bottom-left | bottom-right
# WATERMARK_SIZE=12              # width, as a percentage of the picture's width
# WATERMARK_OPACITY=0.7          # 1 = solid, 0.5 = half see-through
# WATERMARK_START=0              # seconds into each file before it appears
# WATERMARK_END_BEFORE=0         # seconds before the end of each file that it leaves
# WATERMARK_FADE=0               # seconds to fade in and out (0 = switches on and off)
# WATERMARK_ON=shows             # shows | all (all = intermissions too; fillers never)
# VIDEO_BITRATE=3000k     # used by RTMP mode and by the hardware encoders
# AUDIO_BITRATE=128k

# ─── Logging ─────────────────────────────────────────────────────────────────
# LOG_LEVEL=INFO          # DEBUG / INFO / WARNING / ERROR
"""


@app.route("/api/browse")
def browse():
    """List the folders inside a folder, for the media-folder picker."""
    # Windows has no single top folder: above C:\ is the list of drives.
    # The picker asks for that list with path=drives.
    if request.args.get("path") == "drives" and os.name == "nt":
        import string
        drives = [f"{letter}:\\" for letter in string.ascii_uppercase if Path(f"{letter}:\\").exists()]
        return jsonify({"ok": True, "path": "", "parent": "",
                        "entries": [{"name": d, "path": d} for d in drives]})

    # An account limited to its own channels sees only the folders an
    # administrator has allowed: those are its "top", listed like drives.
    if access.limited() and not access.media_allowed(request.args.get("path") or ""):
        return jsonify({"ok": True, "path": "", "parent": "",
                        "entries": [{"name": root, "path": root} for root in access.media_roots() if Path(root).is_dir()]})

    path = Path(request.args.get("path") or Path.home()).expanduser()
    if not path.is_dir():
        return jsonify({"ok": False, "error": f"Not a folder: {path}"}), 400
    path = path.resolve()
    at_top = path.parent == path or (access.limited() and not access.media_allowed(path.parent))
    return jsonify({
        "ok":     True,
        "path":   str(path),
        "parent": ("drives" if os.name == "nt" else "") if at_top else str(path.parent),
        # Full paths, built here, so the page never has to join them itself.
        "entries": [{"name": d.name, "path": str(d)} for d in _subdirs(path)],
    })


@app.route("/api/media")
def media():
    """What the broadcaster would find in a media folder."""
    path = Path(request.args.get("path", "")).expanduser()
    if not request.args.get("path") or not path.is_dir():
        return jsonify({"ok": False, "error": f"Not a folder: {path}"}), 400
    if not access.media_allowed(path):
        return jsonify({"ok": False, "error": "That folder isn't one this account may use."}), 403
    return jsonify({"ok": True, **inspect_media(path.resolve())})


@app.route("/api/channels", methods=["POST"])
def create_channel():
    """Create a channel folder containing .env and shows.yaml."""
    import re
    data = access.json_object()
    name = str(data.get("name") or "").strip().lower()
    media_path = Path(str(data.get("media_path") or "")).expanduser()
    chosen = data.get("shows") if isinstance(data.get("shows"), list) else []
    resolution = str(data.get("output_resolution") or "").strip()
    encoder = str(data.get("video_encoder") or "libx264").strip()

    def bad(message):
        return jsonify({"ok": False, "error": message}), 400

    if not re.fullmatch(CHANNEL_NAME_RE, name):
        return bad("Name must be lowercase letters, numbers, - or _ (it becomes a folder name and part of the viewer URL)")
    channel_dir = channels_root() / name
    if channel_dir.exists() or any(ch["name"] == name for ch in discover_channels()):
        return bad(f"'{name}' already exists")
    if not data.get("media_path") or not media_path.is_dir():
        return bad(f"Media folder not found: {media_path}")
    if not access.media_allowed(media_path):
        return bad("That media folder isn't one this account may use.")
    if resolution and not picture_size_ok(resolution):
        return bad("Resolution must look like 1280x720, at most 7680x4320 (or be empty)")
    if encoder not in ENCODERS:
        return bad("Unknown video encoder.")
    if not one_line(str(media_path.resolve())):
        return bad("A media folder whose name has a line break in it can't be used.")

    found = inspect_media(media_path.resolve())
    available = {s["name"] for s in found["shows"]}
    shows = [s for s in chosen if isinstance(s, str) and s in available]
    if not shows:
        return bad("Pick at least one show")

    try:
        channel_dir.mkdir(parents=True)
        (channel_dir / ".env").write_text(build_channel_env(
            name, media_path.resolve(), found["intermission_dir"], resolution, encoder), encoding="utf-8")
        (channel_dir / "shows.yaml").write_text(schedule_config.dump(
            schedule_config.starter(shows, [t["name"] for t in found["intermission_types"]])), encoding="utf-8")
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500

    if access.limited():
        access.add_channel_to(access.who()["name"], name)     # whoever makes a channel manages it
    logger.info(f"Created channel '{name}' with {len(shows)} show(s)")
    return jsonify({"ok": True, "name": name})


# =============================================================================
# API ROUTES — Channel Control
# =============================================================================
# Each of these operates on a specific channel identified by name in the URL.

@app.route("/api/channels/<name>/start", methods=["POST"])
def channel_start(name):
    """Start a channel."""
    ch_dir = get_channel_dir(name)
    return jsonify(supervisor.start(name, ch_dir, parse_env_file(ch_dir / ".env")))


@app.route("/api/channels/<name>/stop", methods=["POST"])
def channel_stop(name):
    """Stop a channel."""
    get_channel_dir(name)   # 404 if the channel doesn't exist
    return jsonify(supervisor.stop(name))


@app.route("/api/channels/<name>/restart", methods=["POST"])
def channel_restart(name):
    """Restart a channel (stop, then start with its current settings)."""
    ch_dir = get_channel_dir(name)
    supervisor.stop(name)
    return jsonify(supervisor.start(name, ch_dir, parse_env_file(ch_dir / ".env")))


# =============================================================================
# API ROUTES — Commands to a running channel
# =============================================================================
# One word down the broadcaster's stdin (supervisor.command). main.py turns
# it into the matching event: rescan, skip, pause, resume, restart-file.

@app.route("/api/channels/<name>/signal/<signal_name>", methods=["POST"])
def channel_signal(name, signal_name):
    """Send a control command to a channel's broadcaster."""
    if signal_name not in CHANNEL_COMMANDS:
        return jsonify({
            "ok": False,
            "error": f"Unknown signal: {signal_name}",
            "valid_signals": list(CHANNEL_COMMANDS),
        }), 400
    get_channel_dir(name)   # 404 if the channel doesn't exist
    result = supervisor.command(name, signal_name)
    result["signal_name"] = signal_name
    return jsonify(result)


# =============================================================================
# API ROUTES — Logs
# =============================================================================

@app.route("/api/channels/<name>/logs")
def channel_logs(name):
    """
    Recent lines of a channel's log (data/logs/broadcaster.log).

    Query params:
      lines    — number of lines (default 150)
    """
    ch_dir = get_channel_dir(name)
    lines = request.args.get("lines", "150")
    return jsonify(supervisor.logs(ch_dir, min(5000, max(1, int(lines))) if lines.isdigit() else 150))


# =============================================================================
# API ROUTES — Configuration
# =============================================================================
# These read and write the two user-editable config files per channel:
#   .env        — channel settings (media folder, output, picture, encoder)
#   shows.yaml  — schedule and show configuration
#
# IMPORTANT: Writing these files takes effect differently:
#   .env changes   → take effect when the channel is restarted
#   shows.yaml     → picked up automatically (schedule engine watches mtime)

@app.route("/api/channels/<name>/config/env", methods=["GET"])
def get_env(name):
    """Read a channel's .env file."""
    ch_dir = get_channel_dir(name)
    env_path = ch_dir / ".env"
    if not env_path.exists():
        abort(404, description=".env not found")
    return jsonify({"content": env_path.read_text(encoding="utf-8")})


@app.route("/api/channels/<name>/config/env", methods=["PUT"])
def set_env(name):
    """
    Write a channel's .env file.

    The frontend sends the full file content as JSON: {"content": "..."}
    We validate that it's not empty and looks like a .env file (has at least
    one KEY=VALUE line) before writing.

    After writing, the frontend should prompt the user to restart the channel
    for changes to take effect.
    """
    ch_dir = get_channel_dir(name)
    env_path = ch_dir / ".env"

    data = access.json_object()
    if not isinstance(data.get("content"), str):
        return jsonify({"ok": False, "error": "Missing 'content' field"}), 400

    content = data["content"]
    if not content.strip():
        return jsonify({"ok": False, "error": "Content is empty"}), 400

    # Basic sanity check: at least one KEY=VALUE line
    has_kv = any(
        "=" in line and not line.strip().startswith("#")
        for line in content.splitlines()
        if line.strip()
    )
    if not has_kv:
        return jsonify({"ok": False, "error": "No KEY=VALUE lines found"}), 400

    try:
        env_path.write_text(content, encoding="utf-8")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/channels/<name>/config/schedule", methods=["GET"])
def get_schedule(name):
    """Read a channel's shows.yaml file."""
    ch_dir = get_channel_dir(name)
    yaml_path = ch_dir / "shows.yaml"
    if not yaml_path.exists():
        abort(404, description="shows.yaml not found")
    return jsonify({"content": yaml_path.read_text(encoding="utf-8")})


@app.route("/api/channels/<name>/config/schedule", methods=["PUT"])
def set_schedule(name):
    """
    Write a channel's shows.yaml file.

    Unlike .env, shows.yaml changes are picked up LIVE — the schedule engine
    checks the file's modification time before each schedule cycle and reloads
    automatically. No restart needed.

    We do basic YAML validation before writing to catch obvious syntax errors
    that would crash the schedule engine.
    """
    ch_dir = get_channel_dir(name)
    yaml_path = ch_dir / "shows.yaml"

    data = access.json_object()
    if not isinstance(data.get("content"), str):
        return jsonify({"ok": False, "error": "Missing 'content' field"}), 400

    content = data["content"]
    if not content.strip():
        return jsonify({"ok": False, "error": "Content is empty"}), 400

    # Check it before writing — a mistake here would otherwise only show up
    # as a crash in the broadcaster's log, possibly hours later.
    try:
        errors, _ = schedule_config.validate(schedule_config.load(content))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if errors:
        return jsonify({"ok": False, "error": " ".join(errors), "errors": errors}), 400

    try:
        yaml_path.write_text(content, encoding="utf-8")
        return jsonify({"ok": True, "note": "shows.yaml is reloaded automatically — no restart needed"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# =============================================================================
# API ROUTES — Schedule Editor
# =============================================================================
# The same shows.yaml as above, exchanged as structured data for the form
# editor instead of as text. Rules and checks live in schedule_config.py.

def _channel_library(ch_dir: Path) -> dict:
    """What's in this channel's media folder (empty if it can't be read)."""
    media_path = parse_env_file(ch_dir / ".env").get("MEDIA_PATH", "")
    if media_path and Path(media_path).is_dir():
        return inspect_media(Path(media_path))
    return {"path": media_path, "shows": [], "intermission_dir": "", "intermission_types": [],
            "unavailable": True}


def _saved_config(ch_dir: Path) -> dict:
    yaml_path = ch_dir / "shows.yaml"
    return schedule_config.load(yaml_path.read_text(encoding="utf-8")) if yaml_path.exists() else {}


_length_models = {}                     # shows.yaml path -> (mtime, model), so the poll parses it once

_ON = ("yes", "true", "1", "on")


def _flag(env: dict, key: str) -> bool:
    """A yes/no setting in a channel's .env (same words as AUTOSTART)."""
    return str(env.get(key, "")).strip().lower() in _ON


def length_progress(ch_dir: Path):
    """
    How many file lengths this channel knows, for its card: {"known", "total"}.

    None when there is nothing to show: nothing is read ahead (no timed
    schedule and the "read all lengths" setting is off), no database yet
    (never started), or nothing to measure. "timed" says whether a missing
    length can pause a timed change, so the card can say what it costs.

    What is counted is exactly what the broadcaster reads ahead — the whole
    library when the setting is on, otherwise the channel's ticked shows and
    intermission types (engine/durations.py).
    """
    env = parse_env_file(ch_dir / ".env")
    everything = _flag(env, "READ_ALL_LENGTHS")
    model = None
    yaml_path = ch_dir / "shows.yaml"
    try:
        mtime = yaml_path.stat().st_mtime
    except OSError:
        mtime = None
    if mtime is not None:
        cached = _length_models.get(str(yaml_path))
        if cached is None or cached[0] != mtime:
            try:
                parsed = schedule_config.sm.normalize(schedule_config.load(yaml_path.read_text(encoding="utf-8")))
            except Exception:
                parsed = None           # a half-edited file is the schedule editor's to report
            cached = _length_models[str(yaml_path)] = (mtime, parsed)
        model = cached[1]
    timed = bool(model and model.get("timed"))
    if not timed and not everything:
        return None
    db_path = ch_dir / "staging.db"
    if not db_path.is_file():
        return None
    try:
        if everything:
            known, total = durations.counts(str(db_path))
        else:
            known, total = durations.counts(str(db_path), list(model["shows"]), list(model["types"]))
    except Exception:
        return None                     # busy or old database: no progress line, not an error
    return {"known": known, "total": total, "timed": timed} if total else None


def _check_form(form: dict, previous: dict, library: dict, ch_dir: Path = None) -> dict:
    """Turn the form into a config and say everything there is to say about it."""
    import filler
    try:
        if not access.may("may_fillers"):
            # An account that may not make fillers can still use the ones
            # there are: whatever it sends, the channel's own are kept.
            form = dict(form, fillers=schedule_config.to_form(previous or {}).get("fillers") or [])
        config = schedule_config.from_form(form, previous)
        errors, warnings = schedule_config.validate(config, None if library.get("unavailable") else library)
        sentences = schedule_config.describe(config) if not errors else []
        timed = schedule_config.describe_timed(config) if not errors else []
        week = schedule_config.week_view(config) if timed else None
        if ch_dir is not None and not errors:
            for entry in config.get("filler") or []:
                warnings += [f"Filler '{entry.get('name', '')}': {problem}." for problem in filler.problems(entry, ch_dir)]
    except (schedule_config.ScheduleError, KeyError, TypeError, AttributeError) as e:
        return {"config": None, "errors": [f"{e}."], "warnings": [], "sentences": [], "timed": [], "week": None}
    return {"config": config, "errors": errors, "warnings": warnings, "sentences": sentences, "timed": timed,
            "week": week}


@app.route("/api/channels/<name>/schedule", methods=["GET"])
def get_schedule_model(name):
    """
    Everything the schedule editor needs:
      form      — the schedule in the editor's shape (schedule_config.to_form)
      library   — shows and intermissions actually present in the media folder
      sentences — what each step does, in words
      errors / warnings
    """
    ch_dir = get_channel_dir(name)
    library = _channel_library(ch_dir)
    try:
        config = _saved_config(ch_dir)
        form = schedule_config.to_form(config)
    except ValueError as e:
        # Unreadable as data — the user has to fix it in the text editor.
        return jsonify({"ok": False, "error": str(e)}), 400
    import filler
    checked = _check_form(form, config, library, ch_dir)
    return jsonify({"ok": True, "form": form, "library": library, "defaults": schedule_config.SHOW_DEFAULTS,
                    "filler_files": filler.files_in(ch_dir), "filler_size": list(_picture_size(ch_dir)),
                    "errors": checked["errors"], "warnings": checked["warnings"], "sentences": checked["sentences"],
                    "timed": checked["timed"], "week": checked["week"]})


@app.route("/api/channels/<name>/schedule/check", methods=["POST"])
def check_schedule_model(name):
    """What the form currently says, without saving: problems, and each step in words."""
    ch_dir = get_channel_dir(name)
    try:
        previous = _saved_config(ch_dir)
    except ValueError:
        previous = {}
    checked = _check_form(access.json_object().get("form") or {}, previous, _channel_library(ch_dir), ch_dir)
    return jsonify({"ok": True, "errors": checked["errors"], "warnings": checked["warnings"],
                    "sentences": checked["sentences"], "timed": checked["timed"], "week": checked["week"]})


@app.route("/api/channels/<name>/schedule", methods=["PUT"])
def set_schedule_model(name):
    """Save the schedule editor's form as shows.yaml."""
    ch_dir = get_channel_dir(name)
    yaml_path = ch_dir / "shows.yaml"
    form = access.json_object().get("form")
    if not isinstance(form, dict):
        return jsonify({"ok": False, "error": "Missing 'form'"}), 400
    try:
        previous = _saved_config(ch_dir)
    except ValueError:
        previous = {}
    checked = _check_form(form, previous, {"unavailable": True})
    if checked["errors"]:
        return jsonify({"ok": False, "error": " ".join(checked["errors"]), "errors": checked["errors"]}), 400

    try:
        # Writing from data drops any hand-written comments, so keep the
        # previous version next to it.
        if yaml_path.exists():
            yaml_path.replace(ch_dir / "shows.yaml.bak")
        yaml_path.write_text(schedule_config.dump(checked["config"]), encoding="utf-8")
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "note": "Saved — the channel picks it up before its next item"})


# ─── A channel's own files: pictures, videos, sounds, fonts ──────────────────
# The watermark, the page banner and a filler's background, sound and fonts
# are all files in the channel's own folder. They can be copied there by
# hand, or sent from the page with Upload — which is what makes it possible
# when the console is being used from another computer.

#
# How big each kind of file may be, and how many a channel may hold, are
# application settings (Settings → Uploads; app_settings.py has the
# defaults). A channel has ONE uploaded watermark: each upload replaces it.

UPLOAD_TYPES = tuple(suffix for suffixes in app_settings.UPLOAD_KINDS.values() for suffix in suffixes)
UPLOAD_SIZED = ("watermark", "picture", "video", "sound", "font")
_console_server = None               # the web server, once started: its own size ceiling follows the settings


def _upload_limits() -> dict:
    """The limits in megabytes, and the file count, for the page to check against before sending."""
    settings = app_settings.load_file()
    return {**{kind: int(settings[f"upload_{kind}_mb"]) for kind in UPLOAD_SIZED}, "files": int(settings["upload_max_files"])}


def _apply_upload_ceiling():
    """
    Nothing larger than the largest limit is even received. Set on Flask
    and on the web server itself, which otherwise has a ceiling of its own
    (1 GB) and reads a whole request before any of the checks here run.
    """
    settings = app_settings.load_file()
    ceiling = max(app_settings.upload_limit(kind, settings) for kind in UPLOAD_SIZED) + 1024 * 1024   # room for the form around the file
    app.config["MAX_CONTENT_LENGTH"] = ceiling
    if _console_server is not None:
        _console_server.adj.max_request_body_size = ceiling


_apply_upload_ceiling()


@app.errorhandler(413)
def upload_too_large(_error):
    return jsonify({"ok": False, "error": "That file is larger than uploads are allowed to be. An administrator can "
                                          "change the limits in Settings, or copy it into the channel's folder instead."}), 413


def _uploaded_files(ch_dir: Path) -> list:
    """The files in a channel's folder that count towards its limit: anything uploadable, bar the watermark."""
    return [f for f in ch_dir.iterdir() if f.is_file() and f.suffix.lower() in UPLOAD_TYPES and f.stem.lower() != "watermark"]


@app.route("/api/channels/<name>/assets")
def list_assets(name):
    """What is in the channel's folder that a picker could offer, by kind."""
    import filler
    ch_dir = get_channel_dir(name)
    return jsonify({"ok": True, "folder": str(ch_dir), **filler.files_in(ch_dir), "page_images": _page_images(ch_dir)})


@app.route("/api/channels/<name>/upload", methods=["POST"])
def upload_asset(name):
    """
    Put one uploaded file (form field "file") into the channel's folder.

    With the form field purpose=watermark it becomes THE channel's
    watermark: saved as "watermark" plus its own extension, in place of
    whichever watermark was uploaded before.
    """
    import filler
    from werkzeug.utils import secure_filename
    ch_dir = get_channel_dir(name)
    watermark = request.form.get("purpose") == "watermark"
    if watermark and not access.may("may_watermark"):
        return jsonify({"ok": False, "error": "This account can't change the channel's watermark."}), 403
    sent = request.files.get("file")
    if sent is None or not sent.filename:
        return jsonify({"ok": False, "error": "No file was sent."}), 400
    # secure_filename drops anything that could point outside the folder.
    filename = secure_filename(sent.filename)
    kind = app_settings.upload_kind(filename, watermark) if filename else None
    if kind is None:
        return jsonify({"ok": False, "error": "A watermark has to be a picture: PNG, WebP, JPEG, GIF or BMP." if watermark else
                        "That kind of file can't be used here. Pictures, videos, sound files and fonts (.ttf, .otf) can."}), 400

    sent.stream.seek(0, os.SEEK_END)
    size, limit = sent.stream.tell(), app_settings.upload_limit(kind)
    sent.stream.seek(0)
    if size > limit:
        return jsonify({"ok": False, "error": f"That file is {size / 1048576:.1f} MB. A {kind} can be at most "
                                              f"{limit // 1048576} MB here (an administrator can change that in Settings)."}), 413

    if watermark:
        filename = "watermark" + Path(filename).suffix.lower()
    elif Path(filename).stem.lower() == "watermark":
        return jsonify({"ok": False, "error": "That name is kept for the channel's watermark. Upload it from the "
                                              "channel's Settings, or give it another name."}), 400
    if filename.lower() in ("shows.yaml", "page.json", "page.html") or filename.startswith("."):
        return jsonify({"ok": False, "error": "That name is used by the channel itself."}), 400
    target, partial = ch_dir / filename, ch_dir / (filename + ".uploading")
    most = int(app_settings.load_file()["upload_max_files"])
    if not watermark and not target.exists() and len(_uploaded_files(ch_dir)) >= most:
        return jsonify({"ok": False, "error": f"This channel already holds {most} uploaded files, which is the most "
                                              "allowed. Remove some from its folder first."}), 400
    try:
        sent.save(partial)
        # All at once, so nothing ever reads half a file. Windows refuses for
        # the instant something has the old one open, so try for a moment.
        for attempt in range(10):
            try:
                os.replace(partial, target)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
    except OSError as e:
        try:
            partial.unlink()
        except OSError:
            pass
        return jsonify({"ok": False, "error": f"Could not save it: {e.strerror or e}. If a channel is using a file "
                                              "of that name, " + ("stop the channel and try again." if watermark else
                                                                  "give this one a different name.")}), 500
    if watermark:
        # One watermark per channel: an earlier one of another type goes, and
        # a channel that was showing it now shows this one.
        for old in ch_dir.iterdir():
            if old.is_file() and old.stem.lower() == "watermark" and old.name != filename \
                    and old.suffix.lower() in app_settings.WATERMARK_TYPES:
                try:
                    old.unlink()
                except OSError:
                    pass
        current = parse_env_file(ch_dir / ".env").get("WATERMARK", "")
        if current != filename and Path(current).stem.lower() == "watermark":
            update_env_file(ch_dir / ".env", {"WATERMARK": filename})
    logger.info(f"Uploaded {filename} to channel '{name}'")
    return jsonify({"ok": True, "name": filename, **filler.files_in(ch_dir), "page_images": _page_images(ch_dir)})


@app.route("/api/channels/<name>/asset/<path:filename>")
def get_asset(name, filename):
    """One of those files, for the page to show (a filler's background in the editor, a font)."""
    ch_dir = get_channel_dir(name)
    if "/" in filename or "\\" in filename or Path(filename).suffix.lower() not in UPLOAD_TYPES:
        abort(404)
    return _inert(send_from_directory(ch_dir, filename, max_age=0))


@app.route("/api/font/default")
def default_font():
    """The font fillers use unless told otherwise, so the editor can draw with the same one."""
    return send_file(ENGINE_DIR / "DejaVuSans-Bold.ttf", mimetype="font/ttf", max_age=86400)


@app.route("/api/channels/<name>/files")
def list_files(name):
    """
    The files in one show (?show=Name) or one intermission group
    (?group=type/group), for a step that names a particular file. Read
    from the channel's database; a channel that has never run has none
    yet, so its media folder is scanned instead.
    """
    import sqlite3
    ch_dir = get_channel_dir(name)
    show, group = request.args.get("show", ""), request.args.get("group", "").lower()
    db_path, scratch = Supervisor.db_path(ch_dir), None
    try:
        if not db_path.exists():
            db_path, scratch = _scratch_library(ch_dir)
            if db_path is None:
                return jsonify({"ok": False, "error": "The media folder isn't available."}), 400
        conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
        try:
            if show:
                rows = conn.execute("""SELECT e.episode_title FROM episodes e JOIN shows s ON s.id = e.show_id
                                       WHERE lower(s.title) = ? ORDER BY e.episode_index""", (show.lower(),)).fetchall()
            else:
                itype, _, gname = group.partition("/")
                rows = conn.execute("""SELECT i.title FROM intermissions i JOIN intermission_groups g ON g.id = i.group_id
                                       WHERE g.type = ? AND g.name = ? ORDER BY i.title""", (itype, gname)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    return jsonify({"ok": True, "files": [row[0] for row in rows]})


PICTURE_SUBTITLES = ("dvd_subtitle", "hdmv_pgs_subtitle", "dvb_subtitle", "xsub")   # pictures, not text: can't be burned in


@app.route("/api/channels/<name>/tracks")
def list_tracks(name):
    """
    The sound and subtitle tracks of a show (?show=Name), with their names,
    so the schedule editor can offer "1 — English (AC3, 5.1)" rather than
    a bare number. Read from the show's first episode: files in one show
    nearly always carry the same tracks in the same order.
    """
    import sqlite3
    from scanner import playable, real_path
    ch_dir = get_channel_dir(name)
    show = request.args.get("show", "")
    media = Path(parse_env_file(ch_dir / ".env").get("MEDIA_PATH", ""))
    first = None
    db_path = Supervisor.db_path(ch_dir)
    if db_path.exists():
        try:
            conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
            try:
                row = conn.execute("""SELECT e.path FROM episodes e JOIN shows s ON s.id = e.show_id
                                      WHERE lower(s.title) = ? ORDER BY e.episode_index LIMIT 1""", (show.lower(),)).fetchone()
            finally:
                conn.close()
            first = real_path(row[0]) if row else None
        except sqlite3.Error:
            first = None
    if (first is None or not first.is_file()) and show and media.is_dir():
        # A channel that has never run, or a show added since: look in the folder.
        folder = next((d for d in _subdirs(media) if d.name.lower() == show.lower()), None)
        videos = sorted((video for video in (playable(f) for f in folder.iterdir()) if video is not None),
                        key=lambda f: f.name.lower()) if folder else []
        first = videos[0] if videos else None
    if first is None or not first.is_file():
        return jsonify({"ok": False, "error": "No episode of that show could be found to read."}), 404
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(first)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return jsonify({"ok": False, "error": f"Could not read {first.name}: {e}"}), 500

    def described(kind):
        tracks = []
        for stream in (s for s in streams if s.get("codec_type") == kind):
            tags = {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}
            codec = str(stream.get("codec_name") or "")
            parts = [str(tags.get("language") or "").strip(), str(tags.get("title") or "").strip()]
            detail = codec.upper()
            if kind == "audio" and stream.get("channel_layout"):
                detail += f", {stream['channel_layout']}"
            flags = [word for word, key in (("default", "default"), ("forced", "forced")) if (stream.get("disposition") or {}).get(key)]
            tracks.append({"index": len(tracks), "language": parts[0], "title": parts[1], "detail": detail,
                           "flags": flags, "usable": not (kind == "subtitle" and codec in PICTURE_SUBTITLES)})
        return tracks

    return jsonify({"ok": True, "file": first.name, "audio": described("audio"), "subtitles": described("subtitle")})


def _picture_size(ch_dir: Path) -> tuple:
    """The size a channel's fillers are made at: its picture size, or 1280x720 if it keeps each file's own."""
    import filler
    width, _, height = parse_env_file(ch_dir / ".env").get("OUTPUT_RESOLUTION", "").lower().partition("x")
    return (int(width), int(height)) if width.isdigit() and height.isdigit() else filler.DEFAULT_SIZE


@app.route("/api/channels/<name>/filler/preview", methods=["POST"])
def preview_filler(name):
    """
    One frame of a filler as it will look on air, as a PNG. Body:
    {"filler": {name, message, background, audio}} — it need not be saved.
    Drawn by FFmpeg with the same text and filters the broadcast uses
    (engine/filler.py), so there is no second version of the layout to drift.
    """
    import filler
    ch_dir = get_channel_dir(name)
    try:
        definition = schedule_config.sm.normalize({"filler": [access.json_object().get("filler") or {}]})["fillers"][0]
    except schedule_config.ScheduleError as e:
        return jsonify({"ok": False, "error": f"{e}."}), 400
    size = _picture_size(ch_dir)
    work = Path(tempfile.mkdtemp(prefix="tvv-filler-"))
    try:
        result = subprocess.run(filler.still_command(definition, ch_dir, work, "preview.png", size), cwd=str(work),
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        picture = work / "preview.png"
        if result.returncode != 0 or not picture.exists():
            reason = (result.stderr.strip().splitlines() or ["FFmpeg made no picture"])[-1]
            return jsonify({"ok": False, "error": f"Could not draw the preview: {reason}"}), 400
        response = app.response_class(picture.read_bytes(), mimetype="image/png")
        response.headers["Cache-Control"] = "no-store"
        return response
    except (OSError, subprocess.SubprocessError) as e:
        return jsonify({"ok": False, "error": f"Could not draw the preview: {e}"}), 500
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.route("/api/channels/<name>/schedule/dry-run", methods=["POST"])
def dry_run_schedule(name):
    """
    Try a schedule without broadcasting: what would it play, and why?

    Body: {"form": the editor's form (need not be saved), or omit for the
           saved schedule; "picks": how many; "fresh": start as a new
           channel instead of from its history; "seed": repeat a run}

    Nothing about the channel is changed: the engine works on a scratch copy
    of its database (see engine/schedule.py, dry_run).
    """
    from schedule import dry_run
    ch_dir = get_channel_dir(name)
    data = access.json_object()
    try:
        previous = _saved_config(ch_dir)
    except ValueError as e:
        previous = {}
        if "form" not in data:
            return jsonify({"ok": False, "error": str(e)}), 400

    if isinstance(data.get("form"), dict):
        checked = _check_form(data["form"], previous, {"unavailable": True})
        if checked["errors"]:
            return jsonify({"ok": False, "error": " ".join(checked["errors"])}), 400
        text = schedule_config.dump(checked["config"])
    else:
        text = schedule_config.dump(previous)

    db_path, scratch = Supervisor.db_path(ch_dir), None
    try:
        if not db_path.exists():
            # A channel that has never run has no database yet. Build a
            # throwaway one from its media folder so it can still be tried.
            db_path, scratch = _scratch_library(ch_dir)
            if db_path is None:
                return jsonify({"ok": False, "error": "The media folder isn't available, so there is nothing to try the schedule against."}), 400
        seed = data.get("seed")
        start = None
        if data.get("start"):
            # "2026-10-09T21:00", in this machine's own time — as the form's date-and-time box gives it.
            try:
                start = time.mktime(time.strptime(str(data["start"])[:16], "%Y-%m-%dT%H:%M"))
            except (ValueError, OverflowError):
                return jsonify({"ok": False, "error": "The start time should look like 2026-10-09T21:00."}), 400
        try:
            picks = min(500, max(1, int(data.get("picks") or 30)))     # the form offers up to 120
        except (TypeError, ValueError):
            picks = 30
        result = dry_run(text, str(db_path), picks=picks, fresh=bool(data.get("fresh")),
                         seed=seed if isinstance(seed, int) else random.randrange(1_000_000), start=start)
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    return jsonify({"ok": True, **result})


def _scratch_library(ch_dir: Path):
    """A temporary database holding a scan of the channel's media folder: (path, folder to delete)."""
    from init_db import init_db
    from scanner import scan_media
    from ingest import ingest_scan_results
    env = parse_env_file(ch_dir / ".env")
    media = Path(env.get("MEDIA_PATH", ""))
    if not env.get("MEDIA_PATH") or not media.is_dir():
        return None, None
    intermissions = next((d.name for d in _subdirs(media) if d.name.lower() == "intermissions"),
                         env.get("INTERMISSION_DIR", "intermissions"))
    scratch = Path(tempfile.mkdtemp(prefix="tvv-library-"))
    db_path = scratch / "staging.db"
    init_db(str(db_path))
    ingest_scan_results(scan_media(media, intermissions), str(db_path))
    return db_path, scratch


# =============================================================================
# API ROUTES — Tunnel
# =============================================================================
# Start, stop and set up the optional Cloudflare tunnel. See tunnel.py.

@app.route("/api/tunnel", methods=["GET"])
def tunnel_status():
    return jsonify({
        **tunnel.status(),
        "autostart":   app_settings.load_file()["tunnel_autostart"],
        "viewer_port": VIEWER_PORT,
        "public_url":  PUBLIC_URL,
        "log":         tunnel.log_tail(40),
    })


@app.route("/api/tunnel", methods=["PUT"])
def tunnel_setup():
    """Save the token and/or the start-with-TVV-Man choice."""
    data = access.json_object()
    token = str(data.get("token", "")).strip()
    try:
        if token:
            if len(token) < 40 or " " in token or not one_line(token):
                return jsonify({"ok": False, "error": "That doesn't look like a tunnel token — copy the whole token from the Cloudflare dashboard."}), 400
            update_env_file(TUNNEL_ENV_PATH, {TUNNEL_TOKEN_KEY: token})
        if "autostart" in data:
            saved = app_settings.load_file()
            saved["tunnel_autostart"] = bool(data["autostart"])
            app_settings.save(saved)
    except (OSError, ValueError) as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True})


@app.route("/api/tunnel/<action>", methods=["POST"])
def tunnel_action(action):
    if action not in ("start", "stop"):
        abort(404, description="Unknown tunnel action")
    return jsonify(tunnel.start() if action == "start" else tunnel.stop())


# =============================================================================
# API ROUTES — Channel Settings Form
# =============================================================================
# The everyday settings from a channel's .env, as a form. The .env stays the
# source of truth and the text editor in the Settings tab still edits it
# directly; the form changes only the lines it knows about and leaves every
# other line, and all the comments, exactly as they were.

RESOLUTIONS = ("1280x720", "1920x1080", "854x480", "")
ENCODERS    = ("libx264", "h264_qsv", "h264_vaapi")
PRESETS     = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow")

# Form field -> (.env key, default when the line is absent)
CHANNEL_FIELDS = {
    "media_path":        ("MEDIA_PATH", ""),
    "gap_between_files": ("GAP_BETWEEN_FILES", "0"),
    "output_resolution": ("OUTPUT_RESOLUTION", ""),
    "video_encoder":     ("VIDEO_ENCODER", "libx264"),
    "video_preset":      ("VIDEO_PRESET", "veryfast"),
    "video_crf":         ("VIDEO_CRF", "23"),
    "hls_max_bitrate":   ("HLS_MAX_BITRATE", ""),
    "autostart":         ("AUTOSTART", ""),
    "read_all_lengths":  ("READ_ALL_LENGTHS", ""),
    "watermark":          ("WATERMARK", ""),
    "watermark_position": ("WATERMARK_POSITION", "top-right"),
    "watermark_size":     ("WATERMARK_SIZE", "12"),
    "watermark_opacity":  ("WATERMARK_OPACITY", "0.7"),
    "watermark_start":    ("WATERMARK_START", "0"),
    "watermark_end_before": ("WATERMARK_END_BEFORE", "0"),
    "watermark_on":       ("WATERMARK_ON", "shows"),
    "watermark_fade":     ("WATERMARK_FADE", "0"),
}
WATERMARK_POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")


def picture_size_ok(text: str) -> bool:
    """WIDTHxHEIGHT, from 16x16 to 8K: a huge size would have every encode ask for gigabytes."""
    import re
    match = re.fullmatch(r"(\d{2,4})x(\d{2,4})", text)
    return bool(match) and 16 <= int(match[1]) <= 7680 and 16 <= int(match[2]) <= 4320


def one_line(value: str) -> bool:
    """
    May this go into a .env as a value? A line break would start a line of
    its own: any setting at all, including ones an account may not change
    and ones the broadcaster's environment obeys (LD_PRELOAD).
    """
    return not any(c in value for c in "\r\n\x00")


def update_env_text(text: str, changes: dict) -> str:
    """
    Set KEY=value lines in .env text, touching nothing else.

    For each key: an existing "KEY=..." line is rewritten in place. Failing
    that, a commented-out example ("# KEY=...") is replaced, so the value
    lands next to the comment that explains it. Failing that, the line is
    added at the end.
    """
    import re
    for key, value in changes.items():
        if not one_line(f"{key}{value}"):
            raise ValueError(f"{key}: a setting can't contain a line break")
    lines = text.splitlines()
    for key, value in changes.items():
        new_line = f"{key}={value}"
        live = [i for i, line in enumerate(lines) if re.match(rf"\s*{re.escape(key)}\s*=", line)]
        example = [i for i, line in enumerate(lines) if re.match(rf"\s*#\s*{re.escape(key)}\s*=", line)]
        if live:
            lines[live[0]] = new_line
            for extra in reversed(live[1:]):      # a key set twice: keep one
                del lines[extra]
        elif example:
            lines[example[0]] = new_line
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(new_line)
    # Keep the file's own line endings (files made on Windows use \r\n);
    # otherwise every line would count as changed.
    newline = "\r\n" if "\r\n" in text else "\n"
    return newline.join(lines) + newline


def update_env_file(path: Path, changes: dict):
    """
    update_env_text applied to a file. Read and written with newline=""
    so Python leaves the line endings alone — its default is to turn
    Windows \r\n into \n on reading, which would rewrite the whole file.
    """
    text = ""
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            text = f.read()
    new_text = update_env_text(text, changes)         # refuses a bad value before the file is touched
    # These files hold secrets (the tunnel token, a stream key): this user
    # only from the moment they exist, like users.json. No effect on
    # Windows, where the profile folder already is.
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", newline="", encoding="utf-8") as f:
        f.write(new_text)
    try:
        os.chmod(path, 0o600)                           # a file made before this rule
    except OSError:
        pass


def _wants_autostart(env: dict) -> bool:
    return _flag(env, "AUTOSTART")


AUTOSTART_RETRY_EVERY = 30        # seconds
AUTOSTART_RETRY_FOR   = 15 * 60   # give up after this long


def start_autostart_channels():
    """
    Start every channel whose settings say AUTOSTART=yes. Called once when
    TVV Man starts, so that after a reboot (with TVV Man itself set to start
    with the machine) the channels come back without anyone pressing Start.

    A channel that can't start yet is tried again every half minute for a
    quarter of an hour: after a reboot, an external or network drive often
    appears a little after the desktop does. The other channels don't wait
    for it.
    """
    def attempt(name: str) -> bool:
        ch_dir = next((Path(ch["dir"]) for ch in discover_channels() if ch["name"] == name), None)
        if ch_dir is None:
            return True                                   # deleted meanwhile: nothing to do
        env = parse_env_file(ch_dir / ".env")
        if not _wants_autostart(env) or supervisor.status(name)["status"] == "running":
            return True                                   # turned off, or started by hand
        result = supervisor.start(name, ch_dir, env)
        logger.info(f"  Autostart {name}: {result['stdout'] or result['stderr']}")
        return result["ok"]

    waiting = [ch["name"] for ch in discover_channels()
               if _wants_autostart(parse_env_file(Path(ch["dir"]) / ".env")) and not attempt(ch["name"])]

    def keep_trying():
        remaining, deadline = list(waiting), time.time() + AUTOSTART_RETRY_FOR
        while remaining and time.time() < deadline:
            time.sleep(AUTOSTART_RETRY_EVERY)
            remaining = [name for name in remaining if not attempt(name)]
        for name in remaining:
            logger.warning(f"  Autostart {name}: still can't start after {AUTOSTART_RETRY_FOR // 60} minutes — left stopped")

    if waiting:
        threading.Thread(target=keep_trying, daemon=True).start()


@app.route("/api/channels/<name>/settings", methods=["GET"])
def get_channel_settings(name):
    ch_dir = get_channel_dir(name)
    env = parse_env_file(ch_dir / ".env")
    values = {field: env.get(key, default) for field, (key, default) in CHANNEL_FIELDS.items()}
    values["autostart"] = _wants_autostart(env)
    values["read_all_lengths"] = _flag(env, "READ_ALL_LENGTHS")
    return jsonify({
        "ok": True, "values": values,
        "images": _page_images(ch_dir), "folder": str(ch_dir),
        "output_mode": output_mode(env),
        "media_found": bool(values["media_path"]) and Path(values["media_path"]).is_dir(),
        "running": bool(supervisor) and supervisor.status(name)["status"] == "running",
    })


@app.route("/api/channels/<name>/settings", methods=["PUT"])
def set_channel_settings(name):
    """Save the form's values into the channel's .env."""
    import re
    ch_dir = get_channel_dir(name)
    data = access.json_object()
    problems, changes = [], {}

    media = str(data.get("media_path", "")).strip()
    if not media:
        problems.append("Media folder can't be empty.")
    elif not one_line(media):
        problems.append("The media folder can't contain a line break.")
    if media and not access.media_allowed(media) and media != parse_env_file(ch_dir / ".env").get("MEDIA_PATH", ""):
        problems.append("That media folder isn't one this account may use.")
    changes["MEDIA_PATH"] = media

    try:
        gap = float(data.get("gap_between_files", 0) or 0)
        if not 0 <= gap <= 60:
            raise ValueError
        changes["GAP_BETWEEN_FILES"] = f"{gap:g}"
    except (TypeError, ValueError):
        problems.append("Gap between files must be a number of seconds from 0 to 60.")

    resolution = str(data.get("output_resolution", "")).strip()
    if resolution and not picture_size_ok(resolution):
        problems.append("Picture size must look like 1280x720, at most 7680x4320, or be empty.")
    changes["OUTPUT_RESOLUTION"] = resolution

    encoder = str(data.get("video_encoder", "libx264"))
    if encoder not in ENCODERS:
        problems.append("Unknown video encoder.")
    changes["VIDEO_ENCODER"] = encoder

    preset = str(data.get("video_preset", "veryfast"))
    if preset not in PRESETS:
        problems.append("Unknown encoding speed.")
    changes["VIDEO_PRESET"] = preset

    try:
        crf = int(data.get("video_crf", 23))
        if not 15 <= crf <= 35:
            raise ValueError
        changes["VIDEO_CRF"] = str(crf)
    except (TypeError, ValueError):
        problems.append("Quality must be a whole number from 15 to 35.")

    watermark = str(data.get("watermark", "")).strip()
    if watermark and watermark not in _page_images(ch_dir):
        problems.append(f"Watermark '{watermark}' is not an image in the channel folder.")
    changes["WATERMARK"] = watermark

    position = str(data.get("watermark_position", "top-right"))
    if position not in WATERMARK_POSITIONS:
        problems.append("Unknown watermark corner.")
    changes["WATERMARK_POSITION"] = position

    try:
        size = float(data.get("watermark_size", 12))
        opacity = float(data.get("watermark_opacity", 0.7))
        if not (2 <= size <= 50 and 0.05 <= opacity <= 1):
            raise ValueError
        changes["WATERMARK_SIZE"], changes["WATERMARK_OPACITY"] = f"{size:g}", f"{opacity:g}"
    except (TypeError, ValueError):
        problems.append("Watermark size must be 2 to 50 (percent) and opacity 0.05 to 1.")

    try:
        appear, leave = float(data.get("watermark_start", 0) or 0), float(data.get("watermark_end_before", 0) or 0)
        if not (0 <= appear <= 3600 and 0 <= leave <= 3600):
            raise ValueError
        fade = float(data.get("watermark_fade", 0) or 0)
        if not 0 <= fade <= 10:
            raise ValueError
        changes["WATERMARK_START"], changes["WATERMARK_END_BEFORE"] = f"{appear:g}", f"{leave:g}"
        changes["WATERMARK_FADE"] = f"{fade:g}"
    except (TypeError, ValueError):
        problems.append("The watermark's appear and leave times must be seconds, 0 to 3600, and its fade 0 to 10.")
    changes["WATERMARK_ON"] = "all" if data.get("watermark_on") == "all" else "shows"

    changes["AUTOSTART"] = "yes" if data.get("autostart") in (True, "yes", "true", "1", "on") else "no"
    changes["READ_ALL_LENGTHS"] = "yes" if data.get("read_all_lengths") in (True, "yes", "true", "1", "on") else "no"

    ceiling = str(data.get("hls_max_bitrate", "")).strip().lower()
    if ceiling and not re.fullmatch(r"[1-9]\d{2,5}k", ceiling):
        problems.append("Data limit must look like 4000k, or be empty for no limit.")
    changes["HLS_MAX_BITRATE"] = ceiling

    if problems:
        return jsonify({"ok": False, "error": " ".join(problems)}), 400

    # What an account isn't allowed to change stays exactly as it is saved.
    if access.limited():
        changes.pop("AUTOSTART", None)        # starting with TVV Man is the administrator's decision
    if not access.may("may_watermark"):
        for key in [k for k in changes if k.startswith("WATERMARK")]:
            del changes[key]

    env_path = ch_dir / ".env"
    try:
        update_env_file(env_path, changes)
    except (OSError, ValueError) as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "media_found": Path(media).is_dir()})


# =============================================================================
# API ROUTES — Viewer Page
# =============================================================================
# What a channel's public page says and looks like.
#
#   <channel>/page.json  the words and pictures: title, tagline, description,
#                        banner image, accent colour, link buttons. Edited
#                        with the Page form. Missing = sensible defaults.
#   <channel>/page.html  optional. The channel's own layout, replacing the
#                        master viewer.html for this channel only.
#
# Text lives in page.json rather than in the HTML so that changing a
# description never means editing markup, and so the master layout can be
# improved without touching what any channel says.

PAGE_IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
PAGE_DEFAULTS = {"title": "", "tagline": "", "description": "", "banner": "", "accent": "", "links": []}


def _inert(response):
    """
    A file from a channel's folder is shown, never run. An SVG picture can
    carry script, and opened on its own it would run as part of the site
    that sent it: on the console's port, with the rights of whoever opened
    it. "sandbox" stops that; pictures shown in a page are unaffected.
    Never stored on the way: a cache such as Cloudflare's would keep the
    file with the headers it first had, and go on serving it without these.
    """
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
    return response


def load_page_settings(name: str, ch_dir: Path) -> dict:
    settings = dict(PAGE_DEFAULTS, channel=name)
    try:
        saved = json.loads((ch_dir / "page.json").read_text(encoding="utf-8"))
        settings.update({k: v for k, v in saved.items() if k in PAGE_DEFAULTS})
    except (OSError, ValueError):
        pass
    settings["title"] = settings["title"] or name   # a page always has a title
    return settings


def _page_images(ch_dir: Path) -> list:
    return sorted(f.name for f in ch_dir.iterdir() if f.is_file() and f.suffix.lower() in PAGE_IMAGE_TYPES)


@app.route("/api/channels/<name>/page", methods=["GET"])
def get_page(name):
    ch_dir = get_channel_dir(name)
    custom = ch_dir / "page.html"
    return jsonify({
        "ok":       True,
        "settings": load_page_settings(name, ch_dir),
        "images":   _page_images(ch_dir),
        "folder":   str(ch_dir),
        "custom_layout": custom.exists(),
        "layout":   custom.read_text(encoding="utf-8") if custom.exists() else "",
    })


@app.route("/api/channels/<name>/page", methods=["PUT"])
def set_page(name):
    """Save the page's words and pictures (page.json)."""
    import re
    ch_dir = get_channel_dir(name)
    data = access.json_object()
    problems = []

    clean = {k: str(data.get(k, "")).strip() for k in ("title", "tagline", "description", "banner", "accent")}
    if clean["banner"] and clean["banner"] not in _page_images(ch_dir):
        problems.append(f"Banner '{clean['banner']}' is not an image in the channel folder.")
    if clean["accent"] and not re.fullmatch(r"#[0-9a-fA-F]{6}", clean["accent"]):
        problems.append("Accent colour must look like #7c6ee6.")

    clean["links"] = []
    for link in data.get("links") if isinstance(data.get("links"), list) else []:
        if not isinstance(link, dict):
            continue
        label, url = str(link.get("label", "")).strip(), str(link.get("url", "")).strip()
        if not label and not url:
            continue
        if not label or not url.startswith(("http://", "https://", "/")):
            problems.append(f"Button '{label or url}' needs a label and an address starting with http://, https:// or /")
        clean["links"].append({"label": label, "url": url})

    if problems:
        return jsonify({"ok": False, "error": " ".join(problems)}), 400
    try:
        (ch_dir / "page.json").write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True})


@app.route("/api/channels/<name>/page/layout", methods=["PUT", "POST", "DELETE"])
def page_layout(name):
    """
    The channel's own layout (page.html).
      POST    start one, as a copy of the master viewer.html
      PUT     save edited HTML: {"html": "..."}
      DELETE  go back to the master layout (the file is kept as page.html.bak)
    """
    custom = get_channel_dir(name) / "page.html"
    try:
        if request.method == "POST":
            if not custom.exists():
                custom.write_text(VIEWER_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
        elif request.method == "PUT":
            html = access.json_object().get("html", "")
            if 'id="video"' not in html:
                return jsonify({"ok": False, "error": 'The page must keep the <video id="video"> element — the player needs it.'}), 400
            custom.write_text(html, encoding="utf-8")
        elif custom.exists():
            custom.replace(custom.with_suffix(".html.bak"))
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "custom_layout": custom.exists(),
                    "layout": custom.read_text(encoding="utf-8") if custom.exists() else ""})


# =============================================================================
# API ROUTES — Play History
# =============================================================================
# What each channel has already played lives in its own database
# (data/broadcaster/staging.db): one "played" mark per episode. These routes
# let the console show and change those marks. The broadcaster reads the
# marks fresh every time it picks the next episode, so a change here takes
# effect at the channel's next pick, with no restart.
#
# Nothing here touches the episode that is on air right now.

def _history_db(ch_dir: Path):
    """Open a channel's database, or abort with a message if there isn't one yet."""
    import sqlite3
    db_path = Supervisor.db_path(ch_dir)
    if not db_path.exists():
        abort(404, description="This channel has no history yet — start it once so it can scan the media folder.")
    conn = sqlite3.connect(db_path, timeout=5)   # wait briefly if the broadcaster is writing
    conn.row_factory = sqlite3.Row
    return conn


@app.errorhandler(404)
def _not_found(error):
    # JSON, so the page can show the reason instead of failing to parse HTML.
    return jsonify({"ok": False, "error": error.description}), 404


@app.route("/api/channels/<name>/history")
def history(name):
    """
    The channel's shows and intermission groups with how much of each has
    played. Each carries `active`: whether the running order, as it stands
    in shows.yaml right now, can ever play it. Read fresh on every call, so
    the answer follows edits to the schedule.
    """
    ch_dir = get_channel_dir(name)
    yaml_path = ch_dir / "shows.yaml"
    try:
        config = schedule_config.load(yaml_path.read_text(encoding="utf-8")) if yaml_path.exists() else {}
    except ValueError:
        config = {}
    settings = {str(k).lower(): (v if isinstance(v, dict) else {}) for k, v in (config.get("shows") or {}).items()}
    in_use = schedule_config.active_shows(config)
    configured_types = {str(k).lower() for k in (config.get("intermissions") or {})}

    conn = _history_db(ch_dir)
    try:
        shows = []
        for row in conn.execute("""
            SELECT s.id, s.title, COUNT(e.id) AS total, COALESCE(SUM(e.played), 0) AS played
            FROM shows s LEFT JOIN episodes e ON e.show_id = s.id
            GROUP BY s.id ORDER BY LOWER(s.title)
        """):
            if row["title"].lower() not in settings:
                continue   # in the media library, but not on this channel
            mode = settings[row["title"].lower()].get("playback_mode", "sequential")
            next_up = None
            if mode == "sequential":
                unplayed = "SELECT episode_title FROM episodes WHERE show_id = ? AND played = 0"
                nxt = None
                try:
                    each = schedule_config.sm.staggered(schedule_config.sm.parse_repeat(
                        settings[row["title"].lower()].get("reset_episodes_after")))
                except schedule_config.ScheduleError:
                    each = None
                if each:
                    # Each on its own: the show carries on from the episode played
                    # last, as the broadcaster does (engine/schedule.py, _episode_choices).
                    try:
                        nxt = conn.execute(unplayed + """ AND episode_index > COALESCE((SELECT episode_index FROM episodes
                                              WHERE show_id = ? AND played = 1 AND played_seq IS NOT NULL
                                              ORDER BY played_seq DESC LIMIT 1), -1) ORDER BY episode_index LIMIT 1""",
                                           (row["id"], row["id"])).fetchone()
                    except Exception:
                        nxt = None          # a database the new broadcaster hasn't opened yet (no played_seq)
                nxt = nxt or conn.execute(unplayed + " ORDER BY episode_index LIMIT 1", (row["id"],)).fetchone()
                next_up = nxt["episode_title"] if nxt else None
            shows.append({"id": row["id"], "title": row["title"], "total": row["total"],
                          "played": row["played"], "mode": mode, "next_up": next_up,
                          "active": row["title"].lower() in in_use})

        # Intermission clips are grouped by type/group (the two folder
        # levels under the intermissions folder). Listed: every group the
        # running order can play, plus the rest of the configured types.
        groups = []
        for row in conn.execute("""
            SELECT g.id, g.type, g.name, COUNT(i.id) AS total, COALESCE(SUM(i.played), 0) AS played
            FROM intermission_groups g LEFT JOIN intermissions i ON i.group_id = g.id
            GROUP BY g.id ORDER BY g.type, g.name
        """):
            active = schedule_config.intermission_is_active(config, row["type"], row["name"])
            if active or row["type"] in configured_types:
                groups.append({"id": row["id"], "type": row["type"], "name": row["name"],
                               "total": row["total"], "played": row["played"], "active": active})

        # Where the running order has got to (saved each time an item airs).
        steps = len(config.get("schedule") or [])
        position = None
        try:
            saved = conn.execute("SELECT schedule_index FROM schedule_state WHERE id = 1").fetchone()
            if saved and steps:
                position = {"next_step": saved["schedule_index"] % steps + 1, "steps": steps}
        except Exception:
            pass      # channel hasn't run since this was added: no position yet

        # In use first; alphabetical within each half.
        shows.sort(key=lambda s: (not s["active"], s["title"].lower()))
        groups.sort(key=lambda g: (not g["active"], g["type"], g["name"]))
    finally:
        conn.close()

    # Rotations: for every set that steps choose from, where each candidate
    # stands. Asked of the engine itself, so this is exactly what the
    # broadcaster will see at its next pick.
    rotations = []
    try:
        from schedule import ScheduleEngine
        rotations = ScheduleEngine(str(yaml_path), str(Supervisor.db_path(ch_dir)), quiet=True).rotation_report()
    except Exception as e:
        logger.warning(f"Could not read rotations for {name}: {e}")
    return jsonify({"ok": True, "shows": shows, "groups": groups, "position": position, "rotations": rotations})


@app.route("/api/channels/<name>/history/rotation", methods=["POST"])
def history_rotation(name):
    """
    Change who has "had their turn" in a rotation.
    Body: {"pool": the rotation (from the history's "rotations"),
           "member": one candidate's key — or omit to start the whole
                     rotation afresh}

    Separate from episode marks: a show can be waiting for its next turn
    while having plenty of unplayed episodes.
    """
    data = access.json_object()
    if not data.get("pool"):
        return jsonify({"ok": False, "error": "Which rotation?"}), 400
    ch_dir = get_channel_dir(name)
    _history_db(ch_dir).close()          # 404 with a plain message if the channel has no database yet
    try:
        from schedule import ScheduleEngine
        ScheduleEngine(str(ch_dir / "shows.yaml"), str(Supervisor.db_path(ch_dir)), quiet=True).release(
            data["pool"], data.get("member") or None)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not update the rotation: {e}"}), 500
    return jsonify({"ok": True})


@app.route("/api/channels/<name>/history/group/<int:group_id>", methods=["GET", "POST"])
def history_group(name, group_id):
    """
    One intermission group's clips and their played marks.
      GET   list them
      POST  {"action": "reset" | "mark_all" | "set", "clip_id": ..., "played": ...}
    """
    conn = _history_db(get_channel_dir(name))
    try:
        if request.method == "POST":
            data = access.json_object()
            action = data.get("action")
            if action == "reset":
                conn.execute("UPDATE intermissions SET played = 0 WHERE group_id = ?", (group_id,))
            elif action == "mark_all":
                conn.execute("UPDATE intermissions SET played = 1 WHERE group_id = ?", (group_id,))
            elif action == "set":
                changed = conn.execute("UPDATE intermissions SET played = ? WHERE id = ? AND group_id = ?",
                                       (1 if data.get("played") else 0, data.get("clip_id"), group_id)).rowcount
                if not changed:
                    return jsonify({"ok": False, "error": "Clip not found"}), 404
            else:
                return jsonify({"ok": False, "error": f"Unknown action: {action}"}), 400
            conn.commit()
        rows = conn.execute("SELECT id, title, played FROM intermissions WHERE group_id = ? ORDER BY LOWER(title)",
                            (group_id,)).fetchall()
        return jsonify({"ok": True, "clips": [
            {"id": r["id"], "title": r["title"], "played": bool(r["played"])} for r in rows]})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not update history: {e}"}), 500
    finally:
        conn.close()


@app.route("/api/channels/<name>/history/<int:show_id>")
def history_episodes(name, show_id):
    """One show's episodes, in playing order, with their played marks."""
    conn = _history_db(get_channel_dir(name))
    try:
        rows = conn.execute("SELECT id, episode_index, episode_title, played FROM episodes "
                            "WHERE show_id = ? ORDER BY episode_index", (show_id,)).fetchall()
        return jsonify({"ok": True, "episodes": [
            {"id": r["id"], "number": r["episode_index"] + 1, "title": r["episode_title"], "played": bool(r["played"])}
            for r in rows]})
    finally:
        conn.close()


@app.route("/api/channels/<name>/history/<int:show_id>", methods=["POST"])
def history_change(name, show_id):
    """
    Change played marks for one show. Body: {"action": ..., "episode_id": ...}

      reset       — nothing played: the show starts over
      mark_all    — everything played
      start_from  — episode_id is next: everything before it played,
                    it and everything after not played
      set         — one episode: {"episode_id": ..., "played": true/false}
    """
    data = access.json_object()
    action = data.get("action")
    conn = _history_db(get_channel_dir(name))
    try:
        if action == "reset":
            conn.execute("UPDATE episodes SET played = 0 WHERE show_id = ?", (show_id,))
        elif action == "mark_all":
            conn.execute("UPDATE episodes SET played = 1 WHERE show_id = ?", (show_id,))
        elif action in ("start_from", "set"):
            row = conn.execute("SELECT episode_index FROM episodes WHERE id = ? AND show_id = ?",
                               (data.get("episode_id"), show_id)).fetchone()
            if not row:
                return jsonify({"ok": False, "error": "Episode not found"}), 404
            if action == "set":
                conn.execute("UPDATE episodes SET played = ? WHERE id = ?",
                             (1 if data.get("played") else 0, data["episode_id"]))
            else:
                conn.execute("UPDATE episodes SET played = (episode_index < ?) WHERE show_id = ?",
                             (row["episode_index"], show_id))
        else:
            return jsonify({"ok": False, "error": f"Unknown action: {action}"}), 400
        conn.commit()
        played, total = conn.execute("SELECT COALESCE(SUM(played), 0), COUNT(*) FROM episodes WHERE show_id = ?",
                                     (show_id,)).fetchone()
        return jsonify({"ok": True, "played": played, "total": total})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not update history: {e}"}), 500
    finally:
        conn.close()


# =============================================================================
# VIEWER — player pages and streams
# =============================================================================
# A second, separate web server on VIEWER_PORT. It can only do one thing:
# hand out player pages and stream files. That separation is the point —
# this is the port you expose to viewers or point a tunnel at, and none of
# the console's controls are reachable through it.
#
#   /                      list of channels
#   /<channel>/            player page
#   /<channel>/stream.m3u8 the HLS playlist (also usable in OBS / VLC)
#   /<channel>/*.ts        video segments

viewer = Flask("viewer")


@viewer.after_request
def _viewer_headers(response):
    # Other players (OBS browser source, a page on another site) may load
    # the stream from a different origin.
    response.headers["Access-Control-Allow-Origin"] = "*"
    return response


@viewer.route("/")
def viewer_index():
    links = "".join(
        f'<li><a href="/{quote(ch["name"])}/">{escape(ch["name"])}</a></li>'
        for ch in discover_channels() if ch["output_mode"] == "hls"
    )
    return f"<!doctype html><title>TVV-Man</title><h1>Channels</h1><ul>{links}</ul>"


@viewer.route("/_time")
def viewer_time():
    """
    The server's clock, in milliseconds. Players compare it with their own
    to cancel out a wrong clock on the viewer's device — the stream's
    timestamps are in THIS machine's time, so this is the clock that counts.
    """
    response = jsonify({"now": int(time.time() * 1000)})
    response.headers["Cache-Control"] = "no-store"
    return response


@viewer.route("/hls.min.js")
def viewer_hls_library():
    """The player's video library, served locally so nothing needs the internet."""
    response = send_file(ENGINE_DIR / "hls.min.js", mimetype="application/javascript")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@viewer.route("/<name>/")
def viewer_player(name):
    """
    A channel's page: its own page.html if it has one, otherwise the master
    viewer.html. Either way the channel's page settings (title, description,
    buttons...) are handed to the page as `window.PAGE` for it to display.
    """
    ch_dir = get_channel_dir(name)
    custom = ch_dir / "page.html"
    html = (custom if custom.exists() else VIEWER_TEMPLATE).read_text(encoding="utf-8")

    # "</" is escaped so text in the settings can never close the script tag.
    data = json.dumps(load_page_settings(name, ch_dir)).replace("</", "<\\/")
    tag = f"<script>window.PAGE = {data};</script>"
    html = html.replace("</head>", tag + "\n</head>", 1) if "</head>" in html else tag + html

    response = app.response_class(html, mimetype="text/html")
    response.headers["Cache-Control"] = "no-cache"   # edits show up on reload
    return response


_playlists = {}                      # playlist file -> (when read, its content)
_playlists_lock = threading.Lock()


def _read_playlist(path: Path):
    """
    A channel's live playlist, or None if there isn't one.

    Sent from memory rather than handed over as an open file, and read from
    disk at most a few times a second however many viewers ask. On Windows
    the broadcaster can't swap a new playlist in while anyone has the old
    one open: an open file stays open for as long as a slow viewer takes to
    receive it, and with enough viewers somebody always has it open.
    """
    with _playlists_lock:
        cached = _playlists.get(path)
        if cached and time.time() - cached[0] < 0.25:
            return cached[1]
        # It can't be opened for the instant a swap is happening either.
        # That clears in milliseconds; failing that, the last copy will do.
        for attempt in range(10):
            try:
                content = path.read_bytes()
                break
            except FileNotFoundError:
                _playlists.pop(path, None)
                return None
            except PermissionError:
                time.sleep(0.02)
        else:
            return cached[1] if cached else None
        _playlists[path] = (time.time(), content)
        return content


@viewer.route("/<name>/<path:filename>")
def viewer_stream(name, filename):
    ch_dir = get_channel_dir(name)

    # Pictures for the page (banner, logo) come straight from the channel
    # folder. Only image types, and only files directly in that folder —
    # never settings, schedules or the database.
    if filename.lower().endswith(PAGE_IMAGE_TYPES) and "/" not in filename and "\\" not in filename:
        return _inert(send_from_directory(ch_dir, filename))

    if not filename.endswith((".m3u8", ".ts")):
        abort(404)
    hls_dir = Supervisor.hls_dir(ch_dir)

    # The types are stated rather than looked up: Windows takes them from its
    # registry, where other programs put their own ideas of what ".ts" is.
    if filename.endswith(".m3u8"):
        if "/" in filename or "\\" in filename:
            abort(404)
        content = _read_playlist(hls_dir / filename)
        if content is None:
            abort(404)
        response = viewer.response_class(content, mimetype="application/vnd.apple.mpegurl")
        # It changes every second and must never be cached.
        response.headers["Cache-Control"] = "no-cache, no-store"
        return response

    # Segments never change once written.
    response = send_from_directory(hls_dir, filename, mimetype="video/mp2t")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response


def start_viewer():
    """
    Serve the viewer app on its own port, in a background thread.

    This is the port the public reaches, so it uses waitress, a web server
    built for real traffic: a fixed pool of worker threads, sensible
    timeouts, and no debugger. Flask's built-in server (used for the
    console, which only ever talks to this machine) is a development tool
    and says so itself. If waitress isn't installed we still start, on the
    built-in server, with a warning.
    """
    try:
        from waitress import create_server
    except ImportError:
        logger.warning("waitress is not installed — serving viewers with Flask's development "
                       "server. Fine for testing; run 'pip install waitress' before going public.")
        from werkzeug.serving import make_server
        server = make_server(VIEWER_HOST, VIEWER_PORT, viewer, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return

    # Each viewer makes about one short request a second (playlist, then a
    # segment), so a thread is busy only briefly; 32 threads serve far more
    # than 32 viewers. Raise VIEWER_THREADS if the log reports a queue.
    # Viewers only ever ask for things; a request body (up to 1 GB by
    # waitress's default, received before anything can refuse it) is never needed.
    server = create_server(viewer, host=VIEWER_HOST, port=VIEWER_PORT, max_request_body_size=1024,
                           threads=int(os.getenv("VIEWER_THREADS", "32")), ident="TVV Man")
    threading.Thread(target=server.run, daemon=True).start()


# =============================================================================
# MAIN
# =============================================================================

def start(background: bool = False):
    """
    Start the console and the viewer server.

    background=False — serve until interrupted. This is `python console.py`.
    background=True  — serve from a thread and return straight away. This is
                       how tvvman.py runs it, so it can open a window too.
    """
    abs_channels = channels_root()

    logger.info("=" * 60)
    logger.info("TVV Man Management Console")
    logger.info("=" * 60)
    logger.info(f"  Channels dir:     {abs_channels}")
    logger.info(f"  Engine:           {ENGINE_DIR}")
    logger.info(f"  Viewer URL:       http://{VIEWER_HOST}:{VIEWER_PORT}")
    start_viewer()
    logger.info(f"  Console URL:      http://{CONSOLE_HOST}:{CONSOLE_PORT}")
    logger.info("")

    if not abs_channels.is_dir():
        logger.warning(f"  Channels directory does not exist: {abs_channels}")
        logger.warning(f"  Create it or set CHANNELS_DIR to the correct path.")
    else:
        channels = discover_channels()
        logger.info(f"  Discovered {len(channels)} channel(s): "
                     + ", ".join(ch["name"] for ch in channels) if channels
                     else "  No channels found yet.")

    logger.info("")
    logger.info("=" * 60)

    # A plain "terminate" (closing the terminal, systemd stop, kill) skips
    # Python's exit handlers by default, which would skip stopping the
    # channels. Turn it into a normal exit so atexit runs.
    import signal, sys
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    start_autostart_channels()

    if SETTINGS.get("tunnel_autostart"):
        result = tunnel.start()
        logger.info(f"  Tunnel:           {result['stdout'] or result['stderr']}")

    # One line per web request (the page polls every few seconds, players
    # fetch a segment every second) would bury everything useful.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    # The token that marks requests from the app's own window (see access.py).
    token = access.new_app_token()
    if not background:
        logger.info(f"  Open the console: http://{CONSOLE_HOST}:{CONSOLE_PORT}/?app={token}")
        if access.enabled():
            logger.info("  (Signing in from a web browser is on: without that address, the console asks for a login.)")

    # Served by waitress, like the viewer pages: with web sign-in on, the
    # console can be reached from outside through a tunnel, and Flask's
    # built-in server is not meant for that.
    try:
        from waitress import create_server
        global _console_server
        server = _console_server = create_server(app, host=CONSOLE_HOST, port=CONSOLE_PORT, threads=8, ident="TVV Man")
        _apply_upload_ceiling()
        serve = server.run
    except ImportError:
        from werkzeug.serving import make_server
        serve = make_server(CONSOLE_HOST, CONSOLE_PORT, app, threaded=True).serve_forever
    if background:
        threading.Thread(target=serve, daemon=True).start()
        return
    try:
        serve()
    except KeyboardInterrupt:
        logger.info("Stopping…")


if __name__ == "__main__":
    start()
