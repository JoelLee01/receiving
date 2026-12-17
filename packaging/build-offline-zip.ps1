#Requires -Version 5.1
<#
.SYNOPSIS
  Build an offline Windows install ZIP for Dongdaemun Receiving (local-first).

.DESCRIPTION
  Assembles app code, prebuilt Next standalone UI, launcher scripts, empty storage
  skeleton, offline wheel cache (optional online download), and install helpers.
  Does NOT include customer storage/originals/results/orders data.
#>
$ErrorActionPreference = "Stop"

$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$OutRoot = Join-Path $Root "dist"
$StageName = "DongdaemunReceiving"
$Stage = Join-Path $OutRoot $StageName
$Version = if ($env:PACKAGE_VERSION) { $env:PACKAGE_VERSION } else { "0.1.0" }
$ZipPath = Join-Path $OutRoot ("DongdaemunReceiving-offline-win-x64-v{0}.zip" -f $Version)
$SkipWheelDownload = ($env:SKIP_WHEEL_DOWNLOAD -eq "1")
$SkipFrontendBuild = ($env:SKIP_FRONTEND_BUILD -eq "1")

function Write-Info([string]$Message) { Write-Host "[INFO] $Message" }
function Write-Warn([string]$Message) { Write-Host "[WARN] $Message" -ForegroundColor Yellow }

Write-Info "Root: $Root"
Write-Info "Stage: $Stage"

if (Test-Path $Stage) {
  Remove-Item -Recurse -Force $Stage
}
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

# --- Frontend standalone build ---
$Frontend = Join-Path $Root "frontend"
$Standalone = Join-Path $Frontend ".next\standalone\server.js"
if (-not $SkipFrontendBuild) {
  Write-Info "Building frontend standalone"
  Push-Location $Frontend
  try {
    npm run build
  } finally {
    Pop-Location
  }
}
if (-not (Test-Path $Standalone)) {
  throw "Frontend standalone missing: $Standalone"
}

# --- Stage app tree ---
Write-Info "Copying packaging launchers"
$StagePackaging = Join-Path $Stage "packaging"
New-Item -ItemType Directory -Force -Path (Join-Path $StagePackaging "runtime") | Out-Null
Copy-Item (Join-Path $PackagingDir "start.bat") $StagePackaging
Copy-Item (Join-Path $PackagingDir "stop.bat") $StagePackaging
Copy-Item (Join-Path $PackagingDir "start.ps1") $StagePackaging
Copy-Item (Join-Path $PackagingDir "stop.ps1") $StagePackaging
Copy-Item (Join-Path $PackagingDir "create-desktop-shortcut.ps1") $StagePackaging
Copy-Item (Join-Path $PackagingDir "PACKAGING.md") $StagePackaging
Copy-Item (Join-Path $PackagingDir "INSTALL-CHECKLIST.md") $StagePackaging
Copy-Item (Join-Path $PackagingDir "OFFLINE-ZIP-LAYOUT.md") $StagePackaging
Copy-Item (Join-Path $PackagingDir "runtime\.gitignore") (Join-Path $StagePackaging "runtime") -ErrorAction SilentlyContinue
if (Test-Path (Join-Path $PackagingDir "install.ps1")) {
  Copy-Item (Join-Path $PackagingDir "install.ps1") $StagePackaging
}

Write-Info "Copying backend app (no customer storage data)"
$StageBackend = Join-Path $Stage "backend"
New-Item -ItemType Directory -Force -Path $StageBackend | Out-Null
Copy-Item (Join-Path $Root "backend\app") (Join-Path $StageBackend "app") -Recurse
Copy-Item (Join-Path $Root "backend\requirements.txt") $StageBackend
Copy-Item (Join-Path $Root "backend\requirements-cpu.txt") $StageBackend
if (Test-Path (Join-Path $Root "backend\requirements-gpu.txt")) {
  Copy-Item (Join-Path $Root "backend\requirements-gpu.txt") $StageBackend
}
# Empty storage skeleton only
$StorageDirs = @(
  "storage\originals",
  "storage\uploads\zips",
  "storage\temporary\rendered",
  "storage\results\preprocessed",
  "storage\results\ocr",
  "storage\results\ocr-status",
  "storage\results\ocr-reviews",
  "storage\results\ocr-structures",
  "storage\results\order-matches",
  "storage\results\receiving",
  "storage\results\exports",
  "storage\results\auto-pipelines",
  "storage\results\supplier-aliases",
  "storage\results\product-field-memory",
  "storage\orders\originals",
  "storage\orders\index"
)
foreach ($rel in $StorageDirs) {
  New-Item -ItemType Directory -Force -Path (Join-Path $StageBackend $rel) | Out-Null
}
Set-Content -Path (Join-Path $StageBackend "storage\README.txt") -Encoding UTF8 -Value @"
이 폴더(backend\storage)는 고객사 PC의 업무 데이터입니다.
앱 업데이트 시 절대 삭제하거나 덮어쓰지 마세요.
원본 PDF / OCR JSON / 발주 엑셀 / 검수 / export 가 저장됩니다.
"@

Write-Info "Copying frontend standalone runtime"
$StageFrontend = Join-Path $Stage "frontend"
New-Item -ItemType Directory -Force -Path $StageFrontend | Out-Null
Copy-Item (Join-Path $Frontend ".next\standalone") (Join-Path $StageFrontend ".next\standalone") -Recurse
# package.json is useful for diagnostics; not required at runtime for standalone
if (Test-Path (Join-Path $Frontend "package.json")) {
  Copy-Item (Join-Path $Frontend "package.json") $StageFrontend
}

# --- Vendor: wheels ---
$Vendor = Join-Path $Stage "vendor"
$Wheels = Join-Path $Vendor "wheels"
New-Item -ItemType Directory -Force -Path $Wheels | Out-Null
$ReqCpu = Join-Path $Root "backend\requirements-cpu.txt"

if (-not $SkipWheelDownload) {
  Write-Info "Downloading offline Python wheels (CPU paddle)"
  $Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
  if (-not (Test-Path $Py)) { $Py = (Get-Command python).Source }
  & $Py -m pip download -r $ReqCpu -d $Wheels
  if ($LASTEXITCODE -ne 0) {
    Write-Warn "pip download failed — ZIP will still build; install.ps1 can retry on target PC if online."
  }
} else {
  Write-Warn "SKIP_WHEEL_DOWNLOAD=1 — vendor/wheels left empty"
}

# --- Vendor: paddle models if present on this machine ---
$LocalModels = Join-Path $env:USERPROFILE ".paddlex\official_models"
$StageModels = Join-Path $Vendor "paddlex-models"
if (Test-Path $LocalModels) {
  Write-Info "Copying local PaddleOCR models from $LocalModels"
  New-Item -ItemType Directory -Force -Path $StageModels | Out-Null
  foreach ($name in @("PP-OCRv5_server_det", "korean_PP-OCRv5_mobile_rec")) {
    $src = Join-Path $LocalModels $name
    if (Test-Path $src) {
      Copy-Item $src (Join-Path $StageModels $name) -Recurse -Force
    } else {
      Write-Warn "Model missing locally: $name"
    }
  }
} else {
  Write-Warn "No local .paddlex models found — install.ps1 will note first-run download if online"
}

# --- README ---
$Readme = @"
동대문 사입입고 — Windows 오프라인 설치 패키지 v$Version
====================================================

구성
- backend/          FastAPI + 빈 storage 골격
- frontend/         Next.js standalone
- packaging/        실행·종료·바로가기·설치 스크립트
- vendor/           wheels / OCR 모델(있는 경우)

설치 (대상 PC)
1. 이 폴더를 C:\Apps\DongdaemunReceiving 등으로 복사
2. Python 3.11–3.13, Node.js 20+ 필요(또는 조직에서 미리 설치)
3. PowerShell:
   powershell -ExecutionPolicy Bypass -File packaging\install.ps1
4. 바탕화면 바로가기:
   powershell -ExecutionPolicy Bypass -File packaging\create-desktop-shortcut.ps1
5. packaging\start.bat 실행

종료
- packaging\stop.bat

데이터
- 모든 업무 데이터는 backend\storage 에만 저장됩니다.
- 업데이트 시 storage 폴더는 절대 삭제하지 마세요.

주의
- 클라우드/외부 OCR API 없음 (Local-first)
- 고객사별 PC에 데이터가 독립 저장됩니다.
"@
Set-Content -Path (Join-Path $Stage "README-설치.txt") -Value $Readme -Encoding UTF8

# --- Zip ---
New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Write-Info "Compressing $ZipPath"
Compress-Archive -Path $Stage -DestinationPath $ZipPath -CompressionLevel Optimal

$zipSize = (Get-Item $ZipPath).Length
Write-Info ("ZIP ready: {0} ({1:N1} MB)" -f $ZipPath, ($zipSize / 1MB))
Write-Output $ZipPath
