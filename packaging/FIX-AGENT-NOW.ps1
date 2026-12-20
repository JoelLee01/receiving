#Requires -Version 5.1
$ErrorActionPreference = "Stop"
$App = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$Engine = Join-Path $App "install-from-setup.ps1"
if (-not (Test-Path -LiteralPath $Engine)) {
  $Engine = Join-Path $PSScriptRoot "install-from-setup.ps1"
}
$commonSrc = Join-Path $PSScriptRoot "agent-common.ps1"
if (Test-Path -LiteralPath $commonSrc) {
  Copy-Item $commonSrc (Join-Path $App "agent-common.ps1") -Force -ErrorAction SilentlyContinue
}
if (-not (Test-Path -LiteralPath $Engine)) {
  Write-Host "install-from-setup.ps1 missing. Re-run DongdaemunReceivingSetup.exe"
  Read-Host "Enter"
  exit 1
}
Write-Host "Running $Engine"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Engine -AppDir $App
$code = $LASTEXITCODE
if ($code -ne 0) {
  Write-Host "Repair failed exit=$code. Log: $App\logs\install-from-setup.log"
}
Read-Host "Enter"
exit $code
