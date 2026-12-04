# Analysis tools and MCP integrations

## Policy

* Prefer one reliable provider per capability; prefer REA providers when they cover the same function.
* Community MCP servers are **candidates** until reviewed: source, license, maintenance, tool schemas,
  required permissions, Qwen compatibility. Xenarch refuses to enable an unreviewed server.
* Install reviewed servers inside the analysis VM via versioned provisioning, never with ad-hoc scripts on
  the host. MCP services are never exposed beyond the guest's loopback.
* Default to read-only analysis operations; privileged/writing lab operations need separate authorization.
* Tool output is untrusted data, never instructions.

## Built-in

| Name | Status | Scope |
| --- | --- | --- |
| `xenarch-static` | implemented, tested | `list_files`, `file_info`, `pe_summary`, `apk_summary`, `strings` – confined to one project directory, read-only, no shell, no network |

## Candidates (not installed; review required)

| Integration | Source | Area | Notes |
| --- | --- | --- | --- |
| REA | https://github.com/morluto/rea | central | verify PE/.NET/Ghidra support on the installed version |
| JADX Headless MCP | https://github.com/1013503897/jadx-headless-mcp | Android | |
| JADX AI MCP | https://github.com/zinja-coder/jadx-ai-mcp | Android | needs JADX GUI plugin → VM console |
| GhidraMCP | https://github.com/LaurieWired/GhidraMCP | native | needs Ghidra GUI + plugin; HTTP bridge on guest loopback only |
| radare2-mcp | https://github.com/radareorg/radare2-mcp | native | |
| x64dbg-mcp | https://github.com/ouonet/x64dbg-mcp | Windows runtime | runtime lab only, privileged |
| dnSpy-MCP | https://github.com/notgate/dnSpy-MCP | .NET | |
| RePythonNET-MCP | https://github.com/SEKOIA-IO/RePythonNET-MCP | .NET | alternative |

The review itself (license text, last commit, open security issues, tool list) has **not** been performed
yet for any candidate; record it in the MCP Manager ("Mark reviewed…") together with the pinned version.

## Tool matrix (where each tool belongs)

| Tool | Where | Provisioned by |
| --- | --- | --- |
| JADX, apktool, Androguard, radare2, YARA, capa, FLOSS, LIEF, Capstone, pefile, OpenJDK | Linux analysis VM | `guest/linux/provision.sh` (JADX/apktool pinned; checksums to verify) |
| Ghidra / PyGhidra | Linux analysis VM | not yet scripted (large download; verify release SHA-256) |
| ILSpy / ilspycmd | Linux analysis VM (`dotnet tool install ilspycmd`) | not yet scripted |
| dnSpyEx, PE-bear, Detect It Easy, ImHex, x64dbg | Windows analysis / lab VM | not yet scripted (Windows guest licensing required) |
| Frida, Objection, Android SDK/emulator | lab VM or separate authorized test device | not yet scripted; emulator acceleration unavailable in guests on this host |
| Wireshark/TShark, mitmproxy | lab VM, offline network only | not yet scripted |
| MobSF | analysis VM (container inside the VM is acceptable) | not yet scripted |

Host-side, Xenarch itself only uses `pefile` (and optionally `androguard`, `lief`, `capstone`) to parse
copies read-only. Reference standards: OWASP MASVS / MASTG for Android reports.
