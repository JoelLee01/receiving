#Requires -Version 5.1
# Shared helpers for Setup install, update, and rollback.
# Never deletes canonical storage.

# Local OCR Agent API port. Keep in sync with packaging/start.ps1 and frontend/src/lib/api.ts.
$script:AgentApiPort = 18000
function Get-AgentApiPort { return [int]$script:AgentApiPort }
function Get-AgentApiBase { return ("http://127.0.0.1:{0}" -f (Get-AgentApiPort)) }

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
  # 32-bit PowerShell on 64-bit Windows reports PROCESSOR_ARCHITECTURE=x86.
  # PROCESSOR_ARCHITEW6432 is the real OS architecture in that case.
  $arch = $env:PROCESSOR_ARCHITECTURE
  if ($env:PROCESSOR_ARCHITEW6432) { $arch = $env:PROCESSOR_ARCHITEW6432 }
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

function Get-LongPath([string]$Path) {
  if (-not $Path) { return $Path }
  $full = $Path
  try { $full = [System.IO.Path]::GetFullPath($Path) } catch { }
  if ($full.StartsWith("\\?\")) { return $full }
  if ($full.StartsWith("\\")) { return "\\?\UNC\" + $full.Substring(2) }
  return "\\?\" + $full
}

function Test-PathLong([string]$Path) {
  if (-not $Path) { return $false }
  $long = Get-LongPath $Path
  return ([System.IO.File]::Exists($long) -or [System.IO.Directory]::Exists($long))
}

function Get-TreeStatsLong([string]$Path) {
  $count = 0
  $bytes = [int64]0
  if (-not (Test-PathLong $Path)) {
    return @{ Count = 0; Bytes = [int64]0 }
  }
  $root = Get-LongPath $Path
  foreach ($file in [System.IO.Directory]::EnumerateFiles($root, "*", [System.IO.SearchOption]::AllDirectories)) {
    $count++
    try { $bytes += ([System.IO.FileInfo]$file).Length } catch { }
  }
  return @{ Count = $count; Bytes = $bytes }
}

function Get-ShortWritableRoot {
  param([int]$MaxRootLen = 48)
  $candidates = @(
    (Join-Path $env:PUBLIC "ddr"),
    (Join-Path $env:SystemDrive "ddr"),
    (Join-Path $env:TEMP "ddr")
  )
  foreach ($c in $candidates) {
    if (-not $c -or $c.Length -gt $MaxRootLen) { continue }
    try {
      New-Item -ItemType Directory -Force -Path $c | Out-Null
      $probe = Join-Path $c ("w" + [guid]::NewGuid().ToString("n").Substring(0, 8) + ".tmp")
      Set-Content -LiteralPath $probe -Value "ok" -Encoding ASCII
      Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
      return $c
    } catch { }
  }
  throw "No short writable folder for MAX_PATH-safe extract"
}

function Get-InstallVersionRoot([string]$AppDir, [string]$Version) {
  $preferred = Get-VersionAppRoot $AppDir $Version
  # Longest packaged relative path is under 180 chars. Keep the install root under MAX_PATH.
  if (($preferred.Length + 180) -le 248) { return $preferred }
  $short = Join-Path (Get-ShortWritableRoot) ("app\v{0}" -f $Version)
  return $short
}

function Get-ProtectedInstallerPids {
  # Never stop Setup, the install/update PowerShell, or their ancestors.
  $ids = New-Object 'System.Collections.Generic.HashSet[int]'
  $walk = [int]$PID
  for ($i = 0; $i -lt 16 -and $walk -gt 0; $i++) {
    [void]$ids.Add($walk)
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$walk" -ErrorAction SilentlyContinue
    if (-not $proc) { break }
    $parent = [int]$proc.ParentProcessId
    if ($parent -le 0 -or $parent -eq $walk) { break }
    $walk = $parent
  }
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
      $name = [string]$_.Name
      $cl = [string]$_.CommandLine
      $protect = $false
      if ($name -and $name.Equals("DongdaemunReceivingSetup.exe", [StringComparison]::OrdinalIgnoreCase)) { $protect = $true }
      if ($cl) {
        foreach ($marker in @("DongdaemunReceivingSetup", "install-from-setup.ps1", "update-agent.ps1")) {
          if ($cl.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $protect = $true; break }
        }
      }
      if ($protect) { [void]$ids.Add([int]$_.ProcessId) }
    }
  } catch { }
  return ,$ids
}

function Test-LocalAgentStopTarget {
  param(
    $Proc,
    [string]$AppFull,
    $Protected
  )
  if (-not $Proc) { return $false }
  $procId = [int]$Proc.ProcessId
  if ($procId -le 0) { return $false }
  if ($Protected -and $Protected.Contains($procId)) { return $false }
  $name = [string]$Proc.Name
  $cl = [string]$Proc.CommandLine
  $exe = [string]$Proc.ExecutablePath
  if ($name -and $name.Equals("DongdaemunReceivingSetup.exe", [StringComparison]::OrdinalIgnoreCase)) { return $false }
  if ($cl) {
    foreach ($marker in @("DongdaemunReceivingSetup", "install-from-setup.ps1", "update-agent.ps1")) {
      if ($cl.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $false }
    }
  }
  $isPython = $name -and (
    $name.Equals("python.exe", [StringComparison]::OrdinalIgnoreCase) -or
    $name.Equals("pythonw.exe", [StringComparison]::OrdinalIgnoreCase)
  )
  if (-not $isPython) { return $false }
  if ($cl -and $cl.IndexOf("uvicorn", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
      $cl.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
  if ($AppFull -and $exe -and $exe.StartsWith($AppFull, [StringComparison]::OrdinalIgnoreCase)) { return $true }
  if ($AppFull -and $cl -and $cl.IndexOf($AppFull, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
      $cl.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
  return $false
}

function Stop-LocalAgentOnly {
  param([string]$AppDir = "")
  # Stop only our Agent. Never taskkill Setup, the installer, or every python.exe.
  $pids = New-Object System.Collections.Generic.List[int]
  $appFull = ""
  if ($AppDir) {
    try { $appFull = [System.IO.Path]::GetFullPath($AppDir) } catch { $appFull = $AppDir }
  }
  $protected = Get-ProtectedInstallerPids
  try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | ForEach-Object {
      if (Test-LocalAgentStopTarget -Proc $_ -AppFull $appFull -Protected $protected) {
        [void]$pids.Add([int]$_.ProcessId)
      }
    }
  } catch { }
  try {
    $lines = & netstat.exe -ano -p tcp 2>$null
    foreach ($line in $lines) {
      $portPat = (':{0}\s+.*LISTENING\s+(\d+)\s*$' -f (Get-AgentApiPort))
      if ($line -notmatch $portPat) { continue }
      $opid = [int]$Matches[1]
      if ($protected.Contains($opid)) { continue }
      $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$opid" -ErrorAction SilentlyContinue
      if (Test-LocalAgentStopTarget -Proc $proc -AppFull $appFull -Protected $protected) {
        [void]$pids.Add($opid)
      }
    }
  } catch { }
  foreach ($procId in ($pids | Select-Object -Unique)) {
    if ($procId -le 0 -or $protected.Contains([int]$procId)) { continue }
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
  param(
    [string]$AppDir,
    [string]$Version,
    [string]$AppRoot,
    [string]$PreviousVersion = "",
    [string]$PreviousAppRoot = ""
  )
  if (-not $PSBoundParameters.ContainsKey("PreviousAppRoot")) {
    $existing = Read-CurrentPointer $AppDir
    if ($existing -and $existing.previousAppRoot) { $PreviousAppRoot = [string]$existing.previousAppRoot }
  }
  $obj = [ordered]@{
    version = $Version
    appRoot = $AppRoot
    previousVersion = $PreviousVersion
    previousAppRoot = $PreviousAppRoot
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
  $srcStats = Get-TreeStatsLong $Source
  $dstStats = Get-TreeStatsLong $Destination
  if ($dstStats.Count -lt $srcStats.Count -or $dstStats.Bytes -lt $srcStats.Bytes) {
    throw "storage verify failed srcFiles=$($srcStats.Count) dstFiles=$($dstStats.Count)"
  }
  Write-AgentLog $LogPath ("storage copy verified files={0} bytes={1}" -f $dstStats.Count, $dstStats.Bytes)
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
  # Late zip entry: if extract stopped at the first MAX_PATH file, start.ps1 is still missing.
  $need += "packaging\start.ps1"
  foreach ($rel in $need) {
    $p = Join-Path $VersionRoot $rel
    if (-not (Test-PathLong $p)) { throw "integrity missing: $rel" }
  }
  $py = Join-Path $VersionRoot "vendor\python\python.exe"
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $env:PYTHONNOUSERSITE = "1"
  try {
    $importOut = & $py -c "import fastapi, uvicorn, paddleocr; print('imports-ok')" 2>&1
  } finally {
    $ErrorActionPreference = $prevEap
  }
  if ($LASTEXITCODE -ne 0) {
    throw ("Python module import check failed: " + (($importOut | Out-String).Trim()))
  }
}

function Test-OurLocalAgent {
  param([string]$ExpectedVersion = "")
  # /health alone is not enough. Other programs also answer /health.
  # This Agent returns {"status":"ok"} and /api/agent/status with agent=true.
  try {
    $base = Get-AgentApiBase
    $h = Invoke-RestMethod ($base + "/health") -TimeoutSec 3
    if ([string]$h.status -ne "ok") { return $false }
    $st = Invoke-RestMethod ($base + "/api/agent/status") -TimeoutSec 8
    if (-not ($st.ok -and $st.agent -and $st.ocr_ready)) { return $false }
    if ($ExpectedVersion -and ([string]$st.version -ne $ExpectedVersion)) { return $false }
    return $true
  } catch {
    return $false
  }
}

function Wait-AgentHealthy {
  param(
    [int]$Seconds = 180,
    [string]$ExpectedVersion = ""
  )
  for ($i = 1; $i -le $Seconds; $i++) {
    if (Test-OurLocalAgent -ExpectedVersion $ExpectedVersion) { return $true }
    Start-Sleep -Seconds 1
  }
  return $false
}

function Get-AgentStartPath([string]$AppRoot) {
  if (-not $AppRoot) { return $null }
  $start = Join-Path $AppRoot "packaging\start.ps1"
  if (Test-PathLong $start) { return $start }
  return $null
}

function Get-PreviousAgentStart([string]$AppDir) {
  # Rollback target is the path that was current before this install.
  # Do not fall back to payload or to a newly applied folder.
  $ptr = Read-CurrentPointer $AppDir
  if (-not $ptr -or -not $ptr.appRoot) { return $null }
  return (Get-AgentStartPath ([string]$ptr.appRoot))
}

function Get-ListeningAgentProcess {
  try {
    $lines = & netstat.exe -ano -p tcp 2>$null
    $portPat = (':{0}\s+.*LISTENING\s+(\d+)\s*$' -f (Get-AgentApiPort))
    foreach ($line in $lines) {
      if ($line -notmatch $portPat) { continue }
      $opid = [int]$Matches[1]
      if ($opid -le 0) { continue }
      return (Get-CimInstance Win32_Process -Filter "ProcessId=$opid" -ErrorAction SilentlyContinue)
    }
  } catch { }
  return $null
}

function Test-OurAgentCommandLine([string]$CommandLine) {
  if (-not $CommandLine) { return $false }
  return (
    $CommandLine.IndexOf("uvicorn", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
    $CommandLine.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0
  )
}

function Assert-AgentPortAvailable {
  param([string]$AppDir = "", [string]$LogPath = "")
  # Abort before extract/start when another program already owns the Agent API port.
  # Never kill the foreign process.
  $port = Get-AgentApiPort
  $proc = Get-ListeningAgentProcess
  if (-not $proc) { return }
  $cl = [string]$proc.CommandLine
  if (Test-OurAgentCommandLine $cl) {
    if ($LogPath) { Write-AgentLog $LogPath ("port {0} held by our Agent pid={1} — will replace during install" -f $port, $proc.ProcessId) }
    return
  }
  $name = if ($proc.Name) { [string]$proc.Name } else { "unknown" }
  $msg = "Port {0} is used by another program. pid={1} name={2}" -f $port, $proc.ProcessId, $name
  if ($LogPath) {
    Write-AgentLog $LogPath $msg
    if ($cl) { Write-AgentLog $LogPath ("command: " + $cl) }
    Write-AgentLog $LogPath ("OCR install stopped. Close that program or free port {0}, then try again." -f $port)
  }
  throw ($msg + $(if ($cl) { "; command=" + $cl } else { "" }))
}

function Test-AgentRunningFromRoot([string]$AppRoot) {
  if (-not $AppRoot) { return $false }
  $proc = Get-ListeningAgentProcess
  if (-not $proc -or -not $proc.ExecutablePath) { return $false }
  try {
    $rootFull = [System.IO.Path]::GetFullPath($AppRoot).TrimEnd('\') + '\'
    $exeFull = [System.IO.Path]::GetFullPath([string]$proc.ExecutablePath)
  } catch {
    return $false
  }
  return $exeFull.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)
}

function Test-RollbackHealthy {
  param([string]$AppRoot, [string]$ExpectedVersion = "", [int]$Seconds = 180)
  if (-not (Wait-AgentHealthy -Seconds $Seconds -ExpectedVersion $ExpectedVersion)) { return $false }
  return (Test-AgentRunningFromRoot $AppRoot)
}
