"""
durations.py — how long each file is, remembered
================================================

Choosing something that FITS a stretch of time (before a timed schedule
starts, say) means knowing lengths before picking, and asking FFmpeg about
a whole library at that moment would take far too long. So every file's
length is kept in the channel's database, in the `duration` column of
`episodes` and `intermissions` (seconds; empty until known).

It is filled in three ways:
  - whenever a file is probed to be played (always the freshest value);
  - by fill_in_background(), which works through the files that have none
    after each scan — but only on a channel with a timed schedule, and only
    for the shows and intermission types that channel uses (unless the
    channel's READ_ALL_LENGTHS setting asks for the whole library), one at a
    time, while the channel is on air;
  - on the spot by length_of(), for a file that is needed before then.

A file replaced by a different one under the same name keeps its old
length until it next plays. Nothing relies on a stored length being exact:
what goes to air is always measured again.
"""

import logging
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import procutil
from scanner import real_path

logger = logging.getLogger(__name__)

TABLES = {"episode": "episodes", "intermission": "intermissions"}


# The background pass must never be what makes a broadcast stutter: it
# competes with the encoders for the processor and for the media drive, and
# every channel sharing a library runs its own. So it goes one file at a
# time with a breath between them, at the lowest priority there is.
BACKGROUND_PAUSE = 0.5
_LOW_PRIORITY = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)       # Windows; elsewhere the pause does the work


def probe_seconds(path, background: bool = False) -> float:
    """A file's length in seconds, or None if FFmpeg can't tell."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            creationflags=procutil.NO_WINDOW | (_LOW_PRIORITY if background else 0))
        seconds = float(result.stdout.strip().splitlines()[0])
        return seconds if seconds > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def store(db_path: str, kind: str, row_id: int, seconds: float):
    """Remember a length. kind: "episode" or "intermission"."""
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute(f"UPDATE {TABLES[kind]} SET duration = ? WHERE id = ?", (seconds, row_id))
        conn.commit()
    finally:
        conn.close()


def length_of(db_path: str, kind: str, row_id: int, path, known=None) -> float:
    """
    A file's length: the stored one if there is one (pass it as `known` to
    save the lookup), otherwise measured now and stored. None if it can't
    be measured.
    """
    if known:
        return known
    path = real_path(path)              # a shortcut is measured through to its file
    if not path.is_file():
        return None
    seconds = probe_seconds(path)
    if seconds:
        store(db_path, kind, row_id, seconds)
    return seconds


def unknown(db_path: str, shows=None, types=None) -> list:
    """
    [(kind, id, path)] for every file with no stored length.

    `shows` and `types` limit it to what a channel needs: the titles of its
    ticked shows and the names of its ticked intermission types, in any
    capitalization. With neither given, the whole library is returned.
    """
    found = []
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        if shows is None or shows:
            sql = ("SELECT e.id, e.path FROM episodes e JOIN shows s ON s.id = e.show_id "
                   "WHERE e.duration IS NULL")
            args = []
            if shows is not None:
                sql += " AND LOWER(s.title) IN (%s)" % ",".join("?" * len(shows))
                args = [str(name).lower() for name in shows]
            found += [("episode", row_id, path) for row_id, path in conn.execute(sql, args)]
        if types is None or types:
            sql = ("SELECT i.id, i.path FROM intermissions i "
                   "JOIN intermission_groups g ON g.id = i.group_id "
                   "WHERE i.duration IS NULL")
            args = []
            if types is not None:
                sql += " AND LOWER(g.type) IN (%s)" % ",".join("?" * len(types))
                args = [str(name).lower() for name in types]
            found += [("intermission", row_id, path) for row_id, path in conn.execute(sql, args)]
    finally:
        conn.close()
    return found


def counts(db_path: str, shows=None, types=None) -> tuple:
    """(known, total) files for the same selection `unknown` walks — for the progress line."""
    known = total = 0
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        for table, join, column, values in (
                ("episodes", "JOIN shows s ON s.id = e.show_id", "s.title", shows),
                ("intermissions", "JOIN intermission_groups g ON g.id = i.group_id", "g.type", types)):
            if values is not None and not values:
                continue
            alias = "e" if table == "episodes" else "i"
            sql = f"SELECT COUNT(*), COUNT({alias}.duration) FROM {table} {alias} {join} WHERE 1 = 1"
            args = []
            if values is not None:
                sql += f" AND LOWER({column}) IN (%s)" % ",".join("?" * len(values))
                args = [str(name).lower() for name in values]
            row = conn.execute(sql, args).fetchone()
            total += row[0]
            known += row[1]
    finally:
        conn.close()
    return known, total


_filling = threading.Lock()
_wanted = {"key": None, "shows": None, "types": None}
_wanted_lock = threading.Lock()


def needs_lengths(model: dict) -> bool:
    """True when this channel's schedule can ask for a length before a file plays."""
    return bool(model and model.get("timed"))


def fill_in(db_path: str, shows=None, types=None, stop: threading.Event = None) -> int:
    """Measure and store every unknown length in the selection. Returns how many were stored."""
    done = 0
    for kind, row_id, path in unknown(db_path, shows, types):
        if stop is not None and stop.is_set():
            break
        path = real_path(path)
        if not path.is_file():
            continue
        seconds = probe_seconds(path, background=True)
        if seconds:
            store(db_path, kind, row_id, seconds)
            done += 1
        if stop is not None:
            stop.wait(BACKGROUND_PAUSE)
        else:
            time.sleep(BACKGROUND_PAUSE)
    return done


def fill_in_background(db_path: str, model: dict, stop: threading.Event = None,
                       everything: bool = False):
    """
    fill_in() on a thread of its own.

    By default only what this channel's schedule needs is read ahead: a
    channel with a timed schedule, and only its ticked shows and intermission
    types. `everything` is the channel's "read all lengths" setting: then the
    whole library in the database is measured, whatever the schedule says.

    Called again while a pass runs (the schedule was just edited), the
    running pass takes the new selection rather than starting a second one.
    """
    if everything:
        key, shows, types = ("all",), None, None
    else:
        if not needs_lengths(model):
            return
        shows, types = list(model.get("shows") or {}), list(model.get("types") or {})
        if not shows and not types:
            return
        key = (tuple(sorted(shows)), tuple(sorted(types)))
    with _wanted_lock:
        _wanted.update(key=key, shows=shows, types=types)
    if _filling.locked():
        return                              # the pass already running will see the new selection

    def work():
        if not _filling.acquire(blocking=False):
            return
        done = 0
        try:
            while True:
                with _wanted_lock:
                    current = (_wanted["key"], _wanted["shows"], _wanted["types"])
                done += fill_in(db_path, current[1], current[2], stop)
                with _wanted_lock:
                    if _wanted["key"] == current[0]:     # nothing newer was asked for
                        break
            if done:
                logger.info(f"Measured the length of {done} file{'' if done == 1 else 's'}")
        except Exception as e:
            logger.warning(f"Could not finish measuring file lengths: {e}")
        finally:
            _filling.release()
    threading.Thread(target=work, name="durations", daemon=True).start()
