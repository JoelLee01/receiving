#Requires -Version 5.1
<#
  Recover after install-from-setup Copy-Item MAX_PATH failure.
  Uses robocopy + skips __pycache__. Safe to re-run.
#>
$ErrorActionPreference = "Stop"
$App = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$Zip = Join-Path $App "package\portable.zip"
$Payload = Join-Path $App "payload"
$AppRoot = Join-Path $Payload "DongdaemunReceiving"
$Stage = Join-Path $App "extract-tmp"
$Log = Join-Path $App "runtime-repair.log"

function L([string]$m) {
  $x = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m
  Write-Host $x
  Add-Content $Log $x -Encoding UTF8
}
function To-LongPath([string]$Path) {
  $full = [System.IO.Path]::GetFullPath($Path)
  if ($full.StartsWith('\\?\')) { return $full }
  if ($full.StartsWith('\\')) { return '\\?\UNC\' + $full.Substring(2) }
  return '\\?\' + $full
}
function Remove-TreeLongPath([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  $empty = Join-Path $env:TEMP ("ddr-empty-" + [guid]::NewGuid().ToString("n"))
  New-Item -ItemType Directory -Force -Path $empty | Out-Null
  try {
    & robocopy.exe $empty $Path /MIR /NFL /NDL /NJH /NJS /nc /ns /np /R:1 /W:1 | Out-Null
  } finally {
    Remove-Item -LiteralPath $empty -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction SilentlyContinue
  }
}
function Copy-TreeRobocopy([string]$Src, [string]$Dst) {
  New-Item -ItemType Directory -Force -Path $Dst | Out-Null
  & robocopy.exe $Src $Dst /E /XD __pycache__ /XF *.pyc `
    /NFL /NDL /NJH /NJS /nc /ns /np /R:1 /W:1 | Out-Host
  $code = [int]$LASTEXITCODE
  if ($code -ge 8) { throw "robocopy failed exit=$code" }
  L "robocopy ok exit=$code"
}

Set-Content $Log ("maxpath-repair " + (Get-Date).ToString("o")) -Encoding UTF8
L "App=$App"

if (-not (Test-Path -LiteralPath $Zip)) {
  L "FAIL: portable.zip missing — re-run Setup 0.2.2"
  Read-Host "Enter"
  exit 1
}

# Prefer already-extracted stage from the failed install (faster).
$inner = $null
if (Test-Path -LiteralPath $Stage) {
  $inner = Get-ChildItem $Stage -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($inner) { L ("reuse extract-tmp: " + $inner.FullName) }
}

if (-not $inner) {
  L "extract-tmp missing — re-extract zip (skip __pycache__, long-path)…"
  Remove-TreeLongPath $Stage
  New-Item -ItemType Directory -Force -Path $Stage | Out-Null
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $invalid = [System.IO.Path]::GetInvalidFileNameChars()
  $archive = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path $Zip).Path)
  $skipped = 0
  try {
    foreach ($entry in $archive.Entries) {
      $nameNorm = $entry.FullName -replace '\\', '/'
      if ($nameNorm -match '/__pycache__/|\.pyc$') { $skipped++; continue }
      $segments = @()
      foreach ($raw in ($entry.FullName -split '[/\\]')) {
        if ([string]::IsNullOrEmpty($raw)) { continue }
        if ($raw -eq '.' -or $raw -eq '..') { continue }
        $safe = $raw
        foreach ($ch in $invalid) { $safe = $safe.Replace([string]$ch, '_') }
        $safe = $safe.TrimEnd(' ', '.')
        if ([string]::IsNullOrEmpty($safe)) { $safe = '_' }
        $segments += $safe
      }
      if ($segments.Count -eq 0) { continue }
      $relative = [string]::Join([string][IO.Path]::DirectorySeparatorChar, $segments)
      $target = Join-Path $Stage $relative
      $isDir = $entry.FullName.EndsWith('/') -or $entry.FullName.EndsWith('\') `
        -or [string]::IsNullOrEmpty($entry.Name) `
        -or ($entry.Length -eq 0 -and ($entry.Name -notmatch '\.'))
      if ($isDir) {
        [System.IO.Directory]::CreateDirectory((To-LongPath $target)) | Out-Null
        continue
      }
      $parent = Split-Path -Parent $target
      [System.IO.Directory]::CreateDirectory((To-LongPath $parent)) | Out-Null
      $longTarget = To-LongPath $target
      if ([System.IO.File]::Exists($longTarget)) { [System.IO.File]::Delete($longTarget) }
      $inStream = $entry.Open()
      try {
        $outStream = [System.IO.File]::Create($longTarget)
        try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose() }
      } finally { $inStream.Dispose() }
    }
  } finally { $archive.Dispose() }
  L "skipped $skipped pycache entries"
  $inner = Get-ChildItem $Stage -Directory | Select-Object -First 1
}
if (-not $inner) { L "FAIL: no staged root"; Read-Host "Enter"; exit 2 }

L "wipe old payload AppRoot (long-path)…"
Remove-TreeLongPath $AppRoot
New-Item -ItemType Directory -Force -Path $Payload | Out-Null
L "robocopy staged -> payload…"
Copy-TreeRobocopy -Src $inner.FullName -Dst $AppRoot

$nested = Join-Path $AppRoot "DongdaemunReceiving"
$start = Join-Path $AppRoot "packaging\start.ps1"
if (-not (Test-Path -LiteralPath $start) -and (Test-Path -LiteralPath (Join-Path $nested "packaging\start.ps1"))) {
  L "flatten nested DongdaemunReceiving…"
  $flat = Join-Path $Payload "DongdaemunReceiving-flat-tmp"
  Remove-TreeLongPath $flat
  Copy-TreeRobocopy -Src $nested -Dst $flat
  Remove-TreeLongPath $AppRoot
  Rename-Item -LiteralPath $flat -NewName "DongdaemunReceiving"
  $start = Join-Path $AppRoot "packaging\start.ps1"
}

$py = Join-Path $AppRoot "vendor\python\python.exe"
L ("start.ps1=" + (Test-Path -LiteralPath $start))
L ("python.exe=" + (Test-Path -LiteralPath $py))
if (-not (Test-Path -LiteralPath $start) -or -not (Test-Path -LiteralPath $py)) {
  L "FAIL: payload still incomplete"
  Write-Host "Log: $Log"
  Read-Host "Enter"
  exit 3
}

# AppDir launcher
$launcher = @'
#Requires -Version 5.1
param([switch]$NoBrowser,[switch]$ApiOnly,[ValidateSet("local","lan")][string]$BindMode="local")
$ErrorActionPreference="Stop"
$real=Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"
if(-not(Test-Path -LiteralPath $real)){ throw "Missing $real" }
$a=@(); if($NoBrowser){$a+="-NoBrowser"}; if($ApiOnly){$a+="-ApiOnly"}; if($BindMode){$a+=@("-BindMode",$BindMode)}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @a
exit $LASTEXITCODE
'@
Set-Content (Join-Path $App "start.ps1") $launcher -Encoding UTF8
L "AppDir start.ps1 launcher written"

L "Starting Agent…"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $start -ApiOnly -NoBrowser -BindMode local
try {
  $r = Invoke-WebRequest "http://127.0.0.1:18000/health" -UseBasicParsing -TimeoutSec 8
  L ("HEALTH=" + $r.StatusCode)
} catch {
  L ("HEALTH FAIL: " + $_.Exception.Message)
}
L "Done. Log: $Log"
Read-Host "Enter"
exit 0
