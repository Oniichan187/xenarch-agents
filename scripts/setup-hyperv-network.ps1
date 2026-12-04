<#
.SYNOPSIS
  Creates the two Xenarch Hyper-V networks (Administrator). Idempotent.

  Xenarch-Agent (Internal): host gets 172.30.86.1/24. Windows Firewall allows inbound from
                            172.30.86.0/24 only to TCP 8767 (guest inference proxy) on that
                            interface; everything else from that subnet is blocked. No NAT is
                            created, so agent VMs have no LAN/internet access.
  Xenarch-Lab   (Private):  no host adapter at all; runtime labs are fully offline.

  For provisioning a golden image with internet access, use a separate, temporary switch and
  remove it afterwards (see docs/ISOLATION.md). Never attach lab VMs to it.
#>
param([string]$HostIp = '172.30.86.1', [int]$Prefix = 24, [int]$GuestProxyPort = 8767)
. "$PSScriptRoot\common.ps1"
if (-not (Test-IsAdmin)) { throw "Run elevated (Administrator)." }

if (-not (Get-VMSwitch -Name 'Xenarch-Agent' -ErrorAction SilentlyContinue)) { New-VMSwitch -Name 'Xenarch-Agent' -SwitchType Internal | Out-Null }
if (-not (Get-VMSwitch -Name 'Xenarch-Lab' -ErrorAction SilentlyContinue)) { New-VMSwitch -Name 'Xenarch-Lab' -SwitchType Private | Out-Null }

$alias = 'vEthernet (Xenarch-Agent)'
$ifIndex = (Get-NetAdapter -Name $alias).ifIndex
if (-not (Get-NetIPAddress -InterfaceIndex $ifIndex -IPAddress $HostIp -ErrorAction SilentlyContinue)) {
    New-NetIPAddress -InterfaceIndex $ifIndex -IPAddress $HostIp -PrefixLength $Prefix | Out-Null
}
$subnet = ($HostIp -replace '\.\d+$', '.0') + "/$Prefix"
Get-NetFirewallRule -Group 'Xenarch' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'Xenarch guest proxy (agent VMs)' -Group 'Xenarch' -Direction Inbound -Action Allow `
    -Protocol TCP -LocalPort $GuestProxyPort -LocalAddress $HostIp -RemoteAddress $subnet -InterfaceAlias $alias | Out-Null
# Block rules win over allow rules in Windows Firewall, so the block excludes the proxy port explicitly.
# Build the two ranges separately: in PowerShell ',' binds tighter than '+'.
$lowRange = "1-$($GuestProxyPort - 1)"
$highRange = "$($GuestProxyPort + 1)-65535"
$blockedPorts = @($lowRange, $highRange)
New-NetFirewallRule -DisplayName 'Xenarch block agent subnet TCP' -Group 'Xenarch' -Direction Inbound -Action Block `
    -Protocol TCP -LocalPort $blockedPorts -RemoteAddress $subnet -InterfaceAlias $alias | Out-Null
New-NetFirewallRule -DisplayName 'Xenarch block agent subnet UDP' -Group 'Xenarch' -Direction Inbound -Action Block `
    -Protocol UDP -RemoteAddress $subnet -InterfaceAlias $alias | Out-Null
Write-Step "Networks ready. Set for the service: XENARCH_GUEST_PROXY_HOST=$HostIp (and XENARCH_GUEST_SSH_TARGET / XENARCH_GUEST_KNOWN_HOSTS)."
