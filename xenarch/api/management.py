"""Management API (loopback only, bearer-authenticated, Host/Origin checked).

Administrative and paid operations live here — never in the inference proxy. Paid / destructive
provider actions use a two-phase flow (prepare -> confirm with PIN) enforced server-side.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from xenarch import __version__
from xenarch.agents.roles import ROLES
from xenarch.agents.service import AgentError, AgentSpec
from xenarch.analysis.pipeline import PipelineError
from xenarch.api.state import VAST_KEY_REF, AppState
from xenarch.budget.service import BudgetError, Policy
from xenarch.core.logging import redact
from xenarch.core.security import (
    LocalOnlyMiddleware,
    bearer_from,
    hash_pin,
    hash_token,
    loopback_hosts,
    loopback_origins,
    verify_pin,
)
from xenarch.models.deploy import BACKEND_IMAGES, DeployRequest
from xenarch.models.estimate import FORMAT_BACKENDS, QUANT_BITS, ModelShape, estimate_vram
from xenarch.models.hub import HubError, model_info
from xenarch.providers.base import PROVIDER_CATALOG, LaunchSpec, OfferFilter, ProviderError
from xenarch.proxy.profiles import ProfileError
from xenarch.sandbox.hyperv import PROFILES as VM_PROFILES
from xenarch.sandbox.hyperv import HyperVError, VmRequest, host_readiness
from xenarch.vault.store import SecretKind, VaultError

log = logging.getLogger("xenarch.mgmt")
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
PIN_KINDS = {"rent", "start", "destroy", "deploy"}


# ---------- request models ----------
class SecretIn(BaseModel):
    kind: SecretKind
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,40}$")
    value: str = Field(min_length=1, max_length=8192)
    pin: str


class PinIn(BaseModel):
    new_pin: str = Field(min_length=6, max_length=128)
    old_pin: str | None = None


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    base_url: str
    models: list[str]
    secret_ref: str | None = None
    enabled: bool = True


class TokenIn(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    allowed_profiles: list[str] = []
    allowed_models: list[str] = []
    ttl_hours: float = Field(default=12, gt=0, le=24 * 90)


class AgentIn(BaseModel):
    name: str
    role: str
    workdir: str
    profile_id: str | None = None
    model: str | None = None
    instructions: str = ""
    context_limit: int | None = None
    approval_mode: str = "default"
    allowed_mcps: list[str] = []
    use_worktree: bool = False
    project_id: str | None = None
    runtime: Literal["host", "guest"] = "host"


class LaunchIn(BaseModel):
    agent_ids: list[str] = Field(min_length=1, max_length=16)
    resume: bool = False


class PrepareIn(BaseModel):
    kind: Literal["rent", "start", "stop", "reboot", "destroy"]
    offer_id: str | None = None
    instance_id: str | None = None
    rent_type: str = "on-demand"
    project_id: str | None = None
    image: str | None = None
    disk_gb: float = Field(default=40, ge=8, le=4000)
    label: str = "xenarch"
    onstart: str | None = None
    expected_hours: float | None = None


class ConfirmIn(BaseModel):
    pin: str | None = None
    confirm_text: str | None = None


class PolicyIn(BaseModel):
    scope: Literal["global", "project", "instance"]
    scope_id: str | None = None
    work_budget_usd: float | None = None
    max_hourly_usd: float | None = None
    max_runtime_hours: float | None = None
    min_provider_balance_usd: float | None = None
    auto_stop_authorized: bool = False
    pin: str


class EstimateIn(BaseModel):
    params_b: float = Field(gt=0, le=4000)
    quant: str
    context: int = Field(ge=512, le=4_000_000)
    parallel: int = Field(default=1, ge=1, le=256)
    kv_type: str = "fp16"
    num_gpus: int = Field(default=1, ge=1, le=16)
    gpu_ram_gb: float | None = None
    backend: str = "llama.cpp"
    layers: int | None = None
    kv_heads: int | None = None
    head_dim: int | None = None
    max_context: int | None = None


class DeployIn(BaseModel):
    offer_id: str
    model_id: str = Field(pattern=r"^[\w.\-/:]{3,160}$")
    served_name: str = Field(pattern=r"^[\w.\-:/]{1,96}$")
    backend: Literal["llama.cpp", "vllm"]
    context: int = Field(ge=512, le=1_048_576)
    parallel: int = Field(default=1, ge=1, le=64)
    disk_gb: float = Field(default=80, ge=16, le=4000)
    tool_call_parser: str = Field(default="hermes", pattern=r"^[\w\-]{1,32}$")
    image: str | None = None
    project_id: str | None = None


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["android", "windows", "mixed"]
    authorized: bool
    notes: str = ""


class VmIn(BaseModel):
    name: str
    zone: Literal["agent", "lab"]
    profile: Literal["light", "medium", "large"]
    base_vhdx: str
    linux: bool = True


class VmOpIn(BaseModel):
    op: Literal["start", "stop", "checkpoint", "restore", "remove"]
    checkpoint: str | None = None
    force: bool = False
    delete_disks: bool = False
    confirm_text: str | None = None


class McpReviewIn(BaseModel):
    command: str
    args: list[str] = []
    notes: str
    pin: str


def _err(e: Exception, code: int = 400) -> HTTPException:
    return HTTPException(status_code=code, detail=str(e))


def create_management_app(state: AppState) -> FastAPI:
    s = state.settings
    app = FastAPI(title="Xenarch management", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.add_middleware(LocalOnlyMiddleware, allowed_hosts=loopback_hosts(s.management_port),
                       allowed_origins=loopback_origins(s.management_port))
    app.state.x = state

    @app.exception_handler(VaultError)
    async def vault_error(_request: Request, exc: VaultError) -> JSONResponse:
        # e.g. VaultUnreadable after a service account password reset: explain instead of a bare 500.
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    async def require_admin(request: Request) -> None:
        if not hmac.compare_digest(hash_token(bearer_from(request)), state.management_token_hash):
            raise HTTPException(status_code=401, detail="invalid management token")

    async def require_launcher(request: Request) -> None:
        if not hmac.compare_digest(hash_token(bearer_from(request)), state.launcher_token_hash):
            raise HTTPException(status_code=401, detail="invalid launcher token")

    async def check_pin(pin: str | None) -> None:
        row = await state.db.fetchone("SELECT value FROM meta WHERE key='pin_hash'")
        if not row:
            raise HTTPException(status_code=428, detail="set a confirmation PIN first (Settings)")
        if not pin or not verify_pin(pin, row["value"]):
            await state.db.audit("user", "pin.failed", {})
            raise HTTPException(status_code=403, detail="wrong PIN")

    api = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])
    launcher = APIRouter(prefix="/api/launcher", dependencies=[Depends(require_launcher)])

    # ---------- status / dashboard ----------
    async def inference_stats() -> dict[str, Any]:
        since = time.time() - 3600
        rows = await state.db.fetchall(
            "SELECT model, COUNT(*) AS requests, AVG(ttft_ms) AS avg_ttft_ms,"
            " SUM(completion_tokens) AS completion_tokens, SUM(duration_ms) AS duration_ms,"
            " SUM(CASE WHEN status>=400 THEN 1 ELSE 0 END) AS errors"
            " FROM inference_stats WHERE ts>=? GROUP BY model", (since,))
        for r in rows:
            ct, dur = r["completion_tokens"], r["duration_ms"]
            r["tokens_per_s"] = round(ct / (dur / 1000), 2) if ct and dur else None
        return {"window": "last 60 minutes", "per_model": rows,
                "queue": "not observable from the management process (proxy enforces per-profile concurrency)"}

    @api.get("/status")
    async def status() -> dict[str, Any]:
        instances = await state.db.fetchall("SELECT * FROM instances ORDER BY last_seen DESC")
        for i in instances:
            i["snapshot"] = json.loads(i["snapshot"]) if i["snapshot"] else None
            i["stale"] = i["last_seen"] is None or time.time() - i["last_seen"] > 180
        pin = await state.db.fetchone("SELECT 1 FROM meta WHERE key='pin_hash'")
        return {
            "version": __version__,
            "isolation": state.vault.status.as_dict(),
            "pin_set": bool(pin),
            "vast_configured": state.vault.has(VAST_KEY_REF),
            "account": state.last_account,
            "poll_error": state.last_poll_error,
            "instances": instances,
            "agents": await state.agents.list(),
            "sessions": state.sessions,
            "launcher_online": time.time() - state.launcher_last_seen < 15,
            "budget": await state.budget.summary(),
            "inference": await inference_stats(),
            "profiles": [p.public() for p in await state.profiles.list()],
            "mcp": [{"id": m["id"], "name": m["name"], "status": m["status"], "enabled": m["enabled"]}
                    for m in await state.mcp.list()],
        }

    # ---------- security ----------
    @api.post("/security/pin")
    async def set_pin(body: PinIn) -> dict[str, bool]:
        row = await state.db.fetchone("SELECT value FROM meta WHERE key='pin_hash'")
        if row and not (body.old_pin and verify_pin(body.old_pin, row["value"])):
            raise HTTPException(status_code=403, detail="old PIN required")
        await state.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('pin_hash', ?)",
                               (hash_pin(body.new_pin),))
        await state.db.audit("user", "pin.set", {})
        return {"ok": True}

    @api.get("/secrets")
    async def list_secrets() -> dict[str, Any]:
        return {"secrets": state.vault.list_refs(), "isolation": state.vault.status.as_dict()}

    @api.post("/secrets")
    async def put_secret(body: SecretIn) -> dict[str, str]:
        await check_pin(body.pin)
        try:
            ref = state.vault.put(body.kind, body.id, body.value)
        except VaultError as e:
            raise _err(e, 409) from e
        await state.db.audit("user", "secret.put", {"ref": ref})
        return {"ref": ref}

    @api.delete("/secrets/{ref}")
    async def delete_secret(ref: str, pin: str) -> dict[str, bool]:
        await check_pin(pin)
        try:
            ok = state.vault.delete(ref)
        except VaultError as e:
            raise _err(e) from e
        await state.db.audit("user", "secret.delete", {"ref": ref})
        return {"ok": ok}

    # ---------- server profiles & agent tokens ----------
    @api.get("/profiles")
    async def list_profiles() -> list[dict[str, object]]:
        return [p.public() for p in await state.profiles.list()]

    @api.post("/profiles")
    async def create_profile(body: ProfileIn) -> dict[str, object]:
        try:
            p = await state.profiles.upsert(name=body.name, base_url=body.base_url, models=body.models,
                                            secret_ref=body.secret_ref, enabled=body.enabled)
        except ProfileError as e:
            raise _err(e) from e
        await state.db.audit("user", "profile.create", p.public())
        return p.public()

    @api.put("/profiles/{pid}")
    async def update_profile(pid: str, body: ProfileIn) -> dict[str, object]:
        old = await state.profiles.get(pid)
        if not old:
            raise HTTPException(404)
        try:
            p = await state.profiles.upsert(pid=pid, name=body.name, base_url=body.base_url, models=body.models,
                                            secret_ref=body.secret_ref, enabled=body.enabled,
                                            provider=old.provider, instance_id=old.instance_id)
        except ProfileError as e:
            raise _err(e) from e
        await state.db.audit("user", "profile.update", p.public())
        return p.public()

    @api.delete("/profiles/{pid}")
    async def delete_profile(pid: str) -> dict[str, bool]:
        return {"ok": await state.profiles.delete(pid)}

    @api.post("/profiles/{pid}/test")
    async def test_profile(pid: str) -> dict[str, Any]:
        p = await state.profiles.get(pid)
        if not p:
            raise HTTPException(404)
        headers = {}
        if p.secret_ref:
            key = state.vault.get(p.secret_ref)
            if key:
                headers["Authorization"] = f"Bearer {key}"
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as c:
                r = await c.get(f"{p.base_url}/models", headers=headers)
            models = [m.get("id") for m in r.json().get("data", [])] if r.status_code == 200 else []
            missing = [m for m in p.models if models and m not in models]
            return {"ok": r.status_code == 200, "status": r.status_code,
                    "latency_ms": round((time.perf_counter() - t0) * 1000),
                    "upstream_models": models, "configured_but_missing": missing}
        except (httpx.HTTPError, ValueError) as e:
            return {"ok": False, "error": type(e).__name__}

    @api.get("/tokens")
    async def list_tokens() -> list[dict[str, object]]:
        return await state.tokens.list()

    @api.post("/tokens")
    async def issue_token(body: TokenIn) -> dict[str, str]:
        tid, token = await state.tokens.issue(body.label, allowed_profiles=body.allowed_profiles,
                                              allowed_models=body.allowed_models, ttl_seconds=body.ttl_hours * 3600)
        await state.db.audit("user", "token.issue", {"id": tid, "label": body.label})
        return {"id": tid, "token": token, "note": "Shown once. Use it as OPENAI_API_KEY against the local proxy."}

    @api.delete("/tokens/{tid}")
    async def revoke_token(tid: str) -> dict[str, bool]:
        await state.db.audit("user", "token.revoke", {"id": tid})
        return {"ok": await state.tokens.revoke(tid)}

    # ---------- providers ----------
    @api.get("/providers")
    async def providers() -> list[dict[str, str]]:
        return PROVIDER_CATALOG

    @api.get("/vast/account")
    async def vast_account() -> dict[str, Any]:
        try:
            acc = asdict(await state.vast.account())
        except ProviderError as e:
            raise _err(e, e.status or 502) from e
        state.last_account = {**acc, "fetched_at": time.time()}
        return state.last_account

    @api.post("/vast/offers")
    async def vast_offers(f: dict[str, Any]) -> dict[str, Any]:
        unknown = sorted(set(f) - set(OfferFilter.__dataclass_fields__))
        if unknown:  # never drop a filter silently: the user would see unfiltered (wrong) offers
            raise HTTPException(400, f"unknown filter field(s) {unknown}; valid: {sorted(OfferFilter.__dataclass_fields__)}")
        try:
            flt = OfferFilter(**f)
            offers = await state.vast.search_offers(flt)
        except (TypeError, ValueError) as e:
            raise _err(e) from e
        except ProviderError as e:
            raise _err(e, e.status or 502) from e
        return {"offers": [o.public() for o in offers], "fetched_at": time.time(),
                "note": "Prices are provider quotes at fetch time; offers can disappear before rental."}

    @api.get("/vast/instances")
    async def vast_instances() -> dict[str, Any]:
        try:
            inst = await state.vast.list_instances()
        except ProviderError as e:
            raise _err(e, e.status or 502) from e
        known = {r["instance_id"] for r in await state.db.fetchall("SELECT instance_id FROM instances")}
        return {"instances": [{**i.public(), "tracked": i.instance_id in known} for i in inst]}

    @api.post("/vast/instances/{iid}/import")
    async def import_instance(iid: str, project_id: str | None = None) -> dict[str, bool]:
        await state.db.execute(
            "INSERT OR IGNORE INTO instances (provider, instance_id, project_id, imported, first_seen)"
            " VALUES ('vast', ?, ?, 1, ?)", (iid, project_id, time.time()))
        await state.db.audit("user", "instance.import", {"id": iid})
        return {"ok": True}

    @api.get("/vast/instances/{iid}/logs")
    async def instance_logs(iid: str, tail: int = 200) -> dict[str, str]:
        try:
            return {"logs": redact(await state.vast.instance_logs(iid, tail))}
        except ProviderError as e:
            raise _err(e, e.status or 502) from e

    # ---------- paid / destructive actions ----------
    @api.post("/actions/prepare")
    async def prepare(body: PrepareIn) -> dict[str, Any]:
        balance = (state.last_account or {}).get("balance_usd")
        decision = None
        if body.kind == "rent":
            if not body.offer_id or not body.image:
                raise HTTPException(400, "offer_id and image required")
            try:
                offer = await state.vast.get_offer(body.offer_id, body.rent_type)
            except ProviderError as e:
                raise _err(e, e.status or 502) from e
            if offer is None:
                raise HTTPException(410, "offer no longer available")
            dph: float | None = offer.dph_total
            decision = await state.budget.evaluate_rent(dph=offer.dph_total, project_id=body.project_id,
                                                        provider_balance=balance, expected_hours=body.expected_hours)
            storage = (offer.storage_cost_per_gb_month or 0) * body.disk_gb / 730
            summary = (f"Rent {offer.num_gpus}x {offer.gpu_name} ({offer.total_vram_gb} GB VRAM), offer "
                       f"{offer.offer_id}, at {offer.dph_total:.3f} $/h. Storage ≈ {storage:.4f} $/h for "
                       f"{body.disk_gb:.0f} GB (also billed while stopped). Bandwidth billed separately: down "
                       f"{offer.inet_down_cost_per_gb or 0} $/GB, up {offer.inet_up_cost_per_gb or 0} $/GB.")
        else:
            if not body.instance_id:
                raise HTTPException(400, "instance_id required")
            row = await state.db.fetchone("SELECT last_dph FROM instances WHERE instance_id=?", (body.instance_id,))
            dph = row["last_dph"] if row else None
            if body.kind == "start":
                decision = await state.budget.evaluate_rent(dph=dph or 0, project_id=body.project_id,
                                                            provider_balance=balance)
            summary = {
                "start": f"Start instance {body.instance_id} (resumes compute billing ≈ {dph or 0:.3f} $/h)",
                "stop": f"Stop instance {body.instance_id} (compute billing stops; storage fees continue)",
                "reboot": f"Reboot instance {body.instance_id}",
                "destroy": f"DESTROY instance {body.instance_id}: all data on it is deleted irreversibly",
            }[body.kind]
        if decision is not None and not decision.allowed:
            return {"allowed": False, "decision": decision.as_dict(), "summary": summary}
        action = await state.actions.prepare(body.kind, body.model_dump(), summary, dph)
        return {"allowed": True, **action, "decision": decision.as_dict() if decision else None,
                "requires_pin": body.kind in PIN_KINDS,
                "requires_confirm_text": body.instance_id if body.kind == "destroy" else None}

    async def execute_action(kind: str, p: dict[str, Any], quoted_dph: float | None) -> dict[str, Any]:
        if kind in ("rent", "deploy"):
            balance = (state.last_account or {}).get("balance_usd")
            offer = await state.vast.get_offer(p["offer_id"], p.get("rent_type", "on-demand"))
            if offer is None:
                raise ProviderError("offer no longer available", status=410)
            if quoted_dph is not None and offer.dph_total > quoted_dph * 1.02:
                raise ProviderError("price increased since the quote; prepare again", status=409)
            d = await state.budget.evaluate_rent(dph=offer.dph_total, project_id=p.get("project_id"),
                                                 provider_balance=balance)
            if not d.allowed:
                raise BudgetError("; ".join(d.reasons))
        if kind == "rent":
            iid = await state.vast.create_instance(p["offer_id"], LaunchSpec(
                image=p["image"], disk_gb=p["disk_gb"], label=p["label"], onstart=p.get("onstart"),
                runtype="ssh_direc ssh_proxy"))
            await state.db.execute(
                "INSERT OR IGNORE INTO instances (provider, instance_id, project_id, label, first_seen)"
                " VALUES ('vast', ?, ?, ?, ?)", (iid, p.get("project_id"), p["label"], time.time()))
            return {"instance_id": iid}
        if kind == "deploy":
            req = DeployRequest(**p["deploy"])
            did = await state.deployer.create(req, p["offer_id"])
            state.deployer.start(did, req, p["offer_id"])
            return {"deployment_id": did}
        ops = {"start": state.vast.start_instance, "stop": state.vast.stop_instance,
               "reboot": state.vast.reboot_instance, "destroy": state.vast.destroy_instance}
        if kind not in ops:
            raise BudgetError("unsupported action")
        await ops[kind](p["instance_id"])
        return {"ok": True}

    @api.post("/actions/{aid}/confirm")
    async def confirm(aid: str, body: ConfirmIn) -> dict[str, Any]:
        row = await state.db.fetchone("SELECT kind, payload FROM pending_actions WHERE id=?", (aid,))
        if not row:
            raise HTTPException(404)
        kind = row["kind"]
        payload = json.loads(row["payload"])
        if kind in PIN_KINDS:
            await check_pin(body.pin)
        if kind == "destroy" and body.confirm_text != payload.get("instance_id"):
            raise HTTPException(400, "type the instance id to confirm data deletion")
        async with state.budget.lock:  # serializes concurrent paid actions + budget re-check
            try:
                act = await state.actions.claim(aid)
            except BudgetError as e:
                raise _err(e, 409) from e
            try:
                result = await execute_action(kind, act["payload"], act["cost_estimate_usd_per_hour"])
            except (ProviderError, BudgetError) as e:
                await state.actions.finish(aid, False, {"error": str(e)})
                await state.db.audit("user", f"action.{kind}.failed", {"id": aid, "error": str(e)})
                raise _err(e, getattr(e, "status", None) or 409) from e
        await state.actions.finish(aid, True, result)
        await state.db.audit("user", f"action.{kind}", {"id": aid, **result})
        return result

    # ---------- budget ----------
    @api.get("/budget")
    async def budget() -> dict[str, Any]:
        return await state.budget.summary()

    @api.put("/budget/policy")
    async def put_policy(body: PolicyIn) -> dict[str, bool]:
        await check_pin(body.pin)
        try:
            await state.budget.set_policy(Policy(body.scope, body.scope_id, body.work_budget_usd, body.max_hourly_usd,
                                                 body.max_runtime_hours, body.min_provider_balance_usd,
                                                 body.auto_stop_authorized))
        except BudgetError as e:
            raise _err(e) from e
        await state.db.audit("user", "budget.policy", body.model_dump(exclude={"pin"}))
        return {"ok": True}

    # ---------- models & deployment ----------
    @api.get("/models/meta")
    async def models_meta() -> dict[str, Any]:
        return {"quantizations": QUANT_BITS, "format_backends": FORMAT_BACKENDS, "backend_images": BACKEND_IMAGES}

    @api.get("/models/lookup")
    async def lookup(repo_id: str) -> dict[str, Any]:
        token = state.vault.get("huggingface.default")
        try:
            return await model_info(repo_id, token)
        except HubError as e:
            raise _err(e, 404) from e
        except httpx.HTTPError as e:
            raise _err(e, 502) from e

    @api.post("/models/estimate")
    async def estimate(body: EstimateIn) -> dict[str, Any]:
        try:
            est = estimate_vram(ModelShape(body.params_b, body.layers, body.kv_heads, body.head_dim,
                                           body.max_context), body.quant, body.context, body.parallel,
                                body.kv_type, body.num_gpus, body.gpu_ram_gb, body.backend)
        except ValueError as e:
            raise _err(e) from e
        return asdict(est)

    @api.post("/deployments/prepare")
    async def prepare_deploy(body: DeployIn) -> dict[str, Any]:
        try:
            offer = await state.vast.get_offer(body.offer_id)
        except ProviderError as e:
            raise _err(e, e.status or 502) from e
        if offer is None:
            raise HTTPException(410, "offer no longer available")
        decision = await state.budget.evaluate_rent(dph=offer.dph_total, project_id=body.project_id,
                                                    provider_balance=(state.last_account or {}).get("balance_usd"))
        summary = (f"Deploy {body.model_id} with {body.backend} on {offer.num_gpus}x {offer.gpu_name} "
                   f"({offer.total_vram_gb} GB) at {offer.dph_total:.3f} $/h plus storage for {body.disk_gb:.0f} GB")
        if not decision.allowed:
            return {"allowed": False, "decision": decision.as_dict(), "summary": summary}
        req = DeployRequest(model_id=body.model_id, served_name=body.served_name, backend=body.backend,
                            context=body.context, parallel=body.parallel, num_gpus=offer.num_gpus,
                            disk_gb=body.disk_gb, tool_call_parser=body.tool_call_parser, image=body.image)
        action = await state.actions.prepare("rent", {"offer_id": body.offer_id, "project_id": body.project_id,
                                                      "deploy": asdict(req)}, summary, offer.dph_total)
        await state.db.execute("UPDATE pending_actions SET kind='deploy' WHERE id=?", (action["action_id"],))
        return {"allowed": True, **action, "kind": "deploy", "decision": decision.as_dict(), "requires_pin": True}

    @api.get("/deployments")
    async def deployments() -> list[dict[str, Any]]:
        rows = await state.db.fetchall("SELECT * FROM deployments ORDER BY created_at DESC LIMIT 50")
        for r in rows:
            r["steps"] = json.loads(r["steps"])
            t = state.deployer.tasks.get(r["id"])
            r["running"] = t is not None and not t.done()
            r["tunnel_alive"] = state.tunnels.alive(r["id"])
        return rows

    @api.post("/deployments/{did}/cancel")
    async def cancel_deploy(did: str) -> dict[str, bool]:
        return {"cancelled": state.deployer.cancel(did)}

    # ---------- agents ----------
    @api.get("/agents/roles")
    async def roles() -> dict[str, Any]:
        return ROLES

    @api.get("/agents")
    async def agents() -> list[dict[str, Any]]:
        return await state.agents.list()

    @api.post("/agents")
    async def create_agent(body: AgentIn) -> dict[str, Any]:
        try:
            return await state.agents.create(AgentSpec(**body.model_dump()))
        except AgentError as e:
            raise _err(e) from e

    @api.put("/agents/{aid}")
    async def update_agent(aid: str, body: AgentIn) -> dict[str, Any]:
        try:
            return await state.agents.update(aid, AgentSpec(**body.model_dump()))
        except AgentError as e:
            raise _err(e) from e

    @api.post("/agents/{aid}/duplicate")
    async def dup_agent(aid: str) -> dict[str, Any]:
        try:
            return await state.agents.duplicate(aid)
        except AgentError as e:
            raise _err(e) from e

    @api.delete("/agents/{aid}")
    async def delete_agent(aid: str) -> dict[str, bool]:
        await state.tokens.revoke_for_agent(aid)
        state.launcher_jobs.append({"type": "stop", "agent_id": aid})
        return {"ok": await state.agents.delete(aid)}

    @api.post("/agents/launch")
    async def launch(body: LaunchIn) -> dict[str, Any]:
        tickets = []
        for aid in body.agent_ids:
            a = await state.agents.get(aid)
            if not a:
                raise HTTPException(404, f"agent {aid} not found")
            profile = await state.profiles.get(a["profile_id"]) if a["profile_id"] else None
            if not profile:
                raise HTTPException(400, f"agent {a['name']}: no server profile")
            model = a["model"] or profile.models[0]
            if model not in profile.models:
                raise HTTPException(400, f"agent {a['name']}: model {model} not offered by profile")
            if a["runtime"] == "guest" and not (s.guest_proxy_host and s.guest_ssh_target and s.guest_known_hosts):
                raise HTTPException(400, "guest runtime requires XENARCH_GUEST_PROXY_HOST, XENARCH_GUEST_SSH_TARGET and "
                                         "XENARCH_GUEST_KNOWN_HOSTS (see docs/ISOLATION.md)")
            await state.tokens.revoke_for_agent(aid)
            _tid, token = await state.tokens.issue(f"agent:{a['name']}", agent_id=aid, allowed_profiles=[profile.id],
                                                   allowed_models=[model], ttl_seconds=24 * 3600)
            proj_dir = str(s.projects_dir / a["project_id"]) if a["project_id"] else None
            mcp = await state.mcp.qwen_config(a["allowed_mcps"], proj_dir)
            base = (f"http://{s.guest_proxy_host}:{s.guest_proxy_port}/v1" if a["runtime"] == "guest"
                    else f"http://{s.proxy_host}:{s.proxy_port}/v1")
            resume = bool(body.resume and a["session_id"])
            session_id = a["session_id"] if resume else str(uuid.uuid4())
            tickets.append({
                "agent_id": aid, "name": a["name"], "role": a["role"], "workdir": a["workdir"],
                "runtime": a["runtime"], "use_worktree": a["use_worktree"], "base_url": base, "model": model,
                "token": token, "approval_mode": a["approval_mode"], "instructions": a["instructions"],
                "context_limit": a["context_limit"], "mcp_config": mcp, "allowed_mcps": list(mcp["mcpServers"]),
                "session_id": session_id, "resume": resume,
                "guest_ssh_target": s.guest_ssh_target if a["runtime"] == "guest" else None,
                "guest_known_hosts": s.guest_known_hosts if a["runtime"] == "guest" else None,
            })
            await state.agents.set_status(aid, "launching", session_id)
        state.launcher_jobs.append({"type": "launch", "tickets": tickets})
        await state.db.audit("user", "agents.launch", {"agents": body.agent_ids})
        return {"queued": len(tickets), "launcher_online": time.time() - state.launcher_last_seen < 15}

    @api.post("/agents/{aid}/stop")
    async def stop_agent(aid: str) -> dict[str, bool]:
        state.launcher_jobs.append({"type": "stop", "agent_id": aid})
        await state.tokens.revoke_for_agent(aid)
        await state.agents.set_status(aid, "stopping")
        return {"ok": True}

    # ---------- launcher channel ----------
    @launcher.get("/next")
    async def launcher_next() -> dict[str, Any]:
        state.launcher_last_seen = time.time()
        jobs = list(state.launcher_jobs)
        state.launcher_jobs.clear()
        return {"jobs": jobs}

    @launcher.post("/status")
    async def launcher_status(body: dict[str, Any]) -> dict[str, bool]:
        state.launcher_last_seen = time.time()
        sessions = [x for x in body.get("sessions", []) if isinstance(x, dict)][:64]
        state.sessions = [{k: x.get(k) for k in ("agent_id", "state", "pid", "started_at", "ended_at", "exit_code")}
                          for x in sessions]
        for x in state.sessions:
            if x["agent_id"] and await state.agents.get(str(x["agent_id"])):
                await state.agents.set_status(str(x["agent_id"]), "running" if x["state"] == "running" else "stopped")
        return {"ok": True}

    # ---------- MCP ----------
    @api.get("/mcp")
    async def mcp_list() -> list[dict[str, Any]]:
        return await state.mcp.list()

    @api.post("/mcp/{sid}/enabled")
    async def mcp_enable(sid: str, enabled: bool) -> dict[str, bool]:
        try:
            await state.mcp.set_enabled(sid, enabled)
        except ValueError as e:
            raise _err(e) from e
        return {"ok": True}

    @api.post("/mcp/{sid}/review")
    async def mcp_review(sid: str, body: McpReviewIn) -> dict[str, bool]:
        await check_pin(body.pin)
        await state.mcp.mark_reviewed(sid, body.command, body.args, body.notes)
        await state.db.audit("user", "mcp.review", {"id": sid, "command": body.command})
        return {"ok": True}

    @api.delete("/mcp/{sid}")
    async def mcp_remove(sid: str) -> dict[str, bool]:
        await state.mcp.remove(sid)
        return {"ok": True}

    @api.post("/mcp/{sid}/test")
    async def mcp_test(sid: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as d:
            return await state.mcp.test(sid, d)

    # ---------- projects / reverse engineering ----------
    @api.get("/projects")
    async def projects() -> list[dict[str, Any]]:
        return await state.projects.list()

    @api.post("/projects")
    async def create_project(body: ProjectIn) -> dict[str, Any]:
        try:
            return await state.projects.create(body.name, body.kind, body.authorized, body.notes)
        except PipelineError as e:
            raise _err(e) from e

    @api.post("/projects/{pid}/artifacts")
    async def upload(pid: str, file: UploadFile = File(...), authorized: bool = Form(...)) -> dict[str, Any]:
        if not authorized:
            raise HTTPException(400, "confirm authorization for this artifact")
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / "upload.bin"
            size = 0
            with tmp.open("wb") as out:
                while chunk := await file.read(1 << 20):
                    size += len(chunk)
                    if size > 2 * 1024**3:
                        raise HTTPException(413, "file too large")
                    out.write(chunk)
            try:
                return await state.projects.import_file(pid, tmp, file.filename or "artifact")
            except PipelineError as e:
                raise _err(e) from e

    @api.get("/artifacts/{aid}")
    async def artifact(aid: str) -> dict[str, Any]:
        a = await state.projects.artifact(aid)
        if not a:
            raise HTTPException(404)
        return a

    # ---------- sandbox ----------
    @api.get("/sandbox/readiness")
    async def readiness() -> dict[str, Any]:
        return await asyncio.to_thread(host_readiness)

    @api.get("/sandbox/status")
    async def sandbox_status() -> dict[str, Any]:
        images = [str(p) for p in state.hyperv.image_root.glob("*.vhdx")] if state.hyperv.image_root.exists() else []
        try:
            return {**await state.hyperv.status(), "profiles": VM_PROFILES, "images": images}
        except HyperVError as e:
            return {"error": str(e), "profiles": VM_PROFILES, "images": images, "vms": [], "switches": []}

    @api.post("/sandbox/vms")
    async def create_vm(body: VmIn) -> dict[str, Any]:
        try:
            r = await state.hyperv.create(VmRequest(**body.model_dump()))
        except HyperVError as e:
            raise _err(e) from e
        await state.db.audit("user", "vm.create", body.model_dump())
        return r

    @api.post("/sandbox/vms/{name}")
    async def vm_op(name: str, body: VmOpIn) -> dict[str, Any]:
        if body.op == "remove" and body.confirm_text != name:
            raise HTTPException(400, "type the VM name to confirm removal")
        kw: dict[str, Any] = {}
        if body.op in ("checkpoint", "restore"):
            kw["checkpoint"] = body.checkpoint or "clean"
        if body.op == "stop":
            kw["force"] = body.force
        if body.op == "remove":
            kw["delete_disks"] = body.delete_disks
        try:
            r = await state.hyperv.op(body.op, name, **kw)
        except HyperVError as e:
            raise _err(e) from e
        await state.db.audit("user", f"vm.{body.op}", {"name": name})
        return r

    # ---------- diagnostics ----------
    @api.get("/diagnostics")
    async def diagnostics() -> dict[str, Any]:
        def ver(cmd: list[str]) -> str | None:
            exe = shutil.which(cmd[0])
            if not exe:
                return None
            try:
                r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=20)
                text = (r.stdout or r.stderr).strip()
                return text.splitlines()[0][:120] if text else "?"
            except (subprocess.TimeoutExpired, OSError):
                return "error"

        tools = {
            "qwen": ["qwen", "--version"], "git": ["git", "--version"], "node": ["node", "--version"],
            "ssh": ["ssh", "-V"], "java": ["java", "-version"], "gitleaks": ["gitleaks", "version"],
            "jadx": ["jadx", "--version"], "apktool": ["apktool", "--version"], "r2": ["r2", "-v"],
            "ilspycmd": ["ilspycmd", "--version"], "adb": ["adb", "version"], "capa": ["capa", "--version"],
            "floss": ["floss", "--version"], "yara": ["yara", "--version"],
        }
        versions = await asyncio.to_thread(lambda: {k: ver(v) for k, v in tools.items()})
        versions["wt"] = "present" if shutil.which("wt") else None
        return {"versions": versions, "isolation": state.vault.status.as_dict(), "home": str(s.home),
                "proxy": f"http://{s.proxy_host}:{s.proxy_port}", "guest_proxy": s.guest_proxy_host,
                "launcher_online": time.time() - state.launcher_last_seen < 15,
                "note": "Analysis tools are expected inside the analysis VM, not on the host. Missing host "
                        "binaries are normal."}

    @api.get("/audit")
    async def audit(limit: int = 200) -> list[dict[str, Any]]:
        return await state.db.fetchall("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (min(limit, 1000),))

    app.include_router(api)
    app.include_router(launcher)

    if FRONTEND_DIST.exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            return FileResponse(FRONTEND_DIST / "index.html")

    return app
