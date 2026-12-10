"""
schedule_model.py — What a schedule means
==========================================

shows.yaml can be written in several ways (short forms, full forms, and the
older per-show rules). This module turns any of them into ONE plain
structure, so the rest of the system — the broadcaster, the dry run, the
form, the checks, the wording — all work from the same understanding.

Nothing here touches the database or picks anything. It only answers: what
does this file say?

THE MODEL
---------
A schedule is a list of STEPS, played top to bottom, forever.

Each step is a show step, an intermission step or a filler step. A filler
step is written `- filler: 60`: a holding card for that many seconds (see
FILLERS below). A show or intermission step has:

  from       what it may play
               show step:          "all" (every show on the channel) or a
                                   list of show names
               intermission step:  "all" (every type the channel uses) or a
                                   list of sources, each "type" or "type/group"

  rotation   how a step with more than one candidate chooses, and when a
             candidate may come up again:
               round   each gets a turn before any repeats (the default)
               free    any of them, any time
               N       not again until N others have been picked

  overrides  optional: a different rotation rule for particular candidates

A step with a single candidate has nothing to choose, so it always plays
that one and no rule applies.

WHO REMEMBERS WHAT
------------------
Rotation memory belongs to the SET being chosen from, not to the channel
and not to the individual show. Two steps that choose from the same set
share one rotation (three "any show" steps are one rotation, so the same
show doesn't air in two of them back to back). A step choosing from a
different set is a different rotation and is unaffected.

HOW IT IS WRITTEN (shows.yaml)
------------------------------
    schedule:
      - show: Show_One                    # one show: always plays it
      - show: [Show_One, Show_Two]        # a list: round rotation
      - show: random                      # any show on the channel
      - show:                             # the full form
          from: [Show_One, Show_Two, Show_Three]
          rotation: 2
          overrides: {Show_Three: free}
      - intermission: short               # a type
      - intermission: short/bumpers       # one group
      - intermission: random              # any type the channel uses
      - intermission: {from: [short, long/specials], rotation: free}
      - show: {from: Show_One, file: "Show One - 1x05.mkv"}    # one particular file, every time
      - intermission: {from: short/bumpers, file: "ident.mkv"}

A step that names a FILE plays exactly that file whenever it comes up. It
is outside the show's (or group's) normal running: it isn't marked as
played and doesn't move the show's place or use anyone's turn.

FILLERS
-------
A filler is a card made on the spot — a message, optionally counting down,
over a colour, picture or looping video (filler.py makes it). A channel
may describe several, and they take turns:

    filler:
      - name: Stand by
        message: "Back in {countdown}"
        background: black
      - name: Loop
        message: "Back at {time}"
        background: standby.mp4
        audio: none

With none written, one plain built-in filler is used.

TIMED SCHEDULES
---------------
The `schedule:` above is the GENERIC schedule: it airs whenever nothing
else applies. A channel may also have schedules tied to the clock, each a
running order of its own, written exactly like `schedule:`:

    timed:
      - name: Night
        when: {start: "21:00", end: "09:00"}       # every day; may cross midnight
        at_start: fit
        schedule:
          - show: [Show_Three, Show_Four]
      - name: Friday movie
        when: {days: [fri], start: "10:00"}        # no end: its steps play once
        schedule:
          - show: {from: [Movie_A, Movie_B]}
      - name: Launch night
        when: {date: 2026-10-31, start: "20:00", end: "23:00"}
        schedule: [...]

  when     start    a clock time, required
           end      with it, a WINDOW: its steps repeat until then.
                    Without it, an EVENT: its steps play through once.
           days     which days of the week it starts on (default: every day)
           every    2 = every other week, 3 = every third... (default: every week)
           since    with `every`: a date in a week that counts as an "on" week
           date     one particular day instead (not together with days)
  at_start how it begins: fluid (the default) — whatever is on air finishes
           first; fit — on the minute, with only things short enough picked
           beforehand and a filler for the rest; filler — on the minute, a
           filler covering the wait if the next pick wouldn't fit.
  at_end   the same three choices for how a window ends.

WHICH IS IN FORCE: a dated one beats a weekly one beats the generic
schedule; of two of the same kind, the one that started most recently. An
event interrupts whatever is in force, then hands back; while it plays, a
window starting does not cut it short, but a later event replaces it. Each schedule
keeps its own place in its running order. The clock is the machine's.

Everything about time here is a plain function of the model and a moment,
so the broadcaster, the dry run and the tests all ask the same questions.

OLDER FILES
-----------
Earlier versions put the rule on each show (reset_show_after) and on each
intermission group (reset_group_after), with one memory for the whole
channel. Those settings still load: a step that doesn't state its own
rotation uses them as per-candidate overrides. The memory is now per set,
as above — that is the one change in behaviour for old files.
"""

import re
from datetime import date as _date, datetime, time as _time, timedelta

ROUND, FREE = "round", "free"
ALL = "all"

# Older spellings of the same rules.
_LEGACY_RULES = {"immediate": FREE, "all": ROUND, "random": ROUND}

EPISODE_REPEAT_WORDS = ("all", "never")

DEFAULT_FILLER = {"name": "Stand by", "message": "Back in {countdown}", "background": "black", "audio": "none"}
# A text box on a filler: where its middle is (% of the picture), letter
# height (% of the picture's height), and how it looks.
DEFAULT_TEXT = {"text": "", "x": 50, "y": 50, "size": 8.3, "color": "#ffffff", "font": "", "align": "center", "outline": True}
FILLER_SECONDS = (5, 6 * 3600)       # shortest and longest a filler step may be


def clock(seconds) -> str:
    """65 -> "1:05", 3723 -> "1:02:03"."""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"


FLUID, FIT, FILL = "fluid", "fit", "filler"
BOUNDARY_RULES = (FLUID, FIT, FILL)
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class ScheduleError(ValueError):
    """A problem with what the file says, in words meant for the person editing it."""


# =============================================================================
# RULES
# =============================================================================

def parse_rotation(value):
    """
    A rotation rule as written -> "round", "free" or a whole number >= 1.
    Returns None for "not stated". Raises ScheduleError for anything else.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ScheduleError(f"'{value}' is not a rotation rule")
    if isinstance(value, int):
        if value < 1:
            raise ScheduleError("a rotation number must be 1 or more")
        return value
    word = str(value).strip().lower()
    if word in (ROUND, FREE):
        return word
    if word in _LEGACY_RULES:
        return _LEGACY_RULES[word]
    if word.isdigit() and int(word) >= 1:
        return int(word)
    raise ScheduleError(f"'{value}' is not a rotation rule (use round, free, or a number)")


def parse_repeat(value, default="all"):
    """
    When played episodes/clips may come round again:

      "all"       once every one has played, all of them at once
      "never"     never: the show (or group) stops when it runs out
      N           after N have played, all of them at once
      "each N"    each on its own: an episode (or clip) comes round again
                  once N others of the same show (or group) have played
                  since it did. The other episodes keep their own counts.
    """
    if value is None or value == "":
        return default
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 1:
            raise ScheduleError("a repeat number must be 1 or more")
        return value
    word = str(value).strip().lower()
    if word in EPISODE_REPEAT_WORDS:
        return word
    if word == "immediate":          # accepted by older versions for groups; it meant "all"
        return "all"
    if word.isdigit() and int(word) >= 1:
        return int(word)
    each = re.fullmatch(r"each\s+(\d+)", word)
    if each and int(each.group(1)) >= 1:
        return f"each {int(each.group(1))}"
    raise ScheduleError(f"'{value}' is not a repeat rule (use all, never, a number, or 'each' and a number)")


def staggered(repeat):
    """N for the each-on-its-own rule ("each N"); None for every other rule."""
    if isinstance(repeat, str) and repeat.startswith("each "):
        return int(repeat.split()[1])
    return None


# =============================================================================
# NORMALISE — any accepted form -> the model
# =============================================================================

def normalize(config: dict) -> dict:
    """
    Turn a parsed shows.yaml into the model:

      {"timed":  [{"name", "start", "end", "days", "date", "at_start", "at_end", "steps"}],   see TIME below
       "shows":  {name: {"playback_mode", "audio_track", "subtitle_track", "repeat", ...}},
       "types":  {type: {"repeat": rule, "groups": {group: {"repeat": rule}}, "only": [groups] or None}},
       "fillers": [{"name", "message", "background", "audio"}],     never empty
       "steps":  [{"kind", "from", "rotation", "overrides", "number"}],     a filler step also has "seconds"
       "legacy": {"shows": {name: rule}, "groups": {(type, group or "*"): rule}}}

    Raises ScheduleError on the first thing it can't make sense of.
    """
    config = config or {}
    shows, legacy_shows = {}, {}
    for name, opts in (config.get("shows") or {}).items():
        opts = opts if isinstance(opts, dict) else {}
        name = str(name)
        try:
            shows[name] = dict(opts, repeat=parse_repeat(opts.get("reset_episodes_after")))
            rule = parse_rotation(opts.get("reset_show_after"))
        except ScheduleError as e:
            raise ScheduleError(f"Show '{name}': {e}")
        if rule is not None:
            legacy_shows[name.lower()] = rule

    types, legacy_groups = {}, {}
    for itype, opts in (config.get("intermissions") or {}).items():
        itype, opts = str(itype).lower(), (opts if isinstance(opts, dict) else {})
        groups = opts.get("groups") if isinstance(opts.get("groups"), dict) else {}
        try:
            entry = {"repeat": parse_repeat((groups.get("*") or {}).get("reset_episodes_after",
                                            opts.get("reset_episodes_after"))),
                     "groups": {}, "only": None}
            rule = parse_rotation((groups.get("*") or {}).get("reset_group_after", opts.get("reset_group_after")))
            if rule is not None:
                legacy_groups[(itype, "*")] = rule
            named = [str(g).lower() for g in groups if g != "*"]
            for group in groups:
                if group == "*":
                    continue
                settings = groups[group] if isinstance(groups[group], dict) else {}
                entry["groups"][str(group).lower()] = {"repeat": parse_repeat(settings.get("reset_episodes_after"),
                                                                              entry["repeat"])}
                rule = parse_rotation(settings.get("reset_group_after"))
                if rule is not None:
                    legacy_groups[(itype, str(group).lower())] = rule
            # Older rule, kept: a type that names groups and has no '*' entry
            # uses only those groups.
            if named and "*" not in groups:
                entry["only"] = named
        except ScheduleError as e:
            raise ScheduleError(f"Intermission type '{itype}': {e}")
        types[itype] = entry

    fillers = _normalize_fillers(config.get("filler"))

    raw_steps = config.get("schedule")
    if raw_steps is None:
        raw_steps = []
    if not isinstance(raw_steps, list):
        raise ScheduleError("schedule: must be a list of steps, each starting with '- show:', '- intermission:' or '- filler:'")
    if not raw_steps:
        raw_steps = _fallback_steps(config.get("fallback") or {})

    steps = []
    for number, raw in enumerate(raw_steps, start=1):
        try:
            step = _normalize_step(raw)
        except ScheduleError as e:
            raise ScheduleError(f"Schedule step {number}: {e}")
        step["number"] = number
        if step["kind"] == "filler":
            step["from"] = [f["name"] for f in fillers]     # the fillers take turns, like any other set
        steps.append(step)

    timed = _normalize_timed(config.get("timed"), fillers)

    # fit: {clips_in_a_row: N} — while only short things are being played
    # ahead of an on-the-minute change, at most N intermission clips in a
    # row; after that a filler covers the rest. Not set = no limit.
    fit = config.get("fit") if isinstance(config.get("fit"), dict) else {}
    limit = fit.get("clips_in_a_row")
    if limit in (None, "", 0):
        limit = None
    elif isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ScheduleError("fit: clips_in_a_row must be a whole number, 1 or more (leave it out for no limit)")

    return {"shows": shows, "types": types, "fillers": fillers, "steps": steps, "timed": timed, "fit_clips": limit,
            "legacy": {"shows": legacy_shows, "groups": legacy_groups}}


def _fallback_steps(fallback: dict) -> list:
    """No schedule written: N random shows, then one intermission, repeating."""
    if not isinstance(fallback, dict):
        fallback = {}
    count = fallback.get("shows_before_intermission", 2)
    count = count if isinstance(count, int) and not isinstance(count, bool) and count >= 1 else 2
    steps = [{"show": "random"} for _ in range(count)]
    if fallback.get("intermission_type"):
        steps.append({"intermission": str(fallback["intermission_type"])})
    return steps


def _normalize_fillers(raw) -> list:
    """The channel's fillers as written -> a list of complete definitions (never empty)."""
    if raw is None or raw == [] or raw == {}:
        return [dict(DEFAULT_FILLER, texts=[dict(DEFAULT_TEXT, text=DEFAULT_FILLER["message"])])]
    if isinstance(raw, dict):
        raw = [raw]                      # one filler written without the list dash
    if not isinstance(raw, list):
        raise ScheduleError("filler: must be a list of fillers, each with a name and a message")
    fillers, seen = [], set()
    for number, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise ScheduleError(f"Filler {number}: must be 'name:', 'message:', 'background:' lines")
        unknown = set(entry) - set(DEFAULT_FILLER) - {"texts"}
        if unknown:
            raise ScheduleError(f"Filler {number}: unknown setting '{sorted(map(str, unknown))[0]}' "
                                "(a filler has name, message or texts, background and audio)")
        name = str(entry.get("name") or f"Filler {number}").strip()
        if name.lower() in seen:
            raise ScheduleError(f"Two fillers are named '{name}' — give each its own name")
        seen.add(name.lower())
        try:
            texts = _normalize_texts(entry)
        except ScheduleError as e:
            raise ScheduleError(f"Filler '{name}': {e}")
        fillers.append({"name": name,
                        # Every word on the card, for anything that only needs to know what it says.
                        "message": "\n".join(box["text"] for box in texts),
                        "texts": texts,
                        "background": str(entry.get("background") or DEFAULT_FILLER["background"]).strip(),
                        "audio": str(entry.get("audio") or DEFAULT_FILLER["audio"]).strip()})
    return fillers


def parse_clock(value, what: str = "time") -> int:
    """A clock time as written -> minutes after midnight. "21:00", "9:30"."""
    # Written without quotes, 21:00 reaches us from YAML as the number 1260
    # (it reads it as base 60), which happens to be the minutes we want.
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
        return value
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value))
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise ScheduleError(f"{what} '{value}' should be a clock time such as \"21:00\"")
    return int(match.group(1)) * 60 + int(match.group(2))


def _normalize_timed(raw, fillers: list) -> list:
    """
    The timed schedules as written -> a list of
      {"name", "start": minutes, "end": minutes or None, "days": [0-6, Monday = 0] or None,
       "every": weeks (1 = every week), "since": the Monday of an "on" week,
       "date": date or None, "at_start", "at_end", "steps": [...]}
    """
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list):
        raise ScheduleError("timed: must be a list of schedules, each with a name, a when and a schedule")
    timed, seen = [], set()
    for number, entry in enumerate(raw, start=1):
        where = f"Timed schedule {number}"
        if not isinstance(entry, dict):
            raise ScheduleError(f"{where}: must be 'name:', 'when:' and 'schedule:' lines")
        name = str(entry.get("name") or "").strip()
        if not name:
            raise ScheduleError(f"{where}: needs a name")
        where = f"Timed schedule '{name}'"
        if name.lower() in seen:
            raise ScheduleError(f"Two timed schedules are named '{name}' — give each its own name")
        seen.add(name.lower())
        unknown = set(entry) - {"name", "when", "at_start", "at_end", "schedule"}
        if unknown:
            raise ScheduleError(f"{where}: unknown setting '{sorted(map(str, unknown))[0]}' "
                                "(it has name, when, at_start, at_end and schedule)")
        when = entry.get("when")
        if not isinstance(when, dict) or when.get("start") is None:
            raise ScheduleError(f"{where}: needs 'when:' with at least a start time, such as {{start: \"21:00\"}}")
        unknown = set(when) - {"start", "end", "days", "date", "every", "since"}
        if unknown:
            raise ScheduleError(f"{where}: unknown 'when' setting '{sorted(map(str, unknown))[0]}' "
                                "(use start, end, days, every, since, date)")
        try:
            start = parse_clock(when["start"], "start")
            end = None if when.get("end") in (None, "") else parse_clock(when["end"], "end")
            rules = {}
            for key in ("at_start", "at_end"):
                rules[key] = str(entry.get(key) or FLUID).strip().lower()
                if rules[key] not in BOUNDARY_RULES:
                    raise ScheduleError(f"{key} must be fluid, fit or filler, not '{entry.get(key)}'")
            days, day = when.get("days"), when.get("date")
            if days in (None, "", [], "daily", "every day"):
                days = None
            else:
                days = [days] if isinstance(days, str) else days
                if not isinstance(days, list):
                    raise ScheduleError("days must be a list such as [mon, wed, fri]")
                numbers = []
                for written in days:
                    short = str(written).strip().lower()[:3]
                    if short not in DAYS:
                        raise ScheduleError(f"'{written}' is not a day of the week")
                    numbers.append(DAYS.index(short))
                days = sorted(set(numbers))
            if day in (None, ""):
                day = None
            elif not isinstance(day, _date):
                try:
                    day = _date.fromisoformat(str(day).strip())
                except ValueError:
                    raise ScheduleError(f"date '{day}' should be written year-month-day, such as 2026-10-31")
            elif isinstance(day, datetime):
                day = day.date()
            if day and days:
                raise ScheduleError("give days or a date, not both")
            every = when.get("every") or 1
            if isinstance(every, bool) or not isinstance(every, int) or every < 1:
                raise ScheduleError("every must be a whole number of weeks: 2 for every other week")
            since = when.get("since")
            if since in (None, ""):
                since = _date(2024, 1, 1)                 # any fixed Monday, so weeks always count the same way
            elif isinstance(since, datetime):
                since = since.date()
            elif not isinstance(since, _date):
                try:
                    since = _date.fromisoformat(str(since).strip())
                except ValueError:
                    raise ScheduleError(f"since '{since}' should be written year-month-day, such as 2026-10-05")
            since -= timedelta(days=since.weekday())      # the Monday of that week
            if day and every > 1:
                raise ScheduleError("'every' goes with days of the week, not with a date")
            if end is not None and end == start:
                raise ScheduleError("start and end are the same time — leave end out for something that plays once")
        except ScheduleError as e:
            raise ScheduleError(f"{where}: {e}")
        raw_steps = entry.get("schedule")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise ScheduleError(f"{where}: needs a 'schedule:' with at least one step")
        steps = []
        for step_number, raw_step in enumerate(raw_steps, start=1):
            try:
                step = _normalize_step(raw_step)
            except ScheduleError as e:
                raise ScheduleError(f"{where}, step {step_number}: {e}")
            step["number"] = step_number
            if step["kind"] == "filler":
                step["from"] = [f["name"] for f in fillers]
            steps.append(step)
        timed.append({"name": name, "start": start, "end": end, "days": days, "date": day,
                      "every": every, "since": since,
                      "at_start": rules["at_start"], "at_end": rules["at_end"] if end is not None else FLUID,
                      "steps": steps})
    return timed


# =============================================================================
# TIME — which schedule is in force, and what is coming
# =============================================================================
# All of these take the model and a moment (a datetime in the machine's
# local time) and look nothing up anywhere else.

def occurrences(entry: dict, around: datetime) -> list:
    """
    The times a timed schedule happens near `around`: [(start, end or None)],
    covering from the day before to a week ahead (a dated one: its one day).
    """
    if entry["date"]:
        days = [entry["date"]]
    else:
        days = [around.date() + timedelta(days=n) for n in range(-1, 9)]
        days = [d for d in days if entry["days"] is None or d.weekday() in entry["days"]]
        if entry["every"] > 1:
            # Weeks run Monday to Sunday and are counted from the `since` week.
            days = [d for d in days if ((d - timedelta(days=d.weekday()) - entry["since"]).days // 7) % entry["every"] == 0]
    found = []
    for day in days:
        start = datetime.combine(day, _time(entry["start"] // 60, entry["start"] % 60))
        end = None
        if entry["end"] is not None:
            end = datetime.combine(day, _time(entry["end"] // 60, entry["end"] % 60))
            if end <= start:
                end += timedelta(days=1)          # crosses midnight
        found.append((start, end))
    return found


def _rank(entry: dict) -> int:
    return 2 if entry["date"] else 1              # a dated one beats a weekly one


def window_in_force(model: dict, moment: datetime):
    """
    The window that applies at `moment`, as (entry, start, end) — or None,
    meaning the generic schedule. Events are not windows: see event_starting.
    """
    best = None
    for entry in model["timed"]:
        if entry["end"] is None:
            continue
        for start, end in occurrences(entry, moment):
            if start <= moment < end and (best is None or (_rank(entry), start) > (_rank(best[0]), best[1])):
                best = (entry, start, end)
    return best


def event_starting(model: dict, after: datetime, upto: datetime):
    """
    The event (a timed schedule with no end) whose start falls after `after`
    and no later than `upto`, as (entry, start) — or None. With several,
    the one that counts most (dated over weekly, then the latest).
    """
    best = None
    for entry in model["timed"]:
        if entry["end"] is not None:
            continue
        for start, _ in occurrences(entry, upto):
            if after < start <= upto and (best is None or (_rank(entry), start) > (_rank(best[0]), best[1])):
                best = (entry, start)
    return best


def next_hard_change(model: dict, moment: datetime, window=None, events_only: bool = False):
    """
    The next moment after `moment` at which the schedule must change ON THE
    MINUTE, as (when, rule, name of what starts or None) — or None if
    nothing ahead is that strict. `window` is the window now in force (from
    window_in_force), or None when it is the generic schedule or an event.

    A change is on the minute when a schedule begins with at_start fit or
    filler, or the window in force ends with at_end fit or filler. When an
    end and a start fall together, the stricter wins, and between fit and
    filler the incoming schedule's choice is used.

    events_only: an event is part-way through its steps. A window does not
    cut into it (the window begins when the event has finished); only
    another event's start does.
    """
    best = None
    for entry in model["timed"]:
        if entry["at_start"] == FLUID or (events_only and entry["end"] is not None):
            continue
        for start, end in occurrences(entry, moment):
            if start <= moment or (best and start >= best[0]):
                continue
            if end is not None:
                # A window only "starts" if it is the one in force from then.
                takes_over = window_in_force(model, start)
                if not takes_over or takes_over[0]["name"] != entry["name"]:
                    continue
            best = (start, entry["at_start"], entry["name"])
    if window and window[0]["at_end"] != FLUID and window[2] > moment and (best is None or window[2] < best[0]):
        best = (window[2], window[0]["at_end"], None)
    return best


def timed_clashes(model: dict, around: datetime) -> list:
    """
    Timed schedules that can never both happen, in words: two with no end
    time starting at the same moment (only one plays), or two windows over
    exactly the same hours (the first listed is used).
    """
    found, timed = [], model["timed"]
    for i, first in enumerate(timed):
        for second in timed[i + 1:]:
            if (first["end"] is None) != (second["end"] is None):
                continue
            shared = set(occurrences(first, around)) & set(occurrences(second, around))
            if not shared:
                continue
            when = min(shared)[0]
            if first["end"] is None:
                wins = max(first, second, key=_rank)["name"] if _rank(first) != _rank(second) else second["name"]
                found.append(f"'{first['name']}' and '{second['name']}' both start at {when:%H:%M} on {when:%A %d %B}: "
                             f"only '{wins}' will play then. Give them different start times.")
            elif _rank(first) == _rank(second):
                found.append(f"'{first['name']}' and '{second['name']}' cover exactly the same hours on {when:%A %d %B}: "
                             f"'{first['name']}' is used and '{second['name']}' never plays then.")
    return found


def describe_when(entry: dict) -> str:
    """When a timed schedule happens, and how it begins and ends, in words."""
    def clock_time(minutes):
        return f"{minutes // 60:02}:{minutes % 60:02}"
    names = ("Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays")
    if entry["date"]:
        day = f"On {entry['date'].strftime('%A')} {entry['date'].isoformat()}"
    elif entry["days"] is None or len(entry["days"]) == 7:
        day = "Every day"
    else:
        day = "On " + _join([names[d] for d in entry["days"]], "and")
    if not entry["date"] and entry["every"] > 1:
        weeks = "every other week" if entry["every"] == 2 else f"every {entry['every']} weeks"
        day = f"{day}, {weeks} (counting from the week of {entry['since'].isoformat()}),"
    hard = {FIT: "on the minute, with shorter things and then a filler leading up to it",
            FILL: "on the minute: if the item due next would run past it, a filler plays until then instead"}
    if entry["end"] is None:
        text = f"{day} at {clock_time(entry['start'])}: its steps play through once, then the channel goes back to what it was doing."
    else:
        text = f"{day} from {clock_time(entry['start'])} to {clock_time(entry['end'])}"
        text += " the next day." if entry["end"] <= entry["start"] else "."
    if entry["at_start"] == FLUID:
        text += " Starts once whatever is on air at that time has finished."
    else:
        text += f" Starts {hard[entry['at_start']]}."
    if entry["end"] is not None:
        text += (" Ends once whatever is on air at the end time has finished." if entry["at_end"] == FLUID
                 else f" Ends {hard[entry['at_end']]}.")
    return text


def _normalize_texts(entry: dict) -> list:
    """A filler's text boxes: its `texts` list, or its one `message` as a box in the middle."""
    raw = entry.get("texts")
    if raw is None:
        message = "" if entry.get("message") is None else str(entry["message"])
        return [dict(DEFAULT_TEXT, text=message)] if message.strip() else []
    if entry.get("message") not in (None, ""):
        raise ScheduleError("give 'message' or 'texts', not both")
    if not isinstance(raw, list):
        raise ScheduleError("texts must be a list of text boxes")
    if len(raw) > 50:
        raise ScheduleError("a filler can have at most 50 text boxes")
    boxes = []
    for number, box in enumerate(raw, start=1):
        if not isinstance(box, dict):
            raise ScheduleError(f"text box {number} must be 'text:', 'x:', 'y:' and so on")
        unknown = set(box) - set(DEFAULT_TEXT)
        if unknown:
            raise ScheduleError(f"text box {number}: unknown setting '{sorted(map(str, unknown))[0]}' "
                                "(a text box has text, x, y, size, color, font, align and outline)")
        clean = dict(DEFAULT_TEXT, text="" if box.get("text") is None else str(box["text"]))
        for key, low, high in (("x", 0, 100), ("y", 0, 100), ("size", 1, 50)):
            value = box.get(key, DEFAULT_TEXT[key])
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ScheduleError(f"text box {number}: {key} must be a number from {low} to {high}")
            clean[key] = value
        clean["color"] = str(box.get("color") or DEFAULT_TEXT["color"]).strip()
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", clean["color"]):
            raise ScheduleError(f"text box {number}: color should look like \"#ffffff\"")
        clean["font"] = str(box.get("font") or "").strip()
        clean["align"] = str(box.get("align") or "center").strip().lower()
        if clean["align"] not in ("left", "center", "right"):
            raise ScheduleError(f"text box {number}: align must be left, center or right")
        clean["outline"] = bool(box.get("outline", True))
        boxes.append(clean)
    return boxes


def _normalize_step(raw) -> dict:
    if not isinstance(raw, dict) or len(raw) != 1 or next(iter(raw)) not in ("show", "intermission", "filler"):
        raise ScheduleError("must be exactly 'show: ...', 'intermission: ...' or 'filler: seconds'")
    kind, spec = next(iter(raw.items()))

    if kind == "filler":
        low, high = FILLER_SECONDS
        if isinstance(spec, bool) or not isinstance(spec, (int, float)) or not low <= spec <= high:
            raise ScheduleError(f"a filler needs its length in seconds, from {low} to {high} — for example 'filler: 60'")
        return {"kind": kind, "seconds": spec, "from": [], "rotation": None, "overrides": {}, "override_names": {},
                "file": None}

    rotation, overrides, as_written, pinned = None, {}, {}, None
    if isinstance(spec, dict):
        unknown = set(spec) - {"from", "rotation", "overrides", "file"}
        if unknown:
            raise ScheduleError(f"unknown setting '{sorted(unknown)[0]}' (a step has from, rotation, overrides and file)")
        if spec.get("file") not in (None, ""):
            pinned = str(spec["file"]).strip()
            if spec.get("rotation") is not None or spec.get("overrides"):
                raise ScheduleError("a step that names a file plays just that file, so it has no rotation or overrides")
        rotation = parse_rotation(spec.get("rotation"))
        raw_overrides = spec.get("overrides") or {}
        if not isinstance(raw_overrides, dict):
            raise ScheduleError("overrides must be a list of 'name: rule' lines")
        for member, rule in raw_overrides.items():
            parsed = parse_rotation(rule)
            if parsed is None:
                raise ScheduleError(f"override for '{member}' has no rule")
            overrides[str(member).lower()] = parsed
            as_written[str(member).lower()] = str(member)
        spec = spec.get("from", "all")

    if spec is None:
        raise ScheduleError("has no value — use 'random', a name, or a list of names")
    if isinstance(spec, str):
        source = ALL if spec.strip().lower() in ("random", ALL) else [spec.strip()]
    elif isinstance(spec, list):
        source = [str(s).strip() for s in spec if isinstance(s, (str, int)) and str(s).strip()]
        if not source or len(source) != len(spec):
            raise ScheduleError("needs 'random', a name, or a list of names")
        if any(s.lower() in ("random", ALL) for s in source):
            raise ScheduleError("'random' can't be mixed with names in a list — use it on its own")
    else:
        raise ScheduleError("needs 'random', a name, or a list of names")

    if kind == "intermission" and source != ALL:
        for entry in source:
            if not re.fullmatch(r"[^/]+(/[^/]+)?", entry):
                raise ScheduleError(f"'{entry}' should be a type, or type/group")

    if pinned and (source == ALL or len(source) != 1 or (kind == "intermission" and "/" not in source[0])):
        raise ScheduleError("a step that names a file needs the one show it is in" if kind == "show"
                            else "a step that names a file needs the one group it is in, written type/group")

    # Rules are looked up without regard to capitals; the names are kept as
    # written for showing and saving.
    return {"kind": kind, "from": source, "rotation": rotation, "overrides": overrides, "override_names": as_written,
            "file": pinned}


# =============================================================================
# QUESTIONS ABOUT A STEP
# =============================================================================

def pool_key(step: dict) -> str:
    """
    The name of the rotation a step belongs to. Built from WHAT is being
    chosen from, so steps choosing from the same set share one rotation, and
    moving a step up or down the running order doesn't lose its memory.
    """
    if step["from"] == ALL:
        return f"{step['kind']}:*"
    return f"{step['kind']}:" + "|".join(sorted(s.lower() for s in step["from"]))


def chooses(step: dict) -> bool:
    """Does this step choose between things (as opposed to naming exactly one)?"""
    if step["from"] == ALL or len(step["from"]) > 1:
        return True
    return step["kind"] == "intermission" and "/" not in step["from"][0]    # a type has several groups


def member_rule(step: dict, model: dict, member: str):
    """
    The rotation rule for one candidate in one step:
    the step's override for it, else the step's own rule, else the rule
    older files put on the show or group, else "round".
    """
    member = member.lower()
    itype, _, group = member.partition("/")
    if member in step["overrides"]:
        return step["overrides"][member]
    if step["kind"] == "intermission" and itype in step["overrides"]:
        return step["overrides"][itype]            # an exception for a whole type covers its groups
    if step["rotation"] is not None:
        return step["rotation"]
    legacy = model["legacy"]
    if step["kind"] == "show":
        return legacy["shows"].get(member, ROUND)
    return legacy["groups"].get((itype, group), legacy["groups"].get((itype, "*"), ROUND))


def known_members(step: dict, model: dict) -> list:
    """
    The candidates of a step that can be named from the file alone, without
    looking at the media folder: shows by name; for intermissions, the
    groups written out in the step or given their own rule in an older
    file. A bare type stands in as "type/*" — "its groups, by the type's rule".
    """
    if step["kind"] in ("show", "filler"):
        return list(model["shows"]) if step["from"] == ALL else list(step["from"])
    sources = list(model["types"]) if step["from"] == ALL else [s.lower() for s in step["from"]]
    members = [s for s in sources if "/" in s]
    for source in sources:
        if "/" not in source:
            members.append(source + "/*")
            members += [f"{t}/{g}" for (t, g) in model["legacy"]["groups"] if t == source and g != "*"]
    return members


def stated_rules(step: dict, model: dict) -> tuple:
    """
    A step's rotation as (rule for the step, {candidate: different rule}).

    When the step states its rule, that is simply it. For an older file,
    where the rules sat on each show, the commonest rule among the step's
    candidates is taken as the step's rule and the rest become exceptions —
    which says the same thing in the newer shape.
    """
    if step["rotation"] is not None:
        names = step.get("override_names", {})
        return step["rotation"], {names.get(key, key): rule for key, rule in step["overrides"].items()}
    members = known_members(step, model)
    rules = {m: member_rule(step, model, m[:-1] if m.endswith("/*") else m) for m in members}
    base = None
    if base is None:
        counted = {}
        for rule in rules.values():
            counted[rule] = counted.get(rule, 0) + 1
        # Commonest; ties go to "round", then to the first written.
        base = max(counted, key=lambda r: (counted[r], r == ROUND)) if counted else ROUND
    exceptions = {}
    for member, rule in rules.items():
        if member.endswith("/*"):
            if rule != base:
                exceptions[member[:-2]] = rule         # the whole type
        elif rule != rules.get(member.partition("/")[0] + "/*", base) or (rule != base and "/" not in member):
            exceptions[member] = rule
        elif rule != base and member.partition("/")[0] + "/*" not in rules:
            exceptions[member] = rule
    return base, exceptions


def group_repeat(model: dict, itype: str, group: str):
    """When a group's played clips may come round again."""
    entry = model["types"].get(itype.lower())
    if not entry:
        return "all"
    return entry["groups"].get(group.lower(), {}).get("repeat", entry["repeat"])


def group_allowed(model: dict, itype: str, group: str) -> bool:
    """Is this group one the type is set to use? (See "only" in normalize.)"""
    entry = model["types"].get(itype.lower())
    return not entry or entry["only"] is None or group.lower() in entry["only"]


# =============================================================================
# WORDS — the same sentences in the form, the dry run and the log
# =============================================================================

def _join(names: list, word: str = "or") -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + f" {word} " + names[-1]


def rule_sentence(rule, noun: str) -> str:
    plural = noun + "s"
    if rule == FREE:
        return f"Any {noun} can come up at any time, even twice in a row."
    if rule == ROUND:
        return f"Each {noun} gets a turn before any repeats, and never the same one twice in a row."
    if rule == 1:
        return f"Never the same {noun} twice in a row."
    return f"A {noun} won't come up again until {rule} other {plural} have."


def describe(step: dict, model: dict) -> str:
    """One plain sentence (or two) saying what a step will do."""
    show_step = step["kind"] == "show"
    noun = "show" if show_step else "group"

    if step["kind"] == "filler":
        if not chooses(step):
            return f"Shows the filler '{step['from'][0]}' for {clock(step['seconds'])}."
        return (f"Shows a filler for {clock(step['seconds'])}: one of {_join(step['from'])}. "
                "Each gets a turn before any repeats.")

    if step.get("file"):
        return (f"Plays the file '{step['file']}' from {step['from'][0]}, every time. "
                f"It doesn't count as the {noun}'s turn or change what the {noun} plays next.")

    if not chooses(step):
        name = step["from"][0]
        if show_step:
            return f"Plays the next episode of {name}."
        # One group: nothing to choose between, but its clips still have a rule.
        itype, _, group = name.partition("/")
        repeat = group_repeat(model, itype, group)
        clips = ("Each clip plays once; after that the step is skipped." if repeat == "never"
                 else "No clip repeats until every clip in the group has played." if repeat == "all"
                 else f"A clip can come round again once {staggered(repeat)} others have played since it did."
                 if staggered(repeat) else f"Played clips may come round again after {repeat} have played.")
        return f"Plays a clip from {name}. {clips}"

    if step["from"] == ALL:
        what = "any show on the channel" if show_step else "a clip from any intermission type the channel uses"
    elif show_step:
        what = "one of " + _join(step["from"])
    else:
        what = "a clip from " + _join(step["from"])
    text = f"Plays {what}."

    base, exceptions = stated_rules(step, model)
    text += " " + rule_sentence(base, noun)

    different = {}
    for name, rule in exceptions.items():
        different.setdefault(rule, []).append(name)
    for rule, members in different.items():
        if rule == FREE:
            text += f" Except {_join(members, 'and')}: any time."
        elif rule == ROUND:
            text += f" Except {_join(members, 'and')}: one turn each per round."
        else:
            text += f" Except {_join(members, 'and')}: not again until {rule} others have."
    return text


def describe_all(model: dict, steps: list = None) -> list:
    """
    describe() for every step, with a note where steps share a rotation.
    `steps` is a timed schedule's own; left out, the generic schedule's.
    """
    steps = model["steps"] if steps is None else steps
    by_pool = {}
    for step in steps:
        if chooses(step):
            by_pool.setdefault(pool_key(step), []).append(step["number"])
    sentences = []
    for step in steps:
        text = describe(step, model)
        others = [n for n in by_pool.get(pool_key(step), []) if n != step["number"]] if chooses(step) else []
        if others:
            text += (f" Shares its rotation with step{'s' if len(others) > 1 else ''} "
                     f"{_join([str(n) for n in others], 'and')} (same set).")
        sentences.append(text)
    return sentences
