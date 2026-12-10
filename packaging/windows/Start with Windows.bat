@echo off
rem =============================================================================
rem Start with Windows - make TVV Man start by itself when you sign in
rem =============================================================================
rem Double-click this once, from the TVV Man program folder. It adds a task to
rem Windows' Task Scheduler that starts TVV Man each time THIS user signs in.
rem TVV Man then starts every channel set to "Start this channel whenever TVV
rem Man starts", and the tunnel if that is set to start too.
rem
rem It starts without opening the window; TVV Man sits in the system tray, and
rem "Open TVV Man" there (or running TVV Man.exe again) shows the window.
rem
rem For a machine that should come back after a power cut with nobody there,
rem also turn on automatic sign-in for this user (see DEPLOY-WINDOWS.md).
rem
rem To undo: run "Stop starting with Windows.bat".
setlocal
set "EXE=%~dp0TVV Man.exe"
if not exist "%EXE%" ( echo "TVV Man.exe" is not in this folder: %~dp0 & pause & exit /b 1 )
schtasks /Create /TN "TVV Man" /TR "\"%EXE%\" --no-window" /SC ONLOGON /RL LIMITED /F
if errorlevel 1 ( echo. & echo Could not create the task. & pause & exit /b 1 )
echo.
echo Done. TVV Man will start when %USERNAME% signs in.
pause
