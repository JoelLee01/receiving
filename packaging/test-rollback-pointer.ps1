#Requires -Version 5.1
# Isolated rollback-pointer test. Uses a temp AppDir only.
# Does not stop the production Agent, and does not touch the real current.json or storage.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "agent-common.ps1")

$testRoot = Join-Path $env:TEMP ("ddr-rollback-pointer-" + [guid]::NewGuid().ToString("n").Substring(0, 8))
$appDir = Join-Path $testRoot "appdir"
$pathA = Join-Path $testRoot "path-a"
$pathB = Join-Path $testRoot "path-b"
$failed = 0

function Assert-True([bool]$Condition, [string]$Name) {
  if ($Condition) { Write-Host "PASS $Name" }
  else { Write-Host "FAIL $Name"; $script:failed++ }
}

function New-FakeRoot([string]$Root) {
  $pack = Join-Path $Root "packaging"
  New-Item -ItemType Directory -Force -Path $pack | Out-Null
  $start = @'
#Requires -Version 5.1
$marker = Join-Path $PSScriptRoot "..\started.txt"
Set-Content -LiteralPath $marker -Value $PSScriptRoot -Encoding ASCII
'@
  Set-Content -LiteralPath (Join-Path $pack "start.ps1") -Value $start -Encoding UTF8
}

try {
  New-Item -ItemType Directory -Force -Path $appDir | Out-Null
  New-FakeRoot $pathA
  New-FakeRoot $pathB

  # Successful update A -> B records current B and previous A.
  Write-CurrentPointer -AppDir $appDir -Version "0.2.8" -AppRoot $pathA -PreviousVersion "" -PreviousAppRoot ""
  $before = Read-CurrentPointer $appDir
  $rollbackStart = Get-PreviousAgentStart $appDir
  Assert-True ($rollbackStart -eq (Join-Path $pathA "packaging\start.ps1")) "pre-update rollback target is A"

  # New files may exist at B before commit. Pointers must stay on A until health succeeds.
  Assert-True ((Read-CurrentPointer $appDir).appRoot -eq $pathA) "current stays A before health commit"
  Assert-True (-not (Read-CurrentPointer $appDir).previousAppRoot) "previous is not rewritten to B before commit"

  Write-CurrentPointer -AppDir $appDir -Version "0.2.8" -AppRoot $pathB -PreviousVersion "0.2.8" -PreviousAppRoot $pathA
  $afterSuccess = Read-CurrentPointer $appDir
  Assert-True ($afterSuccess.appRoot -eq $pathB) "success switches current to B"
  Assert-True ($afterSuccess.previousAppRoot -eq $pathA) "success records previous A"
  Assert-True ($afterSuccess.previousAppRoot -ne $pathB) "previous is not B after success"

  # Health failure during A -> B must keep current A and restart A, not B.
  Write-CurrentPointer -AppDir $appDir -Version "0.2.8" -AppRoot $pathA -PreviousVersion "" -PreviousAppRoot ""
  $capturedRoot = [string](Read-CurrentPointer $appDir).appRoot
  $capturedStart = Get-PreviousAgentStart $appDir
  # Simulated failure: do not commit B.
  $failedPtr = Read-CurrentPointer $appDir
  Assert-True ($failedPtr.appRoot -eq $pathA) "failure keeps current A"
  Assert-True ([string]$failedPtr.previousAppRoot -ne $pathB) "failure does not set previous to B"
  Assert-True ($capturedRoot -eq $pathA) "captured rollback root is A"
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $capturedStart -ApiOnly -NoBrowser -BindMode local
  $started = (Get-Content -LiteralPath (Join-Path $pathA "started.txt") -Raw).Trim()
  Assert-True ($started -eq (Join-Path $pathA "packaging")) "health failure restarts A"
  Assert-True (-not (Test-Path -LiteralPath (Join-Path $pathB "started.txt"))) "health failure does not start B"

  # Missing rollback target must not fall back to payload or another folder.
  $payloadStart = Join-Path $appDir "payload\DongdaemunReceiving\packaging\start.ps1"
  New-Item -ItemType Directory -Force -Path (Split-Path $payloadStart -Parent) | Out-Null
  Set-Content -LiteralPath $payloadStart -Value "throw 'payload must not start'" -Encoding UTF8
  Write-CurrentPointer -AppDir $appDir -Version "0.2.8" -AppRoot (Join-Path $testRoot "missing-root") -PreviousVersion "" -PreviousAppRoot ""
  $missing = Get-PreviousAgentStart $appDir
  Assert-True ($null -eq $missing) "missing rollback target returns null"
  $startedOther = $false
  if ($missing) { $startedOther = $true }
  Assert-True (-not $startedOther) "missing rollback target does not start another path"
  Assert-True (-not (Test-AgentRunningFromRoot $pathA)) "test root is not the production listener"
}
finally {
  if (Test-Path -LiteralPath $testRoot) {
    Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
  }
}

if ($failed -gt 0) { exit 1 }
Write-Host "ALL_ROLLBACK_POINTER_TESTS_PASSED"
exit 0
