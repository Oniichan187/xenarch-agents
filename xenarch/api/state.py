"""Application state container shared by management routes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from xenarch.agents.service import AgentService
from xenarch.analysis.pipeline import ProjectService
from xenarch.budget.service import ActionService, BudgetService
from xenarch.core.config import Settings
from xenarch.core.db import Database
from xenarch.mcp.registry import McpRegistry
from xenarch.models.deploy import DeploymentRunner, TunnelManager
from xenarch.providers.vast import VastProvider
from xenarch.proxy.profiles import ProfileStore
from xenarch.proxy.tokens import TokenStore
from xenarch.sandbox.hyperv import HyperVController
from xenarch.vault.store import SecretKind, Vault

VAST_KEY_REF = Vault.ref(SecretKind.VAST_MANAGEMENT, "default")


@dataclass
class AppState:
    settings: Settings
    db: Database
    vault: Vault
    vast: VastProvider
    budget: BudgetService
    actions: ActionService
    profiles: ProfileStore
    tokens: TokenStore
    agents: AgentService
    mcp: McpRegistry
    projects: ProjectService
    hyperv: HyperVController
    tunnels: TunnelManager
    deployer: DeploymentRunner
    management_token_hash: str
    launcher_token_hash: str
    launcher_jobs: list[dict[str, Any]] = field(default_factory=list)
    launcher_last_seen: float = 0.0
    sessions: list[dict[str, Any]] = field(default_factory=list)
    last_account: dict[str, Any] | None = None
    last_poll_error: str | None = None
