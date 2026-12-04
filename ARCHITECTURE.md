# Architecture

## Processes and trust

| Process | Account | Listens | Holds |
| --- | --- | --- | --- |
| `xenarch serve` – management API | `xenarch-svc` (non-admin, dedicated) | `127.0.0.1:8765` | vault access, Vast.ai key, budget DB |
| `xenarch serve` – inference proxy | `xenarch-svc` | `127.0.0.1:8766` (+ optional guest listener on the Hyper-V internal switch) | upstream inference keys (decrypted per request) |
| `xenarch launcher` | interactive user | – | launcher token only |
| Qwen Code sessions | interactive user (host runtime) or guest VM user | – | one scoped, revocable `xna_` proxy token |

In development mode (no service installed) both server roles run as the interactive user; the vault then
refuses to store secrets unless `-InsecureSameUser` / `XENARCH_ALLOW_SAME_USER_MODE=1` is set, and the UI
shows a permanent warning.

## Code layout

```
xenarch/
  core/       config (XENARCH_HOME layout), SQLite (non-secret data), redacting JSON logs, security helpers
  vault/      DPAPI backend, isolation status, typed secret references
  proxy/      inference proxy app, server profiles, agent tokens
  providers/  provider interface + Vast.ai implementation (vast-cli request shapes)
  budget/     policies, cost events, thresholds, two-phase action confirmation
  models/     VRAM estimator, Hugging Face metadata, deployment runner + SSH tunnels
  agents/     roles, agent CRUD, Windows Terminal layout builder, user-side launcher
  sandbox/    Hyper-V controller (fixed PowerShell scripts, validated JSON parameters), readiness checks
  mcp/        MCP registry, built-in read-only static-analysis MCP server (stdio JSON-RPC)
  analysis/   content-based classification, PE (pefile), APK (zip + androguard), project pipeline
  api/        management routes, app state, watchdog, bootstrap
frontend/     Vue 3 + TypeScript + Vite UI (served by the management API from frontend/dist)
scripts/      service install, agent session wrapper, Hyper-V network setup
guest/        analysis-guest provisioning
```

Stack choice follows the brief: Python 3.12 / FastAPI / HTTPX, Vue 3 / TypeScript, SQLite. No ORM (the
schema is small; plain SQL keeps it auditable). Uvicorn runs both server roles in one process by default
(`--role management|proxy` allows splitting them).

## Key flows

**Inference.** Qwen Code (`--auth-type openai`, `OPENAI_BASE_URL=http://127.0.0.1:8766/v1`) sends a
request with its `xna_` token → proxy validates token (hash lookup, expiry, revocation, rate limit) →
resolves the model to an enabled profile the token may use → injects the vault key → forwards to the
profile's fixed base URL (no redirects, allow-listed routes) → streams the response back and records TTFT,
duration and usage.

**Paid action.** UI → `POST /api/actions/prepare` (server re-fetches the offer price, evaluates budget
policies, stores a pending action with a 3-minute expiry; no side effects) → user enters PIN →
`POST /api/actions/{id}/confirm` → under a global lock: single-use claim, price re-check (±2 %), budget
re-check, provider call, audit entry. Destroy additionally requires typing the instance id.

**Agent launch.** UI → management issues a fresh token per agent (previous ones revoked), builds a ticket
(endpoint, model, token, approval mode, instructions, allowed MCP config, session id) → launcher writes it
to a user-only file and starts `wt` with the computed split layout → `scripts/agent-session.ps1` reads and
deletes the ticket, sets the token only in its process environment, and execs `qwen`. Status files flow
back through the launcher.

**Watchdog.** Every 60 s (if a Vast.ai key exists): account balance, instance list, estimated cost accrual
(compute while running, storage while stopped, gaps capped at 10 minutes), threshold alerts, and – only
where the user authorized it – automatic *stop* (never destroy).

**Analysis.** Upload → temp file → SHA-256 → content-based classification → read-only copy under
`projects/<id>/original` → static analyzer (PE/APK) → evidence JSON with `observed` / `inferred` /
`not_examined` sections → stored and written to `reports/`.
