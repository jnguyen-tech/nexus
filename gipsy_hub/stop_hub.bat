@echo off
REM Stops the Nexus hub, even a hidden one with no window.
REM It finds the program listening on port 8765 and closes it.
set FOUND=
for /f "tokens=5" %%p in ('netstat -ano ^| findstr LISTENING ^| findstr /r /c:":8765 "') do (
  set FOUND=1
  echo Stopping the hub, process %%p ...
  taskkill /PID %%p /F >nul
)
if not defined FOUND echo The hub wasn't running.
pause
