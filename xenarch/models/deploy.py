"""Automated model deployment on a rented GPU instance.

Flow: (offer chosen + cost confirmed by the user via ActionService) -> rent -> wait running ->
SSH reachable -> authenticated SSH tunnel to 127.0.0.1 on the instance -> wait for the backend ->
register server profile -> streaming + tool-calling smoke tests -> ready.

The model server binds to 127.0.0.1 inside the instance and requires an API key; it is reached
only through the SSH tunnel (no public endpoint). Host keys are pinned per instance on first use
(StrictHostKeyChecking=accept-new with a dedicated known_hosts file) — documented TOFU limitation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import shlex
import shutil
import socket
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from xenarch.core.db import Database
from xenarch.providers.base import LaunchSpec
from xenarch.providers.vast import VastProvider
from xenarch.proxy.profiles import ProfileStore
from xenarch.vault.store import SecretKind, Vault

log = logging.getLogger("xenarch.deploy")

# Pin these to digests in production (Settings -> Models). Tags are the official image names.
BACKEND_IMAGES = {
    "llama.cpp": "ghcr.io/ggml-org/llama.cpp:server-cuda",
    "vllm": "vllm/vllm-openai:latest",
}
REMOTE_PORT = 8080
STEPS = ["rent", "wait_running", "ssh_key", "tunnel", "backend_ready", "register", "smoke_stream",
         "smoke_tools", "ready"]


@dataclass
class DeployRequest:
    model_id: str  # HF repo id (for GGUF: "repo:QUANT" accepted by llama-server -hf)
    served_name: str
    backend: str
    context: int
    parallel: int
    num_gpus: int
    disk_gb: float
    tool_call_parser: str = "hermes"
    image: str | None = None


def onstart_script(req: DeployRequest) -> str:
    q = shlex.quote
    if req.backend == "llama.cpp":
        cmd = (f"/app/llama-server -hf {q(req.model_id)} --alias {q(req.served_name)} --host 127.0.0.1 "
               f"--port {REMOTE_PORT} --api-key \"$XENARCH_UPSTREAM_KEY\" -c {int(req.context)} -ngl 999 "
               f"--jinja -np {int(req.parallel)}")
    elif req.backend == "vllm":
        cmd = (f"vllm serve {q(req.model_id)} --served-model-name {q(req.served_name)} --host 127.0.0.1 "
               f"--port {REMOTE_PORT} --api-key \"$XENARCH_UPSTREAM_KEY\" --max-model-len {int(req.context)} "
               f"--tensor-parallel-size {int(req.num_gpus)} --max-num-seqs {int(req.parallel)} "
               f"--enable-auto-tool-choice --tool-call-parser {q(req.tool_call_parser)}")
    else:
        raise ValueError("unsupported backend")
    # No --trust-remote-code: unreviewed model code is never executed.
    return ("#!/bin/bash\nset -u\nmkdir -p /workspace\n"
            f"nohup {cmd} > /workspace/xenarch-backend.log 2>&1 &\n"
            "echo $! > /workspace/xenarch-backend.pid\n")


def free_local_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TunnelManager:
    def __init__(self, keydir: Path):
        self.keydir = keydir
        self.procs: dict[str, subprocess.Popen[bytes]] = {}

    @property
    def key_path(self) -> Path:
        return self.keydir / "id_ed25519_xenarch"

    def ensure_key(self) -> str:
        if not self.key_path.exists():
            ssh_keygen = shutil.which("ssh-keygen")
            if not ssh_keygen:
                raise RuntimeError("ssh-keygen not found (install OpenSSH client)")
            subprocess.run([ssh_keygen, "-q", "-t", "ed25519", "-N", "", "-C", "xenarch-deploy", "-f",
                            str(self.key_path)], check=True)
        return self.key_path.with_suffix(".pub").read_text().strip()

    def open(self, name: str, host: str, port: int, local_port: int) -> None:
        self.close(name)
        ssh = shutil.which("ssh")
        if not ssh:
            raise RuntimeError("ssh client not found")
        known = self.keydir / f"known_hosts_{name}"
        args = [ssh, "-N", "-T", "-i", str(self.key_path), "-p", str(int(port)),
                "-o", f"UserKnownHostsFile={known}", "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30", "-o", "BatchMode=yes",
                "-L", f"127.0.0.1:{int(local_port)}:127.0.0.1:{REMOTE_PORT}", f"root@{host}"]
        self.procs[name] = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)

    def alive(self, name: str) -> bool:
        p = self.procs.get(name)
        return p is not None and p.poll() is None

    def close(self, name: str) -> None:
        p = self.procs.pop(name, None)
        if p and p.poll() is None:
            p.terminate()

    def close_all(self) -> None:
        for n in list(self.procs):
            self.close(n)


class DeploymentRunner:
    def __init__(self, db: Database, vault: Vault, vast: VastProvider, profiles: ProfileStore,
                 tunnels: TunnelManager):
        self.db, self.vault, self.vast, self.profiles, self.tunnels = db, vault, vast, profiles, tunnels
        self.tasks: dict[str, asyncio.Task[None]] = {}

    async def _update(self, did: str, **kw: Any) -> None:
        sets = ", ".join(f"{k}=?" for k in kw) + ", updated_at=?"
        await self.db.execute(f"UPDATE deployments SET {sets} WHERE id=?",  # noqa: S608
                              (*kw.values(), time.time(), did))

    async def _step(self, did: str, step: str, status: str, detail: str = "") -> None:
        row = await self.db.fetchone("SELECT steps FROM deployments WHERE id=?", (did,))
        steps = json.loads(row["steps"]) if row else []
        steps.append({"step": step, "status": status, "detail": detail[:500], "ts": time.time()})
        await self._update(did, steps=json.dumps(steps), state=step if status != "failed" else "failed")

    async def create(self, req: DeployRequest, offer_id: str) -> str:
        did = uuid.uuid4().hex[:12]
        now = time.time()
        await self.db.execute(
            "INSERT INTO deployments (id, model_id, backend, offer_id, state, steps, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)", (did, req.model_id, req.backend, offer_id, "created", "[]", now, now))
        return did

    def start(self, did: str, req: DeployRequest, offer_id: str, timeout_s: float = 3600) -> None:
        self.tasks[did] = asyncio.create_task(self._run(did, req, offer_id, timeout_s))

    def cancel(self, did: str) -> bool:
        t = self.tasks.get(did)
        if t and not t.done():
            t.cancel()
            return True
        return False

    async def _run(self, did: str, req: DeployRequest, offer_id: str, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        try:
            upstream_key = "xnu_" + secrets.token_urlsafe(32)
            secret_ref = self.vault.put(SecretKind.INFERENCE, f"deploy-{did}", upstream_key)
            spec = LaunchSpec(image=req.image or BACKEND_IMAGES[req.backend], disk_gb=req.disk_gb,
                              label=f"xenarch-{did}", onstart=onstart_script(req),
                              env={"XENARCH_UPSTREAM_KEY": upstream_key}, runtype="ssh_direc ssh_proxy")
            await self._step(did, "rent", "running")
            iid = await self.vast.create_instance(offer_id, spec)
            await self._update(did, instance_id=iid)
            await self.db.execute("INSERT OR IGNORE INTO instances (provider, instance_id, label, first_seen)"
                                  " VALUES ('vast', ?, ?, ?)", (iid, spec.label, time.time()))
            await self._step(did, "rent", "done", f"instance {iid}")

            await self._step(did, "wait_running", "running")
            inst = None
            while time.monotonic() < deadline:
                inst = await self.vast.get_instance(iid)
                if inst and inst.status == "running" and inst.ssh_host and inst.ssh_port:
                    break
                await asyncio.sleep(15)
            else:
                raise TimeoutError("instance did not reach running state")
            assert inst is not None
            await self._step(did, "wait_running", "done")

            await self._step(did, "ssh_key", "running")
            pub = await asyncio.to_thread(self.tunnels.ensure_key)
            await self.vast.attach_ssh_key(iid, pub)
            await self._step(did, "ssh_key", "done")

            await self._step(did, "tunnel", "running")
            lport = free_local_port()
            base = f"http://127.0.0.1:{lport}/v1"
            ok = False
            while time.monotonic() < deadline and not ok:
                await asyncio.to_thread(self.tunnels.open, did, inst.ssh_host, inst.ssh_port, lport)
                await asyncio.sleep(5)
                ok = self.tunnels.alive(did)
                if not ok:
                    await asyncio.sleep(10)
            if not ok:
                raise TimeoutError("SSH tunnel could not be established")
            await self._step(did, "tunnel", "done", f"127.0.0.1:{lport}")

            await self._step(did, "backend_ready", "running", "model download and load can take long")
            headers = {"Authorization": f"Bearer {upstream_key}"}
            async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
                while time.monotonic() < deadline:
                    try:
                        r = await c.get(f"{base}/models", headers=headers)
                        if r.status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if not self.tunnels.alive(did):
                        await asyncio.to_thread(self.tunnels.open, did, inst.ssh_host, inst.ssh_port, lport)
                    await asyncio.sleep(15)
                else:
                    raise TimeoutError("backend did not become ready")
                await self._step(did, "backend_ready", "done")

                await self._step(did, "register", "running")
                prof = await self.profiles.upsert(name=f"vast-{iid}", base_url=base, models=[req.served_name],
                                                  secret_ref=secret_ref, provider="vast", instance_id=iid)
                await self._update(did, profile_id=prof.id)
                await self._step(did, "register", "done", prof.id)

                await self._step(did, "smoke_stream", "running")
                ttft = await smoke_stream(c, base, headers, req.served_name)
                await self._step(did, "smoke_stream", "done", f"ttft_ms={ttft:.0f}")
                await self._step(did, "smoke_tools", "running")
                tool_ok = await smoke_tools(c, base, headers, req.served_name)
                await self._step(did, "smoke_tools", "done" if tool_ok else "warning",
                                 "tool call returned" if tool_ok else "model did not emit a tool call")
            await self._step(did, "ready", "done")
        except asyncio.CancelledError:
            await self._step(did, "cancelled", "failed", "cancelled by user; instance kept for inspection")
            raise
        except Exception as e:
            log.warning("deployment %s failed: %s", did, e)
            await self._update(did, error=str(e)[:500])
            await self._step(did, "error", "failed", str(e))


async def smoke_stream(c: httpx.AsyncClient, base: str, headers: dict[str, str], model: str) -> float:
    t0 = time.perf_counter()
    body = {"model": model, "stream": True, "max_tokens": 16,
            "messages": [{"role": "user", "content": "Reply with the single word OK."}]}
    async with c.stream("POST", f"{base}/chat/completions", headers=headers, json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if line.startswith("data:"):
                return (time.perf_counter() - t0) * 1000
    raise RuntimeError("no SSE data received")


async def smoke_tools(c: httpx.AsyncClient, base: str, headers: dict[str, str], model: str) -> bool:
    body = {"model": model, "max_tokens": 128,
            "messages": [{"role": "user", "content": "What is the weather in Vienna? Use the tool."}],
            "tools": [{"type": "function", "function": {
                "name": "get_weather", "description": "Get weather for a city",
                "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                               "required": ["city"]}}}]}
    r = await c.post(f"{base}/chat/completions", headers=headers, json=body, timeout=120)
    if r.status_code != 200:
        return False
    msg = (r.json().get("choices") or [{}])[0].get("message") or {}
    return bool(msg.get("tool_calls"))
