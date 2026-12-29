#Requires -Version 5.1
<#
  Stable Windows logon entry. Always starts the Agent version recorded in
  current.json, so a later update folder change does not leave the scheduled
  task pointing at a removed start.ps1.
#>
$ErrorActionPreference = "Stop"

$AppDir = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$LogDir = Join-Path $AppDir "logs"
$Log = Join-Path $LogDir "autostart.log"

function Write-AutoLog([string]$Message) {
  $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
  try {
    if (-not (Test-Path -LiteralPath $LogDir)) {
      New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    }
    Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
  } catch { }
}

function Find-StartPs1 {
  $ptrPath = Join-Path $AppDir "current.json"
  if (Test-Path -LiteralPath $ptrPath) {
    try {
      $ptr = Get-Content -LiteralPath $ptrPath -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($ptr.appRoot) {
        $candidate = Join-Path ([string]$ptr.appRoot) "packaging\start.ps1"
        if (Test-Path -LiteralPath $candidate) { return $candidate }
        Write-AutoLog "current start missing: $candidate"
      }
    } catch {
      Write-AutoLog ("current.json unreadable: " + $_.Exception.Message)
    }
  }

  $fallbacks = @(
    (Join-Path $AppDir "payload\DongdaemunReceiving\packaging\start.ps1"),
    (Join-Path $AppDir "start.ps1")
  )
  foreach ($candidate in $fallbacks) {
    if (Test-Path -LiteralPath $candidate) { return $candidate }
  }

  foreach ($base in @((Join-Path $AppDir "app"), "C:\Users\Public\ddr\app")) {
    if (-not (Test-Path -LiteralPath $base)) { continue }
    $newest = Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue |
      Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName "packaging\start.ps1") } |
      Sort-Object LastWriteTime -Descending |
      Select-Object -First 1
    if ($newest) { return (Join-Path $newest.FullName "packaging\start.ps1") }
  }
  return $null
}

try {
  Write-AutoLog "logon start begin"
  $start = Find-StartPs1
  if (-not $start) { throw "start.ps1 not found for $AppDir" }
  Write-AutoLog "using $start"
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $start -ApiOnly -NoBrowser -BindMode local
  $code = $LASTEXITCODE
  if ($null -eq $code) { $code = 0 }
  Write-AutoLog "start exit=$code"
  exit $code
} catch {
  Write-AutoLog ("FAIL " + $_.Exception.Message)
  exit 1
}
