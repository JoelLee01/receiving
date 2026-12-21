#Requires -Version 5.1
# Static dual-port checks for frontend api.ts (no Agent stop).
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
. (Join-Path $PSScriptRoot "agent-common.ps1")

$failed = 0
function Assert-True([bool]$Condition, [string]$Name) {
  if ($Condition) { Write-Host "PASS $Name" }
  else { Write-Host "FAIL $Name"; $script:failed++ }
}

$apiTs = Get-Content (Join-Path $Root "frontend\src\lib\api.ts") -Raw
Assert-True ($apiTs -match 'AGENT_API_PORT_PREFERRED\s*=\s*18000') "preferred=18000"
Assert-True ($apiTs -match 'AGENT_API_PORT_LEGACY\s*=\s*8000') "legacy=8000"
Assert-True ($apiTs -match 'resolveApiBase') "resolveApiBase"
Assert-True ($apiTs -match 'pickPreferredAgentBase') "pickPreferredAgentBase"
Assert-True ($apiTs -match 'isAgentApiUrl') "isAgentApiUrl both ports"
Assert-True ($apiTs -match '127\.0\.0\.1:\$\{AGENT_API_PORT_PREFERRED\}|127\.0\.0\.1:18000') "builds 18000"
Assert-True ($apiTs -match '127\.0\.0\.1:\$\{AGENT_API_PORT_LEGACY\}|127\.0\.0\.1:8000') "builds 8000"
Assert-True ((Get-AgentApiPort) -eq 18000) "packaging default still 18000"

$page = Get-Content (Join-Path $Root "frontend\src\app\page.tsx") -Raw
Assert-True ($page -match 'resolveApiBase') "page.tsx uses resolveApiBase"

$banner = Get-Content (Join-Path $Root "frontend\src\components\AgentConnectionBanner.tsx") -Raw
Assert-True ($banner -match 'preferredPortOk') "banner shows port probe status"

if ($failed -gt 0) {
  Write-Host "FAILED=$failed"
  exit 1
}
Write-Host "All dual-port frontend static checks passed."
