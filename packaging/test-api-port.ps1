#Requires -Version 5.1
# Isolated checks for Agent API port 18000. Does not stop the production Agent on :8000.
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "agent-common.ps1")

$failed = 0
function Assert-True([bool]$Condition, [string]$Name) {
  if ($Condition) { Write-Host "PASS $Name" }
  else { Write-Host "FAIL $Name"; $script:failed++ }
}

Write-Host "==== static port references ===="
Assert-True ((Get-AgentApiPort) -eq 18000) "agent-common Get-AgentApiPort=18000"
Assert-True ((Get-AgentApiBase) -eq "http://127.0.0.1:18000") "agent-common Get-AgentApiBase"
$startText = Get-Content (Join-Path $PSScriptRoot "start.ps1") -Raw
Assert-True ($startText -match '\$AgentApiPort\s*=\s*18000') "start.ps1 AgentApiPort=18000"
Assert-True ($startText -notmatch '--port 8000') "start.ps1 does not use --port 8000"
$apiTs = Get-Content (Join-Path $Root "frontend\src\lib\api.ts") -Raw
Assert-True ($apiTs -match 'AGENT_API_PORT_PREFERRED\s*=\s*18000') "frontend api.ts preferred=18000"
Assert-True ($apiTs -match 'AGENT_API_PORT_LEGACY\s*=\s*8000') "frontend api.ts legacy=8000"
Assert-True ($apiTs -match '127\.0\.0\.1:\$\{AGENT_API_PORT_PREFERRED\}|127\.0\.0\.1:18000') "frontend api.ts uses 18000"
Assert-True ($apiTs -match '127\.0\.0\.1:\$\{AGENT_API_PORT_LEGACY\}|127\.0\.0\.1:8000') "frontend api.ts keeps 8000 fallback"
Assert-True ($apiTs -match 'resolveApiBase') "frontend api.ts has resolveApiBase"
Assert-True ($apiTs -match 'isAgentApiUrl') "frontend api.ts auth allows both ports"
$sec = Get-Content (Join-Path $Root "backend\app\agent_security.py") -Raw
Assert-True ($sec -match '127\.0\.0\.1:18000') "agent_security allows 18000"
Assert-True ($sec -notmatch '127\.0\.0\.1:8000') "agent_security has no 8000 host"

Write-Host "==== production Agent on :8000 must stay untouched ===="
$prodBefore = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -and $_.CommandLine -match 'uvicorn app.main:app' -and $_.CommandLine -match ':8000|--port 8000' } |
  Select-Object -First 1
$prodPidBefore = if ($prodBefore) { [int]$prodBefore.ProcessId } else { 0 }
Write-Host ("prod_8000_pid_before=" + $(if ($prodPidBefore) { $prodPidBefore } else { "(none)" }))

Write-Host "==== foreign process on 18000 aborts without kill ===="
$fakePy = @"
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
  def do_GET(self):
    self.send_response(200); self.end_headers(); self.wfile.write(b'{"status":"healthy"}')
  def log_message(self, *a): pass
HTTPServer(('127.0.0.1', 18000), H).serve_forever()
"@
$fakeFile = Join-Path $env:TEMP "ddr-fake-18000.py"
Set-Content -LiteralPath $fakeFile -Value $fakePy -Encoding ASCII
$fake = Start-Process -FilePath "python" -ArgumentList @($fakeFile) -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 1
$threw = $false
try {
  Assert-AgentPortAvailable -AppDir (Join-Path $env:TEMP "ddr-unused") -LogPath (Join-Path $env:TEMP "ddr-port-assert.log")
} catch {
  $threw = $true
  Write-Host ("assert_message=" + $_.Exception.Message)
}
$fakeAlive = -not $fake.HasExited
Assert-True $threw "Assert-AgentPortAvailable throws when 18000 occupied by foreign process"
Assert-True $fakeAlive "foreign 18000 process was not killed"

Write-Host "==== start.ps1 refuses foreign 18000 without killing ===="
$startOut = Join-Path $env:TEMP "ddr-start-18000.out.log"
$startErr = Join-Path $env:TEMP "ddr-start-18000.err.log"
$startProc = Start-Process -FilePath "powershell.exe" -ArgumentList @(
  "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $PSScriptRoot "start.ps1"),
  "-ApiOnly", "-NoBrowser", "-BindMode", "local"
) -PassThru -WindowStyle Hidden -RedirectStandardOutput $startOut -RedirectStandardError $startErr
$null = $startProc.Handle
$startProc.WaitForExit()
$combined = ""
foreach ($f in @($startOut, $startErr)) {
  if (Test-Path $f) { $combined += (Get-Content $f -Raw -ErrorAction SilentlyContinue) }
}
$fakeAlive2 = -not $fake.HasExited
Assert-True ($startProc.ExitCode -ne 0) "start.ps1 exits nonzero when 18000 is foreign"
Assert-True ($combined -match "Port 18000 is used by another program") "start.ps1 logs port conflict"
Assert-True $fakeAlive2 "start.ps1 did not kill foreign 18000 process"

try { Stop-Process -Id $fake.Id -Force -ErrorAction SilentlyContinue } catch { }
Start-Sleep -Milliseconds 400

$prodAfter = Get-Process -Id $prodPidBefore -ErrorAction SilentlyContinue
if ($prodPidBefore -gt 0) {
  Assert-True ($null -ne $prodAfter) "production Agent on :8000 still running"
} else {
  Write-Host "SKIP production :8000 check (no uvicorn on 8000 at start)"
}

if ($failed -gt 0) { exit 1 }
Write-Host "ALL_API_PORT_TESTS_PASSED"
exit 0
