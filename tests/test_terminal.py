from __future__ import annotations

import pytest

from xenarch.agents.launcher import launch_tickets
from xenarch.agents.terminal import PaneSpec, build_wt_args, chunk_layout


def panes(n):
    return [PaneSpec(title=f"a{i}", workdir="C:\\w", command=["qwen"]) for i in range(n)]


def count(args, word):
    return sum(1 for a in args if a == word)


@pytest.mark.parametrize("n,tabs,splits", [(1, 1, 0), (2, 1, 1), (3, 1, 2), (4, 1, 3), (5, 1, 4), (6, 2, 4),
                                            (9, 3, 6)])
def test_layouts(n, tabs, splits):
    args = build_wt_args(panes(n))
    assert args[:2] == ["-w", "xenarch"]
    assert count(args, "new-tab") == tabs
    assert count(args, "split-pane") == splits
    assert count(args, "--title") == n


def test_three_is_one_large_two_small():
    a = build_wt_args(panes(3))
    i = a.index("split-pane")
    assert a[i + 1:i + 4] == ["-V", "-s", "0.4"]
    j = a.index("split-pane", i + 1)
    assert a[j + 1] == "-H"


def test_four_is_grid():
    a = build_wt_args(panes(4))
    assert "move-focus" in a and a[a.index("move-focus") + 1] == "left"


def test_chunking():
    assert chunk_layout(0) == [] and chunk_layout(5) == [5] and chunk_layout(10) == [4, 4, 2]


def test_launch_dry_run_writes_private_ticket(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    t = {"agent_id": "a1", "name": "Dev", "role": "developer", "workdir": str(tmp_path / "w"), "runtime": "host",
         "token": "xna_secret", "base_url": "http://127.0.0.1:8766/v1", "model": "m"}
    args = launch_tickets([t], dry_run=True)
    joined = " ".join(args)
    assert "xna_secret" not in joined  # token never on a command line
    tickets = list((tmp_path / "Xenarch" / "user-run" / "tickets").glob("*.json"))
    assert len(tickets) == 1 and "xna_secret" in tickets[0].read_text()


def test_read_statuses_skips_non_status_files(monkeypatch, tmp_path):
    import json

    from xenarch.agents import launcher

    (tmp_path / "status").mkdir()
    (tmp_path / "status" / "a1.json").write_text(json.dumps({"agent_id": "a1", "state": "running"}), encoding="utf-8")
    (tmp_path / "status" / "mcp-a1.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    monkeypatch.setattr(launcher, "user_run_dir", lambda: tmp_path)
    assert launcher.read_statuses() == [{"agent_id": "a1", "state": "running"}]


def test_read_statuses_marks_dead_sessions_stopped(monkeypatch, tmp_path):
    import json
    import os

    from xenarch.agents import launcher

    (tmp_path / "status").mkdir()
    alive = {"agent_id": "a1", "state": "running", "pid": os.getpid()}
    dead = {"agent_id": "a2", "state": "running", "pid": 4_000_000_000 // 1000 * 1000 + 7}
    (tmp_path / "status" / "a1.json").write_text(json.dumps(alive), encoding="utf-8")
    (tmp_path / "status" / "a2.json").write_text(json.dumps(dead), encoding="utf-8")
    monkeypatch.setattr(launcher, "user_run_dir", lambda: tmp_path)
    states = {s["agent_id"]: s["state"] for s in launcher.read_statuses()}
    assert states == {"a1": "running", "a2": "stopped"}
    assert json.loads((tmp_path / "status" / "a2.json").read_text(encoding="utf-8"))["state"] == "stopped"
