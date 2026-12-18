$ErrorActionPreference = "Stop"
$packagingDir = $PSScriptRoot
$projectRoot = Resolve-Path (Join-Path $packagingDir "..")
$startBat = Join-Path $packagingDir "start.bat"
$pairBat = Join-Path $packagingDir "show-pairing-code.bat"
if (-not (Test-Path $startBat)) {
  throw "start.bat not found: $startBat"
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shell = New-Object -ComObject WScript.Shell

$shortcutPath = Join-Path $desktop "동대문 사입입고.lnk"
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $startBat
$shortcut.WorkingDirectory = $projectRoot.Path
$shortcut.WindowStyle = 1
$shortcut.Description = "동대문 사입 입고 (로컬 실행)"
$shortcut.Save()
Write-Host "Created: $shortcutPath"

if (Test-Path $pairBat) {
  $pairPath = Join-Path $desktop "동대문 연결코드.lnk"
  $pair = $shell.CreateShortcut($pairPath)
  $pair.TargetPath = $pairBat
  $pair.WorkingDirectory = $packagingDir
  $pair.WindowStyle = 1
  $pair.Description = "Vercel 사이트 연결 코드 (명령창 불필요)"
  $pair.Save()
  Write-Host "Created: $pairPath"
}
