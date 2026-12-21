#Requires -Version 5.1
<#
  Reproducible checks for Agent identity and port 18000 conflict handling.
  Does not delete storage. Restarts only this PC's OCR Agent after the checks.
#>
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$AppDir = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$VersionRoot = Join-Path $AppDir "app\v0.2.9"
$StartPs1 = Join-Path $VersionRoot "packaging\start.ps1"
$StopPs1 = Join-Path $VersionRoot "packaging\stop.ps1"
$Storage = Join-Path $AppDir "storage"
$Pairing = Join-Path $Storage "agent\pairing.json"
$Python = "C:\Python313\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "C:\Python313\python.exe is required for the foreign-server checks" }
if (-not (Test-Path -LiteralPath $StartPs1)) { throw "installed start.ps1 missing: $StartPs1" }

Copy-Item -LiteralPath (Join-Path $PSScriptRoot "start.ps1") -Destination $StartPs1 -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "agent-common.ps1") -Destination (Join-Path $AppDir "agent-common.ps1") -Force

$beforeFiles = @(Get-ChildItem -LiteralPath $Storage -Recurse -File).Count
$beforePair = (Get-FileHash -LiteralPath $Pairing -Algorithm SHA256).Hash
$results = New-Object System.Collections.Generic.List[string]
$fakeProc = $null

function Write-Result([string]$Name, [bool]$Ok, [string]$Detail) {
  $mark = if ($Ok) { "PASS" } else { "FAIL" }
  $line = "{0} {1} {2}" -f $mark, $Name, $Detail
  Write-Host $line
  $results.Add($line) | Out-Null
  if (-not $Ok) { throw $line }
}

function Get-ListenPid {
  $row = Get-NetTCPConnection -LocalPort 18000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($row) { return [int]$row.OwningProcess }
  return $null
}

function Stop-OurAgent {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $StopPs1 | Out-Host
  Start-Sleep -Seconds 2
}

function Start-FakeServer([string]$Mode) {
  $script = Join-Path $env:TEMP ("ddr-fake-" + $Mode + ".py")
  @"
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
MODE = "$Mode"
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            if MODE == "foreign":
                body = b'{"status":"healthy"}'
            else:
                body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/api/agent/status" and MODE != "foreign":
            payload = {
                "ok": True,
                "agent": True,
                "version": "0.2.7" if MODE == "old-version" else "0.2.9",
                "ocr_ready": False if MODE == "ocr-false" else True,
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"Not Found")
    def log_message(self, fmt, *args):
        return
HTTPServer(("127.0.0.1", 18000), H).serve_forever()
"@ | Set-Content -LiteralPath $script -Encoding ASCII
  $proc = Start-Process -FilePath $Python -ArgumentList $script -PassThru -WindowStyle Hidden
  $deadline = (Get-Date).AddSeconds(8)
  while ((Get-Date) -lt $deadline) {
    try {
      $null = Invoke-WebRequest "http://127.0.0.1:18000/health" -UseBasicParsing -TimeoutSec 1
      return $proc
    } catch {
      Start-Sleep -Milliseconds 200
    }
  }
  throw "fake server did not start for mode $Mode"
}

function Stop-FakeServer {
  if ($script:fakeProc -and -not $script:fakeProc.HasExited) {
    Stop-Process -Id $script:fakeProc.Id -Force -ErrorAction SilentlyContinue
  }
  $script:fakeProc = $null
  Start-Sleep -Seconds 1
}

function Invoke-StartAgent {
  $outFile = Join-Path $env:TEMP "ddr-start-agent.out.log"
  $errFile = Join-Path $env:TEMP "ddr-start-agent.err.log"
  Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue
  $proc = Start-Process -FilePath "powershell.exe" -ArgumentList @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $StartPs1,
    "-ApiOnly", "-NoBrowser", "-BindMode", "local"
  ) -PassThru -WindowStyle Hidden -RedirectStandardOutput $outFile -RedirectStandardError $errFile
  $null = $proc.Handle
  $proc.WaitForExit()
  $text = ""
  foreach ($file in @($outFile, $errFile)) {
    if (Test-Path -LiteralPath $file) { $text += (Get-Content -LiteralPath $file -Raw -ErrorAction SilentlyContinue) }
  }
  return [pscustomobject]@{
    Code = $proc.ExitCode
    Text = $text
  }
}

try {
  # Test 2 first while the current Agent is still the known running process.
  $beforePid = Get-ListenPid
  $statusBefore = Invoke-RestMethod "http://127.0.0.1:18000/api/agent/status" -TimeoutSec 8
  $dup = Invoke-StartAgent
  $afterPid = Get-ListenPid
  $statusAfter = Invoke-RestMethod "http://127.0.0.1:18000/api/agent/status" -TimeoutSec 8
  $dupOk = ($dup.Code -eq 0) -and ($dup.Text -match "skip start") -and ($beforePid -eq $afterPid) -and ($statusAfter.version -eq "0.2.9") -and ($statusBefore.ocr_ready -eq $true)
  Write-Result "TEST2" $dupOk ("exit={0} pid_before={1} pid_after={2}" -f $dup.Code, $beforePid, $afterPid)

  # Test 1: empty port starts this Agent.
  Stop-OurAgent
  if (Get-ListenPid) { throw "port 18000 still occupied after stopping our Agent" }
  $started = Invoke-StartAgent
  $status = Invoke-RestMethod "http://127.0.0.1:18000/api/agent/status" -TimeoutSec 8
  $startOk = ($started.Code -eq 0) -and ($status.agent -eq $true) -and ($status.version -eq "0.2.9") -and ($status.ocr_ready -eq $true) -and ($started.Text -match "API Agent ready version=0.2.9")
  Write-Result "TEST1" $startOk ("exit={0} version={1} ocr_ready={2}" -f $started.Code, $status.version, $status.ocr_ready)

  # Tests 3 and 4: foreign /health 200 and /api/agent/status 404.
  Stop-OurAgent
  $script:fakeProc = Start-FakeServer "foreign"
  $foreignPid = $script:fakeProc.Id
  $health = (Invoke-WebRequest "http://127.0.0.1:18000/health" -UseBasicParsing -TimeoutSec 3).Content
  $statusCode = 0
  try {
    $null = Invoke-WebRequest "http://127.0.0.1:18000/api/agent/status" -UseBasicParsing -TimeoutSec 3
    $statusCode = 200
  } catch {
    if ($_.Exception.Response) { $statusCode = [int]$_.Exception.Response.StatusCode }
  }
  $conflict = Invoke-StartAgent
  $fakeAlive = -not $script:fakeProc.HasExited
  $healthAfter = (Invoke-WebRequest "http://127.0.0.1:18000/health" -UseBasicParsing -TimeoutSec 3).Content
  $test3 = ($health -eq '{"status":"healthy"}') -and ($conflict.Code -ne 0) -and ($conflict.Text -notmatch "skip start") -and ($conflict.Text -notmatch "API Agent ready") -and $fakeAlive -and ($healthAfter -eq '{"status":"healthy"}')
  Write-Result "TEST3" $test3 ("exit={0} health={1} fake_alive={2}" -f $conflict.Code, $healthAfter, $fakeAlive)
  $test4 = ($statusCode -eq 404) -and ($conflict.Text -match "Port 18000 is used by another program") -and ($conflict.Text -match ("pid=" + $foreignPid)) -and $fakeAlive
  Write-Result "TEST4" $test4 ("status_http={0} conflict_logged={1}" -f $statusCode, ($conflict.Text -match "Port 18000"))
  Stop-FakeServer

  # Test 5: Agent-like status with a different version must not be accepted as 0.2.9.
  $script:fakeProc = Start-FakeServer "old-version"
  $old = Invoke-StartAgent
  $oldAlive = -not $script:fakeProc.HasExited
  $oldStatus = Invoke-RestMethod "http://127.0.0.1:18000/api/agent/status" -TimeoutSec 5
  $test5 = ($old.Code -ne 0) -and ($old.Text -notmatch "API Agent ready version=0.2.9") -and ($old.Text -notmatch "skip start") -and $oldAlive -and ($oldStatus.version -eq "0.2.7")
  Write-Result "TEST5" $test5 ("exit={0} reported_version={1} fake_alive={2}" -f $old.Code, $oldStatus.version, $oldAlive)
  Stop-FakeServer

  # Test 6: status JSON with ocr_ready=false must not pass the install health check.
  $script:fakeProc = Start-FakeServer "ocr-false"
  . (Join-Path $PSScriptRoot "agent-common.ps1")
  $healthy = Wait-AgentHealthy -Seconds 3 -ExpectedVersion "0.2.9"
  $ocrStart = Invoke-StartAgent
  $ocrAlive = -not $script:fakeProc.HasExited
  $test6 = (-not $healthy) -and ($ocrStart.Code -ne 0) -and ($ocrStart.Text -notmatch "API Agent ready") -and $ocrAlive
  Write-Result "TEST6" $test6 ("wait_healthy={0} start_exit={1} fake_alive={2}" -f $healthy, $ocrStart.Code, $ocrAlive)
  Stop-FakeServer
}
finally {
  Stop-FakeServer
  if (-not (Get-ListenPid)) {
    $restore = Invoke-StartAgent
    if ($restore.Code -ne 0) { throw "failed to restore Agent exit=$($restore.Code)" }
  }
}

$final = Invoke-RestMethod "http://127.0.0.1:18000/api/agent/status" -TimeoutSec 8
$afterFiles = @(Get-ChildItem -LiteralPath $Storage -Recurse -File).Count
$afterPair = (Get-FileHash -LiteralPath $Pairing -Algorithm SHA256).Hash
if ($final.version -ne "0.2.9" -or -not $final.ocr_ready) { throw "Agent was not restored" }
if ($afterFiles -lt $beforeFiles) { throw "storage file count dropped" }
if ($afterPair -ne $beforePair) { throw "pairing hash changed" }
Write-Host ("storage_files before={0} after={1}" -f $beforeFiles, $afterFiles)
Write-Host "ALL_TESTS_PASSED"
$results | ForEach-Object { Write-Host $_ }


