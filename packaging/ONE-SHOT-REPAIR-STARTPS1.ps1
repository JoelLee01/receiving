#Requires -Version 5.1
# Paste-friendly one-shot: pull start.ps1 (+ key packaging scripts) from portable.zip
$ErrorActionPreference = "Stop"
$App = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$Zip = Join-Path $App "package\portable.zip"
$Log = Join-Path $App "repair-log.txt"
function L([string]$m){ $x="[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"),$m; Write-Host $x; Add-Content $Log $x -Encoding UTF8 }

Set-Content $Log ("one-shot " + (Get-Date).ToString("o")) -Encoding UTF8
L "App=$App"
if (-not (Test-Path $Zip)) { L "FAIL: no portable.zip"; Read-Host "Enter"; exit 1 }
$zi = Get-Item $Zip; L ("zip size=" + $zi.Length)

Add-Type -AssemblyName System.IO.Compression.FileSystem
function Pull([string]$match, [string]$dest) {
  $z = [IO.Compression.ZipFile]::OpenRead((Resolve-Path $Zip).Path)
  try {
    $e = $z.Entries | Where-Object { ($_.FullName -replace '\\','/') -match $match } | Select-Object -First 1
    if (-not $e) { throw "not in zip: $match" }
    New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
    if (Test-Path $dest) { Remove-Item $dest -Force }
    [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $dest, $true)
    L ("OK " + $e.FullName + " -> " + $dest + " (" + (Get-Item $dest).Length + " bytes)")
  } finally { $z.Dispose() }
}

$pack = Join-Path $App "payload\DongdaemunReceiving\packaging"
Pull '(^|/)packaging/start\.ps1$' (Join-Path $pack "start.ps1")
Pull '(^|/)packaging/start\.ps1$' (Join-Path $App "start.ps1")
foreach ($n in @("install.ps1","install-autostart.ps1","show-pairing-code.ps1","stop.ps1","start.bat","stop.bat")) {
  try { Pull ("(^|/)packaging/" + [regex]::Escape($n) + "$") (Join-Path $pack $n) } catch { L ("WARN " + $n + " " + $_.Exception.Message) }
}

$bat = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=%~dp0start.ps1"
if not exist "%START_PS1%" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo start.ps1 still missing
  pause
  exit /b 1
)
echo Starting %START_PS1%
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@
Set-Content (Join-Path $App "start-agent.bat") $bat -Encoding ASCII
L "Wrote start-agent.bat"

if (-not (Test-Path (Join-Path $App "start.ps1"))) { L "FAIL AppDir start.ps1"; Read-Host "Enter"; exit 2 }
if (-not (Test-Path (Join-Path $pack "start.ps1"))) { L "FAIL payload start.ps1"; Read-Host "Enter"; exit 3 }

L "SUCCESS — run desktop Agent now"
L ("log=" + $Log)
Write-Host ""
Write-Host "Check: $App\start.ps1"
Write-Host "Check: $pack\start.ps1"
Read-Host "Press Enter to close"
