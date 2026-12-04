"""SQLite storage for non-confidential data. Secrets never go here (see xenarch.vault)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS server_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    base_url TEXT NOT NULL,
    models TEXT NOT NULL DEFAULT '[]',
    secret_ref TEXT,
    provider TEXT NOT NULL DEFAULT 'manual',
    instance_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_tokens (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    agent_id TEXT,
    allowed_profiles TEXT NOT NULL DEFAULT '[]',
    allowed_models TEXT NOT NULL DEFAULT '[]',
    expires_at REAL,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS inference_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    token_id TEXT,
    profile_id TEXT,
    model TEXT,
    route TEXT,
    status INTEGER,
    stream INTEGER,
    ttft_ms REAL,
    duration_ms REAL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    workdir TEXT NOT NULL,
    profile_id TEXT,
    model TEXT,
    instructions TEXT NOT NULL DEFAULT '',
    context_limit INTEGER,
    approval_mode TEXT NOT NULL DEFAULT 'default',
    allowed_mcps TEXT NOT NULL DEFAULT '[]',
    use_worktree INTEGER NOT NULL DEFAULT 0,
    project_id TEXT,
    runtime TEXT NOT NULL DEFAULT 'host',
    status TEXT NOT NULL DEFAULT 'stopped',
    session_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS budget_policies (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    scope_id TEXT,
    work_budget_usd REAL,
    max_hourly_usd REAL,
    max_runtime_hours REAL,
    min_provider_balance_usd REAL,
    auto_stop_authorized INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    UNIQUE(scope, scope_id)
);
CREATE TABLE IF NOT EXISTS cost_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,
    instance_id TEXT,
    project_id TEXT,
    kind TEXT NOT NULL,
    amount_usd REAL NOT NULL,
    estimated INTEGER NOT NULL DEFAULT 1,
    note TEXT
);
CREATE TABLE IF NOT EXISTS budget_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    scope TEXT NOT NULL,
    scope_id TEXT,
    threshold INTEGER NOT NULL,
    message TEXT NOT NULL,
    UNIQUE(scope, scope_id, threshold)
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    summary TEXT NOT NULL,
    cost_estimate_usd_per_hour REAL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT
);
CREATE TABLE IF NOT EXISTS instances (
    provider TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    project_id TEXT,
    label TEXT,
    imported INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL,
    last_seen REAL,
    last_status TEXT,
    last_dph REAL,
    snapshot TEXT,
    PRIMARY KEY (provider, instance_id)
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    authorized_by_user INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    file_type TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    analysis TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    command TEXT,
    args TEXT NOT NULL DEFAULT '[]',
    runtime TEXT NOT NULL DEFAULT 'host',
    read_only INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY,
    model_id TEXT NOT NULL,
    backend TEXT NOT NULL,
    offer_id TEXT,
    instance_id TEXT,
    profile_id TEXT,
    state TEXT NOT NULL,
    steps TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""


class Database:
    """Thin async wrapper around sqlite3 (single connection, serialized by a lock)."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- sync primitives (used inside to_thread) ---
    def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.rowcount

    def _fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def _transaction(self, statements: Iterable[tuple[str, Sequence[Any]]]) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for sql, params in statements:
                    self._conn.execute(sql, params)
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # --- async API ---
    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        return await asyncio.to_thread(self._execute, sql, params)

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._fetchall, sql, params)

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        rows = await self.fetchall(sql, params)
        return rows[0] if rows else None

    async def transaction(self, statements: list[tuple[str, Sequence[Any]]]) -> None:
        await asyncio.to_thread(self._transaction, statements)

    async def audit(self, actor: str, action: str, detail: dict[str, Any]) -> None:
        import time

        from xenarch.core.logging import redact

        await self.execute(
            "INSERT INTO audit_log (ts, actor, action, detail) VALUES (?,?,?,?)",
            (time.time(), actor, action, redact(json.dumps(detail, default=str))),
        )


def loads_list(value: str | None) -> list[Any]:
    if not value:
        return []
    try:
        v = json.loads(value)
    except json.JSONDecodeError:
        return []
    return v if isinstance(v, list) else []
