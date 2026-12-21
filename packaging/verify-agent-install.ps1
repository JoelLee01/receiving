#Requires -Version 5.1
# Post-install checks: agent up, health, OCR device, storage preserved (no wipe).
param(
  [string]$Root = ""
)
$ErrorActionPreference = "Stop"
if (-not $Root) {
  $Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$Api = "http://127.0.0.1:18000"
$Storage = Join-Path $Root "backend\storage"

Write-Host "Root: $Root"
if (-not (Test-Path $Storage)) {
  Write-Host "[FAIL] storage missing: $Storage"
  exit 1
}
Write-Host "[OK] storage path present (not wiped by this check)"

try {
  $health = Invoke-RestMethod -Uri "$Api/health" -TimeoutSec 5
  if ($health.status -ne "ok") { throw "bad health" }
  Write-Host "[OK] health"
} catch {
  Write-Host "[FAIL] health check — start agent first"
  exit 1
}

try {
  $status = Invoke-RestMethod -Uri "$Api/api/agent/status" -TimeoutSec 10
  Write-Host "[OK] agent status version=$($status.version) bind=$($status.bind_mode) ocr_ready=$($status.ocr_ready)"
  if ($status.bind_mode -eq "local" -and $status.bind_host -ne "127.0.0.1") {
    Write-Host "[FAIL] local mode must bind 127.0.0.1"
    exit 1
  }
} catch {
  Write-Host "[FAIL] agent status"
  exit 1
}

try {
  $ocr = Invoke-RestMethod -Uri "$Api/api/system/ocr-device" -TimeoutSec 30
  Write-Host "[OK] ocr-device resolved=$($ocr.resolved_device)"
} catch {
  Write-Host "[WARN] ocr-device probe failed (agent up but OCR may still be warming)"
}

Write-Host "RESULT: PASS (install verification)"
exit 0
