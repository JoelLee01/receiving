#Requires -Version 5.1
<#
  Windows 로그인 시 백엔드(API :18000)를 자동 기동합니다.
  - 이 PC를 켜고 로그인만 하면 API가 떠 있습니다.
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
$StartPs1 = Join-Path $PackagingDir "start.ps1"
$TaskName = "SaipReceiving-LocalApi"

if (-not (Test-Path $StartPs1)) {
  throw "start.ps1 not found: $StartPs1"
}

$argList = @(
  "-NoProfile"
  "-WindowStyle", "Hidden"
  "-ExecutionPolicy", "Bypass"
  "-File", "`"$StartPs1`""
  "-NoBrowser"
  "-BindMode", $BindMode
)
if ($ApiOnly) {
  $argList += "-ApiOnly"
}

$action = New-ScheduledTaskAction `
  -Execute "powershell.exe" `
  -Argument ($argList -join " ") `
  -WorkingDirectory $PackagingDir

$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -RestartCount 3 `
  -RestartInterval (New-TimeSpan -Minutes 1)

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
  $tr = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$StartPs1`" -NoBrowser -BindMode $BindMode"
  if ($ApiOnly) { $tr += " -ApiOnly" }
  & schtasks.exe /Create /TN $TaskName /SC ONLOGON /RL LIMITED /F /TR $tr | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "autostart registration failed" }
}

Write-Host "[OK] 자동 시작 등록: $TaskName"
Write-Host "  로그인 시 API 기동 (BindMode=$BindMode)"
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
$startArgs = @(
  "-NoProfile",
  "-ExecutionPolicy", "Bypass",
  "-File", $StartPs1,
  "-NoBrowser",
  "-BindMode", $BindMode
)
if ($ApiOnly) { $startArgs += "-ApiOnly" }
& powershell.exe @startArgs
if ($LASTEXITCODE -ne 0) {
  Write-Host "[WARN] 즉시 기동 실패 — 로그: packaging\runtime\logs\" -ForegroundColor Yellow
  exit $LASTEXITCODE
}
Write-Host "[OK] 기동 확인됨"
exit 0
