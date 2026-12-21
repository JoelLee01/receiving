#Requires -Version 5.1
<#
  Ensure staged backend/app matches the repo tree (count + SHA-256 per .py).
  Prevents shipping a new main.py against stale ocr.py (ImportError on customer PCs).
#>
param(
  [Parameter(Mandatory = $true)][string]$RepoApp,
  [Parameter(Mandatory = $true)][string]$StagedApp
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $RepoApp)) { throw "RepoApp missing: $RepoApp" }
if (-not (Test-Path -LiteralPath $StagedApp)) { throw "StagedApp missing: $StagedApp" }

$repo = @(Get-ChildItem -LiteralPath $RepoApp -Filter *.py -File)
$stage = @(Get-ChildItem -LiteralPath $StagedApp -Filter *.py -File)
$repoMap = @{}
foreach ($f in $repo) { $repoMap[$f.Name] = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash }
$failed = @()

if ($repo.Count -ne $stage.Count) {
  $failed += "count mismatch repo=$($repo.Count) staged=$($stage.Count)"
}

foreach ($f in $stage) {
  if (-not $repoMap.ContainsKey($f.Name)) {
    $failed += "extra staged file: $($f.Name)"
    continue
  }
  $h = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
  if ($h -ne $repoMap[$f.Name]) {
    $failed += "hash mismatch: $($f.Name)"
  }
}
foreach ($name in $repoMap.Keys) {
  if (-not (Test-Path -LiteralPath (Join-Path $StagedApp $name))) {
    $failed += "missing staged file: $name"
  }
}

$ocr = Join-Path $StagedApp "ocr.py"
$main = Join-Path $StagedApp "main.py"
$sec = Join-Path $StagedApp "agent_security.py"
foreach ($must in @($ocr, $main, $sec, (Join-Path $StagedApp "agent_middleware.py"), (Join-Path $StagedApp "pair_ui.py"))) {
  if (-not (Test-Path -LiteralPath $must)) { $failed += "required missing: $(Split-Path $must -Leaf)" }
}
if (Test-Path -LiteralPath $ocr) {
  $ocrText = Get-Content -LiteralPath $ocr -Raw -ErrorAction SilentlyContinue
  if ($ocrText -notmatch 'def\s+resolve_ocr_device\s*\(') {
    $failed += "ocr.py missing resolve_ocr_device()"
  }
}
if (Test-Path -LiteralPath $sec) {
  $secText = Get-Content -LiteralPath $sec -Raw -ErrorAction SilentlyContinue
  if ($secText -notmatch 'APP_VERSION\s*=\s*"0\.2\.6"') {
    Write-Host "[WARN] agent_security APP_VERSION is not 0.2.6 (check intentionally)" -ForegroundColor Yellow
  }
}

if ($failed.Count) {
  $failed | ForEach-Object { Write-Host "[FAIL] $_" -ForegroundColor Red }
  exit 1
}
Write-Host "[OK] staged backend/app matches repo ($($repo.Count) .py, hashes equal)"
exit 0
