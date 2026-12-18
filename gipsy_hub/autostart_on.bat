@echo off
REM Makes the Nexus hub start by itself, hidden, every time you log in to Windows.
REM
REM How: it puts a shortcut called "Nexus Hub" in your Startup folder
REM (the folder Windows opens programs from at login). The shortcut runs
REM start_hub_hidden.vbs, which starts the hub with no window.
REM No admin needed. Undo it any time with autostart_off.bat.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo The hub isn't installed in this folder yet. Run install_hub.bat first.
  pause
  exit /b 1
)
echo Adding "Nexus Hub" to your Startup folder ...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $q=[char]34; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Nexus Hub.lnk'); $s.TargetPath=$env:WINDIR + '\System32\wscript.exe'; $s.Arguments=$q + '%~dp0start_hub_hidden.vbs' + $q; $s.WorkingDirectory='%~dp0'; $s.Description='Starts the Nexus hub hidden at login'; $s.Save()" || goto :fail
echo Starting the hub now too (hidden) ...
wscript.exe "%~dp0start_hub_hidden.vbs"
echo.
echo Done. The hub now starts on its own when you log in.
echo Check it: open http://127.0.0.1:8765/api/health in a browser in a few seconds.
echo Its messages go to hub.log in this folder.
pause
exit /b 0
:fail
echo Something went wrong. Copy the error above and send it to Claude.
pause
exit /b 1
