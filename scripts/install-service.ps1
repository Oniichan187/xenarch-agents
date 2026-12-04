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
  * Grants the account "Log on as a batch job" and denies interactive, RDP and network logon.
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

$SidSystem = '*S-1-5-18'; $SidAdmins = '*S-1-5-32-544'; $SidUsers = '*S-1-5-32-545'
function Set-Acl2([string]$Path, [string[]]$IcaclsArgs) {
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'  # native stderr must not abort before we report
    try { $out = & icacls $Path @IcaclsArgs 2>&1 } finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on ${Path}: $out" }
}

Write-Step "Service account"
$acct = Get-LocalUser -Name $ServiceAccount -ErrorAction SilentlyContinue
$existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
# NEVER reset the password of an existing account while its task exists: DPAPI derives the vault's master
# key from the account password, and an administrative *reset* makes every stored secret unreadable.
# The task keeps the existing password; it only has to be registered once.
$pw = $null
if (-not $acct -or -not $existingTask) {
    Add-Type -AssemblyName System.Web
    $pw = [System.Web.Security.Membership]::GeneratePassword(40, 8)
    $secure = ConvertTo-SecureString $pw -AsPlainText -Force
    if (-not $acct) {
        New-LocalUser -Name $ServiceAccount -Password $secure -PasswordNeverExpires -UserMayNotChangePassword `
            -AccountNeverExpires -Description 'Xenarch service (vault, proxy, mgmt)' | Out-Null
    }
    else {
        # Account without task (e.g. an earlier install was interrupted): a new password is unavoidable.
        $vaultDir = Join-Path $ServiceHome 'vault'
        if ((Test-Path $vaultDir) -and (Get-ChildItem -LiteralPath $vaultDir -Filter '*.dpapi' -ErrorAction SilentlyContinue)) {
            Write-Warn "Resetting the $ServiceAccount password: secrets already in the vault become unreadable and must be stored again."
        }
        Set-LocalUser -Name $ServiceAccount -Password $secure
    }
}
# Not a member of Administrators.
# Group names are localized (e.g. "Administratoren"), so always address groups by well-known SID.
$adminGroup = (Get-LocalGroup -SID 'S-1-5-32-544').Name
if (Get-LocalGroupMember -Group $adminGroup -Member $ServiceAccount -ErrorAction SilentlyContinue) {
    Remove-LocalGroupMember -Group $adminGroup -Member $ServiceAccount
}
# A task that runs "whether the user is logged on or not" needs "Log on as a batch job"; without it the
# task silently never starts (LastTaskResult 0x41303). The account never needs an interactive session.
Initialize-LsaRights
$qualified = "$env:COMPUTERNAME\$ServiceAccount"
[Xenarch.LsaRights]::Grant($qualified, 'SeBatchLogonRight')
foreach ($r in @('SeDenyInteractiveLogonRight', 'SeDenyRemoteInteractiveLogonRight', 'SeDenyNetworkLogonRight')) {
    [Xenarch.LsaRights]::Grant($qualified, $r)
}
if ($EnableHyperV) {
    $hvGroup = (Get-LocalGroup -SID 'S-1-5-32-578').Name
    if (-not (Get-LocalGroupMember -Group $hvGroup -Member $ServiceAccount -ErrorAction SilentlyContinue)) {
        Add-LocalGroupMember -Group $hvGroup -Member $ServiceAccount
    }
}

if ($InteractiveUser -notmatch '^[\w.\- ]+\\[\w.\- ]+$') { throw "Unexpected account name format: $InteractiveUser" }

# A running service locks files in .venv; stop it before copying.
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Write-Step "Stopping running service"
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $prefix = $ServiceRoot.TrimEnd('\') + '\'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 2
}

Write-Step "Application files -> $ServiceRoot"
New-Item -ItemType Directory -Force -Path $ServiceRoot | Out-Null
# /XD also protects the service's own .venv and python dirs from /MIR purging on updates.
& robocopy $RepoRoot $ServiceRoot /MIR /XD .git .venv python node_modules __pycache__ .pytest_cache .mypy_cache .ruff_cache `
    /XF '*.bat' 'LIESMICH.txt' 'diag.txt' '*.crt' /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE)" }
# Non-secret service settings. Only the token file owner (xenarch-svc) can grant the interactive user
# read access, so the service applies XENARCH_TOKEN_READERS itself at start.
@('@echo off', "set `"XENARCH_TOKEN_READERS=$InteractiveUser`"") |
    Set-Content -LiteralPath (Join-Path $ServiceRoot 'scripts\service-env.cmd') -Encoding ASCII
$uv = Get-UvPath
if (-not $uv) { throw "uv not found on PATH for the elevated session" }
$env:UV_PYTHON_INSTALL_DIR = Join-Path $ServiceRoot 'python'
$env:UV_PROJECT_ENVIRONMENT = Join-Path $ServiceRoot '.venv'
# The service account cannot read the installing user's profile: never base the venv on a user-profile
# Python, and copy packages instead of hard-linking them from the user's uv cache (hard links keep the
# cache file's ACL).
$env:UV_PYTHON_PREFERENCE = 'only-managed'
$env:UV_LINK_MODE = 'copy'
Push-Location $ServiceRoot
try { & $uv sync --frozen --no-dev --python 3.12 --extra analysis; if ($LASTEXITCODE -ne 0) { throw "uv sync failed" } }
finally { Pop-Location }
Set-Acl2 $ServiceRoot @('/inheritance:r', '/grant:r', "${SidSystem}:(OI)(CI)F", "${SidAdmins}:(OI)(CI)F", "${SidUsers}:(OI)(CI)RX")

Write-Step "Data directory -> $ServiceHome"
foreach ($d in @('', 'data', 'vault', 'run', 'projects', 'logs', 'vms', 'images')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $ServiceHome $d) | Out-Null
}
Set-Acl2 $ServiceHome @('/inheritance:r', '/grant:r', "${SidSystem}:(OI)(CI)F", "${SidAdmins}:(OI)(CI)F", "${ServiceAccount}:(OI)(CI)M")
Set-Acl2 (Join-Path $ServiceHome 'run') @('/grant', "${InteractiveUser}:(RX)")
Set-Acl2 $ServiceHome @('/grant', "${InteractiveUser}:(RX)")  # traverse + read marker only; subdirs keep own ACL
foreach ($d in @('data', 'vault', 'projects', 'logs', 'vms', 'images')) {
    Set-Acl2 (Join-Path $ServiceHome $d) @('/inheritance:r', '/grant:r', "${SidSystem}:(OI)(CI)F", "${SidAdmins}:(OI)(CI)F", "${ServiceAccount}:(OI)(CI)M")
}

Write-Step "Scheduled task '$TaskName'"
$entry = Join-Path $ServiceRoot 'scripts\service-entry.cmd'
if ($pw) {
    $action = New-ScheduledTaskAction -Execute "`"$entry`"" -WorkingDirectory $ServiceRoot
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -User "$env:COMPUTERNAME\$ServiceAccount" -Password $pw -RunLevel Limited -Force | Out-Null
    $pw = $null
}
else {
    Write-Host "Existing task kept (account password unchanged, vault stays readable)."
}
Start-ScheduledTask -TaskName $TaskName

# Wait until the management API listens (the service creates the tokens and their ACL before that).
function Test-ServiceListening { [bool](Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue) }
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $deadline -and -not (Test-ServiceListening)) { Start-Sleep 2 }
if (-not (Test-ServiceListening)) {
    $svcLog = Join-Path $ServiceHome 'logs\service.log'
    Write-Warn "The service did not start within 90 s. Last lines of ${svcLog}:"
    if (Test-Path $svcLog) { Get-Content $svcLog -Tail 25 } else { Write-Host '(no service log yet)' }
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Host ("Task state: {0}; last run: {1}; last result: 0x{2:X}" -f (Get-ScheduledTask -TaskName $TaskName).State, $info.LastRunTime, $info.LastTaskResult)
    try {
        Get-WinEvent -LogName 'Microsoft-Windows-TaskScheduler/Operational' -MaxEvents 300 -ErrorAction Stop |
            Where-Object { $_.Message -like "*$TaskName*" } | Select-Object -First 8 |
            ForEach-Object { Write-Host ("  [{0}] {1}: {2}" -f $_.TimeCreated, $_.Id, ($_.Message -replace '\s+', ' ')) }
    } catch { Write-Host '  (Task Scheduler history is disabled; enable it in taskschd.msc for details)' }
    throw "The service did not start. See the lines above."
}
@{ installed_at = (Get-Date).ToString('o'); account = $ServiceAccount; root = $ServiceRoot; hyperv = [bool]$EnableHyperV } |
    ConvertTo-Json | Set-Content -LiteralPath $ServiceMarker -Encoding UTF8
Set-Acl2 $ServiceMarker @('/grant', "${InteractiveUser}:(R)")
Write-Step "Service installed and running as $ServiceAccount (batch logon only; interactive, RDP and network logon denied)."
Stop-Transcript | Out-Null
exit 0
