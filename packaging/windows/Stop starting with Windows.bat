@echo off
rem Removes the task added by "Start with Windows.bat". TVV Man itself, your
rem channels and your settings are not touched.
schtasks /Delete /TN "TVV Man" /F
echo.
pause
