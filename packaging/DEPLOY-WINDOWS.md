# TVV Man — putting it on a Windows server

How to install TVV Man on the Windows machine that will run your channels, set that machine up to keep them on air by itself, and build the program yourself if you want to.

**How well tested.** TVV Man has run around the clock on a Windows server since October 2026,
with several channels. The three helper scripts in sections 4 and 5 have not been verified, and
Windows builds are tested less than Linux ones. If you are updating a server that is already on
air, read section 6 before anything else.

---

## 1. Get it

**Download** `TVV_Man-windows.zip` from the
[latest release](https://github.com/Corvizard/Tvv-Man/releases/latest) and go on to section 2.
That is all most people need.

**Or build it yourself**, for example to try changes of your own. The program has to be built
on Windows; it can be the server itself or another Windows PC.

1. Install **Python 3.10 or newer** from python.org, ticking "Add python.exe to PATH".
2. Install **FFmpeg 6.1 or newer** and check that `ffmpeg -version` works in a new Command Prompt. The build copies this FFmpeg into the program, so whichever one is installed here is the one the server will use. It needs to be a "static" build (the usual Windows downloads are); the build checks.
3. Get the source: on the repository's GitHub page, **Code → Download ZIP**, and unzip it
   somewhere, for example `C:\TVVMan-source` (or `git clone` it).
4. In a Command Prompt in that folder, run:

   ```
   packaging\build_windows.bat
   ```

It runs the tests, builds the program, adds FFmpeg and the helper scripts, and finishes with:

| Result | What it is |
|---|---|
| `dist\TVV Man\` | The program folder. `TVV Man.exe` is inside. |
| `dist\TVV_Man-windows.zip` | The same folder, zipped: the one file to carry to the server. |

### Or let GitHub build it

No Windows machine is needed for the build itself. The repository has a workflow
(`.github/workflows/build.yml`) that runs this same script on GitHub's Windows runner,
and builds the Linux AppImage on Ubuntu 22.04 as well:

- open the repository's **Actions** tab → **Build the program** → **Run workflow**;
  when it finishes, both files are under the run's **Artifacts**. Leave the tag box empty
  for that, or type a tag (for example `v0.8`) to attach them to that release as well;
- or push a tag (`v0.8.1`, `v0.9`, …): both files are attached to that tag's release.

The workflow installs Python 3.13 and a static GPL FFmpeg, pinned to the 9.0.2 release
(which the build then bundles, with its licence and version recorded; development
"nightly" builds are avoided because one hung channels in production), runs the tests, and stops if any fails. The
result is unsigned, exactly as a local build is, so Smart App Control can still block it
on a target machine. The first run is the real test of the Windows build; a failing step
shows its log on the run's page. The Linux file is built on Ubuntu 22.04 so it runs on
that system's glibc (2.35) and newer.

If attaching to a release fails with a permission error, set **Settings → Actions →
General → Workflow permissions** to **Read and write**, then run it again.

## 2. Install it on the server

1. Copy `TVV_Man-windows.zip` to the server and unzip it. It holds one folder, `TVV Man`; put that where programs live, for example at `C:\TVV Man`. There is nothing else to install: Python and FFmpeg are inside. Edge, which Windows includes, provides the window.
2. Double-click **TVV Man.exe**. The program isn't signed, so the first time Windows may say
   "Windows protected your PC": press **More info**, then **Run anyway**. (If Smart App Control
   blocks it instead, see section 4.)
3. The first time, it asks where to keep your channels. The suggestion is a folder named `TVV Man` in your user folder. Choose somewhere else if you prefer; it should be on a drive that is always there.

Your channels, settings and logs are kept in that data folder, **not** in the program folder. That is what makes updating safe (section 6).

## 3. Bring your channels over (if you have some already)

A channel is a folder. To move one from another machine:

1. With TVV Man closed on both machines, copy the channel's folder (for example `my_channel`) into the server's channels folder. You can leave out its `data\hls` and `data\logs` folders.
2. Start TVV Man. The channel appears.
3. Open the channel's **Settings** and set **Media folder** to where the media is on this machine, for example `D:\Media`. What the channel has already played is kept.
4. Open the channel's **Schedule** and read the sentence under each step, then use **Try it**. Schedules written by earlier versions still work, with one difference: each step that chooses now keeps its own memory of whose turn it is, where there used to be one for the whole channel. Pressing **Save schedule** rewrites the file in the newer form.

To move the whole setup — application settings, accounts, every channel, page and history — it is one folder. [DOCUMENTATION.md §14](../DOCUMENTATION.md#14-backing-up-moving-and-upgrading) lists exactly what to copy.

## 4. Make it look after itself

Four settings turn a PC running TVV Man into a server that comes back by itself after a restart or a power cut.

**Channels that start by themselves.** In each channel's **Settings**, tick **Start this channel whenever TVV Man starts**. If the channel's media is on a drive that appears a little after Windows does, that is allowed for: TVV Man keeps trying for fifteen minutes.

**TVV Man starting with Windows.** In the program folder, double-click **Start with Windows.bat**. From then on TVV Man starts each time you sign in, without opening its window. It sits in the system tray; **Open TVV-Man** there shows the window. **Stop starting with Windows.bat** undoes it.

**Signing in automatically.** The step above runs when you sign in, so for a machine nobody is sitting at, Windows itself has to sign in after a restart. Press Win+R, run `netplwiz`, untick "Users must enter a user name and password to use this computer", and enter the password when asked. (If that box isn't shown, Microsoft's free Autologon tool does the same.) Anyone who can reach the keyboard is then signed in as you, so only do this where the machine is physically yours.

**Staying awake.** In Windows Settings → System → Power, set sleep to **Never**. A sleeping PC broadcasts nothing.

**Windows Update restarts.** Windows restarts itself to finish installing updates, usually overnight. With the settings above, TVV Man and its channels come back by themselves; without them they stay off until someone signs in. Setting **active hours** (Settings → Windows Update → Advanced options) keeps those restarts out of the hours you choose.

**Smart App Control.** The build is not signed, and Windows 11's Smart App Control can block it. It can also block the copies of `TVV Man.exe` that run each channel even when the main window opens; a channel blocked this way says so when you press Start. If that happens, Smart App Control has to be turned off (Windows Security → App & browser control → Smart App Control); read what Microsoft says about turning it off first.

Also worth doing: give the media drive a **fixed drive letter** (Disk Management → Change Drive Letter), so the media folder doesn't move after a restart.

## 5. Let people watch

Choose one, depending on who the viewers are.

**People on your own network.** In TVV Man's **Settings**, set "Who can open the viewer pages" to *Other devices too*, then Quit and start it again. Right-click **Allow viewers through firewall.bat** in the program folder and choose "Run as administrator". Each channel's card then shows a **Your network** link.

**People on the internet, through a Cloudflare Tunnel (optional).** Leave "Who can open the viewer pages" on *This computer only*, and don't run the firewall script: a tunnel connects outwards and needs nothing opened. Put `cloudflared.exe` in the program folder (or install it), then use **Tunnel set-up** in TVV Man: paste your tunnel's token, tick **Start the tunnel whenever TVV Man starts**, and press **Start tunnel**. At Cloudflare, the tunnel's public hostname must point at `http://localhost:8080`, the viewer port, never at the console's port. Then put the hostname in Settings → Public address.

Before inviting an audience:

- **Use a new tunnel token.** Create or rotate it at Cloudflare; don't reuse one that has been stored in files that were shared.
- **Set a data limit per viewer** in each channel's Settings. Every viewer's video goes out over your connection: viewers × limit, plus about 15%, has to fit in your upload speed.
- **Check your provider's terms** on serving video through a tunnel.
- **Decide who may watch.** Viewer pages have no sign-in of their own; anyone with the
  address can watch. [DOCUMENTATION.md §10](../DOCUMENTATION.md#who-can-watch-and-how-to-limit-it)
  shows how to limit them to people you choose with Cloudflare Access.

## 6. Updating a server that is already running

The update replaces the program folder only. Channels, settings, play history and the tunnel token are in the data folder and are not touched. The first time the new version opens a channel it adds what it needs to that channel's database by itself; nothing has to be converted by hand.

**Before you start, so you can go back:**

1. Keep the old program: rename the current `TVV Man` program folder to `TVV Man (previous)` instead of deleting it.
2. With TVV Man quit, copy the data folder (by default `C:\Users\<you>\TVV Man`) somewhere safe. Each channel's `data\hls` and `data\logs` can be left out. The new version adds to the channel databases, and the previous version has not been tried against a database the new one has changed, so this copy is the way back.

**The update:**

1. Download the new `TVV_Man-windows.zip` (section 1). If you build it yourself and the build stops at "Running tests", stop there: nothing has been packaged and the server is untouched. Keep the output.
2. Pick a quiet moment. **Quit TVV-Man** from the tray. Every channel goes off air until step 4.
3. Rename the old program folder as above and put the `TVV Man` folder from the new `TVV_Man-windows.zip` at the same path.
4. Start TVV Man. Channels set to start by themselves come back; start the others.

If **Start with Windows.bat** was used and the program folder's path is the same, nothing else is needed.

**To go back:** Quit TVV Man, put the previous program folder back under its old name, restore the copy of the data folder, and start it.

**In the first half hour, look at:**

| Look at | Should |
|---|---|
| Each channel's card | Running, and the viewer page plays |
| A change from one file to the next | No pause, as before |
| Each channel's **Logs** | "Measured the length of N files" some time after starting (it works through the library in the background; on a large library on hard disks this can take a while and is harmless). No lines saying ERROR |
| A channel with a watermark | The logo where you chose it: on shows only, or on shows and intermissions |
| **Schedule** on a channel | Opens, the sentences read as before, **Try it** gives a list with clock times |
| `tvvman.log` in the data folder | No errors at start-up |

New features (fillers, timed schedules, signing in from a web browser, uploads) do nothing until you use them. `packaging\TESTING.md`, sections 13 and 14, lists what to try, on a test channel first.

## 7. Backing up

Copy the data folder (by default `C:\Users\<you>\TVV Man`) and, if you put it elsewhere, your channels folder. Each channel's `data\hls` and `data\logs` can be left out. The data folder's `.env` file holds your tunnel token: treat a backup that includes it as a secret.

That folder is the whole setup; restoring it, and moving it to another machine, is in [DOCUMENTATION.md §14](../DOCUMENTATION.md#14-backing-up-moving-and-upgrading).

## 8. If something goes wrong

| Where to look | What is there |
|---|---|
| The channel's **Logs** tab | Why a channel stopped, and why each item was chosen |
| `tvvman.log` in the data folder | Messages from TVV Man itself, including which channels it started at launch and why any didn't |
| `tunnel.log` in the data folder | The tunnel's own messages |
| The build's own output | If `build_windows.bat` stops, the last lines say which step and why |

Common first-run problems:

- **The build stops at "Running tests".** The scheduling code misbehaves on this machine. Keep the output; nothing was packaged.
- **The build stops at FFmpeg.** FFmpeg isn't installed, or it is a "shared" build that needs `.dll` files beside it, or what's on PATH is a package manager's small launcher (Chocolatey and Scoop install those). Install a static build, with the folder holding the real `ffmpeg.exe` on PATH.
- **A channel shows "crashed" straight away.** Read the end of its Logs tab. If it mentions FFmpeg, check that `ffmpeg.exe` and `ffprobe.exe` are in the program folder.
- **A channel didn't come back after a restart.** `tvvman.log` has a line for each channel it tried to start. Usually the media drive wasn't there within fifteen minutes, or has a different letter.
- **Another device can't open the viewer page.** Check the Settings choice in section 5, that TVV Man was restarted afterwards, and that the firewall script was run as administrator.

When reporting a problem, the three things that matter are what you did, a screenshot, and the relevant log from the table above.
