"""
schedule.py — Schedule Engine
==============================

Decides what plays next.

WHAT THE RULES ARE lives in schedule_model.py (read that first): a schedule
is a list of steps; a step that has several candidates rotates among them by
a rule; rotation memory belongs to the set being chosen from.

THIS FILE applies those rules to the channel's database, in three separate
moves:

  DECIDE    Look at the step, the library and the memory, and work out what
            to play. Nothing is written. The result carries:
              - the item (episode or intermission clip),
              - an EXPLANATION: every candidate and why it was or wasn't
                eligible, and anything notable (a new round, a reset),
              - the CHANGES to make if this item does go to air.

  RECORD    When the item actually airs (confirm_aired), write those changes
            and save the schedule position. An item that is picked but never
            airs — the channel stopped first — leaves no trace, so that step
            is simply picked again on the next start.

  MARK      When the item finishes (mark_episode_played and its twin), tick
            the episode or clip as played.

Keeping DECIDE free of side effects is what makes a dry run possible: the
same code runs against a scratch copy of the database (see dry_run below)
and reports its explanations, with the real channel untouched.

Also here, unchanged in purpose: reloading shows.yaml when it is edited,
remembering the schedule position across restarts, and resuming an episode
that was interrupted by a crash.
"""

import sqlite3
import yaml
import os
import logging
import random
import shutil
import tempfile
import time
from datetime import datetime
import json
from pathlib import Path
from typing import Optional, Dict, List, Any

import durations
import schedule_model as sm
from schedule_model import ScheduleError, ROUND, FREE, ALL

logger = logging.getLogger(__name__)


# The dry run's guess for a file whose length can't be measured.
ASSUMED_SECONDS = {"episode": 25 * 60, "intermission": 60, "filler": 60}

# How many items a filler's {next} looks through to find the show that follows.
LOOK_AHEAD = 8

# A wait shorter than this before a timed change isn't worth a filler: the
# change simply happens that much early.
SHORTEST_FILLER = 5


def _ids(numbers) -> str:
    """Row ids as SQL list contents: "3,7". They are whole numbers of our own, so writing them in is safe."""
    return ",".join(str(int(n)) for n in sorted(numbers)) or "-1"


class NothingToPlay(RuntimeError):
    """No step in the schedule has anything it can play."""


class ScheduleEngine:

    def __init__(self, yaml_path: str, db_path: str, rng: random.Random = None, quiet: bool = False):
        """
        Args:
            yaml_path: Path to shows.yaml
            db_path:   Path to SQLite database
            rng:       Source of randomness. Pass random.Random(seed) for a
                       run that can be repeated exactly (tests, dry runs).
            quiet:     Don't write each decision to the log (dry runs).
        """
        self.yaml_path      = Path(yaml_path)
        self.db_path        = db_path
        self.rng            = rng or random.Random()
        self.quiet          = quiet
        self.last_modified  = 0
        self.config         = {}
        self.model          = None
        self.schedule_index = 0  # Current position in the schedule array
        self._airing = None      # the item on air and not yet marked played (see _held)
        self._ahead = []         # items picked further ahead than the next one (see next_item)
        self._event = None       # a timed event part-way through its steps: {"entry", "index"}
        self._last_moment = None # the start time the previous pick was made for
        self._timed_index = {}   # each timed window's own place: {name: index}
        self._clip_run = 0       # intermission clips picked in a row (see fit_clips)
        self._reserved = None    # what a filler's {next} has promised: (items in order, config time, state before)

        self._ensure_tables()
        self._reload_config()
        self._restore_position()
        self._restore_timed_positions()

    # =========================================================================
    # CONFIG MANAGEMENT
    # =========================================================================

    def _reload_config(self):
        """Load shows.yaml from disk. Called at startup and when file changes."""
        if not self.yaml_path.exists():
            raise FileNotFoundError(
                f"Configuration file not found: {self.yaml_path}\n"
                f"Copy shows_EXAMPLE.yaml to shows.yaml and edit it."
            )

        previous_order = self._position_key()

        with open(self.yaml_path, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
        if not isinstance(config, dict):
            raise ScheduleError("shows.yaml must be a set of sections (shows:, schedule: ...)")
        model = sm.normalize(config)          # raises ScheduleError if it makes no sense

        self.last_modified = os.path.getmtime(self.yaml_path)
        self.config, self.model = config, model
        self._event = None                # it belonged to the schedule as it was
        self._restore_timed_positions()

        if not self.quiet:
            logger.info(f"Loaded configuration from {self.yaml_path}")
            logger.info(f"  Shows configured:      {len(model['shows'])}")
            logger.info(f"  Intermission types:    {len(model['types'])}")
            logger.info(f"  Schedule items:        {len(model['steps'])}")
            for step, sentence in zip(model["steps"], sm.describe_all(model)):
                logger.info(f"    {step['number']:>2}. {sentence}")

        # Only go back to step 1 if the running order itself was changed.
        # Editing a show's settings shouldn't restart the whole schedule.
        if self._position_key() != previous_order:
            self.schedule_index = 0

    def _check_reload(self):
        """Reload shows.yaml if it has been modified since last load."""
        try:
            mtime = os.path.getmtime(self.yaml_path)
        except OSError as e:
            logger.warning(f"Could not check shows.yaml modification time: {e}")
            return
        if mtime <= self.last_modified:
            return
        logger.info("shows.yaml modified — reloading configuration")
        try:
            self._reload_config()
        except Exception as e:
            # A half-edited file must not take the channel off air: carry on
            # with the schedule as it was, and try again when it next changes.
            self.last_modified = mtime
            logger.error(f"shows.yaml could not be used — keeping the previous schedule: {e}")

    # =========================================================================
    # SCHEDULE POSITION — survives restarts
    # =========================================================================
    # The position is stored in the database together with the running order
    # it belongs to; if the order has been edited since, the position is
    # meaningless and we start from step 1.

    def _position_key(self) -> str:
        """The running order, as text, for comparing 'is it still the same?'."""
        config = self.config or {}
        return json.dumps(config.get("schedule") or config.get("fallback") or {}, sort_keys=True, default=str)

    def _restore_position(self):
        try:
            conn = sqlite3.connect(self.db_path)
            try:
                row = conn.execute("SELECT schedule_index, schedule_json FROM schedule_state WHERE id = 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.warning(f"Could not read saved schedule position: {e}")
            return
        if row and row[1] == self._position_key():
            self.schedule_index = row[0]
            steps = len(self.model["steps"]) or 1
            if not self.quiet:
                logger.info(f"Resuming schedule at step {self.schedule_index % steps + 1} of {steps}")

    def _save_position(self, index: int):
        try:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("INSERT OR REPLACE INTO schedule_state (id, schedule_index, schedule_json) VALUES (1, ?, ?)",
                             (index, self._position_key()))
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.warning(f"Could not save schedule position: {e}")

    # Each timed window keeps its own place, stored with the steps it
    # belongs to in the same way. (An event's place is not stored: one that
    # was interrupted by a restart is over.)

    def _restore_timed_positions(self):
        self._timed_index = {}
        wanted = {entry["name"].lower(): json.dumps(self._written_steps(entry["name"]), sort_keys=True, default=str)
                  for entry in self.model["timed"] if entry["end"] is not None}
        try:
            conn = sqlite3.connect(self.db_path)
            try:
                for name, position, steps in conn.execute("SELECT name, position, steps_json FROM timed_positions"):
                    if wanted.get(name) == steps:
                        self._timed_index[name] = position
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.warning(f"Could not read saved timed schedule positions: {e}")

    def _written_steps(self, name: str):
        """A timed schedule's steps as written in the file."""
        for entry in (self.config or {}).get("timed") or []:
            if isinstance(entry, dict) and str(entry.get("name", "")).strip().lower() == name.lower():
                return entry.get("schedule")
        return None

    def _save_timed_position(self, name: str, index: int):
        try:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("INSERT OR REPLACE INTO timed_positions (name, position, steps_json) VALUES (?, ?, ?)",
                             (name.lower(), index, json.dumps(self._written_steps(name), sort_keys=True, default=str)))
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.warning(f"Could not save timed schedule position: {e}")

    def _ensure_tables(self):
        """Create what this module stores, if it isn't there yet."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS timed_positions (
                    name       TEXT PRIMARY KEY,
                    position   INTEGER NOT NULL,
                    steps_json TEXT    NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schedule_state (
                    id             INTEGER PRIMARY KEY CHECK (id = 1),
                    schedule_index INTEGER NOT NULL,
                    schedule_json  TEXT    NOT NULL
                );
                -- One row per rotation: how many picks it has made, and the
                -- pick count at which its current round began.
                CREATE TABLE IF NOT EXISTS rotation_pools (
                    pool        TEXT PRIMARY KEY,
                    picks       INTEGER NOT NULL DEFAULT 0,
                    round_start INTEGER NOT NULL DEFAULT 0
                );
                -- When each candidate was last picked, as that rotation's
                -- pick count at the time.
                CREATE TABLE IF NOT EXISTS rotation_members (
                    pool      TEXT NOT NULL,
                    member    TEXT NOT NULL,
                    last_pick INTEGER NOT NULL,
                    PRIMARY KEY (pool, member)
                );
            """)
            try:    # counts episodes played since a show's episodes were last reset ("repeat after N")
                conn.execute("ALTER TABLE shows ADD COLUMN plays_since_reset INTEGER NOT NULL DEFAULT 0")
            except sqlite3.OperationalError:
                pass    # already there, or no shows table yet (init_db adds it)
            try:    # the clip a group played last, so starting over can't repeat it straight away
                conn.execute("ALTER TABLE intermission_groups ADD COLUMN last_clip_id INTEGER")
            except sqlite3.OperationalError:
                pass
            for table in ("episodes", "intermissions"):
                try:    # each file's length in seconds, once known (see durations.py)
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN duration REAL")
                except sqlite3.OperationalError:
                    pass
            # For "repeat each on its own" (see mark_episode_played): every show
            # and group counts its own plays, and each episode or clip keeps the
            # count at which it last played.
            for table, column in (("shows", "plays_total INTEGER NOT NULL DEFAULT 0"),
                                  ("intermission_groups", "plays_total INTEGER NOT NULL DEFAULT 0"),
                                  ("episodes", "played_seq INTEGER"), ("intermissions", "played_seq INTEGER")):
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
            # Anything made playable again — by the engine, or unticked in the
            # History panel — forgets when it last played, so ticking it by hand
            # later starts its wait afresh instead of from an old count.
            for table in ("episodes", "intermissions"):
                try:
                    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_unplayed_forgets_place
                                     AFTER UPDATE OF played ON {table} WHEN NEW.played = 0 AND NEW.played_seq IS NOT NULL
                                     BEGIN UPDATE {table} SET played_seq = NULL WHERE id = NEW.id; END""")
                except sqlite3.OperationalError:
                    pass        # no such table yet (init_db makes it)
            conn.commit()
        finally:
            conn.close()

    # =========================================================================
    # CONFIGURATION ACCESS
    # =========================================================================

    def get_show_config(self, show_title: str) -> Dict:
        """
        Settings for a show from shows.yaml (empty dict if it isn't on the
        channel). Case-insensitive: the database stores folder names from
        disk, which may differ in case from the name written in shows.yaml.
        """
        shows = self.model["shows"]
        if show_title in shows:
            return shows[show_title]
        wanted = show_title.lower()
        for key in shows:
            if key.lower() == wanted:
                return shows[key]
        return {}

    # =========================================================================
    # MAIN API
    # =========================================================================

    def next_item(self, at: float = None) -> Dict[str, Any]:
        """
        Get the next item to play.

        at: the wall-clock time (as time.time() gives it) at which the item
            will START airing. It decides which schedule is in force and how
            long there is before the next change that must happen on the
            minute. Left out, only the generic schedule is used.

        Returns one of:
          {"type": "episode",      "episode": {...}, "show_config": {...}}
          {"type": "intermission", "intermission": {...}}
          {"type": "filler",       "filler": {name, message, background, audio, seconds}}
        each also carrying:
          "explain"        why this was chosen (see _decide)
          "skipped_steps"  explanations for any steps passed over on the way
          "changes"        what to record if it airs — applied by confirm_aired
          "position_after" where its schedule stands once it has
          "until"          (a filler before a timed change only) the wall-clock
                           time it must stop at

        Raises NothingToPlay if a whole pass over the schedule finds nothing.
        """
        if self._reserved is not None:
            items, loaded, before = self._reserved
            try:
                edited = os.path.getmtime(self.yaml_path) > loaded
            except OSError:
                edited = False
            if not edited and items:
                item = items.pop(0)
                self._ahead = list(items)
                if not items:
                    self._reserved = None
                return item
            # The schedule was edited in between: what was promised no longer
            # stands. The schedules go back to where they were before it was
            # picked, and then the edit is read as usual.
            self._reserved, self._ahead = None, []
            self.schedule_index, self._timed_index, self._event, self._clip_run, self._last_moment = before
        self._check_reload()

        item = self._pick(at)
        if item["type"] == "filler" and "{next}" in item["filler"]["message"]:
            # The filler names the show that follows it. So everything up to
            # and including that show is chosen now and kept — any
            # intermissions on the way are looked past — and the calls that
            # follow hand back exactly those, in order.
            before = (self.schedule_index, dict(self._timed_index), self._event and dict(self._event),
                      self._clip_run, self._last_moment)
            clock = item.get("until") or (at + float(item["filler"]["seconds"]) if at is not None else None)
            items, title = [], ""
            for _ in range(LOOK_AHEAD):
                try:
                    following = self._pick(clock)
                except NothingToPlay:
                    break
                items.append(following)
                self._ahead = list(items)
                if following["type"] == "episode":
                    title = following["episode"]["show_title"]
                    break
                if clock is not None:
                    clock = following.get("until") or clock + (self._seconds(following) or 0)
            for held in [item] + items:
                if held["type"] == "filler":
                    held["filler"]["next"] = title
            if items:
                self._reserved = (items, self.last_modified, before)
        return item

    def _pick(self, at: float = None) -> Dict[str, Any]:
        """One pick from whichever schedule is in force at `at`. See next_item."""
        if at is None:
            return self._next(None, False, None, None)
        moment = datetime.fromtimestamp(at)
        if not self.model["timed"]:
            return self._next(None, False, None, moment)
        for _ in range(4):
            entry, is_event, hard, moment = self._in_force(moment)
            try:
                return self._next(entry, is_event, hard, moment)
            except NothingToPlay as e:
                if entry is None:
                    raise
                # A timed schedule with nothing it can play doesn't take the
                # channel off air: the generic schedule covers for it.
                if not self.quiet:
                    logger.warning(f"'{entry['name']}' has nothing it can play ({e}) — using the generic schedule")
                if is_event:
                    self._event = None
                    continue
                return self._next(None, False, hard, moment)
        raise NothingToPlay("No schedule has anything it can play")

    def _in_force(self, moment: datetime):
        """
        Which schedule picks the item starting at `moment`:
        (timed entry or None for generic, is it an event, the next change
        that must happen on the minute or None, the moment itself).
        """
        hard = None
        for _ in range(2):
            # An event whose time has come since the last pick begins now —
            # in place of one still part-way through, if there is one.
            found = sm.event_starting(self.model, self._last_moment or moment, moment)
            if found:
                if self._event and not self.quiet:
                    logger.info(f"'{self._event['entry']['name']}' gives way before its last step")
                self._event = {"entry": found[0], "index": 0}
                if not self.quiet:
                    logger.info(f"'{found[0]['name']}' begins")
            self._last_moment = moment
            window = None if self._event else sm.window_in_force(self.model, moment)
            hard = sm.next_hard_change(self.model, moment, window, events_only=bool(self._event))
            if hard and (hard[0] - moment).total_seconds() < SHORTEST_FILLER:
                moment = hard[0]         # too close to be worth filling: change over now
                continue
            break
        if self._event:
            return self._event["entry"], True, hard, moment
        return (window[0] if window else None), False, hard, moment

    def _next(self, entry, is_event: bool, hard, moment) -> Dict[str, Any]:
        """Pick from one schedule (entry None = the generic one). See next_item."""
        name = entry["name"] if entry else ""
        steps = entry["steps"] if entry else self.model["steps"]
        if not steps:
            raise NothingToPlay("The schedule has no steps")
        budget = (hard[0] - moment).total_seconds() if hard else None
        rule = hard[1] if hard else None
        stamp = {"schedule": name, "at": moment.strftime("%Y-%m-%d %H:%M:%S") if moment else None}

        if is_event:
            index = self._event["index"]
        elif entry:
            index = self._timed_index.get(name.lower(), 0)
        else:
            index = self.schedule_index
        skipped, squeezed = [], False     # squeezed: something was left out for being too long
        # An event plays its steps once, so it never goes back to the top.
        for _ in range(len(steps) - index if is_event else len(steps)):
            if index >= len(steps):
                index = 0
                if not self.quiet and not entry:
                    logger.info("Schedule completed one full loop — restarting from beginning")
            step = steps[index]
            index += 1

            decision = self._decide(step, budget if rule == sm.FIT else None)
            explain = dict(decision["explain"], **stamp)
            item = decision["item"]
            if item and rule == sm.FILL and not self._within(item, budget):
                # at_start/at_end "filler": the pick that would have come next
                # is left for later, untouched, and a filler covers the wait.
                squeezed = True
                break
            limit = self.model["fit_clips"]
            if item and rule == sm.FIT and item["type"] == "intermission" and limit and self._clip_run >= limit:
                # Enough clips in a row (the channel's own limit): a filler takes the rest.
                squeezed = True
                break
            self._log(explain)
            if item:
                if is_event:
                    self._event["index"] = index
                    if index >= len(steps):
                        self._event = None          # that was its last step
                elif entry:
                    self._timed_index[name.lower()] = index
                else:
                    self.schedule_index = index
                # Measuring is only worth it when the clock matters; otherwise
                # the stored length will do, if there is one.
                explain["seconds"] = self._seconds(item) if moment else self._seconds(item, measure=False)
                self._clip_run = self._clip_run + 1 if item["type"] == "intermission" else \
                    (0 if item["type"] == "episode" else self._clip_run)
                item.update(explain=explain, skipped_steps=skipped, changes=decision["changes"],
                            position_after=None if is_event else index, position_schedule=name)
                return item
            skipped.append(explain)
            squeezed = squeezed or bool(explain.get("too_long"))

        # A filler covers a wait. If nothing was waiting — the schedule simply
        # has nothing it can play — that is a different matter (see next_item).
        if hard and squeezed:
            return self._filler_until(hard, moment, stamp, skipped)
        raise NothingToPlay("No step in the schedule has anything it can play: "
                            + "; ".join(e["notes"][-1] for e in skipped if e["notes"]))

    def _filler_until(self, hard, moment, stamp, skipped) -> Dict[str, Any]:
        """A filler from `moment` to the next on-the-minute change."""
        when, rule, incoming = hard
        seconds = (when - moment).total_seconds()
        step = {"kind": "filler", "seconds": seconds, "from": [f["name"] for f in self.model["fillers"]],
                "rotation": None, "overrides": {}, "override_names": {}, "number": 0}
        decision = self._decide(step)
        explain = dict(decision["explain"], **stamp, filling=True, seconds=seconds)
        explain["text"] = (f"Nothing {'short enough ' if rule == sm.FIT else 'that would finish '}before {when:%H:%M}"
                           + (f", when '{incoming}' starts" if incoming else ", when this schedule ends")
                           + f": a filler covers the {sm.clock(seconds)} until then.")
        self._log(explain)
        item = decision["item"]
        item.update(explain=explain, skipped_steps=skipped, changes=decision["changes"],
                    position_after=None, position_schedule=stamp["schedule"], until=when.timestamp())
        return item

    def _seconds(self, item, measure: bool = True):
        """How long an item runs, in seconds (None if it can't be told)."""
        if item["type"] == "filler":
            return float(item["filler"]["seconds"])
        media = item[item["type"]]
        if not measure:
            return media.get("duration")
        return durations.length_of(self.db_path, item["type"], media["id"], media["path"], media.get("duration"))

    def _within(self, item, budget: float) -> bool:
        seconds = self._seconds(item)
        return seconds is not None and seconds <= budget

    def _fits(self, kind: str, row, budget: float) -> bool:
        """Is this episode or clip (a database row) no longer than `budget` seconds?"""
        seconds = durations.length_of(self.db_path, kind, row["id"], row["path"], row["duration"])
        return seconds is not None and seconds <= budget

    def confirm_aired(self, item: Dict[str, Any]):
        """
        Called by main.py when an item starts airing (and for an item that
        turned out to be unplayable, so the schedule moves past it): record
        its rotation turn and any resets, and save the schedule position.
        """
        changes = item.pop("changes", None)
        if changes:
            self._apply(changes)
        self._airing = item
        if item.get("position_after") is not None:
            if item.get("position_schedule"):
                self._save_timed_position(item["position_schedule"], item["position_after"])
            else:
                self._save_position(item["position_after"])

    # =========================================================================
    # DECIDE — no side effects
    # =========================================================================

    def _decide(self, step: dict, budget: float = None) -> dict:
        """
        Work out what a step plays. With `budget` (seconds), only things no
        longer than that are considered. Returns
          {"item": {...} or None, "changes": [...], "explain": {...}}

        explain = {
          "step":       step number,
          "kind":       "show" | "intermission" | "filler",
          "text":       the step in a sentence,
          "chosen":     name of the show / group chosen, or None,
          "detail":     the episode or clip title,
          "candidates": [{"name", "eligible": bool, "status": words}],
          "notes":      [sentences about anything notable],
        }
        next_item adds "schedule" (which one picked; "" = generic), "at"
        (when it starts, if known) and "seconds" (how long it runs, if known).
        """
        explain = {"step": step["number"], "kind": step["kind"], "text": sm.describe(step, self.model),
                   "chosen": None, "detail": None, "candidates": [], "notes": []}
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            if step.get("file"):
                item, changes = self._decide_file(conn, step, explain, budget)
            elif step["kind"] == "show":
                item, changes = self._decide_show(conn, step, explain, budget)
            elif step["kind"] == "filler":
                if budget is not None and step["seconds"] > budget:
                    explain["too_long"] = True
                    explain["notes"].append(f"Too long for the {sm.clock(budget)} left — passed over.")
                    item, changes = None, []
                else:
                    item, changes = self._decide_filler(conn, step, explain)
            else:
                item, changes = self._decide_intermission(conn, step, explain, budget)
        finally:
            conn.close()
        return {"item": item, "changes": changes, "explain": explain}

    def _held(self, kind: str) -> set:
        """
        The ids of episodes or clips that have been picked but not yet
        marked as played: the one on air, and any picked further ahead for
        a filler's {next}. The next item is always chosen before the
        current one has finished, so without this a step that comes back
        to the same show or group would pick the very thing that is on air.
        """
        return {item[kind]["id"] for item in [self._airing] + self._ahead
                if item and item.get("type") == kind and not item.get("pinned")}

    def _decide_file(self, conn, step, explain, budget=None):
        """
        A step that names one particular file. It plays that file and
        nothing else: no rotation, no played mark, and the show's or
        group's own place is left exactly where it was ("pinned").
        """
        name, wanted = step["from"][0], step["file"].lower()
        if step["kind"] == "show":
            rows = conn.execute("""SELECT e.id, e.episode_index, e.episode_title AS title, e.path, e.duration,
                                          s.id AS parent, s.title AS parent_title
                                   FROM episodes e JOIN shows s ON s.id = e.show_id
                                   WHERE lower(s.title) = ?""", (name.lower(),)).fetchall()
        else:
            itype, _, group = name.lower().partition("/")
            rows = conn.execute("""SELECT i.id, i.title, i.path, i.duration, g.id AS parent, g.type, g.name
                                   FROM intermissions i JOIN intermission_groups g ON g.id = i.group_id
                                   WHERE g.type = ? AND g.name = ?""", (itype, group)).fetchall()
        # The name as written, or without its ending (".mkv").
        row = next((r for r in rows if r["title"].lower() == wanted), None) or \
            next((r for r in rows if Path(r["title"]).stem.lower() == wanted), None)
        if row is None:
            explain["notes"].append(f"'{step['file']}' was not found in {name} — skipped.")
            return None, []
        if budget is not None and not self._fits(step["kind"] == "show" and "episode" or "intermission", row, budget):
            explain["too_long"] = True
            explain["notes"].append(f"Too long for the {sm.clock(budget)} left — passed over.")
            return None, []
        explain["chosen"], explain["detail"] = name, row["title"]
        explain["candidates"].append({"name": name, "eligible": True, "status": "the file this step names"})
        if step["kind"] == "show":
            config = self.get_show_config(row["parent_title"])
            return {"type": "episode", "pinned": True, "show_config": config,
                    "episode": {"id": row["id"], "index": row["episode_index"], "title": row["title"], "path": row["path"],
                                "duration": row["duration"], "show_id": row["parent"], "show_title": row["parent_title"]}}, []
        return {"type": "intermission", "pinned": True,
                "intermission": {"id": row["id"], "title": row["title"], "path": row["path"], "duration": row["duration"],
                                 "group_id": row["parent"], "group_type": row["type"], "group_name": row["name"]}}, []

    def _decide_show(self, conn, step, explain, budget=None):
        held = self._held("episode")
        library = {row["title"].lower(): row for row in conn.execute(f"""
            SELECT s.id, s.title, COUNT(e.id) AS total, COALESCE(SUM(e.played = 0 AND e.id NOT IN ({_ids(held)})), 0) AS unplayed
            FROM shows s LEFT JOIN episodes e ON e.show_id = s.id GROUP BY s.id
        """)}
        on_channel = {name.lower(): name for name in self.model["shows"]}
        names = list(self.model["shows"]) if step["from"] == ALL else step["from"]

        playable = {}                       # member key -> library row
        for name in names:
            key = name.lower()
            row = library.get(key)
            if key not in on_channel:
                reason = "not one of this channel's shows"
            elif row is None or not row["total"]:
                reason = "no episodes found in the media folder"
            elif not row["unplayed"] and self.model["shows"][on_channel[key]]["repeat"] == "never":
                reason = "every episode has played, and its episodes are set never to repeat"
            else:
                playable[key] = row
                continue
            explain["candidates"].append({"name": on_channel.get(key, name), "eligible": False, "status": reason})

        # With a time limit, a show is only a candidate if what it would
        # play fits. A show played in order offers its next episode and
        # nothing else: episodes are never skipped to find a shorter one.
        fitting = {}
        if budget is not None:
            for key in list(playable):
                rows, more = self._episode_choices(conn, playable[key], self.model["shows"][on_channel[key]])
                rows = [row for row in rows if self._fits("episode", row, budget)]
                if rows:
                    fitting[key] = (rows, more)
                else:
                    del playable[key]
                    explain["too_long"] = True
                    explain["candidates"].append({"name": on_channel[key], "eligible": False,
                                                  "status": f"too long for the {sm.clock(budget)} left"})

        if not playable:
            explain["notes"].append("Nothing this step plays would fit — passed over, and nobody's turn is used."
                                    if budget is not None else "Nothing this step could play — skipped.")
            return None, []

        display = {key: on_channel[key] for key in playable}
        chosen, changes = self._rotate(conn, step, display, explain)
        row, config = playable[chosen], self.model["shows"][on_channel[chosen]]
        rows, more = fitting.get(chosen) or self._episode_choices(conn, row, config)
        if more and row["total"] > 1:
            explain["notes"].append(f"Every episode of {row['title']} has played — it starts over.")
        pick = self.rng.choice(rows) if config.get("playback_mode", "sequential") == "random" else rows[0]
        episode = {"id": pick["id"], "index": pick["episode_index"], "title": pick["episode_title"],
                   "path": pick["path"], "duration": pick["duration"]}
        explain["chosen"], explain["detail"] = display[chosen], episode["title"]
        return ({"type": "episode", "episode": dict(episode, show_id=row["id"], show_title=display[chosen]),
                 "show_config": config}, changes + more)

    def _episode_choices(self, conn, show, config) -> tuple:
        """
        The episodes a show could play next, and any change that goes with
        them: (rows, changes). In order: just the next one. Shuffled: every
        one not yet played. When all have played the show starts over.
        """
        held = self._held("episode")
        columns = "SELECT id, episode_index, episode_title, path, duration FROM episodes WHERE show_id = ?"
        rows, changes = conn.execute(columns + f" AND played = 0 AND id NOT IN ({_ids(held)}) ORDER BY episode_index",
                                     (show["id"],)).fetchall(), []
        if not rows and sm.staggered(config.get("repeat")):
            # Each episode on its own, and every one is still waiting out its
            # count (the number is as large as the show, or nearly): nothing
            # starts over; the one that has waited longest plays.
            rows = conn.execute(columns + f" AND id NOT IN ({_ids(held)}) ORDER BY played_seq, episode_index LIMIT 1",
                                (show["id"],)).fetchall() or \
                   conn.execute(columns + " ORDER BY played_seq, episode_index LIMIT 1", (show["id"],)).fetchall()
        if not rows:
            # Everything has played (and the show isn't "never repeat", or it
            # wouldn't be here): start it over.
            rows = conn.execute(columns + " ORDER BY episode_index", (show["id"],)).fetchall()
            changes.append(("reset_episodes", show["id"]))
        if config.get("playback_mode", "sequential") == "random":
            return [row for row in rows if row["id"] not in held] or rows, changes
        if sm.staggered(config.get("repeat")) and len(rows) > 1:
            # In order, each on its own: early episodes come free again while
            # later ones have still to play, so "the first one free" would go
            # round the start of the show forever. Carry on from the episode
            # played last instead, and only wrap to the start at the end.
            last = conn.execute("SELECT episode_index FROM episodes WHERE show_id = ? AND played = 1 "
                                "AND played_seq IS NOT NULL ORDER BY played_seq DESC LIMIT 1", (show["id"],)).fetchone()
            if last:
                rows = [row for row in rows if row["episode_index"] > last[0]] or rows
        return rows[:1], changes

    def _decide_filler(self, conn, step, explain):
        """A filler step: which of the channel's fillers, for how long."""
        fillers = {f["name"].lower(): f for f in self.model["fillers"]}
        chosen, changes = self._rotate(conn, step, {key: f["name"] for key, f in fillers.items()}, explain)
        explain["chosen"], explain["detail"] = fillers[chosen]["name"], sm.clock(step["seconds"])
        return {"type": "filler", "filler": dict(fillers[chosen], seconds=step["seconds"])}, changes

    def _decide_intermission(self, conn, step, explain, budget=None):
        held = self._held("intermission")
        groups = {f"{row['type']}/{row['name']}": row for row in conn.execute(f"""
            SELECT g.id, g.type, g.name, g.last_clip_id, COUNT(i.id) AS total,
                   COALESCE(SUM(i.played = 0 AND i.id NOT IN ({_ids(held)})), 0) AS unplayed
            FROM intermission_groups g LEFT JOIN intermissions i ON i.group_id = g.id GROUP BY g.id
        """)}
        if step["from"] == ALL:
            # Every type the channel has set up — or, with none set up, every type there is.
            sources = list(self.model["types"]) or sorted({row["type"] for row in groups.values()})
        else:
            sources = [s.lower() for s in step["from"]]

        playable = {}
        for source in sources:
            if "/" in source:
                members = [source] if source in groups else []
            else:
                members = [key for key, row in groups.items()
                           if row["type"] == source and sm.group_allowed(self.model, source, row["name"])]
            if not members:
                explain["candidates"].append({"name": source, "eligible": False,
                                              "status": "nothing by that name in the media folder"})
            for key in members:
                row = groups[key]
                if not row["total"]:
                    reason = "no clips"
                elif not row["unplayed"] and sm.group_repeat(self.model, row["type"], row["name"]) == "never":
                    reason = "every clip has played, and its clips are set never to repeat"
                else:
                    playable[key] = row
                    continue
                explain["candidates"].append({"name": key, "eligible": False, "status": reason})

        # With a time limit, a group is only a candidate if it has a clip that fits.
        fitting = {}
        if budget is not None:
            for key in list(playable):
                clips, more = self._clip_choices(conn, playable[key])
                clips = [clip for clip in clips if self._fits("intermission", clip, budget)]
                if clips:
                    fitting[key] = (clips, more)
                else:
                    del playable[key]
                    explain["too_long"] = True
                    explain["candidates"].append({"name": key, "eligible": False,
                                                  "status": f"no clip short enough for the {sm.clock(budget)} left"})

        if not playable:
            explain["notes"].append("Nothing this step plays would fit — passed over, and nobody's turn is used."
                                    if budget is not None else "Nothing this step could play — skipped.")
            return None, []

        chosen, changes = self._rotate(conn, step, {key: key for key in playable}, explain)
        row = playable[chosen]
        clips, more = fitting.get(chosen) or self._clip_choices(conn, row)
        if more and row["total"] > 1:
            explain["notes"].append(f"Every clip in {chosen} has played — it starts over.")
        clip = self.rng.choice(clips)
        explain["chosen"], explain["detail"] = chosen, clip["title"]
        return ({"type": "intermission",
                 "intermission": {"id": clip["id"], "title": clip["title"], "path": clip["path"],
                                  "duration": clip["duration"],
                                  "group_id": row["id"], "group_type": row["type"], "group_name": row["name"]}},
                changes + more)

    def _clip_choices(self, conn, group) -> tuple:
        """The clips a group could play next, and any change that goes with them: (rows, changes)."""
        held = self._held("intermission")
        columns = "SELECT id, title, path, duration FROM intermissions WHERE group_id = ?"
        clips, changes = conn.execute(columns + f" AND played = 0 AND id NOT IN ({_ids(held)}) ORDER BY id",
                                      (group["id"],)).fetchall(), []
        if not clips and sm.staggered(sm.group_repeat(self.model, group["type"], group["name"])):
            # Each clip on its own, and all still waiting: the one that has waited longest.
            clips = conn.execute(columns + f" AND id NOT IN ({_ids(held | {group['last_clip_id'] or 0})}) "
                                 "ORDER BY played_seq, id LIMIT 1", (group["id"],)).fetchall() or \
                    conn.execute(columns + " ORDER BY played_seq, id LIMIT 1", (group["id"],)).fetchall()
            return clips, changes
        if not clips:
            clips = conn.execute(columns + " ORDER BY id", (group["id"],)).fetchall()
            changes.append(("reset_clips", group["id"]))
        if len(clips) > 1:
            # Never the clip this group played last. It can only be among the
            # choices when the group's clips have just been made available again.
            clips = [clip for clip in clips if clip["id"] != group["last_clip_id"] and clip["id"] not in held] or clips
        return clips, changes

    def _rotate(self, conn, step, display: dict, explain: dict):
        """
        Choose one of the playable candidates by the step's rotation rules.

        display: {member key: name to show}. Adds every candidate's standing
        to explain["candidates"]. Returns (chosen key, changes to record).

        The memory, per rotation (see schedule_model.pool_key):
          picks        how many picks this rotation has made
          round_start  the pick count when its current round began
          last_pick    per candidate, the pick count when it was last chosen
        So a candidate has "had its turn this round" when last_pick is after
        round_start, and has "waited N" when picks - last_pick is N.
        """
        if len(display) == 1 and not sm.chooses(step):
            (only,) = display
            explain["candidates"].append({"name": display[only], "eligible": True, "status": "the one this step names"})
            return only, []

        pool, noun = sm.pool_key(step), {"show": "show", "filler": "filler"}.get(step["kind"], "group")
        state = self._survey(conn, step, display)
        picks = state["picks"]
        for key in sorted(display, key=str.lower):
            entry = state["members"][key]
            explain["candidates"].append({"name": display[key], "eligible": entry["eligible"], "status": entry["status"]})
        if state["new_round"]:
            explain["notes"].append(f"Every {noun} in this rotation has had its turn — a new round starts.")

        eligible = sorted(key for key, entry in state["members"].items() if entry["eligible"])
        if not eligible:
            # Everyone is still waiting out an "N others" rule, but the step
            # has to play something: the one that has waited longest.
            longest = min(state["members"][key]["last"] for key in display)
            eligible = sorted(key for key in display if state["members"][key]["last"] == longest)
            explain["notes"].append(f"Every {noun} is still waiting to come round again — took the one that has waited longest.")
        else:
            # Never the same one twice running, when there is an alternative
            # (a new round would otherwise allow it). "free" candidates are
            # exempt: any time means any time.
            just_played = [key for key in eligible if picks and state["members"][key]["last"] == picks
                           and state["members"][key]["rule"] != FREE]
            if just_played and len(eligible) > len(just_played):
                eligible = [key for key in eligible if key not in just_played]
                for candidate in explain["candidates"]:
                    if candidate["name"] in (display[key] for key in just_played):
                        candidate.update(eligible=False, status="played last time — sits this pick out")

        chosen = self.rng.choice(eligible)
        return chosen, [("pool", pool, picks + 1, state["round_start"]), ("member", pool, chosen, picks + 1)]

    def _survey(self, conn, step, display: dict) -> dict:
        """Where every candidate of a choosing step stands right now. Read-only."""
        pool = sm.pool_key(step)
        row = conn.execute("SELECT picks, round_start FROM rotation_pools WHERE pool = ?", (pool,)).fetchone()
        picks, round_start = (row[0], row[1]) if row else (0, 0)
        last = dict(conn.execute("SELECT member, last_pick FROM rotation_members WHERE pool = ?", (pool,)).fetchall())
        rules = {key: sm.member_rule(step, self.model, key) for key in display}

        rounders = [key for key in display if rules[key] == ROUND]
        new_round = bool(rounders) and all(last.get(key, 0) > round_start for key in rounders)
        if new_round:
            round_start = picks

        members = {}
        for key in display:
            rule, when = rules[key], last.get(key)
            if rule == FREE:
                eligible, status = True, "can come up at any time"
            elif rule == ROUND:
                eligible = when is None or when <= round_start
                status = "hasn't had its turn this round" if eligible else "has had its turn this round"
            else:
                waited = picks - when if when is not None else None
                eligible = when is None or waited >= rule
                status = "available" if eligible else f"waiting: {waited} of {rule} other picks"
            members[key] = {"rule": rule, "eligible": eligible, "status": status, "last": when or 0}
        return {"pool": pool, "picks": picks, "round_start": round_start, "new_round": new_round, "members": members}

    # =========================================================================
    # RECORD
    # =========================================================================

    def _apply(self, changes: list):
        """Write the changes a decision asked for, all together or not at all."""
        conn = sqlite3.connect(self.db_path)
        try:
            for change in changes:
                kind = change[0]
                if kind == "pool":
                    conn.execute("INSERT OR REPLACE INTO rotation_pools (pool, picks, round_start) VALUES (?, ?, ?)", change[1:])
                elif kind == "member":
                    conn.execute("INSERT OR REPLACE INTO rotation_members (pool, member, last_pick) VALUES (?, ?, ?)", change[1:])
                elif kind == "reset_episodes":
                    conn.execute("UPDATE episodes SET played = 0 WHERE show_id = ?", (change[1],))
                    conn.execute("UPDATE shows SET plays_since_reset = 0 WHERE id = ?", (change[1],))
                elif kind == "reset_clips":
                    conn.execute("UPDATE intermissions SET played = 0 WHERE group_id = ?", (change[1],))
                    conn.execute("UPDATE intermission_groups SET plays_since_reset = 0 WHERE id = ?", (change[1],))
            conn.commit()
        finally:
            conn.close()

    def _log(self, explain: dict):
        if self.quiet:
            return
        waiting = [c["name"] for c in explain["candidates"] if not c["eligible"]]
        where = f"{explain['schedule']}, step" if explain.get("schedule") else "Step"
        if explain.get("filling"):
            logger.info(explain["text"])
            where = "Filler"
        if explain["chosen"]:
            line = f"{where} {explain['step']}: {explain['chosen']}" if not explain.get("filling") else f"Filler: {explain['chosen']}"
            if len(explain["candidates"]) > 1:
                line += f" (chosen from {len(explain['candidates']) - len(waiting)} available"
                line += f"; not available: {', '.join(waiting)})" if waiting else ")"
            logger.info(line)
        for note in explain["notes"]:
            logger.info(f"{where} {explain['step']}: {note}" if not explain.get("filling") else f"Filler: {note}")
        for candidate in explain["candidates"]:
            logger.debug(f"{where} {explain['step']}:   {candidate['name']} — {candidate['status']}")

    # =========================================================================
    # ROTATIONS — for the History panel
    # =========================================================================

    def rotation_report(self) -> list:
        """
        Every rotation in the schedule and where each candidate stands:
          [{"pool", "kind", "steps": [numbers], "text", "members": [{"name", "rule", "eligible", "status"}]}]
        """
        report, seen = [], {}
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            for step in self.model["steps"]:
                if not sm.chooses(step):
                    continue
                pool = sm.pool_key(step)
                if pool in seen:
                    seen[pool]["steps"].append(step["number"])
                    continue
                explain = {"step": step["number"], "kind": step["kind"], "text": "", "chosen": None,
                           "detail": None, "candidates": [], "notes": []}
                # Reuse the decision's own view of who is a candidate, without choosing.
                display = self._candidates(conn, step)
                state = self._survey(conn, step, display) if display else {"members": {}}
                entry = {"pool": pool, "kind": step["kind"], "steps": [step["number"]],
                         "text": sm.describe(step, self.model),
                         "members": [{"key": key, "name": display[key], "rule": m["rule"],
                                      "eligible": m["eligible"], "status": m["status"]}
                                     for key, m in sorted(state["members"].items())]}
                seen[pool] = entry
                report.append(entry)
        finally:
            conn.close()
        return report

    def _candidates(self, conn, step) -> dict:
        """{member key: display name} for a choosing step, as the library stands."""
        if step["kind"] == "show":
            on_channel = {name.lower(): name for name in self.model["shows"]}
            names = list(self.model["shows"]) if step["from"] == ALL else step["from"]
            return {n.lower(): on_channel[n.lower()] for n in names if n.lower() in on_channel}
        if step["kind"] == "filler":
            return {name.lower(): name for name in step["from"]}
        groups = [(r["type"], r["name"]) for r in conn.execute("SELECT type, name FROM intermission_groups")]
        sources = (list(self.model["types"]) or sorted({t for t, _ in groups})) if step["from"] == ALL \
            else [s.lower() for s in step["from"]]
        found = {}
        for source in sources:
            for itype, name in groups:
                key = f"{itype}/{name}"
                if key == source or (itype == source and sm.group_allowed(self.model, itype, name)):
                    found[key] = key
        return found

    def release(self, pool: str, member: str = None):
        """Forget a rotation's memory: one candidate's turn, or (no member) the whole rotation."""
        conn = sqlite3.connect(self.db_path)
        try:
            if member is None:
                conn.execute("DELETE FROM rotation_members WHERE pool = ?", (pool,))
                conn.execute("DELETE FROM rotation_pools WHERE pool = ?", (pool,))
            else:
                conn.execute("DELETE FROM rotation_members WHERE pool = ? AND member = ?", (pool, member))
            conn.commit()
        finally:
            conn.close()

    # =========================================================================
    # CRASH RECOVERY — playback_state table
    # =========================================================================

    def check_resume(self) -> Optional[dict]:
        """
        Called once at startup. Detects whether the last run crashed mid-episode.

        A crash is identified by: started_at IS NOT NULL AND finished_at IS NULL.
        This means the process started playing something but never wrote a clean
        finish — power loss, OOM kill, a kill during playback, etc.

        Returns a resume dict if a resumable crash is found, None otherwise.
        The caller (main.py) passes resume_offset as seek_offset to play_and_wait().
        """
        conn = sqlite3.connect(self.db_path)
        c    = conn.cursor()
        try:
            c.execute("""
                SELECT ps.episode_id,
                       ps.episode_duration,
                       ps.playback_offset,
                       e.path,
                       e.episode_title,
                       e.episode_index,
                       e.show_id,
                       s.title as show_title
                FROM playback_state ps
                JOIN episodes e ON e.id = ps.episode_id
                JOIN shows    s ON s.id = e.show_id
                WHERE ps.id = 1
                  AND ps.started_at  IS NOT NULL
                  AND ps.finished_at IS NULL
                  AND ps.episode_id  IS NOT NULL
            """)
            row = c.fetchone()
        finally:
            conn.close()

        if row is None:
            return None

        episode_id, duration, offset, path, ep_title, ep_index, show_id, show_title = row
        duration = duration or 0.0
        offset   = offset   or 0.0

        # If we were within 10 seconds of the end, there's nothing meaningful
        # to resume — just let it mark as played and move on.
        if duration > 0 and (duration - offset) < 10.0:
            logger.info(
                f"Crash recovery: {ep_title} was nearly finished "
                f"({offset:.0f}s / {duration:.0f}s) — skipping to next item"
            )
            self._clear_crash_state()
            return None

        # Look up show config from shows.yaml
        # CRITICAL FIX: Crash recovery was always using audio track 0 because
        # show_config was empty. Now we properly load the config for the show.
        # Uses get_show_config() for case-insensitive matching — the DB stores
        # directory names from disk which may differ in case from yaml keys.
        show_config = self.get_show_config(show_title)

        logger.warning(
            f"Crash recovery: resuming '{show_title} — {ep_title}' "
            f"at {offset:.0f}s / {duration:.0f}s"
        )
        return {
            "episode_id":    episode_id,
            "episode_path":  path,
            "episode_title": ep_title,
            "episode_index": ep_index,
            "show_id":       show_id,
            "show_title":    show_title,
            "duration":      duration,
            "resume_offset": offset,
            "show_config":   show_config,  # Now includes proper audio/subtitle settings
        }

    def mark_playback_started(self, episode_id: int, duration: float):
        """
        Record that an episode has started playing.
        Resets playback_offset to 0 so the position tracker starts fresh.
        If the process dies before mark_playback_finished() is called,
        check_resume() on the next startup will detect the incomplete state.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                UPDATE playback_state
                SET episode_id       = ?,
                    episode_duration = ?,
                    playback_offset  = 0,
                    started_at       = ?,
                    finished_at      = NULL
                WHERE id = 1
            """, (episode_id, duration, datetime.utcnow().isoformat()))
            conn.commit()
        finally:
            conn.close()

    def mark_playback_finished(self):
        """
        Record that the current episode finished cleanly.
        Sets finished_at so check_resume() won't flag this as a crash.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                UPDATE playback_state SET finished_at = ? WHERE id = 1
            """, (datetime.utcnow().isoformat(),))
            conn.commit()
        finally:
            conn.close()

    def update_playback_offset(self, offset: float):
        """
        Persist the current playback position.
        Called every POSITION_UPDATE_INTERVAL seconds by the FFmpegController
        callback (on_position_update). If the process crashes, this is the
        position we'll resume from — so we lose at most one interval's worth.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE playback_state SET playback_offset = ? WHERE id = 1",
                (offset,)
            )
            conn.commit()
        finally:
            conn.close()

    def _clear_crash_state(self):
        """Mark the crashed-but-nearly-finished episode as done."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE playback_state SET finished_at = ? WHERE id = 1",
                (datetime.utcnow().isoformat(),)
            )
            conn.commit()
        finally:
            conn.close()

    # =========================================================================
    # PLAYBACK CONFIG — runtime track/seek overrides
    # =========================================================================

    def get_playback_config(self) -> dict:
        """
        Read the playback_config table.

        Returns a dict with the current override values. If the row doesn't
        exist (shouldn't happen after init_db), returns safe defaults.

        How it's used: main.py reads this before each episode and applies any
        non-default values on top of the shows.yaml track settings. seek_offset
        is applied once (as the initial seek for that episode) then reset to 0.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("""
                SELECT video_track, audio_track, subtitle_track, seek_offset
                FROM playback_config WHERE id = 1
            """).fetchone()
        finally:
            conn.close()

        if row is None:
            return {"video_track": 0, "audio_track": 0, "subtitle_track": -1, "seek_offset": 0.0}

        video_track, audio_track, subtitle_track, seek_offset = row
        return {
            "video_track":    video_track,
            "audio_track":    audio_track,
            "subtitle_track": subtitle_track,
            "seek_offset":    float(seek_offset),
        }

    def clear_seek_offset(self):
        """
        Reset seek_offset to 0 after it has been consumed.
        Called by main.py immediately after using the offset value so the
        same offset isn't applied again to the next episode.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE playback_config SET seek_offset = 0 WHERE id = 1")
            conn.commit()
        finally:
            conn.close()

    # =========================================================================
    # MARK — called by main.py after playback completes
    # =========================================================================
    # "Repeat after N" (all at once): once N episodes of a show (or clips of
    # a group) have played since it last started over, everything in it
    # becomes playable again. The count is kept per show / per group.
    #
    # "Repeat each on its own" ("each N"): every show and group also counts
    # all of its plays (plays_total), and each episode or clip remembers that
    # count from when it last played (played_seq). After each play, whatever
    # has had N plays of its show since its own is made playable again — and
    # nothing else. Something marked played with no count (ticked in History,
    # or played under another rule) starts its wait at the next play.

    def mark_episode_played(self, episode_id: int, show_id: int):
        """Mark an episode as played. Called by main.py after the file finishes."""
        self._airing = None
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE shows SET plays_since_reset = plays_since_reset + 1, plays_total = plays_total + 1 WHERE id = ?",
                         (show_id,))
            row = conn.execute("SELECT title, plays_since_reset, plays_total FROM shows WHERE id = ?", (show_id,)).fetchone()
            conn.execute("UPDATE episodes SET played = 1, played_seq = ? WHERE id = ?", (row[2] if row else None, episode_id))
            if row:
                repeat = self.get_show_config(row[0]).get("repeat", "all")
                if isinstance(repeat, int) and row[1] >= repeat:
                    if not self.quiet:
                        logger.info(f"{row[0]}: {row[1]} episodes played — its episodes may repeat from here")
                    conn.execute("UPDATE episodes SET played = 0 WHERE show_id = ?", (show_id,))
                    conn.execute("UPDATE shows SET plays_since_reset = 0 WHERE id = ?", (show_id,))
                elif sm.staggered(repeat):
                    self._release_each(conn, "episodes", "show_id", show_id, row[2], sm.staggered(repeat), row[0])
            conn.commit()
        finally:
            conn.close()

    def mark_intermission_played(self, intermission_id: int, group_id: int):
        """Mark an intermission clip as played."""
        self._airing = None
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE intermission_groups SET plays_since_reset = plays_since_reset + 1, "
                         "plays_total = plays_total + 1, last_clip_id = ? WHERE id = ?", (intermission_id, group_id))
            row = conn.execute("SELECT type, name, plays_since_reset, plays_total FROM intermission_groups WHERE id = ?",
                               (group_id,)).fetchone()
            conn.execute("UPDATE intermissions SET played = 1, played_seq = ? WHERE id = ?", (row[3] if row else None, intermission_id))
            if row:
                repeat = sm.group_repeat(self.model, row[0], row[1])
                if isinstance(repeat, int) and row[2] >= repeat:
                    if not self.quiet:
                        logger.info(f"{row[0]}/{row[1]}: {row[2]} clips played — its clips may repeat from here")
                    conn.execute("UPDATE intermissions SET played = 0 WHERE group_id = ?", (group_id,))
                    conn.execute("UPDATE intermission_groups SET plays_since_reset = 0 WHERE id = ?", (group_id,))
                elif sm.staggered(repeat):
                    self._release_each(conn, "intermissions", "group_id", group_id, row[3], sm.staggered(repeat), f"{row[0]}/{row[1]}")
            conn.commit()
        finally:
            conn.close()

    def _release_each(self, conn, table: str, parent: str, parent_id: int, count: int, wait: int, name: str):
        """The each-on-its-own rule, after a play: free what has waited `wait` plays; start the clock on what had none."""
        # Marked with no count: treated as having played just before this
        # play, so this one is the first of the `wait` it has to see.
        conn.execute(f"UPDATE {table} SET played_seq = ? WHERE {parent} = ? AND played = 1 AND played_seq IS NULL",
                     (count - 1, parent_id))
        freed = conn.execute(f"UPDATE {table} SET played = 0 WHERE {parent} = ? AND played = 1 AND ? - played_seq >= ?",
                             (parent_id, count, wait)).rowcount
        if freed and not self.quiet:
            logger.info(f"{name}: {freed} {'episode' if table == 'episodes' else 'clip'}{'s' if freed > 1 else ''} "
                        f"may come round again ({wait} others have played since)")

    def mark_played(self, item: Dict[str, Any]):
        """mark_episode_played or mark_intermission_played, whichever the item is."""
        if item.get("pinned"):
            self._airing = None       # a file its step named: not part of the show's own running
            return
        if item["type"] == "episode":
            self.mark_episode_played(item["episode"]["id"], item["episode"]["show_id"])
        elif item.get("intermission"):
            self.mark_intermission_played(item["intermission"]["id"], item["intermission"]["group_id"])
        self._airing = None


# =============================================================================
# DRY RUN — what would this schedule play, and why?
# =============================================================================

def dry_run(yaml_text: str, db_path: str, picks: int = 30, fresh: bool = False, seed: int = None,
            start: float = None) -> dict:
    """
    Run a schedule without broadcasting and without touching the channel.

    The channel's database is copied to a scratch folder and everything
    happens to the copy: picks are made, recorded and marked as played
    exactly as on air, so rounds complete, episodes advance and shows run
    out as they really would. The copy is deleted afterwards.

      yaml_text  the schedule to try — it need not be saved anywhere
      db_path    the channel's database (read, never written)
      picks      how many items to pick
      fresh      False: start from the channel's history as it is now
                 True:  start as a brand-new channel (nothing played)
      seed       the same seed gives the same run again
      start      the wall-clock time the run pretends to begin at (default:
                 now). A pretend clock moves on by the length of each pick,
                 so timed schedules come into force as they really would.

    Returns {"picks": [...], "steps": [sentence per step], "error": message or None}.
    Each pick is the decision's explanation (see ScheduleEngine._decide)
    plus "skipped": explanations of steps passed over just before it.
    """
    scratch = Path(tempfile.mkdtemp(prefix="tvv-dryrun-"))
    result = {"picks": [], "steps": [], "error": None}
    try:
        copy_path = scratch / "staging.db"
        source = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
        target = sqlite3.connect(copy_path)
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
        (scratch / "shows.yaml").write_text(yaml_text, encoding="utf-8")

        engine = ScheduleEngine(str(scratch / "shows.yaml"), str(copy_path),
                                rng=random.Random(seed), quiet=True)
        if fresh:
            conn = sqlite3.connect(copy_path)
            try:
                conn.executescript("""
                    UPDATE episodes SET played = 0;
                    UPDATE intermissions SET played = 0;
                    UPDATE shows SET plays_since_reset = 0, plays_total = 0;
                    UPDATE intermission_groups SET plays_since_reset = 0, plays_total = 0;
                    DELETE FROM rotation_pools;
                    DELETE FROM rotation_members;
                    DELETE FROM schedule_state;
                """)
                conn.commit()
            finally:
                conn.close()
            engine.schedule_index = 0
        result["steps"] = sm.describe_all(engine.model)
        result["timed"] = [{"name": entry["name"], "when": sm.describe_when(entry),
                            "steps": sm.describe_all(engine.model, entry["steps"])} for entry in engine.model["timed"]]
        clock = time.time() if start is None else float(start)
        result["starts_at_step"] = engine.schedule_index % max(1, len(engine.model["steps"])) + 1

        for _ in range(max(1, min(int(picks), 500))):
            try:
                item = engine.next_item(at=clock)
            except NothingToPlay as e:
                result["error"] = str(e)
                break
            engine.confirm_aired(item)
            engine.mark_played(item)
            explain = dict(item["explain"], skipped=item["skipped_steps"])
            if explain.get("seconds") is None:
                # A file that can't be measured (not there just now): assume
                # a typical length so the pretend clock still moves, and say so.
                explain["seconds"] = ASSUMED_SECONDS[item["type"]]
                explain["length_assumed"] = True
            started = datetime.strptime(explain["at"], "%Y-%m-%d %H:%M:%S").timestamp()
            clock = item["until"] if item.get("until") else started + explain["seconds"]
            result["picks"].append(explain)
    except (ScheduleError, FileNotFoundError, sqlite3.Error) as e:
        result["error"] = str(e)
    finally:
        # Every connection above is closed by now, which Windows needs before
        # it will let the folder go.
        shutil.rmtree(scratch, ignore_errors=True)
    return result
