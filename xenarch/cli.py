"""Xenarch command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from xenarch import __version__
from xenarch.core.logging import setup_logging


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="xenarch", description="Xenarch — orchestrate agents, command remote compute.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the trusted service (management API + inference proxy)")
    sv.add_argument("--role", choices=["all", "management", "proxy"], default="all")
    lc = sub.add_parser("launcher", help="run the user-side Windows Terminal launcher")
    lc.add_argument("--url", default=None)
    lc.add_argument("--token-file", default=None)
    sub.add_parser("ui-url", help="print the management UI URL with a one-time token fragment")
    sub.add_parser("readiness", help="print host isolation readiness (Hyper-V, OS support)")
    mg = sub.add_parser("migrate-legacy", help="import endpoint/key/model from the old Qwen-Agent.bat into the vault")
    mg.add_argument("bat")
    mg.add_argument("--profile-name", default="legacy-vast")
    a = ap.parse_args(argv)
    setup_logging()

    if a.cmd == "serve":
        from xenarch.api.bootstrap import serve

        asyncio.run(serve(a.role))
        return 0
    if a.cmd == "launcher":
        from pathlib import Path

        from xenarch.agents.launcher import run_launcher
        from xenarch.core.config import get_settings

        s = get_settings()
        url = a.url or f"http://{s.management_host}:{s.management_port}"
        tf = Path(a.token_file) if a.token_file else s.run_dir / "launcher.token"
        asyncio.run(run_launcher(url, tf.read_text(encoding="utf-8").strip()))
        return 0
    if a.cmd == "ui-url":
        from xenarch.core.config import get_settings

        s = get_settings()
        tok = (s.run_dir / "management.token").read_text(encoding="utf-8").strip()
        print(f"http://127.0.0.1:{s.management_port}/#token={tok}")
        return 0
    if a.cmd == "readiness":
        from xenarch.sandbox.hyperv import host_readiness

        print(json.dumps(host_readiness(), indent=2, default=str))
        return 0
    if a.cmd == "migrate-legacy":
        from xenarch.legacy import migrate

        return migrate(a.bat, a.profile_name)
    return 1


if __name__ == "__main__":
    sys.exit(main())
