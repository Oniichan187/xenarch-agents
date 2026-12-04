# Security

## Reporting

Please report vulnerabilities privately via GitHub Security Advisories on this repository. Do not open
public issues for security problems.

## Threat model (summary)

Assets: provider management keys (can spend money), upstream inference keys, Hugging Face / SSH keys,
analysis artifacts, the user's host. Adversaries considered: a misbehaving or prompt-injected agent,
malicious content inside analyzed files or MCP output, malicious web pages in the user's browser
(CSRF / DNS rebinding), and unknown binaries executed in labs.

## Controls

| Risk | Control |
| --- | --- |
| Agent steals provider / upstream keys | Keys live only in the DPAPI vault of the `xenarch-svc` account; vault directory ACL excludes the interactive user; agents only get scoped `xna_` tokens. |
| Agent spends money | Paid actions only via management API with PIN (scrypt-hashed), single-use expiring confirmations, server-side price and budget re-checks. Agents have no management token by design. |
| Token in process listings | Agent token is passed via a deleted, user-only ticket file into the session's process environment; never on a command line, never persisted in the user environment. |
| Arbitrary upstream / SSRF via proxy | Proxy forwards only to configured profile base URLs; plain HTTP only to loopback; no redirects; allow-listed routes; body size limit. |
| CSRF / DNS rebinding on localhost | Bearer tokens (no cookies), Host header allow-list (421 otherwise), Origin check, `Sec-Fetch-Site: cross-site` rejected, CSP in the UI. |
| Secrets in logs | JSON logs with redaction (bearer, key=value, known prefixes); tests assert no dummy secret appears in API responses or logs. |
| Malicious analysis input | Files are never executed on the host; parsers run read-only on copies; the MCP adapter is path-confined and labels results as untrusted data. |
| Unknown binaries | Only in disposable Hyper-V lab VMs on a Private switch (no host/LAN/internet); no shared folders/clipboard/USB by default. |

## Known limitations (be explicit)

* **Administrator or a compromised OS defeats all of this.** DPAPI and ACLs do not protect against an
  administrator, kernel malware or a compromised host.
* **Same-user agents can read the management token** (the UI needs it). The PIN is the second factor for
  money and secrets; a keylogger running as the user could capture it. Run untrusted agents in a guest VM.
* **Local budget limits are best effort**, not a provider-side cap (billing delay, offline app, storage fees
  of stopped instances).
* **Prompts and code sent to a remote GPU provider are visible to that provider.** Do not send
  confidential APKs/analysis results to external models without approval.
* **SSH host keys of rented instances are trusted on first use** (`accept-new`, per-instance known_hosts).
* **Windows 10 without ESU is unpatched** since 2025-10-14; VM isolation cannot compensate.
* Hypervisor escape vulnerabilities exist; Hyper-V isolation reduces but does not eliminate risk.
* The `xenarch-svc` account gets only "Log on as a batch job" (needed by the scheduled task); local, RDP and network logon are explicitly denied. `uninstall.ps1` removes these rights again.

## Development rules

* `gitleaks` on every commit (CI scans full history), `osv-scanner` for dependencies.
* Tests use mock providers and dummy secrets (`DUMMY` marker); CI never rents GPUs.
* Never commit samples, VM images, databases, logs or `.env` files (see `.gitignore`).
