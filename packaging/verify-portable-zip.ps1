#Requires -Version 5.1
<#
  Audit a Portable ZIP for required vendor/runtime/models without full extract.
  Exit 0 only when all required pieces exist. Model missing => failure.
#>
param(
  [Parameter(Mandatory = $true)]
  [string]$Path
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Fail([string]$Message) {
  Write-Host "[FAIL] $Message" -ForegroundColor Red
  $script:Failed += $Message
}
function Ok([string]$Message) {
  Write-Host "[OK] $Message" -ForegroundColor Green
}

$Failed = @()
if (-not (Test-Path $Path)) { throw "not found: $Path" }

$z = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path $Path).Path)
try {
  $names = @($z.Entries | ForEach-Object { $_.FullName -replace '\\', '/' })
  Write-Host "Auditing ZIP entries=$($names.Count): $Path"

  $required = @(
    "vendor/python/python.exe",
    "vendor/node/node.exe",
    "vendor/wheels/",
    "vendor/paddlex-models/PP-OCRv5_mobile_det",
    "vendor/paddlex-models/korean_PP-OCRv5_mobile_rec",
    "backend/app/main.py",
    "backend/app/ocr.py",
    "backend/app/agent_security.py",
    "backend/app/agent_middleware.py",
    "backend/app/pair_ui.py",
    "packaging/start.ps1",
    "packaging/install.ps1",
    "packaging/install-autostart.ps1",
    "packaging/show-pairing-code.ps1"
  )
  foreach ($rel in $required) {
    $hit = $names | Where-Object { $_ -like "*$rel*" } | Select-Object -First 1
    if ($hit) { Ok "$rel" } else { Fail "missing $rel" }
  }

  $paddle = $names | Where-Object { $_ -match 'vendor/wheels/.*paddle' }
  if ($paddle) { Ok ("paddle wheels: " + @($paddle).Count) }
  else { Fail "no paddle* wheels under vendor/wheels" }
}
finally {
  $z.Dispose()
}

if ($Failed.Count) {
  Write-Host ""
  Write-Host "RESULT: FAIL ($($Failed.Count) issues) — not an offline-installable package."
  exit 1
}
Write-Host ""
Write-Host "RESULT: PASS — portable package contains required runtimes and OCR models."
exit 0
