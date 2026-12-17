#Requires -Version 5.1
<#
  Windows 로그인 시 백엔드(API :8000)를 자동 기동합니다.
  - 이 PC를 켜고 로그인만 하면 API가 떠 있습니다.
  - 절전/종료하면 멈춥니다. (다른 PC·인터넷 공개는 아님, 127.0.0.1만)
#>
param(
  [switch]$WithUi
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
)
if (-not $WithUi) {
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

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $action `
  -Trigger $trigger `
  -Settings $settings `
  -Principal $principal `
  -Force | Out-Null

Write-Host "[OK] 자동 시작 등록: $TaskName"
Write-Host "  로그인 시 API http://127.0.0.1:8000 기동"
if ($WithUi) {
  Write-Host "  UI(:3000)도 함께 기동 (standalone 빌드 필요)"
} else {
  Write-Host "  API만 기동 (UI는 packaging\start.bat 또는 npm run dev)"
}
Write-Host "해제: packaging\uninstall-autostart.bat"
Write-Host ""
Write-Host "지금 한 번 기동할까요? (이미 떠 있으면 그대로 둡니다)"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $StartPs1 -NoBrowser -ApiOnly
if ($LASTEXITCODE -ne 0) {
  Write-Host "[WARN] 즉시 기동 실패 — 로그: packaging\runtime\logs\" -ForegroundColor Yellow
  exit $LASTEXITCODE
}
Write-Host "[OK] API health 확인됨"
exit 0
