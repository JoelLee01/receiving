#Requires -Version 5.1
# Hotfix for existing installs where "동대문 연결코드" opens Windows Browse (찾아보기)
# because show-pairing-code.bat was missing. Does NOT touch backend\storage.
$ErrorActionPreference = "Stop"
$AppDir = Join-Path $env:LOCALAPPDATA "DongdaemunReceiving"
$PackagingDir = $PSScriptRoot

if (-not (Test-Path -LiteralPath $AppDir)) {
  throw "Install folder not found: $AppDir — run Setup.exe first."
}

$pairPs1 = Join-Path $PackagingDir "show-pairing-code.ps1"
$pairBat = Join-Path $PackagingDir "show-pairing-code.bat"
$startBat = Join-Path $PackagingDir "start-agent.bat"
if (-not (Test-Path -LiteralPath $pairPs1)) { throw "Missing $pairPs1" }

Copy-Item $pairPs1 (Join-Path $AppDir "show-pairing-code.ps1") -Force
Copy-Item $pairBat (Join-Path $AppDir "show-pairing-code.bat") -Force
if (Test-Path -LiteralPath $startBat) {
  Copy-Item $startBat (Join-Path $AppDir "start-agent.bat") -Force
}

$payloadPair = Join-Path $AppDir "payload\DongdaemunReceiving\packaging"
if (Test-Path -LiteralPath $payloadPair) {
  Copy-Item $pairPs1 (Join-Path $payloadPair "show-pairing-code.ps1") -Force
  Copy-Item $pairBat (Join-Path $payloadPair "show-pairing-code.bat") -Force
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shell = New-Object -ComObject WScript.Shell
$targets = @(
  @{ Name = "동대문 사입입고 연결코드.lnk"; Bat = "show-pairing-code.bat" },
  @{ Name = "동대문 연결코드.lnk"; Bat = "show-pairing-code.bat" },
  @{ Name = "동대문 사입입고 Agent.lnk"; Bat = "start-agent.bat" }
)
foreach ($t in $targets) {
  $batPath = Join-Path $AppDir $t.Bat
  if (-not (Test-Path -LiteralPath $batPath)) { continue }
  $lnk = Join-Path $desktop $t.Name
  $sc = $shell.CreateShortcut($lnk)
  $sc.TargetPath = $batPath
  $sc.WorkingDirectory = $AppDir
  $sc.WindowStyle = 1
  $sc.Save()
  Write-Host "Fixed: $lnk -> $batPath"
}

Write-Host "[OK] pairing shortcut repaired (storage untouched)"
Write-Host "이제 바탕화면 '연결코드'를 다시 눌러 보세요."
