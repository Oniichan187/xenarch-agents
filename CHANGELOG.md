# Changelog

All notable changes to this project are documented here. Format: Keep a Changelog; versioning: SemVer.

## [0.1.0] – 2026-12-04

### Added
- Trusted service: loopback management API with bearer auth, Host/Origin checks and audit log.
- DPAPI credential vault with service-account isolation; same-user mode disabled by default.
- OpenAI-compatible inference proxy: scoped revocable agent tokens, SSE pass-through, rate and
  concurrency limits, route/upstream allow-listing, no redirects, usage statistics, sanitized agent budget view.
- Vast.ai provider (offers, account, instances, rent, start/stop/reboot/destroy, logs, SSH keys) following the official vast-cli.
- Budget policies (global/project/instance), two-phase PIN-confirmed paid actions, cost accrual watchdog,
  50/75/90/100 % alerts, opt-in automatic stop.
- Model manager: Hugging Face metadata lookup, VRAM estimator, automated llama.cpp / vLLM deployment over SSH tunnels.
- Agents with role presets, git worktrees, Windows Terminal split layouts and a session wrapper running the real Qwen Code CLI.
- Hyper-V controller, host readiness checks, network setup script, Linux analysis-guest provisioning script.
- Static analysis pipeline (content-based classification, PE, APK) and the read-only `xenarch-static` MCP server; MCP registry with review gate.
- Vue 3 management UI (dark mode) with all management areas.
- Windows scripts: setup, start, doctor, update, uninstall, service install; legacy `Qwen-Agent.bat` migration.
- CI: pytest (Windows + Linux), ruff, mypy, ESLint, Vitest, build, PowerShell parse check, gitleaks, OSV-Scanner.

### Security
- The legacy prototype's plaintext inference key is excluded from Git; migration moves it into the vault.
