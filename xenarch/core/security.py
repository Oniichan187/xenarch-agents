"""Local API protection: bearer tokens, DNS-rebinding/Host checks, Origin checks, PIN hashing."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import stat
from pathlib import Path

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response

MGMT_TOKEN_PREFIX = "xnm_"  # noqa: S105 - prefix, not a secret
AGENT_TOKEN_PREFIX = "xna_"  # noqa: S105


def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def apply_private_acl(path: Path, readers: tuple[str, ...] = ()) -> None:
    """Restrict a file to the current account, plus read access for the given accounts (Windows only).

    Only the owner may rewrite the DACL of such a file, so the service grants the interactive user's
    read access itself; an elevated installer cannot do it afterwards.
    """
    if os.name != "nt":
        return
    import subprocess

    user = os.environ.get("USERNAME", "")
    if not user:
        return
    args = ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W,D)"]
    for r in readers:
        args += ["/grant:r", f"{r}:(R)"]
    subprocess.run(args, capture_output=True, check=False)


def write_private_file(path: Path, content: str, readers: tuple[str, ...] = ()) -> None:
    """Write a file readable only by the current account (best effort on Windows: icacls)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, path)
    apply_private_acl(path, readers)


def hash_pin(pin: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex() + "$" + dk.hex()


def verify_pin(pin: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split("$", 1)
    except ValueError:
        return False
    candidate = hash_pin(pin, bytes.fromhex(salt_hex)).split("$", 1)[1]
    return hmac.compare_digest(candidate, dk_hex)


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    """Rejects requests whose Host header is not a loopback name (DNS rebinding) and
    cross-origin browser requests (CSRF). Bearer auth is enforced separately per route."""

    def __init__(self, app, allowed_hosts: set[str], allowed_origins: set[str]):  # type: ignore[no-untyped-def]
        super().__init__(app)
        self.allowed_hosts = allowed_hosts
        self.allowed_origins = allowed_origins

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        host = request.headers.get("host", "").lower()
        if host not in self.allowed_hosts:
            return JSONResponse({"detail": "host not allowed"}, status_code=421)
        origin = request.headers.get("origin")
        if origin is not None and origin.lower() not in self.allowed_origins:
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        sec_fetch_site = request.headers.get("sec-fetch-site")
        if sec_fetch_site == "cross-site":
            return JSONResponse({"detail": "cross-site request blocked"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response


def loopback_hosts(port: int) -> set[str]:
    return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}


def loopback_origins(port: int) -> set[str]:
    return {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}


def bearer_from(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    return auth[7:].strip()
