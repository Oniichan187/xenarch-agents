from __future__ import annotations

import json
import logging

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from tests.conftest import DUMMY_UPSTREAM_SECRET
from xenarch.proxy.app import create_proxy_app
from xenarch.proxy.profiles import ProfileError, ProfileStore, validate_base_url
from xenarch.proxy.tokens import TokenStore
from xenarch.vault.store import SecretKind

UP = "https://upstream.example.test/v1"


@pytest.fixture
async def setup(settings, db, vault):
    ref = vault.put(SecretKind.INFERENCE, "p1", DUMMY_UPSTREAM_SECRET)
    prof = await ProfileStore(db).upsert(name="p1", base_url=UP, models=["qwen-test"], secret_ref=ref)
    other = await ProfileStore(db).upsert(name="p2", base_url="https://other.example.test/v1", models=["other"],
                                          secret_ref=None)
    _tid, tok = await TokenStore(db).issue("t", allowed_profiles=[prof.id], allowed_models=["qwen-test"])
    return prof, other, tok


def client(settings, db, vault, transport=None):
    app = create_proxy_app(settings, db, vault, transport=transport)
    return TestClient(app, base_url=f"http://127.0.0.1:{settings.proxy_port}")


async def test_auth_required(settings, db, vault, setup):
    c = client(settings, db, vault)
    assert c.get("/v1/models").status_code == 401
    assert c.get("/v1/models", headers={"Authorization": "Bearer xna_wrong"}).status_code == 401


async def test_dns_rebinding_host_rejected(settings, db, vault, setup):
    _p, _o, tok = setup
    app = create_proxy_app(settings, db, vault)
    c = TestClient(app, base_url="http://evil.example:8766")
    assert c.get("/v1/models", headers={"Authorization": f"Bearer {tok}"}).status_code == 421


async def test_models_filtered_by_token(settings, db, vault, setup):
    _p, _o, tok = setup
    r = client(settings, db, vault).get("/v1/models", headers={"Authorization": f"Bearer {tok}"})
    assert [m["id"] for m in r.json()["data"]] == ["qwen-test"]


async def test_forward_injects_upstream_key_and_hides_it(settings, db, vault, setup, caplog):
    _p, _o, tok = setup
    caplog.set_level(logging.DEBUG)
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(f"{UP}/chat/completions").mock(return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
            headers={"set-cookie": "a=b"}))
        c = client(settings, db, vault, transport=httpx.MockTransport(lambda r: mock.handler(r)))
        r = c.post("/v1/chat/completions", headers={"Authorization": f"Bearer {tok}"},
                   json={"model": "qwen-test", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200
        sent = route.calls.last.request
        assert sent.headers["authorization"] == f"Bearer {DUMMY_UPSTREAM_SECRET}"
        assert tok not in sent.headers.get("authorization", "")
        assert "set-cookie" not in r.headers
        assert DUMMY_UPSTREAM_SECRET not in r.text
    assert DUMMY_UPSTREAM_SECRET not in caplog.text
    stats = await db.fetchall("SELECT * FROM inference_stats")
    assert stats[0]["completion_tokens"] == 1


async def test_model_not_permitted(settings, db, vault, setup):
    _p, _o, tok = setup
    r = client(settings, db, vault).post("/v1/chat/completions", headers={"Authorization": f"Bearer {tok}"},
                                         json={"model": "other", "messages": []})
    assert r.status_code == 403


async def test_route_allowlist(settings, db, vault, setup):
    _p, _o, tok = setup
    c = client(settings, db, vault)
    r = c.post("/v1/files", headers={"Authorization": f"Bearer {tok}"}, json={"model": "qwen-test"})
    assert r.status_code == 404


async def test_streaming_passthrough(settings, db, vault, setup):
    _p, _o, tok = setup
    sse = (b'data: {"choices":[{"delta":{"content":"O"}}]}\n\n'
           b'data: {"choices":[{"delta":{"content":"K"}}],"usage":{"prompt_tokens":5,"completion_tokens":2}}\n\n'
           b"data: [DONE]\n\n")

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    c = client(settings, db, vault, transport=httpx.MockTransport(handler))
    with c.stream("POST", "/v1/chat/completions", headers={"Authorization": f"Bearer {tok}"},
                  json={"model": "qwen-test", "stream": True, "messages": []}) as r:
        body = b"".join(r.iter_raw())
    assert body == sse
    assert r.headers["content-type"].startswith("text/event-stream")
    stats = await db.fetchall("SELECT * FROM inference_stats")
    assert stats[-1]["completion_tokens"] == 2 and stats[-1]["stream"] == 1


async def test_redirect_refused(settings, db, vault, setup):
    _p, _o, tok = setup
    transport = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://attacker.test/"}))
    r = client(settings, db, vault, transport=transport).post(
        "/v1/chat/completions", headers={"Authorization": f"Bearer {tok}"}, json={"model": "qwen-test", "messages": []})
    assert r.status_code == 502


async def test_revoked_token(settings, db, vault, setup):
    store = TokenStore(db)
    tid, tok = await store.issue("x")
    c = client(settings, db, vault)
    assert c.get("/v1/models", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    await store.revoke(tid)
    assert c.get("/v1/models", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


async def test_rate_limit(settings, db, vault, setup):
    settings.token_rate_per_minute = 3
    _p, _o, tok = setup
    c = client(settings, db, vault)
    codes = [c.get("/v1/models", headers={"Authorization": f"Bearer {tok}"}).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_base_url_validation():
    with pytest.raises(ProfileError):
        validate_base_url("http://10.0.0.5:8080/v1")
    with pytest.raises(ProfileError):
        validate_base_url("https://user:pw@host/v1")
    with pytest.raises(ProfileError):
        validate_base_url("file:///etc/passwd")
    assert validate_base_url("http://127.0.0.1:9000/v1/") == "http://127.0.0.1:9000/v1"
