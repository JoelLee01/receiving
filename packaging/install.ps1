#Requires -Version 5.1
<#
.SYNOPSIS
  First-time setup on a customer Windows PC.
  Prefers bundled vendor\python and vendor\node (portable ZIP).
  Does not modify/remove system Python or Node installs.
  Never deletes existing backend\storage data.
#>
$ErrorActionPreference = "Stop"

$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Vendor = Join-Path $Root "vendor"
$Wheels = Join-Path $Vendor "wheels"
$ModelsSrc = Join-Path $Vendor "paddlex-models"
$ModelsDst = Join-Path $env:USERPROFILE ".paddlex\official_models"
$BundledPython = Join-Path $Vendor "python\python.exe"
$BundledNode = Join-Path $Vendor "node\node.exe"
$VenvPython = Join-Path $Backend ".venv\Scripts\python.exe"
$Standalone = Join-Path $Frontend ".next\standalone\server.js"

function Write-Info([string]$Message) { Write-Host "[INFO] $Message" }
function Write-Err([string]$Message) { Write-Host "[ERROR] $Message" -ForegroundColor Red }
function Write-Warn([string]$Message) { Write-Host "[WARN] $Message" -ForegroundColor Yellow }

Write-Info "Install root: $Root"

if (-not (Test-Path $Standalone)) {
  Write-Err "프론트엔드 standalone 없음: $Standalone"
  exit 1
}

$Storage = Join-Path $Backend "storage"
if (-not (Test-Path $Storage)) {
  New-Item -ItemType Directory -Force -Path $Storage | Out-Null
}
Write-Info "User data folder (preserved on updates): $Storage"

$useBundledPython = Test-Path $BundledPython
$useBundledNode = Test-Path $BundledNode

if ($useBundledPython) {
  Write-Info "Bundled Python found — system Python will not be used or modified"
  # Verify critical imports; reinstall from wheels only if missing.
  & $BundledPython -c "import fastapi, uvicorn, paddleocr" 2>$null
  if ($LASTEXITCODE -ne 0) {
    Write-Info "Bundled Python missing packages — installing from vendor\wheels"
    if (-not (Test-Path $Wheels) -or -not (Get-ChildItem $Wheels -Filter *.whl -ErrorAction SilentlyContinue)) {
      Write-Err "vendor\wheels 가 비어 있습니다."
      exit 1
    }
    & $BundledPython -m pip install --no-index --find-links $Wheels -r (Join-Path $Backend "requirements-cpu.txt") --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
      Write-Err "오프라인 패키지 설치 실패"
      exit 1
    }
  } else {
    Write-Info "Bundled Python dependencies OK"
  }
} else {
  Write-Info "No bundled Python — falling back to local venv (system Python required once)"
  $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $pythonCmd) {
    Write-Err "Python이 PATH에 없고 vendor\python 도 없습니다. portable ZIP을 사용하세요."
    exit 1
  }
  if (-not (Test-Path $VenvPython)) {
    Push-Location $Backend
    try { & $pythonCmd.Source -m venv .venv } finally { Pop-Location }
  }
  if (Test-Path $Wheels) {
    $wheelFiles = @(Get-ChildItem -Path $Wheels -Filter *.whl -ErrorAction SilentlyContinue)
  } else { $wheelFiles = @() }
  if ($wheelFiles.Count -gt 0) {
    & $VenvPython -m pip install --no-index --find-links $Wheels -r (Join-Path $Backend "requirements-cpu.txt")
  } else {
    & $VenvPython -m pip install -r (Join-Path $Backend "requirements-cpu.txt")
  }
  if ($LASTEXITCODE -ne 0) {
    Write-Err "pip 설치 실패"
    exit 1
  }
}

if ($useBundledNode) {
  Write-Info "Bundled Node found — system Node will not be used or modified"
  & $BundledNode -v | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Err "Bundled Node 실행 실패"
    exit 1
  }
} else {
  $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
  if (-not $nodeCmd) {
    Write-Err "Node.js가 PATH에 없고 vendor\node 도 없습니다. portable ZIP을 사용하세요."
    exit 1
  }
  Write-Info "Using system Node: $($nodeCmd.Source)"
}

if (Test-Path $ModelsSrc) {
  Write-Info "Copying OCR models to $ModelsDst"
  New-Item -ItemType Directory -Force -Path $ModelsDst | Out-Null
  Get-ChildItem $ModelsSrc -Directory | ForEach-Object {
    $dest = Join-Path $ModelsDst $_.Name
    if (-not (Test-Path $dest)) {
      Copy-Item $_.FullName $dest -Recurse -Force
      Write-Info "Model installed: $($_.Name)"
    } else {
      Write-Info "Model already present: $($_.Name)"
    }
  }
} else {
  Write-Warn "vendor\paddlex-models 없음 — 첫 OCR 시 모델이 필요할 수 있습니다."
}

function Test-PortInUse([int]$Port) {
  try {
    return $null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
  } catch {
    $pattern = ":{0}\s+.*LISTENING" -f $Port
    return $null -ne (netstat -ano | Select-String -Pattern $pattern | Select-Object -First 1)
  }
}
foreach ($port in @(18000, 3000)) {
  if (Test-PortInUse -Port $port) {
    if ($port -eq 18000) {
      Write-Warn "포트 $port (OCR Agent API) 사용 중 — start 전 해당 프로그램을 종료하세요. 강제 종료하지 않습니다."
    } else {
      Write-Warn "포트 $port 사용 중 — start 전 stop.bat 실행을 권장합니다."
    }
  }
}

if ($env:SAIP_SKIP_SHORTCUT -eq "1") {
  Write-Info "Skip desktop shortcut (Setup already creates launchers)"
} else {
  Write-Info "Creating desktop shortcut (does not alter other shortcuts)"
  & powershell -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "create-desktop-shortcut.ps1")
}

Write-Host ""
Write-Host "설치 완료."
Write-Host "실행: packaging\start.bat"
Write-Host "종료: packaging\stop.bat"
Write-Host "데이터: backend\storage (업데이트 시 삭제 금지)"
if ($useBundledPython -and $useBundledNode) {
  Write-Host "모드: Python/Node 무설치(번들 런타임)"
} else {
  Write-Host "모드: 시스템 런타임 또는 venv 혼합"
}
exit 0
