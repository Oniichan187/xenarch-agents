<#
.SYNOPSIS
  Builds the Xenarch Linux golden image (Ubuntu Server 24.04 LTS) unattended and registers the agent VM
  settings for the service. Run from a normal PowerShell; it asks for elevation itself.

.DESCRIPTION
  1. (as you)   Creates a dedicated SSH key %USERPROFILE%\.ssh\xenarch_guest for agent panes.
  2. (elevated) Verifies the Ubuntu ISO against the official SHA256SUMS, creates a temporary Gen 2 VM on
                the "Default Switch" (NAT, provisioning only) and installs Ubuntu via autoinstall.
                Ubuntu asks once on the VM console: "Continue with autoinstall? (yes|no)" -> type yes.
  3. First boot runs guest/linux/provision.sh (Qwen Code, jadx, apktool, radare2, yara, capa, floss),
     installs the public key for user 'xenarch', disables cloud-init, sets the static agent IP and
     powers off. No password is set for any account; console login is impossible by design.
  4. The guest SSH host key is pinned into %ProgramData%\Xenarch\run\guest_known_hosts, the disk is moved
     to %ProgramData%\Xenarch\images\ (read-only) and the temporary VM is removed.
  5. Writes %ProgramData%\Xenarch\guest-env.cmd (non-secret: proxy host, SSH target, known_hosts) and
     restarts the service so guest-runtime agents work.
  Then: Sandbox Manager -> Create VM (zone "agent", Linux guest checked) -> Start.

  Needs ~6 GB for the ISO plus ~10 GB for the image. Takes 30-60 minutes.
#>
param(
    [string]$IsoPath,
    [string]$GuestIp = '172.30.86.10',
    [string]$HostIp = '172.30.86.1',
    [string]$ImageName = 'ubuntu-24.04-xenarch.vhdx',
    [int]$DiskGB = 40,
    [int]$TimeoutMinutes = 120,
    [int]$MemoryMB = 2048,
    [ValidateSet('auto', 'provision', 'pin')][string]$Stage = 'auto',
    [string]$PublicKeyPath
)
. "$PSScriptRoot\common.ps1"

if (-not (Test-IsAdmin)) {
    # Step 1 runs as the interactive user so the key belongs to them (ssh.exe rejects foreign-owned keys).
    $key = Join-Path $env:USERPROFILE '.ssh\xenarch_guest'
    if (-not (Test-Path "$key.pub")) {
        New-Item -ItemType Directory -Force -Path (Split-Path $key) | Out-Null
        Write-Step "Creating SSH key $key (used only for agent VMs)"
        # Empty passphrase: panes start unattended. The key opens only the isolated agent VM.
        & ssh-keygen.exe -q -t ed25519 -N '""' -C 'xenarch-agent-panes' -f $key
        if ($LASTEXITCODE -ne 0) { throw "ssh-keygen failed" }
    }
    if (-not $IsoPath) {
        $IsoPath = Get-ChildItem (Join-Path $env:USERPROFILE 'Downloads') -Filter 'ubuntu-24.04*-live-server-amd64.iso' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    $a = @('-PublicKeyPath', "$key.pub", '-GuestIp', $GuestIp, '-HostIp', $HostIp, '-ImageName', $ImageName,
           '-DiskGB', "$DiskGB", '-TimeoutMinutes', "$TimeoutMinutes", '-MemoryMB', "$MemoryMB", '-Stage', $Stage)
    if ($IsoPath) { $a += @('-IsoPath', $IsoPath) }
    exit (Invoke-ElevatedScript $PSCommandPath $a)
}

$logFile = Join-Path $env:ProgramData 'Xenarch-golden-image.log'
Start-Transcript -Path $logFile -Force | Out-Null
$vmName = 'xenarch-build-golden'
trap {
    Write-Bad $_.Exception.Message
    Write-Host "Details: $logFile. The build VM '$vmName' is kept for inspection; re-running the script replaces it."
    Stop-Transcript | Out-Null
    Read-Host "Press Enter to close"
    exit 1
}
Import-Module Hyper-V
if (-not $PublicKeyPath -or -not (Test-Path $PublicKeyPath)) { throw "Public key missing; start the script without elevation." }
$pub = (Get-Content -LiteralPath $PublicKeyPath -Raw).Trim()
if ($pub -notmatch '^ssh-ed25519 [A-Za-z0-9+/=]+( .*)?$') { throw "Unexpected public key format in $PublicKeyPath" }
foreach ($ip in @($GuestIp, $HostIp)) { if ($ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw "Invalid IP: $ip" } }

$imagesDir = Join-Path $ServiceHome 'images'
$buildDir = Join-Path $ServiceHome 'build'
$cacheDir = Join-Path $ServiceHome 'cache'
foreach ($d in @($imagesDir, $buildDir, $cacheDir)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
$target = Join-Path $imagesDir $ImageName
if (Test-Path $target) { throw "$target already exists. Delete it (and VMs based on it) first to rebuild." }

# ---- Networks ------------------------------------------------------------------------------------------
if (-not (Get-VMSwitch -Name 'Default Switch' -ErrorAction SilentlyContinue)) {
    throw "Hyper-V 'Default Switch' (NAT) not found. It is needed only during provisioning for internet access."
}
# Always (idempotent): an earlier run may have created the switches but failed before the firewall rules.
Write-Step "Xenarch networks and firewall rules"
& (Join-Path $PSScriptRoot 'setup-hyperv-network.ps1') -HostIp $HostIp

# ---- ISO -----------------------------------------------------------------------------------------------
Write-Step "Ubuntu ISO"
$sumsUrl = 'https://releases.ubuntu.com/24.04/SHA256SUMS'
$prevProgress = $ProgressPreference; $ProgressPreference = 'SilentlyContinue'
$sums = (Invoke-WebRequest -UseBasicParsing -Uri $sumsUrl).Content
# Windows PowerShell returns byte[] when the server sends no charset.
if ($sums -is [byte[]]) { $sums = [Text.Encoding]::ASCII.GetString($sums) }
$ProgressPreference = $prevProgress
# The file lists several point releases; the newest comes last.
$line = ($sums -split "`n") | Where-Object { $_ -match 'live-server-amd64\.iso\s*$' } | Select-Object -Last 1
if (-not $line -or $line -notmatch '^([0-9a-f]{64}) \*?(ubuntu-24\.04[.\d]*-live-server-amd64\.iso)') { throw "No live-server-amd64 entry in $sumsUrl" }
$expected = $Matches[1]; $isoFile = $Matches[2]
if (-not $IsoPath) {
    $IsoPath = Join-Path $cacheDir $isoFile
    if (-not (Test-Path $IsoPath)) {
        Write-Host "Downloading $isoFile (~3 GB) from releases.ubuntu.com ..."
        & curl.exe -fL --retry 3 -o $IsoPath "https://releases.ubuntu.com/24.04/$isoFile"
        if ($LASTEXITCODE -ne 0) { throw "ISO download failed" }
    }
}
$IsoPath = (Resolve-Path $IsoPath).Path
Write-Host "Verifying SHA-256 of $IsoPath ..."
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $IsoPath).Hash.ToLower()
$known = @{}
foreach ($l in ($sums -split "`n")) { if ($l -match '^([0-9a-f]{64}) \*?(\S+)') { $known[$Matches[2]] = $Matches[1] } }
$name = Split-Path $IsoPath -Leaf
if (-not $known.ContainsKey($name) -or $known[$name] -ne $actual) {
    throw "ISO checksum does not match the official SHA256SUMS for $name (current release: $isoFile, $expected). Download the current ISO again."
}
Write-Host "Checksum OK ($name)."

# ---- Autoinstall seed (FAT volume labelled CIDATA, NoCloud) -------------------------------------------
Write-Step "Autoinstall seed"
function ConvertTo-B64([string]$s) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($s -replace "`r`n", "`n"))) }
$provision = Get-Content -LiteralPath (Join-Path $RepoRoot 'guest\linux\provision.sh') -Raw
$firstboot = @"
#!/usr/bin/env bash
# Xenarch first-boot provisioning (runs once from cloud-init runcmd).
set -uo pipefail
exec > >(tee -a /var/log/xenarch-provision.log) 2>&1
echo "=== Xenarch provisioning started `$(date -Is) ==="
if ! bash /opt/xenarch/provision.sh; then
  echo "!!! XENARCH PROVISIONING FAILED - see /var/log/xenarch-provision.log. The VM stays on for inspection."
  exit 1
fi
install -m 600 -o xenarch -g xenarch /opt/xenarch/authorized_keys /home/xenarch/.ssh/authorized_keys
# Clones must not re-run cloud-init (new host keys, network reconfiguration).
touch /etc/cloud/cloud-init.disabled
rm -f /etc/netplan/*.yaml
cat > /etc/netplan/60-xenarch.yaml <<'NET'
network:
  version: 2
  ethernets:
    agent:
      match: {driver: hv_netvsc}
      addresses: [$GuestIp/24]
      dhcp4: false
      dhcp6: false
NET
chmod 600 /etc/netplan/60-xenarch.yaml
apt-get clean
echo "=== Xenarch provisioning finished `$(date -Is) - powering off in 90 s ==="
sleep 90
systemctl poweroff
"@
$userData = @"
#cloud-config
autoinstall:
  version: 1
  locale: en_US.UTF-8
  keyboard: {layout: de}
  timezone: Europe/Berlin
  storage:
    layout:
      name: direct
      match: {size: largest}
  ssh:
    install-server: true
    allow-pw: false
  packages: [linux-cloud-tools-virtual, linux-tools-virtual]
  updates: security
  shutdown: poweroff
  user-data:
    hostname: xenarch-guest
    users: []
    disable_root: true
    ssh_pwauth: false
    write_files:
      - path: /opt/xenarch/provision.sh
        permissions: '0700'
        encoding: b64
        content: $(ConvertTo-B64 $provision)
      - path: /opt/xenarch/firstboot.sh
        permissions: '0700'
        encoding: b64
        content: $(ConvertTo-B64 $firstboot)
      - path: /opt/xenarch/authorized_keys
        permissions: '0600'
        content: '$pub'
    runcmd:
      - [bash, /opt/xenarch/firstboot.sh]
"@

$seed = Join-Path $buildDir 'seed.vhdx'
$disk = Join-Path $buildDir 'golden.vhdx'
# Resume: build stages are recorded in state.txt (installed -> provisioned). -Stage overrides the detection.
$stateFile = Join-Path $buildDir 'state.txt'
$existing = Get-VM -Name $vmName -ErrorAction SilentlyContinue
$state = if ($existing -and $existing.State -eq 'Off' -and (Test-Path $stateFile)) { (Get-Content -LiteralPath $stateFile -Raw).Trim() } else { '' }
if (-not $state -and $existing -and $existing.State -eq 'Off' -and (Test-Path $disk) -and (Get-VHD -Path $disk).FileSize -gt 3GB) { $state = 'installed' }
if ($Stage -ne 'auto') {
    if (-not $existing) { throw "-Stage $Stage needs the build VM '$vmName' from an earlier run." }
    if ($existing.State -ne 'Off') { Stop-VM -Name $vmName -Force }
    $state = @{ provision = 'installed'; pin = 'provisioned' }[$Stage]
}
if ($state) { Write-Step "Resuming build of $vmName (stage done: $state)" }
function Wait-VMOff([int]$minutes, [scriptblock]$whileRunning) {
    $deadline = (Get-Date).AddMinutes($minutes)
    while ((Get-Date) -lt $deadline) {
        if ((Get-VM -Name $vmName).State -eq 'Off') { return $true }
        if ($whileRunning) { & $whileRunning }
        Start-Sleep 20
    }
    return $false
}
if (-not $state) {
# Remove leftovers of an earlier, failed run.
if (Get-VM -Name $vmName -ErrorAction SilentlyContinue) {
    Stop-VM -Name $vmName -TurnOff -Force -ErrorAction SilentlyContinue
    Remove-VM -Name $vmName -Force
}
Get-ChildItem -LiteralPath $buildDir -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
New-VHD -Path $seed -SizeBytes 128MB -Dynamic | Out-Null
$mounted = Mount-VHD -Path $seed -PassThru
try {
    $dn = ($mounted | Get-Disk).Number
    Initialize-Disk -Number $dn -PartitionStyle MBR
    $part = New-Partition -DiskNumber $dn -UseMaximumSize -AssignDriveLetter
    Format-Volume -Partition $part -FileSystem FAT32 -NewFileSystemLabel 'CIDATA' -Confirm:$false | Out-Null
    $root = "$($part.DriveLetter):\"
    [IO.File]::WriteAllText((Join-Path $root 'user-data'), ($userData -replace "`r`n", "`n"), (New-Object Text.UTF8Encoding($false)))
    [IO.File]::WriteAllText((Join-Path $root 'meta-data'), "instance-id: xenarch-golden`n", (New-Object Text.UTF8Encoding($false)))
}
finally { Dismount-VHD -Path $seed }

# ---- Install -------------------------------------------------------------------------------------------
Write-Step "Installing Ubuntu into $vmName"
New-VHD -Path $disk -SizeBytes ([int64]$DiskGB * 1GB) -Dynamic | Out-Null
$startBytes = [int64]$MemoryMB * 1MB
New-VM -Name $vmName -Generation 2 -MemoryStartupBytes $startBytes -VHDPath $disk -Path $buildDir -SwitchName 'Default Switch' | Out-Null
Set-VMProcessor -VMName $vmName -Count 4
# Dynamic memory: starts with what the host can spare, grows while provisioning (npm, pip) needs more.
Set-VMMemory -VMName $vmName -DynamicMemoryEnabled $true -MinimumBytes 1GB -StartupBytes $startBytes `
    -MaximumBytes ([Math]::Max($startBytes, 4GB))
Set-VM -Name $vmName -AutomaticCheckpointsEnabled $false -CheckpointType Disabled
Set-VMFirmware -VMName $vmName -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority
Add-VMHardDiskDrive -VMName $vmName -Path $seed
$dvd = Add-VMDvdDrive -VMName $vmName -Path $IsoPath -Passthru
Set-VMFirmware -VMName $vmName -FirstBootDevice $dvd
Start-VM -Name $vmName

Start-Process vmconnect.exe -ArgumentList 'localhost', $vmName
Write-Host ""
Write-Host "A console window for '$vmName' opened. When Ubuntu asks" -ForegroundColor Yellow
Write-Host "    Continue with autoinstall? (yes|no)" -ForegroundColor Yellow
Write-Host "type  yes  and press Enter. Everything else runs unattended; the VM powers off when the install is done." -ForegroundColor Yellow
if (-not (Wait-VMOff $TimeoutMinutes $null)) { throw "Installation did not finish within $TimeoutMinutes minutes. Check the console window." }
if ((Get-VHD -Path $disk).FileSize -lt 3GB) {
    throw "The VM powered off but Ubuntu was not installed (disk almost empty). Was 'yes' typed at the autoinstall prompt? Re-run the script."
}
Set-Content -LiteralPath $stateFile -Value 'installed'
$state = 'installed'
}

# ---- First boot: provisioning --------------------------------------------------------------------------
if ($state -eq 'installed') {
Write-Step "First boot: provisioning tools (Qwen Code, jadx, apktool, radare2, yara, capa, floss)"
# The installer may already have ejected the ISO; then the drive object is stale. Boot order decides anyway.
foreach ($d in @(Get-VMDvdDrive -VMName $vmName)) {
    try { Remove-VMDvdDrive -VMName $vmName -ControllerNumber $d.ControllerNumber -ControllerLocation $d.ControllerLocation -ErrorAction Stop }
    catch { Write-Host "DVD drive already detached ($($_.Exception.Message.Split([Environment]::NewLine)[0]))" }
}
Get-VMHardDiskDrive -VMName $vmName | Where-Object { $_.Path -eq $seed } | Remove-VMHardDiskDrive
Set-VMFirmware -VMName $vmName -FirstBootDevice (Get-VMHardDiskDrive -VMName $vmName | Where-Object { $_.Path -eq $disk } | Select-Object -First 1)
Connect-VMNetworkAdapter -VMName $vmName -SwitchName 'Default Switch'
Start-VM -Name $vmName
if (-not (Wait-VMOff $TimeoutMinutes $null)) {
    throw "Provisioning did not finish within $TimeoutMinutes minutes. The console window shows the error (log: /var/log/xenarch-provision.log)."
}
Set-Content -LiteralPath $stateFile -Value 'provisioned'
$state = 'provisioned'
}

# ---- Pin the guest host key over the agent network ----------------------------------------------------
# Boots the provisioned image on Xenarch-Agent (no internet), which also proves the static IP works.
# ssh-keyscan of Windows OpenSSH 9.5 cannot negotiate with Ubuntu 24.04 (sntrup761 KEX), so a no-auth ssh
# login attempt records the key in a temporary known_hosts file instead. Trust on first use on a
# host-only network that only this VM is attached to.
Write-Step "Reading the guest SSH host key at $GuestIp (agent network)"
Connect-VMNetworkAdapter -VMName $vmName -SwitchName 'Xenarch-Agent'
Start-VM -Name $vmName
$probeFile = Join-Path $buildDir 'probe_known_hosts'
$hostKey = $null
$deadline = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $deadline -and -not $hostKey) {
    Start-Sleep 10
    Remove-Item -LiteralPath $probeFile -ErrorAction SilentlyContinue
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & ssh.exe -F NUL -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new `
        -o "UserKnownHostsFile=$probeFile" -o GlobalKnownHostsFile=NUL -o HostKeyAlgorithms=ssh-ed25519 `
        -o KexAlgorithms=curve25519-sha256 -o PreferredAuthentications=none -o IdentitiesOnly=yes `
        "xenarch-keyprobe@$GuestIp" exit 2>&1 | Out-Null
    $ErrorActionPreference = $prev
    if (Test-Path $probeFile) {
        $line = Get-Content -LiteralPath $probeFile | Where-Object { $_ -match '^\S+ ssh-ed25519 \S+' } | Select-Object -First 1
        if ($line) { $hostKey = ($line -split ' ')[1..2] -join ' ' }
    }
}
Stop-VM -Name $vmName -Force
if (-not $hostKey) {
    throw "The provisioned VM did not answer SSH at $GuestIp within 10 minutes. Provisioning may have failed (see the console / /var/log/xenarch-provision.log); re-run with -Stage provision only if it never completed."
}
$script:hostKey = $hostKey

# ---- Finalize ------------------------------------------------------------------------------------------
Write-Step "Finalizing golden image"
Remove-VM -Name $vmName -Force
Move-Item -LiteralPath $disk -Destination $target
Set-ItemProperty -LiteralPath $target -Name IsReadOnly -Value $true
Remove-Item -LiteralPath $buildDir -Recurse -Force

$runDir = Join-Path $ServiceHome 'run'
$knownHosts = Join-Path $runDir 'guest_known_hosts'
Set-Content -LiteralPath $knownHosts -Value "$GuestIp $($script:hostKey)" -Encoding ASCII
@('@echo off', 'rem Written by build-golden-image.ps1. Non-secret guest settings.',
  "set `"XENARCH_GUEST_PROXY_HOST=$HostIp`"",
  "set `"XENARCH_GUEST_SSH_TARGET=xenarch@$GuestIp`"",
  "set `"XENARCH_GUEST_KNOWN_HOSTS=$knownHosts`"") |
    Set-Content -LiteralPath (Join-Path $ServiceHome 'guest-env.cmd') -Encoding ASCII
$installedEntry = Join-Path $ServiceRoot 'scripts\service-entry.cmd'
if ((Test-Path $installedEntry) -and -not (Select-String -LiteralPath $installedEntry -Pattern 'guest-env.cmd' -Quiet)) {
    # Service installed before guest support: bring its entry point up to date (same file as install-service copies).
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'service-entry.cmd') -Destination $installedEntry -Force
}
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $prefix = $ServiceRoot.TrimEnd('\') + '\'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 2
    Start-ScheduledTask -TaskName $TaskName
}
Write-Step "Golden image ready: $target"
Write-Host "Next: Sandbox Manager -> Create VM (zone 'agent', golden image '$ImageName', Linux guest checked) -> Start."
Write-Host "The VM answers on $GuestIp; only one agent VM from this image may run at a time (fixed IP)."
Stop-Transcript | Out-Null
Read-Host "Press Enter to close"
exit 0
