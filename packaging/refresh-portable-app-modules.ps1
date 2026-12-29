#Requires -Version 5.1
<#
  Rebuild a portable ZIP so EVERY backend/app/*.py matches the repo (byte-identical),
  and refresh packaging agent scripts. Does not read/write customer backend\storage.
#>
param(
  [string]$SourceZip = "",
  [string]$OutZip = "",
  [string]$Version = "0.2.2"
)
$ErrorActionPreference = "Stop"
$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$RepoApp = Join-Path $Root "backend\app"
if (-not $SourceZip) {
  $SourceZip = Join-Path $Root "dist\DongdaemunReceiving-offline-portable-win-x64-v0.2.1.zip"
  if (-not (Test-Path $SourceZip)) {
    $SourceZip = Join-Path $Root "dist\DongdaemunReceiving-offline-portable-win-x64-v0.2.0.zip"
  }
}
if (-not $OutZip) {
  $OutZip = Join-Path $Root ("dist\DongdaemunReceiving-offline-portable-win-x64-v{0}.zip" -f $Version)
}
if (-not (Test-Path -LiteralPath $SourceZip)) { throw "Source zip missing: $SourceZip" }

$updates = @{}
Get-ChildItem -LiteralPath $RepoApp -Filter *.py -File | ForEach-Object {
  $updates["DongdaemunReceiving/backend/app/$($_.Name)"] = $_.FullName
}
@(
  "install-autostart.ps1","install-autostart.bat",
  "uninstall-autostart.ps1","uninstall-autostart.bat",
  "show-pairing-code.ps1","show-pairing-code.bat",
  "start.ps1","start-on-logon.ps1","TOKEN_STORAGE.md","create-desktop-shortcut.ps1"
) | ForEach-Object {
  $p = Join-Path $PackagingDir $_
  if (Test-Path -LiteralPath $p) {
    $updates["DongdaemunReceiving/packaging/$_"] = $p
  }
}

Write-Host "Refreshing $($updates.Count) entries from repo into ZIP"
Write-Host "  source=$SourceZip"
Write-Host "  out=$OutZip"

Add-Type -AssemblyName System.IO.Compression.FileSystem
$replaceSet = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
foreach ($k in $updates.Keys) { [void]$replaceSet.Add(($k -replace '\\', '/')) }

$tmp = Join-Path $Root ("dist\_portable-refresh-{0}.partial.zip" -f $Version)
if (Test-Path $tmp) { Remove-Item $tmp -Force }
$copied = 0
$skipped = 0
$invalid = [System.IO.Path]::GetInvalidFileNameChars()

function Get-SafeZipRelative([string]$FullName) {
  $norm = $FullName -replace '\\', '/'
  $isDir = $norm.EndsWith('/')
  $segments = @()
  foreach ($raw in ($norm -split '/')) {
    if ([string]::IsNullOrEmpty($raw)) { continue }
    if ($raw -eq '.' -or $raw -eq '..') { throw "Unsafe zip path: $FullName" }
    $safe = $raw
    foreach ($ch in $invalid) { $safe = $safe.Replace([string]$ch, '_') }
    $safe = $safe.TrimEnd(' ', '.')
    if ([string]::IsNullOrEmpty($safe)) { $safe = '_' }
    $segments += $safe
  }
  $joined = ($segments -join '/')
  if ($isDir -and $joined) { return ($joined + '/') }
  return $joined
}

$zin = [System.IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $SourceZip).Path)
$zout = [System.IO.Compression.ZipFile]::Open($tmp, [System.IO.Compression.ZipArchiveMode]::Create)
try {
  foreach ($info in $zin.Entries) {
    $orig = ($info.FullName -replace '\\', '/')
    $safeName = Get-SafeZipRelative $info.FullName
    if ($replaceSet.Contains($orig) -or $replaceSet.Contains($safeName)) {
      $skipped++
      continue
    }
    $entry = $zout.CreateEntry($safeName, [System.IO.Compression.CompressionLevel]::Optimal)
    $isDir = $info.FullName.EndsWith('/') -or $info.FullName.EndsWith('\') -or ($info.Name -eq '' -and $info.Length -eq 0)
    if (-not $isDir) {
      $inStream = $info.Open()
      try {
        $outStream = $entry.Open()
        try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose() }
      } finally { $inStream.Dispose() }
    }
    $copied++
    if (($copied % 2000) -eq 0) { Write-Host "  copied $copied…" }
  }
  foreach ($arc in ($updates.Keys | Sort-Object)) {
    $bytes = [System.IO.File]::ReadAllBytes($updates[$arc])
    $entry = $zout.CreateEntry($arc, [System.IO.Compression.CompressionLevel]::Optimal)
    $outStream = $entry.Open()
    try { $outStream.Write($bytes, 0, $bytes.Length) } finally { $outStream.Dispose() }
    Write-Host "  + $arc ($($bytes.Length) bytes)"
  }
} finally {
  $zout.Dispose()
  $zin.Dispose()
}

Write-Host "copied=$copied skipped_old=$skipped"

if (Test-Path -LiteralPath $OutZip) {
  $bak = "$OutZip.bak-$(Get-Date -Format yyyyMMddHHmmss)"
  Move-Item -LiteralPath $OutZip -Destination $bak -Force
  Write-Host "Backed up previous out zip -> $bak"
}
Move-Item -LiteralPath $tmp -Destination $OutZip -Force

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "verify-portable-app-modules.ps1") `
  -ZipPath $OutZip -RepoApp $RepoApp
if ($LASTEXITCODE -ne 0) { throw "Verification failed after refresh" }

# Extend existing vendor audit
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PackagingDir "verify-portable-zip.ps1") -Path $OutZip
if ($LASTEXITCODE -ne 0) { throw "Vendor/runtime verification failed" }

Write-Host "[OK] refreshed ZIP: $OutZip size=$((Get-Item -LiteralPath $OutZip).Length)"
Write-Output $OutZip
