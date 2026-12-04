"""Content-based file classification (magic bytes, not file extensions)."""

from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pe_kind(head: bytes, data_len: int) -> dict[str, Any] | None:
    if len(head) < 0x40 or head[:2] != b"MZ":
        return None
    e_lfanew = struct.unpack_from("<I", head, 0x3C)[0]
    if e_lfanew + 0x18 > len(head) or head[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        return {"type": "mz_dos", "label": "MZ executable without valid PE header (DOS stub or truncated)"}
    machine, _nsec = struct.unpack_from("<HH", head, e_lfanew + 4)
    chars = struct.unpack_from("<H", head, e_lfanew + 22)[0]
    opt = e_lfanew + 24
    magic = struct.unpack_from("<H", head, opt)[0] if opt + 2 <= len(head) else 0
    pe_fmt = {0x10B: "PE32", 0x20B: "PE32+"}.get(magic, "unknown")
    arch = {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64", 0x1C4: "arm"}.get(machine, hex(machine))
    is_dll = bool(chars & 0x2000)
    # CLR runtime header = data directory 14
    dd_off = opt + (96 if magic == 0x10B else 112)
    clr = False
    if dd_off + 15 * 8 <= len(head):
        rva, size = struct.unpack_from("<II", head, dd_off + 14 * 8)
        clr = rva != 0 and size != 0
    return {"type": "pe", "format": pe_fmt, "arch": arch, "dll": is_dll, "dotnet": clr,
            "label": f"{pe_fmt} {arch} {'DLL' if is_dll else 'EXE'}{' (.NET/CLR)' if clr else ''}"}


def classify(path: Path) -> dict[str, Any]:
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(4096)
    pe = _pe_kind(head, size)
    if pe:
        return pe
    if head[:4] == b"\x7fELF":
        cls = {1: "ELF32", 2: "ELF64"}.get(head[4], "ELF?")
        machine = struct.unpack_from("<H", head, 18)[0] if len(head) > 20 else 0
        arch = {0x28: "arm", 0xB7: "arm64", 0x3E: "x86_64", 0x03: "x86"}.get(machine, hex(machine))
        return {"type": "elf", "format": cls, "arch": arch, "label": f"{cls} {arch}"}
    if head[:4] == b"dex\n":
        return {"type": "dex", "version": head[4:7].decode(errors="replace"), "label": "Android DEX"}
    if head[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile:
            return {"type": "zip", "label": "ZIP (corrupt)"}
        if "AndroidManifest.xml" in names and any(n.startswith("classes") and n.endswith(".dex") for n in names):
            return {"type": "apk", "label": "Android APK"}
        if "base/manifest/AndroidManifest.xml" in names:
            return {"type": "aab", "label": "Android App Bundle"}
        if any(n.endswith(".apk") for n in names) and "toc.pb" in names or "info.json" in names:
            return {"type": "apk_set", "label": "APK set / split package container"}
        if "META-INF/MANIFEST.MF" in names:
            return {"type": "jar", "label": "Java archive"}
        return {"type": "zip", "label": "ZIP archive"}
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return {"type": "ole", "label": "OLE compound file (e.g. MSI)", "supported": False}
    return {"type": "unknown", "label": "Unknown / unsupported format", "supported": False}
