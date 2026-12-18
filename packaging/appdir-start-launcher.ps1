#Requires -Version 5.1
# Thin launcher for %LOCALAPPDATA%\DongdaemunReceiving\start.ps1
# Real Agent lives under payload\DongdaemunReceiving\packaging\start.ps1
param(
  [switch]$NoBrowser,
  [switch]$ApiOnly,
  [ValidateSet("local", "lan")]
  [string]$BindMode = "local"
)
$ErrorActionPreference = "Stop"
$real = Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"
if (-not (Test-Path -LiteralPath $real)) {
  Write-Host "Real start.ps1 missing: $real"
  Write-Host "Run Setup again, or force-repair / install-from-setup to extract portable.zip"
  exit 1
}
$argsList = @()
if ($NoBrowser) { $argsList += "-NoBrowser" }
if ($ApiOnly) { $argsList += "-ApiOnly" }
if ($BindMode) { $argsList += @("-BindMode", $BindMode) }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @argsList
exit $LASTEXITCODE
