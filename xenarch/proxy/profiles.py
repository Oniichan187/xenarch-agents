"""Server profiles: an upstream OpenAI-compatible endpoint + exposed models + vault secret ref."""

from __future__ import annotations

import builtins
import json
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from xenarch.core.db import Database, loads_list


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class ServerProfile:
    id: str
    name: str
    base_url: str
    models: list[str]
    secret_ref: str | None
    provider: str
    instance_id: str | None
    enabled: bool

    def public(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "models": self.models,
            "has_secret": self.secret_ref is not None,
            "provider": self.provider,
            "instance_id": self.instance_id,
            "enabled": self.enabled,
        }


def validate_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http"):
        raise ProfileError("base_url must be http(s)")
    if not parts.hostname:
        raise ProfileError("base_url needs a host")
    if parts.username or parts.password:
        raise ProfileError("credentials in URL are not allowed; store the key in the vault")
    if parts.query or parts.fragment:
        raise ProfileError("base_url must not contain query or fragment")
    if parts.scheme == "http" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ProfileError("plain http is only allowed for loopback (e.g. SSH tunnels)")
    return url


def _row(r: dict[str, object]) -> ServerProfile:
    return ServerProfile(
        id=str(r["id"]),
        name=str(r["name"]),
        base_url=str(r["base_url"]),
        models=[str(m) for m in loads_list(r["models"])],  # type: ignore[arg-type]
        secret_ref=r["secret_ref"] if r["secret_ref"] else None,  # type: ignore[arg-type]
        provider=str(r["provider"]),
        instance_id=r["instance_id"] if r["instance_id"] else None,  # type: ignore[arg-type]
        enabled=bool(r["enabled"]),
    )


class ProfileStore:
    def __init__(self, db: Database):
        self.db = db

    async def list(self) -> list[ServerProfile]:
        return [_row(r) for r in await self.db.fetchall("SELECT * FROM server_profiles ORDER BY name")]

    async def get(self, pid: str) -> ServerProfile | None:
        r = await self.db.fetchone("SELECT * FROM server_profiles WHERE id=?", (pid,))
        return _row(r) if r else None

    async def upsert(
        self,
        *,
        name: str,
        base_url: str,
        models: builtins.list[str],
        secret_ref: str | None,
        provider: str = "manual",
        instance_id: str | None = None,
        enabled: bool = True,
        pid: str | None = None,
    ) -> ServerProfile:
        base_url = validate_base_url(base_url)
        models = [m.strip() for m in models if m.strip()]
        if not models:
            raise ProfileError("at least one model name is required")
        if pid is None:
            pid = uuid.uuid4().hex[:12]
            await self.db.execute(
                "INSERT INTO server_profiles (id, name, base_url, models, secret_ref, provider, instance_id,"
                " enabled, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (pid, name, base_url, json.dumps(models), secret_ref, provider, instance_id, int(enabled),
                 time.time()),
            )
        else:
            n = await self.db.execute(
                "UPDATE server_profiles SET name=?, base_url=?, models=?, secret_ref=?, provider=?,"
                " instance_id=?, enabled=? WHERE id=?",
                (name, base_url, json.dumps(models), secret_ref, provider, instance_id, int(enabled), pid),
            )
            if n == 0:
                raise ProfileError("profile not found")
        p = await self.get(pid)
        assert p is not None
        return p

    async def delete(self, pid: str) -> bool:
        return await self.db.execute("DELETE FROM server_profiles WHERE id=?", (pid,)) > 0

    async def resolve(self, model: str, allowed: builtins.list[str]) -> ServerProfile | None:
        for p in await self.list():
            if not p.enabled or model not in p.models:
                continue
            if allowed and p.id not in allowed:
                continue
            return p
        return None
