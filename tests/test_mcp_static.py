from __future__ import annotations

import json
import subprocess
import sys

from tests.conftest import build_minimal_pe
from xenarch.mcp.static_server import StaticTools, handle


def call(tools, name, args):
    r = handle(tools, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
    return r["result"]


def test_protocol_and_tools(tmp_path):
    build_minimal_pe(tmp_path / "a.exe")
    t = StaticTools(tmp_path)
    init = handle(t, {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "xenarch-static"
    names = [x["name"] for x in handle(t, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]]
    assert {"pe_summary", "file_info", "strings", "list_files", "apk_summary"} == set(names)
    res = call(t, "pe_summary", {"path": "a.exe"})
    payload = json.loads(res["content"][0]["text"])
    assert payload["untrusted_data"] is True and not res["isError"]
    assert handle(t, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_path_escape_blocked(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "secret.txt").write_text("top secret")
    t = StaticTools(root)
    for p in ["../secret.txt", str(tmp_path / "secret.txt"), "..\\secret.txt"]:
        r = call(t, "strings", {"path": p})
        assert r["isError"] and "top secret" not in r["content"][0]["text"]


def test_stdio_roundtrip(tmp_path):
    msgs = "\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]) + "\n"
    r = subprocess.run([sys.executable, "-m", "xenarch.mcp.static_server", "--root", str(tmp_path)],
                       input=msgs, capture_output=True, text=True, timeout=60)
    lines = [json.loads(x) for x in r.stdout.splitlines()]
    assert [x["id"] for x in lines] == [1, 2]
