"""MCP server registry: built-in adapters + reviewed community candidates.

Candidates are *not* trusted or installed automatically. Each must be reviewed (source, license,
maintenance, permissions, tool schemas) and then installed into an analysis guest by versioned
provisioning (guest/linux/provision.sh). Only providers marked ``enabled`` are offered to agents,
and per agent only those in the agent's ``allowed_mcps``.
"""

from __future__ import annotations

import asyncio
import builtins
import json
import sys
import time
from typing import Any

from xenarch.core.db import Database, loads_list

BUILTIN = [
    {"id": "xenarch-static", "name": "xenarch-static", "source": "builtin", "status": "implemented",
     "runtime": "host", "read_only": True,
     "command": sys.executable, "args": ["-m", "xenarch.mcp.static_server", "--root", "{project_dir}"],
     "notes": "Read-only PE/APK/strings adapter scoped to one project directory. Tested in tests/test_mcp_static.py."},
]

CANDIDATES = [
    {"id": "rea", "name": "REA (Reverse Engineer Anything)", "source": "https://github.com/morluto/rea",
     "area": "central", "notes": "Preferred when it covers the same capability. Verify PE/.NET/Ghidra support on the "
                                 "installed version; Windows Ghidra support may be experimental."},
    {"id": "jadx-headless-mcp", "name": "JADX Headless MCP", "source": "https://github.com/1013503897/jadx-headless-mcp",
     "area": "android"},
    {"id": "jadx-ai-mcp", "name": "JADX AI MCP", "source": "https://github.com/zinja-coder/jadx-ai-mcp",
     "area": "android", "notes": "Requires the JADX GUI plugin; interactive — guest VM console only."},
    {"id": "ghidramcp", "name": "GhidraMCP", "source": "https://github.com/LaurieWired/GhidraMCP", "area": "native",
     "notes": "Requires a running Ghidra GUI with plugin; HTTP bridge must stay on guest loopback."},
    {"id": "radare2-mcp", "name": "radare2-mcp", "source": "https://github.com/radareorg/radare2-mcp", "area": "native"},
    {"id": "x64dbg-mcp", "name": "x64dbg-mcp", "source": "https://github.com/ouonet/x64dbg-mcp", "area": "windows-runtime",
     "notes": "Runtime lab only (disposable Windows VM). Privileged; requires separate authorization per session."},
    {"id": "dnspy-mcp", "name": "dnSpy-MCP", "source": "https://github.com/notgate/dnSpy-MCP", "area": "dotnet"},
    {"id": "repythonnet-mcp", "name": "RePythonNET-MCP", "source": "https://github.com/SEKOIA-IO/RePythonNET-MCP",
     "area": "dotnet"},
]


class McpRegistry:
    def __init__(self, db: Database):
        self.db = db

    async def sync_defaults(self) -> None:
        now = time.time()
        for b in BUILTIN:
            await self.db.execute(
                "INSERT OR IGNORE INTO mcp_servers (id, name, source, status, enabled, command, args, runtime,"
                " read_only, notes, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (b["id"], b["name"], b["source"], b["status"], 1, b["command"], json.dumps(b["args"]),
                 b["runtime"], int(bool(b["read_only"])), b["notes"], now))
        for c in CANDIDATES:
            await self.db.execute(
                "INSERT OR IGNORE INTO mcp_servers (id, name, source, status, enabled, runtime, read_only, notes,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (c["id"], c["name"], c["source"], "candidate-unreviewed", 0, "guest", 1,
                 f"[{c['area']}] " + c.get("notes", ""), now))

    async def list(self) -> list[dict[str, Any]]:
        rows = await self.db.fetchall("SELECT * FROM mcp_servers ORDER BY source='builtin' DESC, name")
        for r in rows:
            r["args"] = loads_list(r["args"])
            r["enabled"] = bool(r["enabled"])
        return rows

    async def set_enabled(self, sid: str, enabled: bool) -> None:
        r = await self.db.fetchone("SELECT status FROM mcp_servers WHERE id=?", (sid,))
        if not r:
            raise ValueError("unknown MCP server")
        if enabled and r["status"] not in ("implemented", "reviewed"):
            raise ValueError("only reviewed or built-in MCP servers can be enabled")
        await self.db.execute("UPDATE mcp_servers SET enabled=?, updated_at=? WHERE id=?",
                              (int(enabled), time.time(), sid))

    async def mark_reviewed(self, sid: str, command: str, args: builtins.list[str], notes: str) -> None:
        await self.db.execute("UPDATE mcp_servers SET status='reviewed', command=?, args=?, notes=?, updated_at=?"
                              " WHERE id=? AND source!='builtin'", (command, json.dumps(args), notes, time.time(), sid))

    async def remove(self, sid: str) -> None:
        await self.db.execute("DELETE FROM mcp_servers WHERE id=? AND source!='builtin'", (sid,))

    async def qwen_config(self, allowed: builtins.list[str], project_dir: str | None) -> dict[str, Any]:
        servers: dict[str, Any] = {}
        for r in await self.list():
            if not r["enabled"] or r["id"] not in allowed or not r["command"] or r["runtime"] != "host":
                continue
            if "{project_dir}" in " ".join(r["args"]) and not project_dir:
                continue
            servers[r["id"]] = {"command": r["command"],
                                "args": [a.replace("{project_dir}", project_dir or "") for a in r["args"]],
                                "trust": False}
        return {"mcpServers": servers}

    async def test(self, sid: str, project_dir: str) -> dict[str, Any]:
        """Start a host-runtime MCP server, run initialize + tools/list, stop it."""
        r = await self.db.fetchone("SELECT * FROM mcp_servers WHERE id=?", (sid,))
        if not r or not r["command"] or r["runtime"] != "host":
            return {"ok": False, "detail": "only host-runtime servers with a command can be tested here"}
        args = [a.replace("{project_dir}", project_dir) for a in loads_list(r["args"])]
        proc = await asyncio.create_subprocess_exec(r["command"], *args, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        assert proc.stdin and proc.stdout
        try:
            msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                        "protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "xenarch-test", "version": "0"}}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
            for m in msgs:
                proc.stdin.write((json.dumps(m) + "\n").encode())
            await proc.stdin.drain()
            init = json.loads(await asyncio.wait_for(proc.stdout.readline(), 15))
            tools = json.loads(await asyncio.wait_for(proc.stdout.readline(), 15))
            return {"ok": True, "server": init.get("result", {}).get("serverInfo"),
                    "tools": [t["name"] for t in tools.get("result", {}).get("tools", [])]}
        except (TimeoutError, ValueError) as e:
            return {"ok": False, "detail": type(e).__name__}
        finally:
            proc.kill()
            await proc.wait()
