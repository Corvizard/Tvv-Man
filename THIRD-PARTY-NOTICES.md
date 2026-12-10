# Third-party notices

TVV Man itself is under the MIT licence (`LICENSE`). It includes, or its builds include,
the following work by others, each under its own licence. Full texts are in `licenses/`;
a packaged build carries everything below in its own `licenses/` folder, including the
licence files of every bundled Python package.

## In the source code

| Component | File | Licence | Copyright |
|-----------|------|---------|-----------|
| hls.js 1.7.3 | `engine/hls.min.js` | Apache-2.0 (`licenses/Apache-2.0.txt`) | Copyright (c) 2017 Dailymotion; parts from mux.js, Copyright Brightcove, Inc. |
| DejaVu Sans Bold | `engine/DejaVuSans-Bold.ttf` | Bitstream Vera Fonts licence; DejaVu changes public domain (`licenses/DejaVu-Fonts.txt`) | Copyright (c) 2003 Bitstream, Inc.; glyphs from Arev fonts Copyright (c) 2006 Tavmjong Bah |

hls.js is distributed unmodified (minified, as released). The font is distributed
unmodified under its original name.

## In the packaged builds (AppImage and Windows)

| Component | Licence |
|-----------|---------|
| Python | Python Software Foundation License |
| Flask, Werkzeug, Jinja2, MarkupSafe, itsdangerous, click | BSD-3-Clause |
| blinker, PyYAML, six | MIT |
| waitress | Zope Public License 2.1 |
| Pillow | MIT-CMU |
| pystray | LGPL-3.0 (`licenses/LGPL-3.0.txt`) |
| python-xlib (Linux build) | LGPL-2.1 or later |

pystray and python-xlib are used unmodified, as separate modules loaded at run time. Their
source is available from https://github.com/moses-palmer/pystray and
https://github.com/python-xlib/python-xlib.

## FFmpeg (Windows build only)

The Windows build includes `ffmpeg.exe` and `ffprobe.exe` from the FFmpeg project
(https://ffmpeg.org), built with GPL components and therefore licensed under the GNU
General Public License version 3 (`licenses/GPL-3.0.txt`). They are separate programs
that TVV Man starts; they are not part of TVV Man and not under its licence. The exact
version and build configuration is recorded in the build's `licenses/FFMPEG.txt`, with
where to obtain the corresponding source. On Linux, TVV Man uses the system's FFmpeg and
does not include it.
