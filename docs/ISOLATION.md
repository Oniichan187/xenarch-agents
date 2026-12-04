# Isolation design (Hyper-V)

## Trust zones

| Zone | Runs | Network | Credentials |
| --- | --- | --- | --- |
| Host (trusted) | UI, management API, vault, budget, VM controller, Git publishing | normal | all, in `xenarch-svc` context |
| Agent VM (per project / trust domain) | real Qwen Code CLI, REA, reviewed MCPs, static parsers, project copies | `Xenarch-Agent` *Internal* switch; only the guest proxy (TCP 8767) on the host is reachable | one scoped guest proxy token per session; no Git, provider or upstream keys |
| Runtime lab (disposable) | unknown EXE/DLL, x64dbg, Frida on own test apps | `Xenarch-Lab` *Private* switch – no host, LAN or internet | none |

Multiple agents of the same project may share one agent VM with separate workspaces
(`~/workspaces/<agent-id>`). Different projects / trust domains get separate VMs.

## Why not Windows Sandbox / Docker / WSL2 alone?

Windows Sandbox is disposable but not reproducibly provisionable with persistent tool installs and offers
limited network shaping; it can be used for quick one-off checks. Docker/WSL2 share the host kernel (WSL2
shares one utility VM with all distros and has host-file access by default) and are not adequate
boundaries for unknown executables or unrestricted agents. Xenarch therefore uses managed Hyper-V VMs.

## VM lifecycle

* Golden images (`%ProgramData%\Xenarch\images\*.vhdx`) are provisioned once in a controlled phase,
  then never written to; VMs use **differencing disks**.
* Checkpoint `clean` after first boot; **Reset** restores it. Guest changes never flow back into the image.
* Resource profiles: light (2 vCPU, 2–4 GB), medium (4, 4–8 GB), large (8, 8–16 GB), dynamic memory.
* Created VMs: Gen 2, Secure Boot (UEFI CA template for Linux), no DVD, automatic checkpoints off,
  *Guest Service Interface* disabled, MAC spoofing off, DHCP/router guard on.
* No shared folders, clipboard, USB or enhanced session by default. Files enter a VM through an explicit
  `Copy-VMFile` call that enables the guest service interface only for the duration of the copy. Exports
  go to the project's `quarantine-export` folder and are never opened automatically.

## Provisioning a golden image

**Automated:** `scripts\build-golden-image.ps1` (run unelevated; it elevates itself). It verifies the
Ubuntu Server 24.04 ISO against the official SHA256SUMS (uses the newest matching ISO in `Downloads`, or
downloads it), installs Ubuntu unattended (autoinstall, one "yes" on the VM console), runs
`guest/linux/provision.sh` on first boot via the temporary *Default Switch* (NAT), installs the
dedicated pane key `%USERPROFILE%\.ssh\xenarch_guest`, sets the static agent IP `172.30.86.10`,
disables cloud-init and powers off. It then pins the guest host key into
`%ProgramData%\Xenarch\run\guest_known_hosts` (read during provisioning on the host-local NAT switch:
trust on first use), stores the read-only image in `images\`, writes the non-secret
`%ProgramData%\Xenarch\guest-env.cmd` and restarts the service. No guest account has a password.
Status: written and statically checked; first real run pending.

Limitation: the IP is fixed in the image, so only one agent VM from it may run at a time.

**Manual alternative:**

1. Create a temporary *External* or NAT switch **only for provisioning**.
2. Install Debian 12 / Ubuntu 24.04 in a Gen 2 VM, attach the temporary switch.
3. Copy `guest/linux/provision.sh` in, review it, run it as root. Verify the checksums it prints against
   the upstream release pages.
4. Add the host's agent SSH public key to `/home/xenarch/.ssh/authorized_keys`, set a static IP in
   `172.30.86.0/24`, record the guest host key into a dedicated known_hosts file.
5. Shut down, remove the temporary switch, export the VHDX into the images directory.
6. Configure the service: `XENARCH_GUEST_PROXY_HOST=172.30.86.1`, `XENARCH_GUEST_SSH_TARGET=xenarch@<ip>`,
   `XENARCH_GUEST_KNOWN_HOSTS=<path>`.

## Host requirements and this machine

`xenarch readiness` / Sandbox Manager checks build, edition, hypervisor, vmms, SLAT, RAM, free disk,
Hyper-V Administrators membership and nested virtualization. On the development host (Windows 10 Pro
19045, AMD CPU, ~16 GB RAM, 35 GB free) the result was: Hyper-V running; **not** isolation-ready because
the service user is not in *Hyper-V Administrators*, disk space is low for VM images, and Windows 10 is
out of mainstream support. Nested virtualization on AMD requires Windows 11 / Server 2022+, so a
hardware-accelerated Android emulator inside a guest is not available; use static APK analysis or a
separate authorized test device. Xenarch never falls back to running samples on the host.

## Verification checklist (to run once VMs exist)

- [ ] Agent VM cannot reach host ports other than 8767, the LAN, or the internet.
- [ ] Agent VM cannot reach the management API (8765) or the host proxy (8766).
- [ ] Lab VM has no network path to anything.
- [ ] Revoking an agent token immediately yields 401 from the guest proxy.
- [ ] `Copy-VMFile` channel is disabled again after import.
- [ ] Reset to `clean` removes a planted marker file.
- [ ] No Xenarch secret material exists inside any guest (search for the dummy test secret).
