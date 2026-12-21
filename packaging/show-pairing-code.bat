@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Dongdaemun pairing code
echo.
echo Opening pairing code helper...
echo Please wait. Do not close this window yet.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0show-pairing-code.ps1"
set ERR=%ERRORLEVEL%
if not "%ERR%"=="0" (
  echo.
  echo Failed. See message box above, or open Chrome:
  echo http://127.0.0.1:18000/agent/pair
  echo.
  pause
)
exit /b %ERR%
