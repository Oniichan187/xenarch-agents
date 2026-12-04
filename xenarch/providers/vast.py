"""Vast.ai provider.

Endpoints and payloads follow the official vast-cli (https://github.com/vast-ai/vast-cli, vast.py):
  * search offers ........ POST /api/v0/bundles/            body = query dict  -> {"offers": [...]}
  * account .............. GET  /api/v0/users/current
  * list instances ....... GET  /api/v1/instances/?select_filters=..&order_by=..&limit=..  (paginated)
  * instance detail ...... GET  /api/v0/instances/{id}/
  * rent offer ........... PUT  /api/v0/asks/{offer_id}/    body = {client_id:"me", image, disk, ...}
  * start / stop ......... PUT  /api/v0/instances/{id}/     body = {"state": "running"|"stopped"}
  * reboot ............... PUT  /api/v0/instances/reboot/{id}/
  * destroy .............. DELETE /api/v0/instances/{id}/
  * logs ................. PUT  /api/v0/instances/request_logs/{id}/ -> {"result_url": ...}
Auth: ``Authorization: Bearer <api key>``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote_plus

import httpx

from xenarch.providers.base import (
    AccountInfo,
    ImplStatus,
    Instance,
    LaunchSpec,
    Offer,
    OfferFilter,
    ProviderError,
)

log = logging.getLogger("xenarch.vast")


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def build_offer_query(f: OfferFilter) -> dict[str, Any]:
    """Translate an OfferFilter into the vast search query dict.

    Unit conventions per vast-cli ``offers_mult``: gpu_ram / gpu_total_ram / cpu_ram are in MB
    on the wire (the CLI multiplies GB by 1000)."""
    q: dict[str, Any] = {"external": {"eq": False}, "rentable": {"eq": True}, "rented": {"eq": False}}
    if f.verified_only:
        q["verified"] = {"eq": True}
    if f.gpu_name:
        q["gpu_name"] = {"eq": f.gpu_name}
    if f.num_gpus_min is not None or f.num_gpus_max is not None:
        q["num_gpus"] = {}
        if f.num_gpus_min is not None:
            q["num_gpus"]["gte"] = f.num_gpus_min
        if f.num_gpus_max is not None:
            q["num_gpus"]["lte"] = f.num_gpus_max
    if f.gpu_ram_gb_min is not None:
        q["gpu_ram"] = {"gte": f.gpu_ram_gb_min * 1000}
    if f.total_vram_gb_min is not None:
        q["gpu_total_ram"] = {"gte": f.total_vram_gb_min * 1000}
    if f.max_dph is not None:
        q["dph_total"] = {"lte": f.max_dph}
    if f.cpu_cores_min is not None:
        q["cpu_cores_effective"] = {"gte": f.cpu_cores_min}
    if f.cpu_ram_gb_min is not None:
        q["cpu_ram"] = {"gte": f.cpu_ram_gb_min * 1000}
    if f.disk_gb_min is not None:
        q["disk_space"] = {"gte": f.disk_gb_min}
    if f.inet_down_min is not None:
        q["inet_down"] = {"gte": f.inet_down_min}
    if f.pcie_bw_min is not None:
        q["pcie_bw"] = {"gte": f.pcie_bw_min}
    if f.cuda_min is not None:
        q["cuda_max_good"] = {"gte": f.cuda_min}
    if f.reliability_min is not None:
        q["reliability2"] = {"gte": f.reliability_min}
    if f.country:
        q["geolocation"] = {"eq": f.country.upper()}
    rent = {"on-demand": "on-demand", "bid": "bid", "interruptible": "bid", "reserved": "reserved"}
    q["type"] = rent.get(f.rent_type, "on-demand")
    direction = "desc" if f.order.startswith("-") else "asc"
    q["order"] = [[f.order.lstrip("+-"), direction]]
    q["limit"] = max(1, min(int(f.limit), 256))
    q["allocated_storage"] = f.storage_gb
    return q


def parse_offer(r: dict[str, Any], rent_type: str) -> Offer:
    n = int(r.get("num_gpus") or 0)
    gpu_ram_gb = (_f(r.get("gpu_ram")) or 0.0) / 1000.0
    total = (_f(r.get("gpu_total_ram")) or gpu_ram_gb * 1000 * n) / 1000.0
    dph = _f(r.get("dph_total")) or 0.0
    geo = r.get("geolocation")
    return Offer(
        provider="vast",
        offer_id=str(r.get("id") or r.get("ask_contract_id")),
        gpu_name=str(r.get("gpu_name") or "unknown"),
        num_gpus=n,
        gpu_ram_gb=round(gpu_ram_gb, 2),
        total_vram_gb=round(total, 2),
        dph_total=dph,
        dph_per_gb_vram=round(dph / total, 5) if total > 0 else None,
        cpu_cores=_f(r.get("cpu_cores_effective")),
        cpu_ram_gb=(_f(r.get("cpu_ram")) or 0) / 1000.0 or None,
        disk_gb=_f(r.get("disk_space")),
        inet_down_mbps=_f(r.get("inet_down")),
        inet_up_mbps=_f(r.get("inet_up")),
        pcie_bw_gbps=_f(r.get("pcie_bw")),
        cuda_max=_f(r.get("cuda_max_good")),
        reliability=_f(r.get("reliability2") if r.get("reliability2") is not None else r.get("reliability")),
        location=str(geo) if geo else None,
        rent_type=rent_type,
        storage_cost_per_gb_month=_f(r.get("storage_cost")),
        inet_down_cost_per_gb=_f(r.get("inet_down_cost")),
        inet_up_cost_per_gb=_f(r.get("inet_up_cost")),
        min_bid=_f(r.get("min_bid")),
        verified=r.get("verification") == "verified" if r.get("verification") else r.get("verified"),
        raw=r,
    )


def parse_instance(r: dict[str, Any]) -> Instance:
    start = _f(r.get("start_date"))
    n = r.get("num_gpus")
    gpu_ram = _f(r.get("gpu_ram"))
    vram_total = (gpu_ram / 1000.0) * int(n) if gpu_ram and n else None
    mem_usage = _f(r.get("vmem_usage"))
    return Instance(
        provider="vast",
        instance_id=str(r.get("id")),
        label=r.get("label"),
        status=str(r.get("actual_status") or "unknown"),
        intended_status=r.get("intended_status") or r.get("cur_state"),
        gpu_name=r.get("gpu_name"),
        num_gpus=int(n) if n is not None else None,
        gpu_util=_f(r.get("gpu_util")),
        gpu_temp=_f(r.get("gpu_temp")),
        vram_gb=round(vram_total, 2) if vram_total else None,
        vram_used_gb=round(mem_usage, 2) if mem_usage is not None else None,
        dph_total=_f(r.get("dph_total")),
        storage_cost_per_hour=_f(r.get("storage_total_cost")) if r.get("storage_total_cost") else None,
        start_date=start,
        duration_s=(time.time() - start) if start else None,
        ssh_host=r.get("ssh_host"),
        ssh_port=int(r["ssh_port"]) if r.get("ssh_port") else None,
        image=r.get("image_uuid"),
        status_msg=r.get("status_msg"),
        location=r.get("geolocation"),
        raw=r,
    )


class VastProvider:
    name = "vast"
    status = ImplStatus.IMPLEMENTED

    def __init__(
        self,
        key_getter: Callable[[], str | None],
        base_url: str = "https://console.vast.ai",
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 3,
    ):
        self._key_getter = key_getter
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False, transport=transport, trust_env=True
        )
        self.max_retries = max_retries
        # Serialize mutating calls per instance to avoid conflicting concurrent operations.
        self._locks: dict[str, asyncio.Lock] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _url(self, sub: str, query: dict[str, Any] | None = None) -> str:
        if not sub.startswith("/api/v"):
            sub = "/api/v0" + sub
        url = self.base_url + sub
        if query:
            url += "?" + "&".join(
                f"{k}={quote_plus(v if isinstance(v, str) else json.dumps(v))}" for k, v in query.items()
            )
        return url

    async def _request(self, method: str, sub: str, *, json_body: Any = None,
                       query: dict[str, Any] | None = None) -> Any:
        try:
            key = self._key_getter()
        except RuntimeError as e:  # VaultUnreadable: stored key exists but cannot be decrypted
            raise ProviderError(f"Vast.ai management key unavailable: {e}", status=409) from e
        if not key:
            raise ProviderError("Vast.ai management key is not configured", status=401)
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        url = self._url(sub, query)
        backoff = 1.0
        for attempt in range(self.max_retries + 1):
            try:
                r = await self._client.request(method, url, headers=headers, json=json_body)
            except httpx.TransportError as e:
                if attempt >= self.max_retries:
                    raise ProviderError(f"network error: {type(e).__name__}", retryable=True) from e
                await asyncio.sleep(backoff)
                backoff *= 2
                continue
            if r.status_code == 429:
                quota = False
                try:
                    quota = r.json().get("error") == "search_quota_exceeded"
                except ValueError:
                    pass
                retry_after = _f(r.headers.get("Retry-After"))
                if quota or attempt >= self.max_retries or (retry_after is not None and retry_after > 60):
                    raise ProviderError("Vast.ai rate limit reached" + (" (daily search quota)" if quota else ""),
                                        status=429, retryable=not quota)
                await asyncio.sleep(retry_after if retry_after is not None else backoff)
                backoff *= 2
                continue
            if r.status_code >= 500 and attempt < self.max_retries and method == "GET":
                await asyncio.sleep(backoff)
                backoff *= 2
                continue
            if r.status_code >= 400:
                msg = _error_message(r)
                raise ProviderError(f"Vast.ai API {r.status_code}: {msg}", status=r.status_code)
            if not r.content:
                return {}
            try:
                return r.json()
            except ValueError as e:
                raise ProviderError("Vast.ai returned non-JSON response", status=r.status_code) from e
        raise ProviderError("retries exhausted")

    async def account(self) -> AccountInfo:
        u = await self._request("GET", "/users/current")
        if not isinstance(u, dict):
            raise ProviderError("unexpected /users/current response (not an object)", status=502)
        u.pop("api_key", None)
        if not any(k in u for k in ("balance", "credit", "username")):
            # Field names only (never values): enough to diagnose a changed or error-shaped response.
            server_msg = next((str(u[k])[:200] for k in ("error", "msg", "detail") if k in u), "")
            raise ProviderError(f"unexpected /users/current response; fields: {sorted(u)[:30]}"
                                + (f"; server says: {server_msg}" if server_msg else ""), status=502)
        return AccountInfo(
            provider="vast",
            balance_usd=_f(u.get("balance")),
            credit_usd=_f(u.get("credit")),
            username=u.get("username"),
            raw_fields={k: u.get(k) for k in ("balance", "credit", "billed_expected", "can_pay",
                                                 "billaddress_country") if k in u},
        )

    async def search_offers(self, f: OfferFilter) -> list[Offer]:
        q = build_offer_query(f)
        data = await self._request("POST", "/bundles/", json_body=q)
        offers = [parse_offer(o, f.rent_type) for o in data.get("offers", [])]
        # Client-side filters for derived values not expressible in the query.
        if f.max_dph_per_gb_vram is not None:
            offers = [o for o in offers if o.dph_per_gb_vram is not None
                      and o.dph_per_gb_vram <= f.max_dph_per_gb_vram]
        return offers

    async def get_offer(self, offer_id: str, rent_type: str = "on-demand") -> Offer | None:
        """Re-fetch a single offer server-side (never trust client-supplied prices)."""
        q = {"id": {"eq": int(offer_id)}, "type": "bid" if rent_type in ("bid", "interruptible") else rent_type,
             "limit": 1}
        data = await self._request("POST", "/bundles/", json_body=q)
        offers = data.get("offers") or []
        return parse_offer(offers[0], rent_type) if offers else None

    async def list_instances(self) -> list[Instance]:
        rows: list[dict[str, Any]] = []
        params: dict[str, Any] = {"select_filters": {}, "order_by": [{"col": "id", "dir": "asc"}], "limit": 25}
        for _ in range(100):
            data = await self._request("GET", "/api/v1/instances/", query=params)
            rows.extend(data.get("instances") or [])
            nxt = data.get("next_token")
            if not nxt:
                break
            params["after_token"] = nxt
        return [parse_instance(r) for r in rows]

    async def get_instance(self, instance_id: str) -> Instance | None:
        try:
            data = await self._request("GET", f"/instances/{int(instance_id)}/", query={"owner": "me"})
        except ProviderError as e:
            if e.status == 404:
                return None
            raise
        row = data.get("instances") if isinstance(data, dict) else None
        if isinstance(row, list):
            row = row[0] if row else None
        return parse_instance(row) if row else None

    async def create_instance(self, offer_id: str, spec: LaunchSpec) -> str:
        body: dict[str, Any] = {
            "client_id": "me",
            "image": spec.image,
            "env": spec.env,
            "price": spec.bid_price,
            "disk": spec.disk_gb,
            "label": spec.label,
            "onstart": spec.onstart,
            "runtype": spec.runtype,
            "force": False,
            "cancel_unavail": True,
        }
        if spec.args is not None:
            body["args"] = spec.args
        async with self._lock(f"offer:{offer_id}"):
            data = await self._request("PUT", f"/asks/{int(offer_id)}/", json_body=body)
        if not data.get("success", True) or "new_contract" not in data:
            raise ProviderError(f"rent failed: {data.get('msg') or data.get('error') or 'offer unavailable'}")
        return str(data["new_contract"])

    async def _set_state(self, instance_id: str, state: str) -> None:
        async with self._lock(instance_id):
            data = await self._request("PUT", f"/instances/{int(instance_id)}/", json_body={"state": state})
        if isinstance(data, dict) and data.get("success") is False:
            raise ProviderError(data.get("msg") or f"could not set state {state}")

    async def start_instance(self, instance_id: str) -> None:
        await self._set_state(instance_id, "running")

    async def stop_instance(self, instance_id: str) -> None:
        await self._set_state(instance_id, "stopped")

    async def reboot_instance(self, instance_id: str) -> None:
        async with self._lock(instance_id):
            await self._request("PUT", f"/instances/reboot/{int(instance_id)}/", json_body={})

    async def destroy_instance(self, instance_id: str) -> None:
        async with self._lock(instance_id):
            data = await self._request("DELETE", f"/instances/{int(instance_id)}/", json_body={})
        if isinstance(data, dict) and data.get("success") is False:
            raise ProviderError(data.get("msg") or "destroy failed")

    async def add_account_ssh_key(self, public_key: str) -> None:
        """POST /api/v0/ssh/ {"ssh_key": ...} (vast-cli ``create ssh-key``)."""
        await self._request("POST", "/ssh/", json_body={"ssh_key": public_key.strip()})

    async def attach_ssh_key(self, instance_id: str, public_key: str) -> None:
        """POST /api/v0/instances/{id}/ssh/ (vast-cli ``attach ssh``)."""
        await self._request("POST", f"/instances/{int(instance_id)}/ssh/", json_body={"ssh_key": public_key.strip()})

    async def instance_logs(self, instance_id: str, tail: int = 200) -> str:
        data = await self._request("PUT", f"/instances/request_logs/{int(instance_id)}/",
                                   json_body={"tail": str(tail)})
        url = data.get("result_url")
        if not url or not str(url).startswith("https://"):
            return ""
        for _ in range(30):
            await asyncio.sleep(0.5)
            r = await self._client.get(url)
            if r.status_code == 200:
                return r.text[-200_000:]
        return ""


def _error_message(r: httpx.Response) -> str:
    try:
        j = r.json()
        return str(j.get("msg") or j.get("error") or j.get("detail") or "error")[:300]
    except ValueError:
        return r.text[:200]
