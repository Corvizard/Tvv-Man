# TVV Man — text configuration

Every setting in TVV Man is a text file. The console edits them for you; this page is the
reference for editing them by hand, or for reading what the console wrote.

Where each file lives is in [DOCUMENTATION.md §13](DOCUMENTATION.md#13-files-and-folders):
the data folder holds the application's files, and each channel folder holds that channel's
schedule, settings and page.

| File | Scope | When a change applies |
|---|---|---|
| `shows.yaml` | one channel | while the channel runs, at the next pick; an invalid file keeps the previous schedule and is reported in the log |
| `<channel>/.env` | one channel | next time that channel starts |
| `settings.json` | the application | most settings at once; ports and addresses next time TVV Man starts |
| `page.json` | one channel's viewer page | next time the page loads |
| `viewer.html`, `<channel>/page.html` | page layouts | next time the page loads |
| `users.json` | accounts | through the app only — see below |
| `.env` in the data folder | the tunnel token | next time the tunnel starts |

The schedule form and the text editor write the same `shows.yaml`, and both check it before
saving. Saving from the form rewrites the file in a standard shape and keeps the previous
one as `shows.yaml.bak`; comments you wrote by hand are not kept. The rules themselves are
defined once, in `engine/schedule_model.py`, and explained in
[DOCUMENTATION.md §5](DOCUMENTATION.md#5-the-schedule).

---

## `shows.yaml` — the schedule

One per channel, in the channel's folder.

### Top level

| Key | What it holds |
|---|---|
| `shows` | the shows on this channel, with each one's settings |
| `intermissions` | the intermission types this channel uses |
| `schedule` | the **generic** running order: a list of steps |
| `timed` | optional timed schedules that take over at set times |
| `filler` | optional holding cards the channel can make |
| `fit` | optional limit on clips in a row while filling to a time |
| `fallback` | only used when `schedule` is missing or empty |

### Shows

```yaml
shows:
  Show_One:
    playback_mode: sequential       # sequential | random
    reset_episodes_after: all       # all | never | a number | "each N"
    audio_track: 0
    subtitle_track: -1              # -1 = none
  Show_Two:
    playback_mode: random
    reset_episodes_after: 10
```

| Setting | Default | Meaning |
|---|---|---|
| `playback_mode` | `sequential` | `sequential` plays episodes in file-name order; `random` picks among those not yet played |
| `reset_episodes_after` | `all` | when played episodes may return: `all` (all at once after every one played), `never`, a number (all at once after N), or `"each N"` (each episode waits until N others have played) |
| `audio_track` | `0` | which sound track to use |
| `subtitle_track` | `-1` | which subtitle track to draw; `-1` is none |
| `audio_pick`, `subtitle_pick` | — | written by the form when a track is chosen from its named list: `{language: eng, title: "English 5.1"}`. The broadcaster finds the track by those in every episode |
| `reset_show_after` | — | older rotation rule for steps that choose shows without stating one; still read, prefer putting `rotation` on the step |

Episode order is the order of the filenames, read as numbers (`Episode 9` before
`Episode 10`). A show is active because it is listed here; the media folder may contain
more.

### Intermissions

The types this channel uses. A type is a folder under `intermissions/`; its groups are the
folders inside it (`short/bumpers`).

```yaml
intermissions:
  short: {}
  long:
    reset_episodes_after: never
    groups:
      "*": {reset_episodes_after: 3}
      specials: {reset_episodes_after: never}
```

| Setting | Default | Meaning |
|---|---|---|
| `reset_episodes_after` | `all` | the repeat rule for clips in this type's groups |
| `groups` | — | per-group settings; `"*"` sets the default for every group, a named group overrides it |
| `reset_group_after` | — | older rotation rule for choosing groups; still read |

A type whose `groups` lists names but has no `"*"` entry uses only those groups (an older
form, still accepted).

### The running order

```yaml
schedule:
  - show: Show_One
  - show: [Show_One, Show_Two]
  - show: random                       # or: all
  - intermission: short                # a type: picks one of its groups
  - intermission: short/bumpers        # one group
  - intermission: [short, long/specials]
  - filler: 60                         # seconds, 5 to 21600
```

A step either **names one thing** or **chooses between several**. The short forms above
cover most schedules; the long form states the rule:

```yaml
schedule:
  - show:
      from: [Show_One, Show_Two, Show_Three]   # or: all
      rotation: 2                              # round | free | a number
      overrides: {Show_Three: free}            # exceptions
  - intermission:
      from: [short, long/specials]
      rotation: free
  - show: {from: Show_One, file: "Show One - 1x05.mkv"}
  - intermission: {from: short/bumpers, file: "ident.mkv"}
```

| Step key | Values | Meaning |
|---|---|---|
| `from` | a name, a list, `all`/`random` | what the step may play. With `from` left out, the step chooses among every show/type the channel uses |
| `rotation` | `round`, `free`, a number | how soon a choice may return: `round` (every candidate once before any repeat; the default), `free` (any time), `N` (N other picks from this step before it returns; `1` = never twice in a row) |
| `overrides` | `{name: rule}` | a different rule for one candidate: a show name, or a group written `type/group` |
| `file` | a video's file name | play this one file every time the step comes up. It needs exactly one show, or one intermission group written `type/group`, and cannot be combined with `rotation` or `overrides` |

Steps that choose from the same set share one rotation, so a show that just played in one
doesn't come up in the next. `round` and the numbers are explained with examples in
[DOCUMENTATION.md §5](DOCUMENTATION.md#how-a-step-chooses).

### Fillers

A filler is a card the channel draws itself. The list is optional; without it the channel
has one default "Back in {countdown}" card.

```yaml
filler:
  - name: Stand by
    message: "Back in {countdown}"
    background: black
  - name: Up next
    background: standby.mp4        # an image or video in the channel's folder
    audio: standby.mp4             # a sound or video in the channel's folder; "none" = silent
    texts:
      - {text: "UP NEXT", y: 30, size: 6, color: "#ffd24a"}
      - {text: "{next}", y: 48, size: 12, font: "MyFont.ttf"}
      - {text: "in {countdown}", x: 95, y: 88, size: 5, align: right, outline: false}
```

| Filler key | Default | Meaning |
|---|---|---|
| `name` | `Filler 1`… | how the form lists it; must be unique |
| `message` | `Back in {countdown}` | one line in the middle. Use it **or** `texts`, not both |
| `texts` | — | a list of text boxes (below) |
| `background` | `black` | a colour name, `#rrggbb`, or an image/video file in the channel's folder. A video loops |
| `audio` | `none` | a sound or video file in the channel's folder, looped; `none` for silence |

A text box:

| Key | Default | Meaning |
|---|---|---|
| `text` | empty | the words; may use `{countdown}`, `{time}`, `{time12}`, `{next}` |
| `x`, `y` | `50` | where the middle of the box is, as a percentage of the picture |
| `size` | `8.3` | letter height, as a percentage of the picture's height |
| `color` | `#ffffff` | text colour |
| `font` | built-in | a `.ttf` or `.otf` file in the channel's folder |
| `align` | `center` | `left`, `center` or `right` |
| `outline` | `true` | a dark outline for legibility |

Fillers need the HLS output mode.

### Timed schedules

Optional. Each has a name, a `when`, and a `schedule` built from the same steps.

```yaml
timed:
  - name: Night
    when: {start: "21:00", end: "09:00"}          # every day, across midnight
    at_start: fit                                  # fluid (default) | fit | filler
    schedule:
      - show: [Show_Three, Show_Four]
      - intermission: late
  - name: Friday movie
    when: {days: [fri], start: "10:00", every: 2, since: 2026-10-09}   # no end: plays once
    schedule:
      - show: {from: [Movie_A, Movie_B, Movie_C]}
  - name: Launch night
    when: {date: 2026-10-31, start: "20:00", end: "23:00"}
    at_end: filler
    schedule:
      - show: Show_One
```

| Key | Meaning |
|---|---|
| `name` | unique; shown in the tabs and the dry run |
| `when.start` | clock time, quoted; `21:00` |
| `when.end` | optional; leave it out for a one-off that plays its steps once |
| `when.days` | days of the week, e.g. `[mon, wed, fri]`; leave out for every day |
| `when.date` | one date, `2026-10-31`; cannot be combined with `days` |
| `when.every` | every N weeks (with `days`); `2` = every other week |
| `when.since` | any date in an "on" week; weeks are counted from its Monday |
| `at_start` | how the change begins: `fluid` (when the current item ends), `fit` (only what fits before the time), `filler` (a filler from the moment the next item would run past) |
| `at_end` | the same three, for the end of a window; ignored without `end` |
| `schedule` | the steps to play; at least one |

Which timed schedule wins, what happens at a one-off, and how the dry run reads it are in
[DOCUMENTATION.md §5](DOCUMENTATION.md#timed-schedules-optional). The clock is the
computer's own.

### `fit` and `fallback`

```yaml
fit:
  clips_in_a_row: 3        # while playing only what fits, at most this many clips in a row
fallback:                  # only when `schedule` is missing or empty
  shows_before_intermission: 2
  intermission_type: short
```

`fit` is optional; without it there is no limit. `fallback` builds a simple loop; most
channels have a real `schedule` and never use it.

---

## The channel's `.env` — channel settings

In each channel folder. Written by **Channel settings** and the **Settings** tab; the
console restarts the channel for you if you ask it to. Do not set `DB_PATH`,
`HLS_OUTPUT_DIR`, `TVV_LOG_PATH` or `MEDIA_ROOT`: the supervisor supplies them from the
channel's folder and `MEDIA_PATH`.

| Key | Default | Meaning |
|---|---|---|
| `CHANNEL_NAME` | — | the channel's identity; written when the channel is made |
| `MEDIA_PATH` | — | the folder holding the show folders |
| `INTERMISSION_DIR` | auto | the intermissions folder's name; detected by any capitalization |
| `OUTPUT_MODE` | from URLs | `hls` (the built-in viewer), `rtmp` (push to `RTMP_URL`) or `srt` (push to `SRT_URL`). Unset: RTMP if `RTMP_URL` is set, SRT if `SRT_URL` is, otherwise HLS |
| `RTMP_URL`, `SRT_URL` | empty | the destination, including the stream key |
| `AUTOSTART` | `no` | `yes` starts this channel whenever TVV Man starts (read by the console) |
| `READ_ALL_LENGTHS` | `no` | `yes` measures the whole media folder ahead of time, not just what a timed schedule needs |
| `GAP_BETWEEN_FILES` | `0` | seconds of black and silence before every show and intermission |
| `OUTPUT_RESOLUTION` | empty | fit every file to this frame, e.g. `1280x720`; empty passes each file's own size |
| `VIDEO_ENCODER` | `libx264` | `libx264` (CPU), `h264_qsv` (Intel), `h264_vaapi` (Linux GPU) |
| `VIDEO_PRESET` | `veryfast` | `ultrafast` … `veryslow`; slower = better quality per bit |
| `VIDEO_CRF` | `23` | HLS quality with `libx264`; lower is better and larger |
| `HLS_MAX_BITRATE` | empty | ceiling on video data per viewer in HLS, e.g. `4000k`; empty = none |
| `VIDEO_BITRATE` | `3000k` | target bitrate for RTMP and the hardware encoders |
| `VIDEO_MAXRATE`, `VIDEO_BUFSIZE` | from bitrate | RTMP rate control; rarely changed |
| `AUDIO_BITRATE` | `128k` | sound bitrate |
| `VAAPI_DEVICE` | `/dev/dri/renderD128` | GPU device for `h264_vaapi` |
| `WATERMARK` | empty | an image in the channel's folder, drawn in a corner |
| `WATERMARK_POSITION` | `top-right` | `top-left`, `top-right`, `bottom-left`, `bottom-right` |
| `WATERMARK_SIZE` | `12` | width as a percentage of the picture (needs `OUTPUT_RESOLUTION`) |
| `WATERMARK_OPACITY` | `0.7` | `1` solid … `0` invisible |
| `WATERMARK_START`, `WATERMARK_END_BEFORE` | `0`, `0` | seconds into each file before it appears / before the end that it leaves |
| `WATERMARK_FADE` | `0` | seconds to fade in and out |
| `WATERMARK_ON` | `shows` | `shows` or `all` (intermissions too; fillers never) |
| `DELAY_AFTER_EPISODE`, `DELAY_AFTER_INTERMISSION` | `0.5` | seconds the broadcaster waits between files (not part of the picture) |
| `HLS_SEGMENT_DURATION`, `HLS_PLAYLIST_SIZE`, `HLS_ENCODE_AHEAD` | `1`, `30`, `30` | HLS tuning; change only for a reason |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

Changes to this file take effect when the channel next starts. The values shown in the
channel's Settings form are the safe range for each.

---

## `settings.json` — application settings

In the data folder. Edited by **Settings** in the console; the form writes this file.

| Key | Default | Meaning |
|---|---|---|
| `console_port` | `9090` | the console's port, this machine only |
| `viewer_port` | `8080` | the viewer pages and streams; the port to share or tunnel |
| `viewer_host` | `127.0.0.1` | `127.0.0.1` (this computer) or `0.0.0.0` (other devices on the network) |
| `public_url` | empty | the address viewers use from outside, e.g. `https://tv.example.com`; only used to build links |
| `web_console` | `false` | allow signing in to the console from a browser |
| `tunnel_autostart` | `false` | start the Cloudflare tunnel whenever TVV Man starts |
| `media_roots` | `[]` | folders a limited account may choose media from; full paths |
| `channels_dir` | empty | where the channel folders live; empty = the data folder |
| `upload_watermark_mb`, `upload_picture_mb`, `upload_video_mb`, `upload_sound_mb`, `upload_font_mb` | `50`, `50`, `2048`, `200`, `20` | largest upload of each kind, per file |
| `upload_max_files` | `100` | how many uploaded files a channel folder may hold |

Ports must be 1024–65535 and different from each other. Port and address changes apply at
the next start; changing `channels_dir` while channels run is refused. `CONSOLE_PORT`,
`VIEWER_PORT`, `VIEWER_HOST` and `PUBLIC_URL` in the environment override this file for one
run. A missing or unreadable file means the defaults.

### Environment variables

Set before starting TVV Man, for one run (or in a service file). None is needed day to day.

| Variable | Meaning |
|---|---|
| `TVVMAN_HOME` | the data folder: settings, accounts, logs and, by default, channels |
| `CHANNELS_DIR` | where the channel folders live, overriding `channels_dir` (relative paths start at the data folder) |
| `CONSOLE_PORT`, `VIEWER_PORT`, `VIEWER_HOST`, `PUBLIC_URL` | override the settings above |
| `CONSOLE_HOST` | the console's address; `127.0.0.1` unless set. `0.0.0.0` opens it to the network for a machine with no screen; other devices must sign in ([QUICKSTART.md §6](QUICKSTART.md#6-headless-a-machine-with-no-screen)) |
| `TVVMAN_BROWSER` | the browser that shows TVV Man's window, as a full path, when the one found isn't the one you want |
| `TVVMAN_BROWSER_ARGS` | extra options for that browser, separated by spaces |
| `VIEWER_THREADS` | how many requests the viewer port serves at once; `32`. Raise it if the log reports a queue |

---

## `page.json` — a channel's viewer page

In the channel folder. Written by the **Page** panel; viewers see changes when they next
load the page.

| Key | Meaning |
|---|---|
| `title` | the big title; empty = the channel's name |
| `tagline` | one line under the title |
| `description` | a paragraph under that |
| `banner` | an image file in the channel's folder |
| `accent` | the page's colour, `#rrggbb` |
| `links` | buttons: a list of `{label: "Text", url: "https://…"}`; the URL must start with `http://`, `https://` or `/` |

The layout is in `viewer.html` (shared) or the channel's own `page.html`; the data
attributes that fill it are in [DOCUMENTATION.md §8](DOCUMENTATION.md#8-viewer-pages). A
channel with its own `page.html` does not receive later changes to the master.

---

## Accounts and secrets

- `users.json` in the data folder holds accounts and password **hashes**. It is written by
  the app (Settings → Accounts, or a signed-in administrator). Do not edit it by hand; a
  malformed file can lock everyone out.
- `.console-secret`, `.app-token` and `.window-ticket` in the data folder are machine files made by the app;
  they are not settings and need not be copied.
- `.env` in the **data folder** is different from a channel's `.env`: it holds
  `CLOUDFLARE_TUNNEL_TOKEN` for the tunnel. It is a secret; never publish or share it.

---

## When a file is wrong

- **`shows.yaml`:** the form and the text editor refuse to save a file they can't read, and
  say why. A file edited outside the app is checked when the channel reloads it; if it is
  invalid, the channel keeps the schedule it had and logs the error. The previous version
  saved by the form is `shows.yaml.bak`.
- **`settings.json`:** an unreadable file is treated as absent (defaults). The Settings form
  checks ranges before saving.
- **A channel that won't start** says why in its **Logs** tab; the usual causes are a media
  folder that is not mounted and a missing `MEDIA_PATH`.
- **A filler with a missing background** falls back to black rather than failing; the form
  warns about it when you save.

Backing up and moving these files is covered in
[DOCUMENTATION.md §14](DOCUMENTATION.md#14-backing-up-moving-and-upgrading).
