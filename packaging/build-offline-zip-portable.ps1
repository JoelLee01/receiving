#Requires -Version 5.1
<#
.SYNOPSIS
  Build a self-contained offline ZIP with bundled Python + Node (no system install required).
  Keeps v0.1.0 zip untouched; writes v0.2.0.
#>
$ErrorActionPreference = "Stop"

$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$OutRoot = Join-Path $Root "dist"
$Cache = Join-Path $OutRoot "cache"
$StageName = "DongdaemunReceiving"
$Stage = Join-Path $OutRoot $StageName
$Version = if ($env:PACKAGE_VERSION) { $env:PACKAGE_VERSION } else { "0.2.3" }
$ZipPath = Join-Path $OutRoot ("DongdaemunReceiving-offline-portable-win-x64-v{0}.zip" -f $Version)
$SkipFrontendBuild = ($env:SKIP_FRONTEND_BUILD -eq "1")

$PythonUrl = "https://www.python.org/ftp/python/3.13.3/python-3.13.3-embed-amd64.zip"
$GetPipUrl = "https://bootstrap.pypa.io/get-pip.py"
$NodeUrl = "https://nodejs.org/dist/v20.18.1/node-v20.18.1-win-x64.zip"
$PythonZip = Join-Path $Cache "python-3.13.3-embed-amd64.zip"
$NodeZip = Join-Path $Cache "node-v20.18.1-win-x64.zip"
$GetPip = Join-Path $Cache "get-pip.py"

function Write-Info([string]$Message) { Write-Host "[INFO] $Message" }
function Write-Warn([string]$Message) { Write-Host "[WARN] $Message" -ForegroundColor Yellow }

function Ensure-Download([string]$Url, [string]$Dest) {
  if (Test-Path $Dest) {
    Write-Info "Cached: $Dest"
    return
  }
  Write-Info "Downloading $Url"
  New-Item -ItemType Directory -Force -Path (Split-Path $Dest) | Out-Null
  Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing
}

Write-Info "Building portable offline ZIP v$Version"
New-Item -ItemType Directory -Force -Path $OutRoot, $Cache | Out-Null

# Reuse app staging from standard builder pieces.
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

$Frontend = Join-Path $Root "frontend"
$Standalone = Join-Path $Frontend ".next\standalone\server.js"
if (-not $SkipFrontendBuild) {
  Push-Location $Frontend
  try { npm run build } finally { Pop-Location }
}
if (-not (Test-Path $Standalone)) { throw "Frontend standalone missing: $Standalone" }

Write-Info "Staging application files"
$StagePackaging = Join-Path $Stage "packaging"
New-Item -ItemType Directory -Force -Path (Join-Path $StagePackaging "runtime") | Out-Null
@(
  "start.bat","stop.bat","start.ps1","stop.ps1",
  "show-pairing-code.bat","show-pairing-code.ps1",
  "install-autostart.bat","install-autostart.ps1",
  "uninstall-autostart.bat","uninstall-autostart.ps1",
  "create-desktop-shortcut.ps1","install.ps1",
  "PACKAGING.md","INSTALL-CHECKLIST.md","OFFLINE-ZIP-LAYOUT.md","README-설치.txt"
) | ForEach-Object {
  $src = Join-Path $PackagingDir $_
  if (Test-Path $src) { Copy-Item $src $StagePackaging }
}
Copy-Item (Join-Path $PackagingDir "runtime\.gitignore") (Join-Path $StagePackaging "runtime") -ErrorAction SilentlyContinue

$StageBackend = Join-Path $Stage "backend"
New-Item -ItemType Directory -Force -Path $StageBackend | Out-Null
$RepoApp = Join-Path $Root "backend\app"
$StageApp = Join-Path $StageBackend "app"
# Fresh copy of ALL app modules (never leave stale .py from a previous stage).
if (Test-Path $StageApp) { Remove-Item $StageApp -Recurse -Force }
Copy-Item $RepoApp $StageApp -Recurse
Copy-Item (Join-Path $Root "backend\requirements.txt") $StageBackend
Copy-Item (Join-Path $Root "backend\requirements-cpu.txt") $StageBackend

# Hard-fail if staged app is incomplete or out of date vs repo (prevents Setup ImportError).
$verifyApp = Join-Path $PackagingDir "verify-staged-backend-app.ps1"
if (Test-Path $verifyApp) {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $verifyApp -RepoApp $RepoApp -StagedApp $StageApp
  if ($LASTEXITCODE -ne 0) { throw "Staged backend/app verification failed" }
} else {
  $repoPy = @(Get-ChildItem $RepoApp -Filter *.py -File).Count
  $stagePy = @(Get-ChildItem $StageApp -Filter *.py -File).Count
  if ($repoPy -ne $stagePy -or $stagePy -lt 1) {
    throw "Staged backend/app mismatch: repo=$repoPy staged=$stagePy"
  }
}
$StorageDirs = @(
  "storage\originals","storage\uploads\zips","storage\temporary\rendered",
  "storage\results\preprocessed","storage\results\ocr","storage\results\ocr-status",
  "storage\results\ocr-reviews","storage\results\ocr-structures","storage\results\order-matches",
  "storage\results\receiving","storage\results\exports","storage\results\auto-pipelines",
  "storage\results\supplier-aliases","storage\results\product-field-memory",
  "storage\orders\originals","storage\orders\index"
)
foreach ($rel in $StorageDirs) {
  New-Item -ItemType Directory -Force -Path (Join-Path $StageBackend $rel) | Out-Null
}
Set-Content -Path (Join-Path $StageBackend "storage\README.txt") -Encoding UTF8 -Value "고객 데이터 폴더. 업데이트 시 삭제 금지."

$StageFrontend = Join-Path $Stage "frontend"
New-Item -ItemType Directory -Force -Path $StageFrontend | Out-Null
Copy-Item (Join-Path $Frontend ".next\standalone") (Join-Path $StageFrontend ".next\standalone") -Recurse
if (Test-Path (Join-Path $Frontend "package.json")) {
  Copy-Item (Join-Path $Frontend "package.json") $StageFrontend
}

# Wheels: reuse previous stage/cache if present.
$Wheels = Join-Path $Stage "vendor\wheels"
New-Item -ItemType Directory -Force -Path $Wheels | Out-Null
$ExistingWheels = Join-Path $OutRoot "DongdaemunReceiving\vendor\wheels"
if ((Test-Path $ExistingWheels) -and (@(Get-ChildItem $ExistingWheels -Filter *.whl -ErrorAction SilentlyContinue).Count -gt 0)) {
  Write-Info "Copying cached wheels from previous stage"
  Copy-Item (Join-Path $ExistingWheels "*") $Wheels -Force
} else {
  Write-Info "Downloading wheels"
  $PyHost = Join-Path $Root "backend\.venv\Scripts\python.exe"
  if (-not (Test-Path $PyHost)) { $PyHost = (Get-Command python).Source }
  & $PyHost -m pip download -r (Join-Path $Root "backend\requirements-cpu.txt") -d $Wheels
  if ($LASTEXITCODE -ne 0) { throw "pip download failed" }
}

# Models
$LocalModels = Join-Path $env:USERPROFILE ".paddlex\official_models"
$StageModels = Join-Path $Stage "vendor\paddlex-models"
if (Test-Path $LocalModels) {
  New-Item -ItemType Directory -Force -Path $StageModels | Out-Null
  foreach ($name in @("PP-OCRv5_mobile_det", "korean_PP-OCRv5_mobile_rec", "PP-OCRv5_server_det", "PP-LCNet_x1_0_textline_ori")) {
    $src = Join-Path $LocalModels $name
    if (Test-Path $src) {
      Copy-Item $src (Join-Path $StageModels $name) -Recurse -Force
    }
  }
}

# --- Portable Python ---
Ensure-Download -Url $PythonUrl -Dest $PythonZip
Ensure-Download -Url $GetPipUrl -Dest $GetPip
$StagePython = Join-Path $Stage "vendor\python"
if (Test-Path $StagePython) { Remove-Item -Recurse -Force $StagePython }
New-Item -ItemType Directory -Force -Path $StagePython | Out-Null
Write-Info "Extracting embeddable Python"
Expand-Archive -Path $PythonZip -DestinationPath $StagePython -Force

# Enable site-packages for embeddable Python.
$Pth = Get-ChildItem $StagePython -Filter "python*._pth" | Select-Object -First 1
if (-not $Pth) { throw "python._pth not found in embeddable package" }
$pthText = @(
  "python313.zip",
  ".",
  "Lib\\site-packages",
  "import site"
) -join "`r`n"
Set-Content -Path $Pth.FullName -Value $pthText -Encoding ASCII
New-Item -ItemType Directory -Force -Path (Join-Path $StagePython "Lib\site-packages") | Out-Null

$PortablePy = Join-Path $StagePython "python.exe"
$env:PYTHONNOUSERSITE = "1"
Write-Info "Bootstrapping pip into bundled Python"
& $PortablePy $GetPip --no-warn-script-location --no-user
if ($LASTEXITCODE -ne 0) { throw "get-pip failed for portable Python" }

Write-Info "Installing CPU dependencies into bundled Python (offline wheels)"
& $PortablePy -m pip install --no-index --find-links $Wheels -r (Join-Path $StageBackend "requirements-cpu.txt") --no-warn-script-location --no-user
if ($LASTEXITCODE -ne 0) { throw "portable pip install failed" }
& $PortablePy -c "import fastapi, uvicorn, paddleocr; print('portable-imports-ok')"
if ($LASTEXITCODE -ne 0) { throw "portable import smoke failed" }

# --- Portable Node ---
Ensure-Download -Url $NodeUrl -Dest $NodeZip
$StageNode = Join-Path $Stage "vendor\node"
$NodeExtract = Join-Path $Cache "node-extract"
if (Test-Path $NodeExtract) { Remove-Item -Recurse -Force $NodeExtract }
New-Item -ItemType Directory -Force -Path $NodeExtract | Out-Null
Write-Info "Extracting Node.js portable"
Expand-Archive -Path $NodeZip -DestinationPath $NodeExtract -Force
$NodeInner = Get-ChildItem $NodeExtract -Directory | Select-Object -First 1
if (-not $NodeInner) { throw "Node zip layout unexpected" }
if (Test-Path $StageNode) { Remove-Item -Recurse -Force $StageNode }
Move-Item $NodeInner.FullName $StageNode

# README
$Readme = @"
동대문 사입입고 — 완전 독립 실행 패키지 v$Version
================================================

이 ZIP은 고객 PC에 Python/Node를 따로 설치하지 않아도 실행할 수 있도록
vendor\python 과 vendor\node 를 포함합니다. 시스템 Python/Node는 변경하지 않습니다.

설치
1. C:\Apps\DongdaemunReceiving 등으로 압축 해제
2. powershell -ExecutionPolicy Bypass -File packaging\install.ps1
3. packaging\start.bat  또는 바탕화면 바로가기

종료: packaging\stop.bat
데이터: backend\storage (업데이트 시 삭제 금지)

오프라인
- Python 패키지: vendor\wheels + vendor\python 에 설치됨
- OCR 모델: vendor\paddlex-models → 사용자 .paddlex 로 복사
"@
# ASCII filename only — Korean filenames have produced illegal '?' zip entries on some toolchains.
Set-Content -Path (Join-Path $Stage "README-install.txt") -Value $Readme -Encoding UTF8

Write-Info "Strip __pycache__ / .pyc before zip (avoid MAX_PATH on customer PCs)"
Get-ChildItem -LiteralPath $Stage -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
  ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
Get-ChildItem -LiteralPath $Stage -Recurse -Force -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
  ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }

Write-Info "Compressing $ZipPath (tar - much faster than Compress-Archive for 1GB+)"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
# Windows built-in tar; avoids Compress-Archive hanging on large trees.
Push-Location $OutRoot
try {
  tar -a -cf (Split-Path $ZipPath -Leaf) $StageName
} finally {
  Pop-Location
}
if (-not (Test-Path $ZipPath) -or ((Get-Item $ZipPath).Length -lt 1MB)) {
  throw "ZIP creation failed or file too small: $ZipPath"
}

$verifyZip = Join-Path $PackagingDir "verify-portable-app-modules.ps1"
if (Test-Path $verifyZip) {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $verifyZip -ZipPath $ZipPath -RepoApp $RepoApp
  if ($LASTEXITCODE -ne 0) { throw "ZIP backend/app module verification failed" }
}

$size = (Get-Item $ZipPath).Length
Write-Info ("ZIP ready: {0} ({1:N1} MB)" -f $ZipPath, ($size / 1MB))
Write-Output $ZipPath
