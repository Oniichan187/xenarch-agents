<#
.SYNOPSIS
  Idempotent Xenarch setup for Windows 10/11 x64.

.DESCRIPTION
  * Verifies Windows build / support status.
  * Ensures uv (Python manager), Node.js LTS, Windows Terminal and the Qwen Code CLI are present
    (installs missing ones from official winget / npm sources after asking).
  * Creates the Python environment (uv sync) and builds the web UI.
  * Optional -InstallService: installs the trusted service under the dedicated, non-privileged
    'xenarch-svc' account (requires Administrator; prompts for elevation).
  Never disables Windows security features. Never runs agents as Administrator.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup.ps1
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallService -EnableHyperV
#>
param(
    [switch]$InstallService,
    [switch]$EnableHyperV,
    [switch]$Yes
)
. "$PSScriptRoot\scripts\common.ps1"

function Confirm-Step([string]$q) {
    if ($Yes) { return $true }
    return ((Read-Host "$q [y/N]") -match '^(y|j|yes|ja)$')
}

function Install-WithWinget([string]$id, [string]$label) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) { throw "$label is missing and winget is not available. Install $label manually from its official site." }
    if (-not (Confirm-Step "Install $label via winget ($id)?")) { throw "$label is required." }
    & $winget.Source install --id $id -e --source winget --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "winget install $id failed ($LASTEXITCODE)" }
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

if (Test-IsAdmin) {
    Write-Warn "setup.ps1 is running elevated. Only -InstallService needs Administrator; the rest should run as your normal user."
}
Assert-WindowsSupported

Write-Step "Checking prerequisites"
if (-not (Get-UvPath)) { Install-WithWinget 'astral-sh.uv' 'uv (Python package manager)' }
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Install-WithWinget 'OpenJS.NodeJS.LTS' 'Node.js LTS' }
if (-not (Get-Command wt -ErrorAction SilentlyContinue)) { Install-WithWinget 'Microsoft.WindowsTerminal' 'Windows Terminal' }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Install-WithWinget 'Git.Git' 'Git' }
if (-not (Get-Command qwen -ErrorAction SilentlyContinue)) {
    if (Confirm-Step "Install the Qwen Code CLI from npm (@qwen-code/qwen-code)?") {
        & npm install -g '@qwen-code/qwen-code@latest'
        if ($LASTEXITCODE -ne 0) { throw "npm install of Qwen Code failed" }
    }
}
Write-Host ("qwen  : " + ((& qwen --version) 2>$null))
Write-Host ("node  : " + (& node --version))
Write-Host ("uv    : " + (& (Get-UvPath) --version))

Write-Step "Creating Python environment"
Push-Location $RepoRoot
try {
    & (Get-UvPath) sync --python 3.12 --extra analysis
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

    Write-Step "Building web UI"
    Push-Location (Join-Path $RepoRoot 'frontend')
    try {
        & npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
    } finally { Pop-Location }
} finally { Pop-Location }

New-Item -ItemType Directory -Force -Path (Join-Path $env:LOCALAPPDATA 'Xenarch') | Out-Null

if ($InstallService) {
    Write-Step "Installing the isolated service (Administrator prompt)"
    $argsList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $RepoRoot 'scripts\install-service.ps1'),
                  '-InteractiveUser', "$env:USERDOMAIN\$env:USERNAME")
    if ($EnableHyperV) { $argsList += '-EnableHyperV' }
    $p = Start-Process powershell.exe -Verb RunAs -ArgumentList $argsList -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "service installation failed ($($p.ExitCode))" }
}
else {
    Write-Warn "Service not installed: Xenarch will run in development mode as your user. Secrets cannot be stored in that mode unless you start with -InsecureSameUser (not isolated). Run 'setup.ps1 -InstallService' for isolation."
}

Write-Step "Done. Start with: .\start.ps1   (diagnostics: .\doctor.ps1)"
