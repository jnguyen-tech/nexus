@echo off
REM Nexus model backtest: tries local models on every agent's tasks and
REM prints a scorecard. See docs\MODEL-BACKTEST.md.
REM Examples:
REM   run_backtest.bat --quick
REM   run_backtest.bat --agent striker
REM   run_backtest.bat --models qwen3.5:9b,gemma4:12b
title Nexus model backtest
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (
  echo The hub isn't installed yet. Run install_hub.bat first.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
python backtest\backtest.py %*
pause
