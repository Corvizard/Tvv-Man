@echo off
rem =============================================================================
rem build_windows.bat - package TVV Man as a Windows program
rem =============================================================================
rem
rem STATUS: builds from this script have run in production on Windows 11
rem (Python 3.13, FFmpeg 9) since 2026-10-06; the 2026-10-13 build ran for a
rem month. Changes after that build have not run in a built program yet.
rem The tests in step 1 are the first line of defence.
rem
rem Makes  dist\TVV Man\TVV Man.exe  plus the files it needs beside it,
rem and  dist\TVV_Man-windows.zip  holding that whole folder, ready to copy
rem to another machine. See packaging\DEPLOY-WINDOWS.md for what to do with it.
rem
rem In order, it: runs the tests, builds the program, puts FFmpeg and the
rem helper scripts beside it, and zips the result. It stops at the first
rem step that fails.
rem
rem RUN IT ON WINDOWS, from anywhere:
rem
rem     packaging\build_windows.bat
rem
rem It needs Python 3.10 or newer installed (python.org installer, with the
rem "py" launcher). It creates .venv and installs the packages itself.
rem
rem FFMPEG IS INCLUDED: ffmpeg.exe and ffprobe.exe are copied from THIS
rem machine (wherever "where ffmpeg" finds them) into the program's folder,
rem and the program uses those in preference to anything on the target
rem machine. So install the FFmpeg you want shipped (6.1 or newer) here
rem first. It must be a "static" build, where each is a single .exe with no
rem .dll files beside it; the common Windows builds are.
rem   If you pass the result on to other people: FFmpeg has its own licence
rem (GPL or LGPL depending on the build). Keep the licence file that came
rem with your FFmpeg alongside it.
rem
rem NOT INSIDE THE BUILD (the target machine must have it):
rem   - Edge, Chrome or Brave, for the app window. Edge ships with Windows.
rem
rem WHY A FOLDER AND NOT ONE .exe: each channel is run by starting TVV Man.exe
rem again (with --engine). A one-file build unpacks itself to a temporary
rem folder on every start, which would make starting a channel slow.

setlocal
cd /d "%~dp0.."

rem Its own environment, .venv-win: a .venv copied over with the project from
rem Linux has bin\ where Windows needs Scripts\ and can't be used here.
rem Without the "py" launcher, "uv" (https://docs.astral.sh/uv) can supply Python.
set VENV=.venv-win
if not exist %VENV%\Scripts\python.exe (
    py -3 -m venv %VENV% 2>nul || uv venv --seed %VENV% || goto :failed
)
%VENV%\Scripts\python -m pip install -q -r requirements.txt "pyinstaller>=6.10,<7" || goto :failed

if not exist build mkdir build

rem --- 1. Tests ---------------------------------------------------------------
rem The scheduling rules, checked without media or FFmpeg. A failure here means
rem this copy of the code misbehaves on this machine: don't ship it.
echo Running tests...
%VENV%\Scripts\python -X utf8 -m unittest discover tests || goto :failed

rem --- 2. Build ---------------------------------------------------------------

rem The program's icon, drawn by the same code that draws the tray icon.
%VENV%\Scripts\python -c "import tvvman; tvvman.tray_image().save(r'build\tvvman.ico', sizes=[(16,16),(32,32),(48,48),(64,64)])" || goto :failed

rem --noconsole        no black console window behind the app.
rem --add-data A;B     files TVV Man reads at run time (note ';' on Windows,
rem                    where the Linux script uses ':'). The engine goes in as
rem                    plain files because a channel runs it as a script.
rem --hidden-import    modules PyInstaller can't see are needed: the engine's
rem                    imports and the Windows tray backend.
rem --python-option    "X utf8": read and write text as UTF-8, as on Linux.
rem                    Windows would otherwise use its legacy code page, which
rem                    can't hold the characters in the files TVV Man writes.
%VENV%\Scripts\python -m PyInstaller --noconfirm --clean --onedir --noconsole --name "TVV Man" ^
    --icon "%CD%\build\tvvman.ico" ^
    --python-option "X utf8" ^
    --distpath dist --workpath build\tvvman-win --specpath build ^
    --add-data "%CD%\console.html;." ^
    --add-data "%CD%\viewer.html;." ^
    --add-data "%CD%\engine\*.py;engine" ^
    --add-data "%CD%\engine\hls.min.js;engine" ^
    --add-data "%CD%\engine\DejaVuSans-Bold.ttf;engine" ^
    --hidden-import sqlite3 --hidden-import random --hidden-import tempfile ^
    --hidden-import math --hidden-import runpy --hidden-import yaml ^
    --hidden-import pystray._win32 ^
    --collect-submodules waitress ^
    --exclude-module numpy --exclude-module cryptography --exclude-module tkinter ^
    tvvman.py || goto :failed

rem --- 3. FFmpeg, beside the program -------------------------------------------
rem "where" lists every match; the first is the one that would run.
set FFMPEG=
for /f "delims=" %%F in ('where ffmpeg 2^>nul') do if not defined FFMPEG set "FFMPEG=%%F"
set FFPROBE=
for /f "delims=" %%F in ('where ffprobe 2^>nul') do if not defined FFPROBE set "FFPROBE=%%F"
if not defined FFMPEG  ( echo FFmpeg was not found on this machine - install it, then build again. & goto :failed )
if not defined FFPROBE ( echo ffprobe was not found on this machine - install FFmpeg, then build again. & goto :failed )
copy /y "%FFMPEG%"  "dist\TVV Man\ffmpeg.exe"  >nul || goto :failed
copy /y "%FFPROBE%" "dist\TVV Man\ffprobe.exe" >nul || goto :failed
rem Package managers such as Chocolatey and Scoop put a small launcher on PATH
rem that only works on this machine. A real static ffmpeg.exe is tens of MB.
for %%S in ("dist\TVV Man\ffmpeg.exe") do if %%~zS LSS 5000000 ( echo "%FFMPEG%" is a launcher, not FFmpeg itself - put the folder holding the real ffmpeg.exe first on PATH, then build again. & goto :failed )
rem Prove the copies run on their own (a "shared" build would be missing its .dll files).
"dist\TVV Man\ffmpeg.exe" -hide_banner -version >nul 2>nul || ( echo The copied ffmpeg.exe does not run on its own - a static FFmpeg build is needed. & goto :failed )
"dist\TVV Man\ffprobe.exe" -hide_banner -version >nul 2>nul || ( echo The copied ffprobe.exe does not run on its own - a static FFmpeg build is needed. & goto :failed )

rem Every licence the build must carry, including FFmpeg's (GPLv3) with the exact
rem version bundled: see packaging\collect_licenses.py.
%VENV%\Scripts\python packaging\collect_licenses.py "dist\TVV Man" --ffmpeg "dist\TVV Man\ffmpeg.exe" || goto :failed

rem --- 4. Helper scripts and notes --------------------------------------------
copy /y packaging\windows\*.bat "dist\TVV Man\" >nul || goto :failed
copy /y packaging\DEPLOY-WINDOWS.md "dist\TVV Man\" >nul
copy /y QUICKSTART.md "dist\TVV Man\" >nul
copy /y DOCUMENTATION.md "dist\TVV Man\" >nul

rem --- 5. One file to carry -----------------------------------------------------
if exist dist\TVV_Man-windows.zip del dist\TVV_Man-windows.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\TVV Man' -DestinationPath 'dist\TVV_Man-windows.zip'" || goto :failed

echo.
echo Built:  dist\TVV Man\TVV Man.exe
echo Zipped: dist\TVV_Man-windows.zip   (copy this to the server; see DEPLOY-WINDOWS.md inside it)
echo FFmpeg included from: %FFMPEG%
echo Channels and settings are kept in "%%USERPROFILE%%\TVV Man" on the machine it runs on.
echo If something goes wrong at start-up, messages are in "%%USERPROFILE%%\TVV Man\tvvman.log".
exit /b 0

:failed
echo.
echo Build failed - see the messages above.
exit /b 1
