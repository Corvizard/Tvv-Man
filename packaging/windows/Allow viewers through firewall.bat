@echo off
rem =============================================================================
rem Allow viewers through firewall - let other devices reach the viewer pages
rem =============================================================================
rem ONLY NEEDED if people watch directly over your network (TVV Man's Settings:
rem "Who can open the viewer pages" = "Other devices too"). NOT needed when the
rem public comes in through the tunnel: that connects outwards and needs no
rem opening at all.
rem
rem Right-click this file and choose "Run as administrator".
rem
rem It opens ONE port, for the viewer pages (8080 unless you changed it in
rem Settings: pass the number, e.g.  "Allow viewers through firewall.bat" 8085).
rem The console's port is never opened: it controls everything.
rem
rem To undo:  netsh advfirewall firewall delete rule name="TVV Man viewers"
setlocal
set PORT=%1
if "%PORT%"=="" set PORT=8080
netsh advfirewall firewall delete rule name="TVV Man viewers" >nul 2>nul
netsh advfirewall firewall add rule name="TVV Man viewers" dir=in action=allow protocol=TCP localport=%PORT% profile=private,domain
if errorlevel 1 ( echo. & echo That needs administrator rights: right-click the file, "Run as administrator". & pause & exit /b 1 )
echo.
echo Done. Devices on your private network can reach the viewer pages on port %PORT%.
pause
