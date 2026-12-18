@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo Applying Local Agent patch (storage will NOT be modified)...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0apply-agent-patch.ps1"
set ERR=%ERRORLEVEL%
if not %ERR%==0 (
  echo.
  echo Patch failed with code %ERR%
  pause
  exit /b %ERR%
)
echo.
echo Patch finished.
pause
exit /b 0
