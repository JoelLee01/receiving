#Requires -Version 5.1
# Shared helpers for Setup install, update, and rollback.
# Never deletes canonical storage.

function Get-AgentAppDir {
  param([string]$AppDir = "")
  if ($AppDir) { return $AppDir }
  return (Join-Path $env:LOCALAPPDATA "DongdaemunReceiving")
}

function Write-AgentLog {
  param([string]$LogPath, [string]$Message)
  $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message
  Write-Host $line
  if ($LogPath) {
    $dir = Split-Path -Parent $LogPath
    if ($dir -and -not (Test-Path -LiteralPath $dir)) {
      New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
  }
  if ($env:SAIP_INSTALL_LOG_ALIAS) {
    Add-Content -LiteralPath $env:SAIP_INSTALL_LOG_ALIAS -Value $line -Encoding UTF8
  }
}

function Test-SupportedWindows {
  $caption = $null
  $build = 0
  try {
    $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
    $caption = [string]$os.Caption
    $build = [int]$os.BuildNumber
  } catch {
    $caption = [string](Get-WmiObject Win32_OperatingSystem -ErrorAction SilentlyContinue).Caption
    $build = [int][Environment]::OSVersion.Version.Build
  }
  $arch = $env:PROCESSOR_ARCHITECTURE
  if ($arch -notin @("AMD64", "ARM64")) {
    throw "Unsupported architecture: $arch (need x64)"
  }
  # Windows 10 1809 / Server 2019 = 17763
  if ($build -lt 17763) {
    throw "Unsupported Windows build $build. Need Windows 10/11 or Server 2019+."
  }
  if (-not $caption) { $caption = "Windows build $build" }
  return $caption
}

function Assert-DiskAndWriteAccess {
  param([string]$AppDir, [int64]$NeedBytes = 3221225472)
  New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
  $probe = Join-Path $AppDir ("write-probe-" + [guid]::NewGuid().ToString("n") + ".tmp")
  try {
    Set-Content -LiteralPath $probe -Value "ok" -Encoding ASCII
  } catch {
    throw "No write permission: $AppDir"
  } finally {
    Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
  }
  $root = [System.IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $AppDir).Path)
  $drive = Get-PSDrive -Name $root.Substring(0, 1) -ErrorAction SilentlyContinue
  if ($drive -and ($drive.Free -lt $NeedBytes)) {
    throw ("Not enough disk space on {0}: free={1:N0} need={2:N0}" -f $root, $drive.Free, $NeedBytes)
  }
}

function Stop-LocalAgentOnly {
  # Stop only our Agent. Never taskkill every python.exe on the PC.
  $pids = New-Object System.Collections.Generic.List[int]
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
      $cl = [string]$_.CommandLine
      if (-not $cl) { return }
      $ours = $cl.IndexOf("DongdaemunReceiving", [StringComparison]::OrdinalIgnoreCase) -ge 0
      $uvicorn = $cl.IndexOf("uvicorn", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                 $cl.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0
      if ($ours -or $uvicorn) { [void]$pids.Add([int]$_.ProcessId) }
    }
  } catch { }
  try {
    $lines = & netstat.exe -ano -p tcp 2>$null
    foreach ($line in $lines) {
      if ($line -notmatch ':8000\s+.*LISTENING\s+(\d+)\s*$') { continue }
      $opid = [int]$Matches[1]
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$opid" -ErrorAction SilentlyContinue
      $cl = [string]$proc.CommandLine
      if ($cl -and (
          $cl.IndexOf("DongdaemunReceiving", [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
          $cl.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0
        )) {
        [void]$pids.Add($opid)
      }
    }
  } catch { }
  foreach ($procId in ($pids | Select-Object -Unique)) {
    if ($procId -le 0 -or $procId -eq $PID) { continue }
    cmd.exe /c "taskkill /F /PID $procId /T >nul 2>&1" | Out-Null
  }
  Start-Sleep -Seconds 2
}

function Get-CurrentPointerPath([string]$AppDir) {
  return (Join-Path $AppDir "current.json")
}

function Read-CurrentPointer([string]$AppDir) {
  $path = Get-CurrentPointerPath $AppDir
  if (-not (Test-Path -LiteralPath $path)) { return $null }
  return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Write-CurrentPointer {
  param([string]$AppDir, [string]$Version, [string]$AppRoot, [string]$PreviousVersion = "")
  $obj = [ordered]@{
    version = $Version
    appRoot = $AppRoot
    previousVersion = $PreviousVersion
    updatedAt = (Get-Date).ToString("o")
  }
  $json = ($obj | ConvertTo-Json -Depth 4)
  [System.IO.File]::WriteAllText((Get-CurrentPointerPath $AppDir), $json + "`n", (New-Object System.Text.UTF8Encoding $false))
}

function Get-VersionAppRoot([string]$AppDir, [string]$Version) {
  return (Join-Path $AppDir ("app\v{0}" -f $Version))
}

function Find-ExistingStorageDirs([string]$AppDir) {
  $found = @()
  $candidates = @(
    (Join-Path $AppDir "storage"),
    (Join-Path $AppDir "payload\DongdaemunReceiving\backend\storage")
  )
  $appRoot = Join-Path $AppDir "app"
  if (Test-Path -LiteralPath $appRoot) {
    Get-ChildItem -LiteralPath $appRoot -Directory -ErrorAction SilentlyContinue | ForEach-Object {
      $candidates += (Join-Path $_.FullName "backend\storage")
    }
  }
  foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) { $found += $c }
  }
  return $found
}

function Copy-StorageVerified {
  param([string]$Source, [string]$Destination, [string]$LogPath)
  if (-not (Test-Path -LiteralPath $Source)) { throw "storage source missing: $Source" }
  New-Item -ItemType Directory -Force -Path $Destination | Out-Null
  & robocopy.exe $Source $Destination /E /COPY:DAT /R:2 /W:2 /NFL /NDL /NJH /NJS /nc /ns /np | Out-Null
  $code = [int]$LASTEXITCODE
  if ($code -ge 8) { throw "storage copy failed robocopy=$code" }
  $srcFiles = @(Get-ChildItem -LiteralPath $Source -Recurse -File -Force -ErrorAction SilentlyContinue)
  $dstFiles = @(Get-ChildItem -LiteralPath $Destination -Recurse -File -Force -ErrorAction SilentlyContinue)
  $srcBytes = ($srcFiles | Measure-Object Length -Sum).Sum
  $dstBytes = ($dstFiles | Measure-Object Length -Sum).Sum
  if (-not $srcBytes) { $srcBytes = 0 }
  if (-not $dstBytes) { $dstBytes = 0 }
  if ($dstFiles.Count -lt $srcFiles.Count -or $dstBytes -lt $srcBytes) {
    throw "storage verify failed srcFiles=$($srcFiles.Count) dstFiles=$($dstFiles.Count)"
  }
  Write-AgentLog $LogPath ("storage copy verified files={0} bytes={1}" -f $dstFiles.Count, $dstBytes)
}

function Ensure-StorageJunction {
  param([string]$VersionRoot, [string]$CanonicalStorage, [string]$LogPath)
  $link = Join-Path $VersionRoot "backend\storage"
  New-Item -ItemType Directory -Force -Path $CanonicalStorage | Out-Null
  New-Item -ItemType Directory -Force -Path (Join-Path $VersionRoot "backend") | Out-Null
  if (Test-Path -LiteralPath $link) {
    $item = Get-Item -LiteralPath $link -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
      return
    }
    # Real directory from zip skeleton or old layout: keep data by moving aside after canonical exists.
    $aside = Join-Path $VersionRoot ("backend\storage.pre-junction-" + (Get-Date -Format "yyyyMMddHHmmss"))
    Rename-Item -LiteralPath $link -NewName (Split-Path $aside -Leaf)
  }
  cmd.exe /c "mklink /J `"$link`" `"$CanonicalStorage`"" | Out-Null
  if (-not (Test-Path -LiteralPath $link)) {
    throw "Failed to create storage junction: $link -> $CanonicalStorage"
  }
  Write-AgentLog $LogPath "storage junction $link -> $CanonicalStorage"
}

function Ensure-PayloadCompatJunction {
  param([string]$AppDir, [string]$VersionRoot, [string]$LogPath)
  $payload = Join-Path $AppDir "payload"
  $compat = Join-Path $payload "DongdaemunReceiving"
  New-Item -ItemType Directory -Force -Path $payload | Out-Null
  if (Test-Path -LiteralPath $compat) {
    $item = Get-Item -LiteralPath $compat -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
      cmd.exe /c "rmdir `"$compat`"" | Out-Null
    } else {
      $asideName = "DongdaemunReceiving.legacy-" + (Get-Date -Format "yyyyMMddHHmmss")
      try {
        Rename-Item -LiteralPath $compat -NewName $asideName -ErrorAction Stop
        Write-AgentLog $LogPath "legacy payload renamed to $asideName"
      } catch {
        # BE/Server PCs often keep this folder locked. Versioned appRoot is enough to run.
        Write-AgentLog $LogPath ("legacy payload locked, skip rename: " + $_.Exception.Message)
        return
      }
    }
  }
  cmd.exe /c "mklink /J `"$compat`" `"$VersionRoot`"" | Out-Null
  if (-not (Test-Path -LiteralPath (Join-Path $compat "packaging\start.ps1"))) {
    Write-AgentLog $LogPath "compat junction missing start.ps1 — continuing with appRoot launcher"
    return
  }
  Write-AgentLog $LogPath "compat junction payload\\DongdaemunReceiving -> $VersionRoot"
}

function Read-PackageVersion([string]$VersionRoot) {
  $sec = Join-Path $VersionRoot "backend\app\agent_security.py"
  if (Test-Path -LiteralPath $sec) {
    $text = Get-Content -LiteralPath $sec -Raw
    if ($text -match 'APP_VERSION\s*=\s*"([^"]+)"') { return $Matches[1] }
  }
  return "0.0.0"
}

function Test-PayloadIntegrity([string]$VersionRoot) {
  $need = @(
    "packaging\start.ps1",
    "vendor\python\python.exe",
    "backend\app\main.py",
    "backend\app\ocr.py",
    "vendor\paddlex-models\PP-OCRv5_mobile_det",
    "vendor\paddlex-models\korean_PP-OCRv5_mobile_rec"
  )
  foreach ($rel in $need) {
    $p = Join-Path $VersionRoot $rel
    if (-not (Test-Path -LiteralPath $p)) { throw "integrity missing: $rel" }
  }
  $py = Join-Path $VersionRoot "vendor\python\python.exe"
  & $py -c "import fastapi, uvicorn, paddleocr; print('imports-ok')"
  if ($LASTEXITCODE -ne 0) { throw "Python module import check failed" }
}

function Wait-AgentHealthy {
  param([int]$Seconds = 120)
  $healthOk = $false
  for ($i = 1; $i -le $Seconds; $i++) {
    try {
      $h = Invoke-WebRequest "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 3
      if ($h.StatusCode -eq 200) {
        $healthOk = $true
        try {
          $st = Invoke-RestMethod "http://127.0.0.1:8000/api/agent/status" -TimeoutSec 15
          if ($st.ok -and $st.ocr_ready) { return $true }
        } catch { }
      }
    } catch { }
    Start-Sleep -Seconds 1
  }
  # Slow Server CPUs can answer /health before OCR status import finishes.
  return $healthOk
}
