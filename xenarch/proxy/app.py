"""Local OpenAI-compatible inference proxy.

* Agents authenticate with revocable ``xna_`` tokens; upstream keys stay in the vault.
* Only allow-listed routes are forwarded, only to configured profile base URLs, redirects are
  never followed, and the request ``model`` must be permitted for the token.
* SSE streaming is passed through unchanged; TTFT / duration / usage are recorded.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from xenarch.core.config import Settings
from xenarch.core.db import Database
from xenarch.core.security import LocalOnlyMiddleware, bearer_from
from xenarch.proxy.profiles import ProfileStore, ServerProfile
from xenarch.proxy.tokens import AgentToken, TokenStore
from xenarch.vault.store import Vault, VaultError

log = logging.getLogger("xenarch.proxy")

ALLOWED_POST_ROUTES = {"chat/completions", "completions", "embeddings"}
MAX_BODY_BYTES = 16 * 1024 * 1024
_HOP_HEADERS = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding"}
_USAGE_RE = re.compile(rb'"usage"\s*:\s*(\{[^{}]*\})')


class RateLimiter:
    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.events[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True


def create_proxy_app(
    settings: Settings,
    db: Database,
    vault: Vault,
    *,
    extra_hosts: set[str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    tokens = TokenStore(db)
    profiles = ProfileStore(db)
    limiter = RateLimiter(settings.token_rate_per_minute)
    semaphores: dict[str, asyncio.Semaphore] = defaultdict(
        lambda: asyncio.Semaphore(settings.max_concurrency_per_profile)
    )
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.upstream_timeout_s, connect=settings.upstream_connect_timeout_s),
        follow_redirects=False,
        transport=transport,
        trust_env=False,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()

    app = FastAPI(title="Xenarch inference proxy", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    hosts = {f"127.0.0.1:{settings.proxy_port}", f"localhost:{settings.proxy_port}"} | (extra_hosts or set())
    app.add_middleware(LocalOnlyMiddleware, allowed_hosts=hosts, allowed_origins=set())

    async def authenticate(request: Request) -> AgentToken:
        tok = await tokens.validate(bearer_from(request))
        if tok is None:
            raise HTTPException(status_code=401, detail="invalid or revoked token")
        if not limiter.allow(tok.id):
            raise HTTPException(status_code=429, detail="rate limit exceeded")
        return tok

    async def record(**kw: object) -> None:
        try:
            await db.execute(
                "INSERT INTO inference_stats (ts, token_id, profile_id, model, route, status, stream, ttft_ms,"
                " duration_ms, prompt_tokens, completion_tokens) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), kw.get("token_id"), kw.get("profile_id"), kw.get("model"), kw.get("route"),
                 kw.get("status"), int(bool(kw.get("stream"))), kw.get("ttft_ms"), kw.get("duration_ms"),
                 kw.get("prompt_tokens"), kw.get("completion_tokens")),
            )
        except Exception:  # stats must never break inference
            log.exception("failed to record inference stats")

    def upstream_headers(profile: ServerProfile) -> dict[str, str]:
        headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
        if profile.secret_ref:
            try:
                key = vault.get(profile.secret_ref)
            except VaultError as e:
                raise HTTPException(status_code=502, detail=str(e)) from e
            if key is None:
                raise HTTPException(status_code=502, detail="upstream secret missing for profile")
            headers["authorization"] = f"Bearer {key}"
        return headers

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/xenarch/budget")
    async def agent_budget(request: Request) -> dict[str, object]:
        """Read-only, sanitized budget view for agents (no account data, no ids)."""
        await authenticate(request)
        from xenarch.budget.service import BudgetService

        return await BudgetService(db).agent_view()

    @app.get("/v1/models")
    async def list_models(request: Request) -> dict[str, object]:
        tok = await authenticate(request)
        data = []
        for p in await profiles.list():
            if not p.enabled:
                continue
            for m in p.models:
                if tok.permits(p.id, m):
                    data.append({"id": m, "object": "model", "owned_by": f"xenarch:{p.name}"})
        return {"object": "list", "data": data}

    @app.post("/v1/{route:path}")
    async def forward(route: str, request: Request) -> Response:
        if route not in ALLOWED_POST_ROUTES:
            raise HTTPException(status_code=404, detail="route not allowed")
        tok = await authenticate(request)
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="request too large")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail="invalid JSON") from e
        if not isinstance(payload, dict) or not isinstance(payload.get("model"), str):
            raise HTTPException(status_code=400, detail="model is required")
        model = payload["model"]
        profile = await profiles.resolve(model, tok.allowed_profiles)
        if profile is None or not tok.permits(profile.id, model):
            raise HTTPException(status_code=403, detail="model not permitted for this token")
        stream = bool(payload.get("stream"))
        url = f"{profile.base_url}/{route}"
        headers = upstream_headers(profile)
        sem = semaphores[profile.id]
        started = time.perf_counter()
        meta = {"token_id": tok.id, "profile_id": profile.id, "model": model, "route": route, "stream": stream}

        await sem.acquire()
        try:
            req = client.build_request("POST", url, content=body, headers=headers)
            upstream = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            sem.release()
            await record(**meta, status=502, duration_ms=(time.perf_counter() - started) * 1000)
            log.warning("upstream error for profile %s: %s", profile.name, type(e).__name__)
            return JSONResponse({"error": {"message": "upstream unreachable", "type": type(e).__name__}},
                                status_code=502)

        if upstream.is_redirect:
            await upstream.aclose()
            sem.release()
            await record(**meta, status=502)
            return JSONResponse({"error": {"message": "upstream redirect refused"}}, status_code=502)

        resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in _HOP_HEADERS
                        and k.lower() not in ("set-cookie", "server")}

        if not stream:
            try:
                content = await upstream.aread()
            finally:
                await upstream.aclose()
                sem.release()
            pt = ct = None
            try:
                usage = json.loads(content).get("usage") or {}
                pt, ct = usage.get("prompt_tokens"), usage.get("completion_tokens")
            except (ValueError, AttributeError):
                pass
            dur = (time.perf_counter() - started) * 1000
            await record(**meta, status=upstream.status_code, ttft_ms=dur, duration_ms=dur,
                         prompt_tokens=pt, completion_tokens=ct)
            return Response(content, status_code=upstream.status_code, headers=resp_headers)

        async def relay() -> AsyncIterator[bytes]:
            ttft: float | None = None
            tail = b""
            try:
                async for chunk in upstream.aiter_bytes():  # decoded; content-encoding is dropped
                    if ttft is None:
                        ttft = (time.perf_counter() - started) * 1000
                    tail = (tail + chunk)[-8192:]
                    yield chunk
            finally:
                await upstream.aclose()
                sem.release()
                pt = ct = None
                matches = list(_USAGE_RE.finditer(tail))
                m = matches[-1] if matches else None
                if m is not None:
                    try:
                        u = json.loads(m.group(1))
                        pt, ct = u.get("prompt_tokens"), u.get("completion_tokens")
                    except ValueError:
                        pass
                await record(**meta, status=upstream.status_code, ttft_ms=ttft,
                             duration_ms=(time.perf_counter() - started) * 1000,
                             prompt_tokens=pt, completion_tokens=ct)

        return StreamingResponse(relay(), status_code=upstream.status_code, headers=resp_headers,
                                 media_type=upstream.headers.get("content-type", "text/event-stream"))

    return app
