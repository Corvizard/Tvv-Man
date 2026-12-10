# TVV Man

![TVV Man: a channel on air](screenshots/hityesdemo.png)

**Take the reins of your own media station, because people weren't meant to choose what's on.**

**[Download](https://github.com/Corvizard/Tvv-Man/releases/latest)** ·
**[Quickstart](QUICKSTART.md)** · **[Documentation](DOCUMENTATION.md)**

## What is TVV Man?

TVV Man transforms your media library into TV channels, limited only by your own tastes and
creativity. Give yourself as much or as little control over how predictable the content is:
add post-show stingers and watermarks, and schedule time-based running orders and events.
Watch your channels directly on a web page, or run the feeds through tools like OBS to
really take on the role of a broadcaster.

Nothing is on demand: this is no Plex or Jellyfin. All viewing endpoints of a channel sees the same
moment at the same time.

## Features

- **Channels from folders.** Point it at a folder of shows; each channel picks its own.
- **Schedules your way.** A running order that loops forever, or timed schedules that
  follow the clock, with events at set times.
- **Broadcast touches.** Intermissions, bumpers and post-show stingers, fillers that pad
  to the hour, countdowns, and a timed watermark.
- **It remembers.** Play history per channel, with per-show repeat rules.
- **One console for everything.** Start, stop, skip, rescan, edit schedules, read logs and
  history, try a schedule with the dry run.
- **Watch anywhere.** Each channel has its own viewer page; its stream address works in
  OBS, VLC and similar.
- **Optional extras.** Browser sign-in with accounts and per-channel permissions, hardware
  encoding, RTMP/SRT output, Cloudflare Tunnel for watching away from home.
- **Linux and Windows.** AppImage, Windows zip, or from source.

## Screenshots

| | |
|---|---|
| ![The console](screenshots/console.png) The console: every channel in one place | ![Schedule editor](screenshots/schedule-editor.png) The schedule editor |
| ![Dry run](screenshots/dry-run.png) Dry run: see what would play before going on air | ![Play history](screenshots/history.png) Play history: what has aired and whose turn is next |
| ![A customised viewer page](screenshots/hityesdemoHXH.png) A viewer page with its own logo, tagline and watermark | ![The same page, later](screenshots/hityesdemoDBZ.png) The same channel, later in its running order |
| ![In OBS](screenshots/obs.png) A channel as a Media Source in OBS, with watermark layers on top | |

## Quick start

1. **Get it.** Download the AppImage (Linux) or zip (Windows) from
   [Releases](https://github.com/Corvizard/Tvv-Man/releases/latest), or run from source.
2. **Arrange your media.** One folder, one sub-folder per show:
   ```
   Media/
   ├── Show_One/
   │   ├── S01E01.mkv
   │   └── S01E02.mkv
   └── Show_Two/
   ```
3. **Start TVV Man**, press **New channel**, browse to your media folder, tick shows,
   **Create channel**.
4. Press **Start**, then **Preview**. You're on air.

Full walkthrough: [QUICKSTART.md](QUICKSTART.md).

## Requirements

- **FFmpeg** 6.1 or newer. Included in the Windows zip; install it yourself for the
  AppImage or source.
- **Python 3.10+**, only when running from source.
- Optional: a Chrome-family browser, so TVV Man opens in its own window.

## Documentation

| I want to… | Read |
|---|---|
| Get one channel on air | [QUICKSTART.md](QUICKSTART.md) |
| Learn everything the program does | [DOCUMENTATION.md](DOCUMENTATION.md) |
| Edit schedules and settings as text | [CONFIGURATION.md](CONFIGURATION.md) |
| Run it unattended on Windows | [packaging/DEPLOY-WINDOWS.md](packaging/DEPLOY-WINDOWS.md) |
| Install it properly on Linux | [packaging/DEPLOY-LINUX.md](packaging/DEPLOY-LINUX.md) |
| Use a channel in OBS | [DOCUMENTATION.md §8](DOCUMENTATION.md#using-a-channel-in-obs-optional) |
| Watch my channels away from home | [DOCUMENTATION.md §10](DOCUMENTATION.md#10-watching-away-from-home-optional) |
| Move my setup or upgrade | [DOCUMENTATION.md §14](DOCUMENTATION.md#14-backing-up-moving-and-upgrading) |
| Fix a problem | [DOCUMENTATION.md §15](DOCUMENTATION.md#15-troubleshooting) |

## Project status

The project was recently revived and has been in this pseudo-final state for about three
months, running on my server without major issues and without me wanting more features. I hope
that more users will show me what the app could improve on and expose edge cases that need
addressing. Right now, the only feature I'm thinking about is how best to add more
conditions for choosing programmes or files.

Subtitles have been the most problematic part, and a few specificfiles have consistently
skipped on my setup; I hope more cases like these can be identified.

Logo and other general project art, plus an explainer video, are my current priorities!

## Why I built it

TVV Man is the end result of an ambition to restore the elements of broadcast television
while giving full control to the user. I wanted to bring back the magic of turning on the TV
and not knowing what to expect. I was reminded how different TV channels had their own
unique feel and aesthetic, and how the content and scheduling matched it near perfectly. I
missed not wanting to watch a show on one channel, so flipping to another. I missed having
nothing on TV to watch, so going off to do something else entirely. I wanted to have my own
TV station, and I wanted it running on my own computer!

<details>
<summary>Further ramblings</summary>

I sat on this idea for almost a year, with the entire basic design of a scheduler, a content
database, and how each system would programmatically interact with the others. But I just
didn't know how to start actually programming it. Eventually, and reluctantly, I decided to
bring the task to AI and see if it could point me in the right direction.

That turned into me asking for examples, which turned into it programming the whole thing.
I won't take any credit for the code, just the idea and design philosophy.

</details>

Whatever anyone may do with this program, I hope you use it to enrich your life rather than
fall victim to the attention economy.

The name TVV Man means something very specific to me, and I hope whatever it means to you is
just as awesome.

## How it was made

**AI disclaimer!** TVV Man was programmed almost entirely with Claude Code (with a little
ChatGPT at the very start), lots of thinking, and even more testing. I am no programmer and
will never claim to be! I designed the base of the project and its architecture myself.

Development started at the beginning of 2026, with a few hiatuses and a complete
overhaul halfway through the year. The program is covered by over 150 automated tests, and
it has run around the clock on my own server for the last three months, apart from
maintenance.

The current app icon was generated automatically as a placeholder; I will be creating my own
art assets in time.

## Contributing and support

Questions and bug reports: [GitHub Issues](https://github.com/Corvizard/Tvv-Man/issues).
See [CONTRIBUTING.md](CONTRIBUTING.md) for what to include.

**Found a security problem?** Please report it privately, not as an issue: see
[SECURITY.md](SECURITY.md). Reports are very welcome.

I mostly want feedback on any issues or bugs you run into. My idea of what the app should or
shouldn't include is very fickle, so I can't promise to take most suggestions, but you are
more than welcome to make them! I'm not exactly a GitHub veteran, so apologies if I fumble
repository etiquette. Please feel free to mention suggestions or bugs, and I will work to
resolve or implement them as I see fit. Pull requests are read, but I don't promise to
accept outside changes; please open an issue first for anything larger than a small fix.

## Credits

- **Idea, design and maintenance:** Corvizard
- **Programming:** Claude
- Built on [FFmpeg](https://ffmpeg.org/), [hls.js](https://github.com/video-dev/hls.js),
  Flask and Waitress.

Shout-out to whoever came up with FamJams, and to my loved ones for being a great viewer base
to test the application.

## Licence

MIT; see [LICENSE](LICENSE). Third-party parts keep their own licences: hls.js
(Apache-2.0), DejaVu Sans (Bitstream Vera licence), and in the packaged builds Python and
its packages and, in the Windows build, FFmpeg (GPLv3). Details:
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

TVV Man is meant for watching your own, legally owned media. You are responsible for
having the rights to anything you stream, especially if anyone outside your home can watch
it.

Screenshots in this repository may show third-party content such as films, series or
artwork. That content belongs to its owners, is not covered by TVV Man's licence, and appears
only to show the program working.
