"""Hyper-V VM controller with a fixed, allow-listed operation set.

Agents never reach this module: it is exposed only through the authenticated management API.
Every operation is a fixed PowerShell script; parameters are passed as JSON on stdin and
validated here (names, sizes, paths) — no string interpolation into commands.

Trust zones (see docs/ISOLATION.md):
* ``agent`` VMs: Qwen Code, REA, MCP servers, static parsers. NIC on the *Internal* switch
  ``Xenarch-Agent`` whose host side only exposes the guest inference proxy (firewall-restricted).
* ``lab`` VMs: disposable runtime labs for unknown binaries. NIC on the *Private* switch
  ``Xenarch-Lab`` (no host, no LAN, no internet). Files go in through a temporary Copy-VMFile
  channel only.
"""

from __future__ import annotations

import asyncio
import json
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VM_NAME_RE = re.compile(r"^xenarch-[a-z0-9][a-z0-9-]{0,39}$")
CHECKPOINT_RE = re.compile(r"^[\w .:-]{1,64}$")
AGENT_SWITCH = "Xenarch-Agent"
LAB_SWITCH = "Xenarch-Lab"

PROFILES: dict[str, dict[str, int]] = {
    "light": {"cpus": 2, "memory_mb": 2048, "max_memory_mb": 4096},
    "medium": {"cpus": 4, "memory_mb": 4096, "max_memory_mb": 8192},
    "large": {"cpus": 8, "memory_mb": 8192, "max_memory_mb": 16384},
}

_PS_PRELUDE = "$ErrorActionPreference='Stop'; $in = [Console]::In.ReadToEnd() | ConvertFrom-Json;"

SCRIPTS: dict[str, str] = {
    "status": """
$vms = @(Get-VM | Where-Object { $_.Name -like 'xenarch-*' } | ForEach-Object {
  $ips = @(Get-VMNetworkAdapter -VMName $_.Name | ForEach-Object { $_.IPAddresses }) | Where-Object { $_ -match '^\\d+\\.' }
  $sw = @(Get-VMNetworkAdapter -VMName $_.Name | ForEach-Object { $_.SwitchName })
  $gsi = (Get-VMIntegrationService -VMName $_.Name -Name 'Guest Service Interface' -ErrorAction SilentlyContinue).Enabled
  [pscustomobject]@{ name=$_.Name; state="$($_.State)"; cpu_usage=$_.CPUUsage; cpus=$_.ProcessorCount;
    memory_assigned_mb=[math]::Round($_.MemoryAssigned/1MB); uptime_s=[int]$_.Uptime.TotalSeconds;
    ips=@($ips); switches=@($sw); guest_service_interface=$gsi;
    checkpoints=@(Get-VMSnapshot -VMName $_.Name | ForEach-Object { $_.Name }) }
})
$switches = @(Get-VMSwitch | Where-Object { $_.Name -like 'Xenarch-*' } | ForEach-Object {
  [pscustomobject]@{ name=$_.Name; type="$($_.SwitchType)" } })
[pscustomobject]@{ vms=$vms; switches=$switches } | ConvertTo-Json -Depth 5 -Compress
""",
    "create": """
$parent = $in.base_vhdx; $dir = $in.vm_dir; $name = $in.name
if (-not (Test-Path -LiteralPath $parent)) { throw "base image not found" }
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$disk = Join-Path $dir ($name + '.vhdx')
New-VHD -ParentPath $parent -Path $disk -Differencing | Out-Null
$vm = New-VM -Name $name -Generation 2 -MemoryStartupBytes ([int64]$in.memory_mb*1MB) -VHDPath $disk -Path $dir -SwitchName $in.switch
Set-VMProcessor -VMName $name -Count $in.cpus
Set-VMMemory -VMName $name -DynamicMemoryEnabled $true -MinimumBytes 512MB -StartupBytes ([int64]$in.memory_mb*1MB) -MaximumBytes ([int64]$in.max_memory_mb*1MB)
Set-VM -Name $name -AutomaticCheckpointsEnabled $false -AutomaticStartAction Nothing -AutomaticStopAction ShutDown -CheckpointType Standard
if ($in.linux) { Set-VMFirmware -VMName $name -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority }
Disable-VMIntegrationService -VMName $name -Name 'Guest Service Interface' -ErrorAction SilentlyContinue
Set-VMNetworkAdapter -VMName $name -MacAddressSpoofing Off -DhcpGuard On -RouterGuard On
Get-VMDvdDrive -VMName $name -ErrorAction SilentlyContinue | Remove-VMDvdDrive
[pscustomobject]@{ ok=$true; disk=$disk } | ConvertTo-Json -Compress
""",
    "start": "Start-VM -Name $in.name; '{\"ok\":true}'",
    "stop": "Stop-VM -Name $in.name -Force:$([bool]$in.force); '{\"ok\":true}'",
    "checkpoint": "Checkpoint-VM -Name $in.name -SnapshotName $in.checkpoint; '{\"ok\":true}'",
    "restore": "Restore-VMSnapshot -VMName $in.name -Name $in.checkpoint -Confirm:$false; '{\"ok\":true}'",
    "remove": """
$vm = Get-VM -Name $in.name
if ($vm.State -ne 'Off') { Stop-VM -Name $in.name -TurnOff -Force }
$disks = @(Get-VMHardDiskDrive -VMName $in.name | ForEach-Object { $_.Path })
Get-VMSnapshot -VMName $in.name | Remove-VMSnapshot -Confirm:$false
Remove-VM -Name $in.name -Force
if ($in.delete_disks) { foreach ($d in $disks) { if ($d.StartsWith($in.vm_root)) { Remove-Item -LiteralPath $d -Force } } }
'{"ok":true}'
""",
    "copy_in": """
Enable-VMIntegrationService -VMName $in.name -Name 'Guest Service Interface'
try { Copy-VMFile -Name $in.name -SourcePath $in.source -DestinationPath $in.dest -FileSource Host -CreateFullPath -Force }
finally { Disable-VMIntegrationService -VMName $in.name -Name 'Guest Service Interface' }
'{"ok":true}'
""",
}


class HyperVError(RuntimeError):
    pass


def _powershell() -> str:
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe:
        raise HyperVError("PowerShell not available (Hyper-V control requires Windows)")
    return exe


def run_ps(op: str, params: dict[str, Any] | None = None, timeout: float = 300) -> Any:
    script = _PS_PRELUDE + SCRIPTS[op]
    r = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-Command", script],
                       input=json.dumps(params or {}), capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise HyperVError(msg[0][:400] if msg else f"{op} failed")
    out = r.stdout.strip()
    return json.loads(out) if out else {}


@dataclass
class VmRequest:
    name: str
    zone: str  # agent | lab
    profile: str
    base_vhdx: str
    linux: bool = True

    def validate(self, image_root: Path) -> None:
        if not VM_NAME_RE.match(self.name):
            raise HyperVError("VM name must match xenarch-<lowercase-alnum-dash>")
        if self.zone not in ("agent", "lab"):
            raise HyperVError("zone must be agent or lab")
        if self.profile not in PROFILES:
            raise HyperVError("unknown resource profile")
        base = Path(self.base_vhdx).resolve()
        if base.suffix.lower() != ".vhdx" or image_root.resolve() not in base.parents:
            raise HyperVError("base image must be a .vhdx inside the golden image directory")


class HyperVController:
    def __init__(self, vm_root: Path, image_root: Path):
        self.vm_root = vm_root
        self.image_root = image_root

    async def status(self) -> dict[str, Any]:
        return await asyncio.to_thread(run_ps, "status")

    async def create(self, req: VmRequest) -> dict[str, Any]:
        req.validate(self.image_root)
        prof = PROFILES[req.profile]
        params = {"name": req.name, "base_vhdx": str(Path(req.base_vhdx).resolve()),
                  "vm_dir": str(self.vm_root / req.name), "switch": AGENT_SWITCH if req.zone == "agent" else LAB_SWITCH,
                  "linux": req.linux, **prof}
        return await asyncio.to_thread(run_ps, "create", params, 600)

    async def op(self, op: str, name: str, **kw: Any) -> dict[str, Any]:
        if op not in ("start", "stop", "checkpoint", "restore", "remove"):
            raise HyperVError("operation not allowed")
        if not VM_NAME_RE.match(name):
            raise HyperVError("invalid VM name")
        if "checkpoint" in kw and not CHECKPOINT_RE.match(str(kw["checkpoint"])):
            raise HyperVError("invalid checkpoint name")
        params = {"name": name, "vm_root": str(self.vm_root), **kw}
        return await asyncio.to_thread(run_ps, op, params)

    async def copy_in(self, name: str, source: Path, dest: str) -> dict[str, Any]:
        if not VM_NAME_RE.match(name):
            raise HyperVError("invalid VM name")
        if not re.match(r"^/(?:[\w.\-]+/)*[\w.\-]+$|^[A-Za-z]:\\[\w.\-\\ ]+$", dest):
            raise HyperVError("invalid destination path")
        return await asyncio.to_thread(run_ps, "copy_in", {"name": name, "source": str(source), "dest": dest})


def _ps_json(cmd: str) -> Any:
    try:
        r = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-Command",
                            cmd + " | ConvertTo-Json -Depth 4 -Compress"],
                           capture_output=True, text=True, timeout=60)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except (subprocess.TimeoutExpired, ValueError, HyperVError):
        return None


def host_readiness() -> dict[str, Any]:
    """Collect facts needed to judge whether the host can provide VM isolation. Read-only."""
    info: dict[str, Any] = {"platform": platform.platform(), "checks": []}
    if platform.system() != "Windows":
        info["checks"].append({"name": "os", "ok": False, "detail": "Hyper-V control requires Windows"})
        return info
    cv = _ps_json("Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion' | "
                  "Select-Object ProductName,EditionID,DisplayVersion,CurrentBuild,UBR")
    cs = _ps_json("Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory,HypervisorPresent")
    cpu = _ps_json("Get-CimInstance Win32_Processor | Select-Object -First 1 Name,Manufacturer,"
                   "SecondLevelAddressTranslationExtensions,VirtualizationFirmwareEnabled")
    hv = _ps_json("(Get-Service vmms -ErrorAction SilentlyContinue) | Select-Object Status")
    disk = _ps_json("Get-PSDrive C | Select-Object Free")
    grp = _ps_json("[bool](([Security.Principal.WindowsIdentity]::GetCurrent()).Groups | "
                   "Where-Object { $_.Value -eq 'S-1-5-32-578' })")
    info.update({"os": cv, "computer": cs, "cpu": cpu, "vmms": hv, "disk_c": disk})
    checks = info["checks"]
    build = int((cv or {}).get("CurrentBuild") or 0)
    is_win10 = 10240 <= build < 22000
    checks.append({"name": "windows_build", "ok": build >= 19045, "detail": f"build {build}"})
    if is_win10:
        checks.append({"name": "support_status", "ok": False, "severity": "warning",
                       "detail": "Windows 10 mainstream support ended 2025-10-14. Without ESU the host no "
                                 "longer receives security updates; VM isolation cannot compensate for an "
                                 "unpatched host."})
    checks.append({"name": "edition", "ok": (cv or {}).get("EditionID") in ("Professional", "Enterprise", "Education",
                                                                         "ProfessionalWorkstation"),
                   "detail": str((cv or {}).get("EditionID"))})
    checks.append({"name": "hypervisor_present", "ok": bool((cs or {}).get("HypervisorPresent"))})
    checks.append({"name": "vmms_running", "ok": (hv or {}).get("Status") in (4, "Running")})
    checks.append({"name": "slat", "ok": bool((cpu or {}).get("SecondLevelAddressTranslationExtensions"))
                   or bool((cs or {}).get("HypervisorPresent")),
                   "detail": "SLAT is reported as false by WMI while the hypervisor runs; HypervisorPresent implies it"})
    ram_gb = ((cs or {}).get("TotalPhysicalMemory") or 0) / 2**30
    checks.append({"name": "ram", "ok": ram_gb >= 15.5, "detail": f"{ram_gb:.1f} GB (16 GB+ recommended)"})
    free_gb = ((disk or {}).get("Free") or 0) / 2**30
    checks.append({"name": "disk_free", "ok": free_gb >= 80, "detail": f"{free_gb:.0f} GB free on C: (80 GB+ recommended)"})
    checks.append({"name": "hyperv_admin_group", "ok": bool(grp),
                   "detail": "process user is in 'Hyper-V Administrators'" if grp else
                   "process user is not in 'Hyper-V Administrators' (VM control will fail)"})
    amd = "AMD" in str((cpu or {}).get("Manufacturer", "")).upper() or "AMD" in str((cpu or {}).get("Name", "")).upper()
    checks.append({"name": "nested_virtualization", "ok": not (amd and is_win10), "severity": "info",
                   "detail": "AMD + Windows 10 host: nested virtualization unsupported (needs Windows 11 / Server "
                             "2022+). No hardware-accelerated Android emulator inside guests; use static APK analysis "
                             "or a separate authorized test device." if amd and is_win10 else "not blocked by OS/CPU"})
    info["isolation_possible"] = all(c["ok"] for c in checks if c["name"] in
                                     ("hypervisor_present", "vmms_running", "hyperv_admin_group"))
    return info
