"""Project pipeline: import -> SHA-256 + classification -> read-only original -> static analysis -> evidence."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any

from xenarch.analysis.apk import analyze_apk
from xenarch.analysis.classify import classify, sha256_file
from xenarch.analysis.pe import analyze_pe
from xenarch.core.db import Database

MAX_IMPORT_BYTES = 2 * 1024**3
PROJECT_KINDS = {"android", "windows", "mixed"}


class PipelineError(RuntimeError):
    pass


def _safe_name(name: str) -> str:
    base = Path(name).name
    cleaned = "".join(c if c.isalnum() or c in "._-" else "_" for c in base)[:120]
    return cleaned or "artifact"


def static_analysis(path: Path, kind: dict[str, Any]) -> dict[str, Any]:
    t = kind.get("type")
    if t == "pe":
        return analyze_pe(path)
    if t == "apk":
        return analyze_apk(path)
    return {"observed": {}, "inferred": {}, "not_examined": [f"no built-in static analyzer for {kind.get('label')}"]}


class ProjectService:
    def __init__(self, db: Database, root: Path):
        self.db = db
        self.root = root

    async def create(self, name: str, kind: str, authorized: bool, notes: str = "") -> dict[str, Any]:
        if kind not in PROJECT_KINDS:
            raise PipelineError("invalid project kind")
        if not authorized:
            raise PipelineError("you must confirm that you own or are authorized to analyze these artifacts")
        pid = uuid.uuid4().hex[:10]
        for sub in ("original", "work", "generated", "reports", "quarantine-export"):
            (self.root / pid / sub).mkdir(parents=True, exist_ok=True)
        await self.db.execute("INSERT INTO projects (id, name, kind, authorized_by_user, created_at, notes)"
                              " VALUES (?,?,?,?,?,?)", (pid, name[:80], kind, 1, time.time(), notes[:2000]))
        await self.db.audit("user", "project.create", {"id": pid, "name": name, "kind": kind})
        return {"id": pid, "name": name, "kind": kind}

    async def list(self) -> list[dict[str, Any]]:
        projects = await self.db.fetchall("SELECT * FROM projects ORDER BY created_at DESC")
        for p in projects:
            p["artifacts"] = await self.db.fetchall(
                "SELECT id, filename, sha256, size, file_type, created_at FROM artifacts WHERE project_id=?", (p["id"],))
        return projects

    async def import_file(self, project_id: str, src: Path, original_name: str) -> dict[str, Any]:
        proj = await self.db.fetchone("SELECT * FROM projects WHERE id=?", (project_id,))
        if not proj:
            raise PipelineError("project not found")
        size = src.stat().st_size
        if size > MAX_IMPORT_BYTES:
            raise PipelineError("file too large")
        digest = await asyncio.to_thread(sha256_file, src)
        kind = await asyncio.to_thread(classify, src)
        aid = uuid.uuid4().hex[:10]
        dest = self.root / project_id / "original" / f"{digest[:16]}_{_safe_name(original_name)}"
        if not dest.exists():
            await asyncio.to_thread(shutil.copyfile, src, dest)
            os.chmod(dest, stat.S_IREAD)  # read-only original
        if await asyncio.to_thread(sha256_file, dest) != digest:
            raise PipelineError("hash mismatch after copy")
        try:
            analysis = await asyncio.to_thread(static_analysis, dest, kind)
        except Exception as e:
            analysis = {"observed": {}, "not_examined": [f"static analysis failed: {type(e).__name__}: {e}"[:300]]}
        record = {"classification": kind, "sha256": digest, "size": size, **analysis,
                  "provenance": {"imported_at": time.time(), "original_name": original_name,
                                 "label_legend": "observed = parsed from file; inferred = heuristic; "
                                                 "not_examined = explicitly not covered"}}
        await self.db.execute(
            "INSERT INTO artifacts (id, project_id, filename, sha256, size, file_type, stored_path, analysis,"
            " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (aid, project_id, _safe_name(original_name), digest, size, kind.get("label", "unknown"), str(dest),
             json.dumps(record, default=str), time.time()))
        report = self.root / project_id / "reports" / f"{aid}.json"
        report.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
        await self.db.audit("user", "artifact.import", {"project": project_id, "sha256": digest, "type": kind})
        return {"id": aid, "sha256": digest, "classification": kind, "analysis": record}

    async def artifact(self, aid: str) -> dict[str, Any] | None:
        r = await self.db.fetchone("SELECT * FROM artifacts WHERE id=?", (aid,))
        if r:
            r["analysis"] = json.loads(r["analysis"] or "{}")
            r.pop("stored_path", None)
        return r
