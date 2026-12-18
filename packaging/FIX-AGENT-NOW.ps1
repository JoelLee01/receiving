#Requires -Version 5.1
<#
  One-shot repair for BE / other PCs after Setup Copy-Item MAX_PATH failure.
  Always re-extracts from package\portable.zip (no extract-tmp required).
  Skips __pycache__, uses robocopy + \\?\ long paths, writes start.ps1 launcher, starts Agent.
#>
$ErrorActionPreference = "Stop"
$App = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$Zip = Join-Path $App "package\portable.zip"
$Payload = Join-Path $App "payload"
$AppRoot = Join-Path $Payload "DongdaemunReceiving"
$Stage = Join-Path $App "extract-tmp"
$Log = Join-Path $App "runtime-repair.log"
$InstallPs1 = Join-Path $App "install-from-setup.ps1"
# Leave payload tree so rename/wipe is not blocked by this shell's cwd.
try { Set-Location -LiteralPath $env:TEMP } catch { Set-Location -LiteralPath $App }

function L([string]$m) {
  $x = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m
  Write-Host $x
  Add-Content -LiteralPath $Log -Value $x -Encoding UTF8
}
function To-LongPath([string]$Path) {
  $full = [System.IO.Path]::GetFullPath($Path)
  if ($full.StartsWith('\\?\')) { return $full }
  if ($full.StartsWith('\\')) { return '\\?\UNC\' + $full.Substring(2) }
  return '\\?\' + $full
}
function Ensure-Dir([string]$Dir) {
  if ([string]::IsNullOrWhiteSpace($Dir)) { return }
  $long = To-LongPath $Dir
  if ([System.IO.Directory]::Exists($long)) { return }
  # Zip sometimes emits a 0-byte FILE for ".dist-info" then later needs a directory.
  if ([System.IO.File]::Exists($long)) {
    [System.IO.File]::Delete($long)
  } elseif (Test-Path -LiteralPath $Dir -PathType Leaf -ErrorAction SilentlyContinue) {
    Remove-Item -LiteralPath $Dir -Force -ErrorAction SilentlyContinue
  }
  $parent = Split-Path -Parent $Dir
  if ($parent -and $parent -ne $Dir) { Ensure-Dir $parent }
  [System.IO.Directory]::CreateDirectory($long) | Out-Null
}
function Test-ZipDirEntry([string]$FullName, [string]$Name, [long]$Length) {
  if ($FullName.EndsWith('/') -or $FullName.EndsWith('\')) { return $true }
  if ([string]::IsNullOrEmpty($Name)) { return $true }
  if ($Length -eq 0 -and ($Name -match '\.(dist-info|egg-info|data)$')) { return $true }
  if ($Length -eq 0 -and ($Name -notmatch '\.')) { return $true }
  return $false
}
function Stop-DongdaemunHolders([string]$RootHint) {
  # Repair PC: hard-stop Agent runtimes that lock payload (safe on BE install box).
  # taskkill "not found" writes stderr — must not trip $ErrorActionPreference Stop.
  foreach ($im in @('python.exe', 'pythonw.exe', 'uvicorn.exe', 'node.exe')) {
    cmd.exe /c "taskkill /F /IM $im /T >nul 2>&1" | Out-Null
  }
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
      if ($_.ProcessId -eq $PID) { return }
      $cl = [string]$_.CommandLine
      $nm = [string]$_.Name
      if ([string]::IsNullOrWhiteSpace($cl)) { return }
      $underApp = $cl.IndexOf('DongdaemunReceiving', [StringComparison]::OrdinalIgnoreCase) -ge 0
      if (-not $underApp) { return }
      if ($nm -notmatch '^(powershell|pwsh|cmd)\.exe$') { return }
      try {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
        L ("stopped pid {0} ({1})" -f $_.ProcessId, $nm)
      } catch { }
    }
  } catch { }
  try {
    # netstat fallback when Get-NetTCPConnection is missing (Server 2019 core etc.)
    $lines = & netstat.exe -ano -p tcp 2>$null
    foreach ($line in $lines) {
      if ($line -notmatch ':8000\s+.*LISTENING\s+(\d+)\s*$') { continue }
      $opid = [int]$Matches[1]
      if ($opid -gt 0 -and $opid -ne $PID) {
        cmd.exe /c "taskkill /F /PID $opid /T >nul 2>&1" | Out-Null
        L "stopped port-8000 pid $opid"
      }
    }
  } catch { }
  Start-Sleep -Seconds 3
}
function Remove-TreeLongPath([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  Stop-DongdaemunHolders $Path
  # Prefer rename-aside: locked trees often rename even when delete fails.
  # NEVER robocopy /MIR empty→huge tree here — that hangs for many minutes on locks.
  $parent = Split-Path -Parent $Path
  $leaf = Split-Path -Leaf $Path
  for ($i = 1; $i -le 3; $i++) {
    $bakName = "{0}.old-{1}-{2}" -f $leaf, (Get-Date -Format 'HHmmss'), $i
    try {
      Rename-Item -LiteralPath $Path -NewName $bakName -ErrorAction Stop
      L "renamed locked tree -> $bakName (delete later)"
      $bak = Join-Path $parent $bakName
      Start-Process -FilePath "cmd.exe" -ArgumentList @(
        "/c", "timeout /t 2 /nobreak >nul & rmdir /s /q `"$bak`""
      ) -WindowStyle Hidden | Out-Null
      return
    } catch {
      L ("rename wipe retry $i/3: $($_.Exception.Message)")
      Stop-DongdaemunHolders $Path
      Start-Sleep -Seconds 1
    }
  }
  L "wipe deferred (still locked) — overlay-robocopy instead (no MIR delete)"
}
function Copy-TreeRobocopy([string]$Src, [string]$Dst) {
  New-Item -ItemType Directory -Force -Path $Dst | Out-Null
  & robocopy.exe $Src $Dst /E /XD __pycache__ /XF *.pyc `
    /NFL /NDL /NJH /NJS /nc /ns /np /R:1 /W:1 | Out-Host
  $code = [int]$LASTEXITCODE
  if ($code -ge 8) { throw "robocopy failed exit=$code" }
  L "robocopy ok exit=$code"
}

New-Item -ItemType Directory -Force -Path $App | Out-Null
Set-Content -LiteralPath $Log -Value ("FIX-AGENT-NOW " + (Get-Date).ToString("o")) -Encoding UTF8
L "App=$App"

if (-not (Test-Path -LiteralPath $Zip)) {
  L "FAIL: portable.zip 없음. Setup을 끝까지 다시 설치하세요."
  Write-Host "Expected: $Zip"
  Read-Host "Enter"
  exit 1
}
$zi = Get-Item -LiteralPath $Zip
L ("zip ok size=" + $zi.Length + " mtime=" + $zi.LastWriteTime)

L "Stopping old Agent / python holders…"
Stop-DongdaemunHolders $AppRoot

$stagedStartProbe = Join-Path $Stage "DongdaemunReceiving\packaging\start.ps1"
$stagedPyProbe = Join-Path $Stage "DongdaemunReceiving\vendor\python\python.exe"
$tarOk = $false
if ((Test-Path -LiteralPath $stagedStartProbe) -and (Test-Path -LiteralPath $stagedPyProbe)) {
  L "Reusing existing extract-tmp (skip tar — already complete)"
  $tarOk = $true
}

if (-not $tarOk) {
L "Extracting zip — prefer Windows tar (much faster than entry-by-entry)…"
Remove-TreeLongPath $Stage
New-Item -ItemType Directory -Force -Path $Stage | Out-Null
$tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if ($tar) {
  L "Using tar.exe… (no per-file spam; heartbeat every 15s)"
  $tarLog = Join-Path $env:TEMP ("ddr-tar-" + [guid]::NewGuid().ToString("n") + ".log")
  $p = Start-Process -FilePath $tar.Source -ArgumentList @(
    "-xf", (Resolve-Path -LiteralPath $Zip).Path, "-C", $Stage
  ) -PassThru -NoNewWindow -RedirectStandardError $tarLog
  $started = Get-Date
  while (-not $p.HasExited) {
    Start-Sleep -Seconds 15
    try { $p.Refresh() } catch { }
    $secs = [int]((Get-Date) - $started).TotalSeconds
    $bytes = 0L
    try {
      $bytes = (Get-ChildItem -LiteralPath $Stage -Recurse -File -ErrorAction SilentlyContinue |
        Measure-Object -Property Length -Sum).Sum
      if (-not $bytes) { $bytes = 0L }
    } catch { $bytes = 0L }
    L ("tar still running… {0}s, staged ~{1:N0} MB" -f $secs, ($bytes / 1MB))
  }
  try { $p.Refresh() } catch { }
  try { $null = $p.WaitForExit(5000) } catch { }
  $tarCode = $p.ExitCode
  # HasExited can leave ExitCode null briefly on older Windows — treat staged payload as success.
  $stagedStart = Join-Path $Stage "DongdaemunReceiving\packaging\start.ps1"
  $stagedPy = Join-Path $Stage "DongdaemunReceiving\vendor\python\python.exe"
  $stagedLooksGood = (Test-Path -LiteralPath $stagedStart) -and (Test-Path -LiteralPath $stagedPy)
  if (($null -eq $tarCode -or $tarCode -eq 0) -and $stagedLooksGood) {
    $tarOk = $true
    L ("tar extract ok in {0}s (exit={1})" -f [int]((Get-Date) - $started).TotalSeconds, $tarCode)
  } elseif ($tarCode -eq 0) {
    $tarOk = $true
    L ("tar extract ok in {0}s" -f [int]((Get-Date) - $started).TotalSeconds)
  } else {
    L ("tar exit=$tarCode stagedOk=$stagedLooksGood — falling back to slow ZipFile extract")
    if (Test-Path -LiteralPath $tarLog) {
      Get-Content -LiteralPath $tarLog -Tail 15 -ErrorAction SilentlyContinue | ForEach-Object { L $_ }
    }
    if (-not $stagedLooksGood) {
      Remove-TreeLongPath $Stage
      New-Item -ItemType Directory -Force -Path $Stage | Out-Null
    } else {
      # Partial/odd exit but payload present — keep it, skip ZipFile wipe.
      $tarOk = $true
      L "keeping tar stage (start.ps1 + python present)"
    }
  }
}

if (-not $tarOk) {
  L "ZipFile extract (skip __pycache__, long-path) — can take several minutes…"
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $invalid = [System.IO.Path]::GetInvalidFileNameChars()
  $archive = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $Zip).Path)
  $skipped = 0
  $files = 0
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
      if (Test-ZipDirEntry $entry.FullName $entry.Name ([int64]$entry.Length)) {
        Ensure-Dir $target
        continue
      }
      $parent = Split-Path -Parent $target
      Ensure-Dir $parent
      $longTarget = To-LongPath $target
      if ([System.IO.Directory]::Exists($longTarget)) {
        try { [System.IO.Directory]::Delete($longTarget) } catch {
          Remove-TreeLongPath $target
        }
      }
      if ([System.IO.File]::Exists($longTarget)) { [System.IO.File]::Delete($longTarget) }
      $inStream = $entry.Open()
      try {
        $outStream = [System.IO.File]::Create($longTarget)
        try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose() }
      } finally { $inStream.Dispose() }
      $files++
      if (($files % 500) -eq 0) { L ("extracted files=$files …") }
    }
  } finally {
    $archive.Dispose()
  }
  L ("extract done files=$files skipped_pycache=$skipped")
}
} # end if (-not $tarOk) extract

$inner = Get-ChildItem -LiteralPath $Stage -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $inner) {
  L "FAIL: zip root folder missing after extract"
  Read-Host "Enter"
  exit 2
}
L ("staged root=" + $inner.FullName)

L "Wipe old payload AppRoot…"
try {
  Remove-TreeLongPath $AppRoot
} catch {
  L ("wipe soft-fail: $($_.Exception.Message) — overlay copy")
}
New-Item -ItemType Directory -Force -Path $Payload | Out-Null
New-Item -ItemType Directory -Force -Path $AppRoot | Out-Null
L "robocopy staged -> payload (overlay OK if wipe skipped)…"
Copy-TreeRobocopy -Src $inner.FullName -Dst $AppRoot

$nested = Join-Path $AppRoot "DongdaemunReceiving"
$start = Join-Path $AppRoot "packaging\start.ps1"
if (-not (Test-Path -LiteralPath $start) -and (Test-Path -LiteralPath (Join-Path $nested "packaging\start.ps1"))) {
  L "Flatten nested DongdaemunReceiving\DongdaemunReceiving…"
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
  L "FAIL: payload still incomplete after repair"
  Write-Host "Log: $Log"
  Read-Host "Enter"
  exit 3
}

# Refresh install-from-setup.ps1 from this folder when present (next Setup post-step).
$selfInstall = Join-Path $PSScriptRoot "install-from-setup.ps1"
if (Test-Path -LiteralPath $selfInstall) {
  Copy-Item -LiteralPath $selfInstall -Destination $InstallPs1 -Force
  L "Refreshed AppDir install-from-setup.ps1"
}

# AppDir launcher (real script lives under packaging\)
$launcher = @'
#Requires -Version 5.1
param([switch]$NoBrowser,[switch]$ApiOnly,[ValidateSet("local","lan")][string]$BindMode="local")
$ErrorActionPreference="Stop"
$real=Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"
if(-not(Test-Path -LiteralPath $real)){ throw "Missing $real — run FIX-AGENT-NOW again" }
$a=@(); if($NoBrowser){$a+="-NoBrowser"}; if($ApiOnly){$a+="-ApiOnly"}; if($BindMode){$a+=@("-BindMode",$BindMode)}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @a
exit $LASTEXITCODE
'@
Set-Content -LiteralPath (Join-Path $App "start.ps1") -Value $launcher -Encoding UTF8
L "Wrote AppDir start.ps1 launcher"

$bat = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=%~dp0start.ps1"
if not exist "%START_PS1%" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo start.ps1 missing — run FIX-AGENT-NOW.cmd
  pause
  exit /b 1
)
echo Starting %START_PS1%
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@
Set-Content -LiteralPath (Join-Path $App "start-agent.bat") -Value $bat -Encoding ASCII
L "Wrote start-agent.bat"

L "Starting Agent…"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $start -ApiOnly -NoBrowser -BindMode local
try {
  $r = Invoke-WebRequest "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 10
  L ("HEALTH=" + $r.StatusCode)
} catch {
  L ("HEALTH FAIL: " + $_.Exception.Message)
  $err = Join-Path $AppRoot "packaging\runtime\logs\api.err.log"
  if (Test-Path -LiteralPath $err) {
    L "---- api.err.log ----"
    Get-Content -LiteralPath $err -Tail 30 | ForEach-Object { L $_ }
  }
}

L "Done. Log: $Log"
L "Next: desktop Agent shortcut or $App\start-agent.bat"
Read-Host "Enter"
exit 0
