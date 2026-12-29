#Requires -Version 5.1
<#
  Apply a small Local Agent code patch onto an existing Setup install.
  - Updates backend/app + packaging launchers only
  - NEVER deletes or resets backend\storage / learning data
  - Stops Agent briefly, then can restart
#>
param(
  [string]$AppDir = "",
  [switch]$NoRestart,
  [switch]$KeepStopped
)
$ErrorActionPreference = "Stop"

function Wait-BeforeExit([string]$Message = "") {
  if ($Message) { Write-Host $Message -ForegroundColor Yellow }
  if ($Host.Name -match 'ConsoleHost' -and -not $env:SAIP_PATCH_NO_PAUSE) {
    Write-Host ""
    Write-Host "Press Enter to close..."
    try { [void][Console]::ReadLine() } catch { Start-Sleep -Seconds 12 }
  }
}

try {

if (-not $AppDir) {
  $AppDir = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
}

function Test-AgentAppRoot([string]$Root) {
  if (-not $Root) { return $false }
  return (Test-Path -LiteralPath (Join-Path $Root "backend\app\ocr.py"))
}

function Find-AgentAppRoot([string]$PreferredAppDir) {
  $currentPtr = Join-Path $PreferredAppDir "current.json"
  if (Test-Path -LiteralPath $currentPtr) {
    try {
      $ptr = Get-Content -LiteralPath $currentPtr -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($ptr.appRoot -and (Test-AgentAppRoot ([string]$ptr.appRoot))) {
        return [string]$ptr.appRoot
      }
    } catch { }
  }

  foreach ($port in @(18000, 8000)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
      if (-not $proc -or -not $proc.ExecutablePath) { continue }
      if ($proc.CommandLine -notmatch 'uvicorn app\.main:app') { continue }
      $exe = [string]$proc.ExecutablePath
      if ($exe -match '^(.*)\\vendor\\python\\python\.exe$') {
        $root = $Matches[1]
        if (Test-AgentAppRoot $root) { return $root }
      }
    }
  }

  $payload = Join-Path $PreferredAppDir "payload\DongdaemunReceiving"
  if (Test-AgentAppRoot $payload) { return $payload }

  $candidates = @()
  foreach ($base in @(
      (Join-Path $PreferredAppDir "app"),
      "C:\Users\Public\ddr\app"
    )) {
    if (-not (Test-Path -LiteralPath $base)) { continue }
    $candidates += Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue |
      Where-Object { Test-AgentAppRoot $_.FullName }
  }
  $newest = $candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if ($newest) { return [string]$newest.FullName }
  return $payload
}

$PayloadRoot = Find-AgentAppRoot $AppDir
$DestApp = Join-Path $PayloadRoot "backend\app"
$DestPackaging = Join-Path $PayloadRoot "packaging"
$PatchRoot = $PSScriptRoot
# If script was started from packaging\ subfolder, patch root is parent.
if (-not (Test-Path -LiteralPath (Join-Path $PatchRoot "app")) -and (Test-Path -LiteralPath (Join-Path $PatchRoot "..\app"))) {
  $PatchRoot = (Resolve-Path -LiteralPath (Join-Path $PatchRoot "..")).Path
}

if (-not (Test-Path -LiteralPath $DestApp)) {
  $zip = Join-Path $AppDir "package\portable.zip"
  $marker = Join-Path $AppDir "install-complete.txt"
  $hint = @"
Setup install not complete on this PC.

Looking for:
$DestApp

What this means (simple):
- Running Setup.exe several times is NOT enough if the last step failed.
- The small patch only updates an ALREADY finished install.
- Folder 'payload\...\backend\app' is created only after Setup finishes extracting.

"@
  if (Test-Path -LiteralPath $zip) {
    $hint += "Found portable.zip, but payload is missing.`nSetup's file copy started, but the extract/install step did not finish.`n`n"
    $hint += "Fix: wait until Setup window fully closes, then run:`n"
    $hint += "  powershell -ExecutionPolicy Bypass -File `"$AppDir\install-from-setup.ps1`" -AppDir `"$AppDir`"`n`n"
    $hint += "Or uninstall/reinstall Setup and wait until it says finished (not just 'Extracting files').`n"
  } else {
    $hint += "Setup files were not found under:`n$AppDir`nInstall DongdaemunReceivingSetup.exe first, wait until it fully finishes, THEN run this patch.`n"
  }
  if (-not (Test-Path -LiteralPath $marker)) {
    $hint += "`nAlso missing: install-complete.txt (install did not complete).`n"
  }
  throw $hint
}
if (-not (Test-Path -LiteralPath (Join-Path $PatchRoot "app"))) {
  throw "Patch files missing.`nOpen the extracted folder (must contain an 'app' folder), then run again.`nLooked in: $PatchRoot"
}

Write-Host "[INFO] AppDir = $AppDir"
Write-Host "[INFO] Patching app modules + launchers (storage untouched)"

# Stop our Agent on 18000 or legacy 8000. Leave unrelated programs on 8000 alone.
function Stop-LocalAgentPort {
  foreach ($port in @(18000, 8000)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
      if ($proc -and $proc.CommandLine -match 'uvicorn app\.main:app') {
        Write-Host "[INFO] Stopping Agent PID $($c.OwningProcess) on port $port"
        & taskkill.exe /PID $c.OwningProcess /T /F 2>$null | Out-Null
      }
    }
  }
  Start-Sleep -Seconds 1
}

Stop-LocalAgentPort

$copied = 0
Get-ChildItem -LiteralPath (Join-Path $PatchRoot "app") -Filter *.py -File | ForEach-Object {
  Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $DestApp $_.Name) -Force
  $copied++
}
Write-Host "[OK] app modules copied: $copied"

if (Test-Path -LiteralPath (Join-Path $PatchRoot "packaging")) {
  New-Item -ItemType Directory -Force -Path $DestPackaging | Out-Null
  Get-ChildItem -LiteralPath (Join-Path $PatchRoot "packaging") -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $DestPackaging $_.Name) -Force
    Write-Host "  + packaging\$($_.Name)"
  }
}

# Top-level Setup launchers next to desktop shortcuts
foreach ($name in @("start-agent.bat", "show-pairing-code.bat", "show-pairing-code.ps1", "start-on-logon.ps1")) {
  $src = Join-Path $PatchRoot $name
  if (-not (Test-Path -LiteralPath $src)) {
    $src = Join-Path $PatchRoot "packaging\$name"
  }
  if (Test-Path -LiteralPath $src) {
    Copy-Item -LiteralPath $src -Destination (Join-Path $AppDir $name) -Force
    Write-Host "  + AppDir\$name"
  }
}

# Rewrite start-agent.bat with absolute start.ps1 for this PC
$StartPs1 = Join-Path $DestPackaging "start.ps1"
if (-not (Test-Path -LiteralPath $StartPs1)) {
  throw "start.ps1 missing after patch: $StartPs1"
}
$launcher = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=$StartPs1"
if not exist "%START_PS1%" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo Local Agent start.ps1 not found.
  echo Re-run Setup or re-apply the agent patch.
  pause
  exit /b 1
)
echo Starting Local Agent...
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@
Set-Content -Path (Join-Path $AppDir "start-agent.bat") -Value $launcher -Encoding ASCII
Write-Host "[OK] start-agent.bat rewritten"

# Verify critical symbol
$ocr = Get-Content -LiteralPath (Join-Path $DestApp "ocr.py") -Raw
if ($ocr -notmatch 'def\s+resolve_ocr_device\s*\(') {
  throw "Patch verification failed: ocr.py missing resolve_ocr_device"
}
if ($ocr -notmatch 'def\s+ocr_infer_workers\s*\(') {
  throw "Patch verification failed: ocr.py missing ocr_infer_workers"
}

Set-Content -Path (Join-Path $AppDir "agent-patch-applied.txt") -Value ("patched " + (Get-Date).ToString("o")) -Encoding UTF8

$Auto = Join-Path $DestPackaging "install-autostart.ps1"
if (Test-Path -LiteralPath $Auto) {
  try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Auto -ApiOnly -BindMode local -Quiet
    if ($LASTEXITCODE -ne 0) { throw "autostart exit=$LASTEXITCODE" }
    Write-Host "[OK] autostart re-registered"
  } catch {
    Write-Host ("[WARN] autostart: " + $_.Exception.Message) -ForegroundColor Yellow
  }
}

if (-not $NoRestart -and -not $KeepStopped) {
  Write-Host "[INFO] Starting Agent..."
  Start-Process -FilePath "powershell.exe" -ArgumentList @(
    "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
    "-File", "`"$StartPs1`"", "-ApiOnly", "-NoBrowser", "-BindMode", "local"
  ) -WorkingDirectory $DestPackaging -WindowStyle Hidden
  $ok = $false
  # Slow PCs can spend more than a minute loading the OCR model.
  for ($i = 0; $i -lt 90; $i++) {
    try {
      $r = Invoke-WebRequest "http://127.0.0.1:18000/health" -UseBasicParsing -TimeoutSec 2
      if ($r.StatusCode -eq 200) { $ok = $true; break }
    } catch {}
    if ($ok) { break }
    Start-Sleep -Seconds 2
  }
  if ($ok) { Write-Host "[OK] Agent health 200" }
  else { Write-Host "[WARN] Agent did not become healthy in time — start via desktop shortcut." -ForegroundColor Yellow }
}

Write-Host "[OK] Agent patch applied. Storage was not modified."
Wait-BeforeExit
exit 0

} catch {
  Write-Host ""
  Write-Host "[FAILED] $($_.Exception.Message)" -ForegroundColor Red
  Wait-BeforeExit
  exit 1
}
