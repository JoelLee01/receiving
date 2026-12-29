#Requires -Version 5.1
<#
  Rebuild portable ZIP from an existing zip + latest repo app/packaging/models.
  Strips __pycache__/.pyc so customer extract does not fight MAX_PATH.
#>
param(
  [string]$SourceZip = "",
  [string]$Version = "0.2.3"
)
$ErrorActionPreference = "Stop"
$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$Dist = Join-Path $Root "dist"
$RepoApp = Join-Path $Root "backend\app"
if (-not $SourceZip) {
  $SourceZip = Join-Path $Dist "DongdaemunReceiving-offline-portable-win-x64-v0.2.2.zip"
}
if (-not (Test-Path -LiteralPath $SourceZip)) { throw "Source zip missing: $SourceZip" }

$StageRoot = Join-Path $Dist "_restage-$Version"
$Stage = Join-Path $StageRoot "DongdaemunReceiving"
$OutZip = Join-Path $Dist ("DongdaemunReceiving-offline-portable-win-x64-v{0}.zip" -f $Version)

Write-Host "[INFO] Extracting $SourceZip"
if (Test-Path $StageRoot) { Remove-Item $StageRoot -Recurse -Force }
New-Item -ItemType Directory -Force -Path $StageRoot | Out-Null
& tar.exe -xf $SourceZip -C $StageRoot
if (-not (Test-Path (Join-Path $Stage "vendor\python\python.exe"))) {
  throw "Extracted stage missing vendor\python\python.exe"
}

Write-Host "[INFO] Refresh backend/app from repo"
$StageApp = Join-Path $Stage "backend\app"
if (Test-Path $StageApp) { Remove-Item $StageApp -Recurse -Force }
Copy-Item $RepoApp $StageApp -Recurse
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "verify-staged-backend-app.ps1") -RepoApp $RepoApp -StagedApp $StageApp
if ($LASTEXITCODE -ne 0) { throw "staged app verify failed" }

Write-Host "[INFO] Reset staged storage skeleton (no customer data; fix empty-dir ZIP quirk)"
. (Join-Path $PackagingDir "storage-skeleton.ps1")
Reset-StagedStorageSkeleton -StageBackend (Join-Path $Stage "backend")

Write-Host "[INFO] Refresh frontend standalone from the latest Next build"
$FrontendRoot = Join-Path $Root "frontend"
$StandaloneSrc = Join-Path $FrontendRoot ".next\standalone"
$StandaloneMarker = Join-Path $StandaloneSrc "server.js"
if (-not (Test-Path -LiteralPath $StandaloneMarker)) {
  throw "Frontend standalone missing: $StandaloneMarker. Run npm run build in frontend first."
}
$StageFrontend = Join-Path $Stage "frontend"
$StageStandalone = Join-Path $StageFrontend ".next\standalone"
if (Test-Path -LiteralPath $StageStandalone) { Remove-Item -LiteralPath $StageStandalone -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $StageFrontend ".next") | Out-Null
Copy-Item -LiteralPath $StandaloneSrc -Destination $StageStandalone -Recurse -Force
if (Test-Path -LiteralPath (Join-Path $FrontendRoot "package.json")) {
  Copy-Item -LiteralPath (Join-Path $FrontendRoot "package.json") -Destination (Join-Path $StageFrontend "package.json") -Force
}

Write-Host "[INFO] Refresh packaging scripts"
$StagePack = Join-Path $Stage "packaging"
@(
  "start.ps1","start-on-logon.ps1","stop.ps1","install.ps1","install-autostart.ps1","install-autostart.bat",
  "uninstall-autostart.ps1","uninstall-autostart.bat","show-pairing-code.ps1","show-pairing-code.bat",
  "create-desktop-shortcut.ps1","TOKEN_STORAGE.md","agent-common.ps1","open-lan-firewall.ps1"
) | ForEach-Object {
  $src = Join-Path $PackagingDir $_
  if (Test-Path $src) { Copy-Item $src (Join-Path $StagePack $_) -Force }
}

Write-Host "[INFO] Copy OCR models required by ocr.py"
$ModelsDst = Join-Path $Stage "vendor\paddlex-models"
New-Item -ItemType Directory -Force -Path $ModelsDst | Out-Null
$Official = Join-Path $env:USERPROFILE ".paddlex\official_models"
foreach ($name in @(
  "PP-OCRv5_mobile_det",
  "korean_PP-OCRv5_mobile_rec",
  "PP-OCRv5_server_det",
  "PP-LCNet_x1_0_textline_ori"
)) {
  $src = Join-Path $Official $name
  if (-not (Test-Path $src)) { $src = Join-Path $ModelsDst $name }
  if (-not (Test-Path $src)) {
    if ($name -eq "PP-OCRv5_server_det" -or $name -eq "PP-LCNet_x1_0_textline_ori") {
      Write-Host "[WARN] optional model missing: $name"
      continue
    }
    throw "Required OCR model missing: $name"
  }
  $dst = Join-Path $ModelsDst $name
  if ((Resolve-Path $src).Path -ne (Resolve-Path $dst -ErrorAction SilentlyContinue).Path) {
    if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
    Copy-Item $src $dst -Recurse -Force
  }
  Write-Host "[OK] model $name"
}

Write-Host "[INFO] Strip __pycache__ / .pyc"
Get-ChildItem -LiteralPath $Stage -Recurse -Force -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
  ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
Get-ChildItem -LiteralPath $Stage -Recurse -Force -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
  ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }

Write-Host "[INFO] Compress $OutZip"
if (Test-Path $OutZip) { Remove-Item $OutZip -Force }
Push-Location $StageRoot
try { tar.exe -a -cf $OutZip "DongdaemunReceiving" } finally { Pop-Location }
if (-not (Test-Path $OutZip) -or ((Get-Item $OutZip).Length -lt 1MB)) { throw "ZIP creation failed" }

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "verify-portable-app-modules.ps1") -ZipPath $OutZip -RepoApp $RepoApp
if ($LASTEXITCODE -ne 0) { throw "ZIP app module verify failed" }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "verify-portable-zip.ps1") -Path $OutZip
if ($LASTEXITCODE -ne 0) { throw "ZIP layout verify failed" }

Write-Host ("[OK] {0} ({1:N1} MB)" -f $OutZip, ((Get-Item $OutZip).Length / 1MB))
Write-Output $OutZip
