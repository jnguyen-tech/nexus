@echo off
REM Stops the Nexus hub from starting by itself at login.
REM (It removes the "Nexus Hub" shortcut that autostart_on.bat made.)
REM The hub keeps running until you log out; use stop_hub.bat to stop it now.
set LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Nexus Hub.lnk
if exist "%LNK%" (
  del "%LNK%"
  echo Done. The hub won't start at login any more.
) else (
  echo Auto-start was already off.
)
pause
