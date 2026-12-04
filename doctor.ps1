<#
.SYNOPSIS
  Read-only diagnostics for Xenarch. Changes nothing. Prints no secrets.
#>
. "$PSScriptRoot\scripts\common.ps1"
$ErrorActionPreference = 'Continue'
$fail = 0
function Check([string]$name, [bool]$ok, [string]$detail = '', [switch]$Warn) {
    $tag = if ($ok) { '[ OK ]' } elseif ($Warn) { '[WARN]' } else { '[FAIL]' }
    $color = if ($ok) { 'Green' } elseif ($Warn) { 'Yellow' } else { 'Red' }
    Write-Host ("{0} {1,-34} {2}" -f $tag, $name, $detail) -ForegroundColor $color
    if (-not $ok -and -not $Warn) { $script:fail++ }
}

$w = Get-WindowsInfo
Check 'Windows build' ($w.Build -ge 19041) ("{0} {1} {2}.{3}" -f $w.Product, $w.Display, $w.Build, $w.UBR)
Check 'Windows support status' ($w.Build -ge 22000) 'Windows 10: mainstream support ended 2025-10-14 (ESU needed for security updates)' -Warn
Check 'Not elevated' (-not (Test-IsAdmin)) 'agents must not run as Administrator' -Warn
foreach ($t in @('uv', 'node', 'npm', 'git', 'qwen', 'wt', 'ssh')) {
    $c = Get-Command $t -ErrorAction SilentlyContinue
    Check "tool: $t" ([bool]$c) $(if ($c) { $c.Source } else { 'missing' })
}
if (Get-Command qwen -ErrorAction SilentlyContinue) { Check 'qwen version' $true ((& qwen --version) 2>$null) }
foreach ($t in @('gitleaks', 'osv-scanner')) {
    $c = Get-Command $t -ErrorAction SilentlyContinue
    Check "optional: $t" ([bool]$c) $(if ($c) { 'present' } else { 'not installed (needed for secret / dependency scanning)' }) -Warn
}
Check 'Python env' (Test-Path (Join-Path $RepoRoot '.venv\Scripts\python.exe')) 'run setup.ps1 if missing'
Check 'Web UI built' (Test-Path (Join-Path $RepoRoot 'frontend\dist\index.html')) 'run setup.ps1 if missing'

$svc = Test-ServiceInstalled
Check 'Isolated service installed' $svc $(if ($svc) { "$ServiceHome" } else { 'dev mode: vault not isolated (setup.ps1 -InstallService)' }) -Warn
if ($svc) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) { Check 'Service task' $true "$($task.State) as $($task.Principal.UserId)" }
    elseif (Test-IsAdmin) { Check 'Service task' $false 'missing (re-run setup.ps1 -InstallService)' }
    else { Check 'Service task' $false 'not visible without Administrator (tasks of other accounts are hidden); see port checks' -Warn }
    $tok = Join-Path $ServiceHome 'run\management.token'
    Check 'Service started once' (Test-Path -LiteralPath $tok) $(if (Test-Path -LiteralPath $tok) { 'management token present' } else { 'no management token yet: service never ran' })
    $vaultReadable = $true
    try { $null = Get-ChildItem -LiteralPath (Join-Path $ServiceHome 'vault') -ErrorAction Stop } catch { $vaultReadable = $false }
    Check 'Vault not readable by this user' (-not $vaultReadable) 'ACL isolation of the vault directory'
}
foreach ($p in @(8765, 8766)) {
    $l = Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue
    $addrs = @($l | ForEach-Object { $_.LocalAddress }) -join ','
    Check "port $p listening on loopback" ($l -and -not ($l | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') })) $(if ($l) { $addrs } else { 'not running' }) -Warn
}

$vmms = Get-Service vmms -ErrorAction SilentlyContinue
Check 'Hyper-V (vmms)' ($vmms -and $vmms.Status -eq 'Running') $(if ($vmms) { "$($vmms.Status)" } else { 'not installed' }) -Warn
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
if ($cpu.Manufacturer -match 'AMD' -and $w.Build -lt 22000) {
    Check 'Nested virtualization' $false 'AMD + Windows 10: not supported (Android emulator acceleration in guests unavailable)' -Warn
}
foreach ($sw in @('Xenarch-Agent', 'Xenarch-Lab')) {
    $s = Get-VMSwitch -Name $sw -ErrorAction SilentlyContinue
    Check "Hyper-V switch $sw" ([bool]$s) $(if ($s) { "$($s.SwitchType)" } else { 'not created (scripts\setup-hyperv-network.ps1)' }) -Warn
}
$legacy = Join-Path $RepoRoot 'Qwen-Agent.bat'
if (Test-Path $legacy) {
    $hasKey = Select-String -LiteralPath $legacy -Pattern 'OPENAI_API_KEY=.{8,}' -Quiet
    $detail = if ($hasKey) { 'plaintext key present: run ".venv\Scripts\python.exe -m xenarch.cli migrate-legacy Qwen-Agent.bat", then remove it and rotate the key' } else { 'no plaintext key' }
    Check 'Legacy Qwen-Agent.bat without key' (-not $hasKey) $detail -Warn
}
if ($fail -gt 0) { Write-Host "`n$fail check(s) failed." -ForegroundColor Red; exit 1 }
Write-Host "`nNo blocking problems found." -ForegroundColor Green
