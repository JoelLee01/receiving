#Requires -Version 5.1
# Open the local pairing page (no terminal workflow for staff).
$ErrorActionPreference = "Continue"
$PairUrl = "http://127.0.0.1:18000/agent/pair"
$HealthUrl = "http://127.0.0.1:18000/health"

function Write-Step([string]$Message) {
  Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message)
}

function Show-Warn([string]$Message) {
  try {
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
    [System.Windows.Forms.MessageBox]::Show(
      $Message,
      "Dongdaemun pairing",
      [System.Windows.Forms.MessageBoxButtons]::OK,
      [System.Windows.Forms.MessageBoxIcon]::Warning
    ) | Out-Null
  } catch {
    Write-Host $Message
  }
}

function Test-UrlQuick([string]$Url, [int]$TimeoutSec = 3) {
  try {
    $req = [System.Net.HttpWebRequest]::Create($Url)
    $req.Method = "GET"
    $req.Timeout = $TimeoutSec * 1000
    $req.ReadWriteTimeout = $TimeoutSec * 1000
    $req.Proxy = $null
    $resp = $req.GetResponse()
    $code = [int]$resp.StatusCode
    $resp.Close()
    return ($code -ge 200 -and $code -lt 400)
  } catch {
    return $false
  }
}

function Resolve-StartScript {
  # Prefer the real packaging launcher (needs sibling vendor/backend).
  # AppDir\start.ps1 may be a thin wrapper — only use it last.
  $candidates = @(
    (Join-Path $PSScriptRoot "payload\DongdaemunReceiving\packaging\start.ps1"),
    (Join-Path $PSScriptRoot "..\payload\DongdaemunReceiving\packaging\start.ps1"),
    (Join-Path $env:LOCALAPPDATA "DongdaemunReceiving\payload\DongdaemunReceiving\packaging\start.ps1"),
    (Join-Path $PSScriptRoot "packaging\start.ps1"),
    (Join-Path $PSScriptRoot "start.ps1")
  )
  foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) {
      return (Resolve-Path -LiteralPath $c).Path
    }
  }
  return $null
}

Write-Step "Pairing helper started"
Write-Step "Checking Local Agent..."

$healthy = Test-UrlQuick $HealthUrl 3
if (-not $healthy) {
  $start = Resolve-StartScript
  if ($start) {
    Write-Step "Agent not running. Starting (can take 20-60 sec)..."
    Write-Step $start
    Start-Process -FilePath "powershell.exe" -ArgumentList @(
      "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
      "-File", "`"$start`"",
      "-ApiOnly", "-NoBrowser", "-BindMode", "local"
    ) -WindowStyle Hidden | Out-Null

    for ($i = 1; $i -le 30; $i++) {
      Start-Sleep -Seconds 2
      if (Test-UrlQuick $HealthUrl 2) {
        Write-Step "Agent is up."
        $healthy = $true
        break
      }
      if (($i % 5) -eq 0) {
        Write-Step ("Still waiting for Agent... {0}/60 sec" -f ($i * 2))
      }
    }
  }
}

if (-not $healthy) {
  Show-Warn "Local Agent is not running.`n`n1) Click desktop '동대문 사입입고 Agent'`n2) Wait about 30 seconds`n3) Click pairing shortcut again`n`nOr open Chrome and go to:`nhttp://127.0.0.1:18000/agent/pair"
  exit 1
}

Write-Step "Checking pairing page..."
if (-not (Test-UrlQuick $PairUrl 5)) {
  Show-Warn "Agent is up but pairing page is missing.`nOpen Chrome and try:`nhttp://127.0.0.1:18000/agent/pair`n`nIf 404, re-run Setup repair / agent patch."
  exit 1
}

Write-Step "Opening browser..."
Start-Process $PairUrl
Write-Step "Done. You can close this window."
Start-Sleep -Seconds 2
exit 0
