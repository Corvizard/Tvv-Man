# TVV Man — blank-slate test

A from-scratch run on Linux (the AppImage) and on Windows, as a new user would meet it. Work down the lists and note anything that doesn't match the "should" column.

**Status going in (2026-11-06):** both systems have been through this list once. On Windows, what sections 11, 13, 14 and 15 cover then ran for about a month in production (builds of 2026-10-09 and 2026-10-13), though the list itself has not been worked through there since. Two changes have **never run in a built program** on either system, so check them first: the "each on its own" repeat rule (section 11) and the console refusing requests from other sites, through a tunnel or under another name while web sign-in is off (section 14).

**When something fails, keep three things:** what you did, a screenshot, and the log. For a channel that is its **Logs** tab; for the app it is the terminal output, or `tvvman.log` in the data folder for the built Windows version.

---

## Before you start

### Linux

1. Quit the development copy of TVV Man (tray → **Quit TVV-Man**), so ports 9090 and 8080 are free.
2. Make sure there is no existing data folder: `ls ~/"TVV Man"` should say "No such file". If it exists, rename it.
3. Copy `dist/TVV_Man-x86_64.AppImage` somewhere outside the project, such as `~/Downloads`.
4. `chmod +x TVV_Man-x86_64.AppImage`
5. Check FFmpeg: `ffmpeg -version` should print a version.

Start it with `./TVV_Man-x86_64.AppImage` from a terminal, so messages are visible.

Test the AppImage on a distribution **newer** than the one it was built on (the CI build is made on Ubuntu 22.04: try Arch, Fedora or a current Ubuntu). On the build's own system its libraries match the machine's, so a leak of the package's libraries into FFmpeg or the browser cannot show up there; on 0.8 it left no window and nothing on air.

### Windows

1. Install **Python 3.10 or newer** from python.org. Tick "Add python.exe to PATH".
2. Install **FFmpeg** and make sure `ffmpeg -version` works in a new Command Prompt. One way: `winget install Gyan.FFmpeg`, then open a new prompt.
3. Copy the source to the Windows machine (GitHub's **Code → Download ZIP**, or `git clone`) and unzip it, for example to `C:\TVVMan`.
4. Have some media reachable: a folder with at least two show folders, and ideally an `intermissions` folder.

Test **from source first**, in a Command Prompt in the unzipped folder:

```
py -3 -m venv .venv-win
.venv-win\Scripts\pip install -r requirements.txt
.venv-win\Scripts\python tvvman.py
```

Only once that works, build and repeat the list with the built program:

```
packaging\build_windows.bat
"dist\TVV Man\TVV Man.exe"
```

---

## The checklist (both systems)

### 1. First launch

| Do | Should |
|---|---|
| Start TVV Man | A window opens showing the console, with a **Welcome** panel asking where to keep channels |
| Look at the system tray | A small TV icon, with Open, a status line and Quit in its menu |
| Press **Browse** in the Welcome panel, click through folders | Folders list and open. *Windows:* going up from `C:\` lists the drives |
| Press **Use this folder** | The panel closes; the page says to press New channel |

### 2. Create a channel

| Do | Should |
|---|---|
| **New channel** → name it → **Browse** to the media folder → **Find shows** | Shows listed with episode counts; intermission types counted |
| Tick two or three shows → **Create channel** | The schedule editor opens for the new channel |
| Add a step, move one, **Save schedule** | Saved; the channel card appears |
| Try a bad name ("My Channel") | Refused with a plain message |

### 3. On air

| Do | Should |
|---|---|
| **Start** | Status turns to running within a few seconds |
| **Preview** | The channel plays inside the app, with sound after pressing Unmute |
| Open the **This computer** link | The viewer page plays in a browser tab |
| Watch a change from one file to the next (press **Skip** to force one) | No pause or stall; the next item just starts |
| **Pause**, wait, **Resume** | The picture holds, then carries on |
| **Restart File** on a show | The episode starts again from the beginning |
| Open the **Logs** tab, press Refresh Logs | Recent lines, no red errors |

### 4. Settings that change the picture

| Do | Should |
|---|---|
| **Settings** on the channel → Gap between files 3 → **Save and restart channel** | After the restart, 3 seconds of black and silence before each item |
| Copy an image into the channel's folder → Settings → pick it as Watermark | The logo appears in the chosen corner, and not over the black gap |
| Set a Data limit per viewer | Channel restarts and plays normally |
| In the **Settings** tab (text), scroll down and wait 15 seconds | The scroll position stays where you left it |

### 5. Viewer page

| Do | Should |
|---|---|
| **Page** → set a title, description, banner and one button → Save → reload the viewer page | All four appear |
| **Give this channel its own layout**, then **Go back to the master layout** | Both work; the page still plays |
| Press **Fullscreen** on the viewer page | The picture fills the screen; the bar fades after a few seconds and returns on movement |
| Turn **LIVE** off and on | Off: status may say how far behind. On: returns to live |
| Open the page in two browser windows | Both show the same moment |

### 6. Other devices (optional)

| Do | Should |
|---|---|
| App **Settings** → "Other devices too" → Save → Quit and start again | The channel card shows a **Your network** link |
| Open that link on a phone on the same network | It plays. Try fullscreen: fills the screen and turns sideways |

*Windows:* the firewall may ask whether to allow access the first time. Allow it on private networks.

### 7. History

| Do | Should |
|---|---|
| **History** on the channel | The next step of the running order; a **Whose turn** block for each step that chooses; shows listed with progress and what's next |
| In **Whose turn**, press the ↺ on a waiting show, then **Start a new round** | The show becomes available; then everything in that step does. Episode ticks don't change |
| **Episodes** on a show → **Play from here** on a later episode | That episode is the next one that show plays |
| **Start over** on a show | Progress returns to 0 |
| Remove a show's step in the schedule editor while History is open | Within a few seconds that show moves under the "not in the running order" divider |

### 8. Starting and stopping the app

| Do | Should |
|---|---|
| Close the window while a channel is live | The channel keeps playing (check the viewer page); the tray icon stays |
| Tray → **Open TVV-Man** | The window comes back |
| Start TVV Man a second time | It just opens another window; nothing is duplicated |
| **Quit** (tray or the button) | Everything stops. *Linux:* `pgrep ffmpeg` prints nothing. *Windows:* no `ffmpeg.exe` in Task Manager |
| Start again and **Start** the channel | It resumes the interrupted episode near where it stopped, then carries on with the next step of the schedule, not step 1 |
| While a channel is live, kill the app outright (*Linux:* `pkill -9 -f TVV_Man`; *Windows:* End task in Task Manager) | Within about 10 seconds no FFmpeg is left running |

### 9. When things are wrong

| Do | Should |
|---|---|
| In channel Settings, set the media folder to one that doesn't exist, then Start | A plain message that the folder wasn't found; no crash |
| In the Schedule tab (text), break the file (delete a colon) and Save | Refused with the reason; the old file is untouched |
| App Settings → Channels folder → a different folder, while a channel is live | Refused: "Stop … before changing the channels folder" |
| Same, with the channel stopped | The channel list switches to the new (empty) folder; switching back shows the channel again |

### 10. Tunnel (optional, only if you want to test public access)

| Do | Should |
|---|---|
| **Tunnel set-up** | Shows whether `cloudflared` is installed and whether a token is saved |
| Paste a *new* token, Save, **Start tunnel** | Status goes starting → connected; the log at the bottom shows connections registered |
| Open the tunnel's public address + `/your_channel/` | The viewer page plays |

Use a freshly rotated token, not the old one.

---

### 11. The schedule editor and dry run

| Do | Should |
|---|---|
| **Schedule** on a channel | Each step has a sentence under it saying what it will do |
| Add a show step, choose three shows | A "Choosing" row appears with the rule; the sentence names the three shows |
| Change the rule to "not again until a number of others have played", set 1 | The sentence becomes "Never the same show twice in a row" |
| **add an exception…** for one of the three | The sentence gains "Except …" |
| Add two "any show" steps | Each says it shares its rotation with the other |
| **Try it** → Run, without saving | A list of picks; nothing changes on the channel (History shows the same progress as before) |
| **Why?** on a pick from the three-show step | All three listed, each marked available or with the reason it wasn't |
| Run again "starting as a brand-new channel" | Starts at step 1, sequential shows at their first episode |
| Untick a show that a step still names | A red message names the step; **Save schedule** is refused |
| Fix it, **Save schedule**, then start the channel and Skip a few times | It plays what the dry run from the channel's current state said it would choose between. The channel's log explains each pick ("Step 3: Show_B (chosen from 2 available; not available: Show_A)") |
| Open a channel made by an earlier version, **Schedule**, **Save schedule** | The sentences read the same before and after; `shows.yaml` is rewritten with the rules on the steps, and the old file is kept as `shows.yaml.bak` |

From a terminal, `python -m unittest discover tests` runs the scheduling tests (no media needed). On Windows: `.venv-win\Scripts\python -m unittest discover tests`.

### 12. Running unattended

Checked on Linux. On Windows the FFmpeg inside the build has run in production; channels starting by themselves and the three helper scripts have not been checked there. The Windows-only rows use the scripts that `build_windows.bat` puts in the program folder; `packaging/DEPLOY-WINDOWS.md` explains each.

| Do | Should |
|---|---|
| Channel **Settings** → tick **Start this channel whenever TVV Man starts** → Save. Quit, start again | The channel is running without pressing Start |
| Same, with the channel's media drive disconnected. Start TVV Man, then connect the drive within a few minutes | The channel stays stopped, then starts by itself within about 30 seconds of the drive appearing. `tvvman.log` has a line for each attempt |
| *Windows, built program:* rename or uninstall the installed FFmpeg, then start a channel | It plays, using the `ffmpeg.exe` in the program folder |
| *Windows:* double-click **Start with Windows.bat**, sign out and in again | TVV Man is in the tray with no window; ticked channels are running |
| *Windows:* **Stop starting with Windows.bat**, sign out and in | TVV Man does not start |
| *Windows:* App Settings → "Other devices too", restart, run **Allow viewers through firewall.bat** as administrator | A phone on the same network opens the **Your network** link. The console's port is not reachable from the phone |

---

### 13. Fillers and timed schedules

Checked on Linux with short test files, and in production use on Windows since 2026-10-09. From a terminal, `python -m unittest discover tests` covers the scheduling, timing and sign-in rules without media.

The length-reading line and the Start prompt are new (2026-11-07) and have not run in a built program yet: check the two rows about them.

| Do | Should |
|---|---|
| **Schedule** → **Add filler step**, 20 seconds → Save, with the channel running | When the step comes up: "Back in 00:20" on black, counting down, then the next item with no pause |
| Fillers → **Make my own filler**; set a message, pick an image copied into the channel's folder; **Preview** | A picture of the card as it will air. *Windows:* watch for an FFmpeg error here: text and font handling differ most on Windows |
| Add a second filler with a video background and the same video as Sound | The two fillers take turns; the video loops with its sound |
| **Add a timed schedule**: every day, from a few minutes ahead until ten minutes later, Starts "on the minute, play only what fits", one show step | The week strip shows the block. The sentence under the settings says when and how |
| **Try it**, "from" a minute before that start | Clock times down the left; short items then a filler up to the start; the timed schedule's name from the start time |
| Save and watch the channel across the start time | The log says which steps were passed over as too long, then "a filler covers the …"; the timed schedule's first item starts within a second or two of the minute |
| Set Ends to "a filler covers the wait" and watch the end time | A filler up to the minute, then the generic schedule carries on where it left off |
| Add one for today "plays its steps once", a few minutes ahead | It interrupts, plays its steps once, and the previous schedule resumes |
| Stop the channel before an event's time, start it after | The event does not play late |
| Rename a file the channel will come to, without pressing Rescan | The log says the file is no longer there and that it is rescanning; the renamed file plays later |
| Start the channel and open its card while it reads lengths | A line "Reading file lengths: X of Y"; when it finishes the line goes. Stop it while incomplete: the line says the rest are read while it runs, and Start asks before starting |
| Untick every timed schedule, tick **Read every file's length ahead of time** in the channel's Settings, restart | The line comes back for the whole media folder; Start asks with the dry-run wording. Untick it and restart: no line, and the log has no "Measured the length" |

---

### 14. Signing in from a web browser, and the timed watermark

Checked on Linux, and in production use on Windows since 2026-10-09. The request checks added on 2026-11-06 (with sign-in off, requests from another site, through a tunnel or proxy, or naming the console by anything but `localhost` or an address are refused) have only been checked from source: with sign-in off, the console should still work normally in the app window and at `http://localhost:9090`, and refuse a tunnel hostname pointed at it.

| Do | Should |
|---|---|
| With nothing changed, open the console's address in an ordinary browser | It opens as before: sign-in is off until switched on |
| **Settings** → add an administrator account and an account limited to one channel → tick **Allow signing in from a web browser** → Save | Saved. The app's own window keeps working with no login |
| Open the console's address in an ordinary browser | A sign-in page. A wrong password is refused; six in a row says to wait a minute |
| Sign in with the limited account | Only its channel is listed. No Settings, Quit, Tunnel or New channel buttons; no text "Settings" tab; the schedule editor and the forms work |
| Sign in with the administrator account | Everything, including the accounts list |
| **Sign out**, then press the browser's Back button and try something | Sent back to the sign-in page |
| Quit TVV Man and start it again | The app's window opens straight in, with no login |
| Channel **Settings** → Watermark: appears 10 seconds in, leaves 10 seconds before the end → Save and restart | The logo comes and goes at those times on shows; intermissions and fillers have none |

---

### 15. The filler editor, uploads and single files

Checked on Linux, and in production use on Windows since 2026-10-09.

| Do | Should |
|---|---|
| Fillers → **Make my own filler** → **Upload picture or video…**, choose a picture from this computer | It appears in the channel's folder and behind the text in the editing picture |
| Upload a video as the background, and a font (.ttf) with **Upload font…** | The video plays in the editing picture; the text changes to the new font |
| **Add a text**, drag it to a corner, change its size and colour, set it to line up right | The picture follows as you go |
| Insert **next show** and **countdown** into texts, then **Check with FFmpeg** | A frame that matches the editing picture closely, reading "Show Name" and 01:05. *Windows:* this is where a font or text problem would show first |
| Put a filler step before an intermission step and a show step, save, and watch it air | The card names the show, not the intermission, and that show is what plays after the intermission |
| In a step that names one show, set **Plays** to one particular file | That file plays every time the step comes up; the show's own progress in History doesn't move |
| Channel Settings → Watermark → **Upload…**; and set a fade of 2 seconds with appear and leave times | The uploaded logo is used; it fades in and out |
| Add two timed schedules with no end time and the same start | A warning names both and says which will play |

---

## Windows: areas that needed fixes last time

All of these were fixed and verified on Windows 11. They are the places most likely to regress, so they are worth a look after any change to file or process handling.

| Area | What to look for |
|---|---|
| **Files that are in use** | Windows refuses to replace or delete a file another program has open. Symptoms: the preview stalls every few seconds, an episode ends a second or two early, or the channel log fills with "Permission" errors |
| **Console windows** | Black windows flashing up when a channel starts or changes file. There should be none |
| **Leftover processes** | `ffmpeg.exe` still in Task Manager after Stop, Quit, or killing the app |
| **Text with accents or symbols** | Creating a channel, or saving any form, when a show name contains non-English characters |
| **Subtitles** | A show with a subtitle track set, on a file with an apostrophe in its name, with the media on a different drive from Windows |
| **The dry run (new)** | It copies the channel's database to a temporary folder and deletes it afterwards. Run it several times, and while the channel is live; look for an error, or `tvv-dryrun-` folders left in `%TEMP%` |

Not yet checked on Windows: clicking the tray menu, access from other devices (and the firewall prompt), and the tunnel's process clean-up.

The Windows build includes FFmpeg: `build_windows.bat` copies the `ffmpeg.exe` and `ffprobe.exe` you installed into the program folder, and the built program uses those. Running from source uses the installed one.

---

## Known limits, not failures

- **iPhone fullscreen** uses the phone's own video player, which has a seek bar.
- **A viewer who joins during the first seconds after a channel starts** may see "off air" briefly.
- **Edits made in the last 30 seconds of a file** take effect one item later.
- **FFmpeg older than 6.1** works, with a short hold at each file change; the channel's log says so.
- **The AppImage was built on one current Linux system.** It may not start on a much older distribution.
