@echo off
setlocal EnableExtensions
cd /d "%~dp0"
rem ASCII-only messages: cmd.exe OEM code page breaks Korean text.

set "START_PS1="
if exist "%~dp0start.ps1" set "START_PS1=%~dp0start.ps1"
if not defined START_PS1 if exist "%~dp0payload\DongdaemunReceiving\packaging\start.ps1" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not defined START_PS1 if exist "%~dp0packaging\start.ps1" set "START_PS1=%~dp0packaging\start.ps1"
if not defined START_PS1 if exist "%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1" set "START_PS1=%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1"

if not defined START_PS1 (
  echo Local Agent start.ps1 not found.
  echo Re-run DongdaemunReceivingSetup.exe, then try again.
  pause
  exit /b 1
)
if not exist "%START_PS1%" (
  echo Local Agent start.ps1 not found:
  echo %START_PS1%
  echo Re-run DongdaemunReceivingSetup.exe, then try again.
  pause
  exit /b 1
)

echo Starting Local Agent...
echo %START_PS1%
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
