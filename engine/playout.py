"""
playout.py — HLS playout: encode ahead, publish on the clock
=============================================================

HOW HLS OUTPUT USED TO WORK
  Each file's FFmpeg wrote straight into the live playlist, in real time.
  When a file ended there was a hole of a second or two — one FFmpeg
  exiting, the next starting, its first segment being made — and the
  stream's timestamps jumped across it. Viewers' players had to absorb
  that at every file change.

HOW IT WORKS NOW
  Encoding and publishing are separate jobs:

    FFmpeg (one per file)      encodes into a holding area, running a
                               little ahead of air (ENCODE_AHEAD seconds).
    Playout (this module)      owns the live playlist. On the wall clock,
                               it lists each segment at the moment that
                               segment goes to air.

  Because encoding runs ahead, the current file is fully encoded shortly
  before it finishes airing. At that point the broadcaster picks the next
  item and starts encoding its opening, so those segments are waiting when
  their moment comes. There is no hole at a file change, and since this
  module writes the timestamps itself, they are continuous: each segment
  starts exactly where the last one ended.

WHAT A VIEWER'S PLAYER SEES
  One playlist, stream.m3u8, with a rolling window of segments, an
  EXT-X-DISCONTINUITY marker at each file change (each file's internal
  timestamps start again from zero), and an EXT-X-PROGRAM-DATE-TIME on
  every segment giving the wall-clock time it airs.

WHEN THINGS DON'T GO TO PLAN
  If a segment isn't ready when its time comes (Skip was pressed, so the
  next file wasn't prepared; or the machine can't encode fast enough), the
  playout simply waits for it and carries on from then. That is the same
  hole as before — but now only in those cases, not at every file change.

  If FFmpeg fails part-way through a file (Quick Sync can stop with
  "device failed"), the file is not over: a new encode is started from
  the point the failed one reached, and aired once the segments already
  made run out (an EXT-X-DISCONTINUITY marks the join). This is done up
  to MAX_CARRY_ONS times per file. Every such failure is logged as one,
  in the same searchable form ("Encoder failed mid-file: ..."), never as
  a normal end; a file that is given up on counts as a failed file.
"""

import logging
import math
import os
import subprocess
import threading
import time

import procutil
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# How far ahead of air FFmpeg encodes, in seconds. This is also how long
# before the end of a file the next one gets picked and prepared. Larger =
# more margin for slow-starting files; smaller = schedule edits and rescans
# take effect sooner. Disk use is tiny either way (this many seconds of video).
ENCODE_AHEAD = 30

# Segments that have left the playlist are kept this long before deletion,
# for viewers still downloading them.
DELETE_AFTER = 60

# A segment later than this at its air time counts as a real interruption
# (logged, and the clock restarts from "now") rather than loop jitter.
LATE_TOLERANCE = 0.3

# How many times a file whose FFmpeg failed part-way is carried on from
# where it got to, before the rest of it is given up on.
MAX_CARRY_ONS = 3

# A failure this close to the end of the file isn't carried on: the
# little that is missing isn't worth a new encode.
NEAR_END = 5.0


class Prepared:
    """One file being encoded (or finished encoding) into the holding area."""

    def __init__(self, number: int, proc: subprocess.Popen, listing: Path, prefix: str,
                 seek_offset: float, gap: float, label: str):
        self.number = number
        self.proc = proc
        self.listing = listing        # FFmpeg's own playlist for this file
        self.prefix = prefix          # segment files are <prefix><n>.ts
        self.seek_offset = seek_offset
        self.gap = gap
        self.label = label
        self.suspended = False
        self._text = ""               # Windows: the last copy of the listing taken
        self.carry_on = None          # callable(position) -> Prepared encoding the rest from there
        self.ends_at = None           # where the file ends, seconds into it (None: not known)
        self.followed_by = None       # the encode carrying on after this one failed

    def _read_listing(self, exited: bool) -> str:
        """
        FFmpeg's playlist for this file, as text.

        FFmpeg updates it by writing <name>.tmp and renaming that over the
        old one, and Windows refuses the rename while anyone has the old one
        open — which a reader looking 20 times a second soon does. FFmpeg
        then carries on without it, so the list falls behind and can end up
        missing the file's last segments. So on Windows the listing is never
        opened where FFmpeg puts it: it is moved aside first and the copy
        read. Every update is the complete list, so the latest copy is all
        that is needed until the next one arrives.
        """
        if os.name != "nt":
            return self.listing.read_text(encoding="utf-8")
        taken = self.listing.with_suffix(".taken")
        try:
            os.replace(self.listing, taken)
            self._text = taken.read_text(encoding="utf-8")
        except OSError:
            pass                      # nothing new since the last look
        if exited and "#EXT-X-ENDLIST" not in self._text:
            # The finished list wasn't picked up above: something else (a
            # virus scanner, say) had it open, or FFmpeg's last rename was
            # refused and it is still in its .tmp. FFmpeg has gone, so both
            # can simply be read where they are.
            for leftover in (self.listing, self.listing.with_suffix(".list.tmp")):
                try:
                    text = leftover.read_text(encoding="utf-8")
                except OSError:
                    continue
                if text.count("#EXTINF:") >= self._text.count("#EXTINF:"):
                    self._text = text
        return self._text

    def remove_listing(self):
        for suffix in (".list", ".taken", ".list.tmp"):
            _remove(self.listing.with_suffix(suffix))

    def segments(self) -> tuple:
        """
        What FFmpeg has finished so far: ([(file name, seconds), ...], done).
        `done` is True once the whole file is encoded.
        """
        # Asked before reading: a list read after FFmpeg has gone is the final
        # one, where "gone" noticed after reading could close a stale list.
        exited = self.proc.poll() is not None
        try:
            text = self._read_listing(exited)
        except OSError:
            return [], exited

        found, duration = [], None
        for line in text.splitlines():
            if line.startswith("#EXTINF:"):
                try:
                    duration = float(line[8:].split(",")[0])
                except ValueError:
                    duration = None
            elif line and not line.startswith("#") and duration is not None:
                found.append((Path(line).name, duration))
                duration = None
        done = "#EXT-X-ENDLIST" in text or exited
        return found, done

    def stop(self):
        """Stop encoding (if still running) and wait for FFmpeg to go."""
        if self.proc.poll() is not None:
            return
        if self.suspended:
            self.resume()
        try:
            self.proc.stdin.write(b"q")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def suspend(self):
        self.suspended = procutil.suspend(self.proc)

    def resume(self):
        if self.suspended:
            procutil.resume(self.proc)
        self.suspended = False


class HlsPlayout:

    def __init__(self, hls_dir: Path, window: int):
        # Absolute: a filler's FFmpeg is started in this folder (see prepare).
        self.dir = Path(hls_dir).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.playlist = self.dir / "stream.m3u8"
        self.window_size = window

        # Unique per run, and part of every segment name: a browser that
        # cached "segment 5" from an earlier run must never be handed it
        # again under the same name.
        self.run_id = format(int(time.time()), "x")
        self.count = 0                 # files prepared so far this run

        self.window = []               # entries currently in the playlist
        self.retired = []              # (file name, time it left the playlist)
        self.air_clock = None          # wall-clock time the next segment airs
        self.new_file = True           # next published segment starts a file
        self.last_failed = False       # did the last aired file produce nothing, or get given up on?
        self.encoder_failures = 0      # times FFmpeg failed part-way through the last aired file
        self._gave_up = False

        # Carry the numbering on from the previous run, so a player that is
        # still open sees the sequence continue rather than start again.
        self.media_sequence, self.discontinuity_sequence = self._read_previous()
        self._sweep_leftovers()

    # =========================================================================
    # PREPARE — start encoding a file into the holding area
    # =========================================================================

    def prepare(self, build_command, seek_offset: float, gap: float, label: str, log_stderr,
                in_own_folder: bool = False) -> Prepared:
        """
        build_command(listing_path, segment_pattern) must return the FFmpeg
        command; the controller owns everything about how a file is encoded.
        in_own_folder starts FFmpeg inside the holding area, for a command
        that names helper files there without a path (a filler's text and font).
        """
        self.count += 1
        prefix = f"seg_{self.run_id}_{self.count}_"
        listing = self.dir / f"file_{self.run_id}_{self.count}.list"   # not served to viewers
        command = build_command(listing, str(self.dir / f"{prefix}%d.ts"))

        logger.debug(f"FFmpeg command: {' '.join(command)}")
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, creationflags=procutil.NO_WINDOW,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                cwd=str(self.dir) if in_own_folder else None)
        threading.Thread(target=log_stderr, args=(proc,), daemon=True,
                         name=f"FFmpegStderr-{proc.pid}").start()
        logger.info(f"Encoding ahead: {label} (PID: {proc.pid})")
        return Prepared(self.count, proc, listing, prefix, seek_offset, gap, label)

    def discard(self, prepared: Prepared, keep_aired: int = 0):
        """Stop a file's encode and delete what it made that never aired."""
        if prepared is None:
            return
        prepared.stop()
        segments, _ = prepared.segments()
        for name, _ in segments[keep_aired:]:
            _remove(self.dir / name)
        # FFmpeg may have been part-way through one more segment.
        _remove(self.dir / f"{prepared.prefix}{len(segments)}.ts")
        prepared.remove_listing()

    def _carry_on(self, prepared: Prepared, segments: list):
        """
        Called once an encode is over. If its FFmpeg failed part-way through
        the file, log that as a failure and start encoding the rest of the
        file from where it got to. Returns that new encode, or None: the
        encode ended normally, failed before making anything (a file that
        won't play at all, handled as before), can't be carried on (a
        filler), was all but finished, or has failed too many times.
        """
        code = prepared.proc.poll()
        if code in (None, 0) or prepared.carry_on is None:
            return None
        if not segments and not self.encoder_failures:
            return None               # never got going: not a mid-file failure

        # FFmpeg may have been part-way through one more segment.
        _remove(self.dir / f"{prepared.prefix}{len(segments)}.ts")
        self.encoder_failures += 1
        reached = prepared.seek_offset + max(0.0, sum(seconds for _, seconds in segments) - prepared.gap)
        missing = max(0.0, prepared.ends_at - reached) if prepared.ends_at else None
        said = f"Encoder failed mid-file: {prepared.label} at {_clock(reached)} (exit code {code})"

        if missing is not None and missing <= NEAR_END:
            logger.warning(f"{said} — only {missing:.1f}s were left, not carrying on")
            return None
        if self.encoder_failures > MAX_CARRY_ONS:
            self._gave_up = True
            logger.error(f"{said} — gave up after {MAX_CARRY_ONS} attempts, "
                         f"{_clock(missing) if missing is not None else 'the rest'} not aired")
            return None

        logger.warning(f"{said} — carrying on from there ({self.encoder_failures}/{MAX_CARRY_ONS})")
        try:
            following = prepared.carry_on(reached)
        except Exception as e:
            self._gave_up = True
            logger.error(f"{said} — couldn't carry on ({e}), "
                         f"{_clock(missing) if missing is not None else 'the rest'} not aired")
            return None
        prepared.followed_by = following
        return following

    # =========================================================================
    # AIR — publish a prepared file's segments in real time
    # =========================================================================

    def air(self, prepared: Prepared, pause_requested=None, resume_requested=None,
            skip_requested=None, restart_requested=None,
            on_position=None, on_encoded=None, position_interval: float = 10.0,
            until: float = None) -> str:
        """
        Put a prepared file on air and return when its last segment has
        been published: "finished", "skip" or "restart".

        on_encoded(ends)    called once, when this file is completely
                            encoded — the cue to pick and prepare the next.
                            `ends` is the wall-clock time this file will
                            finish airing, which is when the next begins.
        until               a wall-clock time to stop at, whatever is left
                            (a filler before a timed change). The change
                            lands within about half a segment of it.
        on_position(secs)   called every position_interval seconds with how
                            far into the file the broadcast has got.

        If FFmpeg fails part-way through, the rest of the file is encoded
        afresh from where it got to (see _carry_on) and aired after what
        was already made: `prepared` then moves on to that new encode, and
        everything above (until, on_encoded, positions) carries on with it.
        """
        aired = 0                 # segments of the current encode published
        aired_seconds = 0.0
        told_encoded = False
        last_position = 0.0
        carried = None            # the encode carrying on after the current one failed
        self.new_file = True
        self.encoder_failures = 0
        self._gave_up = False

        while True:
            now = time.time()
            segments, done = prepared.segments()

            if done and not told_encoded and carried is None:
                carried = self._carry_on(prepared, segments)

            if done and not told_encoded and carried is None:
                told_encoded = True
                if prepared.proc.poll() not in (None, 0) and not segments and not self.encoder_failures:
                    logger.warning(f"FFmpeg produced nothing for {prepared.label} "
                                   f"(exit code {prepared.proc.returncode}) — moving on")
                if on_encoded:
                    try:
                        left = sum(seconds for _, seconds in segments[aired:])
                        ends = (self.air_clock if self.air_clock is not None else now) + left
                        on_encoded(min(ends, until) if until is not None else ends)
                    except Exception as e:
                        logger.error(f"Preparing the next item failed: {e}", exc_info=True)

            # ---- controls ----
            if skip_requested is not None and skip_requested.is_set():
                skip_requested.clear()
                logger.info("Skip signal received — stopping this file")
                self.discard(prepared, keep_aired=aired)
                self.discard(carried)
                return "skip"

            if restart_requested is not None and restart_requested.is_set():
                restart_requested.clear()
                logger.info("Restart signal received — stopping this file")
                self.discard(prepared, keep_aired=aired)
                self.discard(carried)
                return "restart"

            if pause_requested is not None and pause_requested.is_set():
                pause_requested.clear()
                logger.info("Pause signal received — holding the broadcast")
                prepared.suspend()      # or it would keep encoding further and further ahead
                if carried is not None:
                    carried.suspend()
                while not (resume_requested is not None and resume_requested.is_set()):
                    if (skip_requested is not None and skip_requested.is_set()) or \
                       (restart_requested is not None and restart_requested.is_set()):
                        break           # handled at the top of the next loop
                    time.sleep(0.1)
                if resume_requested is not None:
                    resume_requested.clear()
                prepared.resume()
                if carried is not None:
                    carried.resume()
                logger.info("Resuming the broadcast")
                self.air_clock = None   # the clock restarts from now
                continue

            # ---- publish everything that is due ----
            if self.air_clock is None:
                self.air_clock = now
            while aired < len(segments) and now >= self.air_clock:
                if until is not None and self.air_clock + segments[aired][1] / 2 > until:
                    break                 # this one would run past the stopping time
                late = now - self.air_clock
                if late > LATE_TOLERANCE and aired == 0:
                    # The file wasn't ready at its air time: the very first
                    # file after starting, or one that couldn't be prepared
                    # in advance (Skip was pressed). The clock restarts here.
                    if self.window:
                        logger.info(f"{prepared.label}: first segment was {late:.1f}s late — a brief hold for viewers")
                    self.air_clock = now
                elif late > 2.0:
                    logger.warning(f"Encoding is not keeping up ({late:.1f}s late) — viewers will see a stall")
                    self.air_clock = now
                name, duration = segments[aired]
                self._publish(name, duration)
                aired += 1
                aired_seconds += duration

            if until is not None and self.air_clock >= until - 1 and (
                    (aired >= len(segments) and carried is None)       # not while switching to a carry-on
                    or (aired < len(segments) and self.air_clock + segments[aired][1] / 2 > until)):
                # Time is up. Whatever else was made is not needed.
                self.discard(prepared, keep_aired=aired)
                self.discard(carried)
                self.last_failed = self._gave_up or (aired == 0 and not self.encoder_failures)
                return "finished"

            if aired == len(segments) and done:
                prepared.remove_listing()
                if carried is not None:
                    # Everything the failed encode made has aired: on to the
                    # one carrying on. Its timestamps start again from zero.
                    prepared, carried = carried, None
                    aired, aired_seconds, last_position = 0, 0.0, 0.0
                    self.new_file = True
                    continue
                # Nothing at all came out of it, or the rest was given up on.
                self.last_failed = self._gave_up or (aired == 0 and not self.encoder_failures)
                return "finished"

            # ---- position, for resuming after a crash ----
            if on_position and aired_seconds - last_position >= position_interval:
                last_position = aired_seconds
                try:
                    on_position(prepared.seek_offset + max(0.0, aired_seconds - prepared.gap))
                except Exception as e:
                    logger.warning(f"Position update callback failed: {e}")

            time.sleep(0.05)

    # =========================================================================
    # THE PLAYLIST
    # =========================================================================

    def _publish(self, name: str, duration: float):
        """Add one segment to the live playlist, airing at self.air_clock."""
        self.window.append({"name": name, "duration": duration,
                            "airs": self.air_clock, "new_file": self.new_file})
        self.new_file = False
        self.air_clock += duration

        while len(self.window) > self.window_size:
            gone = self.window.pop(0)
            self.media_sequence += 1
            if gone["new_file"]:
                self.discontinuity_sequence += 1
            self.retired.append((gone["name"], time.time()))

        while self.retired and time.time() - self.retired[0][1] > DELETE_AFTER:
            old = self.retired.pop(0)[0]
            if not _remove(self.dir / old):
                # Windows: still being sent to a slow viewer. Come back to it.
                self.retired.append((old, time.time()))

        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            f"#EXT-X-TARGETDURATION:{math.ceil(max(e['duration'] for e in self.window))}",
            f"#EXT-X-MEDIA-SEQUENCE:{self.media_sequence}",
            f"#EXT-X-DISCONTINUITY-SEQUENCE:{self.discontinuity_sequence}",
        ]
        for entry in self.window:
            if entry["new_file"]:
                lines.append("#EXT-X-DISCONTINUITY")
            stamp = datetime.fromtimestamp(entry["airs"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            lines += [f"#EXT-X-PROGRAM-DATE-TIME:{stamp}", f"#EXTINF:{entry['duration']:.6f},", entry["name"]]

        # Written to a temporary file and swapped in, so a viewer can never
        # fetch a half-written playlist.
        temporary = self.playlist.with_suffix(".m3u8.tmp")
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # On Windows the swap is refused for the instant a viewer's request
        # has the playlist open. That clears in milliseconds, so try again
        # briefly; if it never clears, this update is skipped and the next
        # segment's update carries the same information.
        for attempt in range(10):
            try:
                os.replace(temporary, self.playlist)
                break
            except PermissionError:
                time.sleep(0.02)

    def _read_previous(self) -> tuple:
        """Where the last run's playlist left off: (media seq, discontinuity seq)."""
        try:
            text = self.playlist.read_text(encoding="utf-8")
        except OSError:
            return 0, 0
        media = discontinuity = 0
        for line in text.splitlines():
            if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                media = int(line.split(":")[1])
            elif line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
                discontinuity = int(line.split(":")[1])
        # Everything it listed is now behind us.
        return media + text.count("#EXTINF:"), discontinuity + text.count("#EXT-X-DISCONTINUITY\n") + 1

    def _sweep_leftovers(self):
        """Clear the previous run's files. Its playlist stays until we publish."""
        for leftover in list(self.dir.glob("*.ts")) + list(self.dir.glob("file_*")):
            if not leftover.name.startswith((f"seg_{self.run_id}_", f"file_{self.run_id}_")):
                _remove(leftover)

    def shutdown(self, *prepared):
        for item in prepared:
            if item is not None:
                item.stop()


def _clock(seconds: float) -> str:
    """34:56, or 1:02:03 past an hour — a position in a file, for the log."""
    whole = int(max(0.0, seconds))
    hours, rest = divmod(whole, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def _remove(path: Path) -> bool:
    """Delete a file. False if it is there but can't be deleted just now."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True
