<#
.SYNOPSIS
  Starts Xenarch: the trusted service (if not installed as a service), the user-side terminal
  launcher, and opens the management UI in your browser.

.PARAMETER InsecureSameUser
  Development mode only: lets the vault store secrets while running as your own user. Agents
  running as the same user could then decrypt them. Prefer `setup.ps1 -InstallService`.
#>
param([switch]$InsecureSameUser, [switch]$NoBrowser)
. "$PSScriptRoot\scripts\common.ps1"
if (Test-IsAdmin) { throw "Do not start Xenarch as Administrator. Agents must never run elevated." }

$py = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "Python environment missing. Run .\setup.ps1 first." }
$xhome = Get-XenarchHome
$env:XENARCH_HOME = $xhome
$port = if ($env:XENARCH_MANAGEMENT_PORT) { [int]$env:XENARCH_MANAGEMENT_PORT } else { 8765 }

function Test-Mgmt {
    try { $null = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/api/status" -TimeoutSec 2; return $true }
    catch { return ($_.Exception.Response -ne $null) }  # 401 means it is up
}

if (Test-ServiceInstalled) {
    Write-Step "Using installed service (home: $xhome)"
    if (-not (Test-Mgmt)) { Write-Warn "Service not reachable on port $port. Check: Get-ScheduledTask 'Xenarch Service'; logs in $xhome\logs" }
}
elseif (-not (Test-Mgmt)) {
    Write-Step "Starting Xenarch in development mode (as $env:USERNAME)"
    if ($InsecureSameUser) {
        Write-Warn "INSECURE same-user mode: the vault is not isolated from agents."
        $env:XENARCH_ALLOW_SAME_USER_MODE = '1'
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $xhome 'logs') | Out-Null
    Start-Process -FilePath $py -ArgumentList '-m', 'xenarch.cli', 'serve' -WindowStyle Minimized `
        -RedirectStandardError (Join-Path $xhome 'logs\service.log') -WorkingDirectory $RepoRoot | Out-Null
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Mgmt) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    if (-not (Test-Mgmt)) { throw "Service did not start. See $xhome\logs\service.log" }
}

$launcherRunning = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*xenarch.cli launcher*' }
if (-not $launcherRunning) {
    Write-Step "Starting terminal launcher"
    Start-Process -FilePath $py -ArgumentList '-m', 'xenarch.cli', 'launcher' -WindowStyle Hidden `
        -RedirectStandardError (Join-Path $env:LOCALAPPDATA 'Xenarch\launcher.log') -WorkingDirectory $RepoRoot | Out-Null
}

$url = & $py -m xenarch.cli ui-url
if (-not $NoBrowser) { Start-Process $url }
Write-Step "Xenarch UI: http://127.0.0.1:$port/  (token is passed in the URL fragment and removed from the address bar)"
