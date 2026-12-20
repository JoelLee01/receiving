#Requires -Version 5.1
param(
  [Parameter(Mandatory = $true)][string]$Version,
  [Parameter(Mandatory = $true)][string]$PatchUrl,
  [string]$PatchPath = ""
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$App = Join-Path $Root "backend\app"
if (-not $PatchPath) {
  $PatchPath = Join-Path $Root ("dist\DongdaemunReceivingAgentPatch-v{0}.zip" -f $Version)
}
if (-not (Test-Path -LiteralPath $PatchPath)) { throw "Patch zip missing: $PatchPath" }

$files = @()
Get-ChildItem -LiteralPath $App -Filter *.py -File | Sort-Object Name | ForEach-Object {
  $files += @{
    path = ("backend/app/" + $_.Name)
    sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
  }
}
$patchHash = (Get-FileHash -LiteralPath $PatchPath -Algorithm SHA256).Hash.ToLowerInvariant()
$manifest = @{
  latestVersion = $Version
  publishedAt = (Get-Date).ToUniversalTime().ToString("o")
  patch = @{
    url = $PatchUrl
    sha256 = $patchHash
    sizeBytes = [int64](Get-Item $PatchPath).Length
    fileName = (Split-Path $PatchPath -Leaf)
  }
  files = $files
  notes = "Storage is never part of the update payload."
}
$out = Join-Path $Root "frontend\public\releases\update-manifest.json"
$json = $manifest | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($out, $json + "`n", (New-Object System.Text.UTF8Encoding $false))
Write-Host "[OK] $out"
Write-Host "patch sha256=$patchHash"
