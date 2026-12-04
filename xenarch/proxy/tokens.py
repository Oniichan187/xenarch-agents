"""Scoped, revocable local agent tokens for the inference proxy."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass

from xenarch.core.db import Database, loads_list
from xenarch.core.security import AGENT_TOKEN_PREFIX, hash_token, new_token


@dataclass(frozen=True)
class AgentToken:
    id: str
    label: str
    agent_id: str | None
    allowed_profiles: list[str]
    allowed_models: list[str]
    expires_at: float | None

    def permits(self, profile_id: str, model: str) -> bool:
        if self.allowed_profiles and profile_id not in self.allowed_profiles:
            return False
        if self.allowed_models and model not in self.allowed_models:
            return False
        return True


class TokenStore:
    def __init__(self, db: Database):
        self.db = db

    async def issue(
        self,
        label: str,
        *,
        agent_id: str | None = None,
        allowed_profiles: list[str] | None = None,
        allowed_models: list[str] | None = None,
        ttl_seconds: float | None = 12 * 3600,
    ) -> tuple[str, str]:
        token = new_token(AGENT_TOKEN_PREFIX)
        tid = uuid.uuid4().hex
        now = time.time()
        await self.db.execute(
            "INSERT INTO agent_tokens (id, token_hash, label, agent_id, allowed_profiles, allowed_models,"
            " expires_at, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                tid,
                hash_token(token),
                label,
                agent_id,
                json.dumps(allowed_profiles or []),
                json.dumps(allowed_models or []),
                now + ttl_seconds if ttl_seconds else None,
                now,
            ),
        )
        return tid, token

    async def validate(self, token: str) -> AgentToken | None:
        if not token.startswith(AGENT_TOKEN_PREFIX):
            return None
        row = await self.db.fetchone(
            "SELECT * FROM agent_tokens WHERE token_hash=? AND revoked=0", (hash_token(token),)
        )
        if row is None:
            return None
        if row["expires_at"] is not None and row["expires_at"] < time.time():
            return None
        return AgentToken(
            id=row["id"],
            label=row["label"],
            agent_id=row["agent_id"],
            allowed_profiles=loads_list(row["allowed_profiles"]),
            allowed_models=loads_list(row["allowed_models"]),
            expires_at=row["expires_at"],
        )

    async def revoke(self, token_id: str) -> bool:
        return await self.db.execute("UPDATE agent_tokens SET revoked=1 WHERE id=?", (token_id,)) > 0

    async def revoke_for_agent(self, agent_id: str) -> int:
        return await self.db.execute("UPDATE agent_tokens SET revoked=1 WHERE agent_id=?", (agent_id,))

    async def list(self) -> list[dict[str, object]]:
        rows = await self.db.fetchall(
            "SELECT id, label, agent_id, allowed_profiles, allowed_models, expires_at, revoked, created_at"
            " FROM agent_tokens ORDER BY created_at DESC LIMIT 500"
        )
        for r in rows:
            r["allowed_profiles"] = loads_list(r["allowed_profiles"])  # type: ignore[arg-type]
            r["allowed_models"] = loads_list(r["allowed_models"])  # type: ignore[arg-type]
        return rows
