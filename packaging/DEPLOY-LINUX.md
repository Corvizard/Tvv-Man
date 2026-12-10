# TVV Man — putting it on a Linux machine

How to install the AppImage on the machine that will run your channels, start it at login
(or without a screen), and keep your channels safe when you update.

---

## 1. What you need

- **FFmpeg 6.1 or newer** on the PATH (`ffmpeg -version` should work). The AppImage
  contains Python and everything else TVV Man needs.
- A **Chrome-family browser** is optional. With one, TVV Man opens in its own window; it
  uses the browser's picture-in-picture and keeps the window on top. Without one it opens
  in your normal browser.
- About 1 GB of free space for the program, plus whatever the channels produce.

You do not need to install Python when you use the AppImage. Python 3.10+ is only needed
when running from source.

---

## 2. Install the AppImage

1. Download `TVV_Man-x86_64.AppImage` from the
   [latest release](https://github.com/Corvizard/Tvv-Man/releases/latest) and put it somewhere permanent, for example
   `~/Applications/TVV_Man-x86_64.AppImage`. The file is the whole program: replacing it
   later is the whole update.
2. Make it executable and run it once:

   ```bash
   chmod +x ~/Applications/TVV_Man-x86_64.AppImage
   ~/Applications/TVV_Man-x86_64.AppImage
   ```

3. The first start asks where to keep your channels. Everything of yours — channel
   folders, `settings.json`, the tunnel token, logs — goes in a folder named `TVV Man` in
   your home folder. Your video files stay where they are. To put the data somewhere else,
   set `TVVMAN_HOME` before starting:

   ```bash
   TVVMAN_HOME=/srv/tvvman ~/Applications/TVV_Man-x86_64.AppImage
   ```

The tray icon is optional. On a desktop without it, closing the window quits TVV Man; with
channels on air it keeps running, and starting it again brings the window back.

**Install a menu entry** (optional): `TVV_Man-x86_64.AppImage --install-shortcut`.

An AppImage attached to a release is built on Ubuntu 22.04, so it runs on that system's
glibc (2.35) and newer. If you build your own with `packaging/build_appimage.sh`, build it
on the oldest Linux you want to support: the AppImage uses the system's glibc, not one
bundled inside it.

---

## 3. Start it by itself

### With a desktop session (starts when you log in)

Create `~/.config/autostart/tvvman.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=TVV Man
Exec=/home/YOURNAME/Applications/TVV_Man-x86_64.AppImage
X-GNOME-Autostart-enabled=true
```

Replace `YOURNAME`. The window opens when you log in.

### Without a screen (a server, or start at boot)

Run the console without a window. By default it listens only on that machine, so from your
own computer forward the port over SSH and open <http://localhost:9090>:

```bash
ssh -L 9090:127.0.0.1:9090 you@server
```

To open the console directly from other computers on your network instead, first create an
administrator account and turn on **Allow signing in from a web browser** (Settings, through
the SSH forward), then add `Environment=CONSOLE_HOST=0.0.0.0` to the service below. Other
devices must sign in; without that setting they are refused. Never expose the console's port
to the internet.

A systemd **user** service does this:

```ini
# ~/.config/systemd/user/tvvman.service
[Unit]
Description=TVV Man
After=network-online.target

[Service]
ExecStart=/home/YOURNAME/Applications/TVV_Man-x86_64.AppImage --no-window
Restart=on-failure
RestartSec=5
# Other devices on the network, after turning on web sign-in:
# Environment=CONSOLE_HOST=0.0.0.0

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now tvvman
```

A user service starts when you log in. To keep it running after logout and start it at
boot (where permitted), run once as your user:

```bash
loginctl enable-linger "$USER"
```

Logs: `journalctl --user -u tvvman -f`. TVV Man's own log is `tvvman.log` in the data
folder.

Channels that should come back after a restart have `AUTOSTART=yes` in their settings
(Channel settings → **Start this channel whenever TVV Man starts**).

---

## 4. Backups

Everything that matters is in the data folder (`~/TVV Man` unless you set `TVVMAN_HOME`).
Stop TVV Man first, then copy the folder. Each channel's `data/hls` and `data/logs` can be
left out: they are regenerated and can be large. The rest — `shows.yaml`, `.env`,
`page.json`, `staging.db`, `settings.json`, `users.json` — is the channel.

```bash
systemctl --user stop tvvman
cp -a "$HOME/TVV Man" "$HOME/tvvman-backup-$(date +%F)"
systemctl --user start tvvman
```

To restore, stop TVV Man and copy the folder back under the same name.

That folder is the whole setup, and the same copy moves it to another machine. The full
list of what is inside, and what can be left out, is in
[DOCUMENTATION.md §14](../DOCUMENTATION.md#14-backing-up-moving-and-upgrading).

---

## 5. Updating

1. Stop TVV Man and make a backup (section 4).
2. Replace the AppImage with the new one, keeping the same file name.
3. Start it again.

The data folder is not touched. Each channel's database is upgraded by the new version
the first time that channel starts; there is no separate step. The previous AppImage plus
the backup is the way back if something is wrong.

---

## 6. If something goes wrong

- **It does not start:** run it in a terminal and read the message. The AppImage needs
  FFmpeg on the PATH; `ffmpeg -version` should print a version. If it can't mount itself
  (a message about FUSE), install your distribution's `fuse3` package, or add
  `--appimage-extract-and-run` to the command (also in the service's `ExecStart`).
- **No viewer page:** the viewer port is 8080 by default. Check **Who can open the viewer
  pages** in the application's Settings: *This computer only*, or *Other devices too* for the
  rest of the network (`viewer_host` in `settings.json`; restart TVV Man after changing it).
- **A channel will not start:** open its **Logs** tab. The most common cause is a media
  folder that is not mounted.
- **The window will not open:** another copy may be starting. Its console is at
  `http://localhost:9090`.

The full troubleshooting list is in [DOCUMENTATION.md](../DOCUMENTATION.md) §15.

---

## 7. Running from source instead

For development, or where an AppImage cannot run:

```bash
sudo apt install ffmpeg        # or your distribution's package
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python tvvman.py
```

Run from source, the data folder is the project folder unless `TVVMAN_HOME` is set. Use a
scratch home when trying things out:

```bash
TVVMAN_HOME=/tmp/tvv-scratch CONSOLE_PORT=9191 VIEWER_PORT=8181 .venv/bin/python tvvman.py --no-window
```
