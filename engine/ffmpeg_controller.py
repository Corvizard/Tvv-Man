"""
FFmpeg Controller — RTMP-Optimized Encoder
============================================

Manages per-file FFmpeg processes that encode media and push to an RTMP
endpoint (nginx-rtmp). Each file gets its own FFmpeg process; between
files, nginx-rtmp's drop_idle_publisher holds the stream alive for
subscribers (OBS).

ENCODING PHILOSOPHY — WHY CBR, NOT CRF:
----------------------------------------
CRF (Constant Rate Factor) is quality-based encoding. The encoder uses
as many bits as it needs per frame — complex scenes get more, simple
scenes get fewer. This is perfect for writing files to disk or HLS
segments, where the downstream player has a buffer to absorb variation.

RTMP is a live network socket being read in real time by OBS. Variable
bitrate spikes from CRF cause OBS's buffer to fluctuate — it drains
during low-bitrate moments and floods during high-bitrate bursts. Over
time this creates visible micro-hitches.

CBR (Constant Bitrate) with -b:v, -maxrate, and -bufsize tells the
encoder: "output exactly X kilobits per second, never exceeding Y, and
use a Z-sized internal buffer to absorb complexity spikes." The result
is a smooth, predictable stream that RTMP subscribers handle gracefully.

REALTIME PACING — WHY -re:
--------------------------
-re throttles FFmpeg's input demuxer to read at the file's native frame
rate. Without it, FFmpeg encodes as fast as the CPU allows and floods
the RTMP socket with an entire 30-minute episode in 45 seconds.

-re only paces the *input* side. The *output* rate is controlled by the
CBR flags above. Together they ensure the encoder reads at 1x speed AND
outputs at a predictable bitrate.

EOF HANDLING — WHY -flvflags no_duration_filesize:
---------------------------------------------------
When FFmpeg finishes writing an FLV stream, it normally tries to seek
back to the beginning and rewrite the header with the final duration and
filesize. For a live RTMP stream, the output isn't seekable — this
attempt fails and stalls the muxer while its write buffer drains. That
stall is the EOF freeze (video freezes, audio cuts out for ~0.5-3s).

-flvflags no_duration_filesize disables this seek-back entirely. FFmpeg
exits cleanly as soon as the last packet is sent. Combined with CBR
(which keeps the muxer buffer shallow), the stream ends cleanly with
no freeze or audio dropout.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional, Callable
import logging

import procutil
import filler
from playout import HlsPlayout, ENCODE_AHEAD

logger = logging.getLogger(__name__)

# How often to fire the position callback during playback (seconds).
# Used by main.py to persist crash-recovery state to the database.
POSITION_UPDATE_INTERVAL = 10.0

# Default video bitrate for RTMP CBR mode.
# 3000k handles 1080p TV content comfortably. 1500k for 720p.
# Override with VIDEO_BITRATE in .env.
DEFAULT_VIDEO_BITRATE = "3000k"

# Video encoders selectable with VIDEO_ENCODER in .env.
#   libx264     software (CPU). Works everywhere. The default.
#   h264_qsv    Intel Quick Sync (Linux and Windows).
#   h264_vaapi  VAAPI (Linux only). Covers older Intel iGPUs whose
#               Quick Sync runtime is no longer packaged, and AMD GPUs.
SUPPORTED_VIDEO_ENCODERS = ("libx264", "h264_qsv", "h264_vaapi")

# h264_qsv has no "ultrafast"/"superfast" — its fastest preset is "veryfast".
QSV_PRESETS = ("veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow")



def without_key(url: str) -> str:
    """
    An RTMP address for the log, without its stream key: the last part of
    the path, and any ?query, are the secret on streaming sites. The log is
    shown in the console, also to accounts that don't manage the stream.
    """
    base = url.split("?", 1)[0]
    head, slash, last = base.rpartition("/")
    return f"{head}/…" if slash and "://" in head else base


def _hidden(text: str, urls) -> str:
    """text with every destination address, and its key on its own, shown without the key."""
    for url in filter(None, urls):
        shown = without_key(url)
        text = text.replace(url, shown)
        secret = url[len(shown) - 1:] if shown.endswith("…") else url[len(shown):]
        if len(secret.strip("/?")) >= 8:
            text = text.replace(secret.strip("/?"), "…")
    return text


class FFmpegController:
    """
    Manages per-file FFmpeg encode-and-push processes.

    Usage:
        controller = FFmpegController(config_dict)
        info = controller.probe(media_path)
        result = controller.play_and_wait(media_path, duration, ...)
        # result is one of: "finished", "skip", "restart"
    """

    def __init__(self, config: dict):
        """
        Args:
            config: Dict of encoding/output settings from config.py:
                output_mode      str   "rtmp", "srt" or "hls"
                video_encoder    str   "libx264" (default), "h264_qsv", "h264_vaapi"
                vaapi_device     str   Render node for h264_vaapi
                output_resolution str  "WIDTHxHEIGHT" or "" to pass source through
                gap_between_files float Seconds of black + silence before each file
                video_bitrate    str   RTMP CBR target, e.g. "3000k"
                video_maxrate    str   RTMP CBR ceiling, e.g. "3000k"
                video_bufsize    str   RTMP encoder buffer, e.g. "6000k"
                video_crf        int   Quality 0-51 (HLS only)
                video_preset     str   Encoder preset, default "veryfast"
                audio_bitrate    str   e.g. "128k"
                rtmp_url         str   Full RTMP destination URL
                srt_url          str   Full SRT destination URL (SRT mode only)
                hls_output_dir        str   (HLS mode only)
                hls_segment_duration  int   (HLS mode only)
                hls_playlist_size     int   (HLS mode only)
        """
        self.config = config
        self.proc: Optional[subprocess.Popen] = None

        # True when the file just played produced nothing (FFmpeg failed at
        # once). main.py uses it to stop a run of failures. See there.
        self.last_failed = False

        # Callback fired every POSITION_UPDATE_INTERVAL seconds with the
        # current playback position. Used by main.py to persist resume
        # state for crash recovery.
        self.on_position_update: Optional[Callable[[float], None]] = None

        # Validate encoder settings once at startup so a typo in .env fails
        # immediately with a clear message, not on the first file.
        self.video_encoder = (config.get("video_encoder") or "libx264").lower()
        if self.video_encoder not in SUPPORTED_VIDEO_ENCODERS:
            raise ValueError(
                f"Unknown VIDEO_ENCODER: '{self.video_encoder}'. "
                f"Use one of: {', '.join(SUPPORTED_VIDEO_ENCODERS)}."
            )
        self.output_size = _parse_resolution(config.get("output_resolution", ""))
        logger.info(
            f"Video encoder: {self.video_encoder}, output resolution: "
            + ("{}x{}".format(*self.output_size) if self.output_size else "source")
        )

        output_mode = config.get("output_mode", "rtmp").lower()

        if output_mode == "rtmp":
            if not config.get("rtmp_url"):
                raise ValueError("RTMP_URL must be set when OUTPUT_MODE=rtmp")
            logger.info(f"FFmpegController ready (RTMP → {without_key(config['rtmp_url'])})")
        elif output_mode == "srt":
            if not config.get("srt_url"):
                raise ValueError("SRT_URL must be set when OUTPUT_MODE=srt")
            logger.info(f"FFmpegController ready (SRT → {without_key(config['srt_url'])})")
        elif output_mode == "hls":
            hls_dir = Path(config.get("hls_output_dir", "/app/hls_output"))
            # In HLS mode files are encoded ahead of air and published on the
            # clock by the playout (see playout.py), instead of each FFmpeg
            # writing the live playlist itself.
            self.playout = HlsPlayout(hls_dir, int(config.get("hls_playlist_size", 30)))
            self.encode_ahead = self._usable_encode_ahead(config.get("hls_encode_ahead", ENCODE_AHEAD))
            self._active = []   # files currently encoding or on air, for a clean stop
            logger.info(f"FFmpegController ready (HLS → {hls_dir})")
        else:
            raise ValueError(f"Unknown OUTPUT_MODE: '{output_mode}'. Use 'rtmp', 'srt' or 'hls'.")

    # =========================================================================
    # PROBE — Read file metadata
    # =========================================================================

    def probe(self, media_path: Path) -> dict:
        """
        Read metadata from a media file using ffprobe.

        Returns:
            {
                "duration": float,          # seconds
                "video_streams": [{"codec": str, "width": int, "height": int}],
                "audio_streams": [{"codec": str, "channels": int}],
                "subtitle_streams": [{"codec": str, "language": str}],
            }

        Raises:
            RuntimeError: If ffprobe fails or returns no data.
        """
        cmd = [
            "ffprobe",
            "-v", "error",          # so a failure comes with its reason
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(media_path),
        ]

        logger.debug(f"Probing: {media_path.name}")
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                creationflags=procutil.NO_WINDOW)

        if result.returncode != 0:
            reason = result.stderr.strip().splitlines()[-1][:200] if result.stderr.strip() else f"exit code {result.returncode}"
            raise RuntimeError(f"ffprobe could not read {media_path.name}: {reason}")

        import json
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"ffprobe returned invalid JSON for {media_path.name}: {e}")

        # Extract duration
        duration = 0.0
        if "format" in data and "duration" in data["format"]:
            duration = float(data["format"]["duration"])

        # Categorize streams
        video_streams = []
        audio_streams = []
        subtitle_streams = []

        for stream in data.get("streams", []):
            codec_type = stream.get("codec_type", "")

            if codec_type == "video":
                video_streams.append({
                    "codec": stream.get("codec_name", "unknown"),
                    "width": stream.get("width", 0),
                    "height": stream.get("height", 0),
                })
            elif codec_type == "audio":
                tags = {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}
                audio_streams.append({
                    "codec": stream.get("codec_name", "unknown"),
                    "channels": stream.get("channels", 0),
                    "language": tags.get("language", ""),
                    "title": tags.get("title", ""),
                })
            elif codec_type == "subtitle":
                tags = {str(k).lower(): v for k, v in (stream.get("tags") or {}).items()}
                subtitle_streams.append({
                    "codec": stream.get("codec_name", "unknown"),
                    "language": tags.get("language", ""),
                    "title": tags.get("title", ""),
                })

        if duration <= 0:
            raise RuntimeError(f"ffprobe returned zero duration for {media_path.name}")

        logger.info(
            f"Probed: {media_path.name} — "
            f"{duration:.0f}s, "
            f"{len(video_streams)}v/{len(audio_streams)}a/{len(subtitle_streams)}s"
        )

        return {
            "duration": duration,
            "video_streams": video_streams,
            "audio_streams": audio_streams,
            "subtitle_streams": subtitle_streams,
        }

    # =========================================================================
    # PLAY AND WAIT — Combined play + monitor in a single call
    # =========================================================================

    def play_and_wait(self,
                      media_path: Path,
                      duration: float,
                      seek_offset: float = 0.0,
                      audio_track: int = 0,
                      subtitle_track: int = -1,
                      video_track: int = 0,
                      is_show: bool = True,
                      pause_requested=None,
                      resume_requested=None,
                      skip_requested=None,
                      restart_requested=None) -> str:
        """
        Encode and stream a single file, blocking until it finishes.

        This is the main playback method. It:
        1. Builds the FFmpeg command
        2. Starts the FFmpeg process
        3. Monitors it, firing position callbacks
        4. Handles pause/resume/skip/restart signals
        5. Returns the result

        Args:
            media_path:       Path to the media file
            duration:         Expected duration in seconds (from probe)
            seek_offset:      Start playback from this position (seconds)
            audio_track:      Which audio stream to use (0-indexed)
            subtitle_track:   Which subtitle stream to burn in (-1 = none)
            video_track:      Which video stream to use (0-indexed)
            pause_requested:  threading.Event — set when SIGUSR2 fires
            resume_requested: threading.Event — set when SIGWINCH fires
            skip_requested:   threading.Event — set when SIGHUP fires
            restart_requested: threading.Event — set when SIGRTMIN fires

        Returns:
            "finished"  — file played to completion
            "skip"      — user sent skip signal
            "restart"   — user sent restart signal
        """
        cmd = self._build_command(
            media_path, seek_offset, audio_track, subtitle_track, video_track,
            duration=duration, is_show=is_show,
        )

        logger.debug(f"FFmpeg command: {self._hide(' '.join(cmd))}")

        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=False,
                creationflags=procutil.NO_WINDOW,
            )
        except Exception as e:
            logger.error(f"Failed to start FFmpeg: {e}")
            self.proc = None
            raise

        # Background thread reads stderr to prevent pipe buffer overflow.
        # FFmpeg writes progress/warnings/errors here continuously.
        stderr_thread = threading.Thread(
            target=self._log_stderr,
            args=(self.proc,),
            daemon=True,
            name=f"FFmpegStderr-{self.proc.pid}",
        )
        stderr_thread.start()

        logger.info(f"FFmpeg started (PID: {self.proc.pid})")

        # --- Monitor loop ---
        # Track elapsed time for position callbacks. We use wall-clock
        # time rather than parsing FFmpeg's stderr because it's simpler
        # and more reliable.
        start_time = time.time()
        effective_duration = duration - seek_offset
        last_position_update = 0.0
        paused_offset = 0.0  # Accumulated time spent paused

        while True:
            # Check for process exit
            exit_code = self.proc.poll()
            if exit_code is not None:
                if exit_code == 0:
                    logger.debug("FFmpeg exited cleanly (code 0)")
                else:
                    logger.warning(f"FFmpeg exited with code {exit_code}")
                # Died straight away with an error = this file never played.
                self.last_failed = exit_code != 0 and time.time() - start_time < 5
                return "finished"

            # Calculate current position
            elapsed = time.time() - start_time - paused_offset
            # The gap of black isn't part of the file, so it doesn't count
            # towards how far into the file we are.
            current_position = seek_offset + max(0.0, elapsed - getattr(self, "_gap", 0))

            # Fire position callback for crash recovery
            if (self.on_position_update
                    and elapsed - last_position_update >= POSITION_UPDATE_INTERVAL):
                try:
                    self.on_position_update(current_position)
                except Exception as e:
                    logger.warning(f"Position update callback failed: {e}")
                last_position_update = elapsed

            # --- Signal handling ---

            # SKIP: kill FFmpeg immediately, return "skip"
            if skip_requested and skip_requested.is_set():
                skip_requested.clear()
                logger.info("Skip signal received — stopping FFmpeg")
                self._kill_ffmpeg()
                return "skip"

            # RESTART: kill FFmpeg, return "restart" (main.py will re-call us)
            if restart_requested and restart_requested.is_set():
                restart_requested.clear()
                logger.info("Restart signal received — stopping FFmpeg")
                self._kill_ffmpeg()
                return "restart"

            # PAUSE: suspend FFmpeg process, wait for resume
            if pause_requested and pause_requested.is_set():
                pause_requested.clear()
                logger.info("Pause signal received — suspending FFmpeg")
                pause_start = time.time()

                if self.proc and self.proc.poll() is None:
                    procutil.suspend(self.proc)

                # Wait for resume, but still check for skip/restart
                while True:
                    if resume_requested and resume_requested.is_set():
                        resume_requested.clear()
                        paused_offset += time.time() - pause_start
                        logger.info(f"Resume signal received — resuming FFmpeg")
                        if self.proc and self.proc.poll() is None:
                            procutil.resume(self.proc)
                        break

                    if skip_requested and skip_requested.is_set():
                        skip_requested.clear()
                        if self.proc and self.proc.poll() is None:
                            procutil.resume(self.proc)
                        self._kill_ffmpeg()
                        return "skip"

                    if restart_requested and restart_requested.is_set():
                        restart_requested.clear()
                        if self.proc and self.proc.poll() is None:
                            procutil.resume(self.proc)
                        self._kill_ffmpeg()
                        return "restart"

                    time.sleep(0.25)

            # Brief sleep to avoid busy-waiting
            time.sleep(0.5)

    # =========================================================================
    # STOP — Kill the running FFmpeg process
    # =========================================================================

    def stop(self):
        """Stop the current FFmpeg process gracefully."""
        self._kill_ffmpeg()
        for prepared in list(getattr(self, "_active", [])):   # HLS mode
            prepared.stop()

    def _kill_ffmpeg(self):
        """Internal: terminate FFmpeg, escalate to kill if needed."""
        if self.proc is None:
            return

        if self.proc.poll() is None:
            try:
                # Send 'q' to FFmpeg's stdin for graceful shutdown.
                # FFmpeg treats 'q' as a quit command and flushes buffers.
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.warning("FFmpeg didn't quit gracefully, terminating...")
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    logger.warning("FFmpeg didn't terminate, killing...")
                    self.proc.kill()
                    self.proc.wait()

        self.proc = None

    # =========================================================================
    # COMMAND BUILDING — The actual FFmpeg invocation
    # =========================================================================

    def _build_command(self,
                       media_path: Path,
                       seek_offset: float,
                       audio_track: int,
                       subtitle_track: int,
                       video_track: int,
                       hls_target: tuple = None,
                       duration: float = 0.0,
                       is_show: bool = True) -> list:
        """
        Assemble the full FFmpeg command.

        The command structure follows FFmpeg's option ordering rules:
            ffmpeg [global] [input options] -i INPUT [output options] OUTPUT

        Key flags explained inline below.
        """
        output_mode = self.config.get("output_mode", "rtmp").lower()

        cmd = ["ffmpeg", "-hide_banner"]

        # h264_vaapi needs to be told which GPU to use. This is a global
        # option, so it goes before the input.
        if self.video_encoder == "h264_vaapi":
            cmd += ["-vaapi_device", self.config.get("vaapi_device") or "/dev/dri/renderD128"]

        # -ss BEFORE -i = fast keyframe seek. FFmpeg jumps to the
        # nearest keyframe before the target position, then decodes
        # forward to the exact timestamp. Much faster than post-input
        # seeking which decodes everything from the start.
        if seek_offset > 0:
            cmd += ["-ss", f"{seek_offset:.3f}"]

        # -re: read input at native framerate (1x speed).
        # Without this, FFmpeg encodes as fast as the CPU allows.
        # For RTMP this would flood the socket with a 30-minute episode
        # in under a minute. For HLS it would write segments faster than
        # players can consume them.
        #
        # HLS mode is the exception: FFmpeg there encodes AHEAD of air and
        # the playout does the real-time pacing. So it reads the first
        # ENCODE_AHEAD seconds as fast as it can, then settles to 1x — it
        # stays that far ahead without racing through the whole file.
        #
        # RTMP/SRT with a gap of black before the file (GAP_BETWEEN_FILES):
        # the pacing is done by "realtime" filters at the end of the filter
        # chains instead, because the black has to be paced too and -re only
        # knows about the input file.
        #
        # No gap when resuming part-way through a file after a restart.
        gap = float(self.config.get("gap_between_files") or 0) if seek_offset == 0 else 0
        self._gap = gap
        self._hls_target = hls_target
        paced_by_filters = bool(gap) and output_mode != "hls"
        if output_mode == "hls" and self.encode_ahead:
            cmd += ["-readrate", "1", "-readrate_initial_burst", str(self.encode_ahead)]
        elif output_mode == "hls":
            # No encoding ahead (old FFmpeg, or switched off): plain real
            # time. The playout copes — it waits for each piece — at the
            # cost of a short hold at every file change.
            cmd += ["-re"]
        elif not paced_by_filters:
            cmd += ["-re"]

        # Input file
        cmd += ["-i", str(media_path)]

        # Watermark image, as a second input (see the filter chain below).
        # Shows always get it; intermissions only if WATERMARK_ON=all. It can
        # also be limited to part of the file (see _watermark_window).
        watermark = self._watermark_path() if (is_show or self.config.get("watermark_on") == "all") else None
        watermark_when, watermark_fades = self._watermark_window(duration, seek_offset) if watermark else ("", [])
        if watermark_when is None:
            watermark = None              # the file is too short for the logo to appear at all
        if watermark:
            # To fade, the logo has to be a moving picture rather than one
            # still frame: -loop 1 repeats the image for as long as needed.
            cmd += (["-loop", "1"] if watermark_fades else []) + ["-i", str(watermark)]

        # -map: explicit stream selection. Without this, FFmpeg uses
        # heuristics that can pick wrong tracks in multi-audio files.
        # 0:v:N means "from input 0, video stream index N"
        # 0:a:N means "from input 0, audio stream index N"
        # With a watermark the video comes out of the filter graph instead,
        # under the name [vout].
        cmd += [
            "-map", "[vout]" if watermark else f"0:v:{video_track}",
            "-map", f"0:a:{audio_track}",
        ]

        # ================================================================
        # VIDEO FILTER CHAIN (-vf)
        # ================================================================
        # Order matters: subtitles are drawn at source resolution, then the
        # frame is normalized, then (hardware encoders only) handed to the GPU.
        # Every filter here runs on the CPU, whichever encoder is selected.
        vf_filters = []

        # Subtitle burn-in via libass filter. -1 means no subtitles.
        if subtitle_track >= 0:
            # FFmpeg's filtergraph parser has multi-layered escaping rules that
            # break on apostrophes, colons, semicolons, brackets, and other
            # characters commonly found in media filenames. Rather than fighting
            # each edge case, we symlink the file to a known-safe path and
            # reference that in the filter. The symlink costs nothing and works
            # for any filename.
            # The name includes our process ID so several channels on one
            # machine don't overwrite each other's link.
            # ...and a counter, because in HLS mode the next file can start
            # encoding while this one's FFmpeg is still reading its link.
            self._sub_links = getattr(self, "_sub_links", 0) + 1
            sub_link = Path(tempfile.gettempdir()) / f"tvv_sub_{os.getpid()}_{self._sub_links % 4}.mkv"
            vf_filters.append(f"subtitles='{self._subtitle_source(media_path, sub_link)}':si={subtitle_track}")

        # Resolution normalization (OUTPUT_RESOLUTION).
        #
        # scale ...force_original_aspect_ratio=decrease
        #   Fit the picture INSIDE the target frame without stretching it.
        #   A 4:3 source in a 16:9 frame becomes narrower, not wider.
        #   force_divisible_by=2 keeps both dimensions even, which 4:2:0
        #   video requires.
        # pad=W:H:-1:-1
        #   Fill the rest of the frame with black bars. -1:-1 centers it.
        # setsar=1
        #   Square pixels. Anamorphic sources (DVD rips) otherwise carry a
        #   non-square pixel shape through and display stretched.
        # format=yuv420p
        #   8-bit 4:2:0. Without it a 10-bit source makes libx264 emit
        #   High 10 profile, which most players and browsers can't decode.
        if self.output_size:
            w, h = self.output_size
            vf_filters += [
                f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                f"pad={w}:{h}:-1:-1",
                "setsar=1",
                "format=yuv420p",
            ]

        # Everything so far is done to the picture BEFORE the watermark goes
        # on; what follows (the gap of black, pacing, hand-off to a hardware
        # encoder) comes after it. So the logo sits on top of the programme,
        # is never scaled or letterboxed with it, and the gap stays pure black.
        before_watermark, vf_filters = vf_filters, []

        # Gap of black before the file.
        #   tpad      — add `gap` seconds of black frames at the start, at
        #               the output size and the file's own frame rate.
        #   realtime  — release frames at the speed they should be watched.
        if gap:
            vf_filters.append(f"tpad=start_duration={gap}:start_mode=add:color=black")
            if paced_by_filters:
                vf_filters.append("realtime")

        # Hardware encoders take NV12 frames. h264_qsv uploads them to the
        # GPU itself; h264_vaapi needs an explicit hwupload.
        if self.video_encoder == "h264_qsv":
            vf_filters.append("format=nv12")
        elif self.video_encoder == "h264_vaapi":
            vf_filters += ["format=nv12", "hwupload"]

        if watermark:
            # Two inputs need a filter GRAPH rather than a simple chain:
            #   [0:v:N] -> programme filters -> [base]
            #   [1:v]   -> size and opacity  -> [wm]
            #   [base][wm] -> overlay -> the rest -> [vout]
            # The image is a single frame; overlay keeps showing it for as
            # long as the programme runs.
            logo = []
            if self.output_size:
                width = max(16, int(self.output_size[0] * self._watermark_size() / 100) // 2 * 2)
                logo.append(f"scale={width}:-1")
            logo += ["format=rgba", f"colorchannelmixer=aa={self._watermark_opacity():.2f}"]
            margin = max(8, int((self.output_size[0] if self.output_size else 1280) * 0.025))
            x = str(margin) if "left" in self._watermark_position() else f"W-w-{margin}"
            y = str(margin) if "top" in self._watermark_position() else f"H-h-{margin}"
            graph = (f"[0:v:{video_track}]{','.join(before_watermark) or 'null'}[base];"
                     f"[1:v]{','.join(logo + watermark_fades)}[wm];"
                     # shortest=1: a looped logo never ends, so the programme decides when to stop.
                     f"[base][wm]overlay={x}:{y}{':shortest=1' if watermark_fades else ''}{watermark_when}"
                     f"{''.join(',' + f for f in vf_filters)}[vout]")
            cmd += ["-filter_complex", graph]
        elif before_watermark + vf_filters:
            cmd += ["-vf", ",".join(before_watermark + vf_filters)]

        # --- Video encoding ---
        if self.video_encoder != "libx264":
            cmd += self._build_hw_encoder_flags(output_mode)
        else:
            cmd += self._build_x264_flags(output_mode)

        cmd += self._build_post_video_flags(output_mode)
        return cmd

    def _usable_encode_ahead(self, wanted) -> int:
        """
        The encode-ahead time to use: what was asked for, or 0 if this
        FFmpeg can't do it. Reading "the first N seconds fast, then at
        normal speed" is -readrate_initial_burst, added in FFmpeg 6.1.
        Asked of FFmpeg itself rather than worked out from its version
        number, which distributions format in too many ways to trust.
        """
        wanted = max(0, int(wanted or 0))
        if not wanted:
            logger.info("Encode-ahead is off: files are encoded in real time")
            return 0
        try:
            options = subprocess.run(["ffmpeg", "-hide_banner", "-h", "full"], capture_output=True,
                                     text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=procutil.NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError):
            options = ""
        if "readrate_initial_burst" in options:
            return wanted
        logger.warning("This FFmpeg is older than 6.1 and cannot encode ahead of air. The channel "
                       "will run, with a short hold at each file change. Install FFmpeg 6.1 or "
                       "newer for seamless changes.")
        return 0

    def _subtitle_source(self, media_path: Path, link: Path) -> str:
        """
        The path to give the subtitles filter: a link with a plain name if
        one can be made, otherwise the real path, escaped as best we can.

        A symbolic link is the first choice. Windows only allows those with
        Developer Mode on or as an administrator, so there a hard link is
        tried next (works when the media is on the same drive as the temp
        folder, and not on a FAT or exFAT drive). If neither is possible the
        file's own path is used with the filter's special characters escaped.
        """
        for make in (link.symlink_to, lambda target: os.link(target, link)):
            try:
                link.unlink(missing_ok=True)
                make(media_path.resolve())      # absolute: the link lives in another folder
                # The filter wants forward slashes, and ':' escaped (C:/...).
                return str(link).replace("\\", "/").replace(":", "\\:")
            except OSError:
                continue
        if not getattr(self, "_link_warned", False):
            logger.warning("Could not create a link for subtitle burn-in — using the file's own path")
            self._link_warned = True
        # An apostrophe is special twice over: it has to end the quoted text
        # the path sits in, appear as an escaped one, and start the quotes
        # again ('\''), with one more backslash for the filter's own options.
        return str(media_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'\\''")

    # --- Watermark settings ---

    def _watermark_path(self) -> Optional[Path]:
        """The watermark image to use, or None (not set, or file missing)."""
        name = (self.config.get("watermark") or "").strip()
        if not name:
            return None
        path = Path(name)
        if not path.is_absolute():
            path = Path.cwd() / path        # the channel's folder
        if not path.is_file() and path.stem.lower() == "watermark":
            # An uploaded watermark replaces the last one, and may be another
            # type of picture: watermark.png one day, watermark.webp the next.
            path = next((p for p in sorted(path.parent.glob("watermark.*"))
                         if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")), path)
        if not path.is_file():
            if not getattr(self, "_watermark_warned", False):
                logger.warning(f"Watermark image not found: {path} — broadcasting without it")
                self._watermark_warned = True
            return None
        return self._own_copy(path)

    def _own_copy(self, path: Path) -> Path:
        """
        FFmpeg is given a copy of the watermark kept with the stream's own
        files, never the one in the channel's folder. It holds the image
        open for as long as a file is encoding, and Windows will not let an
        open file be replaced — so without this a new watermark could not
        be uploaded while the channel is on air. The copy is made again
        when the image changes; the new one shows from the next file.
        """
        playout = getattr(self, "playout", None)
        if playout is None:
            return path
        try:
            stat = path.stat()
            copy = playout.dir / f"file_{playout.run_id}_wm_{stat.st_mtime_ns:x}_{stat.st_size:x}{path.suffix.lower()}"
            if not copy.exists():
                for old in playout.dir.glob(f"file_{playout.run_id}_wm_*"):
                    try:
                        old.unlink()
                    except OSError:
                        pass                # the file on air is still using it; swept at the next start
                partial = copy.with_suffix(".part")
                shutil.copyfile(path, partial)
                os.replace(partial, copy)
            return copy
        except OSError:
            return path

    def _watermark_window(self, duration: float, seek_offset: float):
        """
        The part of the file the logo is shown for: (an option for the
        overlay filter, fade filters for the logo). The option is "" for
        the whole file, ":enable='...'" for part of it, or None if the file
        is too short for the logo to appear. The fades (WATERMARK_FADE
        seconds, if set) bring it in at the start of that part and take it
        out by the end of it.

        WATERMARK_START seconds in, until WATERMARK_END_BEFORE seconds from
        the end. The filter counts time from where playback begins, so when
        a file is resumed part-way (seek_offset) both times move back by
        that much. The gap of black is added after the logo, so it doesn't
        come into it.
        """
        start = max(0.0, float(self.config.get("watermark_start") or 0))
        end_before = max(0.0, float(self.config.get("watermark_end_before") or 0))
        fade = max(0.0, float(self.config.get("watermark_fade") or 0))
        if not start and not end_before:
            return "", []
        # Resumed past the moment it appears: it is simply there, no fade in.
        fades = [f"fade=t=in:st={start - seek_offset:.3f}:d={fade:.3f}:alpha=1"] if fade and start > seek_offset else []
        start = max(0.0, start - seek_offset)
        if not end_before or duration <= 0:
            return f":enable='gte(t,{start:.3f})'", fades
        end = duration - end_before - seek_offset
        if end <= start:
            return None, []
        if fade:
            fades.append(f"fade=t=out:st={max(start, end - fade):.3f}:d={fade:.3f}:alpha=1")
        return f":enable='between(t,{start:.3f},{end:.3f})'", fades

    def _watermark_position(self) -> str:
        position = (self.config.get("watermark_position") or "top-right").lower()
        return position if position in ("top-left", "top-right", "bottom-left", "bottom-right") else "top-right"

    def _watermark_size(self) -> float:
        return min(50.0, max(2.0, float(self.config.get("watermark_size") or 12)))

    def _watermark_opacity(self) -> float:
        return min(1.0, max(0.05, float(self.config.get("watermark_opacity") or 0.7)))

    def _bitrate_flags(self) -> list:
        """-b:v / -maxrate / -bufsize from config. Shared by all encoders."""
        bitrate = self.config.get("video_bitrate") or DEFAULT_VIDEO_BITRATE
        maxrate = self.config.get("video_maxrate") or bitrate
        bufsize = self.config.get("video_bufsize") or _double_bitrate(bitrate)
        return ["-b:v", bitrate, "-maxrate", maxrate, "-bufsize", bufsize]

    def _build_hw_encoder_flags(self, output_mode: str) -> list:
        """
        Encoder flags for h264_qsv / h264_vaapi.

        Hardware encoders have no CRF and no -tune, so two things differ
        from the libx264 path:

        - Rate control is always bitrate-based (VIDEO_BITRATE / MAXRATE /
          BUFSIZE), in HLS mode too. VIDEO_CRF is ignored.
        - "-bf 0" (no B-frames) and, for QSV, "-look_ahead 0" stand in for
          -tune zerolatency on live outputs: nothing is held back inside
          the encoder, so nothing bursts out at end of file. See the
          zerolatency explanation in _build_x264_flags.
        """
        cmd = ["-c:v", self.video_encoder]

        if self.video_encoder == "h264_qsv":
            preset = self.config.get("video_preset", "veryfast")
            cmd += ["-preset", preset if preset in QSV_PRESETS else "veryfast"]
            # -forced_idr 1: without it QSV turns each keyframe forced on the
            # clock (-force_key_frames) into a plain I-frame, which the HLS
            # muxer can't cut at. Segments then came out 1.6, 2 or 30+ seconds
            # long, and viewers froze until each long one was finished.
            cmd += ["-forced_idr", "1"]
            # -async_depth 1: with FFmpeg's default of 4 frames in flight, QSV
            # failed part-way through some files ("device failed (-17)") and
            # the rest of the episode never aired. One frame at a time stopped
            # it (0 of 40 test runs, against 9 of 16) for about 10-20% less
            # speed. ADR 0018.
            cmd += ["-async_depth", "1"]
            if output_mode in ("rtmp", "srt"):
                cmd += ["-look_ahead", "0"]

        if output_mode in ("rtmp", "srt"):
            cmd += ["-bf", "0"]

        return cmd + self._bitrate_flags()

    def _build_x264_flags(self, output_mode: str) -> list:
        """Encoder flags for libx264 (software)."""
        cmd = [
            "-c:v", "libx264",
            "-preset", self.config.get("video_preset", "veryfast"),
        ]

        if output_mode in ("rtmp", "srt"):
            # -tune zerolatency: Minimize encoder internal buffering.
            #
            # By default, libx264 maintains two internal buffers that
            # add latency:
            #
            # 1. Lookahead buffer (~10 frames with veryfast): The encoder
            #    reads frames ahead to make smarter rate control decisions.
            #    These frames are decoded from input but not yet written
            #    to output.
            #
            # 2. B-frame reordering buffer: B-frames reference both past
            #    AND future frames, so the encoder must hold frames out
            #    of order before it can encode them.
            #
            # For file-to-file encoding, this buffering improves quality.
            # For live RTMP, it creates a problem: when FFmpeg hits EOF,
            # -re (which only paces the INPUT demuxer) has nothing left
            # to pace. The encoder flushes its entire buffer — ~0.5-1s
            # of content — in a single burst at full CPU speed. OBS
            # receives frames with correct timestamps but arriving all
            # at once, and can't display them at proper timing. The file
            # appears to end early.
            #
            # -tune zerolatency tells libx264:
            #   - rc-lookahead=0  (no lookahead buffer)
            #   - bframes=0       (no B-frames, no reordering delay)
            #   - Various other low-latency tweaks
            #
            # With these disabled, frames flow straight through the
            # encoder with essentially zero internal buffering. At EOF,
            # there's nothing left to flush. The last frame plays at its
            # correct timestamp because it was already sent in real time.
            #
            # Tradeoff: ~10-15% worse compression efficiency at the same
            # bitrate (B-frames are very efficient). At CBR 3000k for
            # TV content, the visual difference is imperceptible. This
            # is the standard tune for live streaming.
            cmd += ["-tune", "zerolatency"]

            # CBR encoding for live output.
            #
            # -b:v 3000k    Target bitrate. The encoder aims for this.
            # -maxrate 3000k  Hard ceiling. Encoder NEVER exceeds this.
            #                 Set equal to -b:v for true CBR.
            # -bufsize 6000k  Internal encoder buffer (2x bitrate is standard).
            #                 Larger = smoother output but more latency in
            #                 responding to complexity changes.
            #                 Smaller = more responsive but more bitrate jitter.
            #
            # Together these produce a predictable, smooth stream that
            # RTMP subscribers handle gracefully. No bitrate spikes means
            # no buffer floods means no micro-hitches.
            cmd += self._bitrate_flags()
        else:
            # CRF for HLS: quality-based, appropriate for segment files.
            # Viewers' HLS players have deep buffers that handle variable
            # bitrate gracefully. No zerolatency here — HLS benefits
            # from the encoder's lookahead and B-frames for quality.
            cmd += ["-crf", str(self.config.get("video_crf", 23))]

            # Optional ceiling (HLS_MAX_BITRATE). -maxrate caps the bitrate;
            # -bufsize is the window it is averaged over — two seconds'
            # worth here, so a short burst is allowed but a sustained busy
            # scene is held to the ceiling.
            ceiling = self.config.get("hls_max_bitrate")
            if ceiling:
                cmd += ["-maxrate", ceiling, "-bufsize", _double_bitrate(ceiling)]

        return cmd

    def _build_post_video_flags(self, output_mode: str) -> list:
        """Keyframe interval, audio, muxer queue and output. Same for every encoder."""
        cmd = []
        gap = self._gap

        # --- Keyframe interval ---
        # -g 48:          Maximum frames between keyframes.
        # -keyint_min 48: Minimum frames between keyframes.
        #
        # Setting both equal forces a keyframe at a fixed interval:
        #   At 24fps → keyframe every 2.0 seconds
        #   At 30fps → keyframe every 1.6 seconds
        #   At 25fps → keyframe every 1.92 seconds
        #
        # This matters for two reasons:
        #
        # 1. OBS sync at startup: When OBS connects to the RTMP stream
        #    (or reconnects after a file transition), it can't decode
        #    anything until it receives a keyframe. Without this flag,
        #    libx264 places keyframes based on scene detection — could be
        #    2 seconds, could be 10+. During that wait, OBS shows garbled
        #    video. With -g 48, OBS waits at most ~2 seconds.
        #
        # 2. Seeking accuracy: If crash recovery seeks into the middle
        #    of a file, the decoder needs a nearby keyframe to start from.
        cmd += ["-g", "48", "-keyint_min", "48"]

        # HLS can only cut a segment at a keyframe. "Every 48 frames" lands
        # at a different time for every frame rate (1.6s at 30fps, 1.92s at
        # 25fps), so segments came out up to twice the requested length and
        # the first segment of each new file reached players late — late
        # enough to drain their buffer at a file transition. Forcing a
        # keyframe on the clock, at exact multiples of the segment length,
        # makes every segment the same duration whatever the source.
        if output_mode == "hls":
            seg = self.config.get("hls_segment_duration", 1)
            cmd += ["-force_key_frames", f"expr:gte(t,n_forced*{seg})"]

        # --- Audio encoding ---
        #
        # -af aresample=async=1:first_pts=0
        #
        #   Active audio/video sync correction — the key desync fix.
        #
        #   The video encoder (libx264) and audio encoder (AAC) run as
        #   separate internal queues inside FFmpeg. -re paces the demuxer,
        #   but the two encoder queues don't share a clock. Under load
        #   (complex scenes), the video queue backs up slightly while the
        #   audio queue keeps going. Each individual timing slip is <1ms
        #   and invisible, but they accumulate in one direction. After
        #   15-20 minutes the total drift crosses the audible threshold.
        #
        #   aresample=async=1 tells FFmpeg: "continuously monitor where
        #   the audio timestamps are relative to where they SHOULD be.
        #   If they drift by more than 1 sample, stretch or compress the
        #   audio to pull it back." Drift never accumulates because it's
        #   corrected as fast as it appears.
        #
        #   first_pts=0 ensures the very first audio sample starts at
        #   timestamp 0 — same as the first video frame. Without this,
        #   some source files have audio that starts at a nonzero offset
        #   (e.g., 23ms) which creates an initial desync that persists
        #   through the entire file.
        #
        # -ar 48000: Force output audio to 48kHz.
        #   FLV (the RTMP container) calculates audio timestamps from the
        #   sample rate. Mixed sample rates across files (44100, 48000,
        #   etc.) can cause FLV timestamp drift. 48kHz is the video
        #   standard and normalizes everything.
        #
        # -ac 2: Force stereo output.
        #   Mixed channel layouts across files (mono, stereo, 5.1) can
        #   confuse OBS's audio decoder. Normalizing to stereo prevents
        #   this.
        # ================================================================
        # AUDIO FILTER CHAIN (-af)
        # ================================================================

        # Active audio/video sync correction.
        # (See detailed explanation in the comment block above.)
        #
        # NOTE on EOF padding (tpad/apad): We intentionally do NOT pad
        # the end of files. -re only paces the input demuxer. Once input
        # hits EOF, any filter-generated content (tpad cloned frames,
        # apad silence) flushes at full CPU speed — not realtime. OBS
        # receives a burst of packets whose timestamps span seconds but
        # arrive in milliseconds. This corrupts OBS's timing state and
        # poisons audio for the NEXT file (silence, then garbled desync).
        #
        # The tradeoff: the last ~0.5s of each file may play slightly
        # compressed in time due to the encoder's lookahead flush. This
        # is imperceptible in practice — nginx-rtmp's drop_idle_publisher
        # holds the last frame for 15s between files anyway.
        cmd += [
            # With a gap: `gap` seconds of silence first (adelay, on every
            # channel); outside HLS mode, also paced like the video (arealtime).
            "-af", "aresample=async=1:first_pts=0"
                   + (f",adelay={int(gap * 1000)}:all=1" if gap else "")
                   + (",arealtime" if gap and output_mode != "hls" else ""),
            "-c:a", "aac",
            "-ar", "48000",
            "-ac", "2",
            "-b:a", self.config.get("audio_bitrate", "128k"),
        ]

        # --- Muxer queue ---
        # -max_muxing_queue_size 4096
        #
        # The FLV muxer interleaves audio and video packets by timestamp
        # order. Internally it maintains a queue for each stream. When one
        # encoder (say video during a complex scene) falls behind the
        # other (audio keeps going), the audio queue grows while waiting
        # for the video to catch up. If the queue exceeds its default
        # limit (128 packets), the muxer drops packets.
        #
        # Dropped packets cause timestamp gaps in the output. OBS receives
        # a stream with holes in it and its decoder state gradually
        # corrupts — audio and video timelines diverge, and eventually
        # the desync becomes severe enough that audio sounds like it
        # belongs to a different file.
        #
        # 4096 packets gives the muxer plenty of room to absorb temporary
        # rate mismatches between the encoders without ever dropping.
        cmd += ["-max_muxing_queue_size", "4096"]

        # --- Output ---
        if output_mode == "rtmp":
            cmd += self._build_rtmp_output()
        elif output_mode == "hls":
            cmd += self._build_hls_output()
        elif output_mode == "srt":
            cmd += self._build_srt_output()

        return cmd

    def _build_rtmp_output(self) -> list:
        """
        Build RTMP output flags.

        -flvflags no_duration_filesize:
            Disables FLV header rewrite at close. Live RTMP outputs aren't
            seekable, so FFmpeg's attempt to rewrite the header stalls the
            muxer during its final buffer drain. This stall is the
            "last 0.5s freeze + audio cutout" that plagued earlier versions.
            Disabling it lets FFmpeg exit cleanly after the last packet.

        -f flv:
            FLV is the container format for RTMP. Mandatory.
        """
        return [
            "-flvflags", "no_duration_filesize",
            "-f", "flv",
            self.config["rtmp_url"],
        ]

    def _build_hls_output(self) -> list:
        """
        Build HLS output flags.

        FFmpeg cuts the file into .ts segments and keeps its own list of
        them. That list is NOT what viewers get — the playout reads it to
        learn which segments are finished and how long each is, and
        publishes them into the live playlist when their time comes.

        -hls_list_size 0          keep every segment in the list
        -hls_playlist_type event  the list only ever grows, and is closed
                                  with an end marker when the file is done —
                                  which is how the playout knows it is.
        """
        listing, segment_pattern = self._hls_target
        return [
            "-f", "hls",
            "-hls_time", str(self.config.get("hls_segment_duration", 1)),
            "-hls_list_size", "0",
            "-hls_playlist_type", "event",
            "-hls_segment_filename", segment_pattern,
            str(listing),
        ]

    # =========================================================================
    # HLS MODE — prepare a file ahead of air, then put it on air
    # =========================================================================

    def prepare(self, media_path: Path, seek_offset: float = 0.0, audio_track: int = 0,
                subtitle_track: int = -1, video_track: int = 0, duration: float = 0.0, is_show: bool = True):
        """Start encoding a file ahead of air. Returns a handle for air()."""
        def build(listing, segment_pattern):
            return self._build_command(media_path, seek_offset, audio_track, subtitle_track,
                                       video_track, hls_target=(listing, segment_pattern),
                                       duration=duration, is_show=is_show)
        prepared = self.playout.prepare(build, seek_offset, 0, media_path.name, self._log_stderr)
        prepared.gap = self._gap          # set by _build_command for this file
        prepared.ends_at = duration or None
        # If FFmpeg fails part-way, the playout encodes the rest from where
        # it got to: the same file and tracks, seeking like a resume after
        # a restart (so no gap of black before it).
        prepared.carry_on = lambda position: self.prepare(media_path, position, audio_track, subtitle_track,
                                                          video_track, duration=duration, is_show=is_show)
        self._active.append(prepared)
        return prepared

    def prepare_filler(self, definition: dict, seconds: float, folder: Path, ends_at: float = None,
                       spare: float = 0):
        """
        Start making a filler ahead of air (see filler.py): `definition` is
        one of the channel's fillers, `folder` is where its background and
        audio files are looked for. Returns a handle for air(), like prepare().

        ends_at  the wall-clock time it will end, for {time} in the message.
        spare    extra seconds made beyond `seconds` (the countdown still
                 counts to `seconds`). A filler that is stopped at a set time
                 is made a little long, so a late start can't leave it short.
        """
        size = self.output_size or filler.DEFAULT_SIZE
        run = self.playout.run_id
        self._fillers = getattr(self, "_fillers", 0) + 1
        # Named file_<run>_...: the playout clears such files away at the next start.
        texts = filler.text_filters(definition, folder, size, self.playout.dir, f"file_{run}_filler{self._fillers}",
                                    f"file_{run}_font", seconds, ends_at, definition.get("next", ""))
        for old in self.playout.dir.glob(f"file_{run}_filler{self._fillers - 2}_*.txt"):
            try:
                old.unlink()              # the filler before last has long finished encoding
            except OSError:
                pass

        def build(listing, segment_pattern):
            self._gap, self._hls_target = 0, (listing, segment_pattern)
            cmd = ["ffmpeg", "-hide_banner"]
            if self.video_encoder == "h264_vaapi":
                cmd += ["-vaapi_device", self.config.get("vaapi_device") or "/dev/dri/renderD128"]
            # Read at the same pace as a file: the first stretch fast, then real time.
            pace = ["-readrate", "1", "-readrate_initial_burst", str(self.encode_ahead)] if self.encode_ahead else ["-re"]
            inputs, _ = filler.inputs(definition, folder, size, pace)
            filters = filler.picture_filters(size, texts)
            if self.video_encoder == "h264_qsv":
                filters.append("format=nv12")
            elif self.video_encoder == "h264_vaapi":
                filters += ["format=nv12", "hwupload"]
            cmd += inputs + ["-map", "0:v:0", "-map", "1:a:0", "-vf", ",".join(filters)]
            cmd += self._build_hw_encoder_flags("hls") if self.video_encoder != "libx264" else self._build_x264_flags("hls")
            # -t: the inputs are endless (a colour, a looped file), so the length is set here.
            cmd += ["-t", f"{seconds + spare:.3f}"]
            return cmd + self._build_post_video_flags("hls")

        label = f"filler '{definition.get('name', '')}' ({seconds:.0f}s)"
        prepared = self.playout.prepare(build, 0, 0, label, self._log_stderr, in_own_folder=True)
        self._active.append(prepared)
        return prepared

    def air(self, prepared, pause_requested=None, resume_requested=None,
            skip_requested=None, restart_requested=None, on_encoded=None, until: float = None) -> str:
        """Broadcast a prepared file. Returns "finished", "skip" or "restart"."""
        # If this is interrupted (shutdown arrives as an exception), the file
        # stays in self._active so that stop() can end its FFmpeg.
        result = self.playout.air(
            prepared,
            pause_requested=pause_requested, resume_requested=resume_requested,
            skip_requested=skip_requested, restart_requested=restart_requested,
            on_position=self.on_position_update, on_encoded=on_encoded,
            position_interval=POSITION_UPDATE_INTERVAL, until=until,
        )
        # The encodes that carried on after a failure are done with too.
        piece = prepared
        while piece is not None:
            if piece in self._active:
                self._active.remove(piece)
            piece = piece.followed_by
        self.last_failed = result == "finished" and self.playout.last_failed
        self.encoder_failures = self.playout.encoder_failures
        return result

    def discard(self, prepared):
        """Throw away a prepared file that will not be aired."""
        self.playout.discard(prepared)
        if prepared in self._active:
            self._active.remove(prepared)

    def _build_srt_output(self) -> list:
        """Build SRT output flags for low-latency streaming."""
        srt_url = self.config.get("srt_url", "")
        if not srt_url:
            raise ValueError("SRT_URL must be set when OUTPUT_MODE=srt")
        return ["-f", "mpegts", srt_url]

    # =========================================================================
    # STDERR LOGGING
    # =========================================================================

    def _hide(self, text: str) -> str:
        """The log never shows a stream key (see without_key)."""
        return _hidden(text, (self.config.get("rtmp_url"), self.config.get("srt_url")))

    def _log_stderr(self, proc: subprocess.Popen):
        """
        Read FFmpeg stderr in a background thread.

        FFmpeg writes all output to stderr (even non-errors). Without a
        reader thread, the pipe buffer fills up and FFmpeg blocks — which
        manifests as a random playback freeze.

        We log errors prominently and suppress the rest to keep logs clean.
        """
        try:
            for raw in proc.stderr:
                line = self._hide(raw.decode("utf-8", errors="ignore").strip())
                if not line:
                    continue

                low = line.lower()

                # Suppress known noise that doesn't indicate real problems
                if any(skip in low for skip in (
                    "last message repeated",
                    "discarding id3 tags",
                    "av_interleaved_write_frame",  # Normal at EOF
                    # Windows: FFmpeg's own list of segments can't be swapped
                    # in for the instant the playout is reading it. The
                    # playout handles that (see playout.py); it isn't an error.
                    "failed to rename file",
                )):
                    continue

                if any(k in low for k in ("error", "invalid", "failed")):
                    logger.error(f"FFmpeg: {line}")
                elif "warning" in low:
                    logger.warning(f"FFmpeg: {line}")
                else:
                    logger.debug(f"FFmpeg: {line}")
        except Exception:
            pass  # Process died, that's expected


# =============================================================================
# UTILITY
# =============================================================================

def choose_track(streams: list, wanted, number: int) -> int:
    """
    Which of a file's sound (or subtitle) tracks to use.

    A show's setting is a track NUMBER, but files of one show don't always
    keep their tracks in the same order: English may be track 0 in two
    episodes and track 1 in the rest. So when the track was chosen from the
    list in the schedule editor, its language and title are kept too
    (`wanted`: {"language", "title"}), and the track is found by those:

      1. the track with that language and that title;
      2. failing that, the one with that title;
      3. failing that, one in that language — the numbered one if it is in
         that language, otherwise the first that is.

    With nothing kept, or nothing in the file that matches, the number
    stands. `streams` is the list probe() gives; the result is a position
    in it.
    """
    if not isinstance(wanted, dict) or number < 0 or not streams:
        return number
    language, title = (str(wanted.get(key) or "").strip().lower() for key in ("language", "title"))
    has = lambda stream, key, value: str(stream.get(key) or "").strip().lower() == value
    if language or title:
        exact = [i for i, s in enumerate(streams) if has(s, "language", language) and has(s, "title", title)]
        if exact:
            return exact[0]
    if title:
        named = [i for i, s in enumerate(streams) if has(s, "title", title)]
        if named:
            return named[0]
    if language:
        spoken = [i for i, s in enumerate(streams) if has(s, "language", language)]
        if spoken:
            return number if number in spoken else spoken[0]
    return number


def _parse_resolution(value: str) -> Optional[tuple]:
    """
    Parse "1280x720" → (1280, 720). Empty string → None (normalization off).

    Raises ValueError on anything else, including odd dimensions, which
    4:2:0 video cannot represent.
    """
    value = (value or "").strip().lower()
    if not value:
        return None
    try:
        w, h = (int(part) for part in value.split("x"))
    except ValueError:
        raise ValueError(f"OUTPUT_RESOLUTION must look like 1280x720, got '{value}'")
    if w <= 0 or h <= 0 or w % 2 or h % 2:
        raise ValueError(f"OUTPUT_RESOLUTION needs positive, even dimensions, got '{value}'")
    return (w, h)


def _double_bitrate(bitrate_str: str) -> str:
    """
    Double a bitrate string like "3000k" → "6000k".

    Used to calculate the default -bufsize (2× the target bitrate).
    Falls back to "6000k" if parsing fails.
    """
    try:
        if bitrate_str.lower().endswith("k"):
            value = int(bitrate_str[:-1])
            return f"{value * 2}k"
        elif bitrate_str.lower().endswith("m"):
            value = float(bitrate_str[:-1])
            return f"{value * 2}m"
        else:
            return f"{int(bitrate_str) * 2}"
    except (ValueError, TypeError):
        return "6000k"
