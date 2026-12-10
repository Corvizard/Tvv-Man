"""
schedule_config.py — shows.yaml for the console
================================================

shows.yaml is the per-channel schedule. It can be edited two ways: as text
(the Schedule tab) or through the schedule editor form. Both go through
this module, so both get the same checks and neither can write a file the
broadcaster would choke on.

WHAT A SCHEDULE MEANS — the steps, the rotation rules, how they are written
— is defined once, in engine/schedule_model.py, and used by the broadcaster
too. Read that file's opening notes first. This module adds what only the
console needs:

  load / dump     text <-> data
  validate        problems (block saving) and warnings (worth a look)
  to_form /       data <-> the plainer shape the editor form works with.
  from_form       Going through the form also tidies an older file: rules
                  that used to sit on each show move onto the steps.
  starter         the schedule a new channel begins with
  active_...      can the running order, as written, ever play this?
"""

import sys

import yaml

from paths import APP_DIR

# The schedule rules live with the engine, which runs as its own program per
# channel. Make that folder importable here so there is one copy of them.
_ENGINE = str(APP_DIR / "engine")
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

import schedule_model as sm                      # noqa: E402
from schedule_model import ScheduleError, ROUND, FREE, ALL   # noqa: E402

PLAYBACK_MODES = ("sequential", "random")

SHOW_DEFAULTS = {
    "playback_mode":        "sequential",
    "audio_track":          0,
    "subtitle_track":       -1,
    "reset_episodes_after": "all",
}

HEADER = """\
# shows.yaml — this channel's schedule.
#
# Edit it here as text, or with "Schedule" in the console — both write this
# same file, and changes apply without restarting the channel.
# What each setting means is explained in DOCUMENTATION.md, section 5.
"""


# =============================================================================
# LOAD / DUMP
# =============================================================================

def load(text: str) -> dict:
    """Parse shows.yaml text. Raises ValueError with a readable message."""
    try:
        config = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML syntax: {e}")
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ValueError("shows.yaml must be a set of sections (shows:, schedule: ...), not a list or single value")
    return config


def dump(config: dict) -> str:
    """
    Write a config back out as shows.yaml text.

    Sections come out in a fixed, readable order; anything else in the file
    that this module doesn't know about is kept and written after them.
    Hand-written comments are NOT kept — YAML parsers discard them — which
    is why the console saves a .bak copy before the form overwrites a file.
    """
    known = ("shows", "intermissions", "filler", "schedule", "fallback", "timed", "fit")
    ordered = {k: config[k] for k in known if config.get(k)}
    ordered.update({k: v for k, v in config.items() if k not in known})

    parts = [HEADER]
    for key, value in ordered.items():
        parts.append(yaml.dump({key: value}, Dumper=_Dumper, sort_keys=False, allow_unicode=True,
                               default_flow_style=False, width=1000))
    return "\n".join(parts)


class _Dumper(yaml.SafeDumper):
    """Writes a list of plain names on one line — [A, B, C] — as a person would."""


def _list_on_one_line(dumper, data):
    plain = all(isinstance(item, (str, int, float)) for item in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=plain and bool(data))


_Dumper.add_representer(list, _list_on_one_line)


def starter(show_names: list, intermission_types: list) -> dict:
    """The config a brand-new channel starts with: every chosen show in
    rotation, an intermission between episodes if there are any."""
    config = {"shows": {name: dict(SHOW_DEFAULTS) for name in show_names}}
    if intermission_types:
        config["intermissions"] = {t: {} for t in intermission_types}
    config["schedule"] = [{"show": "random"}]
    if intermission_types:
        config["schedule"].append({"intermission": "random"})
    return config


# =============================================================================
# VALIDATE
# =============================================================================

def validate(config: dict, library: dict = None) -> tuple:
    """
    Check a config against what the broadcaster accepts.

    Returns (errors, warnings), both lists of plain sentences.
      errors   — the broadcaster couldn't use this. Don't save.
      warnings — legal, but probably not what was meant (e.g. a show that
                 isn't in the media folder). Only produced when `library`
                 (the output of console.inspect_media) is given.
    """
    errors, warnings = [], []

    shows = config.get("shows") or {}
    if not isinstance(shows, dict) or not shows:
        errors.append("No shows: add at least one show to the channel.")
        shows = {}
    for name, opts in shows.items():
        where = f"Show '{name}'"
        if not isinstance(opts, dict):
            errors.append(f"{where}: settings must be a list of 'key: value' lines.")
            continue
        mode = opts.get("playback_mode", "sequential")
        if mode not in PLAYBACK_MODES:
            errors.append(f"{where}: playback_mode must be sequential or random, not '{mode}'.")
        for key, minimum in (("audio_track", 0), ("subtitle_track", -1)):
            value = opts.get(key, minimum)
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                errors.append(f"{where}: {key} must be a whole number, {minimum} or more.")

    if config.get("intermissions") is not None and not isinstance(config["intermissions"], dict):
        errors.append("intermissions: must be a set of types, each with its own settings.")

    try:
        model = sm.normalize(dict(config, shows=shows if isinstance(shows, dict) else {}))
    except ScheduleError as e:
        return errors + [f"{e}."], warnings

    if not config.get("schedule") and not config.get("fallback"):
        errors.append("The running order is empty: add at least one step.")

    on_channel = {name.lower() for name in model["shows"]}
    for label, step in _every_step(model):
        where = f"{label} step {step['number']}"
        members = [] if step["from"] == ALL else [s.lower() for s in step["from"]]
        if step["kind"] == "show" and step["from"] != ALL:
            for name in step["from"]:
                if name.lower() not in on_channel:
                    errors.append(f"{where}: '{name}' is not one of this channel's shows.")
        for name in step["overrides"]:
            in_step = name in (on_channel if step["from"] == ALL else members) if step["kind"] == "show" else \
                (step["from"] == ALL or name in members or name.partition("/")[0] in members)
            if not in_step:
                written = step.get("override_names", {}).get(name, name)
                errors.append(f"{where}: the exception for '{written}' doesn't match anything this step plays.")

    if not errors:
        from datetime import datetime
        warnings += sm.timed_clashes(model, datetime.now())
    if library is not None and not errors:
        warnings += _library_warnings(model, library)
    return errors, warnings


def _library_warnings(model: dict, library: dict) -> list:
    """Things that are legal but don't match what's in the media folder."""
    warnings = []
    on_disk = {s["name"].lower() for s in library.get("shows", [])}
    for name in model["shows"]:
        if name.lower() not in on_disk:
            warnings.append(f"Show '{name}' has no folder in the media library — it will never play.")

    types = {t["name"]: set(t.get("groups", [])) for t in library.get("intermission_types", [])}
    for itype in model["types"]:
        if itype not in types:
            warnings.append(f"Intermission type '{itype}' is not in the media library.")
    for label, step in _every_step(model):
        if step["kind"] != "intermission":
            continue
        where = f"{label} step {step['number']}"
        if step["from"] == ALL:
            if not types:
                warnings.append(f"{where}: there are no intermissions in the media library.")
            continue
        for source in step["from"]:
            itype, _, group = source.lower().partition("/")
            if itype not in types:
                warnings.append(f"{where}: intermission type '{itype}' is not in the media library.")
            elif group and group not in types[itype]:
                warnings.append(f"{where}: intermission group '{source}' is not in the media library.")
    return warnings


def _every_step(model: dict):
    """Every step of every schedule, with how to refer to its schedule: ("Schedule" | "'Night',", step)."""
    for step in model["steps"]:
        yield "Schedule", step
    for entry in model["timed"]:
        for step in entry["steps"]:
            yield f"'{entry['name']}',", step


def describe_timed(config: dict) -> list:
    """For each timed schedule: {"name", "when": in words, "steps": [a sentence per step]}."""
    model = sm.normalize(config)
    return [{"name": entry["name"], "when": sm.describe_when(entry), "steps": sm.describe_all(model, entry["steps"])}
            for entry in model["timed"]]


def week_view(config: dict, first_day=None) -> dict:
    """
    Which schedule is in force through a week (or two), for drawing: the days from
    `first_day` (default today), each cut into half hours.
      {"days": [{"date", "label", "slots": [name or "" x48]}],
       "events": [{"day": 0-6, "minute": minutes after midnight, "name"}]}
    """
    from datetime import date, datetime, timedelta
    model = sm.normalize(config)
    first_day = first_day or date.today()
    days, events = [], []
    # Two weeks when something only happens every other week, so both kinds of week show.
    for offset in range(14 if any(entry["every"] > 1 for entry in model["timed"]) else 7):
        day = first_day + timedelta(days=offset)
        midnight = datetime.combine(day, datetime.min.time())
        slots = []
        for half_hour in range(48):
            window = sm.window_in_force(model, midnight + timedelta(minutes=30 * half_hour))
            slots.append(window[0]["name"] if window else "")
        days.append({"date": day.isoformat(), "label": day.strftime("%a %d"), "slots": slots})
        for entry in model["timed"]:
            if entry["end"] is None:
                events += [{"day": offset, "minute": entry["start"], "name": entry["name"]}
                           for start, _ in sm.occurrences(entry, midnight) if start.date() == day]
    return {"days": days, "events": events}


def describe(config: dict) -> list:
    """One plain sentence per step. Raises ScheduleError if the file makes no sense."""
    return sm.describe_all(sm.normalize(config))


# =============================================================================
# THE FORM'S SHAPE
# =============================================================================
# The editor works with steps written out in full — every step has a kind,
# a `from`, a rotation rule and a list of exceptions — so it never has to
# know the short ways of writing them, or where older files kept the rules.
#
#   {"shows": {name: {playback_mode, audio_track, subtitle_track, reset_episodes_after, ...}},
#    "types": {type: {"repeat": rule, "groups": {group: rule}}},   groups: only those that differ from the type
#    "steps": [{"kind", "from": "all" | [names], "rotation": "round"|"free"|N, "overrides": {name: rule}}],
#             or {"kind": "filler", "seconds": N}
#    "timed": [{"name", "when": {"start": "21:00", "end": "09:00" or "", "days": ["fri", ...], "date": "2026-10-31" or "",
#                                 "every": weeks (1 = every week), "since": "2026-10-05" or ""},
#               "at_start", "at_end", "steps": [as above]}],
#    "fit_clips": N or None,     at most N clips in a row while fitting before a timed change
#    a step may also carry "file": "name.mkv" (with exactly one name in "from")
#    "fillers": [{name, message, background, audio}],   empty = none written, the built-in one is used
#    "extra": {anything else in the file, kept as it is}}

def to_form(config: dict) -> dict:
    model = sm.normalize(config)
    known = ("shows", "intermissions", "filler", "schedule", "fallback", "timed", "fit")

    shows = {}
    for name, opts in model["shows"].items():
        kept = {k: v for k, v in opts.items() if k not in ("repeat", "reset_show_after", "reset_episodes_after")}
        shows[name] = dict(SHOW_DEFAULTS, **kept, reset_episodes_after=opts["repeat"])

    def as_form(step):
        if step["kind"] == "filler":
            return {"kind": "filler", "seconds": step["seconds"]}
        rotation, overrides = sm.stated_rules(step, model)
        return {"kind": step["kind"], "from": step["from"], "rotation": rotation, "overrides": overrides,
                "file": step.get("file") or ""}

    steps = [as_form(step) for step in model["steps"]]
    timed = [{"name": entry["name"],
              "when": {"start": _clock(entry["start"]), "end": "" if entry["end"] is None else _clock(entry["end"]),
                       "days": [sm.DAYS[d] for d in entry["days"] or []],
                       "every": entry["every"], "since": entry["since"].isoformat() if entry["every"] > 1 else "",
                       "date": entry["date"].isoformat() if entry["date"] else ""},
              "at_start": entry["at_start"], "at_end": entry["at_end"],
              "steps": [as_form(step) for step in entry["steps"]]} for entry in model["timed"]]

    return {
        "shows": shows,
        "types": {itype: {"repeat": entry["repeat"],
                          "groups": {group: settings["repeat"] for group, settings in entry["groups"].items()
                                     if settings["repeat"] != entry["repeat"]}}
                  for itype, entry in model["types"].items()},
        "steps": steps,
        "timed": timed,
        "fit_clips": model["fit_clips"],        # None = no limit
        # As written: empty when the channel describes none and the built-in one is used.
        "fillers": model["fillers"] if config.get("filler") else [],
        "extra": {k: v for k, v in config.items() if k not in known},
    }


def from_form(form: dict, previous: dict = None) -> dict:
    """
    The form's shape -> the structure written to shows.yaml, using the short
    ways of writing a step wherever they say the same thing. `previous` is
    the config the form was opened from: a form that says nothing about a
    type's groups keeps the per-group clip settings that config had.
    """
    config = dict(form.get("extra") or {})
    config["shows"] = {name: dict(opts) for name, opts in (form.get("shows") or {}).items()}

    old_types = (previous or {}).get("intermissions") or {}
    types = {}
    for itype, entry in (form.get("types") or {}).items():
        kept = old_types.get(itype) if isinstance(old_types.get(itype), dict) else {}
        groups = {}
        if isinstance(entry.get("groups"), dict):
            # Only a group that differs from its type needs writing down.
            for group, rule in entry["groups"].items():
                if rule != entry.get("repeat", "all"):
                    groups[str(group)] = {"reset_episodes_after": rule}
        else:
            for group, settings in (kept.get("groups") or {}).items():
                if group != "*" and isinstance(settings, dict) and "reset_episodes_after" in settings:
                    groups[group] = {"reset_episodes_after": settings["reset_episodes_after"]}
        out = {k: v for k, v in kept.items() if k not in ("groups", "reset_group_after", "reset_episodes_after")}
        if entry.get("repeat", "all") != "all":
            out["reset_episodes_after"] = entry["repeat"]
        if groups:
            out["groups"] = dict(groups, **{"*": {"reset_episodes_after": entry.get("repeat", "all")}})
            out.pop("reset_episodes_after", None)
        types[itype] = out
    if types:
        config["intermissions"] = types

    # A form that says nothing about fillers keeps the ones the file had.
    if isinstance(form.get("fillers"), list):
        fillers = [_filler_as_written(entry) for entry in form["fillers"]]
    else:
        fillers = (previous or {}).get("filler")
    if fillers:
        config["filler"] = fillers

    def as_written(step):
        if step["kind"] == "filler":
            return {"filler": step.get("seconds", 60)}
        source = step.get("from", ALL)
        if step.get("file"):
            return {step["kind"]: {"from": source[0] if isinstance(source, list) and len(source) == 1 else source,
                                   "file": step["file"]}}
        rotation, overrides = step.get("rotation", ROUND), dict(step.get("overrides") or {})
        probe = {"kind": step["kind"], "from": source, "rotation": rotation, "overrides": overrides}
        if not sm.chooses(probe):
            value = source[0]                                   # one show / one group: no rule to state
        elif rotation == ROUND and not overrides:
            value = "random" if source == ALL else (source if len(source) > 1 else source[0])
        else:
            value = {"from": source, "rotation": rotation}
            if overrides:
                value["overrides"] = overrides
        return {step["kind"]: value}

    config["schedule"] = [as_written(step) for step in form.get("steps") or []]

    # The limit on clips in a row while fitting: likewise kept unless the form speaks.
    limit = form["fit_clips"] if "fit_clips" in form else ((previous or {}).get("fit") or {}).get("clips_in_a_row")
    if limit:
        config["fit"] = {"clips_in_a_row": limit}

    # Timed schedules: a form that says nothing about them keeps the file's.
    if isinstance(form.get("timed"), list):
        timed = []
        for entry in form["timed"]:
            when = {"start": (entry.get("when") or {}).get("start") or "00:00"}
            for key in ("end", "days", "date"):
                if (entry.get("when") or {}).get(key):
                    when[key] = entry["when"][key]
            every = (entry.get("when") or {}).get("every") or 1
            if isinstance(every, int) and every > 1 and "date" not in when:
                when["every"] = every
                if entry["when"].get("since"):
                    when["since"] = entry["when"]["since"]
            out = {"name": entry.get("name", ""), "when": when}
            for key in ("at_start", "at_end"):          # fluid is the default: only a stricter choice is written
                if entry.get(key) in (sm.FIT, sm.FILL) and (key == "at_start" or "end" in when):
                    out[key] = entry[key]
            out["schedule"] = [as_written(step) for step in entry.get("steps") or []]
            timed.append(out)
    else:
        timed = (previous or {}).get("timed")
    if timed:
        config["timed"] = timed
    return config


def _filler_as_written(entry: dict) -> dict:
    """
    A filler from the form -> how it is written in the file: one centred
    piece of text is just `message:`; anything more is `texts:`, each box
    listing only what differs from a plain one.
    """
    plain = sm.DEFAULT_TEXT
    out = {"name": entry.get("name", "")}
    boxes = entry.get("texts")
    if boxes is None:
        out["message"] = entry.get("message", "")
    elif len(boxes) == 1 and all(boxes[0].get(key, plain[key]) == plain[key] for key in plain if key != "text"):
        out["message"] = boxes[0].get("text", "")
    elif boxes:
        out["texts"] = [dict({"text": box.get("text", "")},
                             **{key: box[key] for key in plain if key != "text" and key in box and box[key] != plain[key]})
                        for box in boxes]
    else:
        out["message"] = ""
    out["background"] = entry.get("background") or "black"
    out["audio"] = entry.get("audio") or "none"
    return out


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02}:{minutes % 60:02}"


# =============================================================================
# WHAT IS ACTUALLY IN USE
# =============================================================================
# A show can be on the channel (listed under shows:) without the running
# order ever reaching it — every step names specific shows and this one
# isn't among them. These answer "can the running order, as written, ever
# play this?".

def _model(config: dict):
    try:
        return sm.normalize(config)
    except ScheduleError:
        return None


def active_shows(config: dict) -> set:
    """Lower-case names of the shows the running order can play."""
    model = _model(config)
    if not model:
        return set()
    shows = {name.lower() for name in model["shows"]}
    active = set()
    for _, step in _every_step(model):
        if step["kind"] == "show":
            if step["from"] == ALL:
                return shows
            active.update(s.lower() for s in step["from"])
    return active & shows


def intermission_is_active(config: dict, itype: str, group: str) -> bool:
    """Can the running order play clips from this intermission type/group?"""
    model = _model(config)
    if not model:
        return False
    itype, group = str(itype).lower(), str(group).lower()
    for _, step in _every_step(model):
        if step["kind"] != "intermission":
            continue
        if step["from"] == ALL:
            if (not model["types"] or itype in model["types"]) and sm.group_allowed(model, itype, group):
                return True
            continue
        for source in step["from"]:
            source = source.lower()
            if source == f"{itype}/{group}" or (source == itype and sm.group_allowed(model, itype, group)):
                return True
    return False
