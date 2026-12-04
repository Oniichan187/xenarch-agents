"""Wire services together and run the trusted service (management API + inference proxy)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import uvicorn

from xenarch.agents.service import AgentService
from xenarch.analysis.pipeline import ProjectService
from xenarch.api.management import create_management_app
from xenarch.api.state import VAST_KEY_REF, AppState
from xenarch.api.watchdog import run_watchdog
from xenarch.budget.service import ActionService, BudgetService
from xenarch.core.config import Settings, get_settings
from xenarch.core.db import Database
from xenarch.core.security import MGMT_TOKEN_PREFIX, apply_private_acl, hash_token, new_token, write_private_file
from xenarch.mcp.registry import McpRegistry
from xenarch.models.deploy import DeploymentRunner, TunnelManager
from xenarch.providers.vast import VastProvider
from xenarch.proxy.app import create_proxy_app
from xenarch.proxy.profiles import ProfileStore
from xenarch.proxy.tokens import TokenStore
from xenarch.sandbox.hyperv import HyperVController
from xenarch.vault.store import Vault, open_vault

log = logging.getLogger("xenarch")


def load_or_create_token(path: Path, prefix: str, readers: tuple[str, ...] = ()) -> str:
    if path.exists():
        apply_private_acl(path, readers)  # re-apply: the reader list may have changed since creation
        return path.read_text(encoding="utf-8").strip()
    tok = new_token(prefix)
    write_private_file(path, tok, readers)
    return tok


def build_state(settings: Settings, db: Database | None = None, vault: Vault | None = None) -> AppState:
    db = db or Database(settings.db_path)
    vault = vault or open_vault(settings.vault_dir, settings.allow_same_user_mode)
    vast = VastProvider(lambda: vault.get(VAST_KEY_REF), base_url=settings.vast_api_url)
    budget = BudgetService(db)
    profiles = ProfileStore(db)
    tunnels = TunnelManager(settings.vault_dir)
    readers = tuple(r.strip() for r in settings.token_readers.split(",") if r.strip())
    mgmt = load_or_create_token(settings.run_dir / "management.token", MGMT_TOKEN_PREFIX, readers)
    launcher = load_or_create_token(settings.run_dir / "launcher.token", "xnl_", readers)
    return AppState(
        settings=settings, db=db, vault=vault, vast=vast, budget=budget, actions=ActionService(db, budget),
        profiles=profiles, tokens=TokenStore(db), agents=AgentService(db), mcp=McpRegistry(db),
        projects=ProjectService(db, settings.projects_dir),
        hyperv=HyperVController(settings.home / "vms", settings.home / "images"),
        tunnels=tunnels, deployer=DeploymentRunner(db, vault, vast, profiles, tunnels),
        management_token_hash=hash_token(mgmt), launcher_token_hash=hash_token(launcher),
    )


async def serve(role: str = "all") -> None:
    settings = get_settings()
    state = build_state(settings)
    await state.mcp.sync_defaults()
    servers = []
    if role in ("all", "management"):
        mgmt_app = create_management_app(state)
        servers.append(uvicorn.Server(uvicorn.Config(mgmt_app, host=settings.management_host,
                                                     port=settings.management_port, log_config=None,
                                                     proxy_headers=False, server_header=False)))
    if role in ("all", "proxy"):
        proxy_app = create_proxy_app(settings, state.db, state.vault)
        servers.append(uvicorn.Server(uvicorn.Config(proxy_app, host=settings.proxy_host, port=settings.proxy_port,
                                                     log_config=None, proxy_headers=False, server_header=False)))
        if settings.guest_proxy_host:
            guest_app = create_proxy_app(settings, state.db, state.vault,
                                         extra_hosts={f"{settings.guest_proxy_host}:{settings.guest_proxy_port}"})
            servers.append(uvicorn.Server(uvicorn.Config(guest_app, host=settings.guest_proxy_host,
                                                         port=settings.guest_proxy_port, log_config=None,
                                                         proxy_headers=False, server_header=False)))
    if not state.vault.status.isolated:
        log.warning("vault is NOT isolated from agents (running as %s). Upstream secrets cannot be stored unless "
                    "XENARCH_ALLOW_SAME_USER_MODE=1. Install the service for isolation.",
                    state.vault.status.process_user)
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    if role in ("all", "management"):
        tasks.append(asyncio.create_task(run_watchdog(state)))
    try:
        await asyncio.gather(*tasks)
    finally:
        state.tunnels.close_all()
        await state.vast.aclose()
