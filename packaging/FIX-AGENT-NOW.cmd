@echo off
setlocal EnableExtensions
title FIX Dongdaemun Agent (long-path)
REM Do NOT cd into payload\...\packaging — that locks AppRoot for rename/wipe.
cd /d "%TEMP%"
echo.
echo === Dongdaemun Agent repair ===
echo Uses %%LOCALAPPDATA%%\DongdaemunReceiving\package\portable.zip
echo Does NOT need extract-tmp. Window stays open.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0FIX-AGENT-NOW.ps1"
echo.
pause
exit /b %ERRORLEVEL%
