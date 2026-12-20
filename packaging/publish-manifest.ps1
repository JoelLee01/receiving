#Requires -Version 5.1
<#
  After uploading DongdaemunReceivingSetup.exe to GitHub Releases (or another HTTPS host),
  run this to flip the Vercel download button on:

    powershell -File packaging\publish-manifest.ps1 `
      -DownloadUrl "https://github.com/JoelLee01/receiving/releases/download/v0.2.1-agent/DongdaemunReceivingSetup.exe" `
      -Version 0.2.1

  Then redeploy the frontend so /releases/manifest.json is live.
#>
param(
  [Parameter(Mandatory = $true)]
  [string]$DownloadUrl,
  [string]$SetupPath = "",
  [string]$Version = "0.2.3"
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $SetupPath) {
  $SetupPath = Join-Path $Root "dist\DongdaemunReceivingSetup.exe"
}
if (-not (Test-Path $SetupPath)) { throw "Setup not found: $SetupPath" }

$item = Get-Item $SetupPath
$hash = (Get-FileHash $SetupPath -Algorithm SHA256).Hash.ToLowerInvariant()
$manifestPath = Join-Path $Root "frontend\public\releases\manifest.json"

$manifest = @{
  product = "DongdaemunReceiving"
  latestVersion = $Version
  available = $true
  os = "Windows 10/11/Server 2019 x64"
  installer = @{
    fileName = "DongdaemunReceivingSetup.exe"
    url = $DownloadUrl
    sizeBytes = [int64]$item.Length
    sha256 = $hash
    publishedAt = (Get-Date).ToUniversalTime().ToString("o")
  }
  notes = "로그인 시 Local Agent 자동 실행. 최초 1회 페어링 후 Credential Manager로 자동 재연결."
  installSteps = @(
    "Setup.exe 다운로드 버튼을 누릅니다.",
    "다운로드한 DongdaemunReceivingSetup.exe를 실행합니다.",
    "설치가 끝나면 Windows 로그인 시 Local Agent가 자동 실행되도록 등록됩니다.",
    "최초 1회만 바탕화면 '연결코드'로 코드를 확인한 뒤 사이트에 입력합니다.",
    "이후에는 PC를 켜고 사이트에 접속하면 자동으로 연결됩니다."
  )
  troubleshooting = @(
    "연결 대기 중이면 Windows 로그인 후 Agent 자동 기동을 잠시 기다리세요.",
    "계속 안 되면 바탕화면 Agent 바로가기로 실행하세요.",
    "브라우저가 로컬 네트워크 접근을 물으면 허용하세요.",
    "인증이 폐기된 경우에만 연결코드로 다시 페어링하세요.",
    "Python·Node·명령창 작업은 필요하지 않습니다."
  )
}

$json = $manifest | ConvertTo-Json -Depth 6
# UTF-8 without BOM (Set-Content -Encoding UTF8 adds BOM on Windows PowerShell 5.1)
[System.IO.File]::WriteAllText($manifestPath, $json + "`n", (New-Object System.Text.UTF8Encoding $false))
Write-Host "[OK] wrote $manifestPath"
Write-Host "sha256=$hash"
Write-Host "size=$($item.Length)"
Write-Host "Redeploy frontend, then the download button will activate."
