@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
  echo [ShotAsk] .venv\Scripts\pythonw.exe not found.
  echo Please create the virtual environment and install requirements first.
  pause
  exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" "shotask.py"
