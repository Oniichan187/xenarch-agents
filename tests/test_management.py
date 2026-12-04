from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import DUMMY_UPSTREAM_SECRET, DUMMY_VAST_SECRET, build_minimal_pe
from xenarch.api.management import create_management_app
from xenarch.api.state import VAST_KEY_REF
from xenarch.api.watchdog import poll_once
from xenarch.legacy import parse_bat
from xenarch.providers.vast import VastProvider

PIN = "123456"
OFFER = {"id": 42, "gpu_name": "RTX 3090", "num_gpus": 2, "gpu_ram": 24000, "dph_total": 0.34, "storage_cost": 0.1}


class FakeVast:
    def __init__(self):
        self.calls: list[tuple[str, str, object]] = []
        self.price = 0.34

    def __call__(self, r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content) if r.content else None
        self.calls.append((r.method, r.url.path, body))
        p = r.url.path
        if p == "/api/v0/bundles/":
            return httpx.Response(200, json={"offers": [{**OFFER, "dph_total": self.price}]})
        if p.startswith("/api/v0/asks/"):
            return httpx.Response(200, json={"success": True, "new_contract": 777})
        if p == "/api/v0/users/current":
            return httpx.Response(200, json={"balance": 20.0, "credit": 0, "api_key": DUMMY_VAST_SECRET})
        if p == "/api/v1/instances/":
            return httpx.Response(200, json={"instances": [{"id": 777, "actual_status": "running", "dph_total": 0.34,
                                                            "num_gpus": 2, "gpu_ram": 24000, "start_date": time.time()}]})
        if p.startswith("/api/v0/instances/"):
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"msg": "nope"})


@pytest.fixture
def env(state, settings):
    fake = FakeVast()
    state.vast = VastProvider(lambda: state.vault.get(VAST_KEY_REF), base_url="https://vast.test",
                              transport=httpx.MockTransport(fake))
    tok = (settings.run_dir / "management.token").read_text().strip()
    app = create_management_app(state)
    c = TestClient(app, base_url=f"http://127.0.0.1:{settings.management_port}")
    c.headers["Authorization"] = f"Bearer {tok}"
    return c, state, fake


def setup_pin_and_key(c):
    assert c.post("/api/security/pin", json={"new_pin": PIN}).status_code == 200
    assert c.post("/api/secrets", json={"kind": "vast_management", "id": "default", "value": DUMMY_VAST_SECRET,
                                        "pin": PIN}).status_code == 200


def test_requires_token_and_loopback_host(env, settings):
    c, state, _ = env
    bare = TestClient(c.app, base_url=f"http://127.0.0.1:{settings.management_port}")
    assert bare.get("/api/status").status_code == 401
    evil = TestClient(c.app, base_url=f"http://attacker.example:{settings.management_port}")
    assert evil.get("/api/status", headers=dict(c.headers)).status_code == 421
    r = c.post("/api/security/pin", json={"new_pin": PIN}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_launcher_token_cannot_use_admin_api(env, settings):
    c, _, _ = env
    lt = (settings.run_dir / "launcher.token").read_text().strip()
    lc = TestClient(c.app, base_url=f"http://127.0.0.1:{settings.management_port}",
                    headers={"Authorization": f"Bearer {lt}"})
    assert lc.get("/api/status").status_code == 401
    assert lc.get("/api/launcher/next").status_code == 200
    assert c.get("/api/launcher/next").status_code == 401


def test_pin_required_for_secrets(env):
    c, _, _ = env
    r = c.post("/api/secrets", json={"kind": "inference", "id": "x", "value": "v", "pin": PIN})
    assert r.status_code == 428
    c.post("/api/security/pin", json={"new_pin": PIN})
    assert c.post("/api/secrets", json={"kind": "inference", "id": "x", "value": "v", "pin": "000000"}).status_code == 403
    assert c.post("/api/security/pin", json={"new_pin": "999999"}).status_code == 403  # old PIN required


def test_rent_flow_two_phase_and_single_use(env):
    c, state, fake = env
    setup_pin_and_key(c)
    c.get("/api/vast/account")
    r = c.post("/api/actions/prepare", json={"kind": "rent", "offer_id": "42", "image": "img", "disk_gb": 40})
    body = r.json()
    assert body["allowed"] and body["requires_pin"]
    assert not any(m == "PUT" for m, _, _ in fake.calls), "prepare must not rent"
    assert c.post(f"/api/actions/{body['action_id']}/confirm", json={"pin": "wrong1"}).status_code == 403
    ok = c.post(f"/api/actions/{body['action_id']}/confirm", json={"pin": PIN})
    assert ok.status_code == 200 and ok.json()["instance_id"] == "777"
    again = c.post(f"/api/actions/{body['action_id']}/confirm", json={"pin": PIN})
    assert again.status_code == 409
    assert sum(1 for m, p, _ in fake.calls if p.startswith("/api/v0/asks/")) == 1


def test_rent_blocked_by_budget_and_price_change(env):
    c, _, fake = env
    setup_pin_and_key(c)
    assert c.put("/api/budget/policy", json={"scope": "global", "max_hourly_usd": 0.2, "pin": PIN}).status_code == 200
    r = c.post("/api/actions/prepare", json={"kind": "rent", "offer_id": "42", "image": "img"})
    assert r.json()["allowed"] is False
    c.put("/api/budget/policy", json={"scope": "global", "max_hourly_usd": 5, "pin": PIN})
    r = c.post("/api/actions/prepare", json={"kind": "rent", "offer_id": "42", "image": "img"}).json()
    fake.price = 0.9
    assert c.post(f"/api/actions/{r['action_id']}/confirm", json={"pin": PIN}).status_code == 409


def test_destroy_needs_typed_confirmation(env):
    c, _, fake = env
    setup_pin_and_key(c)
    r = c.post("/api/actions/prepare", json={"kind": "destroy", "instance_id": "777"}).json()
    assert r["requires_confirm_text"] == "777"
    assert c.post(f"/api/actions/{r['action_id']}/confirm", json={"pin": PIN, "confirm_text": "7"}).status_code == 400
    assert c.post(f"/api/actions/{r['action_id']}/confirm", json={"pin": PIN, "confirm_text": "777"}).status_code == 200
    assert ("DELETE", "/api/v0/instances/777/", {}) in fake.calls


async def test_watchdog_records_cost_and_no_auto_stop_by_default(env):
    c, state, fake = env
    setup_pin_and_key(c)
    await poll_once(state, now=time.time() - 3600)
    await poll_once(state)
    spent = await state.budget.spent()
    assert spent == pytest.approx(0.34 * 600 / 3600, rel=0.05)  # accrual capped at 10 min per gap
    assert not any(b == {"state": "stopped"} for _, _, b in fake.calls)


def test_no_secret_leaks_in_any_get(env, settings):
    c, state, _ = env
    setup_pin_and_key(c)
    c.post("/api/secrets", json={"kind": "inference", "id": "up", "value": DUMMY_UPSTREAM_SECRET, "pin": PIN})
    c.post("/api/profiles", json={"name": "p", "base_url": "https://x.test/v1", "models": ["m"],
                                  "secret_ref": "inference.up"})
    c.get("/api/vast/account")
    blobs = []
    for path in ["/api/status", "/api/secrets", "/api/profiles", "/api/tokens", "/api/budget", "/api/audit",
                 "/api/agents", "/api/mcp", "/api/projects", "/api/vast/account", "/api/deployments"]:
        r = c.get(path)
        assert r.status_code == 200, path
        blobs.append(r.text)
    text = "\n".join(blobs)
    assert DUMMY_UPSTREAM_SECRET not in text and DUMMY_VAST_SECRET not in text


def test_agent_crud_and_launch_ticket(env, tmp_path):
    c, state, _ = env
    setup_pin_and_key(c)
    p = c.post("/api/profiles", json={"name": "p", "base_url": "https://x.test/v1", "models": ["m"]}).json()
    bad = c.post("/api/agents", json={"name": "x", "role": "developer", "workdir": str(tmp_path),
                                      "approval_mode": "yolo"})
    assert bad.status_code == 400  # yolo only inside guest VMs
    a = c.post("/api/agents", json={"name": "Dev 1", "role": "developer", "workdir": str(tmp_path),
                                    "profile_id": p["id"], "allowed_mcps": ["xenarch-static"]}).json()
    dup = c.post(f"/api/agents/{a['id']}/duplicate").json()
    assert dup["name"] == "Dev 1 copy"
    r = c.post("/api/agents/launch", json={"agent_ids": [a["id"], dup["id"]]})
    assert r.json()["queued"] == 2
    job = state.launcher_jobs[0]
    t = job["tickets"][0]
    assert t["base_url"].startswith("http://127.0.0.1:") and t["token"].startswith("xna_")
    assert "xenarch-static" not in t["mcp_config"]["mcpServers"]  # needs a project dir
    assert DUMMY_UPSTREAM_SECRET not in json.dumps(job)


def test_project_upload(env, tmp_path):
    c, _, _ = env
    p = c.post("/api/projects", json={"name": "demo", "kind": "windows", "authorized": True}).json()
    exe = build_minimal_pe(tmp_path / "s.exe")
    with exe.open("rb") as f:
        r = c.post(f"/api/projects/{p['id']}/artifacts", files={"file": ("s.exe", f)}, data={"authorized": "true"})
    assert r.status_code == 200 and r.json()["classification"]["type"] == "pe"
    import os
    import stat
    for f in (state_dir := c.app.state.x.settings.projects_dir / p["id"] / "original").iterdir():
        os.chmod(f, stat.S_IWRITE)
    assert state_dir.exists()


def test_legacy_bat_parse():
    text = ('@echo off\r\nset "OPENAI_BASE_URL=https://a.trycloudflare.com/v1"\r\n'
            'set "OPENAI_API_KEY=sk-abc"\r\nset "OPENAI_MODEL=qwen3.8-27b"\r\n')
    assert parse_bat(text) == {"OPENAI_BASE_URL": "https://a.trycloudflare.com/v1", "OPENAI_API_KEY": "sk-abc",
                               "OPENAI_MODEL": "qwen3.8-27b"}


def test_unreadable_secret_is_reported_not_500(env):
    """After a service-account password reset DPAPI cannot decrypt old secrets: explain, never crash."""
    from xenarch.vault.store import VaultUnreadable

    c, state, _fake = env
    setup_pin_and_key(c)
    backend = state.vault.backend
    orig_get = backend.get

    def broken_get(name):
        if name in backend.names():
            raise VaultUnreadable(name)
        return orig_get(name)

    backend.get = broken_get
    st = c.get("/api/status")
    assert st.status_code == 200 and st.json()["vast_configured"] is True
    acc = c.get("/api/vast/account")
    assert acc.status_code == 409 and "cannot be decrypted" in acc.json()["detail"]
    refs = c.get("/api/secrets").json()["secrets"]
    assert refs and all(r["readable"] is False for r in refs)
