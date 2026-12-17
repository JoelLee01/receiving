@echo off
setlocal EnableExtensions
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall-autostart.ps1"
set "ERR=%ERRORLEVEL%"
echo.
pause
exit /b %ERR%
