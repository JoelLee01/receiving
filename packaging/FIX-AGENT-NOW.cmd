@echo off
setlocal EnableExtensions
title Repair Dongdaemun Agent
cd /d "%TEMP%"
echo.
echo === Dongdaemun Agent repair ===
echo Re-runs the same installer as Setup.exe
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0FIX-AGENT-NOW.ps1"
echo.
pause
exit /b %ERRORLEVEL%
