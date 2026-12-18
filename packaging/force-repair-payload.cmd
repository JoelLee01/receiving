@echo off
setlocal EnableExtensions
title Force repair Dongdaemun payload
cd /d "%~dp0"
echo.
echo Force-repair payload / start.ps1
echo Window stays open. Leave it until it asks to press Enter.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0force-repair-payload.ps1" -AppDir "%LOCALAPPDATA%\DongdaemunReceiving"
echo.
pause
exit /b %ERRORLEVEL%
