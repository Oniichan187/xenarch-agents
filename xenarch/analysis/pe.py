"""Static PE analysis via pefile (no execution)."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

import pefile

INSTALLER_MARKERS = {
    b"Nullsoft.NSIS": "NSIS installer",
    b"Inno Setup": "Inno Setup installer",
    b"InstallShield": "InstallShield installer",
    b"WiX Toolset": "WiX bundle",
    b"app.asar": "Electron application (app.asar referenced)",
    b"electron.asar": "Electron runtime",
    b"PyInstaller": "PyInstaller bundle",
    b"DOTNET_BUNDLE": ".NET single-file bundle (marker)",
    b"UPX!": "UPX packed",
}


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    c = Counter(data)
    n = len(data)
    return -sum(v / n * math.log2(v / n) for v in c.values())


def analyze_pe(path: Path, max_imports: int = 2000) -> dict[str, Any]:
    pe = pefile.PE(str(path), fast_load=True)
    try:
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DEBUG"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR"],
        ])
        fh, oh = pe.FILE_HEADER, pe.OPTIONAL_HEADER
        sections = [{
            "name": s.Name.rstrip(b"\0").decode(errors="replace"),
            "virtual_address": hex(s.VirtualAddress), "virtual_size": s.Misc_VirtualSize,
            "raw_size": s.SizeOfRawData, "entropy": round(s.get_entropy(), 3),
            "characteristics": hex(s.Characteristics),
        } for s in pe.sections]
        imports: dict[str, list[str]] = {}
        count = 0
        for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            dll = entry.dll.decode(errors="replace")
            names = []
            for imp in entry.imports:
                if count >= max_imports:
                    break
                names.append(imp.name.decode(errors="replace") if imp.name else f"ord_{imp.ordinal}")
                count += 1
            imports[dll] = names
        exports = []
        exp = getattr(pe, "DIRECTORY_ENTRY_EXPORT", None)
        if exp:
            for s in exp.symbols[:2000]:
                exports.append({"name": s.name.decode(errors="replace") if s.name else None,
                                "ordinal": s.ordinal, "address": hex(s.address)})
        debug = []
        for d in getattr(pe, "DIRECTORY_ENTRY_DEBUG", []):
            entry = getattr(d, "entry", None)
            pdb = getattr(entry, "PdbFileName", None) if entry else None
            debug.append({"type": d.struct.Type, "pdb": pdb.rstrip(b"\0").decode(errors="replace") if pdb else None})
        resources = []
        res = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
        if res:
            for t in res.entries[:64]:
                tname = str(t.name) if t.name else pefile.RESOURCE_TYPE.get(t.struct.Id, str(t.struct.Id))
                n = len(t.directory.entries) if hasattr(t, "directory") else 0
                resources.append({"type": tname, "entries": n})
        sec_dir = oh.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        overlay_off = pe.get_overlay_data_start_offset()
        data = path.read_bytes()
        markers = sorted({label for m, label in INSTALLER_MARKERS.items() if m in data})
        is_dotnet = oh.DATA_DIRECTORY[14].VirtualAddress != 0
        return {
            "observed": {
                "machine": hex(fh.Machine), "timestamp": fh.TimeDateStamp, "characteristics": hex(fh.Characteristics),
                "subsystem": pefile.SUBSYSTEM_TYPE.get(oh.Subsystem, oh.Subsystem),
                "entry_point": hex(oh.AddressOfEntryPoint), "image_base": hex(oh.ImageBase),
                "dll_characteristics": hex(oh.DllCharacteristics),
                "aslr": bool(oh.DllCharacteristics & 0x40), "dep_nx": bool(oh.DllCharacteristics & 0x100),
                "cfg": bool(oh.DllCharacteristics & 0x4000),
                "sections": sections, "imports": imports, "import_count": count, "exports": exports,
                "resources": resources, "debug": debug, "dotnet_clr_header": is_dotnet,
                "authenticode_present": sec_dir.VirtualAddress != 0 and sec_dir.Size != 0,
                "overlay_bytes": (len(data) - overlay_off) if overlay_off else 0,
                "imphash": pe.get_imphash() or None,
                "markers": markers,
            },
            "inferred": {
                "packed_suspected": any(s["entropy"] > 7.2 and s["raw_size"] > 4096 for s in sections)
                or "UPX packed" in markers,
            },
            "not_examined": [
                "Authenticode signature validity (presence only; verify with signtool/osslsigncode in a guest)",
                "Function-level disassembly / decompilation (run Ghidra or radare2 in the analysis VM)",
                ".NET IL / metadata (use ilspycmd in the analysis VM)" if is_dotnet else None,
            ],
        }
    finally:
        pe.close()
