@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Dongdaemun OCR Patch
echo.
echo ========================================
echo  Dongdaemun OCR patch
echo  Storage and learning data stay as-is.
echo ========================================
echo.
if exist "%~dp0apply-agent-patch.cmd" (
  call "%~dp0apply-agent-patch.cmd"
  exit /b %ERRORLEVEL%
)
if exist "%~dp0packaging\apply-agent-patch.cmd" (
  call "%~dp0packaging\apply-agent-patch.cmd"
  exit /b %ERRORLEVEL%
)
echo Patch files were not found in this folder.
echo Unzip the patch first, then double-click this file again.
pause
exit /b 1
