# Xenarch

**Orchestrate agents. Command remote compute.**

Xenarch is an open-source Windows management application for AI coding and analysis agents running the
real **Qwen Code CLI** against **remote GPU inference** (Vast.ai or any OpenAI-compatible endpoint), with
budget-controlled GPU provisioning, a credential vault isolated from agents, MCP tooling, and
evidence-based static analysis of **Android APKs and Windows EXE/DLL/.NET** binaries you own or are
authorized to examine.

> Xenarch is an independent project and is not affiliated with Qwen, Alibaba, Vast.ai or Microsoft.

## Status (0.1.0)

Statuses below reflect what was actually built and tested; see [HANDOFF.md](HANDOFF.md) for details and open work.

| Area | Status | Verified by |
| --- | --- | --- |
| Management API (loopback, bearer token, Host/Origin checks, audit log) | **implemented** | pytest; manual E2E on Windows 10 |
| Credential vault (DPAPI, service-account isolation, same-user mode off by default) | **implemented** | pytest (real DPAPI on Windows) |
| Local OpenAI-compatible inference proxy (scoped revocable tokens, SSE, rate/concurrency limits, no redirects) | **implemented** | pytest; E2E with the real Qwen Code CLI 0.29.4 against a mock upstream |
| Server profiles (change base URL / model / key in the UI, no batch files) | **implemented** | pytest; E2E |
| Vast.ai provider (account, offer search, instances, rent, start/stop/reboot/destroy, logs, SSH keys) | **implemented, mock-tested only** | pytest against the request shapes of the official vast-cli; **no live Vast.ai call has been made** |
| Budget policies, two-phase PIN-confirmed paid actions, cost accrual, 50/75/90/100 % alerts, authorized auto-stop | **implemented** | pytest (incl. concurrency / single use) |
| Model manager: HF metadata lookup, VRAM estimator | **implemented** | pytest (estimator); lookup not live-tested |
| Automated deployment (rent → SSH tunnel → llama.cpp / vLLM → profile → smoke tests) | **implemented, untested live** | code review only |
| Agents (CRUD, roles, worktrees) + Windows Terminal split layouts (1–5 panes, more in tabs) | **implemented** | pytest (layout args); session wrapper not yet run in a real `wt` window |
| Hyper-V controller, host readiness, network setup script | **implemented, partially tested** | readiness checks run on the target host; VM creation not yet run |
| Static analysis pipeline (content-based type detection, PE, APK, read-only originals, evidence labels) | **implemented** | pytest with generated fixtures; E2E with a Windows system DLL |
| Built-in read-only MCP server `xenarch-static` + MCP registry with reviewed-only enablement | **implemented** | pytest; E2E handshake |
| Community MCPs (GhidraMCP, radare2-mcp, JADX MCPs, dnSpy-MCP, x64dbg-mcp, RePythonNET-MCP), REA | **candidates – not installed** | listed for review only |
| Analysis-guest provisioning (`guest/linux/provision.sh`) | **written, not executed** | `bash -n` only |
| RunPod / TensorDock providers | **planned** | — |
| Reconstruction mode (source export, build files, regression tests) | **planned** | — |

## Quick start (Windows 10/11 x64)

```powershell
git clone https://github.com/Oniichan187/xenarch-agents.git
cd xenarch-agents
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallService   # isolated service (UAC prompt)
.\start.ps1                                                              # opens the UI
```

Then in the UI: **Settings** → set a confirmation PIN → store your inference key and add a server profile
(or the Vast.ai management key) → **Agents** → create agents → **Terminal Workspace** → open sessions.

Migrating from the old `Qwen-Agent.bat`: `.\.venv\Scripts\xenarch migrate-legacy .\Qwen-Agent.bat` moves the
endpoint and key into the vault; afterwards delete the key line from the batch file and rotate the key on the
server. See [INSTALLATION.md](INSTALLATION.md).

## Architecture at a glance

```mermaid
flowchart LR
    UI[Browser UI<br/>loopback only] -->|bearer token| MGMT[Management API]
    subgraph SVC[xenarch-svc account]
      MGMT --> VAULT[(DPAPI vault)]
      MGMT --> BUDGET[Budget + actions]
      MGMT --> VAST[Vast.ai provider]
      PROXY[Inference proxy 127.0.0.1:8766] --> VAULT
    end
    LAUNCHER[User launcher] -->|launcher token| MGMT
    LAUNCHER --> WT[Windows Terminal panes<br/>real Qwen Code CLI]
    WT -->|scoped xna_ token| PROXY
    PROXY -->|upstream key| UP[Remote GPU / OpenAI-compatible endpoint]
    MGMT --> HV[Hyper-V controller] --> VMS[Agent VMs / offline labs]
```

Details: [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [docs/ISOLATION.md](docs/ISOLATION.md),
[docs/TOOLS-AND-MCP.md](docs/TOOLS-AND-MCP.md).

## Responsible use

Use Xenarch only for software you own, authorized security assessments and permitted research. Xenarch never
executes unknown files on the host, never promises complete source recovery, and does not bypass license,
access or protection mechanisms. Respect third-party tool, model and OS licenses.

## License

Apache-2.0 — see [LICENSE](LICENSE). Third-party tools, models and operating systems keep their own licenses.
