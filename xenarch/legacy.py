"""Migrate the pre-Xenarch prototype (Qwen-Agent.bat with a plaintext key) into the vault.

Reads OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL from the batch file, sends them to the
management API (key -> vault, never printed), and creates a server profile. Afterwards the user
should delete the key from the .bat file (the command prints how).
"""

from __future__ import annotations

import getpass
import re
from pathlib import Path

import httpx

from xenarch.core.config import get_settings

_SET_RE = re.compile(r'^\s*set\s+"?(OPENAI_BASE_URL|OPENAI_API_KEY|OPENAI_MODEL)=([^"\r\n]*)"?\s*$', re.I | re.M)


def parse_bat(text: str) -> dict[str, str]:
    return {m.group(1).upper(): m.group(2).strip() for m in _SET_RE.finditer(text)}


def migrate(bat: str, profile_name: str) -> int:
    vals = parse_bat(Path(bat).read_text(encoding="utf-8", errors="replace"))
    missing = [k for k in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL") if not vals.get(k)]
    if missing:
        print(f"Could not find {', '.join(missing)} in {bat}")
        return 2
    s = get_settings()
    token = (s.run_dir / "management.token").read_text(encoding="utf-8").strip()
    url = f"http://127.0.0.1:{s.management_port}"
    with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=20, trust_env=False) as c:
        if not c.get("/api/status").json().get("pin_set"):
            print("No confirmation PIN is set yet. Choose one now (min. 6 characters, input is hidden).")
            print("It is required for every payment and secret change; Xenarch cannot recover it.")
            new = getpass.getpass("New PIN: ")
            if new != getpass.getpass("Repeat PIN: "):
                print("The PINs do not match. Nothing was changed.")
                return 1
            r = c.post("/api/security/pin", json={"new_pin": new})
            if r.status_code != 200:
                print(f"Setting the PIN failed: {r.status_code} {r.json().get('detail')}")
                return 1
            pin = new
        else:
            pin = getpass.getpass("Xenarch confirmation PIN: ")
        r = c.post("/api/secrets", json={"kind": "inference", "id": profile_name, "value": vals["OPENAI_API_KEY"],
                                         "pin": pin})
        if r.status_code != 200:
            print(f"Storing the key failed: {r.status_code} {r.json().get('detail')}")
            return 1
        ref = r.json()["ref"]
        r = c.post("/api/profiles", json={"name": profile_name, "base_url": vals["OPENAI_BASE_URL"],
                                          "models": [vals["OPENAI_MODEL"]], "secret_ref": ref})
        if r.status_code != 200:
            print(f"Creating the profile failed: {r.status_code} {r.json().get('detail')}")
            return 1
    print(f"Imported profile '{profile_name}' ({vals['OPENAI_BASE_URL']}, model {vals['OPENAI_MODEL']}).")
    print("The key is now in the Xenarch vault. Remove it from the old batch files and rotate it on the server:")
    print(f"  {bat}  ->  delete the OPENAI_API_KEY line")
    return 0
