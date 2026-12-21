#Requires -Version 5.1
<#
  Shared empty storage layout for portable ZIP staging.
  Windows tar packs truly empty directories as 0-byte *files*. Place a tiny
  .keep marker inside each directory so ZIP extraction creates real folders.
  Never copies customer/runtime data — skeleton only.
#>

function Get-AgentStorageSkeletonDirs {
  return @(
    "storage\originals",
    "storage\uploads\zips",
    "storage\temporary\rendered",
    "storage\results\preprocessed",
    "storage\results\ocr",
    "storage\results\ocr-status",
    "storage\results\ocr-batches",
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
}

function Reset-StagedStorageSkeleton {
  param(
    [Parameter(Mandatory = $true)]
    [string]$StageBackend,
    [string]$ReadmeText = "고객 데이터 폴더. 업데이트 시 삭제 금지."
  )
  $storage = Join-Path $StageBackend "storage"
  if (Test-Path -LiteralPath $storage) {
    # Staged package tree only — never the live AppData customer storage.
    Remove-Item -LiteralPath $storage -Recurse -Force
  }
  foreach ($rel in (Get-AgentStorageSkeletonDirs)) {
    $dir = Join-Path $StageBackend $rel
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    # Marker forces directory entries through Windows tar/zip empty-dir quirks.
    Set-Content -Path (Join-Path $dir ".keep") -Value "" -Encoding Ascii -NoNewline
  }
  Set-Content -Path (Join-Path $storage "README.txt") -Encoding UTF8 -Value $ReadmeText
}
