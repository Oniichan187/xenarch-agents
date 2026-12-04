"""GPU provider interface. Implementations must only use documented provider APIs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class ImplStatus(StrEnum):
    IMPLEMENTED = "implemented"
    PARTIAL = "partial"
    PLANNED = "planned"


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class OfferFilter:
    gpu_name: str | None = None
    num_gpus_min: int | None = None
    num_gpus_max: int | None = None
    gpu_ram_gb_min: float | None = None
    total_vram_gb_min: float | None = None
    max_dph: float | None = None
    max_dph_per_gb_vram: float | None = None
    cpu_cores_min: int | None = None
    cpu_ram_gb_min: float | None = None
    disk_gb_min: float | None = None
    inet_down_min: float | None = None
    pcie_bw_min: float | None = None
    cuda_min: float | None = None
    reliability_min: float | None = None
    country: str | None = None
    rent_type: str = "on-demand"  # on-demand | bid | reserved
    verified_only: bool = True
    storage_gb: float = 20.0
    order: str = "dph_total"
    limit: int = 64


@dataclass
class Offer:
    provider: str
    offer_id: str
    gpu_name: str
    num_gpus: int
    gpu_ram_gb: float
    total_vram_gb: float
    dph_total: float
    dph_per_gb_vram: float | None
    cpu_cores: float | None
    cpu_ram_gb: float | None
    disk_gb: float | None
    inet_down_mbps: float | None
    inet_up_mbps: float | None
    pcie_bw_gbps: float | None
    cuda_max: float | None
    reliability: float | None
    location: str | None
    rent_type: str
    storage_cost_per_gb_month: float | None
    inet_down_cost_per_gb: float | None
    inet_up_cost_per_gb: float | None
    min_bid: float | None
    verified: bool | None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("raw", None)
        return d


@dataclass
class Instance:
    provider: str
    instance_id: str
    label: str | None
    status: str
    intended_status: str | None
    gpu_name: str | None
    num_gpus: int | None
    gpu_util: float | None
    gpu_temp: float | None
    vram_gb: float | None
    vram_used_gb: float | None
    dph_total: float | None
    storage_cost_per_hour: float | None
    start_date: float | None
    duration_s: float | None
    ssh_host: str | None
    ssh_port: int | None
    image: str | None
    status_msg: str | None
    location: str | None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("raw", None)
        return d


@dataclass
class AccountInfo:
    provider: str
    balance_usd: float | None
    credit_usd: float | None
    username: str | None
    raw_fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class LaunchSpec:
    image: str
    disk_gb: float
    label: str
    onstart: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    runtype: str = "ssh"  # ssh | jupyter | args
    bid_price: float | None = None
    args: list[str] | None = None


class GpuProvider(Protocol):
    name: str
    status: ImplStatus

    async def account(self) -> AccountInfo: ...
    async def search_offers(self, f: OfferFilter) -> list[Offer]: ...
    async def list_instances(self) -> list[Instance]: ...
    async def get_instance(self, instance_id: str) -> Instance | None: ...
    async def create_instance(self, offer_id: str, spec: LaunchSpec) -> str: ...
    async def start_instance(self, instance_id: str) -> None: ...
    async def stop_instance(self, instance_id: str) -> None: ...
    async def reboot_instance(self, instance_id: str) -> None: ...
    async def destroy_instance(self, instance_id: str) -> None: ...
    async def instance_logs(self, instance_id: str, tail: int = 200) -> str: ...


PROVIDER_CATALOG: list[dict[str, str]] = [
    {"name": "vast", "label": "Vast.ai", "status": ImplStatus.IMPLEMENTED,
     "notes": "Based on the official vast-cli request shapes (console.vast.ai/api/v0 and /api/v1/instances)."},
    {"name": "manual", "label": "Manual OpenAI-compatible endpoint / own server", "status": ImplStatus.IMPLEMENTED,
     "notes": "Register any OpenAI-compatible base URL as a server profile; no provisioning."},
    {"name": "runpod", "label": "RunPod", "status": ImplStatus.PLANNED, "notes": "Interface reserved; not implemented."},
    {"name": "tensordock", "label": "TensorDock", "status": ImplStatus.PLANNED,
     "notes": "Interface reserved; not implemented."},
]
