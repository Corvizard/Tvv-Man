"""
filler.py — a holding card, with an optional countdown
======================================================

A filler is made by FFmpeg on the spot: a line or two of text over a
colour, a picture or a looping video, for a set number of seconds. It has
no file of its own, no entry in the library and no played mark.

A channel's fillers are written in shows.yaml (see schedule_model.py):

    filler:
      - name: Stand by
        message: "Back in {countdown}"
        background: black            # a colour, or an image or video file in the channel's folder
        audio: none                  # or a sound (or video) file in the channel's folder, looped

`message` is one piece of text in the middle of the picture. For more
control a filler has `texts` instead: any number of text boxes, each with
its own place, size, colour, font and alignment (see text_filters).

      - name: Up next
        background: standby.mp4
        texts:
          - {text: "UP NEXT", x: 50, y: 30, size: 6, color: "#ffd24a"}
          - {text: "{next}", x: 50, y: 48, size: 12, font: "MyFont.ttf"}
          - {text: "in {countdown}", x: 92, y: 90, size: 5, align: right, outline: false}

IN THE MESSAGE
  {countdown}   time left, counting down (01:05, or 1:02:03 from an hour up)
  {time}        the clock time the filler ends, 24-hour (21:00)
  {time12}      the same, 12-hour (9:00 PM)
  {next}        the name of the show that follows ("The next programme"
                when what follows isn't a show)
A message without {countdown} is simply a card that stays up.

HOW THE COUNTDOWN WORKS
  FFmpeg's drawtext works the text out again for every frame, and can do
  sums with the frame's own timestamp `t`. So "time left" is (length - t):
  no clock is involved, and it is right however far ahead of air the
  filler is encoded.

WHY THE TEXT AND FONT ARE GIVEN AS BARE FILE NAMES
  Anything written inside an FFmpeg filter has to survive two layers of
  special characters, and a Windows path (C:\\...) or an apostrophe breaks
  them. So the message is written to a text file, the font is copied next
  to it, FFmpeg is started IN that folder, and the filter names both
  without any path at all. The font is one shipped with TVV Man, so a
  filler looks the same on every system. (On Windows, drawtext without a
  named font file crashes FFmpeg outright.)

This module only builds commands; the encoder settings are added by
ffmpeg_controller.py for air, and the console uses still_command() to show
what a filler will look like.
"""

import re
import shutil
import time
import zlib
from pathlib import Path

FONT = Path(__file__).resolve().parent / "DejaVuSans-Bold.ttf"
DEFAULT_SIZE = (1280, 720)          # when the channel keeps each file's own size
FRAME_RATE = 24                     # for a colour or a picture; a video keeps its own
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
VIDEO_TYPES = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts")
AUDIO_TYPES = (".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav")
FONT_TYPES = (".ttf", ".otf")
SHORTEST = 5                        # seconds; under this a filler isn't worth showing

# A text box as it is when nothing else is said: centred, white, outlined.
DEFAULT_TEXT = {"text": "", "x": 50, "y": 50, "size": 8.3, "color": "#ffffff", "font": "", "align": "center", "outline": True}
LINE_SPACING = 1.25                  # line to line, in letter heights

PLACEHOLDERS = ("countdown", "time", "time12", "next")
NEXT_UNKNOWN = "The next programme"     # what {next} says when a show isn't what follows



def drawtext_text(message: str, seconds: float, ends_at: float = None, following: str = "") -> str:
    """
    The message as drawtext wants it in its text file. In that file a
    backslash and a percent sign are the only special characters.
    `ends_at` is the wall-clock time the filler ends (default: now + seconds).
    """
    left = f"max(0,{seconds:.3f}-t)"
    if seconds >= 3600:
        countdown = (f"%{{eif:trunc({left}/3600):d}}:%{{eif:mod(trunc({left}/60),60):d:2}}"
                     f":%{{eif:mod({left},60):d:2}}")
    else:
        countdown = f"%{{eif:trunc({left}/60):d:2}}:%{{eif:mod({left},60):d:2}}"
    end = time.localtime(ends_at if ends_at is not None else time.time() + seconds)
    hour12 = end.tm_hour % 12 or 12
    literal = lambda words: str(words).replace("\\", "\\\\").replace("%", "\\%")
    values = {"countdown": countdown, "next": literal(following or NEXT_UNKNOWN),
              "time": f"{end.tm_hour:02}:{end.tm_min:02}",
              "time12": f"{hour12}:{end.tm_min:02} {'AM' if end.tm_hour < 12 else 'PM'}"}
    text = str(message).replace("\\", "\\\\").replace("%", "\\%")
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)


def _file_in(folder: Path, value: str):
    """A file named in a filler, if it exists INSIDE the channel's folder; else None."""
    if not value:
        return None
    folder = Path(folder).resolve()
    try:
        path = (folder / value).resolve()
    except (OSError, ValueError):
        return None
    return path if path.is_file() and folder in path.parents else None


def files_in(folder: Path) -> dict:
    """What in a channel's folder could be a filler's background or sound."""
    names = sorted(f.name for f in Path(folder).iterdir() if f.is_file())
    return {"backgrounds": [n for n in names if n.lower().endswith(IMAGE_TYPES + VIDEO_TYPES)],
            "audio": [n for n in names if n.lower().endswith(AUDIO_TYPES + VIDEO_TYPES)],
            "images": [n for n in names if n.lower().endswith(IMAGE_TYPES)],
            "videos": [n for n in names if n.lower().endswith(VIDEO_TYPES)],
            "fonts": [n for n in names if n.lower().endswith(FONT_TYPES)]}


def background_of(filler: dict, folder: Path) -> tuple:
    """
    What a filler's background is: ("colour", name), ("image", path) or
    ("video", path). A file that isn't there, or a colour FFmpeg wouldn't
    know, falls back to black — a filler must always be able to play.
    """
    value = str(filler.get("background") or "black").strip()
    path = _file_in(folder, value)
    if path:
        return ("image" if path.suffix.lower() in IMAGE_TYPES else "video"), path
    if re.fullmatch(r"[A-Za-z]+|#[0-9A-Fa-f]{6}", value):
        return "colour", value
    return "colour", "black"


def audio_of(filler: dict, folder: Path):
    """The sound file to loop under a filler, or None for silence."""
    value = str(filler.get("audio") or "none").strip()
    return None if value.lower() == "none" else _file_in(folder, value)


def problems(filler: dict, folder: Path) -> list:
    """Things about a filler worth telling its owner, in plain words."""
    found = []
    background = str(filler.get("background") or "black").strip()
    if background_of(filler, folder) == ("colour", "black") and background.lower() != "black":
        found.append(f"background '{background}' is not a file in the channel's folder or a colour — black will be used")
    audio = str(filler.get("audio") or "none").strip()
    if audio.lower() != "none" and audio_of(filler, folder) is None:
        found.append(f"audio '{audio}' is not a file in the channel's folder — it will be silent")
    for box in filler.get("texts") or []:
        font = str(box.get("font") or "").strip()
        if font and font_of(box, folder) == FONT:
            found.append(f"font '{font}' is not a font file (.ttf, .otf) in the channel's folder — the built-in font will be used")
    unknown = [name for name in re.findall(r"\{(\w+)\}", str(filler.get("message") or "")) if name not in PLACEHOLDERS]
    if unknown:
        found.append(f"{{{unknown[0]}}} is not something a message can show (use {{countdown}}, {{time}}, {{time12}} or {{next}})")
    return found


def font_of(box: dict, folder: Path) -> Path:
    """The font file a text box uses: one in the channel's folder, or the built-in one."""
    path = _file_in(folder, str(box.get("font") or "").strip())
    return path if path and path.suffix.lower() in FONT_TYPES else FONT


def text_filters(filler: dict, folder: Path, size: tuple, work_dir: Path, text_prefix: str, font_prefix: str,
                 seconds: float, ends_at: float = None, following: str = "") -> list:
    """
    The drawtext filters for a filler's text boxes, with their text files
    and fonts put in work_dir (where FFmpeg will be started) under bare
    names beginning text_prefix / font_prefix. Use a new text_prefix per
    filler: Windows won't replace a file that an FFmpeg still has open.

    A box's x and y say where its MIDDLE is (for left- or right-aligned
    text, where that edge is), as a percentage of the picture; its size is
    the letter height as a percentage of the picture's height. Each line is
    drawn by a filter of its own, placed from the baseline, so lines keep
    still when the countdown's digits change.
    """
    work_dir, (w, h) = Path(work_dir), size
    filters = []
    for number, box in enumerate(filler.get("texts") or []):
        font = font_of(box, folder)
        font_name = f"{font_prefix}_{zlib.crc32(str(font).encode('utf-8')):08x}{font.suffix.lower()}"
        if not (work_dir / font_name).exists():
            shutil.copyfile(font, work_dir / font_name)
        letter = max(8, round(h * float(box.get("size") or DEFAULT_TEXT["size"]) / 100))
        spacing = letter * LINE_SPACING
        x, y = w * float(box.get("x", 50)) / 100, h * float(box.get("y", 50)) / 100
        colour = str(box.get("color") or "#ffffff")
        colour = "0x" + colour[1:] if re.fullmatch(r"#[0-9A-Fa-f]{6}", colour) else "white"
        align = box.get("align") or "center"
        across = {"left": f"{x:.1f}", "right": f"{x:.1f}-text_w"}.get(align, f"{x:.1f}-text_w/2")
        lines = str(box.get("text") or "").split("\n")
        for row, line in enumerate(lines):
            if not line.strip():
                continue
            text_name = f"{text_prefix}_{number}_{row}.txt"
            (work_dir / text_name).write_text(drawtext_text(line, seconds, ends_at, following), encoding="utf-8")
            # Where this line's baseline goes: the block of lines is centred
            # on y, and a baseline sits about a third of a letter below the
            # middle of its line.
            baseline = y + (row - (len(lines) - 1) / 2) * spacing + letter * 0.35
            outline = f":borderw={max(2, round(letter / 18))}:bordercolor=black@0.7" if box.get("outline", True) else ""
            filters.append(f"drawtext=fontfile={font_name}:textfile={text_name}:fontsize={letter}:fontcolor={colour}"
                           f"{outline}:x={across}:y={baseline:.1f}-max_glyph_a")
    return filters


def inputs(filler: dict, folder: Path, size: tuple, pace: list = ()) -> tuple:
    """
    FFmpeg's input arguments for a filler: the picture first (input 0), the
    sound second (input 1). `pace` is put before each, so both are read at
    the speed the caller wants. Returns (arguments, is the background a video).
    """
    kind, value = background_of(filler, folder)
    pace = list(pace)
    if kind == "colour":
        video = ["-f", "lavfi", "-i", f"color=c={value}:s={size[0]}x{size[1]}:r={FRAME_RATE}"]
    elif kind == "image":
        video = ["-loop", "1", "-framerate", str(FRAME_RATE), "-i", str(value)]
    else:
        video = ["-stream_loop", "-1", "-i", str(value)]
    sound = audio_of(filler, folder)
    audio = ["-stream_loop", "-1", "-i", str(sound)] if sound else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    return pace + video + pace + audio, kind == "video"


def picture_filters(size: tuple, texts: list) -> list:
    """Fit the background to the frame, then draw the text boxes (from text_filters) on it."""
    w, h = size
    return ([f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2", f"pad={w}:{h}:-1:-1", "setsar=1"]
            + list(texts) + ["format=yuv420p"])


def still_command(filler: dict, folder: Path, work_dir: Path, out_name: str, size: tuple = DEFAULT_SIZE,
                  remaining: float = 65) -> list:
    """
    The command that draws ONE frame of a filler, as it would look with
    `remaining` seconds to go, into work_dir/out_name (a .png or .jpg).
    Run it with cwd=work_dir. It uses the same text and filters as the
    broadcast, so the picture is what goes to air.
    """
    texts = text_filters(filler, folder, size, work_dir, Path(out_name).stem, "font", remaining, following="Show Name")
    args, _ = inputs(filler, folder, size)
    return (["ffmpeg", "-hide_banner", "-v", "error", "-y"] + args
            + ["-map", "0:v:0", "-vf", ",".join(picture_filters(size, texts)), "-frames:v", "1", out_name])
