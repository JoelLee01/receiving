#Requires -Version 5.1
# Open Windows Firewall for same-Wi-Fi access to UI(:3000) and API(:18000).
# Run once (may prompt for Administrator).
$ErrorActionPreference = "Stop"

$rules = @(
  @{ Name = "SaipReceiving-UI-3000"; Port = 3000 },
  @{ Name = "SaipReceiving-API-18000"; Port = 18000 }
)

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
  Write-Host "[INFO] Administrator elevation required for firewall rules..."
  $script = $MyInvocation.MyCommand.Path
  Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$script`""
  ) -Wait
  exit $LASTEXITCODE
}

foreach ($rule in $rules) {
  $existing = Get-NetFirewallRule -DisplayName $rule.Name -ErrorAction SilentlyContinue
  if ($existing) {
    Write-Host "[OK] already exists: $($rule.Name)"
    continue
  }
  New-NetFirewallRule `
    -DisplayName $rule.Name `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $rule.Port `
    -Profile Private,Domain `
    -Description "Dongdaemun receiving local LAN access" | Out-Null
  Write-Host "[OK] added: $($rule.Name) TCP $($rule.Port)"
}

Write-Host ""
Write-Host "Done. Other PCs on same Wi-Fi can use http://<this-pc-ip>:3000"
pause
