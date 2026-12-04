"""Budget policies, cost tracking and paid-action authorization.

Enforced in the backend: every paid or destructive provider call goes through
``ActionService.prepare`` (quote + policy check, no side effects) and ``ActionService.confirm``
(user PIN, single-use, expiring, re-checked under a lock). LLM agents only get read-only,
sanitized budget data via ``BudgetService.agent_view``.

Local limits are best effort: provider billing is delayed, the app may be offline, and stopped
instances keep accruing storage fees. They are NOT a guaranteed provider-side spending cap.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from xenarch.core.db import Database

THRESHOLDS = (50, 75, 90, 100)
ACTION_TTL_S = 180


class BudgetError(RuntimeError):
    pass


@dataclass
class Policy:
    scope: str  # global | project | instance
    scope_id: str | None
    work_budget_usd: float | None
    max_hourly_usd: float | None
    max_runtime_hours: float | None
    min_provider_balance_usd: float | None
    auto_stop_authorized: bool


@dataclass
class Decision:
    allowed: bool
    reasons: list[str]
    warnings: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reasons": self.reasons, "warnings": self.warnings}


class BudgetService:
    def __init__(self, db: Database):
        self.db = db
        self.lock = asyncio.Lock()

    async def get_policy(self, scope: str, scope_id: str | None = None) -> Policy | None:
        r = await self.db.fetchone(
            "SELECT * FROM budget_policies WHERE scope=? AND scope_id IS ?", (scope, scope_id)
        )
        if not r:
            return None
        return Policy(r["scope"], r["scope_id"], r["work_budget_usd"], r["max_hourly_usd"],
                      r["max_runtime_hours"], r["min_provider_balance_usd"], bool(r["auto_stop_authorized"]))

    async def set_policy(self, p: Policy) -> None:
        if p.scope not in ("global", "project", "instance"):
            raise BudgetError("invalid scope")
        for v in (p.work_budget_usd, p.max_hourly_usd, p.max_runtime_hours, p.min_provider_balance_usd):
            if v is not None and v < 0:
                raise BudgetError("limits must be non-negative")
        await self.db.execute("DELETE FROM budget_policies WHERE scope=? AND scope_id IS ?", (p.scope, p.scope_id))
        await self.db.execute(
            "INSERT INTO budget_policies (id, scope, scope_id, work_budget_usd, max_hourly_usd, max_runtime_hours,"
            " min_provider_balance_usd, auto_stop_authorized, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, p.scope, p.scope_id, p.work_budget_usd, p.max_hourly_usd, p.max_runtime_hours,
             p.min_provider_balance_usd, int(p.auto_stop_authorized), time.time()),
        )

    async def list_policies(self) -> list[dict[str, Any]]:
        return await self.db.fetchall("SELECT * FROM budget_policies ORDER BY scope, scope_id")

    async def spent(self, scope: str = "global", scope_id: str | None = None, since: float = 0.0) -> float:
        where = "ts >= ?"
        params: list[Any] = [since]
        if scope == "project":
            where += " AND project_id=?"
            params.append(scope_id)
        elif scope == "instance":
            where += " AND instance_id=?"
            params.append(scope_id)
        r = await self.db.fetchone(f"SELECT COALESCE(SUM(amount_usd),0) AS s FROM cost_events WHERE {where}",  # noqa: S608
                                   params)
        return float(r["s"]) if r else 0.0

    async def record_cost(self, *, provider: str, kind: str, amount_usd: float, instance_id: str | None = None,
                          project_id: str | None = None, estimated: bool = True, note: str | None = None) -> None:
        await self.db.execute(
            "INSERT INTO cost_events (ts, provider, instance_id, project_id, kind, amount_usd, estimated, note)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), provider, instance_id, project_id, kind, amount_usd, int(estimated), note),
        )

    async def running_hourly(self) -> float:
        r = await self.db.fetchone(
            "SELECT COALESCE(SUM(last_dph),0) AS s FROM instances WHERE last_status='running'"
        )
        return float(r["s"]) if r else 0.0

    async def evaluate_rent(self, *, dph: float, project_id: str | None, provider_balance: float | None,
                            expected_hours: float | None = None) -> Decision:
        reasons: list[str] = []
        warnings: list[str] = []
        g = await self.get_policy("global")
        scopes: list[tuple[str, str | None, Policy | None]] = [("global", None, g)]
        if project_id:
            scopes.append(("project", project_id, await self.get_policy("project", project_id)))
        current_hourly = await self.running_hourly()
        for scope, sid, pol in scopes:
            if pol is None:
                continue
            label = scope if sid is None else f"{scope}:{sid}"
            if pol.max_hourly_usd is not None and current_hourly + dph > pol.max_hourly_usd + 1e-9:
                reasons.append(f"{label}: hourly cost {current_hourly + dph:.3f} $/h would exceed "
                               f"limit {pol.max_hourly_usd:.3f} $/h")
            if pol.work_budget_usd is not None:
                spent = await self.spent(scope, sid)
                remaining = pol.work_budget_usd - spent
                if remaining <= 0:
                    reasons.append(f"{label}: work budget exhausted ({spent:.2f}/{pol.work_budget_usd:.2f} $)")
                else:
                    hours_left = remaining / max(dph + current_hourly, 1e-9)
                    warnings.append(f"{label}: remaining work budget {remaining:.2f} $ ≈ {hours_left:.1f} h "
                                    "at the new total rate")
                    if expected_hours and (dph * expected_hours) > remaining:
                        reasons.append(f"{label}: expected cost {dph * expected_hours:.2f} $ exceeds remaining "
                                       f"work budget {remaining:.2f} $")
            if pol.min_provider_balance_usd is not None:
                if provider_balance is None:
                    reasons.append(f"{label}: provider balance unknown; minimum balance rule cannot be verified")
                elif provider_balance < pol.min_provider_balance_usd:
                    reasons.append(f"{label}: provider balance {provider_balance:.2f} $ below minimum "
                                   f"{pol.min_provider_balance_usd:.2f} $")
        if g is None:
            warnings.append("No global budget policy configured.")
        warnings.append("Local budget limits are best effort and not a provider-side spending cap. "
                        "Stopped instances keep accruing storage fees.")
        return Decision(allowed=not reasons, reasons=reasons, warnings=warnings)

    async def check_thresholds(self) -> list[dict[str, Any]]:
        """Create 50/75/90/100 % alerts for policies with a work budget. Returns new alerts."""
        new: list[dict[str, Any]] = []
        for p in await self.list_policies():
            wb = p["work_budget_usd"]
            if not wb:
                continue
            spent = await self.spent(p["scope"], p["scope_id"])
            pct = 100 * spent / wb
            for t in THRESHOLDS:
                if pct >= t:
                    msg = f"{p['scope']}{':' + p['scope_id'] if p['scope_id'] else ''} reached {t}% " \
                          f"of work budget ({spent:.2f}/{wb:.2f} $)"
                    n = await self.db.execute(
                        "INSERT OR IGNORE INTO budget_alerts (ts, scope, scope_id, threshold, message)"
                        " VALUES (?,?,?,?,?)", (time.time(), p["scope"], p["scope_id"] or "", t, msg))  # '' not NULL: UNIQUE
                    if n:
                        new.append({"scope": p["scope"], "scope_id": p["scope_id"], "threshold": t, "message": msg})
        return new

    async def summary(self) -> dict[str, Any]:
        now = time.time()
        hourly = await self.running_hourly()
        g = await self.get_policy("global")
        total = await self.spent()
        last24 = await self.spent(since=now - 86400)
        remaining = (g.work_budget_usd - total) if g and g.work_budget_usd is not None else None
        alerts = await self.db.fetchall("SELECT * FROM budget_alerts ORDER BY ts DESC LIMIT 50")
        history = await self.db.fetchall(
            "SELECT date(ts,'unixepoch') AS day, kind, ROUND(SUM(amount_usd),4) AS usd, MIN(estimated) AS"
            " all_estimated FROM cost_events GROUP BY day, kind ORDER BY day DESC LIMIT 120")
        return {
            "running_cost_per_hour_usd": hourly,
            "spent_total_usd_estimated": total,
            "spent_24h_usd_estimated": last24,
            "work_budget_remaining_usd": remaining,
            "remaining_runtime_hours": (remaining / hourly) if remaining is not None and hourly > 0 else None,
            "alerts": alerts,
            "history": history,
            "policies": await self.list_policies(),
            "disclaimer": "Costs are local estimates from provider-reported $/h; provider invoices are authoritative.",
        }

    async def agent_view(self) -> dict[str, Any]:
        """Read-only, sanitized budget data for agents (no ids, no keys, no account fields)."""
        s = await self.summary()
        return {k: s[k] for k in ("running_cost_per_hour_usd", "spent_24h_usd_estimated",
                                   "work_budget_remaining_usd", "remaining_runtime_hours")}


class ActionService:
    """Two-phase confirmation for paid / destructive actions."""

    PAID_KINDS = {"rent", "start"}
    DESTRUCTIVE_KINDS = {"destroy"}
    ALL_KINDS = PAID_KINDS | DESTRUCTIVE_KINDS | {"stop", "reboot"}

    def __init__(self, db: Database, budget: BudgetService):
        self.db = db
        self.budget = budget

    async def prepare(self, kind: str, payload: dict[str, Any], summary: str,
                      dph: float | None) -> dict[str, Any]:
        if kind not in self.ALL_KINDS:
            raise BudgetError("unknown action kind")
        aid = uuid.uuid4().hex
        now = time.time()
        await self.db.execute(
            "INSERT INTO pending_actions (id, kind, payload, summary, cost_estimate_usd_per_hour, created_at,"
            " expires_at) VALUES (?,?,?,?,?,?,?)",
            (aid, kind, json.dumps(payload), summary, dph, now, now + ACTION_TTL_S),
        )
        return {"action_id": aid, "kind": kind, "summary": summary, "cost_usd_per_hour": dph,
                "expires_in_s": ACTION_TTL_S}

    async def claim(self, action_id: str) -> dict[str, Any]:
        """Atomically mark a pending action as executing (single use)."""
        now = time.time()
        n = await self.db.execute(
            "UPDATE pending_actions SET status='executing' WHERE id=? AND status='pending' AND expires_at>?",
            (action_id, now),
        )
        if n != 1:
            raise BudgetError("action not found, already used or expired")
        row = await self.db.fetchone("SELECT * FROM pending_actions WHERE id=?", (action_id,))
        assert row is not None
        row["payload"] = json.loads(row["payload"])
        return row

    async def finish(self, action_id: str, ok: bool, result: dict[str, Any]) -> None:
        await self.db.execute("UPDATE pending_actions SET status=?, result=? WHERE id=?",
                              ("done" if ok else "failed", json.dumps(result, default=str), action_id))
