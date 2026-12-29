#Requires -Version 5.1
param(
  [switch]$NoBrowser,
  [switch]$ApiOnly,
  [ValidateSet("local", "lan")]
  [string]$BindMode = ""
)
$ErrorActionPreference = "Stop"

$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Vendor = Join-Path $Root "vendor"
$RuntimeDir = Join-Path $PackagingDir "runtime"
$LogDir = Join-Path $RuntimeDir "logs"
$ApiPidFile = Join-Path $RuntimeDir "api.pid"
$UiPidFile = Join-Path $RuntimeDir "ui.pid"
$ApiMetaFile = Join-Path $RuntimeDir "api.meta.json"
$UiMetaFile = Join-Path $RuntimeDir "ui.meta.json"
$BundledPython = Join-Path $Vendor "python\python.exe"
$BundledNode = Join-Path $Vendor "node\node.exe"
$VenvPython = Join-Path $Backend ".venv\Scripts\python.exe"
$RootVenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$StandaloneServer = Join-Path $Frontend ".next\standalone\server.js"
# Install/Vercel agent default: loopback only. Pass -BindMode lan for same-Wi-Fi.
if (-not $BindMode) {
  if ($env:SAIP_BIND_MODE -and $env:SAIP_BIND_MODE.Trim()) {
    $BindMode = $env:SAIP_BIND_MODE.Trim().ToLowerInvariant()
  } else {
    $BindMode = "local"
  }
}
if ($BindMode -ne "lan") { $BindMode = "local" }
$env:SAIP_BIND_MODE = $BindMode
$BindHost = if ($BindMode -eq "lan") { "0.0.0.0" } else { "127.0.0.1" }
# Keep in sync with packaging/agent-common.ps1 and frontend/src/lib/api.ts.
$AgentApiPort = 18000
$ApiUrl = "http://127.0.0.1:$AgentApiPort"
$UiUrl = "http://127.0.0.1:3000"
$HealthUrl = "$ApiUrl/health"

function Get-LanIPv4 {
  try {
    $addrs = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
      Where-Object {
        $_.IPAddress -notlike "127.*" -and
        $_.IPAddress -notlike "169.254.*" -and
        $_.PrefixOrigin -ne "WellKnown"
      }
    $wifi = $addrs | Where-Object { $_.InterfaceAlias -match "Wi-?Fi|WLAN|무선" } | Select-Object -First 1
    if ($wifi) { return $wifi.IPAddress }
    $first = $addrs | Select-Object -First 1
    if ($first) { return $first.IPAddress }
  } catch {
    # fall through
  }
  return $null
}
$LanIp = Get-LanIPv4
$LanApiUrl = if ($LanIp) { "http://${LanIp}:$AgentApiPort" } else { $null }
$LanUiUrl = if ($LanIp) { "http://${LanIp}:3000" } else { $null }

New-Item -ItemType Directory -Force -Path $RuntimeDir, $LogDir | Out-Null

function Write-StartLog([string]$Message) {
  try {
    if ($LogDir) {
      Add-Content -LiteralPath (Join-Path $LogDir "start.log") -Value ("[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message) -Encoding UTF8
    }
  } catch { }
}
function Write-Info([string]$Message) {
  Write-Host "[INFO] $Message"
  Write-StartLog ("INFO " + $Message)
}
function Write-Err([string]$Message) {
  Write-Host "[ERROR] $Message" -ForegroundColor Red
  Write-StartLog ("ERROR " + $Message)
  try {
    if ($LogDir) {
      Add-Content -LiteralPath (Join-Path $LogDir "start.err.log") -Value ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message) -Encoding UTF8
    }
  } catch { }
}
trap {
  Write-Err ("start.ps1 failed: " + $_.Exception.Message)
  exit 1
}
Write-StartLog ("start begin root=" + $Root)

# Prefer bundled runtimes (do not modify system Python/Node).
# Prevent embeddable Python from picking up %APPDATA%\Python user site packages.
$env:PYTHONNOUSERSITE = "1"
if (Test-Path $BundledPython) {
  $Python = $BundledPython
  $env:PATH = "$(Join-Path $Vendor 'python');$(Join-Path $Vendor 'python\Scripts');$env:PATH"
  Write-Info "Using bundled Python: $Python"
} elseif (Test-Path $VenvPython) {
  $Python = $VenvPython
  Write-Info "Using backend venv Python: $Python"
} elseif (Test-Path $RootVenvPython) {
  $Python = $RootVenvPython
  Write-Info "Using repo root venv Python: $Python"
} else {
  $Python = $null
}

$NodeExe = $null
if (Test-Path $BundledNode) {
  $NodeExe = $BundledNode
  $env:PATH = "$(Join-Path $Vendor 'node');$env:PATH"
  Write-Info "Using bundled Node: $NodeExe"
} else {
  $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
  if ($nodeCmd) { $NodeExe = $nodeCmd.Source }
}

function Test-PidAlive([int]$ProcessId) {
  try {
    $proc = Get-Process -Id $ProcessId -ErrorAction Stop
    return $null -ne $proc
  } catch {
    return $false
  }
}

function Read-PidFile([string]$Path) {
  if (-not (Test-Path $Path)) { return $null }
  $raw = (Get-Content -Path $Path -Raw).Trim()
  if ($raw -match '^\d+$') { return [int]$raw }
  return $null
}

function Save-ProcessMeta([string]$Path, [int]$ProcessId, [string]$Kind, [string]$CommandLine) {
  $payload = @{
    pid = $ProcessId
    kind = $Kind
    command = $CommandLine
    started_at = (Get-Date).ToUniversalTime().ToString("o")
    root = "$Root"
  } | ConvertTo-Json
  Set-Content -Path $Path -Value $payload -Encoding UTF8
}

function Test-HttpOk([string]$Url, [int]$TimeoutSec = 2) {
  try {
    $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
    return $response.StatusCode -ge 200 -and $response.StatusCode -lt 300
  } catch {
    return $false
  }
}

function Wait-HttpOk([string]$Url, [int]$Attempts = 40, [int]$DelaySec = 1, [string]$Label = "service") {
  for ($i = 1; $i -le $Attempts; $i++) {
    if (Test-HttpOk -Url $Url) {
      Write-Info "$Label ready ($Url)"
      return $true
    }
    Start-Sleep -Seconds $DelaySec
  }
  return $false
}

function Get-ListeningPid([int]$Port) {
  try {
    $connections = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop
    $owned = $connections | Where-Object { $_.OwningProcess -gt 0 } | Select-Object -First 1
    if ($owned) { return [int]$owned.OwningProcess }
  } catch { }
  try {
    # Fallback for environments without Get-NetTCPConnection permission.
    $pattern = ":{0}\s+.*LISTENING\s+(\d+)" -f $Port
    $line = netstat -ano 2>$null | Select-String -Pattern $pattern | Select-Object -First 1
    if ($line -and $line.Matches.Count -gt 0) {
      return [int]$line.Matches[0].Groups[1].Value
    }
  } catch { }
  return $null
}

function Test-LocalPortOpen([int]$Port) {
  if (Get-ListeningPid -Port $Port) { return $true }
  $client = $null
  try {
    $client = New-Object System.Net.Sockets.TcpClient
    $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
    if ($async.AsyncWaitHandle.WaitOne(500) -and $client.Connected) { return $true }
  } catch {
  } finally {
    if ($client) { try { $client.Close() } catch { } }
  }
  return $false
}

function Get-PackageAgentVersion {
  $sec = Join-Path $Backend "app\agent_security.py"
  if (-not (Test-Path -LiteralPath $sec)) { return "" }
  $text = Get-Content -LiteralPath $sec -Raw -ErrorAction SilentlyContinue
  if ($text -match 'APP_VERSION\s*=\s*"([^"]+)"') { return $Matches[1] }
  return ""
}

function Test-OurLocalAgent {
  param([string]$ExpectedVersion = "")
  try {
    $h = Invoke-RestMethod ("http://127.0.0.1:{0}/health" -f $AgentApiPort) -TimeoutSec 3
    if ([string]$h.status -ne "ok") { return $false }
    $st = Invoke-RestMethod ("http://127.0.0.1:{0}/api/agent/status" -f $AgentApiPort) -TimeoutSec 8
    if (-not ($st.ok -and $st.agent -and $st.ocr_ready)) { return $false }
    if ($ExpectedVersion -and ([string]$st.version -ne $ExpectedVersion)) { return $false }
    return $true
  } catch {
    return $false
  }
}

function Get-PortOwner([int]$Port) {
  $listenPid = Get-ListeningPid -Port $Port
  if (-not $listenPid) { return $null }
  $proc = $null
  try {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$listenPid" -ErrorAction SilentlyContinue
  } catch { }
  return [pscustomobject]@{
    Pid = $listenPid
    Name = $(if ($proc) { [string]$proc.Name } else { "" })
    CommandLine = $(if ($proc) { [string]$proc.CommandLine } else { "" })
    Path = $(if ($proc) { [string]$proc.ExecutablePath } else { "" })
  }
}

function Test-OurAgentProcess($Owner) {
  # Path alone is not enough. Another program can run the bundled python.exe.
  # If the command line cannot be read, do not treat the process as our Agent
  # and do not kill it.
  if (-not $Owner) { return $false }
  $cl = [string]$Owner.CommandLine
  if (-not $cl) { return $false }
  return (
    $cl.IndexOf("uvicorn", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
    $cl.IndexOf("app.main:app", [StringComparison]::OrdinalIgnoreCase) -ge 0
  )
}

function Write-PortConflict([int]$Port, $Owner) {
  $pidText = "unknown"
  $nameText = "unknown"
  if ($Owner -and $Owner.Pid) { $pidText = [string]$Owner.Pid }
  if ($Owner -and $Owner.Name) { $nameText = [string]$Owner.Name }
  Write-Err ("Port {0} is used by another program. pid={1} name={2}" -f $Port, $pidText, $nameText)
  if ($Owner -and $Owner.CommandLine) { Write-Err ("command: " + $Owner.CommandLine) }
  Write-Err ("OCR Agent was not started. Close that program or free port {0}, then try again." -f $Port)
}

function Ensure-NotDuplicate([string]$PidFile, [string]$MetaFile, [string]$HealthCheckUrl, [int]$Port, [string]$Label) {
  # UI keeps the previous HTTP check. Agent identity applies only to the API port.
  if ($Port -ne $AgentApiPort) {
    if ($HealthCheckUrl -and (Test-HttpOk -Url $HealthCheckUrl)) {
      $listenPid = Get-ListeningPid -Port $Port
      if ($listenPid) {
        Set-Content -Path $PidFile -Value $listenPid -Encoding ascii
        Save-ProcessMeta -Path $MetaFile -ProcessId $listenPid -Kind $Label.ToLower() -CommandLine "adopted-listening-pid"
        Write-Info "$Label already healthy on port $Port (pid $listenPid) — skip start"
      } else {
        Write-Info "$Label already healthy — skip start"
      }
      return $true
    }

    $existingUi = Read-PidFile -Path $PidFile
    if ($null -ne $existingUi) {
      if (Test-PidAlive -ProcessId $existingUi) {
        Write-Info "$Label pid $existingUi is up but not healthy — stopping before restart"
        try { & taskkill.exe /PID $existingUi /T /F | Out-Null } catch { }
        Start-Sleep -Milliseconds 500
      } else {
        Write-Info "Stale $Label pid $existingUi removed"
      }
      Remove-Item -Force -ErrorAction SilentlyContinue $PidFile, $MetaFile
    }
    $uiListenPid = Get-ListeningPid -Port $Port
    if ($uiListenPid) {
      Write-Info "$Label port $Port still held by pid $uiListenPid — stopping before restart"
      try { & taskkill.exe /PID $uiListenPid /T /F | Out-Null } catch { }
      Start-Sleep -Milliseconds 500
    }
    return $false
  }

  # Skip only when this OCR Agent is already serving the expected version.
  # HTTP 200 on /health is not enough. Other programs also answer /health.
  $expected = Get-PackageAgentVersion
  if (Test-OurLocalAgent -ExpectedVersion $expected) {
    $listenPid = Get-ListeningPid -Port $Port
    if ($listenPid) {
      Set-Content -Path $PidFile -Value $listenPid -Encoding ascii
      Save-ProcessMeta -Path $MetaFile -ProcessId $listenPid -Kind $Label.ToLower() -CommandLine "adopted-listening-pid"
      Write-Info "$Label already healthy on port $Port (pid $listenPid) — skip start"
    } else {
      Write-Info "$Label already healthy — skip start"
    }
    return $true
  }

  if (Test-LocalPortOpen -Port $Port) {
    $owner = Get-PortOwner -Port $Port
    if (-not (Test-OurAgentProcess $owner)) {
      Write-PortConflict -Port $Port -Owner $owner
      exit 1
    }
  }

  $existing = Read-PidFile -Path $PidFile
  if ($null -ne $existing) {
    if (Test-PidAlive -ProcessId $existing) {
      $existingProc = Get-CimInstance Win32_Process -Filter "ProcessId=$existing" -ErrorAction SilentlyContinue
      $existingOwner = [pscustomobject]@{
        Pid = $existing
        Name = $(if ($existingProc) { [string]$existingProc.Name } else { "" })
        CommandLine = $(if ($existingProc) { [string]$existingProc.CommandLine } else { "" })
        Path = $(if ($existingProc) { [string]$existingProc.ExecutablePath } else { "" })
      }
      if (Test-OurAgentProcess $existingOwner) {
        Write-Info "$Label pid $existing is up but not the expected Agent — stopping before restart"
        try { & taskkill.exe /PID $existing /T /F | Out-Null } catch { }
        Start-Sleep -Milliseconds 500
      }
    } else {
      Write-Info "Stale $Label pid $existing removed"
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $PidFile, $MetaFile
  }

  if (Test-LocalPortOpen -Port $Port) {
    $owner = Get-PortOwner -Port $Port
    if (-not (Test-OurAgentProcess $owner)) {
      Write-PortConflict -Port $Port -Owner $owner
      exit 1
    }
    Write-Info "$Label port $Port still held by our Agent pid $($owner.Pid) — stopping before restart"
    try { & taskkill.exe /PID $owner.Pid /T /F | Out-Null } catch { }
    Start-Sleep -Milliseconds 500
  }
  return $false
}

if (-not $Python -or -not (Test-Path $Python)) {
  Write-Err "Python runtime missing. Use portable ZIP (vendor\python) or run packaging\install.ps1."
  exit 1
}
if (-not $ApiOnly) {
  if (-not $NodeExe -or -not (Test-Path $NodeExe)) {
    Write-Err "Node.js runtime missing. Use portable ZIP (vendor\node) or install Node 20+."
    exit 1
  }
}

# Prefer GPU when Paddle CUDA works; set PADDLEOCR_DEVICE=cpu to force CPU.
if (-not $env:PADDLEOCR_DEVICE) { $env:PADDLEOCR_DEVICE = "auto" }
$env:NEXT_PUBLIC_API_URL = $ApiUrl
$StoragePath = Join-Path $Backend "storage"
Write-Info "Root: $Root"
Write-Info "Bind mode: $BindMode ($BindHost)"
Write-Info "User data (preserved on update): $StoragePath"

# --- Backend ---
$apiAlready = Ensure-NotDuplicate -PidFile $ApiPidFile -MetaFile $ApiMetaFile -HealthCheckUrl $HealthUrl -Port $AgentApiPort -Label "API"
if (-not $apiAlready) {
  Write-Info "Starting FastAPI on ${BindHost}:$AgentApiPort (LAN reachable)"
  $apiLog = Join-Path $LogDir "api.log"
  $apiErr = Join-Path $LogDir "api.err.log"
  $apiArgs = "-m uvicorn app.main:app --host $BindHost --port $AgentApiPort"
  $apiProc = Start-Process `
    -FilePath $Python `
    -ArgumentList $apiArgs `
    -WorkingDirectory $Backend `
    -WindowStyle Hidden `
    -RedirectStandardOutput $apiLog `
    -RedirectStandardError $apiErr `
    -PassThru
  Set-Content -Path $ApiPidFile -Value $apiProc.Id -Encoding ascii
  Save-ProcessMeta -Path $ApiMetaFile -ProcessId $apiProc.Id -Kind "api" -CommandLine "$Python $apiArgs"
  Write-Info "API start pid $($apiProc.Id)"
}

$expectedVersion = Get-PackageAgentVersion
$agentReady = $false
# OCR warmup finishes before /health answers. Slow PCs can need more than 45s.
$readyDeadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $readyDeadline) {
  if (Test-OurLocalAgent -ExpectedVersion $expectedVersion) { $agentReady = $true; break }
  Start-Sleep -Seconds 1
}
if (-not $agentReady) {
  Write-Err "API health check failed: Agent status/version did not become ready"
  Write-Err "See logs: $LogDir\api.err.log"
  exit 1
}
Write-Info "API Agent ready version=$expectedVersion"

# Prefer the listening PID so stop.bat always kills the real server process.
$apiListenPid = Get-ListeningPid -Port $AgentApiPort
if ($apiListenPid) {
  Set-Content -Path $ApiPidFile -Value $apiListenPid -Encoding ascii
  Save-ProcessMeta -Path $ApiMetaFile -ProcessId $apiListenPid -Kind "api" -CommandLine "uvicorn app.main:app --host $BindHost --port $AgentApiPort"
  Write-Info "API listening pid $apiListenPid"
}

if ($ApiOnly) {
  Write-Host ""
  Write-Host "Running: API $ApiUrl  (UI skipped)"
  if ($LanApiUrl) { Write-Host "Same Wi-Fi API: $LanApiUrl" }
  Write-Host "Stop with: packaging\stop.bat"
  exit 0
}

# --- Frontend ---
$uiAlready = Ensure-NotDuplicate -PidFile $UiPidFile -MetaFile $UiMetaFile -HealthCheckUrl $UiUrl -Port 3000 -Label "UI"
if (-not $uiAlready) {
  $env:HOSTNAME = "127.0.0.1"
  $env:PORT = "3000"
  $uiLog = Join-Path $LogDir "ui.log"
  $uiErr = Join-Path $LogDir "ui.err.log"

  if (Test-Path $StandaloneServer) {
    $standaloneStatic = Join-Path $Frontend ".next\standalone\.next\static"
    if (-not (Test-Path $standaloneStatic)) {
      Write-Info "Standalone static assets missing — running prepare-standalone"
      Push-Location $Frontend
      try {
        & $NodeExe "scripts\prepare-standalone.mjs"
        if ($LASTEXITCODE -ne 0) { throw "prepare-standalone failed" }
      } finally {
        Pop-Location
      }
    }
    if (-not (Test-Path $standaloneStatic)) {
      Write-Err "CSS/static still missing under .next\standalone\.next\static"
      Write-Err "frontend에서 npm run build 후 다시 start.bat 실행하세요."
      exit 1
    }
    Write-Info "Starting Next.js standalone on ${BindHost}:3000 (LAN reachable)"
    $env:HOSTNAME = $BindHost
    $env:HOST = $BindHost
    $uiProc = Start-Process `
      -FilePath $NodeExe `
      -ArgumentList "`"$StandaloneServer`"" `
      -WorkingDirectory (Join-Path $Frontend ".next\standalone") `
      -WindowStyle Hidden `
      -RedirectStandardOutput $uiLog `
      -RedirectStandardError $uiErr `
      -PassThru
    $uiCmd = "$NodeExe $StandaloneServer"
  } else {
    Write-Err "Frontend standalone missing: $StandaloneServer"
    Write-Err "frontend에서 npm run build 후 다시 start.bat 실행하세요. (API만 필요하면 -ApiOnly)"
    exit 1
  }

  Set-Content -Path $UiPidFile -Value $uiProc.Id -Encoding ascii
  Save-ProcessMeta -Path $UiMetaFile -ProcessId $uiProc.Id -Kind "ui" -CommandLine $uiCmd
  Write-Info "UI start pid $($uiProc.Id)"
}

if (-not (Wait-HttpOk -Url $UiUrl -Attempts 60 -DelaySec 1 -Label "UI")) {
  Write-Err "UI did not become ready: $UiUrl"
  Write-Err "See logs: $LogDir\ui.err.log"
  exit 1
}

$uiListenPid = Get-ListeningPid -Port 3000
if ($uiListenPid) {
  Set-Content -Path $UiPidFile -Value $uiListenPid -Encoding ascii
  $uiMetaCmd = if ($uiCmd) { $uiCmd } else { "standalone-server" }
  Save-ProcessMeta -Path $UiMetaFile -ProcessId $uiListenPid -Kind "ui" -CommandLine $uiMetaCmd
  Write-Info "UI listening pid $uiListenPid"
}

$openUrl = if ($BindMode -eq "lan" -and $LanUiUrl) { $LanUiUrl } else { $UiUrl }
if (-not $NoBrowser) {
  Write-Info "Opening browser $openUrl"
  Start-Process $openUrl
}
Write-Host ""
Write-Host "Running: API $ApiUrl  |  UI $UiUrl  |  mode=$BindMode"
if ($BindMode -eq "lan" -and $LanUiUrl) {
  Write-Host "Same Wi-Fi: $LanUiUrl"
  Write-Host "  (다른 PC도 이 주소 / API는 $LanApiUrl)"
} else {
  Write-Host "Vercel: https://ocr-receiving.vercel.app  (연결 코드: packaging\show-pairing-code.ps1)"
}
Write-Host "Stop with: packaging\stop.bat"
exit 0
