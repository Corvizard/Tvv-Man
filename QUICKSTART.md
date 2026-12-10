# TVV Man — Quickstart

TVV Man turns a folder of video files into TV channels that run by themselves: shows, intermissions, a schedule that loops forever, and a web page to watch each channel on.

This page gets one channel on air. Everything else is in [DOCUMENTATION.md](DOCUMENTATION.md).

---

## 1. What you need

| | |
|---|---|
| **TVV Man** | From the [latest release](https://github.com/Corvizard/Tvv-Man/releases/latest): `TVV_Man-x86_64.AppImage` for Linux, `TVV_Man-windows.zip` for Windows |
| **FFmpeg** | Linux: install it from your distribution's packages, so that typing `ffmpeg -version` in a terminal works. 6.1 or newer is recommended. Windows: nothing to do, the zip includes it. |
| **A Chrome-family browser** (optional) | Chrome, Chromium, Brave or Edge. TVV Man uses it for its own window. Without one, TVV Man opens as a tab in your usual browser. Windows always has Edge. |

Python is only needed to run TVV Man from source (3.10 or newer); the downloads contain it.
For a machine that should run channels unattended, see
[packaging/DEPLOY-LINUX.md](packaging/DEPLOY-LINUX.md) or
[packaging/DEPLOY-WINDOWS.md](packaging/DEPLOY-WINDOWS.md).

## 2. Arrange your media

One folder holds everything. Inside it, each show is a folder of video files:

```
Media/
├── Show_One/
│   ├── S01E01.mkv
│   └── S01E02.mkv
├── Show_Two/
│   └── ...
└── intermissions/            (optional)
    └── short/
        └── bumpers/
            └── clip.mp4
```

Episodes go directly inside the show's folder, not in season sub-folders. More detail: [Media folder](DOCUMENTATION.md#3-media-folder).

## 3. Install and start

**Linux** (`TVV_Man-x86_64.AppImage`): there is nothing to install. Make it executable and
start it:

```bash
chmod +x TVV_Man-x86_64.AppImage
./TVV_Man-x86_64.AppImage
```

**Windows** (`TVV_Man-windows.zip`): unzip it somewhere permanent. It holds one folder,
`TVV Man`; double-click **TVV Man.exe** inside it. The program isn't signed, so the first time Windows may say "Windows
protected your PC": press **More info**, then **Run anyway**.

**From source** (any system with Python 3.10 or newer), in the TVV Man folder:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python tvvman.py
```

On Windows the same is `py -3 -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt`
and `.venv\Scripts\python tvvman.py`.

The first time, TVV Man asks where to keep your channels; the suggested folder is fine. It opens in its own window and puts an icon in the system tray. Closing the window leaves it running in the tray; **Quit** stops everything.

On Linux, to add TVV Man to your application menu, run it once with `--install-shortcut` added to the command.

## 4. Create a channel

1. Press **New channel**.
2. Give it a name (lowercase letters, numbers, `-` or `_`).
3. Press **Browse**, go to your media folder, then press **Find shows**.
4. Tick the shows you want on this channel and press **Create channel**.

The schedule editor opens. The starter schedule plays your shows in random rotation with an intermission between episodes. Change it now or later, then press **Save schedule**.

## 5. Go on air

On the channel's card, press **Start**, then **Preview** to watch it right there. The card also lists the channel's links; **This computer** is its viewer page.

That's a running channel. It keeps going until you press **Stop** or quit TVV Man, and it remembers what it has played.

---

## 6. Headless (a machine with no screen)

The same program runs without its own window; the console is then a web page.

**Start it** with `--no-window`:

```bash
./TVV_Man-x86_64.AppImage --no-window
# or, from source:
.venv/bin/python tvvman.py --no-window
```

**Open the console.** By default it listens only on that machine. From your own computer,
forward the port over SSH:

```bash
ssh -L 9090:127.0.0.1:9090 you@server
```

then open <http://localhost:9090>. The first-run question and every setting are there.

To open the console directly from other computers on your network instead:

1. Through the SSH forward above, open **Settings**, create an administrator account and
   turn on **Allow signing in from a web browser**.
2. Start TVV Man with `CONSOLE_HOST=0.0.0.0` set (for a service, add
   `Environment=CONSOLE_HOST=0.0.0.0` to the unit).
3. Open `http://<the server's address>:9090` and sign in.

Without signing in, other devices are refused: the console can change everything, including
what the server runs. Never expose its port to the internet. On your network the password travels
unencrypted (plain `http://`): on a network you don't fully trust, use the SSH forward
instead.

**Let people watch.** In **Settings**, set **Who can open the viewer pages** to *other
devices too* (or start with `VIEWER_HOST=0.0.0.0`). Viewer pages are then at
`http://server:8080/<channel>/`.

**Keep it running.** Tick **Start this channel whenever TVV Man starts** in each channel's
settings, and start TVV Man at boot with a systemd user service or your desktop's autostart.
Both are in [packaging/DEPLOY-LINUX.md](packaging/DEPLOY-LINUX.md).

---

## Where to go next

| I want to… | See |
|---|---|
| Change what plays and in what order | [The schedule](DOCUMENTATION.md#5-the-schedule) |
| Add black between programmes, a logo, or change picture quality | [Channel settings](DOCUMENTATION.md#7-channel-settings) |
| Change the title, description and look of the viewer page | [Viewer pages](DOCUMENTATION.md#8-viewer-pages) |
| Watch from a phone or TV on my network | [Application settings](DOCUMENTATION.md#9-application-settings) |
| Watch your channels away from home (optional) | [Watching away from home](DOCUMENTATION.md#10-watching-away-from-home-optional) |
| Fix something that isn't working | [Troubleshooting](DOCUMENTATION.md#15-troubleshooting) |
| Move my channels to another machine, or a new version | [Backing up, moving and upgrading](DOCUMENTATION.md#14-backing-up-moving-and-upgrading) |
| Edit a schedule, a channel or a page as text | [Text configuration](CONFIGURATION.md) |
