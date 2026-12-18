@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Dongdaemun Agent Patch
echo.
echo ========================================
echo  Dongdaemun Local Agent Patch
echo  (storage / learning data NOT touched)
echo ========================================
echo.
echo Folder:
echo %CD%
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0apply-agent-patch.ps1"
set ERR=%ERRORLEVEL%
echo.
if not "%ERR%"=="0" (
  echo [FAILED] Patch exit code %ERR%
  echo Take a photo of this window and send it.
) else (
  echo [OK] Patch finished.
)
echo.
echo Press any key to close...
pause >nul
exit /b %ERR%
