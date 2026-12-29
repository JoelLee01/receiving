#Requires -Version 5.1
<#
  Incremental updater. Downloads only the published patch, verifies SHA-256,
  installs into app\vNEW, switches current after health check, rolls back on failure.
  Never touches AppDir\storage contents except keeping the junction.
#>
param(
  [string]$AppDir = "",
  [switch]$Quiet
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "agent-common.ps1")
$AppDir = Get-AgentAppDir $AppDir
$Log = Join-Path $AppDir "logs\update-agent.log"
$ManifestUrl = "https://ocr-receiving.vercel.app/releases/update-manifest.json"

function Write-U([string]$m) { Write-AgentLog $Log $m }

try {
  $ptr = Read-CurrentPointer $AppDir
  if (-not $ptr -or -not $ptr.appRoot) {
    if (-not $Quiet) { Write-U "no current version — skip update" }
    exit 0
  }
  $manifest = Invoke-RestMethod -Uri $ManifestUrl -TimeoutSec 15
  if (-not $manifest.latestVersion) { exit 0 }
  $latest = [string]$manifest.latestVersion
  $current = [string]$ptr.version
  if ($latest -eq $current) {
    if (-not $Quiet) { Write-U "already latest $current" }
    exit 0
  }
  if (-not $manifest.patch -or -not $manifest.patch.url -or -not $manifest.patch.sha256) {
    throw "update manifest missing patch url/sha256"
  }

  Write-U "update available $current -> $latest"
  $updates = Join-Path $AppDir "updates"
  New-Item -ItemType Directory -Force -Path $updates | Out-Null
  $patchZip = Join-Path $updates ("patch-" + $latest + ".zip")
  Invoke-WebRequest -Uri $manifest.patch.url -OutFile $patchZip -UseBasicParsing -TimeoutSec 120
  $hash = (Get-FileHash -LiteralPath $patchZip -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($hash -ne ([string]$manifest.patch.sha256).ToLowerInvariant()) {
    throw "patch sha256 mismatch"
  }

  $stage = Join-Path $updates ("patch-stage-" + $latest)
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  & tar.exe -xf $patchZip -C $stage
  $patchApp = Join-Path $stage "app"
  if (-not (Test-Path $patchApp)) { $patchApp = $stage }

  Stop-LocalAgentOnly
  $newRoot = Get-VersionAppRoot $AppDir $latest
  if (Test-Path $newRoot) {
    Rename-Item $newRoot ($newRoot + ".old-" + (Get-Date -Format "HHmmss")) -ErrorAction SilentlyContinue
  }
  New-Item -ItemType Directory -Force -Path $newRoot | Out-Null
  & robocopy.exe $ptr.appRoot $newRoot /E /XD __pycache__ storage /XF *.pyc /NFL /NDL /NJH /NJS /nc /ns /np /R:2 /W:2 | Out-Null
  if ([int]$LASTEXITCODE -ge 8) { throw "copy current version failed" }

  Get-ChildItem -LiteralPath $patchApp -Filter *.py -File -ErrorAction SilentlyContinue | ForEach-Object {
    Copy-Item $_.FullName (Join-Path $newRoot "backend\app\$($_.Name)") -Force
  }
  $patchPack = Join-Path $stage "packaging"
  if (Test-Path $patchPack) {
    Get-ChildItem $patchPack -File | ForEach-Object {
      Copy-Item $_.FullName (Join-Path $newRoot "packaging\$($_.Name)") -Force
    }
  }

  if ($manifest.files) {
    foreach ($f in $manifest.files) {
      $rel = [string]$f.path
      $expect = ([string]$f.sha256).ToLowerInvariant()
      $local = Join-Path $newRoot ($rel -replace '/', '\')
      if (-not (Test-Path -LiteralPath $local)) { throw "missing after patch: $rel" }
      $got = (Get-FileHash -LiteralPath $local -Algorithm SHA256).Hash.ToLowerInvariant()
      if ($got -ne $expect) { throw "hash mismatch: $rel" }
    }
  }

  Test-PayloadIntegrity $newRoot
  Ensure-StorageJunction -VersionRoot $newRoot -CanonicalStorage (Join-Path $AppDir "storage") -LogPath $Log
  Write-CurrentPointer -AppDir $AppDir -Version $latest -AppRoot $newRoot -PreviousVersion $current
  Ensure-PayloadCompatJunction -AppDir $AppDir -VersionRoot $newRoot -LogPath $Log

  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $newRoot "packaging\start.ps1") -ApiOnly -NoBrowser -BindMode local
  if (-not (Wait-AgentHealthy 50)) { throw "health failed after update" }
  $Auto = Join-Path $newRoot "packaging\install-autostart.ps1"
  if (Test-Path -LiteralPath $Auto) {
    try {
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Auto -ApiOnly -BindMode local -Quiet
      if ($LASTEXITCODE -ne 0) { throw "autostart exit=$LASTEXITCODE" }
      Write-U "autostart re-registered"
    } catch {
      Write-U ("autostart warning: " + $_.Exception.Message)
    }
  }
  Write-U "update ok $latest"
  exit 0
}
catch {
  Write-U ("FAIL: " + $_.Exception.Message)
  try {
    $ptr = Read-CurrentPointer $AppDir
    if ($ptr -and $ptr.previousVersion) {
      $oldRoot = Get-VersionAppRoot $AppDir ([string]$ptr.previousVersion)
      if (Test-Path (Join-Path $oldRoot "packaging\start.ps1")) {
        Write-U "rollback to $($ptr.previousVersion)"
        Write-CurrentPointer -AppDir $AppDir -Version $ptr.previousVersion -AppRoot $oldRoot -PreviousVersion ""
        Ensure-PayloadCompatJunction -AppDir $AppDir -VersionRoot $oldRoot -LogPath $Log
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $oldRoot "packaging\start.ps1") -ApiOnly -NoBrowser -BindMode local
      }
    } elseif ($ptr -and $ptr.appRoot) {
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $ptr.appRoot "packaging\start.ps1") -ApiOnly -NoBrowser -BindMode local
    }
  } catch {
    Write-U ("rollback failed: " + $_.Exception.Message)
  }
  if ($Quiet) { exit 0 }
  exit 1
}
