"""
main.py — Broadcast Loop (Direct RTMP)
========================================

Entry point. Orchestrates per-file playback:

  HLS (default):  per-file FFmpeg, encoding ahead → playout.py → stream.m3u8
                  → the console's viewer → browsers
  RTMP / SRT:     per-file FFmpeg → your own server (RTMP_URL / SRT_URL)

Architecture:
  Each media file gets its own FFmpeg process that encodes and pushes
  directly to nginx-rtmp. Between files, nginx-rtmp's drop_idle_publisher
  (15s) holds the last frame for OBS subscribers so they never see a
  disconnect.

  No relay process. No intermediate RTMP hops. One encoder, one
  destination. The simplest possible pipeline.

Flow:
  1. Initialize database and scan media
  2. Play files one at a time:
     - Probe file for metadata
     - Encode + push to RTMP (encoder blocks until done)
     - Brief delay for transition feel
     - Start next file
  3. Handle signals for live control

SIGNAL HANDLING:
  SIGUSR1  — rescan media library
  SIGUSR2  — pause at current position
  SIGWINCH — resume from paused position
  SIGHUP   — skip current item
  SIGRTMIN — restart current item from beginning

CRASH RECOVERY:
  Playback position is saved every 10 seconds. If the broadcaster crashes,
  the next startup detects incomplete playback and can resume from the
  last saved position.
"""

import sys
import os
import time
import signal
import logging
import threading
from pathlib import Path

from scanner import scan_media, real_path
from ingest import ingest_scan_results, rebase_media_paths
from init_db import init_db
from schedule import ScheduleEngine
from ffmpeg_controller import FFmpegController, choose_track, without_key
from config import config
import durations
import filler

# =========================================================================
# LOGGING
# =========================================================================
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL),
    format="%(asctime)s  %(name)-20s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# =========================================================================
# SIGNAL FLAGS
# =========================================================================
# Set by signal handlers, checked by broadcast loop.
# threading.Event.set() is async-signal-safe.
_rescan_requested  = threading.Event()
_pause_requested   = threading.Event()
_resume_requested  = threading.Event()
_skip_requested    = threading.Event()
_restart_requested = threading.Event()


# =========================================================================
# SIGNAL HANDLERS
# =========================================================================

def handle_rescan(signum, frame):
    """SIGUSR1 — trigger media rescan between episodes."""
    _rescan_requested.set()

def handle_pause(signum, frame):
    """SIGUSR2 — pause current file at current position."""
    _pause_requested.set()

def handle_resume(signum, frame):
    """SIGWINCH — resume from paused position."""
    _resume_requested.set()

def handle_skip(signum, frame):
    """SIGHUP — skip to next schedule item immediately."""
    _skip_requested.set()

def handle_restart(signum, frame):
    """SIGRTMIN — restart current file from beginning."""
    _restart_requested.set()


# =========================================================================
# CONTROL COMMANDS (stdin)
# =========================================================================
# The same controls as the signals above, as plain words on stdin, one per
# line. Signals only exist on Unix; a pipe works on every platform, so this
# is what the supervisor uses on every platform.

COMMANDS = {
    "rescan":       _rescan_requested,
    "pause":        _pause_requested,
    "resume":       _resume_requested,
    "skip":         _skip_requested,
    "restart-file": _restart_requested,
}

def _read_commands():
    """Background thread: turn stdin lines into the event flags above."""
    try:
        for line in sys.stdin:
            command = line.strip().lower()
            if command == "stop":
                break
            event = COMMANDS.get(command)
            if event:
                logger.info(f"Command received: {command}")
                event.set()
            elif command:
                logger.warning(f"Unknown command ignored: {command}")
        else:
            # stdin closed without a "stop". Under the console that means the
            # console itself is gone, so shut down rather than broadcast
            # unattended. Run by hand (no TVV_SUPERVISED), carry on.
            if os.getenv("TVV_SUPERVISED") != "1":
                return
            logger.warning("Console closed — shutting down")
    except Exception as e:
        logger.warning(f"Command reader stopped: {e}")
        return

    # Deliver Ctrl+C to the main thread: the broadcast loop already handles
    # KeyboardInterrupt by stopping FFmpeg cleanly.
    signal.raise_signal(signal.SIGINT)


# =========================================================================
# RESCAN HELPER
# =========================================================================

def fill_lengths(schedule):
    """
    Read lengths ahead of time — but only where they are needed.

    `durations` keeps it to a channel with a timed schedule, and to the shows
    and intermission types that channel uses. Timed schedules only run in HLS
    mode, so an RTMP/SRT channel has no use for the lengths at all. The
    channel's "read all lengths" setting overrides both limits: the whole
    library is measured, whatever the schedule.
    """
    everything = config.READ_ALL_LENGTHS
    durations.fill_in_background(str(config.DB_PATH),
                                 None if everything else (schedule.model if HLS else None),
                                 everything=everything)


def do_rescan(schedule):
    """Perform media rescan. Called from broadcast loop, not signal handler."""
    logger.info("=" * 60)
    logger.info("RESCAN TRIGGERED")
    logger.info("=" * 60)

    try:
        scan_result = scan_media(config.MEDIA_ROOT, config.INTERMISSION_DIR)
        if not scan_result["shows"] and not scan_result["intermissions"]:
            # A drive that has dropped out looks exactly like an empty folder.
            # Taking that at its word would forget every show and what it has played.
            logger.error(f"Rescan found nothing in {config.MEDIA_ROOT} — is the drive connected? "
                         "The library is left as it was.")
            return
        ingest_scan_results(scan_result, str(config.DB_PATH))
        fill_lengths(schedule)

        show_count    = len(scan_result["shows"])
        episode_count = sum(len(eps) for eps in scan_result["shows"].values())
        inter_count   = len(scan_result["intermissions"])
        logger.info(
            f"Rescan complete: {show_count} shows, "
            f"{episode_count} episodes, {inter_count} intermissions"
        )

    except Exception as e:
        logger.error(f"Rescan failed: {e}", exc_info=True)

    logger.info("=" * 60)


# =========================================================================
# PLAYBACK — get an item ready, then put it on air
# =========================================================================
# Two steps, because in HLS mode they happen at different times: the next
# item is made ready (probed, encoding started) shortly BEFORE the current
# one finishes, so it can follow without a break. In RTMP/SRT mode nothing
# can start early — "ready" there just means probed.

HLS = config.OUTPUT_MODE == "hls"

MAX_FAILURES_IN_A_ROW = 5

# Extra seconds made for a filler that stops at a set time (see ready_filler).
FILLER_SPARE = 8

# Exit code meaning "restarting me won't help". The console's supervisor
# leaves the channel stopped instead of starting it again (see supervisor.py).
EXIT_GAVE_UP = 3


def ready_item(encoder: FFmpegController, schedule: ScheduleEngine, item: dict,
               resume_offset: float = 0.0, apply_overrides: bool = True):
    """
    Work out everything needed to play a schedule item and, in HLS mode,
    start encoding it. Returns a "job" dict, or None if the item can't be
    played (missing/unreadable file — it is marked played so the schedule
    moves past it).
    """
    if item["type"] == "filler":
        return ready_filler(encoder, schedule, item)
    show_config = {}
    if item["type"] == "episode":
        media = item["episode"]
        # The show's settings as they are NOW, not as they were when this
        # episode was picked: a change of sound or subtitle track then takes
        # effect on Restart File, and on an episode picked before the change.
        schedule._check_reload()          # read shows.yaml again if it has been saved since
        show_config = schedule.get_show_config(media.get("show_title") or "") or item.get("show_config", {})
        audio_track = show_config.get("audio_track", 0)
        subtitle_track = show_config.get("subtitle_track", -1)
    else:
        media = item["intermission"]
        if not media:
            logger.warning("No intermission available — moving to next item")
            return None
        audio_track, subtitle_track = 0, -1

    path = real_path(media["path"])      # the file itself, or what a shortcut points to
    try:
        if not path.is_file():
            # Renamed, moved or deleted since the last scan. Rescanning drops
            # it from the library, so it isn't picked again.
            _rescan_requested.set()
            raise FileNotFoundError("the file is no longer there (renamed, moved or deleted?) — rescanning the media folder")
        found = encoder.probe(path)
        if not found["video_streams"]:
            # A sound-only file (often the leftover audio half of a video
            # download) would only make FFmpeg fail on air.
            raise RuntimeError("it has no picture, only sound")
        duration = found["duration"]
        if duration > 0:
            durations.store(str(config.DB_PATH), item["type"], media["id"], duration)
        # Tracks chosen by name are looked up in THIS file, whose tracks may
        # be in a different order from the episode they were chosen in.
        for what, key, streams in (("sound", "audio", found["audio_streams"]), ("subtitle", "subtitle", found["subtitle_streams"])):
            number = audio_track if key == "audio" else subtitle_track
            here = choose_track(streams, show_config.get(f"{key}_pick"), number)
            if here != number:
                logger.info(f"  {what} track {here} in this file ({streams[here].get('language') or '?'}"
                            f"{', ' + streams[here]['title'] if streams[here].get('title') else ''}) — the setting is track {number}, chosen by name")
            if key == "audio":
                audio_track = here
            else:
                subtitle_track = here
    except Exception as e:
        logger.error(f"Can't play {path}: {e} — skipping")
        # Counts as having had its go: its turn in the rotation is used and
        # the schedule moves past this step, or the same file would be
        # picked again straight away.
        schedule.confirm_aired(item)
        mark_played(schedule, item)
        return None

    seek_offset, video_track = resume_offset, 0
    if item["type"] == "episode" and apply_overrides:
        # One-off overrides set with mark_played.py (playback_config table).
        pb_cfg = schedule.get_playback_config()
        if not seek_offset and pb_cfg["seek_offset"] > 0:
            seek_offset = pb_cfg["seek_offset"]
            schedule.clear_seek_offset()
        if pb_cfg["audio_track"] != 0:
            audio_track = pb_cfg["audio_track"]
        if pb_cfg["subtitle_track"] != -1:
            subtitle_track = pb_cfg["subtitle_track"]
        video_track = pb_cfg.get("video_track", 0)

    job = {"item": item, "media": media, "path": path, "duration": duration, "seek_offset": seek_offset,
           "audio_track": audio_track, "subtitle_track": subtitle_track, "video_track": video_track,
           "prepared": None}
    if HLS:
        job["prepared"] = encoder.prepare(path, seek_offset, audio_track, subtitle_track, video_track,
                                          duration=duration, is_show=item["type"] == "episode")
    return job


def ready_filler(encoder: FFmpegController, schedule: ScheduleEngine, item: dict):
    """
    A filler has no file: FFmpeg makes it (see filler.py). Its background
    and audio files are looked for in the channel's folder, which is where
    the broadcaster runs.
    """
    definition = item["filler"]
    seconds = float(definition["seconds"])
    if not HLS:
        logger.warning("Fillers are only made in HLS mode — this step is passed over")
        schedule.confirm_aired(item)
        return None
    for problem in filler.problems(definition, Path.cwd()):
        logger.warning(f"Filler '{definition['name']}': {problem}")
    # A filler leading up to a timed change is stopped AT that time by the
    # playout, so it is made a few seconds long in case it starts late.
    until = item.get("until")
    job = {"item": item, "media": {"title": f"filler '{definition['name']}'"}, "path": None, "duration": seconds,
           "seek_offset": 0.0, "prepared": None, "until": until}
    try:
        job["prepared"] = encoder.prepare_filler(definition, seconds, Path.cwd(), ends_at=until,
                                                 spare=FILLER_SPARE if until else 0)
    except OSError as e:
        logger.error(f"Can't make filler '{definition['name']}': {e} — skipping")
        schedule.confirm_aired(item)
        return None
    return job


def mark_played(schedule: ScheduleEngine, item: dict):
    schedule.mark_played(item)        # knows what kind it is, and that a file a step named is not marked


def air_item(encoder: FFmpegController, schedule: ScheduleEngine, job: dict, on_encoded=None) -> str:
    """
    Broadcast a readied item from start to finish, then mark it played.
    Returns "finished", "skip" or "restart" ("restart" = play it again from
    the beginning; it is not marked played).
    """
    item, media, duration = job["item"], job["media"], job["duration"]
    episode = item["type"] == "episode"

    schedule.confirm_aired(item)      # the schedule has now reached this step

    if episode:
        logger.info("=" * 60)
        logger.info("NOW PLAYING")
        logger.info(f"  Show:    {media.get('show_title', '?')}")
        logger.info(f"  Episode: {media['title']}")
        logger.info(f"  Index:   {media['index']}")
        logger.info(f"  Length:  {duration:.0f}s ({duration/60:.1f} min)")
        if job["seek_offset"] > 0:
            logger.info(f"  Seeking: {job['seek_offset']:.0f}s in")
        logger.info("=" * 60)
        # Record playback start for crash recovery
        schedule.mark_playback_started(media["id"], duration)
        encoder.on_position_update = schedule.update_playback_offset
    elif item["type"] == "filler":
        logger.info("-" * 60)
        logger.info(f"FILLER: {item['filler']['name']}")
        logger.info(f"  Length:     {duration:.0f}s" + (f" (until {time.strftime('%H:%M:%S', time.localtime(job['until']))})"
                                                        if job.get("until") else ""))
        logger.info("-" * 60)
        encoder.on_position_update = None
    else:
        logger.info("-" * 60)
        logger.info(f"INTERMISSION: {media['title']}")
        logger.info(f"  Type/Group: {media['group_type']}/{media['group_name']}")
        logger.info(f"  Length:     {duration:.0f}s")
        logger.info("-" * 60)
        encoder.on_position_update = None

    controls = dict(pause_requested=_pause_requested, resume_requested=_resume_requested,
                    skip_requested=_skip_requested, restart_requested=_restart_requested)
    if HLS:
        result = encoder.air(job["prepared"], on_encoded=on_encoded, until=job.get("until"), **controls)
    else:
        result = encoder.play_and_wait(
            media_path=job["path"], duration=duration, seek_offset=job["seek_offset"], is_show=episode,
            audio_track=job["audio_track"], subtitle_track=job["subtitle_track"],
            video_track=job["video_track"], **controls)

    if result == "restart" and episode:
        logger.info(f"Restarting: {media['title']}")
        return "restart"

    if result in ("skip", "restart"):
        logger.info(f"Skipped: {media['title']}")
    elif not HLS:
        # Transition delay — a pause between programs. Only outside HLS
        # mode: there the broadcast is continuous, and a wait here would be
        # a hole in the stream. (Use GAP_BETWEEN_FILES for a visible gap.)
        time.sleep(config.DELAY_AFTER_EPISODE if episode else config.DELAY_AFTER_INTERMISSION)

    if episode:
        schedule.mark_playback_finished()
    mark_played(schedule, item)
    if result == "finished":
        # FFmpeg failing part-way is carried on from (see playout.py), but
        # it stays on record as a failure, not a plain "Finished".
        failures = getattr(encoder, "encoder_failures", 0) if HLS else 0
        if failures:
            logger.info(f"Finished after {failures} encoder failure{'s' if failures != 1 else ''}: {media['title']}")
        else:
            logger.info(f"Finished: {media['title']}")
    return "skip" if result == "restart" else result


# =========================================================================
# MAIN
# =========================================================================


def main():
    logger.info("=" * 60)
    logger.info("TVV Man Broadcast System")
    logger.info("=" * 60)
    logger.info(f"  Channel:      {config.CHANNEL_NAME}")
    logger.info(f"  Output mode:  {config.OUTPUT_MODE.upper()}")
    logger.info(f"  Media root:   {config.MEDIA_ROOT}")
    logger.info(f"  Database:     {config.DB_PATH}")
    logger.info("=" * 60)

    # --- Database ---
    logger.info("Initializing database...")
    init_db(str(config.DB_PATH))

    # --- Initial scan ---
    logger.info(f"Scanning media at {config.MEDIA_ROOT}...")
    scan_result = scan_media(config.MEDIA_ROOT, config.INTERMISSION_DIR)

    show_count    = len(scan_result["shows"])
    episode_count = sum(len(eps) for eps in scan_result["shows"].values())
    inter_count   = len(scan_result["intermissions"])
    logger.info(f"Found: {show_count} shows, {episode_count} episodes, {inter_count} intermissions")

    if show_count == 0:
        logger.error("No shows found in media directory. Check MEDIA_PATH and shows.yaml paths.")
        sys.exit(1)

    rebase_media_paths(str(config.DB_PATH), config.MEDIA_ROOT)
    ingest_scan_results(scan_result, str(config.DB_PATH))

    # --- Schedule ---
    logger.info("Loading schedule from shows.yaml...")
    schedule = ScheduleEngine(yaml_path="shows.yaml", db_path=str(config.DB_PATH))
    fill_lengths(schedule)
    lengths_model = [schedule.model]        # the model the last look at lengths was for

    # --- Encoder ---
    encoder_config = {
        "output_mode":          config.OUTPUT_MODE,
        "rtmp_url":             config.RTMP_URL,
        "srt_url":              config.SRT_URL,
        "video_bitrate":        config.VIDEO_BITRATE,
        "video_maxrate":        config.VIDEO_MAXRATE,
        "video_bufsize":        config.VIDEO_BUFSIZE,
        "video_crf":            config.VIDEO_CRF,
        "video_preset":         config.VIDEO_PRESET,
        "video_encoder":        config.VIDEO_ENCODER,
        "vaapi_device":         config.VAAPI_DEVICE,
        "audio_bitrate":        config.AUDIO_BITRATE,
        "output_resolution":    config.OUTPUT_RESOLUTION,
        "gap_between_files":    config.GAP_BETWEEN_FILES,
        "hls_max_bitrate":      config.HLS_MAX_BITRATE,
        "hls_encode_ahead":     config.HLS_ENCODE_AHEAD,
        "watermark":            config.WATERMARK,
        "watermark_position":   config.WATERMARK_POSITION,
        "watermark_size":       config.WATERMARK_SIZE,
        "watermark_opacity":    config.WATERMARK_OPACITY,
        "watermark_start":      config.WATERMARK_START,
        "watermark_end_before": config.WATERMARK_END_BEFORE,
        "watermark_on":         config.WATERMARK_ON,
        "watermark_fade":       config.WATERMARK_FADE,
        "hls_output_dir":       str(config.HLS_OUTPUT_DIR),
        "hls_segment_duration": config.HLS_SEGMENT_DURATION,
        "hls_playlist_size":    config.HLS_PLAYLIST_SIZE,
    }
    encoder = FFmpegController(encoder_config)

    # --- Signal handlers ---
    # These signals don't exist on Windows, so register only what's there.
    for signal_name, handler in (
        ("SIGUSR1",  handle_rescan),
        ("SIGUSR2",  handle_pause),
        ("SIGWINCH", handle_resume),
        ("SIGHUP",   handle_skip),
        ("SIGRTMIN", handle_restart),
    ):
        if hasattr(signal, signal_name):
            signal.signal(getattr(signal, signal_name), handler)

    # Make Ctrl+C and "terminate" both raise KeyboardInterrupt, which the
    # broadcast loop turns into a clean shutdown (FFmpeg stopped first).
    # Set explicitly because a process launched in the background inherits
    # "ignore Ctrl+C", and because the default for SIGTERM (what a plain
    # stop` sends) is to die on the spot and leave FFmpeg running.
    signal.signal(signal.SIGINT,  signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    threading.Thread(target=_read_commands, daemon=True).start()
    logger.info("Signal handlers registered:")
    logger.info("  stdin words: rescan, pause, resume, skip, restart-file, stop")
    logger.info("  Unix signals: SIGUSR1 rescan, SIGUSR2 pause, SIGWINCH resume, SIGHUP skip, SIGRTMIN restart")

    # --- Stream info ---
    logger.info("=" * 60)
    if config.OUTPUT_MODE == "rtmp":
        logger.info("STREAM ARCHITECTURE:")
        logger.info(f"  Encoder → {without_key(config.RTMP_URL)}")
        logger.info(f"  OBS     ← rtmp://localhost:1935/live/{config.CHANNEL_NAME}")
        logger.info("")
        logger.info("  nginx-rtmp holds last frame for 15s between files.")
        logger.info("  OBS: 0 MB buffer, 1s reconnect delay.")
    elif config.OUTPUT_MODE == "hls":
        logger.info("STREAM ARCHITECTURE:")
        logger.info(f"  Encoder → {config.HLS_OUTPUT_DIR}/stream.m3u8")
        logger.info(f"  Web     ← http://localhost:WEB_PORT/stream.m3u8")
    logger.info("=" * 60)

    # --- Crash recovery ---
    resume_info = schedule.check_resume()
    if resume_info:
        logger.warning("=" * 60)
        logger.warning("CRASH RECOVERY: resuming interrupted episode")
        logger.warning("=" * 60)

        show_config = schedule.get_show_config(resume_info["show_title"])

        crash_item = {
            "type": "episode",
            "episode": {
                "id":         resume_info["episode_id"],
                "show_id":    resume_info["show_id"],
                "show_title": resume_info["show_title"],
                "title":      resume_info["episode_title"],
                "index":      resume_info["episode_index"],
                "path":       resume_info["episode_path"],
            },
            "show_config": show_config,
        }
    # --- Broadcast loop ---
    # `job` is what is about to air; `upcoming` is the item after it, once
    # it has been readied (HLS mode readies it shortly before `job` ends).
    job = upcoming = None
    failures = 0
    try:
        if resume_info:
            job = ready_item(encoder, schedule, crash_item,
                             resume_offset=resume_info["resume_offset"], apply_overrides=False)

        logger.info("Starting broadcast loop...")
        logger.info("=" * 60)

        if not HLS and schedule.model["timed"]:
            logger.warning("Timed schedules need the HLS output mode — only the generic schedule will run")

        def pick_next(starts: float = None):
            """
            Pick and ready the next playable schedule item. `starts` is the
            wall-clock time it will go to air (default: now), which decides
            which schedule is in force.
            """
            while True:
                try:
                    item = schedule.next_item(at=(starts or time.time()) if HLS else None)
                except Exception as e:
                    logger.error(f"Schedule error: {e}", exc_info=True)
                    logger.error("Waiting 10 seconds before retrying...")
                    time.sleep(10)
                    continue
                if item["type"] not in ("episode", "intermission", "filler"):
                    logger.warning(f"Unknown item type: {item['type']}")
                    continue
                # The pick checks shows.yaml for changes; if it reloaded, a
                # timed schedule or a ticked show may be new. Read what it
                # needs now, without waiting for a restart.
                if schedule.model is not lengths_model[0]:
                    lengths_model[0] = schedule.model
                    fill_lengths(schedule)
                readied = ready_item(encoder, schedule, item)
                if readied:
                    return readied

        while True:
            if job is None:
                # Check for rescan request (only between items, and only when
                # the next one hasn't been chosen yet)
                if upcoming is None and _rescan_requested.is_set():
                    _rescan_requested.clear()
                    do_rescan(schedule)
                job, upcoming = (upcoming or pick_next()), None

            def ready_the_next(ends: float = None):
                # Called by the playout once the current file is fully
                # encoded, a little before it finishes airing — with the
                # time it will finish, which is when the next one starts.
                nonlocal upcoming
                if upcoming is None:
                    if _rescan_requested.is_set():
                        _rescan_requested.clear()
                        do_rescan(schedule)
                    upcoming = pick_next(ends)

            result = air_item(encoder, schedule, job, on_encoded=ready_the_next)

            # One file that won't play is skipped and marked played, so the
            # schedule moves past it. Several in a row is not a bad file, it
            # is something wrong with the setup (output unreachable, encoder
            # unavailable) — and carrying on would race through the schedule
            # marking everything "played" without showing any of it. Stop
            # instead; the console will show the channel as crashed.
            failures = failures + 1 if (result == "finished" and encoder.last_failed) else 0
            if failures >= MAX_FAILURES_IN_A_ROW:
                logger.error(f"{failures} items in a row failed to play — stopping rather than "
                             f"burn through the schedule. The FFmpeg errors above say why.")
                encoder.stop()
                sys.exit(EXIT_GAVE_UP)

            if result == "restart":
                # Same item again, from the top. Whatever was readied to
                # follow it stays readied.
                job = ready_item(encoder, schedule, job["item"], apply_overrides=False)
            else:
                job = None

    except KeyboardInterrupt:
        logger.info("Shutdown requested (Ctrl+C)")
        encoder.stop()
        logger.info("Clean shutdown complete")
        sys.exit(0)

    except Exception as e:
        logger.error(f"Fatal error in broadcast loop: {e}", exc_info=True)
        encoder.stop()
        sys.exit(1)


if __name__ == "__main__":
    main()
