@echo off
setlocal EnableExtensions
title Repair Dongdaemun long-path copy
cd /d "%~dp0"
echo.
echo Long-path / robocopy repair for DongdaemunReceiving
echo Window stays open until finished.
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0repair-maxpath-copy.ps1"
echo.
pause
exit /b %ERRORLEVEL%
