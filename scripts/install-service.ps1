<#
.SYNOPSIS
  Installs the trusted Xenarch service (management API + inference proxy + vault) under a
  dedicated, non-privileged local account. Must run elevated. Idempotent.

.DESCRIPTION
  * Creates local user 'xenarch-svc' (random password, held only by Task Scheduler/LSA; not an admin).
  * Copies the application to %ProgramFiles%\Xenarch (read-only for users, so agents cannot modify
    the service code) and creates its own Python environment there.
  * Creates %ProgramData%\Xenarch with an ACL granting only SYSTEM, Administrators and xenarch-svc.
    The interactive user gets read access to run\management.token and run\launcher.token only.
  * Registers a scheduled task that starts the service at boot as xenarch-svc.
  * -EnableHyperV adds xenarch-svc to 'Hyper-V Administrators' so the VM controller works.
  The vault (DPAPI) then decrypts secrets only in the xenarch-svc security context.
#>
param(
    [Parameter(Mandatory = $true)][string]$InteractiveUser,
    [switch]$EnableHyperV,
    [switch]$Update
)
. "$PSScriptRoot\common.ps1"
if (-not (Test-IsAdmin)) { throw "Run elevated (Administrator)." }
$logFile = Join-Path $env:ProgramData 'Xenarch-install.log'
Start-Transcript -Path $logFile -Force | Out-Null
trap {
    Write-Bad $_.Exception.Message
    Write-Host "Details: $logFile"
    Stop-Transcript | Out-Null
    Read-Host "Press Enter to close"
    exit 1
}

Write-Step "Service account"
$acct = Get-LocalUser -Name $ServiceAccount -ErrorAction SilentlyContinue
Add-Type -AssemblyName System.Web
$pw = [System.Web.Security.Membership]::GeneratePassword(40, 8)
$secure = ConvertTo-SecureString $pw -AsPlainText -Force
if (-not $acct) {
    New-LocalUser -Name $ServiceAccount -Password $secure -PasswordNeverExpires -UserMayNotChangePassword `
        -AccountNeverExpires -Description 'Xenarch trusted service (vault, proxy, management)' | Out-Null
}
else {
    Set-LocalUser -Name $ServiceAccount -Password $secure
}
# Not a member of Administrators.
if (Get-LocalGroupMember -Group 'Administrators' -Member $ServiceAccount -ErrorAction SilentlyContinue) {
    Remove-LocalGroupMember -Group 'Administrators' -Member $ServiceAccount
}
if ($EnableHyperV) {
    $hvGroup = (Get-LocalGroup -SID 'S-1-5-32-578').Name
    if (-not (Get-LocalGroupMember -Group $hvGroup -Member $ServiceAccount -ErrorAction SilentlyContinue)) {
        Add-LocalGroupMember -Group $hvGroup -Member $ServiceAccount
    }
}

Write-Step "Application files -> $ServiceRoot"
New-Item -ItemType Directory -Force -Path $ServiceRoot | Out-Null
& robocopy $RepoRoot $ServiceRoot /MIR /XD .git .venv node_modules __pycache__ .pytest_cache .mypy_cache .ruff_cache `
    'frontend\node_modules' /XF '*.bat' 'LIESMICH.txt' 'diag.txt' '*.crt' /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE)" }
$uv = Get-UvPath
if (-not $uv) { throw "uv not found on PATH for the elevated session" }
$env:UV_PYTHON_INSTALL_DIR = Join-Path $ServiceRoot 'python'
$env:UV_PROJECT_ENVIRONMENT = Join-Path $ServiceRoot '.venv'
Push-Location $ServiceRoot
try { & $uv sync --frozen --no-dev --python 3.12 --extra analysis; if ($LASTEXITCODE -ne 0) { throw "uv sync failed" } }
finally { Pop-Location }
& icacls $ServiceRoot /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' "Users:(OI)(CI)RX" | Out-Null

Write-Step "Data directory -> $ServiceHome"
foreach ($d in @('', 'data', 'vault', 'run', 'projects', 'logs', 'vms', 'images')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $ServiceHome $d) | Out-Null
}
& icacls $ServiceHome /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' "${ServiceAccount}:(OI)(CI)M" | Out-Null
& icacls (Join-Path $ServiceHome 'run') /grant "${InteractiveUser}:(RX)" | Out-Null
& icacls $ServiceHome /grant "${InteractiveUser}:(RX)" | Out-Null  # traverse + read marker only; subdirs keep own ACL
foreach ($d in @('data', 'vault', 'projects', 'logs', 'vms', 'images')) {
    & icacls (Join-Path $ServiceHome $d) /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' "${ServiceAccount}:(OI)(CI)M" | Out-Null
}

Write-Step "Scheduled task '$TaskName'"
$entry = Join-Path $ServiceRoot 'scripts\service-entry.cmd'
$action = New-ScheduledTaskAction -Execute "`"$entry`"" -WorkingDirectory $ServiceRoot
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -User "$env:COMPUTERNAME\$ServiceAccount" -Password $pw -RunLevel Limited -Force | Out-Null
$pw = $null
Start-ScheduledTask -TaskName $TaskName

# Grant the interactive user read on the two token files once the service has created them.
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline -and -not (Test-Path (Join-Path $ServiceHome 'run\management.token'))) { Start-Sleep 2 }
foreach ($f in @('management.token', 'launcher.token')) {
    $p = Join-Path $ServiceHome "run\$f"
    if (Test-Path $p) { & icacls $p /grant "${InteractiveUser}:(R)" | Out-Null }
    else { Write-Warn "$f not created yet; re-run this script after the service has started." }
}
@{ installed_at = (Get-Date).ToString('o'); account = $ServiceAccount; root = $ServiceRoot; hyperv = [bool]$EnableHyperV } |
    ConvertTo-Json | Set-Content -LiteralPath $ServiceMarker -Encoding UTF8
& icacls $ServiceMarker /grant "${InteractiveUser}:(R)" | Out-Null
Write-Step "Service installed. Note: the account still has a normal logon right; restrict 'Deny log on locally' via secpol.msc if desired."
Stop-Transcript | Out-Null
exit 0
