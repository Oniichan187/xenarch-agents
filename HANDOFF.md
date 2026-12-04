# HANDOFF

State as of 2026-12-04 (Xenarch 0.1.0). Written for whoever continues the work.

## Starting point found

Local folder `Desktop\hosted agents` (not a Git repo) with the prototype: `Qwen-Agent.bat` and
`Test-Verbindung.bat` (**plaintext inference key**), `1_Installieren.bat`, `LIESMICH.txt`, `diag.txt`,
`qwen-server.crt`. Endpoint: llama.cpp `llama-server` on Vast.ai (2× RTX 3090) behind a Cloudflare quick
tunnel, model alias `qwen3.8-27b` (verified working by the prototype's own `diag.txt`: `/v1/chat/completions`
answered with model `qwen3.8-27b`). Remote `Oniichan187/xenarch-agents` held only README + LICENSE.

The folder was turned into the Git working copy of the remote; all legacy files are git-ignored and were
left untouched. The key has since been migrated and removed from both batch files (see Verified);
**rotating it on the server is still open.**

## Decisions

* Stack per brief: Python 3.12/FastAPI/HTTPX, Vue 3/TS/Vite, SQLite (plain SQL, no ORM).
* One trusted process (`xenarch serve`) hosts management API (8765) and proxy (8766) under the dedicated
  `xenarch-svc` account; `--role` allows splitting. Service is a scheduled task (no native Windows service
  wrapper needed for Python; avoids third-party service managers).
* Agents are launched by a separate user-side launcher because a service account cannot open windows on
  the user's desktop. The launcher holds only a launcher token.
* PIN (scrypt) as second factor for money/secrets, because same-user agents can read the UI token.
* Vast.ai endpoints taken from the official vast-cli source (`vast.py`), incl. the v1 paginated instance list.
* Deployment backends: llama.cpp (`ghcr.io/ggml-org/llama.cpp:server-cuda`, `-hf repo:quant`, `--jinja`) and
  vLLM (`vllm/vllm-openai`, never `--trust-remote-code`). Servers bind to 127.0.0.1 in the instance; access only via SSH tunnel.

## Verified (actually executed)

* `pytest`: 72 tests pass on Windows 10 (incl. real DPAPI round-trip, proxy streaming, budget concurrency,
  Vast request shapes, management API PIN/two-phase flow, secret-leak checks, MCP stdio, analysis fixtures).
* `ruff`, `mypy` (43 files), ESLint, Vitest (2), `vue-tsc` + Vite build: clean.
* gitleaks: full history clean (dummy test values allow-listed); OSV-Scanner: no known vulnerabilities after npm overrides.
* All PowerShell scripts parse; `provision.sh` passes `bash -n`.
* Manual E2E on the dev host (dev mode, throwaway home): service on loopback only; PIN, vault, profile, token;
  proxy non-stream + SSE; **real Qwen Code CLI 0.29.4 → Xenarch proxy → mock upstream returned the expected
  text**; no plaintext key found in home dir or logs; UI dashboard/sandbox pages render; readiness checks on
  the real host; MCP handshake; PE analysis of a Windows system DLL; wrong Host header → 421.
* `setup.ps1 -InstallService -EnableHyperV` on the dev host (German Windows 10): task runs as `xenarch-svc`,
  8765/8766 listen on 127.0.0.1 only, `/api/status` reports `isolated: true` with process user `xenarch-svc`,
  request without token → 401, vault directory unreadable for the interactive user, `doctor.ps1` clean.
  Fixed on the way: 48-char account description limit, localized group names (SIDs), service-owned Python,
  missing "Log on as a batch job" right (task never started, 0x41303), token ACL granted by the service.
* `start.ps1` against the installed service: launcher online; two agents launched from the API opened **two
  side-by-side Windows Terminal panes** running Qwen Code 0.29.4 (confirmed by the user's screenshot);
  `qwen -p` with a scoped token → proxy (as `xenarch-svc`) → loopback mock upstream returned the expected
  streamed reply and the proxy recorded TTFT/tokens. Deleting the agents killed the sessions and revoked their
  tokens. Fixed on the way: MCP config files reported as sessions; killed sessions stuck at "running".
* `migrate-legacy` on the real `Qwen-Agent.bat`: PIN set during migration, key stored in the vault
  (`inference.legacy-vast`, held by `xenarch-svc`), profile `legacy-vast` created. The key lines were then
  replaced by a comment in both batch files; a byte scan of all user-readable Xenarch/repo files found the key
  nowhere else. **The key still has to be rotated on the server** (it was stored in plaintext before).

## Not yet validated (in this order)

1. Service restart after a reboot (AtStartup trigger) and `update.ps1` / `uninstall.ps1` on a real install.
2. Five agents at once (pane layout beyond two), `--resume` of a stopped session, guest runtime panes.
3. Agent session against the real endpoint (needs a running llama-server; the quick-tunnel URL from the prototype
   no longer resolves) and key rotation on the server.
4. Live Vast.ai: account, offer search, import of instance 63925929 (read-only calls first).
5. Rent/stop/destroy with a tiny budget; automated deployment end-to-end.
6. `setup-hyperv-network.ps1`, golden image via `provision.sh`, VM creation, isolation checklist in docs/ISOLATION.md.

## Host findings (dev machine)

Windows 10 Pro 22H2 build 19045 (out of mainstream support – check ESU), AMD CPU (no nested
virtualization on Win10), 15.9 GB RAM, **35 GB free on C:** (too little for several VM images),
user not in *Hyper-V Administrators*. Hyper-V/vmms running. Node 26, Python 3.12, uv, qwen 0.29.4, wt,
gitleaks 8.30.1, osv-scanner 2.4.0 present; `gh` CLI absent.

## Open tasks / next steps

* Context limit per agent is stored but only advisory (no verified Qwen CLI flag); enforce via backend `-c`.
* Guest runtime: automate golden-image build and guest token issuance per VM; export-to-quarantine endpoint.
* Windows guest provisioning (dnSpyEx, PE-bear, DIE, x64dbg, ImHex) and Ghidra/ILSpy in the Linux guest.
* MCP candidate reviews; adapters for JADX/radare2/ILSpy CLIs where no suitable MCP exists.
* Reconstruction mode (export, build files, regression tests); benchmark runner (tokens/s, TTFT, $/task).
* RunPod/TensorDock providers; reserved-instance pricing; invoice import for authoritative costs.
* GitHub repository description/topics (needs `gh` or web UI; see README tagline).
