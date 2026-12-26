@echo off
setlocal
cd /d "%~dp0"

".venv\Scripts\python.exe" "shotask.py"
set "EXITCODE=%ERRORLEVEL%"
echo.
echo ShotAsk exited. Exit code: %EXITCODE%
echo Copy the error text above when asking for help. Do not include your API key.
pause
