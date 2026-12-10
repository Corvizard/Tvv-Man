# TVV Man — Documentation

TVV Man is a self-hosted TV station. It turns a folder of video files into channels that broadcast continuously, each with its own schedule of shows and intermissions and its own web page to watch on.

New here? Start with [QUICKSTART.md](QUICKSTART.md). Every setting that can be edited as
text — schedules, a channel's settings, the application's settings and a viewer page — is
in [CONFIGURATION.md](CONFIGURATION.md).

## Contents

1. [How it works](#1-how-it-works)
2. [Installing and starting](#2-installing-and-starting)
3. [Media folder](#3-media-folder)
4. [Channels](#4-channels)
5. [The schedule](#5-the-schedule)
6. [Play history](#6-play-history)
7. [Channel settings](#7-channel-settings)
8. [Viewer pages](#8-viewer-pages)
9. [Application settings](#9-application-settings)
10. [Watching away from home (optional)](#10-watching-away-from-home-optional)
11. [Hardware encoding (optional)](#11-hardware-encoding-optional)
12. [Other outputs: RTMP and SRT (optional)](#12-other-outputs-rtmp-and-srt-optional)
13. [Files and folders](#13-files-and-folders)
14. [Backing up, moving and upgrading](#14-backing-up-moving-and-upgrading)
15. [Troubleshooting](#15-troubleshooting)
16. [How it works inside](#16-how-it-works-inside)

---

## 1. How it works

```
Your media folder
      │
      ▼
 A channel ── its schedule decides what plays next
      │
      ▼
 FFmpeg ── converts each file to one uniform stream
      │
      ▼
 TVV Man's built-in web server
      │
      ├──► the channel's viewer page (any browser, on this computer or others)
      └──► the stream address (for OBS, VLC and similar)
```

Everything is one application. It runs the channels, serves the pages people watch on, and is also where you set everything up. The only other program involved is FFmpeg, which TVV Man starts and stops for you.

A **channel** is a schedule plus its settings. You can run several at once; each has its own shows, its own running order and its own memory of what it has played.

All viewers of a channel see the same moment, like broadcast TV. There is no seek bar.

---

## 2. Installing and starting

### Requirements

| | |
|---|---|
| **Python** | 3.10 or newer, only when running from source. The downloads contain it. |
| **FFmpeg** | On the system PATH (both `ffmpeg` and `ffprobe`). 6.1 or newer is recommended: older versions work, with a short hold at each file change. The Windows download includes it. |
| **A Chrome-family browser** (optional) | Chrome, Chromium, Brave or Edge, used for TVV Man's own window |
| **Tray icon on Linux** (optional) | The desktop's Python bindings (`python-gobject`) and an AppIndicator library, which most desktop installs already have |

TVV Man runs on Linux and on Windows. Ready-made downloads for both are attached to each
[release](https://github.com/Corvizard/Tvv-Man/releases/latest).

### Install: the single-file version (Linux)

Download `TVV_Man-x86_64.AppImage`; there is nothing to install. Mark it executable and run it:

```bash
chmod +x TVV_Man-x86_64.AppImage
./TVV_Man-x86_64.AppImage
```

It contains Python and everything TVV Man needs except FFmpeg and the optional browser from the table above. Your channels and settings are kept in a folder named `TVV Man` in your home folder, created the first time it starts. Options such as `--no-window` and `--install-shortcut` work the same way: `./TVV_Man-x86_64.AppImage --install-shortcut`.

Starting it at login, running it on a machine without a screen, backups and updating are covered in [packaging/DEPLOY-LINUX.md](packaging/DEPLOY-LINUX.md).

A ready AppImage is attached to each release. It is built on Ubuntu 22.04, so it runs on that system's glibc (2.35) and newer. An AppImage built on a newer system may not start on an older one: build your own on the oldest Linux you want to support.

### Install: Windows

Download `TVV_Man-windows.zip` and unzip it somewhere permanent, such as `C:\`. It holds one
folder, `TVV Man`, with **TVV Man.exe** inside: double-click it to start. Python and FFmpeg
are included, and Edge, which Windows always has, provides the window. Your channels and
settings are kept in a folder named `TVV Man` in your user folder (`%USERPROFILE%\TVV Man`),
not in the program folder, so replacing the program folder is the whole update.

The program isn't signed. The first time, Windows may say "Windows protected your PC": press
**More info**, then **Run anyway**. On Windows 11, Smart App Control can block it outright;
[packaging/DEPLOY-WINDOWS.md](packaging/DEPLOY-WINDOWS.md) explains that, and how to make a
Windows PC run channels unattended.

### Install: from source

In the TVV Man folder:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

If the tray icon doesn't appear on Linux, create the environment with `python -m venv --system-site-packages .venv` instead, so it can see the desktop's Python bindings.

### Start

```bash
.venv/bin/python tvvman.py
```

| | |
|---|---|
| **First launch** | TVV Man asks one question: where to keep your channels. Each channel is a small folder holding its schedule, settings and play history; your videos stay where they are. The suggested folder is fine for most people. |
| **The window** | TVV Man opens in its own window. It is the whole application. |
| **The tray icon** | A small TV in the system tray, with **Open TVV-Man**, a line showing what is broadcasting, and **Quit TVV-Man**. |
| **Closing the window** | Does not stop anything. Channels keep broadcasting and TVV Man stays in the tray. |
| **Quit** | From the tray or the button in the window: stops every channel and exits. |
| **Starting it twice** | Opens another window onto the copy already running. |

Options:

| Command | What it does |
|---|---|
| `tvvman.py --install-shortcut` | Adds TVV Man to the application menu (Linux) |
| `tvvman.py --no-window` | Runs without a window, for a machine with no screen. Open `http://localhost:9090` from a browser instead. |
| `console.py` | Runs just the console, to use in an ordinary browser tab at `http://localhost:9090` |

Without a tray icon, TVV Man exits when you close the window and nothing is broadcasting. If channels are live it keeps running; start it again to get the window back.

---

## 3. Media folder

One folder holds all your media. TVV Man only reads from it.

### Shows

Each show is a folder of video files. The folder's name is the show's name.

```
Media/
├── Show_One/
│   ├── S01E01.mkv
│   ├── S01E02.mkv
│   └── ...
└── Show_Two/
    ├── 01 - First.mp4
    └── 02 - Second.mp4
```

- **Episodes go directly inside the show's folder.** Files in sub-folders (such as `Show_One/Season 1/`) are not found.
- **Order is by file name, with numbers read as numbers**, so `2x01` comes before `10x01` and `Episode 9` before `Episode 10`.
- **File types:** `.mp4`, `.mkv`, `.avi`, `.mov`, `.m4v`, `.webm`.
- **Shortcuts count as files.** A show or intermission folder can hold a shortcut to a video kept somewhere else, so one file can be in several places without being copied. A symbolic link works, and so does a Windows shortcut (right-click → Create shortcut; a `.lnk` file), which is the only kind a FAT or exFAT drive can hold. A shortcut is listed under the name of the video it points to, and is an entry of its own: the same video reached through two folders has two separate "played" marks. A shortcut whose video has gone is ignored. A shortcut to a *folder* is not followed.

### Intermissions (optional)

Short clips played between shows: bumpers, music videos, anything. They live in a folder named `intermissions` (any capitalisation) with two levels inside it, **type** then **group**:

```
Media/
└── intermissions/
    ├── short/                 ← a type
    │   ├── bumpers/           ← a group
    │   │   ├── clip1.mp4
    │   │   └── clip2.mp4
    │   └── promos/
    │       └── clip3.mp4
    └── long/
        └── specials/
            └── special.mp4
```

The schedule can ask for "any intermission", "one from type `short`" or "one from `short/bumpers`". Folders whose names start with a dot are ignored, for shows and intermissions alike, so that is a way to set something aside without moving it. Clips placed directly in a type folder, with no group folder, belong to a group named `_ungrouped`. Clips placed directly in `intermissions` are ignored.

### When the folder changes

Press **Rescan** on a running channel after adding or removing files. New files are added as unplayed; files that are gone are forgotten. If the channel comes to a file that is no longer there, it says so in its log, skips it and rescans by itself. A rescan that finds the folder empty or missing changes nothing, so a drive that drops out doesn't cost you your play history. If the whole folder moves (a new drive letter or mount point), change the channel's media folder in its Settings; play history is kept.

---

## 4. Channels

### Creating one

Press **New channel**, give it a name, **Browse** to your media folder, press **Find shows**, tick the shows for this channel and press **Create channel**. The schedule editor opens so you can adjust the running order straight away.

### The channel card

Each channel has a card. Click its name to expand it.

| Row | Buttons |
|---|---|
| **Channel** | **Start**, **Stop**, **Restart**, and **Preview** to watch it in the app |
| **On air** | **Skip** to the next item · **Rescan** the media folder · **Pause** and **Resume** the broadcast · **Restart File** to play the current episode from the beginning |
| **Set up** | **Settings** · **Schedule** · **Page** · **History**, each described below |

Below the buttons are the channel's **links**, each with a Copy button:

| Link | What it is |
|---|---|
| **This computer** | The channel's viewer page |
| **Your network** | The same page for other devices at home. Shown when viewer access is open to other devices ([Application settings](#9-application-settings)). |
| **Public** | Shown when a public address is set |
| **Stream (OBS/VLC)** | The raw stream address |

The tabs at the bottom show the channel's **Logs** and let you edit its schedule and settings files as text.

### What a channel does by itself

- **Remembers what it has played**, per episode, across restarts.
- **Remembers its place in the running order** across restarts.
- **Resumes an interrupted episode** from where it stopped if TVV Man or the machine went down mid-broadcast.
- **Carries on after an encoder failure.** If FFmpeg stops part-way through a file (hardware encoders such as Quick Sync sometimes do), the rest of the file is encoded again from where it got to, up to three times, with a short hold at most. Each failure is logged as `Encoder failed mid-file: ...`, and the episode's last line reads `Finished after N encoder failures`, so you can search the log for them.
- **Restarts itself** if its broadcaster crashes. After five crashes in five minutes it stops and shows as "crashed".
- **Stops itself** if five items in a row fail to play, rather than run through the schedule marking everything as played. The reason is in its log.

---

## 5. The schedule

The scheduler is the brain of the program, the FFmpeg pipeline is the engine. While it has slightly matured since the idea's initial conception, the identity of the program lies here. TVV-Man at its core is designed around this logic of cycles, and picking the next valid choice before resetting itself. This specifically avoids building a deterministic schedule or playlist, and allows the runtime to be as unpredictable for you, the conductor, as it would be for any viewer.

To this end, the next item is chosen about 30 seconds before the current one ends. An edit made in those last seconds takes effect one item later. As a result, content is also hot-swappable in a sense, meaning media can be updated without needing to reset the application. This design is intentional in nature, and time-based scheduling was added after to enhance this philosophy by allowing things like day vs night-time scheduling.

**While it is possible to use TVV-Man as a conventional deterministic scheduler, it is not designed for this, and you may find it unintuitive to do so.**

A schedule has three parts: the **running order**, the **shows** on the channel, and the **intermission types** it uses. Press **Schedule** on a channel to edit all three as a form, or use the **Schedule** tab to edit the same file as text. Changes apply without restarting the channel.

### Running order

A list of steps. The channel plays them top to bottom, then starts again from the top. Under every step, the form says in a sentence exactly what that step will do.

A step either **names one thing** or **chooses between several**:

| A step can be… | What it plays |
|---|---|
| A show, one chosen | That show's next episode. Always. |
| A show, several chosen | One of those shows |
| A show, nothing chosen | Any show on the channel |
| An intermission, a `type/group` chosen | A clip from that group. Always. |
| An intermission, a type chosen | A clip from one of that type's groups |
| An intermission, several chosen | A clip from one of those |
| An intermission, nothing chosen | A clip from any type the channel uses |

### How a step chooses

A step that chooses has a rule for how soon the same one may come up again:

| Rule | Meaning |
|---|---|
| **Each gets a turn before any repeats** | Everything the step can play comes up once per round, in a random order, and never the same one twice in a row. The default. |
| **Any of them, at any time** | A free choice every time. The same one can come up twice running. |
| **Not again until a number of others have played** | After something is picked, that many other picks from this step must happen before it can return. `1` means "never twice in a row". |

**Exceptions.** Any one show (or intermission group, or whole type) in a step can be given a different rule from the rest: "each gets a turn, except Show_Two, which can come up any time".

**The rule applies to what that step chooses from, and nothing else.** A step choosing between three shows rotates those three. What other steps play has no effect on it, and a step that names one show always plays it regardless.

**Steps that choose from the same set take turns together.** Three "any show" steps in one running order are a single rotation, so a show that just aired in one of them won't come up in the next. The form says so on each such step.

If a rule leaves nothing available (every candidate is still waiting out its number), the step takes the one that has waited longest. If a step has nothing it could play at all (its shows have run out and are set never to repeat), it is skipped.

### Try it: the dry run

**Try it**, under the running order, runs the schedule as it stands in the form, saved or not, and lists what it would play. **Why?** on any line shows every candidate for that pick and why each was or wasn't available. You can start from where the channel is now, or as a brand-new channel.

Nothing is broadcast, and the channel's history is not touched: the dry run works on a private copy.

### Shows

Tick a show to put it on the channel. Each has these settings:

| Setting | Choices | Meaning |
|---|---|---|
| **Episode order** | in order · shuffled | Play episodes in file-name order, or pick at random among those not yet played |
| **Repeat episodes** | once all have played · never · after a number, all at once · each on its own, after a number of others | **Defines when already-played episodes may come round again**. · **"Never" means the show stops coming up once all episodes are marked as played** (Not sure the use case for this but.. it's here for you if you need it!). · **"After a number, all at once"** means that once that many have played, every episode may play again together, so one that has just played is immediately a valid choice upon reset. · **"Each on its own"** gives every episode its own count: it may play again once that many *other* episodes of the show have played since it did, while the rest keep waiting out their own counts. *With 15 episodes and 7, the 7 played most recently are always held back*. |
| **Audio track** | 0, 1, 2… | Which sound track to use, for files with more than one |
| **Subtitles** | -1, 0, 1… | Which subtitle track to draw on the picture. -1 is none. |

In the form, both are lists that name each track ("1 — eng, English 5.1 (AC3, 5.1)"), read from the show's first episode. A track chosen from the list is remembered by its language and title as well as its number (`audio_pick` and `subtitle_pick` in the file), and the broadcaster finds it by those in each episode, because files of one show don't always keep their tracks in the same order. A change takes effect on the next episode of the show, or at once with **Restart File**. A subtitle track made of pictures rather than text (DVD and Blu-ray subtitles) is listed but can't be chosen, because it can't be drawn on the picture. If the episode can't be read, the two stay plain number boxes.

### Intermissions

Tick the types the channel uses. Those are what an "any intermission" step draws on. Which group plays, and how groups take turns, is set on each step, exactly as for shows.

Within a group, clips are picked at random among those not yet played. **Repeat clips** sets when a group's played clips may come round again, with the same three choices as for episodes. The rule set on a type covers all its groups; each group listed under it can be given its own instead. A step that names a single group has no choosing rule, but the group's Repeat clips rule still applies, and the line under the step says which.

### Fillers (optional)

A filler is a holding card the channel makes itself: text over a colour, a picture or a looping video, for a set time. Add a **Filler** step to the running order and give it a length in seconds; timed schedules also use fillers to wait for a start time. Fillers need the HLS output mode.

With nothing set up, the filler is "Back in 01:05" in the middle of a black screen, counting down, silent. To make your own, use **Make my own filler** in the Fillers section of the editor. Each filler is edited on a small copy of the screen:

- **Background.** Black, a colour, or a picture or video. A video loops.
- **Sound.** Silent, or a sound or video file, looped.
- **Texts.** Any number of pieces of text. **Add a text**, then drag it on the picture to where it belongs. For the one that is selected you set what it says, its size, colour, font, whether it lines up left, centred or right, and whether it has a dark outline. A text can have several lines.
- **Insert** puts a live value into a text: `{countdown}` is the time left, ticking down; `{time}` the clock time the filler ends (`{time12}` for the 9:00 PM style); `{next}` the name of the show that follows. Intermissions on the way to that show are looked past, and everything up to it is chosen at that moment and kept, so what the card says is what plays. A filler with no countdown is simply a card that stays up.
- **Check with FFmpeg** draws the exact frame that will go to air, with 1:05 left. The picture you drag things on is drawn by the browser and is a close guide; this is the last word.

**Files.** Backgrounds, sounds and fonts (`.ttf`, `.otf`) live in the channel's own folder. Each picker lists what is there and has an **Upload** button that takes a file from the computer you are using and puts it in that folder. The same goes for the page banner. How large an upload may be, by kind, and how many uploaded files a channel may hold, are set in the application's Settings under **Uploads**; a file over the limit is refused before it is sent. Files copied into the folder by hand are not checked. A watermark uploaded from a channel's Settings is different in one way: a channel has one, saved as `watermark` plus its type (`watermark.png`), and each upload replaces the last. It can be replaced while the channel is on air; the new one shows from the next file.

A channel can have several fillers. Each gets a turn before any repeats.

In `shows.yaml`, a filler with one piece of text in the middle is written with `message`; one with more is written with `texts`, where `x` and `y` say where the middle of the text is as a percentage of the picture, and `size` is the letter height as a percentage of the picture's height:

```yaml
filler:
  - name: Stand by
    message: "Back in {countdown}"
    background: black
  - name: Up next
    background: standby.mp4
    audio: standby.mp4
    texts:
      - {text: "UP NEXT", y: 30, size: 6, color: "#ffd24a"}
      - {text: "{next}", y: 48, size: 12, font: "MyFont.ttf"}
      - {text: "in {countdown}", x: 95, y: 88, size: 5, align: right, outline: false}

schedule:
  - show: random
  - filler: 60
```

### One particular file

A step that names exactly one show, or one intermission group, has a **Plays** choice: its next episode (or a clip) as usual, or **one particular file, every time**. A step set to a file plays that file whenever the step comes up. It stands outside the show's own running: the file isn't marked as played, and what the show plays next elsewhere is not changed. This works in the generic schedule and in timed ones, so "this film at 20:00 on the 31st" is a timed schedule with no end time and one such step.

In `shows.yaml`: `- show: {from: Show_One, file: "Show One - 1x05.mkv"}` or `- intermission: {from: short/bumpers, file: "ident.mkv"}`.

### Timed schedules (optional)

Everything above describes the **generic schedule**: what the channel plays whenever nothing else applies. A **timed schedule** is a running order of its own that takes over at set times. It is built from the same steps, with the same choosing rules, and keeps its own place in its running order from one time to the next. Timed schedules need the HLS output mode.

In the editor, **Add a timed schedule** adds a tab beside "Generic schedule". Each timed schedule has:

- **When.** Every day, on chosen days of the week, or on one date; and a start time. Day-based ones can be set to **every other week**: you give any date in a week when it should happen, and weeks (Monday to Sunday) are counted from there.
- **Until, or one-off.** With an end time it is a *window*: its steps repeat until then (the end may be past midnight). With no end time it is a *one-off*: its steps play through once at that time, and the channel then carries on with whatever schedule applies at that point.
- **Starts** and **Ends.** How exactly the change happens:

| Choice | What happens |
|---|---|
| once whatever is on air has finished | The default. Nothing is cut and nothing is filled: the change comes when the current item ends, so it is "from about" the time. |
| on the minute, play only what fits | Before the time, the schedule in force keeps picking, but only things short enough to finish. A step with nothing short enough is passed over and keeps its turn. When nothing fits, a filler runs to the time. |
| on the minute, a filler instead of anything that would run past | When an item ends, the next one is looked at. If it would finish before the time, it plays as usual. If it would run past the time, it is left for later (it keeps its turn) and a filler plays from that moment until the time. |

With "play only what fits", a channel with few short items can end up playing the same clips many times in a row. The tick-box under the week strip sets a limit: at most so many intermission clips in a row, then a filler for the rest (`fit: {clips_in_a_row: 3}` in `shows.yaml`). Without it there is no limit.

A show played in order is never skipped ahead to find a shorter episode: if its next episode doesn't fit, the show waits. A wait of under five seconds isn't filled; the change simply comes that much early. The filler is one of the channel's [fillers](#fillers-optional).

**Which schedule applies** when several could: one set for a date beats one set by day of the week, which beats the generic schedule; of two of the same kind, the one that started most recently. A one-off interrupts whatever is running. While it plays, a window that starts does not cut it short (the window begins when the one-off has finished), but a later one-off replaces it. If two with no end time have the same start time only one plays, and the editor warns you; give them different times. A one-off with nothing left to play (a film night whose films are set never to repeat, once all have played) is simply skipped. The strip under the tabs shows the coming week.

**If the channel was off** at a one-off's start time, it is skipped until its next occurrence, and one that a restart interrupts does not resume. A window applies for whatever is left of it.

**Try it** takes a date and time to start from, and lists what would play with clock times, which schedule picked it, and every filler. It is the way to answer "what will be on at 10 on Friday?".

Lengths come from the channel's database. A channel with a timed schedule measures the files it uses — its ticked shows and intermission types — in the background after a scan, slowly and at the lowest priority so that it never competes with the broadcast (about two files a second: a large library takes an hour or so). A channel without a timed schedule measures nothing ahead of time, unless **Read every file's length ahead of time** is ticked in its Settings, which measures the whole media folder. A file whose length isn't known yet is measured when it is first considered. The channel's card shows how many are still to read, and **Start** asks first when a channel has not read them all.

In `shows.yaml`:

```yaml
timed:
  - name: Night
    when: {start: "21:00", end: "09:00"}        # every day
    at_start: fit                                 # fluid (default), fit or filler
    schedule:
      - show: [Show_Three, Show_Four]
      - intermission: late
  - name: Friday movie
    when: {days: [fri], start: "10:00", every: 2, since: 2026-10-09}   # no end: plays once; every other Friday
    schedule:
      - show: {from: [Movie_A, Movie_B, Movie_C]}
  - name: Launch night
    when: {date: 2026-10-31, start: "20:00", end: "23:00"}
    at_end: filler
    schedule:
      - show: Show_One
```

The clock is the computer's own. When clocks change for summer time, a window that night runs an hour longer or shorter.

### The same thing as text

The schedule is stored in the channel's `shows.yaml`. The form and the text editor write the same file, and both check it before saving, so a mistake is refused with an explanation instead of crashing the channel later. Saving from the form rewrites the file without any hand-written comments; the previous version is kept as `shows.yaml.bak`.

Every key, every value and the other files that can be edited as text are in
[CONFIGURATION.md](CONFIGURATION.md). The short version:

```yaml
shows:
  Show_One:
    playback_mode: sequential        # or: random
    audio_track: 0
    subtitle_track: -1               # -1 = none
    reset_episodes_after: all        # all | never | a number
  Show_Two:
    playback_mode: random
    reset_episodes_after: 10

intermissions:                       # the types this channel uses
  short: {}
  long:
    reset_episodes_after: never

schedule:
  - show: Show_One                   # names one show
  - intermission: short              # a type: one of its groups
  - show: [Show_One, Show_Two]       # chooses; each gets a turn
  - show: random                     # any show on the channel
  - intermission: short/bumpers      # names one group
  - show:                            # written in full, to state the rule
      from: [Show_One, Show_Two, Show_Three]    # or: all
      rotation: 2                    # round | free | a number
      overrides: {Show_Three: free}  # exceptions
  - intermission: {from: [short, long/specials], rotation: free}
```

Show names must match the folder names. Capital letters don't matter. `engine/shows_EXAMPLE.yaml` has the same with fuller notes.

**Files from earlier versions.** Older files put the rule on each show (`reset_show_after`) and on each intermission group (`reset_group_after`), with one memory shared by the whole channel. They still load: those settings become exceptions on each step that chooses. One thing is different: the memory is now per step, as described above, where it used to be channel-wide. Opening such a file in the form and saving it rewrites it in the newer shape.

---

## 6. Play history

Press **History** on a channel.

- **Running order** at the top shows which step is next.
- **Whose turn** lists every step that chooses between several, with each candidate marked as available or waiting, and what it is waiting for. A waiting one can be made available again, or **Start a new round** resets the whole step. This is separate from which episodes have played, and changing it doesn't touch episode ticks.
- **Shows** are listed with their progress ("44 of 117 played") and, for shows played in order, which episode is up next.
- **In the running order first.** Shows that some step can play are listed first. Shows that are on the channel but that no step currently plays come after a divider, dimmed. The panel follows the schedule as you edit it.
- **Start over** clears a show, so it begins again.
- **Episodes** lists them with a tick for "already played". Tick or untick any.
- **Play from here** makes an episode the next one: everything before it is ticked, it and everything after are unticked.
- **Intermissions**, below the shows, has the same controls for each type/group's clips.

Changes apply the next time the channel picks from that show or group. Nothing here affects what is on air right now.

To wipe a channel's history completely, stop it and delete `data/broadcaster/staging.db` in its folder. It is rebuilt on the next start.

---

## 7. Channel settings

Press **Settings** on a channel for a form with the everyday settings. Changes apply when the channel next starts; **Save and restart channel** does both.

| Setting | What it does |
|---|---|
| **Gap between files** | Seconds of black picture and silence before every show and intermission. 0 cuts straight from one to the next. |
| **Read every file's length ahead of time** | Off: only a channel with a timed schedule reads lengths ahead, and only for its ticked shows and intermission types. On: the whole media folder is measured, so the dry run's clock times are complete sooner. It competes with the broadcast for the disk, and the channel's card shows how far it has got. |
| **Media folder** | The folder that contains one folder per show |
| **Picture size** | Every file is fitted to this size, with black bars where its shape differs; nothing is stretched. Recommended for libraries with mixed sizes. At most 7680x4320. |
| **Video encoder** | CPU (works everywhere), or a hardware encoder. See [Hardware encoding](#11-hardware-encoding-optional). |
| **Picture quality** | Lower numbers are better quality and use more data. 23 is a good default. Applies to the CPU encoder. |
| **Data limit per viewer** | A ceiling on the video bitrate. Quality is unchanged until a busy scene would exceed it. Matters when viewers watch over your internet connection. |
| **Watermark** | A logo in a corner of the picture: an image file placed in the channel's folder, with its corner, size and solidity. PNG or WebP with a transparent background works best. It is not drawn over the gap between files. It can be set to appear some seconds into each file and leave some seconds before the end, fading in and out if you give a fade time, and is shown on shows only unless you choose shows and intermissions. |
| **Encoding effort** | Slower gives better quality for the same data and uses more CPU |

### All settings

The form edits the channel's `.env` file, changing only the lines it manages. The **Settings** tab edits the whole file as text, including settings the form doesn't show:

| Setting | Default | Meaning |
|---|---|---|
| `CHANNEL_NAME` | | The channel's name. Used in its links. |
| `MEDIA_PATH` | | The media folder |
| `INTERMISSION_DIR` | `intermissions` | Name of the intermissions folder inside the media folder |
| `OUTPUT_MODE` | `hls` (`rtmp` or `srt` if only `RTMP_URL` or `SRT_URL` is set) | `hls`, `rtmp` or `srt`. See [Other outputs](#12-other-outputs-rtmp-and-srt-optional). |
| `GAP_BETWEEN_FILES` | `0` | Seconds of black and silence before each file |
| `AUTOSTART` | `no` | `yes` starts this channel whenever TVV Man starts. If its media folder isn't there yet (a drive that appears late), TVV Man keeps trying for fifteen minutes. |
| `OUTPUT_RESOLUTION` | (empty) | Picture size, such as `1280x720`. Empty keeps each file's own size. |
| `VIDEO_ENCODER` | `libx264` | `libx264`, `h264_qsv` or `h264_vaapi` |
| `VIDEO_CRF` | `23` | Picture quality for the CPU encoder in HLS mode |
| `VIDEO_PRESET` | `veryfast` | Encoding effort |
| `HLS_MAX_BITRATE` | (empty) | Ceiling on video bitrate in HLS mode, such as `4000k`. Sound and overhead add roughly 15%. |
| `AUDIO_BITRATE` | `128k` | Sound quality |
| `WATERMARK` | (empty) | Image file name in the channel's folder |
| `WATERMARK_POSITION` | `top-right` | `top-left`, `top-right`, `bottom-left` or `bottom-right` |
| `WATERMARK_SIZE` | `12` | Logo width as a percentage of the picture's width. Needs a picture size to be set; without one the image's own size is used. |
| `WATERMARK_OPACITY` | `0.7` | 1 is solid; lower lets the picture show through |
| `WATERMARK_START` | `0` | Seconds into each file before the logo appears |
| `WATERMARK_END_BEFORE` | `0` | Seconds before the end of each file that the logo leaves |
| `WATERMARK_FADE` | `0` | Seconds the logo takes to fade in and out. 0 switches it on and off. |
| `WATERMARK_ON` | `shows` | `shows`: episodes only. `all`: intermissions too. Fillers never carry it. |
| `VIDEO_BITRATE` | `3000k` | Bitrate for hardware encoders, and for RTMP/SRT output |
| `VAAPI_DEVICE` | `/dev/dri/renderD128` | Graphics device for `h264_vaapi`. Only change on machines with more than one. |
| `HLS_SEGMENT_DURATION` | `1` | Length in seconds of each piece of the stream |
| `HLS_PLAYLIST_SIZE` | `30` | How many pieces the stream keeps available |
| `HLS_ENCODE_AHEAD` | `30` | Seconds FFmpeg encodes ahead of air, which is what makes file changes seamless. `0` encodes in real time. Turned off automatically on FFmpeg older than 6.1. |
| `LOG_LEVEL` | `INFO` | `DEBUG` adds the exact FFmpeg command for each file to the log |

---

## 8. Viewer pages

Every channel has its own viewer page, at the links shown on its card.

### What's on the page

The channel's title and banner, the player, and a control bar with **LIVE**, **Unmute**, volume, **Pop out** and **Fullscreen**, followed by the description and any link buttons. **Pop out** puts the picture in a small window that stays on top of other tabs and programs; the page stays open behind it and keeps it in step. The button appears in Chrome, Edge, Brave, Opera and Safari. Firefox has its own pop-out control on the picture and doesn't let a page offer one. In fullscreen the picture fills the screen and the control bar lies over the bottom of it, fading out after a few seconds and returning on any touch or movement; on a phone the screen also turns to landscape. Playback starts muted, because browsers don't allow a page to start with sound.

### One stream for everyone

There is no seek bar, and every viewer sees the same moment: two people watching, or one person after a reload, land on the same frame within a fraction of a second. The page does this by holding itself a few seconds behind the broadcaster's clock.

**LIVE** is on by default. With it on, a viewer who stalls is gently brought back in step. A viewer can turn it off, in which case the page never changes speed or jumps: if their connection stalls they simply fall behind, and the page says by how much. Pressing LIVE again brings them back.

### Changing what a page says

Press **Page** on a channel:

| Field | Shown |
|---|---|
| **Title** | At the top of the page and on the browser tab |
| **Tagline** | One line under the title |
| **Description** | Under the player |
| **Banner picture** | Above the title. Chosen from the image files in the channel's folder. |
| **Accent colour** | Title, buttons and volume slider |
| **Buttons** | Links under the description, each a label and an address |

These are saved in the channel's `page.json`. Viewers see changes when they next load the page.

### Changing a page's layout

All channels share one layout, `viewer.html` in the TVV Man folder. Improving that file improves every channel's page. In the downloaded versions the program's files are sealed inside it; put your own `viewer.html` in the data folder instead ([§13](#13-files-and-folders)).

To give one channel a different layout or extra features, press **Give this channel its own layout** in its Page panel. That copies the master into the channel's folder as `page.html`, which you can edit in the same panel or in any editor. **Go back to the master layout** undoes it and keeps your file as `page.html.bak`.

In either file, the Page form fills in any element marked like this, wherever you put it:

```html
<h1 data-page="title"></h1>
<p data-page="tagline"></p>
<p data-page="description"></p>
<img data-page-src="banner">
<nav data-page-links></nav>
```

An element whose value is empty is hidden. A custom layout must keep the `<video id="video">` element and the player script.

### Using a channel in OBS (optional)

Add the channel's viewer page as a **Browser Source** to stay in step with other viewers. A Media Source, or VLC, opening the **Stream** address also works, but plays with its own timing.

---

## 9. Application settings

Press **Settings**, top right.

| Setting | Meaning |
|---|---|
| **Channels folder** | Where channel folders are kept. A change applies at once and the list of channels switches to the new folder; stop any running channels first. Existing channels are not moved for you: move their folders yourself, or they stay behind in the old place. |
| **Who can open the viewer pages** | *This computer only*, or *other devices too* (phones, TVs and PCs that can reach this computer). Choose "other devices" to watch around the house. |
| **Viewer port** | The port for viewer pages and streams. Default 8080. |
| **Console port** | The port for TVV Man's own controls. Default 9090. |
| **Public address** | The address viewers use from outside, if there is one. It only changes the links TVV Man shows you; it does not make anything public. |
| **Uploads** | The largest file each Upload button will take, in megabytes, by kind: watermark (50), picture (50), video (2048), sound (200), font (20). Also the most uploaded files a channel's folder may hold (100; the watermark is not counted). They cover every channel and apply as soon as they are saved. |

Port and access changes apply the next time TVV Man starts. Everything here is saved in `settings.json`.

**The console listens on this computer only.** It can edit and stop everything, so it is never offered to other devices directly. Only the viewer port is ever meant to be shared. (On a machine with no screen it can be opened to your network with `CONSOLE_HOST`; other devices then have to sign in. See [QUICKSTART.md §6](QUICKSTART.md#6-headless-a-machine-with-no-screen).)

While signing in from a web browser is off, the console also refuses, even on this computer: a request to change anything sent by another website open in a browser; a request that names the console by anything but `localhost` or an address such as `127.0.0.1` (which is how a hostile page could otherwise read it); a request from another device (when `CONSOLE_HOST` opens the port to the network); and anything that reached it through a tunnel or proxy, with a message to turn signing in on first.

### Signing in from a web browser (optional)

The app's own window never asks for a login. Signing in exists for one purpose: managing channels from a web browser, on this computer or somewhere else. It is off until you turn it on.

In **Settings**, under "Signing in from a web browser":

1. **Add an account.** Accounts are made here in the app, never from the web. A password needs at least 10 characters.
2. Tick **Allow signing in from a web browser** and save.

From then on, any web browser that opens the console is sent to a sign-in page. The app's window carries on as before.

| An account that is | Can |
|---|---|
| an **administrator** | Do everything the app can: every channel, these settings, the tunnel, accounts, Quit. |
| **not** an administrator | See and control only the channels ticked for it: start, stop, skip, the schedule editor, the settings and page forms, history, logs. It cannot use the text editors or give a page its own layout, and cannot open application settings, the tunnel, accounts or Quit. It can create channels only if that is ticked, and then manages the ones it creates. Two more things are ticked one by one: making and changing **fillers** (without it, the account can still put the channel's existing fillers in a schedule), and uploading or changing the **watermark**. It can never set a channel to start with TVV Man; only an administrator can. |

Anyone signed in can change their own password with **Change password** at the top of the page. It asks for the current one, and signs the account out everywhere else.

**Media folders for accounts that are not administrators.** Such an account can only point a channel at folders inside the ones listed under "Media folders that accounts which are not administrators may choose from". With none listed it cannot choose a media folder at all.

**Reaching the console from outside.** TVV Man does not make the console public by itself, and it must only ever be reached over HTTPS. With a Cloudflare Tunnel, add a second public hostname to the tunnel (at Cloudflare) pointing at `http://localhost:9090`, the console port; Cloudflare provides the HTTPS. Turn sign-in on and make an account *before* adding that hostname. For a second lock in front of the password, protect that hostname with Cloudflare Access too, as in [§10](#who-can-watch-and-how-to-limit-it), listing only your own e-mail address. Cloudflare's free plan refuses any upload over 100 MB, whatever TVV Man's own limits say: copy larger videos into the channel's folder on the machine itself.

At Cloudflare, for the zone with the console's hostname:

- **SSL/TLS → Edge Certificates → Always Use HTTPS: on.** TVV Man also sends a visitor who arrives over `http://` to `https://`, and tells the browser to stay on HTTPS.
- **No cache rule over the console's hostname** (Caching → Cache Rules: nothing like "Cache everything" for it). TVV Man marks every console answer and every channel picture as not to be stored, but a rule that ignores that would hand one visitor's answers to the next. Copies Cloudflare made before version 0.8.3 can still be served: after updating from an older version, use **Caching → Configuration → Purge Everything** once.
- **Cloudflare Access** in front of the hostname, as above, so a password alone is not enough.

What protects it: passwords are stored only as hashes (`users.json` in the data folder); five wrong passwords lock that name from that address for a minute (only the tunnel may name the address a request came from); signing out, or changing a password, ends every sign-in for that account everywhere; a request to change anything is refused unless it comes from the console's own page; over the tunnel the sign-in cookie is marked to travel over HTTPS only; and files from a channel's folder, such as an uploaded SVG picture, are sent so that any script inside them can't run. With signing in switched off, a request from another device is refused unless it carries the app's token (below), and no form can slip a setting of its own into a channel's settings file. No other site can show the console inside a frame of its own (viewer pages can still be embedded). Password checks are slow on purpose, so at most two run at once (a sign-in that can't get a turn is told the console is busy) and one address can try 20 wrong passwords a minute, whatever the names; a name with no account takes as long to refuse as a real one.

How the app is told apart from a browser: each time TVV Man starts it creates a random token, kept in its data folder. Its own window opens with a one-time pass that the console exchanges for the token (a browser's command line can be seen by every user of the computer, so the token itself never appears there). A request without it is a web browser. This is why "it came from this computer" is not trusted: a request arriving through a tunnel also comes from this computer.

---

## 10. Watching away from home (optional)

Nothing in this section is needed to run channels at home.

### What to decide first

- **Your internet connection carries every viewer.** Each viewer receives the full stream from your machine. Set a **Data limit per viewer** in each channel's Settings so the total is predictable: viewers × limit, plus about 15%, must fit in your upload speed.
- **Check your provider's terms.** Some services restrict serving video through their standard proxy or tunnel products. Read the terms of whichever you use.
- **The viewer delay may need raising.** Pages hold themselves a few seconds behind the broadcaster. Over a slower path that cushion may need to be larger: it is `TARGET_DELAY` in the player script in `viewer.html`.

### A Cloudflare Tunnel (optional)

A tunnel lets you watch from outside your home network without opening any ports on your router. A small program on your machine, `cloudflared`, connects out to Cloudflare, and viewers come in through it. TVV Man can run it for you.

Press **Tunnel set-up** in the Infrastructure box and follow its steps:

1. **Install `cloudflared`** from your system's packages or Cloudflare's downloads page, or place the program file in the data folder (the `TVV Man` folder in your home folder for the downloaded versions).
2. **Create a tunnel** in the Cloudflare dashboard (Zero Trust → Networks → Tunnels) and give it a public hostname whose service is `http://localhost:8080`, the viewer port. Never point it at the console port.
3. **Paste the tunnel's token** into the panel.
4. Optionally tick **Start the tunnel whenever TVV Man starts**.

**Start tunnel** and **Stop tunnel** control it. Its status shows next to the stream server, and its log is at the bottom of the set-up panel. Leave "Who can open the viewer pages" on *this computer only*: the tunnel runs on the same machine. Then put the hostname in Settings → Public address, so each channel shows a public link.

**The token is a secret.** Anyone who has it can run your tunnel. It is kept in the `.env` file in the data folder, readable by your user only. Never share that file, and never include it when giving someone a copy of TVV Man. If it may have been seen (a shared screenshot, a copied folder, a log), replace it: in the Zero Trust dashboard, open the tunnel and refresh (rotate) its token if the dashboard offers that, or delete the tunnel and create a new one with the same public hostnames. Then paste the new token in **Tunnel → Set up**. The old token stops working.

And of course, account for any copyright liability when hosting your stream on the internet. These instructions are given for the purpose of allowing users to watch their OWN LEGALLY OWNED CONTENT LIBRARY while away from home, as that was my use case for implementing the feature. It is recommended to password protect or otherwise restrict access to your hosted stream.

### Who can watch, and how to limit it

Viewer pages have no sign-in of their own: anyone who has the tunnel's address can watch every
channel, and the address on its own (`https://your-hostname/`) lists them all. The sign-in in
[§9](#signing-in-from-a-web-browser-optional) protects the console, not the viewer pages.

To keep the pages to people you choose, put **Cloudflare Access** in front of the tunnel's
hostname. It is part of the same free Cloudflare Zero Trust account the tunnel uses, and nothing
changes in TVV Man:

1. In the Zero Trust dashboard, go to **Access → Applications → Add an application** and choose
   **Self-hosted**.
2. Give it a name and enter the same public hostname as the tunnel.
3. Add a policy: action **Allow**, include **Emails**, and list the addresses of the people who
   may watch.
4. Save. A viewer now enters their e-mail address, receives a one-time code, and is let in.

Cloudflare's menus are renamed from time to time; its own guide is under "Access" in the
[Cloudflare One documentation](https://developers.cloudflare.com/cloudflare-one/). Behind
Access, the **Stream (OBS/VLC)** address only works in a program that can sign in, so use the
viewer page (an OBS **Browser Source**) instead.

---

## 11. Hardware encoding (optional)

By default FFmpeg encodes on the CPU, which works everywhere. On a small machine running several channels, a graphics chip's encoder uses far less CPU.

| Encoder | Use it for |
|---|---|
| **CPU** (`libx264`) | The default. Best quality per bit. |
| **Intel Quick Sync** (`h264_qsv`) | Intel processors with built-in graphics |
| **Linux GPU** (`h264_vaapi`) | Older Intel chips where Quick Sync won't start, and AMD graphics |

Choose it in the channel's Settings. Notes:

- Hardware encoders use `VIDEO_BITRATE` to set quality and ignore the picture-quality number.
- Scaling, the watermark and subtitles still run on the CPU.
- Quick Sync works on one frame at a time. Some Intel drivers otherwise fail part-way through a file; the cost is a little speed.
- If the encoder can't start on your machine, the channel stops itself after five failed items and its log shows FFmpeg's error. Switch back to CPU in Settings.

---

## 12. Other outputs: RTMP and SRT (optional)

New channels output HLS, which is what the preview, the viewer pages and everything above are built on. A channel can instead push its stream somewhere else:

| `OUTPUT_MODE` | Sends the stream to | Also set |
|---|---|---|
| `rtmp` | An RTMP server or a streaming site's ingest address | `RTMP_URL` |
| `srt` | An SRT listener | `SRT_URL` |

Set these in the channel's **Settings** tab. In these modes the channel has no preview or viewer page in TVV Man, each file is sent in real time as it plays, and whatever receives the stream has to cope with a short break between files. `DELAY_AFTER_EPISODE` and `DELAY_AFTER_INTERMISSION` (seconds, default 0.5) set how long the channel waits between files; they have no effect in HLS mode.

---

## 13. Files and folders

```
TVV Man folder/
├── tvvman.py               Start here: the application
├── console.py              The console and the viewer web server
├── console.html            The console's page
├── viewer.html             Master layout for every channel's viewer page
├── supervisor.py           Starts, restarts and stops channels
├── schedule_config.py      The rules for what a valid schedule is
├── app_settings.py         Reads and saves settings.json
├── tunnel.py               Runs the optional Cloudflare tunnel
├── requirements.txt        Python packages to install
├── settings.json           Application settings (created when you save them)
├── .env                    The tunnel token, if you use a tunnel. Secret.
├── engine/                 The broadcaster: one copy, used by every channel
└── my_channel/             One folder per channel
    ├── .env                The channel's settings
    ├── shows.yaml          The channel's schedule
    ├── page.json           Its viewer page's words and pictures (optional)
    ├── page.html           Its own page layout (optional)
    ├── logo.png            Any images for its banner or watermark
    └── data/
        ├── broadcaster/staging.db   What it has played
        ├── logs/broadcaster.log     Its log
        └── hls/                     The live stream's files
```

In the single-file version the program files are sealed inside it, and everything of yours (channel folders, `settings.json`, `.env`, `tunnel.log`) is in the `TVV Man` folder in your home folder instead. Set the environment variable `TVVMAN_HOME` to keep it somewhere else. To change the master page layout there, put your own `viewer.html` in that folder; it is used in place of the built-in one.

Channel folders live in the channels folder chosen on first launch (Settings → Channels folder). By default that is the same folder as `settings.json`, as drawn above; it can be anywhere.

A channel *is* its folder. There is no separate list of channels: any folder containing a `.env` with a `CHANNEL_NAME` line is one. Copying a channel folder copies the channel; deleting it deletes the channel.

To back up a channel, copy its folder. `data/hls` and `data/logs` can be left out.

Everything that belongs to you — settings, accounts, the tunnel token and every channel — is in the data folder. What to copy, for a backup, a new machine or a new version, is in [§14](#14-backing-up-moving-and-upgrading).

---

## 14. Backing up, moving and upgrading

**The data folder is the whole setup.** There is no separate export file: copying that folder is the backup, the move to another machine and the restore. The program — the AppImage, the Windows program folder, or the source folder — is separate, and replacing it is the whole upgrade.

### What is in it

Sizes are for a typical multi-channel setup; the folder can be anywhere (on Linux the default is `~/TVV Man`, on Windows `%USERPROFILE%\TVV Man`).

| Item | What it holds | Copy it? |
|---|---|---|
| `settings.json` | Application settings: ports, addresses, upload limits, where the channels folder is | Yes |
| `users.json` | Accounts, passwords and which channels each may see | Yes |
| `.env` | The Cloudflare tunnel token, if you use a tunnel. **Secret.** | Yes, if you use the tunnel |
| Channel folders | One per channel: `.env` (media folder, encoder, watermark), `shows.yaml`, `page.json` and `page.html` (its viewer page), the images, sounds and fonts you uploaded, and `data/broadcaster/staging.db` (the play history) | Yes, all of them |
| `viewer.html` | A custom master viewer page, if you put one in the data folder | Yes |
| `.app-token`, `.console-secret`, `.window-ticket` | Signs in the app's own window and browser sessions | No: remade when needed |
| `tvvman.log`, `tunnel.log`, `window.log` | Logs (`window.log` holds the browser's messages for the app window) | No |
| Each channel's `data/hls/` and `data/logs/` | The live stream's files and the channel's log; large, and remade | No |

If **Settings → Channels folder** points somewhere other than the data folder, copy that folder too. A channel is its folder: copying all of them copies every channel, its schedule, its page and its history.

### Upgrading to a new version

1. Stop TVV Man.
2. Copy the data folder somewhere safe. This is optional, but cheap and quick.
3. Replace **only the program**: the AppImage file, or the Windows program folder. The data folder is not inside either of them.
4. Start it. Your data is untouched; each channel's database is upgraded by itself the first time that channel starts.

### Moving to another machine

1. Stop TVV Man on the old machine. Copy the data folder (and the channels folder, if separate) to the new one — to the same place or anywhere.
2. Install or unpack the program on the new machine. On Linux, either put the data folder at `~/TVV Man`, or start TVV Man with `TVVMAN_HOME` pointing at the copied folder. On Windows the default is `%USERPROFILE%\TVV Man`.
3. Check the paths that name a location:
   - each channel's **Settings → Media folder** — a drive that moved has a new path;
   - **Settings → Channels folder**, if you had changed it.
4. Start. The play history comes with `staging.db`; accounts come with `users.json`; the viewer pages and uploaded images come with each channel folder.
5. If you used a tunnel, its token came over in `.env`. Install `cloudflared` on the new machine, or put the `cloudflared` binary in the data folder, as before.

**Windows and Linux between each other.** Paths are written for the system they were set on (`C:\…` against `/…`), so set the media folder again in each channel after the move. A `.lnk` shortcut in a media folder only works on Windows; on Linux use a symbolic link instead. Everything inside `data/` is portable; leaving out `data/hls` and `data/logs` is safe on either system.

### A single archive

Any archive tool can pack the data folder into one file (zip, tar, 7-Zip) — stop TVV Man first, and leave out `data/hls` and `data/logs` inside each channel if size matters. To restore, unpack it and start TVV Man on it. There is no TVV Man-specific export format to learn, and no import step.

---

## 15. Troubleshooting

**Nothing happens when I start TVV Man.** Start it from a terminal to see its messages
(`./TVV_Man-x86_64.AppImage`). If the AppImage says it can't mount itself or mentions FUSE,
install your distribution's `fuse3` package, or start it with `--appimage-extract-and-run`
added. If it says "Could not start on port …", TVV Man (or another program) is already using 9090
or 8080: look for TVV Man in the system tray, or change the ports in `settings.json`
([CONFIGURATION.md](CONFIGURATION.md)). If the window never appears, the browser's own
messages are in `window.log` in the data folder, and the console is still at
`http://localhost:9090`. To use a different browser for the window, start TVV Man with
`TVVMAN_BROWSER` set to its full path ([CONFIGURATION.md](CONFIGURATION.md#environment-variables)).

**Windows says "Windows protected your PC".** The program isn't signed. Press **More info**,
then **Run anyway**. If Smart App Control blocks it, see
[packaging/DEPLOY-WINDOWS.md](packaging/DEPLOY-WINDOWS.md), section 4.

**Start says "FFmpeg is not installed, or not on PATH".** Install FFmpeg from your
distribution's packages (Linux) and check that `ffmpeg -version` works in a terminal, then
start TVV Man again. The Windows download includes FFmpeg; if it says this there, check that
`ffmpeg.exe` and `ffprobe.exe` are still in the program folder.

**A channel won't start.** The message says why. Most often the media folder isn't found: check that the drive is connected, and the media folder in the channel's Settings.

**A channel shows "crashed".** Expand it and read the end of its **Logs** tab. It either crashed five times in five minutes, or stopped itself because five items in a row failed to play. FFmpeg's own error is a few lines above.

**There is a short hold whenever one file ends and the next begins.** FFmpeg is older than 6.1, which can't encode ahead of air; the channel's log says so when it starts. Install FFmpeg 6.1 or newer for seamless changes.

**The schedule isn't playing what I expected.** Open **Schedule** and read the sentence under each step, then use **Try it** and press **Why?** on the pick that surprised you: it lists every candidate and the reason each was or wasn't available.

**A show plays the wrong episodes.** Open **History** and check which episodes are ticked. A show continues from its first unticked episode. Use **Play from here** or **Start over** to put it where you want it.

**A show never comes up.** Open **History**: shows under the "not in the running order" divider are on the channel but no step plays them. Add a step for the show, or a random step, in the schedule.

**The preview or a viewer page shows "off air".** The channel isn't running, or it is still starting; the first seconds of a file take a moment to prepare.

**Sound is missing on a viewer page.** Pages start muted. Press **Unmute**.

**A viewer keeps falling behind.** Their connection can't keep up with the stream. Lower the channel's data limit or picture size, or have them turn **LIVE** off so the page stops trying to catch up.

**Every viewer stalls on the same channel, and its log says "Encoding is not keeping up".** The machine can't encode that channel as fast as it airs, usually because several channels share a CPU that is at 100%. Switch the channels to a [hardware encoder](#11-hardware-encoding-optional) in each one's Settings, lower the picture size, or run fewer channels at once. (Pages before this version could also get stuck replaying the same second or two while this happened.)

**Subtitles don't appear.** The subtitle number is counted from 0 among the file's subtitle tracks, and the machine needs fonts installed for FFmpeg to draw text.

**The tray icon doesn't appear.** See the note under [Install: from source](#install-from-source). TVV Man works without it.

**Another device can't open a viewer page.** Set "Who can open the viewer pages" to *other devices too* in Settings and restart TVV Man. Also check the machine's firewall allows the viewer port.

**To see the exact FFmpeg command for a file,** add `LOG_LEVEL=DEBUG` in the channel's Settings tab and restart the channel.

---

## 16. How it works inside

For the curious, and for anyone changing the code.

**One process runs everything.** `tvvman.py` starts the console (`console.py`), which serves the control page on the console port and, on a separate port with a production web server, the viewer pages and streams. Keeping the two on separate ports is deliberate: the viewer port can only hand out pages, images and stream files, so it is safe to share.

**Each channel is a child process.** `supervisor.py` starts `engine/main.py` once per running channel, with that channel's folder as its working directory and its `.env` as its environment. It restarts a channel that dies, writes its output to the channel's log, and stops it by sending it a word on its input. Buttons such as Skip and Pause reach the channel the same way.

**The schedule engine picks; FFmpeg encodes; the playout publishes.** What a schedule means is defined once, in `engine/schedule_model.py`, and used by the broadcaster, the form, the checks and the dry run alike. `engine/schedule.py` applies it in three separate moves: *decide* (which writes nothing and returns the item, an explanation, and the changes to record), *record* (when the item actually airs), and *mark* (when it finishes). Because deciding has no side effects, the dry run is the same code run against a scratch copy of the channel's database. `engine/ffmpeg_controller.py` builds the FFmpeg command that turns the file into uniform one-second pieces, about 30 seconds ahead of air. `engine/playout.py` owns the live playlist and lists each piece at the moment it is due, with timestamps it writes itself. Because encoding runs ahead, the next item's opening is ready before the current one ends, so one file follows another with no break. If a piece isn't ready when due, the playout waits for it.

**Viewers stay in step by the clock.** Every piece of the stream carries the wall-clock time it airs. The player in `viewer.html` asks the server for its clock, then steers itself to show the frame from a fixed number of seconds ago: a small speed change for small errors, a jump forward for large ones. It never jumps back once playing. When the broadcaster runs late, the next piece is stamped with the later time it really aired, so the page finds itself ahead; a jump back there would replay the last second or two over and over. It slows down a little instead.

**The filesystem is the source of truth.** Channels are found by scanning for folders. Schedules, settings and pages are plain files that the forms read and write, so editing a file by hand and using the app are always equivalent. The only database is each channel's record of what it has played.

**Command-line tools** in `engine/`, for scripting:

| Tool | Purpose |
|---|---|
| `mark_played.py --db <channel>/data/broadcaster/staging.db --status` | Shows and changes played marks. Run it with `--help` for every option. The History panel does the same from the app. |
| `python -m unittest discover tests` | Run from the TVV Man folder: the tests for the scheduling rules and the schedule form. `tests/` also holds a synthetic media generator and browser checks used during development. |
| `test_schedule.py -n 20` | Run from inside a channel's folder: simulates the schedule without broadcasting, to see what it would pick. It uses its own scratch database, so the channel's history is not touched. |

**Building the single-file version.** `packaging/build_appimage.sh` makes `dist/TVV_Man-x86_64.AppImage`: PyInstaller gathers Python, the packages and TVV Man's files into one folder, and appimagetool wraps that folder into one file. Run it on Linux, inside the virtual environment, after `pip install "pyinstaller>=6.10,<7"`. It downloads appimagetool and the AppImage runtime at fixed versions and checks each against its SHA-256; the Windows build on GitHub does the same for FFmpeg. Build on the oldest Linux you want to support, since an AppImage built on a new system may not start on an older one. `paths.py` is what lets the same code run both ways: it separates TVV Man's own files from your data, which are one folder when running from source and two in a packaged build. A packaged build has no separate Python to run the engine with, so it starts itself again with `--engine` for each channel.

**Windows.** `packaging/build_windows.bat` runs the tests, builds `dist\TVV Man\TVV Man.exe`, copies the installed `ffmpeg.exe` and `ffprobe.exe` beside it (a built program prefers an FFmpeg in its own folder; on Linux FFmpeg is never bundled), adds the server helper scripts from `packaging/windows/`, and zips the folder as `dist\TVV_Man-windows.zip`. `packaging/DEPLOY-WINDOWS.md` is the guide to installing that on a server and having it start by itself. Builds have run in production on Windows 11 with FFmpeg 9, including the bundled FFmpeg and the tunnel; the helper scripts, clicking the tray menu and access from other devices have not been checked there. What differs from Linux, and where: pausing a channel freezes FFmpeg with a system call instead of a signal (`engine/procutil.py`); leftover processes are cleaned up with a Job Object instead of a process group (`winjob.py`); subtitle burn-in falls back from a symbolic link to a hard link to the file's own path (`engine/ffmpeg_controller.py`); the folder picker lists drives above `C:\`; and a windowless build writes its messages to `tvvman.log` in the data folder. Windows also refuses to replace a file that anything has open, which shapes two things: the playout moves FFmpeg's segment list aside before reading it (`engine/playout.py`), and the viewer server sends the live playlist from memory instead of as an open file (`console.py`). Text files are always read and written as UTF-8, whatever the system's own setting.

**Docker.** Earlier versions ran each channel in Docker containers alongside an RTMP relay and a separate viewer platform. That way of running channels has been removed. A channel folder from that time still opens: its database is where it always was. A channel whose settings name an `RTMP_URL` and no `OUTPUT_MODE` keeps pushing to that address, so it works with your own RTMP server; any other channel without an `OUTPUT_MODE` uses the built-in viewer (HLS).
