$ErrorActionPreference = "Stop"
$packagingDir = $PSScriptRoot
$projectRoot = Resolve-Path (Join-Path $packagingDir "..")
$startBat = Join-Path $packagingDir "start.bat"
if (-not (Test-Path $startBat)) {
  throw "start.bat not found: $startBat"
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop "동대문 사입입고.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $startBat
$shortcut.WorkingDirectory = $projectRoot.Path
$shortcut.WindowStyle = 1
$shortcut.Description = "동대문 사입 입고 MVP (로컬 독립 실행)"
$shortcut.Save()
Write-Host "Created: $shortcutPath"
