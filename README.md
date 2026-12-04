# Xenarch

**Orchestrate agents. Command remote compute.**

Xenarch is an open-source project for AI agent orchestration, remote GPU inference, and full-spectrum reverse engineering of Android APKs and Windows EXE/DLL binaries. It combines native Qwen Code terminals, model-independent inference, GPU provisioning, MCP integrations, and isolated analysis workspaces in a unified Windows management application.

> **Development status:** planned / initial implementation. The capabilities described below are the project targets, not a claim that they are already available or tested. Consult the implementation status and release documentation before use.

## Core capabilities

| Area | Target functionality |
| --- | --- |
| Agent orchestration | Multiple original Qwen Code sessions, split-pane Windows Terminal layouts, per-agent models, tools and workspaces |
| Remote compute | Vast.ai GPU marketplace, provisioning, instance management, monitoring and extensible provider interfaces |
| Model management | OpenAI-compatible endpoints, Qwen and other compatible open-weight models, deployment and benchmarking |
| Budget control | Provider balance, usage estimates, spending policies, approval gates and instance lifecycle controls |
| Android reverse engineering | APK, DEX, Smali, Java/Kotlin, resources, native ELF/JNI, static and isolated dynamic analysis |
| Windows reverse engineering | EXE/DLL, PE32/PE32+, native x86/x64, .NET assemblies, resources, static analysis and isolated debugging |
| MCP orchestration | Verified REA providers, specialized MCP servers, per-agent permissions and diagnostics |
| Security | Hyper-V workspaces, separated credentials, restricted inference access, controlled artifact import/export |

## Reverse engineering

Xenarch is designed for comprehensive, evidence-driven analysis of software you own or are authorized to examine. The goal is to understand application behavior, recover readable code and architecture where possible, and produce maintainable source projects when the available evidence permits it.

### Android APK analysis

- APK and split-package inventory, hashes, signing metadata, manifest, permissions and resources.
- DEX/Smali and Java/Kotlin decompilation, cross-references, call graphs and component mapping.
- Native ARM/ARM64 ELF libraries, JNI relationships and native pseudocode.
- Controlled runtime observation of test apps, local storage and authorized network traffic.
- Source and resource export, reconstruction of owned applications, build/test verification and OWASP MASVS/MASTG-based reports.

### Windows EXE and DLL analysis

- PE headers, sections, architecture, imports/exports, resources, signatures, symbols and dependencies.
- Native C/C++ and other compiled-code analysis through disassembly and decompilation.
- Managed .NET assembly analysis, IL, metadata, C# decompilation and source-project export where supported.
- Classification of supported application types, including installers, Electron, and managed/native combinations; identify unsupported or encrypted portions explicitly.
- Controlled debugging, process observations and behavior comparison in isolated Windows guests using authorized test binaries.
- Evidence-linked function maps, architecture diagrams, reconstructed interfaces, buildable replacement modules where feasible, and regression tests.

**Full-spectrum does not mean perfect source recovery.** Compilation, optimization, stripping and obfuscation may remove information permanently. Decompiled pseudocode is not necessarily compilable or equivalent to the original source. Track observed facts, inferences, unexamined regions and verified equivalence separately. Never claim complete reconstruction without evidence.

## Planned tool ecosystem

Prefer free and open-source analysis tools. Windows, Hyper-V and some optional diagnostic components have their own licensing requirements. Integrations are candidates until verified and tested.

| Purpose | Tools |
| --- | --- |
| Central analysis | [REA](https://github.com/morluto/rea) |
| Android | [JADX](https://github.com/skylot/jadx), [Apktool](https://apktool.org/), [Androguard](https://github.com/androguard/androguard), Android SDK / ADB |
| Native binaries | [Ghidra](https://github.com/NationalSecurityAgency/ghidra), [radare2](https://github.com/radareorg/radare2), [Rizin](https://github.com/rizinorg/rizin), [Capstone](https://github.com/capstone-engine/capstone), [LIEF](https://github.com/lief-project/LIEF) |
| Managed .NET | [ILSpy](https://github.com/icsharpcode/ILSpy), [dnSpyEx](https://github.com/dnSpyEx/dnSpy), ilspycmd |
| PE inspection | [PE-bear](https://github.com/hasherezade/pe-bear), [Detect It Easy](https://github.com/horsicq/Detect-It-Easy), [pefile](https://github.com/erocarrera/pefile), [ImHex](https://github.com/WerWolv/ImHex) |
| Static behavior and strings | [capa](https://github.com/mandiant/capa), [FLOSS](https://github.com/mandiant/flare-floss), [YARA](https://github.com/VirusTotal/yara) |
| Controlled runtime analysis | [x64dbg](https://github.com/x64dbg/x64dbg), [Frida](https://frida.re/), [Objection](https://github.com/sensepost/objection), Android test emulator/device |
| Network analysis | [Wireshark](https://www.wireshark.org/), [mitmproxy](https://mitmproxy.org/) |
| Mobile assessment | [MobSF](https://github.com/MobSF/Mobile-Security-Framework-MobSF), [OWASP MASTG](https://mas.owasp.org/MASTG/) |

### MCP integration candidates

| Integration | Purpose |
| --- | --- |
| [JADX Headless MCP](https://github.com/1013503897/jadx-headless-mcp) | Android static analysis |
| [JADX AI MCP](https://github.com/zinja-coder/jadx-ai-mcp) | Interactive JADX analysis |
| [GhidraMCP](https://github.com/LaurieWired/GhidraMCP) | Native binary analysis |
| [radare2-mcp](https://github.com/radareorg/radare2-mcp) | Alternative native analysis backend |
| [x64dbg-mcp](https://github.com/ouonet/x64dbg-mcp) | Controlled Windows debugging |
| [dnSpy-MCP](https://github.com/notgate/dnSpy-MCP) | Managed assembly analysis |
| [RePythonNET-MCP](https://github.com/SEKOIA-IO/RePythonNET-MCP) | Alternative .NET analysis |

Prefer reliable existing REA providers when they cover the same capabilities. Third-party MCP servers are not trusted automatically; review their source, license, permissions, versions and compatibility before enabling them.

## Intended architecture

```mermaid
flowchart TD
    UI[Trusted Windows management UI] --> CTRL[Management and budget service]
    CTRL --> GPU[Vast.ai / other providers]
    CTRL --> VAULT[Isolated credential vault]
    UI --> VM[Hyper-V workspace controller]
    VM --> AG[Qwen Code agents and approved MCP tools in analysis guests]
    AG --> PROXY[Restricted inference gateway]
    VAULT --> PROXY
    PROXY --> MODEL[Remote model inference]
    AG --> STATIC[Static analysis workspace]
    AG --> BROKER[Approved lab operations broker]
    BROKER --> LAB[Disposable Windows / Android runtime lab]
```

The host retains the trusted management interface and credentials. Agents and binary parsers operate in isolated guests, while execution of untrusted artifacts is separated into disposable runtime labs with restricted networking. The terminal UI uses the real Qwen Code CLI rather than recreating its interface. Hyper-V is the preferred isolation boundary; containers and process sandboxes are supplementary, not equivalent security boundaries.

## Security and privacy

- No provider management keys, upstream inference keys or Git credentials inside agent or sample-execution guests.
- Separate management and inference privileges; scoped, revocable agent access and independent budget enforcement.
- No general host-folder mounts, shared clipboard or direct management API access from analysis guests by default.
- Explicit artifact import/export and controlled data transmission to external inference providers.
- Untrusted file content and MCP output are data, never trusted instructions.
- No automatic execution of unknown software on the host. Runtime labs default to no internet access.
- No unsupported claim of absolute sandbox security. Review `SECURITY.md` and the threat model once implemented.

Use Xenarch only for software you own, authorized security assessments, and permitted research. Respect software licenses, privacy and contractual obligations.

## System requirements and installation

Target host: Windows 10 x64 with Hyper-V enabled, hardware virtualization, sufficient RAM and disk space, Windows Terminal and network access to selected inference providers. A supported and patched host and appropriately licensed Windows guests are required for security-sensitive operation. Nested virtualization and Android emulator acceleration depend on host hardware and OS version; the application must detect support and provide a safe alternative.

The implementation is expected to provide `setup.ps1`, `start.ps1`, `start.bat`, `doctor.ps1`, `update.ps1` and `uninstall.ps1`. These commands are **not yet guaranteed to exist** in the repository. Follow the actual release instructions after implementation; do not disable Windows security protections to install the project.

## Development roadmap

1. Trusted management service, Hyper-V isolation and credential boundaries.
2. Real Qwen Code sessions and restricted inference gateway.
3. Vast.ai marketplace, budget rules, instance management and model deployment.
4. APK and Windows PE/.NET static-analysis pipelines.
5. Disposable runtime labs, specialized MCP integration and evidence-based reports.
6. Reconstruction workflows, benchmarks, automated tests, packaging and documentation.

## License and independence

Intended project license: Apache-2.0. The repository's final `LICENSE` file governs Xenarch; third-party tools, models and operating systems retain their respective licenses. Xenarch is an independent project and is not affiliated with Qwen, Vast.ai or Microsoft.
