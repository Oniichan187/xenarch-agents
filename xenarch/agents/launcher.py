"""User-side launcher: turns launch tickets from the management service into real Windows Terminal
panes running the original Qwen Code CLI.

Runs as the interactive user (``xenarch launcher``), because the trusted service account cannot
open windows on the user's desktop. It only holds a launcher token that permits fetching launch
tickets and reporting session status — never provider or upstream keys.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from xenarch.agents.terminal import PaneSpec, build_wt_args
from xenarch.core.security import write_private_file

log = logging.getLogger("xenarch.launcher")

REPO_ROOT = Path(__file__).resolve().parents[2]
SESSION_SCRIPT = REPO_ROOT / "scripts" / "agent-session.ps1"


def user_run_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Xenarch" / "user-run"
    (base / "tickets").mkdir(parents=True, exist_ok=True)
    (base / "status").mkdir(parents=True, exist_ok=True)
    return base


def prepare_worktree(workdir: str, agent_id: str, agent_name: str) -> str:
    """Create (or reuse) a dedicated git worktree for an agent so parallel agents never edit the
    same checkout. Falls back to the plain workdir if it is not a git repository."""
    wd = Path(workdir)
    git = shutil.which("git")
    if not git or not wd.exists():
        return workdir
    top = subprocess.run([git, "-C", str(wd), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode != 0:
        return workdir
    repo = Path(top.stdout.strip())
    target = repo.parent / f".xenarch-worktrees-{repo.name}" / agent_id
    if target.exists():
        return str(target)
    branch = f"xenarch/{agent_id}"
    target.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([git, "-C", str(repo), "worktree", "add", "-B", branch, str(target)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        log.warning("worktree creation failed for %s: %s", agent_name, r.stderr.strip()[:300])
        return workdir
    return str(target)


def session_command(ticket_path: Path) -> list[str]:
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(SESSION_SCRIPT), "-Ticket", str(ticket_path)]


def launch_tickets(tickets: list[dict[str, Any]], *, dry_run: bool = False) -> list[str]:
    run = user_run_dir()
    panes: list[PaneSpec] = []
    for t in tickets:
        workdir = t["workdir"]
        if t.get("runtime", "host") == "host":
            if t.get("use_worktree"):
                workdir = prepare_worktree(workdir, t["agent_id"], t["name"])
            Path(workdir).mkdir(parents=True, exist_ok=True)
        t = {**t, "workdir": workdir, "status_file": str(run / "status" / f"{t['agent_id']}.json")}
        tp = run / "tickets" / f"{t['agent_id']}-{uuid.uuid4().hex[:8]}.json"
        write_private_file(tp, json.dumps(t))
        panes.append(PaneSpec(title=f"{t['name']} [{t['role']}]",
                              workdir=workdir if t.get("runtime", "host") == "host" else str(Path.home()),
                              command=session_command(tp)))
    args = build_wt_args(panes)
    if dry_run:
        return args
    wt = shutil.which("wt") or shutil.which("wt.exe")
    if not wt:
        raise RuntimeError("Windows Terminal (wt.exe) not found")
    subprocess.Popen([wt, *args], close_fds=True)  # noqa: S603
    return args


def pid_alive(pid: int) -> bool:
    """True if a process with this PID exists. Never signals it (os.kill would terminate on Windows)."""
    if os.name == "nt":
        import ctypes

        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _mark_stopped(path: Path, st: dict[str, Any]) -> dict[str, Any]:
    """A killed session cannot write its own final status; record it on its behalf."""
    st = {**st, "state": "stopped", "ended_at": st.get("ended_at") or int(time.time())}
    try:
        path.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
    return st


def read_statuses() -> list[dict[str, Any]]:
    out = []
    for f in (user_run_dir() / "status").glob("*.json"):
        try:
            st = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not (isinstance(st, dict) and st.get("agent_id")):  # skip anything that is not a session status
            continue
        if st.get("state") == "running" and st.get("pid") and not pid_alive(st["pid"]):
            st = _mark_stopped(f, st)
        out.append(st)
    return out


def stop_agent(agent_id: str) -> bool:
    f = user_run_dir() / "status" / f"{agent_id}.json"
    try:
        st = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    pid = st.get("pid")
    if not pid or st.get("state") != "running":
        return False
    r = subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True)
    if r.returncode == 0 or not pid_alive(pid):
        _mark_stopped(f, st)
        return True
    return False


async def run_launcher(mgmt_url: str, token: str, interval: float = 1.5) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=mgmt_url, headers=headers, timeout=10, trust_env=False) as c:
        log.info("launcher connected to %s", mgmt_url)
        last_report = 0.0
        while True:
            try:
                r = await c.get("/api/launcher/next")
                if r.status_code == 200:
                    for job in r.json().get("jobs", []):
                        try:
                            if job["type"] == "launch":
                                launch_tickets(job["tickets"])
                            elif job["type"] == "stop":
                                stop_agent(job["agent_id"])
                        except Exception as e:  # report and continue
                            log.error("job %s failed: %s", job.get("type"), e)
                if time.monotonic() - last_report > 3:
                    await c.post("/api/launcher/status", json={"sessions": read_statuses()})
                    last_report = time.monotonic()
            except httpx.HTTPError as e:
                log.warning("management service unreachable: %s", type(e).__name__)
            await asyncio.sleep(interval)
