@echo off
setlocal
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_autostart.ps1"
echo.
echo If it printed "Installed autostart shortcut", autostart is ready.
pause
