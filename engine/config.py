"""
config.py — System Configuration
=================================

Reads environment variables: the channel's .env, passed to the broadcaster by
the supervisor (supervisor.py), which also sets DB_PATH, MEDIA_ROOT and the
HLS folder.
All values have sensible defaults so the system works out of the box.

WHAT LIVES HERE:
  Paths, encoding settings, output mode, timing.

WHAT DOES NOT LIVE HERE:
  Show schedules, intermission rules, reset thresholds.
  Those live in shows.yaml — the per-channel user configuration.
"""

from pathlib import Path
import os


class Config:

    # =========================================================================
    # IDENTITY
    # =========================================================================
    # Channel name — used as the RTMP stream key and in log messages.
    # Set by setup.sh; falls back to "main" for quick local testing.
    CHANNEL_NAME = os.getenv("CHANNEL_NAME", "main")

    # =========================================================================
    # DATABASE
    # =========================================================================
    # SQLite database tracking played state for this channel.
    # The supervisor puts it in the channel's data/broadcaster/ folder.
    DB_PATH = Path(os.getenv("DB_PATH", "/data/staging.db"))

    # =========================================================================
    # MEDIA PATHS
    # =========================================================================
    # Root of your media library (the channel's MEDIA_PATH, passed by the supervisor).
    MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", "/media"))

    # Name of the intermissions subdirectory inside MEDIA_ROOT.
    # Auto-detects the actual capitalization on disk (Intermissions vs intermissions).
    # Override with INTERMISSION_DIR env var if your folder has a different name.
    _intermission_default = "intermissions"
    if MEDIA_ROOT.exists():
        for _entry in MEDIA_ROOT.iterdir():
            if _entry.is_dir() and _entry.name.lower() == "intermissions":
                _intermission_default = _entry.name
                break
    INTERMISSION_DIR = os.getenv("INTERMISSION_DIR", _intermission_default)

    # Read the length of every file in the media folder ahead of time, instead
    # of only what a timed schedule needs (the channel's own shows and types).
    # Off by default: the pass competes with the encoders for the disk.
    READ_ALL_LENGTHS = os.getenv("READ_ALL_LENGTHS", "").strip().lower() in ("yes", "true", "1", "on")

    # =========================================================================
    # OUTPUT MODE
    # =========================================================================
    # "hls"  — the console's built-in viewer plays it (the default)
    # "rtmp" — push to RTMP_URL: your own RTMP server, or a streaming site
    # "srt"  — push MPEG-TS over SRT to SRT_URL (advanced)
    # Not set: rtmp if RTMP_URL is set, srt if SRT_URL is, otherwise hls
    # (console.output_mode applies the same rule).
    OUTPUT_MODE = (os.getenv("OUTPUT_MODE") or
                   ("rtmp" if os.getenv("RTMP_URL") else "srt" if os.getenv("SRT_URL") else "hls")).lower()

    # Full RTMP destination URL including stream key, for example
    # your own server:  rtmp://my-server:1935/live/CHANNEL_NAME
    # YouTube:
    #   rtmp://a.rtmp.youtube.com/live2/YOUR-STREAM-KEY
    RTMP_URL = os.getenv("RTMP_URL", "")

    # SRT streaming destination (advanced, rarely needed)
    SRT_URL = os.getenv("SRT_URL", "")

    # =========================================================================
    # VIDEO ENCODING — RTMP mode (CBR)
    # =========================================================================
    # Target video bitrate for live RTMP output.
    # The encoder aims for this value. 3000k for 1080p, 1500k for 720p.
    VIDEO_BITRATE = os.getenv("VIDEO_BITRATE", "3000k")

    # Hard ceiling on output bitrate. Set equal to VIDEO_BITRATE for true CBR.
    # The encoder will never produce bursts above this value.
    VIDEO_MAXRATE = os.getenv("VIDEO_MAXRATE", VIDEO_BITRATE)

    # Encoder buffer size. Controls how aggressively the encoder smooths
    # bitrate variation. 2× VIDEO_BITRATE is the standard recommendation.
    # Larger = smoother, more latency. Smaller = more responsive, more jitter.
    VIDEO_BUFSIZE = os.getenv("VIDEO_BUFSIZE", "")  # Calculated from bitrate if empty

    # =========================================================================
    # VIDEO ENCODING — HLS mode (CRF)
    # =========================================================================
    # CRF (Constant Rate Factor): quality setting for HLS file output.
    # Lower = better quality, larger files. Range: 0–51. 23 is the default.
    # Only used when OUTPUT_MODE=hls.
    VIDEO_CRF = int(os.getenv("VIDEO_CRF", "23"))

    # Ceiling on the video bitrate in HLS mode, e.g. "4000k". Empty = none.
    #
    # CRF aims for constant QUALITY, so busy scenes use far more data than
    # quiet ones. That is fine on a home network; when every viewer's video
    # travels up your own internet connection, the peaks are what matter.
    # With a ceiling set, quality stays as CRF asks until a scene would
    # exceed it, and only then is it held back.
    HLS_MAX_BITRATE = os.getenv("HLS_MAX_BITRATE", "")

    # =========================================================================
    # VIDEO ENCODING — shared
    # =========================================================================
    # Encoding speed preset. Faster = lower CPU usage, slightly worse quality.
    # Options: ultrafast, superfast, veryfast, faster, fast, medium, slow
    # "veryfast" is the sweet spot for live streaming — good quality, low CPU.
    VIDEO_PRESET = os.getenv("VIDEO_PRESET", "veryfast")

    # Which video encoder FFmpeg uses.
    #   "libx264"    — software, runs on the CPU. Works everywhere. Default.
    #   "h264_qsv"   — Intel Quick Sync (integrated GPU). Far lower CPU use,
    #                  which is what lets a small PC run several channels.
    #   "h264_vaapi" — Linux GPU encoding. Use this on older Intel chips
    #                  where h264_qsv fails to start, or on AMD GPUs.
    #
    # Hardware encoders have no CRF mode: they always use VIDEO_BITRATE,
    # including in HLS mode, and VIDEO_CRF is ignored.
    # Subtitle burn-in and scaling still run on the CPU either way.
    VIDEO_ENCODER = os.getenv("VIDEO_ENCODER", "libx264").lower()

    # GPU render device for h264_vaapi. Only change this on machines with
    # more than one GPU. Ignored by the other encoders.
    VAAPI_DEVICE = os.getenv("VAAPI_DEVICE", "/dev/dri/renderD128")

    # Audio bitrate. 128k is fine for TV content. Use 192k or 256k for music.
    AUDIO_BITRATE = os.getenv("AUDIO_BITRATE", "128k")

    # =========================================================================
    # OUTPUT RESOLUTION — normalize all sources to a fixed frame size
    # =========================================================================
    # When set, every file is scaled to fit this resolution before encoding,
    # with black bars added where the aspect ratio differs (never stretched).
    # This eliminates per-frame workload variation caused by mixed source
    # resolutions (480p, 720p, 1080p) hitting the encoder at different costs.
    #
    # On multi-channel setups or limited-CPU machines, that workload variation
    # causes the video encoder to intermittently fall behind the -re clock.
    # The audio encoder (much lighter) keeps pace, creating a drift between
    # the two encoder queues. When video catches up it flushes a burst, which
    # can corrupt the downstream AAC decoder state and cause audio garbling.
    #
    # Normalizing resolution makes every frame cost the same to encode —
    # no spikes, no falling behind, no bursts, no decoder corruption.
    #
    # Format: "WIDTHxHEIGHT" (e.g. "1280x720", "1920x1080")
    # Empty string (default): disabled, source resolution passed through.
    #
    # Recommended values:
    #   "1280x720"  — good balance of quality and CPU. Best for mixed content.
    #   "1920x1080" — highest quality. Use if all sources are 1080p+.
    #   ""          — disabled. Use if all sources are the same resolution.
    OUTPUT_RESOLUTION = os.getenv("OUTPUT_RESOLUTION", "")

    # =========================================================================
    # HLS OUTPUT (only used when OUTPUT_MODE=hls)
    # =========================================================================
    HLS_OUTPUT_DIR = Path(os.getenv("HLS_OUTPUT_DIR", "/app/hls_output"))
    # Length of each segment in seconds, and how many the playlist keeps.
    # Short segments matter at file transitions: a new file's first segment
    # can't be published until it is complete, and players must have enough
    # buffered to cover that wait. Shorter segments also mean lower delay
    # for viewers. 1s x 30 = a 30-second rolling window, which is also the
    # most anyone could ever rewind.
    HLS_SEGMENT_DURATION = int(os.getenv("HLS_SEGMENT_DURATION", "1"))
    HLS_PLAYLIST_SIZE = int(os.getenv("HLS_PLAYLIST_SIZE", "30"))

    # How many seconds ahead of air FFmpeg encodes (see playout.py). Being
    # ahead is what makes one file follow another without a break. 0 turns
    # it off: files are encoded in real time and there is a short hold at
    # each file change. It is turned off automatically on FFmpeg older than
    # 6.1, which lacks the option this needs.
    HLS_ENCODE_AHEAD = int(os.getenv("HLS_ENCODE_AHEAD", "30") or 0)

    # =========================================================================
    # TIMING
    # =========================================================================
    # Seconds to pause after an episode finishes before starting the next.
    # During this pause, nginx-rtmp's drop_idle_publisher holds the last frame
    # for OBS subscribers. Keep this well under 15s (the hold window).
    #
    # 0.5s is enough for FFmpeg to exit, probe the next file, and start.
    # Increase to 1-2s if you want a visible "between programs" pause.
    DELAY_AFTER_EPISODE = float(os.getenv("DELAY_AFTER_EPISODE", "0.5"))

    # =========================================================================
    # GAP BETWEEN FILES — a beat of black between programmes
    # =========================================================================
    # Seconds of black picture and silence shown before every show and
    # intermission, like the brief dip to black between programmes on
    # broadcast TV. 0 (the default) cuts straight from one file to the next.
    #
    # This is part of the stream itself — viewers see it — unlike the DELAY_
    # settings above/below, which only make the broadcaster wait and add
    # nothing to the picture.
    GAP_BETWEEN_FILES = float(os.getenv("GAP_BETWEEN_FILES", "0") or 0)

    # =========================================================================
    # WATERMARK — a logo in the corner of the picture
    # =========================================================================
    # An image file drawn over the programme, like a channel
    # logo ("bug") on broadcast TV. Empty = none. A file name on its own is
    # looked for in the channel's folder. PNG or WebP with a transparent
    # background works best.
    WATERMARK = os.getenv("WATERMARK", "")

    # Which corner: top-left, top-right, bottom-left, bottom-right.
    WATERMARK_POSITION = os.getenv("WATERMARK_POSITION", "top-right")

    # Width of the logo as a percentage of the picture's width. Needs
    # OUTPUT_RESOLUTION to be set; without it the logo is drawn at the
    # image's own size.
    WATERMARK_SIZE = float(os.getenv("WATERMARK_SIZE", "12") or 12)

    # How solid the logo is: 1 = fully solid, 0.5 = half see-through.
    WATERMARK_OPACITY = float(os.getenv("WATERMARK_OPACITY", "0.7") or 0.7)

    # When the logo is on screen within each file: it appears this many
    # seconds in, and leaves this many seconds before the end. 0 and 0 = the
    # whole file.
    WATERMARK_START = float(os.getenv("WATERMARK_START", "0") or 0)
    WATERMARK_END_BEFORE = float(os.getenv("WATERMARK_END_BEFORE", "0") or 0)

    # Seconds the logo takes to fade in when it appears and out before it
    # leaves. 0 = it switches on and off.
    WATERMARK_FADE = float(os.getenv("WATERMARK_FADE", "0") or 0)

    # What gets the logo: "shows" (episodes only) or "all" (intermissions
    # too). Fillers never do.
    WATERMARK_ON = (os.getenv("WATERMARK_ON", "shows") or "shows").strip().lower()

    # Same pause after an intermission.
    DELAY_AFTER_INTERMISSION = float(os.getenv("DELAY_AFTER_INTERMISSION", "0.5"))

    # =========================================================================
    # LOGGING
    # =========================================================================
    # DEBUG, INFO, WARNING, ERROR
    # INFO is the right default — shows what's playing without overwhelming output.
    # Set to DEBUG to see FFmpeg command details and database queries.
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")


# Singleton — import this instance everywhere
config = Config()
