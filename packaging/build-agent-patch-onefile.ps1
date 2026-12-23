#Requires -Version 5.1
<#
  Wrap an agent patch ZIP (from build-agent-patch.ps1) into one double-click .cmd.
  The ZIP is embedded as base64 after the last batch line.
#>
param(
  [Parameter(Mandatory = $true)][string]$ZipPath,
  [Parameter(Mandatory = $true)][string]$OutPath
)
$ErrorActionPreference = "Stop"

$header = @'
@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Dongdaemun OCR Update
set "DDR_SELF=%~f0"
set "DDR_DEST=%TEMP%\ddr-ocr-patch"
set "DDR_ZIP=%TEMP%\ddr-ocr-patch.zip"
set "SAIP_PATCH_NO_PAUSE=1"
echo.
echo Dongdaemun OCR update - please wait, do not close this window.
echo.
if exist "%DDR_DEST%" rmdir /s /q "%DDR_DEST%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $m='::PAY'+'LOAD::'; $t=[IO.File]::ReadAllText($env:DDR_SELF); $i=$t.LastIndexOf($m,[StringComparison]::Ordinal); if($i -lt 0){throw 'Update data missing'}; [IO.File]::WriteAllBytes($env:DDR_ZIP,[Convert]::FromBase64String($t.Substring($i+$m.Length))); Expand-Archive -LiteralPath $env:DDR_ZIP -DestinationPath $env:DDR_DEST -Force"
if errorlevel 1 (
  echo.
  echo [FAILED] Could not unpack the update. Copy the file again and retry.
  pause
  exit /b 1
)
call "%DDR_DEST%\apply-agent-patch.cmd"
exit /b %ERRORLEVEL%
::PAYLOAD::
'@

$header = ($header -replace "`r?`n", "`r`n").TrimEnd() + "`r`n"
$zipFull = (Resolve-Path -LiteralPath $ZipPath).Path
$body = [Convert]::ToBase64String([IO.File]::ReadAllBytes($zipFull), [Base64FormattingOptions]::InsertLineBreaks)
[IO.File]::WriteAllText($OutPath, $header + $body + "`r`n", [Text.Encoding]::ASCII)
Write-Host "[OK] $OutPath size=$((Get-Item -LiteralPath $OutPath).Length)"
