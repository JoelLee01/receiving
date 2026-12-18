#Requires -Version 5.1
<#
  Diagnose + force-repair DongdaemunReceiving payload so packaging\start.ps1 exists.
  Preserves backend\storage if present. Writes repair-log.txt next to AppDir.
#>
param(
  [string]$AppDir = $(Join-Path $env:LOCALAPPDATA "DongdaemunReceiving")
)
$ErrorActionPreference = "Stop"
$Log = Join-Path $AppDir "repair-log.txt"
function Log([string]$Message) {
  $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
  Write-Host $line
  Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
}

New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
Set-Content -LiteralPath $Log -Value ("repair start " + (Get-Date).ToString("o")) -Encoding UTF8
Log "AppDir=$AppDir"

$Zip = Join-Path $AppDir "package\portable.zip"
$Payload = Join-Path $AppDir "payload"
$AppRoot = Join-Path $Payload "DongdaemunReceiving"
$StartInPayload = Join-Path $AppRoot "packaging\start.ps1"
$StartInApp = Join-Path $AppDir "start.ps1"

Log ("portable.zip exists=" + (Test-Path -LiteralPath $Zip))
if (Test-Path -LiteralPath $Zip) {
  $zi = Get-Item -LiteralPath $Zip
  Log ("portable.zip size=$($zi.Length) mtime=$($zi.LastWriteTime)")
}

Log ("payload start.ps1 exists=" + (Test-Path -LiteralPath $StartInPayload))
Log ("AppDir start.ps1 exists=" + (Test-Path -LiteralPath $StartInApp))
Log ("install-complete exists=" + (Test-Path -LiteralPath (Join-Path $AppDir "install-complete.txt")))

if (-not (Test-Path -LiteralPath $Zip)) {
  Log "FAIL: package\portable.zip missing. Re-run DongdaemunReceivingSetup.exe and wait until finished."
  Write-Host ""
  Write-Host "Log: $Log"
  Read-Host "Press Enter to close"
  exit 1
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $Zip).Path)
try {
  $startEntries = @($archive.Entries | Where-Object {
    ($_.FullName -replace '\\', '/') -match '(^|/)packaging/start\.ps1$'
  })
  Log ("zip start.ps1 entries=" + $startEntries.Count)
  foreach ($e in $startEntries) { Log ("  entry=" + $e.FullName + " len=" + $e.Length) }
  if ($startEntries.Count -lt 1) {
    Log "FAIL: portable.zip does not contain packaging/start.ps1 — zip is wrong/corrupt. Re-download Setup 0.2.2."
    Write-Host ""
    Write-Host "Log: $Log"
    Read-Host "Press Enter to close"
    exit 2
  }
} finally {
  $archive.Dispose()
}

# Prefer full install-from-setup when present (also runs venv/install).
$Installer = Join-Path $AppDir "install-from-setup.ps1"
$RepoInstaller = Join-Path $PSScriptRoot "install-from-setup.ps1"
if (Test-Path -LiteralPath $RepoInstaller) {
  Copy-Item -LiteralPath $RepoInstaller -Destination $Installer -Force
  Log "Refreshed install-from-setup.ps1 from repair package"
}

if (Test-Path -LiteralPath $Installer) {
  Log "Running install-from-setup.ps1 (can take several minutes)…"
  $stage = Join-Path $AppDir "extract-tmp"
  if (Test-Path -LiteralPath $stage) {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    Log "Cleared extract-tmp"
  }
  try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Installer -AppDir $AppDir
    $code = $LASTEXITCODE
    Log "install-from-setup exit=$code"
  } catch {
    Log ("install-from-setup exception: " + $_.Exception.Message)
    $code = 1
  }
} else {
  Log "WARN: install-from-setup.ps1 missing — will extract start.ps1 only from zip"
  $code = 0
}

# Always ensure start.ps1 is pulled from zip into expected places (even if full install partially failed).
function Expand-ZipEntryToFile([string]$ZipPath, [string]$EntryMatch, [string]$DestFile) {
  $z = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $ZipPath).Path)
  try {
    $entry = $z.Entries | Where-Object {
      ($_.FullName -replace '\\', '/') -match $EntryMatch
    } | Select-Object -First 1
    if (-not $entry) { throw "entry not found: $EntryMatch" }
    $parent = Split-Path -Parent $DestFile
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    if (Test-Path -LiteralPath $DestFile) { Remove-Item -LiteralPath $DestFile -Force }
    [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $DestFile, $true)
    Log ("Extracted " + $entry.FullName + " -> " + $DestFile + " bytes=" + (Get-Item -LiteralPath $DestFile).Length)
  } finally {
    $z.Dispose()
  }
}

try {
  New-Item -ItemType Directory -Force -Path (Split-Path $StartInPayload) | Out-Null
  Expand-ZipEntryToFile -ZipPath $Zip -EntryMatch '(^|/)packaging/start\.ps1$' -DestFile $StartInPayload
  # AppDir copy must be a launcher (real start.ps1 needs packaging as script root).
  $launcher = @'
#Requires -Version 5.1
param([switch]$NoBrowser,[switch]$ApiOnly,[ValidateSet("local","lan")][string]$BindMode="local")
$ErrorActionPreference="Stop"
$real=Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"
if(-not(Test-Path -LiteralPath $real)){ throw "Missing $real — re-run Setup extract" }
$a=@(); if($NoBrowser){$a+="-NoBrowser"}; if($ApiOnly){$a+="-ApiOnly"}; if($BindMode){$a+=@("-BindMode",$BindMode)}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @a
exit $LASTEXITCODE
'@
  Set-Content -LiteralPath $StartInApp -Value $launcher -Encoding UTF8
  Log "Wrote AppDir start.ps1 launcher"
  foreach ($name in @("install.ps1", "install-autostart.ps1", "show-pairing-code.ps1", "stop.ps1")) {
    $dest = Join-Path $AppRoot ("packaging\" + $name)
    try {
      Expand-ZipEntryToFile -ZipPath $Zip -EntryMatch ("(^|/)packaging/" + [regex]::Escape($name) + "$") -DestFile $dest
    } catch {
      Log ("WARN missing optional " + $name + ": " + $_.Exception.Message)
    }
  }
} catch {
  Log ("FAIL extracting start.ps1 from zip: " + $_.Exception.Message)
  Write-Host ""
  Write-Host "Log: $Log"
  Read-Host "Press Enter to close"
  exit 3
}

$okPayload = Test-Path -LiteralPath $StartInPayload
$okApp = Test-Path -LiteralPath $StartInApp
Log ("RESULT payload start.ps1=" + $okPayload)
Log ("RESULT AppDir start.ps1=" + $okApp)

if (-not $okPayload -or -not $okApp) {
  Log "FAIL: start.ps1 still missing after repair"
  Write-Host ""
  Write-Host "Log: $Log"
  Read-Host "Press Enter to close"
  exit 4
}

# Refresh start-agent.bat to prefer AppDir\start.ps1
$bat = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=%~dp0start.ps1"
if not exist "%START_PS1%" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" set "START_PS1=%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo Local Agent start.ps1 not found.
  echo Run force-repair-payload.ps1 or DongdaemunReceivingSetup.exe again.
  pause
  exit /b 1
)
echo Starting Local Agent...
echo %START_PS1%
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@
Set-Content -LiteralPath (Join-Path $AppDir "start-agent.bat") -Value $bat -Encoding ASCII
Log "Wrote start-agent.bat"
Set-Content -LiteralPath (Join-Path $AppDir "install-complete.txt") -Value ("repaired " + (Get-Date).ToString("o")) -Encoding UTF8
Log "OK repair finished. You can start desktop Agent now."
Write-Host ""
Write-Host "Log: $Log"
Write-Host "start.ps1: $StartInPayload"
Read-Host "Press Enter to close"
exit 0
