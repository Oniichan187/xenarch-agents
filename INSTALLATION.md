# Installation

Target: Windows 10 (build 19041+, ideally with ESU) or Windows 11, x64. Hyper-V is optional for the basic
agent/proxy workflow and required for guest runtimes and runtime labs.

## 1. Prerequisites (installed by `setup.ps1` on request, via winget / npm)

uv (Python 3.12 is fetched by uv), Node.js LTS, Git, Windows Terminal, Qwen Code CLI
(`npm install -g @qwen-code/qwen-code`). Optional: gitleaks, osv-scanner.

## 2. Setup

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1                 # dev mode only
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallService # recommended (UAC prompt)
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallService -EnableHyperV
```

`-InstallService` (Administrator, via `scripts/install-service.ps1`):

* creates the local, non-admin account `xenarch-svc` with a random password known only to Task Scheduler;
* copies the app to `%ProgramFiles%\Xenarch` (users: read/execute only) and builds its own venv;
* creates `%ProgramData%\Xenarch` (SYSTEM, Administrators, `xenarch-svc` only; you get read access to
  `run\management.token` and `run\launcher.token`);
* registers the scheduled task **Xenarch Service** (at startup, as `xenarch-svc`);
* with `-EnableHyperV` adds `xenarch-svc` to *Hyper-V Administrators*.

Nothing in setup disables Windows security features. Agents are never started elevated (`start.ps1`
refuses to run as Administrator).

## 3. Start

```powershell
.\start.ps1          # or double-click start.bat
```

Starts the service in dev mode if it is not installed, starts the user-side terminal launcher, and opens
`http://127.0.0.1:8765/` with the management token in the URL fragment (removed from the address bar by
the UI). In dev mode, `.\start.ps1 -InsecureSameUser` allows storing secrets without isolation – for
testing only.

## 4. First configuration (UI)

1. **Settings → Confirmation PIN.**
2. **Settings → Credential vault:** Vast.ai management key as kind `vast_management`, id `default`;
   inference keys as kind `inference`; Hugging Face token as `huggingface` / `default` (only needed for gated models).
3. **Settings → Server profiles:** base URL (`…/v1`), model names, key reference. When your tunnel URL
   changes, edit the profile – no batch files.
4. **Budget:** set a global policy (work budget, max $/h, minimum balance).
5. **Agents → New agent**, then **Terminal Workspace** to open sessions.

### Migrating the old prototype

```powershell
.\.venv\Scripts\xenarch.exe migrate-legacy .\Qwen-Agent.bat --profile-name legacy-vast
```

Reads `OPENAI_BASE_URL/API_KEY/MODEL`, stores the key in the vault (PIN prompt), creates the profile.
Then delete the `OPENAI_API_KEY` line from `Qwen-Agent.bat` and `Test-Verbindung.bat`, and **rotate the key
on the server** (it was stored in plaintext). Both files are git-ignored and never committed.

## 5. Hyper-V (optional, Administrator)

```powershell
.\scripts\setup-hyperv-network.ps1
```

Creates `Xenarch-Agent` (Internal, host 172.30.86.1, firewall: only TCP 8767 from the subnet) and
`Xenarch-Lab` (Private, no host adapter). Build a golden image with `guest/linux/provision.sh` (see
[docs/ISOLATION.md](docs/ISOLATION.md)), place the `.vhdx` in `%ProgramData%\Xenarch\images`, and create
VMs in **Sandbox Manager**.

## 6. Maintenance

```powershell
.\doctor.ps1      # read-only diagnostics
.\update.ps1      # git pull --ff-only, rebuild, refresh service
.\uninstall.ps1   # removes service/account/program files; keeps data unless -RemoveData
```

## Not yet validated on a real machine

* `setup.ps1 -InstallService`, the scheduled task under `xenarch-svc`, and ACL behaviour.
* `start.ps1` launcher + real Windows Terminal split panes via `agent-session.ps1`.
* `setup-hyperv-network.ps1`, VM creation, guest provisioning.
* Live Vast.ai calls and automated deployment.

See HANDOFF.md for the exact list and order of validation.
