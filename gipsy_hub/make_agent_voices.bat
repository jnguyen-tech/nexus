@echo off
REM Each Nexus agent says a line in every voice made for it, then the folder opens.
REM The first run downloads the new Piper voices (about 60 MB each).
title Nexus agent voices
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python voice_samples.py agents
pause
