#Requires -Version 5.1
# Read-only check: storage/results paths must not be 0-byte file entries.
param(
  [Parameter(Mandatory = $true)]
  [string]$ZipPath
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $ZipPath)) { throw "ZIP missing: $ZipPath" }
$ZipFull = (Resolve-Path -LiteralPath $ZipPath).Path

Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::OpenRead($ZipFull)
$failed = 0
try {
  $storage = @($z.Entries | Where-Object {
    ($_.FullName -replace '\\', '/') -match 'DongdaemunReceiving/backend/storage/'
  })
  Write-Host ("storage_entries={0}" -f $storage.Count)

  $leafNames = @(
    "ocr-status", "ocr-batches", "ocr", "ocr-reviews", "ocr-structures",
    "order-matches", "receiving", "exports", "auto-pipelines",
    "preprocessed", "supplier-aliases", "product-field-memory"
  )
  foreach ($name in $leafNames) {
    $norm = "DongdaemunReceiving/backend/storage/results/$name"
    $exactFile = @($storage | Where-Object {
      $f = ($_.FullName -replace '\\', '/').TrimEnd('/')
      $f -eq $norm -and -not $_.FullName.EndsWith('/') -and -not $_.FullName.EndsWith('\')
    })
    $asDirOrChild = @($storage | Where-Object {
      $f = ($_.FullName -replace '\\', '/')
      $f -eq "$norm/" -or $f.StartsWith("$norm/")
    })
    if ($exactFile.Count -gt 0 -and $exactFile[0].Length -eq 0 -and $asDirOrChild.Count -eq 0) {
      Write-Host "FAIL $name is a 0-byte file entry (not a directory)"
      $failed++
    } elseif ($asDirOrChild.Count -eq 0 -and $exactFile.Count -eq 0) {
      Write-Host "WARN $name missing from ZIP (runtime mkdir will create)"
    } else {
      Write-Host "PASS $name is directory/child entry (count=$($asDirOrChild.Count))"
    }
  }

  # Allow only .keep and README.txt as non-dir file payloads under storage.
  $badData = @($storage | Where-Object {
    $f = ($_.FullName -replace '\\', '/')
    (-not $f.EndsWith('/')) -and
    ($_.Length -gt 0) -and
    ((Split-Path $f -Leaf) -notin @('.keep', 'README.txt'))
  })
  if ($badData.Count -gt 0) {
    Write-Host "FAIL user/test data files found under storage:"
    $badData | ForEach-Object { Write-Host ("  {0} len={1}" -f $_.FullName, $_.Length) }
    $failed += $badData.Count
  } else {
    Write-Host "PASS no user/test data files under storage (only .keep/README)"
  }

  # Extract ocr-status to temp and confirm filesystem type.
  $tmp = Join-Path $env:TEMP ("ddr-storage-zip-verify-" + [guid]::NewGuid().ToString('n').Substring(0, 8))
  New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  try {
    Push-Location $tmp
    try {
      & tar.exe -xf $ZipFull "DongdaemunReceiving/backend/storage/results/ocr-status"
    } finally { Pop-Location }
    $p = Join-Path $tmp "DongdaemunReceiving\backend\storage\results\ocr-status"
    if (-not (Test-Path -LiteralPath $p)) {
      Write-Host "FAIL ocr-status missing after extract"
      $failed++
    } elseif (-not (Get-Item -LiteralPath $p).PSIsContainer) {
      Write-Host "FAIL ocr-status extracted as FILE"
      $failed++
    } else {
      Write-Host "PASS ocr-status extracts as DIRECTORY"
    }
  } finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  }
} finally {
  $z.Dispose()
}

if ($failed -gt 0) {
  Write-Host "FAILED=$failed"
  exit 1
}
Write-Host "ALL_STORAGE_ZIP_CHECKS_PASSED"
