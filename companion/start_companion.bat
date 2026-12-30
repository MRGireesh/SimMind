@echo off
rem Starts the Sim Mind companion. Leave its window open while you play The Sims 4.
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get Python 3.10 or newer from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" while installing. Then double-click this file again.
  pause
  exit /b 1
)
py -3 simmind_companion.py
pause
