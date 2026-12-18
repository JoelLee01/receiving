@echo off
setlocal EnableExtensions
title Repair Dongdaemun Setup extract
cd /d "%~dp0"
echo.
echo ========================================
echo  Repair Setup extract / Agent payload
echo ========================================
echo.

REM Prefer long-path safe FIX-AGENT-NOW when shipped next to this cmd
if exist "%~dp0FIX-AGENT-NOW.cmd" (
  echo Using FIX-AGENT-NOW.cmd (robocopy / long-path)…
  call "%~dp0FIX-AGENT-NOW.cmd"
  exit /b %ERRORLEVEL%
)
if exist "%LOCALAPPDATA%\DongdaemunReceiving\FIX-AGENT-NOW.cmd" (
  echo Using AppDir FIX-AGENT-NOW.cmd…
  call "%LOCALAPPDATA%\DongdaemunReceiving\FIX-AGENT-NOW.cmd"
  exit /b %ERRORLEVEL%
)

cd /d "%LOCALAPPDATA%\DongdaemunReceiving"
echo AppDir: %CD%
echo.

if not exist "package\portable.zip" (
  echo [FAILED] package\portable.zip not found.
  echo Install DongdaemunReceivingSetup.exe first and wait until it finishes.
  pause
  exit /b 1
)

if not exist "install-from-setup.ps1" (
  echo [FAILED] install-from-setup.ps1 not found.
  pause
  exit /b 1
)

echo Cleaning leftover extract-tmp...
if exist "extract-tmp" rd /s /q "extract-tmp"

echo Running install-from-setup.ps1 ...
echo This can take several minutes. Leave this window open.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%CD%\install-from-setup.ps1" -AppDir "%CD%"
set ERR=%ERRORLEVEL%
echo.
if not "%ERR%"=="0" (
  echo [FAILED] exit code %ERR%
  echo Take a photo of this window.
  echo Tip: copy FIX-AGENT-NOW.cmd + FIX-AGENT-NOW.ps1 from packaging\ onto this PC and run the cmd.
) else (
  echo [OK] Repair finished.
  if exist "payload\DongdaemunReceiving\packaging\start.ps1" (
    echo Found: payload\...\packaging\start.ps1
  ) else (
    echo WARNING: start.ps1 still missing — send a photo.
  )
)
echo.
pause
exit /b %ERR%
