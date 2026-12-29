#Requires -Version 5.1
<#
  Windows 로그인 시 백엔드(API :18000)를 자동 기동합니다.
  - 예약 작업은 설치 폴더의 고정 실행기(start-on-logon.ps1)를 가리킵니다.
  - 그 실행기가 current.json의 현재 Agent를 시작합니다.
  - 절전/종료하면 멈춥니다. (다른 PC·인터넷 공개는 아님, local 모드는 127.0.0.1만)
#>
param(
  # Default: API + UI. Pass -ApiOnly to skip the Next.js UI.
  [switch]$ApiOnly,
  # Install/Vercel agent: local (127.0.0.1). Same-Wi-Fi stack: -BindMode lan
  [ValidateSet("local", "lan")]
  [string]$BindMode = "local",
  # Register the scheduled task only; skip synchronous start (Setup uses this).
  [switch]$Quiet
)
$ErrorActionPreference = "Stop"

$PackagingDir = $PSScriptRoot
$AppDir = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$TaskName = "SaipReceiving-LocalApi"
$LauncherSrc = Join-Path $PackagingDir "start-on-logon.ps1"
if (-not (Test-Path -LiteralPath $LauncherSrc)) {
  $LauncherSrc = Join-Path $AppDir "start-on-logon.ps1"
}
if (-not (Test-Path -LiteralPath $LauncherSrc)) {
  throw "start-on-logon.ps1 not found"
}

New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
$Launcher = Join-Path $AppDir "start-on-logon.ps1"
$srcFull = [System.IO.Path]::GetFullPath($LauncherSrc)
$dstFull = [System.IO.Path]::GetFullPath($Launcher)
if ($srcFull -ne $dstFull) {
  Copy-Item -LiteralPath $LauncherSrc -Destination $Launcher -Force
}

$argList = @(
  "-NoProfile"
  "-WindowStyle", "Hidden"
  "-ExecutionPolicy", "Bypass"
  "-File", "`"$Launcher`""
)

$action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument ($argList -join " ") `
  -WorkingDirectory $AppDir

$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -RestartCount 3 `
  -RestartInterval (New-TimeSpan -Minutes 1) `
  -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal `
  -UserId $env:USERNAME `
  -LogonType Interactive `
  -RunLevel Limited

# -Force replaces any prior registration (no duplicate tasks).
# Server 2019 sometimes rejects the ScheduledTasks cmdlet; schtasks is the fallback.
$registered = $false
try {
  Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Force | Out-Null
  $registered = $true
} catch {
  Write-Host ("[WARN] Register-ScheduledTask failed: " + $_.Exception.Message)
}
if (-not $registered) {
  $tr = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Launcher`""
  & schtasks.exe /Create /TN $TaskName /SC ONLOGON /RL LIMITED /F /TR $tr | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "autostart registration failed" }
}

Write-Host "[OK] 자동 시작 등록: $TaskName"
Write-Host "  로그인 시 현재 Agent 기동 ($Launcher)"
Write-Host "  로그: $AppDir\logs\autostart.log"
if ($ApiOnly) {
  Write-Host "  API만 기동 (UI는 packaging\start.bat)"
} else {
  Write-Host "  UI(:3000)도 함께 기동 — 다른 PC: http://<이PC-IP>:3000"
}
Write-Host "해제: packaging\uninstall-autostart.bat"

if ($Quiet) {
  Write-Host "[OK] Quiet: 즉시 기동 생략 (스케줄러만 등록)"
  exit 0
}

Write-Host ""
Write-Host "지금 한 번 기동합니다 (이미 떠 있으면 그대로 둡니다)…"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Launcher
if ($LASTEXITCODE -ne 0) {
  Write-Host "[WARN] 즉시 기동 실패 — 로그: $AppDir\logs\autostart.log" -ForegroundColor Yellow
  exit $LASTEXITCODE
}
Write-Host "[OK] 기동 확인됨"
exit 0
