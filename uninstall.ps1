<#
.SYNOPSIS
  Removes the Xenarch service, its account and program files. Keeps data (vault, projects,
  database) unless -RemoveData is given and confirmed. Never touches Hyper-V VMs or GPU instances:
  stop/destroy rented instances in the UI first, they keep billing otherwise.
#>
param([switch]$RemoveData)
. "$PSScriptRoot\scripts\common.ps1"
if (-not (Test-IsAdmin)) {
    $a = @()
    if ($RemoveData) { $a += '-RemoveData' }
    exit (Invoke-ElevatedScript $PSCommandPath $a)
}
Write-Warn "Rented GPU instances are NOT stopped by uninstalling. Check the provider console."
Write-Warn "Deleting the $ServiceAccount account makes all vault secrets permanently unreadable (DPAPI), even if the data folder is kept. Make sure you can re-enter your keys."
if ((Read-Host "Remove the Xenarch service and program files? [y/N]") -notmatch '^(y|j)') { exit 1 }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like '*xenarch.cli*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
if (Get-LocalUser -Name $ServiceAccount -ErrorAction SilentlyContinue) {
    # Drop the account's user rights first, otherwise the policy keeps an orphaned SID.
    Initialize-LsaRights
    [Xenarch.LsaRights]::RemoveAll("$env:COMPUTERNAME\$ServiceAccount")
    Remove-LocalUser -Name $ServiceAccount
}
if (Test-Path $ServiceRoot) { Remove-Item -LiteralPath $ServiceRoot -Recurse -Force }
if (Test-Path $ServiceMarker) { Remove-Item -LiteralPath $ServiceMarker -Force }
if ($RemoveData) {
    Write-Warn "This permanently deletes $ServiceHome and $env:LOCALAPPDATA\Xenarch (vault, database, analysis projects). DPAPI secrets of the deleted account cannot be recovered."
    if ((Read-Host "Type DELETE to confirm") -ceq 'DELETE') {
        foreach ($p in @($ServiceHome, (Join-Path $env:LOCALAPPDATA 'Xenarch'))) {
            if (Test-Path $p) { Remove-Item -LiteralPath $p -Recurse -Force }
        }
    }
}
Write-Step "Uninstalled. The repository folder itself was left untouched."
