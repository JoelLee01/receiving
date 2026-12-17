#Requires -Version 5.1
$ErrorActionPreference = "Continue"
$TaskName = "SaipReceiving-LocalApi"

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $existing) {
  Write-Host "[INFO] 등록된 작업 없음: $TaskName"
  exit 0
}

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
Write-Host "[OK] 자동 시작 해제: $TaskName"
exit 0
