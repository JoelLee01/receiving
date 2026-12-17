#Requires -Version 5.1
$ErrorActionPreference = "Continue"

$PackagingDir = $PSScriptRoot
$RuntimeDir = Join-Path $PackagingDir "runtime"
$ApiPidFile = Join-Path $RuntimeDir "api.pid"
$UiPidFile = Join-Path $RuntimeDir "ui.pid"
$ApiMetaFile = Join-Path $RuntimeDir "api.meta.json"
$UiMetaFile = Join-Path $RuntimeDir "ui.meta.json"

function Write-Info([string]$Message) { Write-Host "[INFO] $Message" }
function Write-Warn([string]$Message) { Write-Host "[WARN] $Message" -ForegroundColor Yellow }

function Read-PidFile([string]$Path) {
  if (-not (Test-Path $Path)) { return $null }
  $raw = (Get-Content -Path $Path -Raw).Trim()
  if ($raw -match '^\d+$') { return [int]$raw }
  return $null
}

function Stop-TrackedProcess([string]$Label, [string]$PidFile, [string]$MetaFile) {
  $processId = Read-PidFile -Path $PidFile
  if ($null -eq $processId) {
    Write-Info "${Label}: no pid file (nothing to stop)"
    return
  }

  try {
    $proc = Get-Process -Id $processId -ErrorAction Stop
  } catch {
    Write-Info "${Label}: pid $processId already exited"
    Remove-Item -Force -ErrorAction SilentlyContinue $PidFile, $MetaFile
    return
  }

  Write-Info "${Label}: stopping pid $processId ($($proc.ProcessName))"
  try {
    # Kill only this process tree started by our launcher.
    & taskkill.exe /PID $processId /T /F | Out-Null
  } catch {
    Write-Warn "${Label}: taskkill failed for pid $processId"
  }

  Start-Sleep -Milliseconds 400
  if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
    Write-Warn "${Label}: process $processId still alive"
  } else {
    Write-Info "${Label}: stopped"
  }
  Remove-Item -Force -ErrorAction SilentlyContinue $PidFile, $MetaFile
}

Write-Host "Stopping Dongdaemun receiving launcher processes only..."
Stop-TrackedProcess -Label "UI" -PidFile $UiPidFile -MetaFile $UiMetaFile
Stop-TrackedProcess -Label "API" -PidFile $ApiPidFile -MetaFile $ApiMetaFile
Write-Host "Done. Other Python/Node processes were not touched."
exit 0
