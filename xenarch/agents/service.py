"""Agent definitions (CRUD) and launch ticket generation."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from xenarch.agents.roles import ROLES
from xenarch.core.db import Database, loads_list

APPROVAL_MODES = {"plan", "default", "auto-edit", "auto", "yolo"}
RUNTIMES = {"host", "guest"}
_NAME_RE = re.compile(r"^[\w .\-]{1,48}$")


class AgentError(ValueError):
    pass


@dataclass
class AgentSpec:
    name: str
    role: str
    workdir: str
    profile_id: str | None = None
    model: str | None = None
    instructions: str = ""
    context_limit: int | None = None
    approval_mode: str = "default"
    allowed_mcps: list[str] = field(default_factory=list)
    use_worktree: bool = False
    project_id: str | None = None
    runtime: str = "host"

    def validate(self) -> None:
        if not _NAME_RE.match(self.name):
            raise AgentError("name: 1-48 chars, letters/digits/space/._-")
        if self.role not in ROLES:
            raise AgentError(f"unknown role {self.role}")
        if self.approval_mode not in APPROVAL_MODES:
            raise AgentError("invalid approval mode")
        if self.runtime not in RUNTIMES:
            raise AgentError("invalid runtime")
        if self.approval_mode == "yolo" and self.runtime == "host":
            raise AgentError("yolo mode is only allowed for agents running in an isolated guest VM")
        if self.context_limit is not None and not (1024 <= self.context_limit <= 4_000_000):
            raise AgentError("context_limit out of range")
        if self.runtime == "host":
            p = Path(self.workdir)
            if not p.is_absolute():
                raise AgentError("workdir must be an absolute path")


def _row(r: dict[str, Any]) -> dict[str, Any]:
    r = dict(r)
    r["allowed_mcps"] = loads_list(r["allowed_mcps"])
    r["use_worktree"] = bool(r["use_worktree"])
    return r


class AgentService:
    def __init__(self, db: Database):
        self.db = db

    async def list(self) -> list[dict[str, Any]]:
        return [_row(r) for r in await self.db.fetchall("SELECT * FROM agents ORDER BY created_at")]

    async def get(self, aid: str) -> dict[str, Any] | None:
        r = await self.db.fetchone("SELECT * FROM agents WHERE id=?", (aid,))
        return _row(r) if r else None

    async def create(self, spec: AgentSpec) -> dict[str, Any]:
        spec.validate()
        if not spec.instructions:
            spec.instructions = ROLES[spec.role]["instructions"]
        aid = uuid.uuid4().hex[:10]
        now = time.time()
        await self.db.execute(
            "INSERT INTO agents (id, name, role, workdir, profile_id, model, instructions, context_limit,"
            " approval_mode, allowed_mcps, use_worktree, project_id, runtime, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (aid, spec.name, spec.role, spec.workdir, spec.profile_id, spec.model, spec.instructions,
             spec.context_limit, spec.approval_mode, json.dumps(spec.allowed_mcps), int(spec.use_worktree),
             spec.project_id, spec.runtime, "stopped", now, now),
        )
        a = await self.get(aid)
        assert a
        return a

    async def update(self, aid: str, spec: AgentSpec) -> dict[str, Any]:
        spec.validate()
        n = await self.db.execute(
            "UPDATE agents SET name=?, role=?, workdir=?, profile_id=?, model=?, instructions=?, context_limit=?,"
            " approval_mode=?, allowed_mcps=?, use_worktree=?, project_id=?, runtime=?, updated_at=? WHERE id=?",
            (spec.name, spec.role, spec.workdir, spec.profile_id, spec.model, spec.instructions, spec.context_limit,
             spec.approval_mode, json.dumps(spec.allowed_mcps), int(spec.use_worktree), spec.project_id,
             spec.runtime, time.time(), aid),
        )
        if not n:
            raise AgentError("agent not found")
        a = await self.get(aid)
        assert a
        return a

    async def duplicate(self, aid: str) -> dict[str, Any]:
        a = await self.get(aid)
        if not a:
            raise AgentError("agent not found")
        spec = AgentSpec(name=(a["name"] + " copy")[:48], role=a["role"], workdir=a["workdir"],
                         profile_id=a["profile_id"], model=a["model"], instructions=a["instructions"],
                         context_limit=a["context_limit"], approval_mode=a["approval_mode"],
                         allowed_mcps=a["allowed_mcps"], use_worktree=a["use_worktree"],
                         project_id=a["project_id"], runtime=a["runtime"])
        return await self.create(spec)

    async def delete(self, aid: str) -> bool:
        return await self.db.execute("DELETE FROM agents WHERE id=?", (aid,)) > 0

    async def set_status(self, aid: str, status: str, session_id: str | None = None) -> None:
        await self.db.execute("UPDATE agents SET status=?, session_id=COALESCE(?, session_id), updated_at=?"
                              " WHERE id=?", (status, session_id, time.time(), aid))
