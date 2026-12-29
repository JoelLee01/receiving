#Requires -Version 5.1
<#
  Build a small patch ZIP (app code + launchers only) for PCs that already
  installed Setup. Full ~700MB Setup is still required for first install.
#>
param(
  [string]$Version = "0.2.10"
)
$ErrorActionPreference = "Stop"
$PackagingDir = $PSScriptRoot
$Root = Resolve-Path (Join-Path $PackagingDir "..")
$OutDir = Join-Path $Root "dist"
$Stage = Join-Path $OutDir ("agent-patch-stage-v{0}" -f $Version)
$ZipPath = Join-Path $OutDir ("DongdaemunReceivingAgentPatch-v{0}.zip" -f $Version)

if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "app"), (Join-Path $Stage "packaging") | Out-Null

Copy-Item (Join-Path $Root "backend\app\*.py") (Join-Path $Stage "app") -Force
@(
  "start.ps1",
  "start-on-logon.ps1",
  "start-agent.bat",
  "show-pairing-code.ps1",
  "show-pairing-code.bat",
  "install-autostart.ps1",
  "install-autostart.bat",
  "uninstall-autostart.ps1",
  "uninstall-autostart.bat",
  "apply-agent-patch.ps1",
  "apply-agent-patch.bat",
  "apply-agent-patch.cmd",
  "패치적용.cmd",
  "install-from-setup.ps1",
  "repair-setup-extract.cmd",
  "fix-pairing-404.cmd"
) | ForEach-Object {
  $src = Join-Path $PackagingDir $_
  if (Test-Path $src) {
    Copy-Item $src (Join-Path $Stage "packaging\$_") -Force
    if ($_ -in @(
      "start-agent.bat", "start-on-logon.ps1", "show-pairing-code.bat", "show-pairing-code.ps1",
      "apply-agent-patch.ps1", "apply-agent-patch.bat", "apply-agent-patch.cmd", "패치적용.cmd",
      "install-from-setup.ps1", "repair-setup-extract.cmd", "fix-pairing-404.cmd"
    )) {
      Copy-Item $src (Join-Path $Stage $_) -Force
    }
  }
}

$readme = @"
Dongdaemun Local Agent Patch v$Version
=====================================

Use this ONLY if Setup is already installed.
First-time PCs still need the full DongdaemunReceivingSetup.exe (~700MB).

If Setup installed but payload\...\backend\app is missing
(or install-from-setup shows Zip extract failed / backend path not found):

  1. Unzip this archive
  2. Copy install-from-setup.ps1 into:
       %LOCALAPPDATA%\DongdaemunReceiving\
     (overwrite)
  3. Copy repair-setup-extract.cmd into the SAME folder
  4. Double-click repair-setup-extract.cmd
     OR open cmd and run it there
  5. Wait until [OK] Repair finished
  6. THEN run apply-agent-patch.cmd

If payload already exists and Agent just needs code update:
  - Unzip this archive
  - Double-click 패치적용.cmd
  - Wait until the window says the patch finished

What apply-agent-patch updates:
  - backend/app/*.py
  - packaging launchers / pairing scripts
  - LocalAppData\DongdaemunReceiving\start-agent.bat

What it NEVER touches:
  - backend\storage (OCR results, learning data, orders, etc.)
"@
Set-Content -Path (Join-Path $Stage "README-patch.txt") -Value $readme -Encoding UTF8

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $Stage "*") -DestinationPath $ZipPath -Force

$item = Get-Item $ZipPath
$hash = (Get-FileHash $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Host "[OK] $ZipPath"
Write-Host "size=$($item.Length)"
Write-Host "sha256=$hash"
Write-Output $ZipPath
