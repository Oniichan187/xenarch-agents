from __future__ import annotations

import logging
import sys

import pytest

from xenarch.core.logging import JsonRedactingFormatter, redact
from xenarch.core.security import hash_pin, verify_pin
from xenarch.vault.store import MemoryBackend, SecretKind, Vault, VaultError, isolation_status


def test_vault_refuses_writes_when_not_isolated():
    v = Vault(MemoryBackend(), isolation_status(allow_same_user=False))
    if not v.status.isolated:
        with pytest.raises(VaultError):
            v.put(SecretKind.INFERENCE, "x", "secret")


def test_vault_roundtrip_and_names():
    v = Vault(MemoryBackend(), isolation_status(allow_same_user=True))
    ref = v.put(SecretKind.HUGGINGFACE, "default", "  hf_abc  ")
    assert ref == "huggingface.default" and v.get(ref) == "hf_abc"
    with pytest.raises(VaultError):
        v.put(SecretKind.OTHER, "../evil", "x")


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")
def test_dpapi_backend_encrypts(tmp_path):
    from xenarch.vault.store import DpapiBackend

    b = DpapiBackend(tmp_path)
    b.put("inference.t", b"sk-DUMMY-plaintext-value")
    raw = (tmp_path / "inference.t.dpapi").read_bytes()
    assert b"sk-DUMMY-plaintext-value" not in raw
    assert b.get("inference.t") == b"sk-DUMMY-plaintext-value"


def test_redaction():
    s = redact('Authorization: Bearer abcdefghijklmnop api_key="sk-12345678901234" token=xna_aaaaaaaaaaaa')
    assert "abcdefghijklmnop" not in s and "sk-12345678901234" not in s and "xna_aaaaaaaaaaaa" not in s


def test_log_formatter_redacts():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "key sk-SECRETSECRETSECRET used", None, None)
    assert "SECRETSECRET" not in JsonRedactingFormatter().format(rec)


def test_pin_hash():
    h = hash_pin("123456")
    assert verify_pin("123456", h) and not verify_pin("654321", h) and "123456" not in h
