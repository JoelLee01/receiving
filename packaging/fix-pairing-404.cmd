@echo off
setlocal EnableExtensions
title Fix pairing 404
cd /d "%~dp0"

echo.
echo ========================================
echo  Fix pairing page 404
echo ========================================
echo.

set "APPDIR=%LOCALAPPDATA%\DongdaemunReceiving"
set "DESTAPP=%APPDIR%\payload\DongdaemunReceiving\backend\app"
set "STARTPS1=%APPDIR%\payload\DongdaemunReceiving\packaging\start.ps1"

if not exist "%DESTAPP%" (
  echo [FAILED] Install folder missing:
  echo %DESTAPP%
  echo Run repair-setup-extract.cmd first.
  pause
  exit /b 1
)

if not exist "%~dp0app\main.py" (
  echo [FAILED] This folder must contain an "app" folder.
  echo Unzip DongdaemunReceivingAgentPatch fully, then run this file from that folder.
  pause
  exit /b 1
)

echo [1/4] Copying app files...
xcopy /Y /Q "%~dp0app\*.py" "%DESTAPP%\" >nul
if errorlevel 1 (
  echo [FAILED] copy failed
  pause
  exit /b 1
)

findstr /C:"/agent/pair" "%DESTAPP%\main.py" >nul
if errorlevel 1 (
  echo [FAILED] main.py still has no /agent/pair after copy
  pause
  exit /b 1
)
echo       OK - main.py has /agent/pair

echo [2/4] Copying pairing scripts...
if exist "%~dp0show-pairing-code.ps1" copy /Y "%~dp0show-pairing-code.ps1" "%APPDIR%\show-pairing-code.ps1" >nul
if exist "%~dp0show-pairing-code.bat" copy /Y "%~dp0show-pairing-code.bat" "%APPDIR%\show-pairing-code.bat" >nul
if exist "%~dp0show-pairing-code.ps1" copy /Y "%~dp0show-pairing-code.ps1" "%APPDIR%\payload\DongdaemunReceiving\packaging\show-pairing-code.ps1" >nul

echo [3/4] Stopping old Agent on port 18000...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$conns=Get-NetTCPConnection -LocalPort 18000 -State Listen -ErrorAction SilentlyContinue; foreach($c in $conns){ $p=Get-CimInstance Win32_Process -Filter ('ProcessId='+$c.OwningProcess) -ErrorAction SilentlyContinue; if($p -and $p.CommandLine -match 'DongdaemunReceiving|uvicorn app.main:app'){ Write-Host ('Stopping PID '+$c.OwningProcess); taskkill /PID $c.OwningProcess /T /F | Out-Null } }"

timeout /t 2 /nobreak >nul

echo [4/4] Starting Agent...
if not exist "%STARTPS1%" (
  echo [FAILED] start.ps1 missing: %STARTPS1%
  pause
  exit /b 1
)
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%STARTPS1%" -ApiOnly -NoBrowser -BindMode local

echo Waiting for Agent (up to 60 sec)...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ok=$false; for($i=0;$i -lt 30;$i++){ try { $r=Invoke-WebRequest 'http://127.0.0.1:18000/health' -UseBasicParsing -TimeoutSec 2; if($r.StatusCode -eq 200){ $ok=$true; break } } catch {} ; Start-Sleep 2 }; if($ok){ Write-Host 'HEALTH OK' } else { Write-Host 'HEALTH WAIT TIMEOUT' }"

echo.
echo Opening pairing page...
start "" "http://127.0.0.1:18000/agent/pair"
echo.
echo If browser still shows 404, wait 20 more seconds and press F5.
echo.
pause
exit /b 0
