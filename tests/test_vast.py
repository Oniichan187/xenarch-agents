from __future__ import annotations

import json

import httpx
import pytest

from tests.conftest import DUMMY_VAST_SECRET
from xenarch.providers.base import LaunchSpec, OfferFilter, ProviderError
from xenarch.providers.vast import VastProvider, build_offer_query, parse_instance, parse_offer

OFFER = {"id": 123, "gpu_name": "RTX 3090", "num_gpus": 2, "gpu_ram": 24576, "gpu_total_ram": 49152,
         "dph_total": 0.34, "cpu_cores_effective": 16, "cpu_ram": 64000, "disk_space": 200, "inet_down": 900,
         "inet_up": 500, "pcie_bw": 12.1, "cuda_max_good": 12.4, "reliability2": 0.995, "geolocation": "DE",
         "storage_cost": 0.1, "inet_down_cost": 0.002, "inet_up_cost": 0.003, "verification": "verified"}


def test_query_units_and_defaults():
    q = build_offer_query(OfferFilter(gpu_name="RTX 3090", gpu_ram_gb_min=24, num_gpus_min=2, max_dph=0.5,
                                      rent_type="interruptible", order="-dph_total"))
    assert q["gpu_ram"] == {"gte": 24000}
    assert q["num_gpus"] == {"gte": 2}
    assert q["dph_total"] == {"lte": 0.5}
    assert q["type"] == "bid"
    assert q["order"] == [["dph_total", "desc"]]
    assert q["rentable"] == {"eq": True} and q["verified"] == {"eq": True}


def test_parse_offer():
    o = parse_offer(OFFER, "on-demand")
    assert o.total_vram_gb == pytest.approx(49.15, rel=1e-3)
    assert o.dph_per_gb_vram == pytest.approx(0.34 / 49.152, rel=1e-3)
    assert o.verified is True and o.location == "DE"


def test_parse_instance_unknown_fields():
    i = parse_instance({"id": 7, "actual_status": "running", "num_gpus": 2, "gpu_ram": 24000, "dph_total": 0.3})
    assert i.instance_id == "7" and i.gpu_temp is None and i.vram_gb == 48.0


def make(handler):
    return VastProvider(lambda: DUMMY_VAST_SECRET, base_url="https://vast.test",
                        transport=httpx.MockTransport(handler), max_retries=2)


async def test_search_uses_bundles_and_bearer():
    seen = {}

    def h(r: httpx.Request) -> httpx.Response:
        seen["path"], seen["method"], seen["auth"] = r.url.path, r.method, r.headers["authorization"]
        seen["body"] = json.loads(r.content)
        return httpx.Response(200, json={"offers": [OFFER]})

    offers = await make(h).search_offers(OfferFilter(max_dph_per_gb_vram=0.01))
    assert seen["path"] == "/api/v0/bundles/" and seen["method"] == "POST"
    assert seen["auth"] == f"Bearer {DUMMY_VAST_SECRET}"
    assert len(offers) == 1


async def test_rent_uses_asks_put():
    def h(r: httpx.Request) -> httpx.Response:
        assert r.method == "PUT" and r.url.path == "/api/v0/asks/123/"
        body = json.loads(r.content)
        assert body["client_id"] == "me" and body["disk"] == 40 and body["image"] == "img"
        return httpx.Response(200, json={"success": True, "new_contract": 999})

    iid = await make(h).create_instance("123", LaunchSpec(image="img", disk_gb=40, label="x"))
    assert iid == "999"


async def test_start_stop_destroy_paths():
    calls = []

    def h(r: httpx.Request) -> httpx.Response:
        calls.append((r.method, r.url.path, r.content and json.loads(r.content)))
        return httpx.Response(200, json={"success": True})

    p = make(h)
    await p.start_instance("5")
    await p.stop_instance("5")
    await p.destroy_instance("5")
    assert calls[0] == ("PUT", "/api/v0/instances/5/", {"state": "running"})
    assert calls[1] == ("PUT", "/api/v0/instances/5/", {"state": "stopped"})
    assert calls[2][:2] == ("DELETE", "/api/v0/instances/5/")


async def test_rate_limit_retry_then_success():
    n = {"c": 0}

    def h(r: httpx.Request) -> httpx.Response:
        n["c"] += 1
        if n["c"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"balance": 12.5, "credit": 1, "api_key": "SHOULD-NOT-LEAK"})

    acc = await make(h).account()
    assert acc.balance_usd == 12.5 and n["c"] == 2
    assert "SHOULD-NOT-LEAK" not in str(acc)


async def test_search_quota_not_retried():
    n = {"c": 0}

    def h(r: httpx.Request) -> httpx.Response:
        n["c"] += 1
        return httpx.Response(429, json={"error": "search_quota_exceeded"})

    with pytest.raises(ProviderError) as e:
        await make(h).search_offers(OfferFilter())
    assert n["c"] == 1 and e.value.status == 429


async def test_v1_instances_pagination():
    def h(r: httpx.Request) -> httpx.Response:
        assert r.url.path == "/api/v1/instances/"
        if "after_token" in str(r.url):
            return httpx.Response(200, json={"instances": [{"id": 2, "actual_status": "stopped"}]})
        return httpx.Response(200, json={"instances": [{"id": 1, "actual_status": "running"}], "next_token": "t"})

    inst = await make(h).list_instances()
    assert [i.instance_id for i in inst] == ["1", "2"]


async def test_missing_key():
    p = VastProvider(lambda: None, base_url="https://vast.test", transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    with pytest.raises(ProviderError):
        await p.account()


async def test_account_rejects_unexpected_shape_without_leaking_values():
    import httpx
    import pytest

    from xenarch.providers.base import ProviderError
    from xenarch.providers.vast import VastProvider

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"api_key": "DUMMY-secret", "email": "someone@example.invalid", "success": False})

    v = VastProvider(lambda: "DUMMY", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as ei:
        await v.account()
    msg = str(ei.value)
    assert "email" in msg and "success" in msg
    assert "someone@example.invalid" not in msg and "DUMMY-secret" not in msg and "api_key" not in msg
    await v.aclose()
