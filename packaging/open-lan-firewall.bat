@echo off
setlocal EnableExtensions
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open-lan-firewall.ps1"
exit /b %ERRORLEVEL%
