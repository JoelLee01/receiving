#Requires -Version 5.1
<#
  Audit portable ZIP: every repo backend/app/*.py present with matching SHA-256.
  Also checks agent markers and rejects illegal Windows path chars in entry names.
#>
param(
  [Parameter(Mandatory = $true)][string]$ZipPath,
  [Parameter(Mandatory = $true)][string]$RepoApp
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

if (-not (Test-Path -LiteralPath $ZipPath)) { throw "ZIP missing: $ZipPath" }
if (-not (Test-Path -LiteralPath $RepoApp)) { throw "RepoApp missing: $RepoApp" }

$failed = @()
$repoFiles = @(Get-ChildItem -LiteralPath $RepoApp -Filter *.py -File)
$z = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $ZipPath).Path)
try {
  $invalid = [System.IO.Path]::GetInvalidFileNameChars()
  foreach ($e in $z.Entries) {
    foreach ($seg in ($e.FullName -split '[/\\]')) {
      if ([string]::IsNullOrEmpty($seg)) { continue }
      if ($seg.IndexOfAny($invalid) -ge 0) {
        $failed += "illegal path chars in zip entry: $($e.FullName)"
        break
      }
    }
  }

  $prefix = $null
  foreach ($e in $z.Entries) {
    if ($e.FullName -match '^(.*?/)backend/app/main\.py$') {
      $prefix = $Matches[1]
      break
    }
  }
  if (-not $prefix) { $failed += "backend/app/main.py not found in zip"; Write-Host ($failed -join "`n"); exit 1 }

  foreach ($f in $repoFiles) {
    $entryName = $prefix + "backend/app/" + $f.Name
    $entry = $z.GetEntry($entryName)
    if (-not $entry) {
      $failed += "missing in zip: $entryName"
      continue
    }
    $tmp = Join-Path $env:TEMP ("saip-zip-check-" + $f.Name)
    $in = $entry.Open()
    try {
      $out = [System.IO.File]::Create($tmp)
      try { $in.CopyTo($out) } finally { $out.Dispose() }
    } finally { $in.Dispose() }
    $repoHash = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash
    $zipHash = (Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    if ($repoHash -ne $zipHash) {
      $failed += "content mismatch: $($f.Name)"
    }
  }

  foreach ($marker in @(
    "backend/app/agent_security.py",
    "backend/app/agent_middleware.py",
    "backend/app/pair_ui.py",
    "packaging/install-autostart.ps1",
    "packaging/show-pairing-code.ps1",
    "vendor/paddlex-models/PP-OCRv5_mobile_det/"
  )) {
    $markerNorm = ($marker -replace '\\', '/').TrimEnd('/')
    $hit = $z.Entries | Where-Object {
      $name = $_.FullName -replace '\\', '/'
      ($name -like ("*" + $markerNorm)) -or ($name -like ("*" + $markerNorm + "/*"))
    } | Select-Object -First 1
    if (-not $hit) { $failed += "missing marker: $marker" }
  }
}
finally {
  $z.Dispose()
}

if ($failed.Count) {
  $failed | ForEach-Object { Write-Host "[FAIL] $_" -ForegroundColor Red }
  Write-Host "RESULT: FAIL ($($failed.Count))"
  exit 1
}
Write-Host "[OK] ZIP backend/app matches repo ($($repoFiles.Count) .py) + agent markers"
Write-Host "RESULT: PASS"
exit 0
