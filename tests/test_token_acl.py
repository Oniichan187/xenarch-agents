import os

import pytest

from xenarch.core import security


def test_token_acl_grants_readers(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(security.os, "name", "nt")
    monkeypatch.setenv("USERNAME", "xenarch-svc")
    import subprocess

    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    p = tmp_path / "management.token"
    security.write_private_file(p, "xnm_DUMMY", ("PC\alice",))
    assert p.read_text(encoding="utf-8") == "xnm_DUMMY"
    args = calls[-1]
    assert args[:4] == ["icacls", str(p), "/inheritance:r", "/grant:r"]
    assert "xenarch-svc:(R,W,D)" in args
    assert "PC\alice:(R)" in args
    assert not any("DUMMY" in a for a in args)


@pytest.mark.skipif(os.name == "nt", reason="non-Windows no-op path")
def test_token_acl_noop_off_windows(tmp_path):
    security.apply_private_acl(tmp_path / "x", ("a\b",))
