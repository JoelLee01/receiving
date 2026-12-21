#Requires -Version 5.1
<#
  Official install engine for Setup.exe.
  Extract and verify in staging first. Switch the running program only after
  Agent health + OCR checks succeed. Never delete storage.
#>
param(
  [Parameter(Mandatory = $true)]
  [string]$AppDir,
  [string]$Version = ""
)
$ErrorActionPreference = "Stop"
try { Set-Location -LiteralPath $env:TEMP } catch { }

. (Join-Path $PSScriptRoot "agent-common.ps1")

$Zip = Join-Path $AppDir "package\portable.zip"
$Logs = Join-Path $AppDir "logs"
$Updates = Join-Path $AppDir "updates"
$CanonicalStorage = Join-Path $AppDir "storage"
$Marker = Join-Path $AppDir "install-complete.txt"
$Log = Join-Path $Logs "install-from-setup.log"
$LogAlias = Join-Path $AppDir "install-from-setup.log"
$FailFile = Join-Path $Logs "last-fail.txt"

$script:Stage = "init"
$script:StageCode = 1
$script:FailPath = $AppDir
$script:AgentStopped = $false
$script:PreviousStart = $null

function Set-InstallStage([string]$Name, [int]$Code, [string]$Path) {
  $script:Stage = $Name
  $script:StageCode = $Code
  if ($Path) { $script:FailPath = $Path }
  Write-AgentLog $Log ("STAGE {0} code={1} path={2}" -f $Name, $Code, $script:FailPath)
}

function Expand-PortableZip([string]$ZipPath, [string]$Destination) {
  if (Test-Path -LiteralPath $Destination) {
    Remove-Item -LiteralPath $Destination -Recurse -Force -ErrorAction SilentlyContinue
  }
  New-Item -ItemType Directory -Force -Path $Destination | Out-Null
  Write-AgentLog $Log ("extract dest len={0} path={1}" -f $Destination.Length, $Destination)
  $zipFull = (Resolve-Path -LiteralPath $ZipPath).Path
  $started = Get-Date
  $exitCode = $null
  $tar = Get-Command tar.exe -ErrorAction SilentlyContinue
  if ($tar) {
    Write-AgentLog $Log "tar extract start"
    $p = Start-Process -FilePath $tar.Source -ArgumentList @("-xf", $zipFull, "-C", $Destination) -PassThru -NoNewWindow
    while (-not $p.HasExited) {
      Start-Sleep -Seconds 10
      try { $p.Refresh() } catch { }
      Write-AgentLog $Log ("tar still running… {0}s" -f [int]((Get-Date) - $started).TotalSeconds)
    }
    try { $p.WaitForExit() } catch { }
    try { $p.Refresh() } catch { }
    $exitCode = $p.ExitCode
    Write-AgentLog $Log ("tar exit={0}" -f $exitCode)
  } else {
    Write-AgentLog $Log "tar.exe missing — ZipFile extract"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zipFull, $Destination)
    $exitCode = 0
  }
  $innerStart = Join-Path $Destination "DongdaemunReceiving\packaging\start.ps1"
  $innerPy = Join-Path $Destination "DongdaemunReceiving\vendor\python\python.exe"
  if (-not ((Test-PathLong $innerStart) -and (Test-PathLong $innerPy))) {
    $script:FailPath = $Destination
    throw "Extract incomplete (exit=$exitCode). start.ps1 or python.exe missing after unpack"
  }
  if (($null -ne $exitCode) -and ([int]$exitCode -ne 0)) {
    $script:FailPath = $ZipPath
    throw "Extract failed tar exit=$exitCode"
  }
  Write-AgentLog $Log ("extract ok in {0}s" -f [int]((Get-Date) - $started).TotalSeconds)
}

function Write-AppDirLaunchers([string]$VersionRoot) {
  $pairBat = Join-Path $AppDir "show-pairing-code.bat"
  $startBat = Join-Path $AppDir "start-agent.bat"
  foreach ($name in @("show-pairing-code.ps1", "show-pairing-code.bat", "agent-common.ps1", "update-agent.ps1", "install-from-setup.ps1")) {
    $src = Join-Path $PSScriptRoot $name
    $dst = Join-Path $AppDir $name
    if (-not (Test-Path -LiteralPath $src)) { continue }
    $srcFull = [System.IO.Path]::GetFullPath($src)
    $dstFull = [System.IO.Path]::GetFullPath($dst)
    if ($srcFull -ne $dstFull) { Copy-Item -LiteralPath $src -Destination $dst -Force }
  }
  $launcher = @'
#Requires -Version 5.1
param([switch]$NoBrowser,[switch]$ApiOnly,[ValidateSet("local","lan")][string]$BindMode="local")
$ErrorActionPreference="Stop"
$AppDir=$PSScriptRoot
$current=Join-Path $AppDir "current.json"
$real=$null
if(Test-Path -LiteralPath $current){
  $ptr=Get-Content -LiteralPath $current -Raw -Encoding UTF8 | ConvertFrom-Json
  if($ptr.appRoot){ $real=Join-Path $ptr.appRoot "packaging\start.ps1" }
}
if(-not $real -or -not (Test-Path -LiteralPath $real)){
  $real=Join-Path $AppDir "payload\DongdaemunReceiving\packaging\start.ps1"
}
if(-not(Test-Path -LiteralPath $real)){ throw "Missing start.ps1 — re-run DongdaemunReceivingSetup.exe" }
$upd=Join-Path $AppDir "update-agent.ps1"
if(Test-Path -LiteralPath $upd){
  try { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $upd -AppDir $AppDir -Quiet } catch { }
}
$a=@(); if($NoBrowser){$a+="-NoBrowser"}; if($ApiOnly){$a+="-ApiOnly"}; if($BindMode){$a+=@("-BindMode",$BindMode)}
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $real @a
exit $LASTEXITCODE
'@
  Set-Content -LiteralPath (Join-Path $AppDir "start.ps1") -Value $launcher -Encoding UTF8
  $bat = @"
@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if exist "%~dp0start.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -ApiOnly -NoBrowser -BindMode local
  exit /b %ERRORLEVEL%
)
echo Local Agent start.ps1 not found.
echo Re-run DongdaemunReceivingSetup.exe, then try again.
pause
exit /b 1
"@
  Set-Content -LiteralPath $startBat -Value $bat -Encoding ASCII
  if (-not (Test-Path -LiteralPath $pairBat)) {
    Set-Content -Path $pairBat -Value "@echo off`r`ncd /d `"%~dp0`"`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0show-pairing-code.ps1`"`r`nexit /b %ERRORLEVEL%`r`n" -Encoding ASCII
  }
}

function Write-InstallFailure([string]$Message) {
  $text = @(
    "stage=$($script:Stage)"
    "code=$($script:StageCode)"
    "path=$($script:FailPath)"
    "message=$Message"
  ) -join "`r`n"
  Write-AgentLog $Log ("FAIL stage={0} code={1} path={2} message={3}" -f $script:Stage, $script:StageCode, $script:FailPath, $Message)
  try {
    Set-Content -LiteralPath $FailFile -Value $text -Encoding UTF8
    $desk = [Environment]::GetFolderPath("Desktop")
    if ($desk) {
      Copy-Item -LiteralPath $Log -Destination (Join-Path $desk "DongdaemunReceiving-install-log.txt") -Force
      Set-Content -LiteralPath (Join-Path $desk "DongdaemunReceiving-install-fail.txt") -Value $text -Encoding UTF8
    }
  } catch { }
}

New-Item -ItemType Directory -Force -Path $AppDir, $Logs, $Updates | Out-Null
$env:SAIP_INSTALL_LOG_ALIAS = $LogAlias
Set-Content -LiteralPath $Log -Value ("install-from-setup " + (Get-Date).ToString("o")) -Encoding UTF8
Set-Content -LiteralPath $LogAlias -Value ("install-from-setup " + (Get-Date).ToString("o")) -Encoding UTF8

try {
  Set-InstallStage "precheck" 10 $AppDir
  $caption = Test-SupportedWindows
  $osArch = $env:PROCESSOR_ARCHITECTURE
  if ($env:PROCESSOR_ARCHITEW6432) { $osArch = $env:PROCESSOR_ARCHITEW6432 }
  Write-AgentLog $Log ("OS=$caption processArch=$($env:PROCESSOR_ARCHITECTURE) osArch=$osArch powershell=$PSHOME")
  Assert-DiskAndWriteAccess -AppDir $AppDir
  if (-not (Test-Path -LiteralPath $Zip)) { throw "portable.zip missing" }
  Write-AgentLog $Log ("zip size=" + (Get-Item -LiteralPath $Zip).Length)

  $script:PreviousStart = Get-PreviousAgentStart $AppDir
  $prev = Read-CurrentPointer $AppDir
  $prevVersion = if ($prev) { [string]$prev.version } else { "" }
  Write-AgentLog $Log ("previous start=" + $(if ($script:PreviousStart) { $script:PreviousStart } else { "(none)" }))

  # Staging first. The installed program and running Agent stay untouched until verification passes.
  Set-InstallStage "extract-staging" 30 $Zip
  $shortRoot = Get-ShortWritableRoot
  $stage = Join-Path $shortRoot ("s" + [guid]::NewGuid().ToString("n").Substring(0, 8))
  Write-AgentLog $Log "short extract root $stage"
  Expand-PortableZip -ZipPath $Zip -Destination $stage
  $stagedRoot = Join-Path $stage "DongdaemunReceiving"
  if (-not $Version) { $Version = Read-PackageVersion $stagedRoot }
  Write-AgentLog $Log "package version=$Version"

  Set-InstallStage "verify-staging" 40 $stagedRoot
  Test-PayloadIntegrity $stagedRoot

  Set-InstallStage "apply-staging" 50 $stagedRoot
  $versionRoot = Get-InstallVersionRoot $AppDir $Version
  Write-AgentLog $Log ("version root len={0} path={1}" -f $versionRoot.Length, $versionRoot)
  $script:FailPath = $versionRoot
  $parent = Split-Path -Parent $versionRoot
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  if (Test-Path -LiteralPath $versionRoot) {
    $aside = $versionRoot + ".old-" + (Get-Date -Format "HHmmss")
    try { Rename-Item -LiteralPath $versionRoot -NewName (Split-Path $aside -Leaf) -ErrorAction Stop }
    catch { Write-AgentLog $Log "version folder locked — overlay copy" }
  }
  New-Item -ItemType Directory -Force -Path $versionRoot | Out-Null
  & robocopy.exe $stagedRoot $versionRoot /E /XD __pycache__ storage /XF *.pyc /NFL /NDL /NJH /NJS /nc /ns /np /R:2 /W:2 | Out-Null
  if ([int]$LASTEXITCODE -ge 8) { throw "robocopy version folder failed exit=$LASTEXITCODE" }

  Set-InstallStage "verify-applied" 55 $versionRoot
  Test-PayloadIntegrity $versionRoot

  # Stop only after the new files are staged and verified.
  Set-InstallStage "stop-agent" 20 $AppDir
  Stop-LocalAgentOnly -AppDir $AppDir
  $script:AgentStopped = $true

  Set-InstallStage "storage-backup" 25 $CanonicalStorage
  $backupRoot = Join-Path $AppDir ("storage-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
  $sources = @(Find-ExistingStorageDirs $AppDir | Where-Object { $_ -ne $CanonicalStorage })
  if (-not (Test-Path -LiteralPath $CanonicalStorage)) {
    New-Item -ItemType Directory -Force -Path $CanonicalStorage | Out-Null
  }
  foreach ($src in $sources) {
    $item = Get-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
    $stats = Get-TreeStatsLong $src
    if ($stats.Count -eq 0) { continue }
    Write-AgentLog $Log "backup storage from $src"
    $script:FailPath = $src
    New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
    Copy-StorageVerified -Source $src -Destination (Join-Path $backupRoot ([guid]::NewGuid().ToString("n"))) -LogPath $Log
    Copy-StorageVerified -Source $src -Destination $CanonicalStorage -LogPath $Log
  }
  Ensure-StorageJunction -VersionRoot $versionRoot -CanonicalStorage $CanonicalStorage -LogPath $Log

  $InstallPs1 = Join-Path $versionRoot "packaging\install.ps1"
  if (Test-Path -LiteralPath $InstallPs1) {
    Set-InstallStage "runtime-check" 56 $InstallPs1
    $env:SAIP_SKIP_SHORTCUT = "1"
    Push-Location (Join-Path $versionRoot "packaging")
    try {
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $InstallPs1
      if ($LASTEXITCODE -ne 0) { throw "packaging\install.ps1 failed exit=$LASTEXITCODE" }
    } finally { Pop-Location }
  }

  if ($env:SAIP_INSTALL_FAIL_STAGE -eq "health") {
    Set-InstallStage "health" 70 "http://127.0.0.1:8000/health"
    throw "forced health failure for rollback test"
  }

  Set-InstallStage "start-agent" 60 (Join-Path $versionRoot "packaging\start.ps1")
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $versionRoot "packaging\start.ps1") -ApiOnly -NoBrowser -BindMode local

  Set-InstallStage "health" 70 "http://127.0.0.1:8000/api/agent/status"
  if (-not (Wait-AgentHealthy -Seconds 180 -ExpectedVersion $Version)) {
    $errLog = Join-Path $versionRoot "packaging\runtime\logs\api.err.log"
    if (Test-Path -LiteralPath $errLog) {
      $tail = @(Get-Content -LiteralPath $errLog -Tail 12 -ErrorAction SilentlyContinue)
      if ($tail.Count) { Write-AgentLog $Log ("api.err: " + ($tail -join " | ")) }
    }
    throw "Health/OCR check failed after install"
  }
  Write-AgentLog $Log "HEALTH=200 ocr_ready=true version=$Version"

  # Commit only after the new Agent is healthy.
  Set-InstallStage "commit" 80 $versionRoot
  Write-CurrentPointer -AppDir $AppDir -Version $Version -AppRoot $versionRoot -PreviousVersion $prevVersion
  Ensure-PayloadCompatJunction -AppDir $AppDir -VersionRoot $versionRoot -LogPath $Log
  Write-AppDirLaunchers $versionRoot

  $Auto = Join-Path $versionRoot "packaging\install-autostart.ps1"
  if (Test-Path -LiteralPath $Auto) {
    try {
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Auto -ApiOnly -BindMode local -Quiet
      if ($LASTEXITCODE -ne 0) { throw "autostart exit=$LASTEXITCODE" }
      Write-AgentLog $Log "autostart registered"
    } catch {
      Write-AgentLog $Log ("autostart warning: " + $_.Exception.Message)
    }
  }

  try {
    if (Test-Path -LiteralPath $stage) {
      Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
  } catch { }

  Set-Content -Path $Marker -Value ("installed " + (Get-Date).ToString("o") + "`nversion=$Version`nroot=$versionRoot") -Encoding UTF8
  Write-AgentLog $Log "install-from-setup complete"
  exit 0
}
catch {
  Write-InstallFailure $_.Exception.Message
  if ($script:AgentStopped -and $script:PreviousStart -and (Test-PathLong $script:PreviousStart)) {
    try {
      Write-AgentLog $Log ("rollback start " + $script:PreviousStart)
      Stop-LocalAgentOnly -AppDir $AppDir
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script:PreviousStart -ApiOnly -NoBrowser -BindMode local
    } catch {
      Write-AgentLog $Log ("rollback failed: " + $_.Exception.Message)
    }
  }
  exit $script:StageCode
}
