"""Central configuration and filesystem layout.

All paths derive from XENARCH_HOME. The trusted service installer points XENARCH_HOME at a
directory whose ACL only grants the Xenarch service account and Administrators access
(see scripts/install-service.ps1). In development it defaults to %LOCALAPPDATA%/Xenarch.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_home() -> Path:
    # Same rule as Get-XenarchHome in scripts/common.ps1: an installed service owns %ProgramData%\Xenarch,
    # so CLI commands (migrate-legacy, ui-url, launcher) must talk to it even without XENARCH_HOME.
    pd = os.environ.get("ProgramData")
    if pd and (Path(pd) / "Xenarch" / "installed.json").exists():
        return Path(pd) / "Xenarch"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "Xenarch"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="XENARCH_", extra="ignore")

    home: Path = Field(default_factory=_default_home)
    management_host: str = "127.0.0.1"
    management_port: int = 8765
    proxy_host: str = "127.0.0.1"
    proxy_port: int = 8766
    # Optional second proxy listener bound to the Hyper-V internal switch host address.
    guest_proxy_host: str | None = None
    guest_proxy_port: int = 8767
    # SSH target of the agent VM (user@ip) and its pinned known_hosts file, for guest-runtime agents.
    guest_ssh_target: str | None = None
    guest_known_hosts: str | None = None
    vast_api_url: str = "https://console.vast.ai"
    # Insecure same-user mode: proxy/vault run as the interactive user. Disabled by default;
    # the management API refuses to store upstream secrets unless the user opts in explicitly.
    allow_same_user_mode: bool = False
    # Accounts (DOMAIN\user, comma-separated) that may read run\management.token and run\launcher.token.
    # Set by the installer for the interactive user; the service applies it because only the file's
    # owner can change its ACL.
    token_readers: str = ""
    upstream_timeout_s: float = 600.0
    upstream_connect_timeout_s: float = 15.0
    max_concurrency_per_profile: int = 4
    token_rate_per_minute: int = 120

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def vault_dir(self) -> Path:
        return self.home / "vault"

    @property
    def run_dir(self) -> Path:
        return self.home / "run"

    @property
    def projects_dir(self) -> Path:
        return self.home / "projects"

    @property
    def log_dir(self) -> Path:
        return self.home / "logs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "xenarch.sqlite3"

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.vault_dir, self.run_dir, self.projects_dir, self.log_dir):
            try:
                p.mkdir(parents=True, exist_ok=True)
            except PermissionError:
                # The interactive user (launcher, ui-url) may only traverse the service home.
                if not p.parent.exists():
                    raise


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
