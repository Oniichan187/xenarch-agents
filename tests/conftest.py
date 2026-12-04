from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from xenarch.api.bootstrap import build_state
from xenarch.core.config import Settings
from xenarch.core.db import Database
from xenarch.vault.store import MemoryBackend, Vault, isolation_status

DUMMY_UPSTREAM_SECRET = "sk-DUMMY-upstream-secret-1234567890"
DUMMY_VAST_SECRET = "vast-DUMMY-management-key-abcdef123456"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(home=tmp_path / "home", allow_same_user_mode=True)
    s.ensure_dirs()
    return s


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.db_path)
    yield d
    d.close()


@pytest.fixture
def vault() -> Vault:
    return Vault(MemoryBackend(), isolation_status(allow_same_user=True))


@pytest.fixture
def state(settings: Settings, db: Database, vault: Vault):
    return build_state(settings, db=db, vault=vault)


def build_minimal_pe(path: Path, *, dll: bool = False, dotnet: bool = False) -> Path:
    """Write a tiny, harmless, non-functional PE32+ image (headers + one empty .text section).

    Generated at test time so no binaries are committed to the repository."""
    e_lfanew = 0x80
    dos = bytearray(e_lfanew)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, e_lfanew)
    chars = 0x0022 | (0x2000 if dll else 0)
    coff = struct.pack("<4sHHIIIHH", b"PE\0\0", 0x8664, 1, 0x5F000000, 0, 0, 240, chars)
    opt = bytearray(240)
    struct.pack_into("<HBBIIIIIQIIHHHHHHIIIIHHQQQQII", opt, 0,
                     0x20B, 14, 0, 0x200, 0, 0, 0x1000, 0x1000, 0x140000000, 0x1000, 0x200,
                     6, 0, 0, 0, 6, 0, 0, 0x2000, 0x200, 0, 3, 0x8160,
                     0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
    if dotnet:
        struct.pack_into("<II", opt, 112 + 14 * 8, 0x1000, 0x48)
    sect = struct.pack("<8sIIIIIIHHI", b".text\0\0\0", 0x200, 0x1000, 0x200, 0x200, 0, 0, 0, 0, 0x60000020)
    headers = bytes(dos) + coff + bytes(opt) + sect
    headers += b"\0" * (0x200 - len(headers))
    body = b"\xc3" + b"\0" * 0x1FF
    path.write_bytes(headers + body)
    return path


def build_minimal_apk(path: Path) -> Path:
    """Harmless APK-shaped zip (not installable): manifest placeholder + DEX header + native lib name."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", b"\x03\x00\x08\x00" + b"\0" * 28)
        z.writestr("classes.dex", b"dex\n035\0" + b"\0" * 104)
        z.writestr("lib/arm64-v8a/libdemo.so", b"\x7fELF\x02\x01\x01" + b"\0" * 57)
        z.writestr("META-INF/CERT.RSA", b"\0" * 16)
        z.writestr("resources.arsc", b"\0" * 8)
    return path
