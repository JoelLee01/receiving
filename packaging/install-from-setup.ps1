#Requires -Version 5.1
# Called by Inno Setup. Extracts portable zip, runs install.ps1, registers autostart (local),
# creates launcher bats. NEVER deletes backend\storage.
param(
  [Parameter(Mandatory = $true)]
  [string]$AppDir
)
$ErrorActionPreference = "Stop"
$Zip = Join-Path $AppDir "package\portable.zip"
$Payload = Join-Path $AppDir "payload"
$Marker = Join-Path $AppDir "install-complete.txt"

if (-not (Test-Path $Zip)) {
  throw "portable.zip missing — rebuild Setup with a verified ZIP"
}

New-Item -ItemType Directory -Force -Path $Payload | Out-Null

# Preserve existing storage across updates
$ExistingStorage = Join-Path $Payload "DongdaemunReceiving\backend\storage"
$BackupStorage = Join-Path $AppDir "storage-backup-temp"
$hadStorage = Test-Path $ExistingStorage
if ($hadStorage) {
  if (Test-Path $BackupStorage) { Remove-Item $BackupStorage -Recurse -Force }
  Copy-Item $ExistingStorage $BackupStorage -Recurse -Force
}

# Ensure desktop shortcut targets exist BEFORE long install work (avoids Windows "찾아보기").
$PairPs1Src = Join-Path $AppDir "show-pairing-code.ps1"
$PairBatSrc = Join-Path $AppDir "show-pairing-code.bat"
$StartBatSrc = Join-Path $AppDir "start-agent.bat"
if (-not (Test-Path -LiteralPath $PairBatSrc)) {
  Set-Content -Path $PairBatSrc -Value "@echo off`r`ncd /d `"%~dp0`"`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0show-pairing-code.ps1`"`r`nexit /b %ERRORLEVEL%`r`n" -Encoding ASCII
}
if (-not (Test-Path -LiteralPath $StartBatSrc)) {
  Set-Content -Path $StartBatSrc -Value @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" set "START_PS1=%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo Local Agent start.ps1 not found.
  echo Re-run DongdaemunReceivingSetup.exe, then try again.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@ -Encoding ASCII
}

# Stop any previous Local Agent so this install can replace files cleanly.
# Never deletes customer backend\storage (backed up above / restored below).
Write-Host "Stopping previous Local Agent (if running)…"
function Stop-LocalAgentProcesses {
  $targets = @()
  try {
    $conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    foreach ($c in @($conns)) {
      if ($c.OwningProcess) { $targets += [int]$c.OwningProcess }
    }
  } catch { }
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
      $_.Name -match '^(python|pythonw|uvicorn)\.exe$' -and
      $_.CommandLine -and
      ($_.CommandLine -match 'uvicorn|backend\.app\.main|DongdaemunReceiving')
    } |
    ForEach-Object { $targets += [int]$_.ProcessId }
  $targets = @($targets | Select-Object -Unique | Where-Object { $_ -gt 0 })
  foreach ($procId in $targets) {
    try {
      Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
      Write-Host "  stopped PID $procId"
    } catch { }
  }
  Start-Sleep -Seconds 1
}
Stop-LocalAgentProcesses

Write-Host "Extracting portable package…"
$stage = Join-Path $AppDir "extract-tmp"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

# Expand-Archive fails on large zips; ZipFile::ExtractToDirectory also fails when an
# entry name contains Windows-illegal chars (e.g. corrupted "README-설치.txt" → README-??.txt).
# Extract entry-by-entry with sanitized path segments. Never touches live backend\storage
# outside the staged tree.
Add-Type -AssemblyName System.IO.Compression.FileSystem
function To-LongPath([string]$Path) {
  if ([string]::IsNullOrWhiteSpace($Path)) { return $Path }
  $full = [System.IO.Path]::GetFullPath($Path)
  if ($full.StartsWith('\\?\')) { return $full }
  if ($full.StartsWith('\\')) { return '\\?\UNC\' + $full.Substring(2) }
  return '\\?\' + $full
}
function Ensure-DirectoryPath([string]$Dir) {
  if ([string]::IsNullOrWhiteSpace($Dir)) { return }
  $long = To-LongPath $Dir
  if ([System.IO.Directory]::Exists($long) -or [System.IO.Directory]::Exists($Dir)) {
    return
  }
  # Zip may emit a 0-byte FILE (e.g. "*.dist-info") then later need a directory.
  if ([System.IO.File]::Exists($long)) {
    [System.IO.File]::Delete($long)
  } elseif (Test-Path -LiteralPath $Dir -PathType Leaf -ErrorAction SilentlyContinue) {
    Remove-Item -LiteralPath $Dir -Force -ErrorAction SilentlyContinue
  }
  # Create parents first (avoids "path not found" when an earlier zip entry
  # left a FILE where a DIRECTORY was required, e.g. "...\backend").
  $parent = Split-Path -Parent $Dir
  if ($parent -and $parent -ne $Dir) { Ensure-DirectoryPath $parent }
  [System.IO.Directory]::CreateDirectory((To-LongPath $Dir)) | Out-Null
}
function Remove-TreeLongPath([string]$Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return }
  $empty = Join-Path $env:TEMP ("ddr-empty-" + [guid]::NewGuid().ToString("n"))
  New-Item -ItemType Directory -Force -Path $empty | Out-Null
  try {
    # Mirror empty → wipe deep trees that Remove-Item cannot delete (MAX_PATH).
    & robocopy.exe $empty $Path /MIR /NFL /NDL /NJH /NJS /nc /ns /np /R:1 /W:1 | Out-Null
  } finally {
    Remove-Item -LiteralPath $empty -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction SilentlyContinue
  }
}
function Copy-TreeRobocopy([string]$Src, [string]$Dst) {
  New-Item -ItemType Directory -Force -Path $Dst | Out-Null
  # robocopy handles long paths better than Copy-Item; skip bytecode caches.
  & robocopy.exe $Src $Dst /E /XD __pycache__ /XF *.pyc `
    /NFL /NDL /NJH /NJS /nc /ns /np /R:1 /W:1 | Out-Host
  $code = [int]$LASTEXITCODE
  # 0-7 = success/partial; 8+ = failure
  if ($code -ge 8) { throw "robocopy failed exit=$code ($Src -> $Dst)" }
  Write-Host "[OK] robocopy exit=$code"
}
function Expand-PortableZip([string]$ZipPath, [string]$Destination) {
  $invalid = [System.IO.Path]::GetInvalidFileNameChars()
  $archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
  $skipped = 0
  try {
    foreach ($entry in $archive.Entries) {
      $nameNorm = $entry.FullName -replace '\\', '/'
      # Bytecode caches are rebuildable and often exceed MAX_PATH under modelscope.
      if ($nameNorm -match '/__pycache__/|\.pyc$') {
        $skipped++
        continue
      }
      $segments = @()
      foreach ($raw in ($entry.FullName -split '[/\\]')) {
        if ([string]::IsNullOrEmpty($raw)) { continue }
        if ($raw -eq '.' -or $raw -eq '..') { throw "Unsafe zip path: $($entry.FullName)" }
        $safe = $raw
        foreach ($ch in $invalid) {
          $safe = $safe.Replace([string]$ch, '_')
        }
        $safe = $safe.TrimEnd(' ', '.')
        if ([string]::IsNullOrEmpty($safe)) { $safe = '_' }
        $segments += $safe
      }
      if ($segments.Count -eq 0) { continue }
      $relative = [string]::Join([string][IO.Path]::DirectorySeparatorChar, $segments)
      $target = Join-Path $Destination $relative

      # Directory markers: trailing slash, empty Name, zero-length folder-like names,
      # and Python metadata dirs (*.dist-info) which zip often emits as 0-byte files.
      $isDir = $entry.FullName.EndsWith('/') -or $entry.FullName.EndsWith('\') `
        -or [string]::IsNullOrEmpty($entry.Name) `
        -or ($entry.Length -eq 0 -and ($entry.Name -match '\.(dist-info|egg-info|data)$')) `
        -or ($entry.Length -eq 0 -and ($entry.Name -notmatch '\.'))
      if ($isDir) {
        Ensure-DirectoryPath $target
        continue
      }

      $parent = Split-Path -Parent $target
      Ensure-DirectoryPath $parent
      $longTarget = To-LongPath $target
      if ([System.IO.File]::Exists($longTarget)) {
        [System.IO.File]::Delete($longTarget)
      } elseif ([System.IO.Directory]::Exists($longTarget)) {
        # Prefer directory contents from later file entries; leave dir in place.
        Remove-TreeLongPath $target
      }
      # Stream extract via long-path FileStream (ExtractToFile hits MAX_PATH).
      $inStream = $entry.Open()
      try {
        $outStream = [System.IO.File]::Create($longTarget)
        try {
          $inStream.CopyTo($outStream)
        } finally {
          $outStream.Dispose()
        }
      } finally {
        $inStream.Dispose()
      }
    }
  } finally {
    $archive.Dispose()
  }
  if ($skipped -gt 0) { Write-Host "[OK] skipped $skipped __pycache__/.pyc zip entries" }
}
try {
  Expand-PortableZip -ZipPath $Zip -Destination $stage
} catch {
  throw "Zip extract failed: $($_.Exception.Message)"
}
$inner = Get-ChildItem $stage -Directory | Select-Object -First 1
if (-not $inner) { throw "ZIP layout invalid" }

# Replace payload app files but restore storage afterward (long-path safe wipe).
$AppRoot = Join-Path $Payload "DongdaemunReceiving"
if (Test-Path -LiteralPath $Payload) {
  Get-ChildItem $Payload -Force -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.Name -eq "KEEP") { return }
    Remove-TreeLongPath $_.FullName
  }
}
New-Item -ItemType Directory -Force -Path $Payload | Out-Null
Write-Host "Copying staged tree with robocopy (long-path safe)…"
Copy-TreeRobocopy -Src $inner.FullName -Dst $AppRoot

# Flatten accidental nesting from older partial installs.
$nestedRoot = Join-Path $AppRoot "DongdaemunReceiving"
$StartPs1Check = Join-Path $AppRoot "packaging\start.ps1"
if (-not (Test-Path -LiteralPath $StartPs1Check) -and (Test-Path -LiteralPath (Join-Path $nestedRoot "packaging\start.ps1"))) {
  Write-Host "Flattening nested DongdaemunReceiving\DongdaemunReceiving…"
  $flatTmp = Join-Path $Payload "DongdaemunReceiving-flat-tmp"
  Remove-TreeLongPath $flatTmp
  Copy-TreeRobocopy -Src $nestedRoot -Dst $flatTmp
  Remove-TreeLongPath $AppRoot
  Rename-Item -LiteralPath $flatTmp -NewName "DongdaemunReceiving"
  $StartPs1Check = Join-Path $AppRoot "packaging\start.ps1"
}
if (-not (Test-Path -LiteralPath $StartPs1Check)) {
  throw "Install incomplete: packaging\start.ps1 missing after extract. ZIP/copy failed — re-run Setup or repair-setup-extract.cmd"
}
# AppDir start.ps1 must be a thin wrapper — the real script needs packaging\ as $PSScriptRoot.
$launcherSrc = Join-Path $PSScriptRoot "appdir-start-launcher.ps1"
$launcherDst = Join-Path $AppDir "start.ps1"
if (Test-Path -LiteralPath $launcherSrc) {
  Copy-Item -LiteralPath $launcherSrc -Destination $launcherDst -Force
} else {
  Set-Content -LiteralPath $launcherDst -Encoding UTF8 -Value @'
#Requires -Version 5.1
param([switch]$NoBrowser,[switch]$ApiOnly,[ValidateSet("local","lan")][string]$BindMode="local")
$ErrorActionPreference="Stop"
$real=Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"
if(-not(Test-Path -LiteralPath $real)){ throw "Missing $real — re-run Setup extract" }
$a=@(); if($NoBrowser){$a+="-NoBrowser"}; if($ApiOnly){$a+="-ApiOnly"}; if($BindMode){$a+=@("-BindMode",$BindMode)}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @a
exit $LASTEXITCODE
'@
}
Write-Host "[OK] start.ps1 present at payload; AppDir launcher written"

$Storage = Join-Path $AppRoot "backend\storage"
if ($hadStorage -and (Test-Path $BackupStorage)) {
  New-Item -ItemType Directory -Force -Path $Storage | Out-Null
  Copy-Item "$BackupStorage\*" $Storage -Recurse -Force
  Remove-Item $BackupStorage -Recurse -Force -ErrorAction SilentlyContinue
  Write-Host "[OK] restored backend\storage from previous install"
} else {
  New-Item -ItemType Directory -Force -Path $Storage | Out-Null
}

# Keep pairing helpers next to shortcuts and inside payload packaging.
if (Test-Path -LiteralPath $PairPs1Src) {
  $pairPackaging = Join-Path $AppRoot "packaging\show-pairing-code.ps1"
  Copy-Item $PairPs1Src $pairPackaging -Force
  $pairApp = Join-Path $AppDir "show-pairing-code.ps1"
  if ((Resolve-Path -LiteralPath $PairPs1Src).Path -ne (Resolve-Path -LiteralPath $pairApp -ErrorAction SilentlyContinue).Path) {
    Copy-Item $PairPs1Src $pairApp -Force
  }
}
Copy-Item (Join-Path $PSScriptRoot "show-pairing-code.bat") $PairBatSrc -Force -ErrorAction SilentlyContinue
if (-not (Test-Path -LiteralPath $PairBatSrc)) {
  Set-Content -Path $PairBatSrc -Value "@echo off`r`ncd /d `"%~dp0`"`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0show-pairing-code.ps1`"`r`nexit /b %ERRORLEVEL%`r`n" -Encoding ASCII
}
$startAgent = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "START_PS1=%~dp0start.ps1"
if not exist "%START_PS1%" set "START_PS1=$AppRoot\packaging\start.ps1"
if not exist "%START_PS1%" set "START_PS1=%~dp0payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" set "START_PS1=%LOCALAPPDATA%\DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1"
if not exist "%START_PS1%" (
  echo Local Agent start.ps1 not found.
  echo Run repair-setup-extract.cmd or re-run DongdaemunReceivingSetup.exe.
  pause
  exit /b 1
)
echo Starting Local Agent...
powershell -NoProfile -ExecutionPolicy Bypass -File "%START_PS1%" -ApiOnly -NoBrowser -BindMode local
exit /b %ERRORLEVEL%
"@
Set-Content -Path $StartBatSrc -Value $startAgent -Encoding ASCII

# Run package install (venv/wheels/models) without wiping storage
$InstallPs1 = Join-Path $AppRoot "packaging\install.ps1"
if (Test-Path $InstallPs1) {
  Push-Location (Join-Path $AppRoot "packaging")
  try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $InstallPs1
  } finally {
    Pop-Location
  }
}

# Autostart local API only (Quiet = register task without blocking Setup on long start)
$Auto = Join-Path $AppRoot "packaging\install-autostart.ps1"
$StartPs1 = Join-Path $AppRoot "packaging\start.ps1"
if (Test-Path $Auto) {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Auto -ApiOnly -BindMode local -Quiet
  if (Test-Path $StartPs1) {
    # Background one-shot start so the wizard can finish; duplicate health check in start.ps1.
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
      "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
      "-File", "`"$StartPs1`"", "-ApiOnly", "-NoBrowser", "-BindMode", "local"
    ) -WorkingDirectory (Split-Path $StartPs1) -WindowStyle Hidden
    Write-Host "[OK] Agent start launched in background (local bind)"
  }
}

if (-not (Test-Path -LiteralPath $StartPs1)) {
  throw "Install incomplete: start.ps1 still missing before finish marker"
}
Set-Content -Path $Marker -Value ("installed " + (Get-Date).ToString("o") + "`nstart.ps1=" + $StartPs1) -Encoding UTF8
Write-Host "[OK] install-from-setup complete"
Write-Host "[OK] $StartPs1"
exit 0
