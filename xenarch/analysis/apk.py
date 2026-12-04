"""Static APK inventory (zip-level, no execution). Manifest decoding uses Androguard if installed."""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path
from typing import Any


def analyze_apk(path: Path) -> dict[str, Any]:
    out: dict[str, Any] = {"observed": {}, "inferred": {}, "not_examined": []}
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        dex = sorted(n for n in names if re.fullmatch(r"classes\d*\.dex", n))
        libs: dict[str, list[str]] = {}
        for n in names:
            m = re.fullmatch(r"lib/([^/]+)/([^/]+\.so)", n)
            if m:
                libs.setdefault(m.group(1), []).append(m.group(2))
        certs = [n for n in names if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", n, re.I)]
        dex_hashes = {d: hashlib.sha256(z.read(d)).hexdigest() for d in dex}
        out["observed"].update({
            "entries": len(names), "dex_files": dex_hashes, "native_libs": libs,
            "v1_signature_files": certs, "assets": sum(1 for n in names if n.startswith("assets/")),
            "has_resources_arsc": "resources.arsc" in names,
            "kotlin_metadata": any(n.startswith("kotlin/") or n.endswith(".kotlin_module") for n in names),
            "flutter": any("libflutter.so" in n for n in names),
            "react_native": any("libreactnativejni.so" in n or n.endswith("index.android.bundle") for n in names),
            "unity": any("libunity.so" in n for n in names),
        })
    try:
        from androguard.core.apk import APK  # type: ignore[import-not-found]

        a = APK(str(path))
        out["observed"]["manifest"] = {
            "package": a.get_package(), "version_name": a.get_androidversion_name(),
            "version_code": a.get_androidversion_code(), "min_sdk": a.get_min_sdk_version(),
            "target_sdk": a.get_target_sdk_version(), "permissions": sorted(a.get_permissions()),
            "activities": a.get_activities()[:500], "services": a.get_services()[:500],
            "receivers": a.get_receivers()[:500], "providers": a.get_providers()[:500],
            "debuggable": a.get_attribute_value("application", "debuggable"),
            "allow_backup": a.get_attribute_value("application", "allowBackup"),
            "uses_cleartext_traffic": a.get_attribute_value("application", "usesCleartextTraffic"),
            "network_security_config": a.get_attribute_value("application", "networkSecurityConfig"),
        }
        out["observed"]["signature_schemes"] = {"v1": a.is_signed_v1(), "v2": a.is_signed_v2(), "v3": a.is_signed_v3()}
    except ImportError:
        out["not_examined"].append("AndroidManifest.xml (binary AXML) — install the 'analysis' extra (androguard)")
    except Exception as e:  # malformed input must not crash the pipeline
        out["not_examined"].append(f"manifest decoding failed: {type(e).__name__}")
    out["not_examined"] += [
        "DEX decompilation (JADX in the analysis VM)", "Smali (apktool in the analysis VM)",
        "Native library pseudocode (Ghidra/radare2 in the analysis VM)", "Runtime behaviour (isolated lab only)",
    ]
    return out
