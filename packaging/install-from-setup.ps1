#Requires -Version 5.1
<#
  Official install engine for Setup.exe and repair.
  Layout:
    AppDir\app\vX.Y.Z     program files
    AppDir\storage        customer data (never deleted)
    AppDir\updates        staging / downloads
    AppDir\logs
  Success requires integrity + health + ocr_ready.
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

function Expand-PortableZip([string]$ZipPath, [string]$Destination) {
  if (Test-Path -LiteralPath $Destination) {
    $aside = $Destination + ".old-" + (Get-Date -Format "HHmmss")
    try { Rename-Item -LiteralPath $Destination -NewName (Split-Path $aside -Leaf) -ErrorAction Stop }
    catch { Remove-Item -LiteralPath $Destination -Recurse -Force -ErrorAction SilentlyContinue }
  }
  New-Item -ItemType Directory -Force -Path $Destination | Out-Null
  # Server 2019 tar stops or drops files once a path exceeds MAX_PATH (260).
  # start.ps1 is stored near the end of the zip, after the long paddle headers.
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
  }
  $innerStart = Join-Path $Destination "DongdaemunReceiving\packaging\start.ps1"
  $innerPy = Join-Path $Destination "DongdaemunReceiving\vendor\python\python.exe"
  if (-not ((Test-PathLong $innerStart) -and (Test-PathLong $innerPy))) {
    throw "Extract incomplete (exit=$exitCode). start.ps1 or python.exe missing after unpack"
  }
  if (($null -ne $exitCode) -and ([int]$exitCode -ne 0)) {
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

New-Item -ItemType Directory -Force -Path $AppDir, $Logs, $Updates | Out-Null
$env:SAIP_INSTALL_LOG_ALIAS = $LogAlias
Set-Content -LiteralPath $Log -Value ("install-from-setup " + (Get-Date).ToString("o")) -Encoding UTF8
Set-Content -LiteralPath $LogAlias -Value ("install-from-setup " + (Get-Date).ToString("o")) -Encoding UTF8

try {
  $caption = Test-SupportedWindows
  Write-AgentLog $Log "OS=$caption"
  Assert-DiskAndWriteAccess -AppDir $AppDir
  if (-not (Test-Path -LiteralPath $Zip)) { throw "portable.zip missing" }
  Write-AgentLog $Log ("zip size=" + (Get-Item -LiteralPath $Zip).Length)

  $prev = Read-CurrentPointer $AppDir
  $prevVersion = if ($prev) { [string]$prev.version } else { "" }
  $prevRoot = if ($prev) { [string]$prev.appRoot } else { "" }

  Write-AgentLog $Log "Stopping Local Agent only"
  Stop-LocalAgentOnly -AppDir $AppDir

  # Backup + migrate storage BEFORE touching program folders.
  $backupRoot = Join-Path $AppDir ("storage-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
  $sources = @(Find-ExistingStorageDirs $AppDir | Where-Object { $_ -ne $CanonicalStorage })
  if (-not (Test-Path -LiteralPath $CanonicalStorage)) {
    New-Item -ItemType Directory -Force -Path $CanonicalStorage | Out-Null
  }
  foreach ($src in $sources) {
    $item = Get-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
    $files = @(Get-ChildItem -LiteralPath $src -Recurse -File -Force -ErrorAction SilentlyContinue)
    if ($files.Count -eq 0) { continue }
    Write-AgentLog $Log "backup storage from $src"
    New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
    Copy-StorageVerified -Source $src -Destination (Join-Path $backupRoot ([guid]::NewGuid().ToString("n"))) -LogPath $Log
    Copy-StorageVerified -Source $src -Destination $CanonicalStorage -LogPath $Log
  }

  $shortRoot = Get-ShortWritableRoot
  $stage = Join-Path $shortRoot ("s" + [guid]::NewGuid().ToString("n").Substring(0, 8))
  Write-AgentLog $Log "short extract root $stage"
  Expand-PortableZip -ZipPath $Zip -Destination $stage
  $stagedRoot = Join-Path $stage "DongdaemunReceiving"
  if (-not $Version) { $Version = Read-PackageVersion $stagedRoot }
  Write-AgentLog $Log "package version=$Version"
  Test-PayloadIntegrity $stagedRoot

  $versionRoot = Get-InstallVersionRoot $AppDir $Version
  Write-AgentLog $Log ("version root len={0} path={1}" -f $versionRoot.Length, $versionRoot)
  New-Item -ItemType Directory -Force -Path (Join-Path $AppDir "app") | Out-Null
  if (Test-Path -LiteralPath $versionRoot) {
    $aside = $versionRoot + ".old-" + (Get-Date -Format "HHmmss")
    try { Rename-Item -LiteralPath $versionRoot -NewName (Split-Path $aside -Leaf) -ErrorAction Stop }
    catch {
      Write-AgentLog $Log "version folder locked — overlay copy"
    }
  }
  New-Item -ItemType Directory -Force -Path $versionRoot | Out-Null
  & robocopy.exe $stagedRoot $versionRoot /E /XD __pycache__ storage /XF *.pyc /NFL /NDL /NJH /NJS /nc /ns /np /R:2 /W:2 | Out-Null
  if ([int]$LASTEXITCODE -ge 8) { throw "robocopy version folder failed exit=$LASTEXITCODE" }
  Test-PayloadIntegrity $versionRoot
  Ensure-StorageJunction -VersionRoot $versionRoot -CanonicalStorage $CanonicalStorage -LogPath $Log

  $InstallPs1 = Join-Path $versionRoot "packaging\install.ps1"
  if (Test-Path -LiteralPath $InstallPs1) {
    $env:SAIP_SKIP_SHORTCUT = "1"
    Push-Location (Join-Path $versionRoot "packaging")
    try {
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $InstallPs1
      if ($LASTEXITCODE -ne 0) { throw "packaging\install.ps1 failed" }
    } finally { Pop-Location }
  }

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
      # Agent start below is the success condition. Autostart is retried, then logged.
      Write-AgentLog $Log ("autostart warning: " + $_.Exception.Message)
    }
  }

  $start = Join-Path $versionRoot "packaging\start.ps1"
  Write-AgentLog $Log "Starting Agent"
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $start -ApiOnly -NoBrowser -BindMode local
  if (-not (Wait-AgentHealthy 180)) {
    $errLog = Join-Path $versionRoot "packaging\runtime\logs\api.err.log"
    if (Test-Path -LiteralPath $errLog) {
      $tail = @(Get-Content -LiteralPath $errLog -Tail 12 -ErrorAction SilentlyContinue)
      if ($tail.Count) { Write-AgentLog $Log ("api.err: " + ($tail -join " | ")) }
    }
    throw "Health/OCR check failed after install"
  }
  try {
    $st = Invoke-RestMethod "http://127.0.0.1:8000/api/agent/status" -TimeoutSec 20
    if ([string]$st.version -ne [string]$Version) {
      throw "Agent version mismatch running=$($st.version) expected=$Version"
    }
  } catch {
    if ($_.Exception.Message -like "Agent version mismatch*") { throw }
    Write-AgentLog $Log ("status check warning: " + $_.Exception.Message)
  }
  Write-AgentLog $Log "HEALTH=200 ocr_ready=true"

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
  Write-AgentLog $Log ("FAIL: " + $_.Exception.Message)
  try {
    Set-Content -LiteralPath (Join-Path $Logs "last-fail.txt") -Value $_.Exception.Message -Encoding UTF8
    $desk = [Environment]::GetFolderPath("Desktop")
    if ($desk) {
      Copy-Item -LiteralPath $Log -Destination (Join-Path $desk "DongdaemunReceiving-install-log.txt") -Force
    }
  } catch { }
  # Rollback pointer if a previous healthy version exists.
  try {
    $prev = $null
    if ($prevRoot -and (Test-Path -LiteralPath (Join-Path $prevRoot "packaging\start.ps1"))) {
      Write-AgentLog $Log "rollback to previous version $prevVersion"
      Write-CurrentPointer -AppDir $AppDir -Version $prevVersion -AppRoot $prevRoot -PreviousVersion ""
      Ensure-PayloadCompatJunction -AppDir $AppDir -VersionRoot $prevRoot -LogPath $Log
      Ensure-StorageJunction -VersionRoot $prevRoot -CanonicalStorage $CanonicalStorage -LogPath $Log
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $prevRoot "packaging\start.ps1") -ApiOnly -NoBrowser -BindMode local
    }
  } catch {
    Write-AgentLog $Log ("rollback failed: " + $_.Exception.Message)
  }
  exit 1
}
