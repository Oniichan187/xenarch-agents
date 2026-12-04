"""Background poller: instance status, cost accrual (estimated), budget thresholds, authorized auto-stop."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict

from xenarch.api.state import VAST_KEY_REF, AppState
from xenarch.providers.base import ProviderError

log = logging.getLogger("xenarch.watchdog")


async def poll_once(state: AppState, now: float | None = None) -> None:
    now = now or time.time()
    if state.vault.get(VAST_KEY_REF) is None:
        return
    try:
        acc = await state.vast.account()
        state.last_account = {**asdict(acc), "fetched_at": now}
        instances = await state.vast.list_instances()
        state.last_poll_error = None
    except ProviderError as e:
        state.last_poll_error = str(e)
        return
    for inst in instances:
        prev = await state.db.fetchone("SELECT * FROM instances WHERE provider='vast' AND instance_id=?",
                                       (inst.instance_id,))
        disk = inst.raw.get("disk_space")
        storage_cost = inst.raw.get("storage_cost")  # $/GB/month
        storage_ph = (float(storage_cost) * float(disk) / 730) if storage_cost and disk else None
        if prev is not None and prev["last_seen"]:
            dt_h = min(now - prev["last_seen"], 600) / 3600
            if prev["last_status"] == "running" and prev["last_dph"]:
                await state.budget.record_cost(provider="vast", kind="compute", amount_usd=prev["last_dph"] * dt_h,
                                               instance_id=inst.instance_id, project_id=prev["project_id"])
            elif storage_ph:
                await state.budget.record_cost(provider="vast", kind="storage", amount_usd=storage_ph * dt_h,
                                               instance_id=inst.instance_id, project_id=prev["project_id"])
        snap = {k: v for k, v in inst.public().items()}
        if prev is None:
            await state.db.execute(
                "INSERT INTO instances (provider, instance_id, label, imported, first_seen, last_seen, last_status,"
                " last_dph, snapshot) VALUES ('vast', ?, ?, 0, ?, ?, ?, ?, ?)",
                (inst.instance_id, inst.label, now, now, inst.status, inst.dph_total, json.dumps(snap)))
        else:
            await state.db.execute(
                "UPDATE instances SET last_seen=?, last_status=?, last_dph=?, snapshot=?, label=COALESCE(label, ?)"
                " WHERE provider='vast' AND instance_id=?",
                (now, inst.status, inst.dph_total, json.dumps(snap), inst.label, inst.instance_id))
    seen = {i.instance_id for i in instances}
    for row in await state.db.fetchall("SELECT instance_id FROM instances WHERE provider='vast'"):
        if row["instance_id"] not in seen:
            await state.db.execute("UPDATE instances SET last_status='gone' WHERE instance_id=?", (row["instance_id"],))
    for alert in await state.budget.check_thresholds():
        log.warning("budget alert: %s", alert["message"])
    await enforce_auto_stop(state, instances)


async def enforce_auto_stop(state: AppState, instances: list) -> None:  # type: ignore[type-arg]
    """Stop (never destroy) running instances only where the user explicitly authorized auto-stop."""
    g = await state.budget.get_policy("global")
    for inst in instances:
        if inst.status != "running":
            continue
        pol = await state.budget.get_policy("instance", inst.instance_id) or g
        if pol is None or not pol.auto_stop_authorized:
            continue
        reason = None
        if pol.max_runtime_hours and inst.duration_s and inst.duration_s / 3600 > pol.max_runtime_hours:
            reason = f"runtime {inst.duration_s / 3600:.1f} h > {pol.max_runtime_hours} h"
        if pol.work_budget_usd is not None:
            spent = await state.budget.spent(pol.scope, pol.scope_id)
            if spent >= pol.work_budget_usd:
                reason = f"work budget exhausted ({spent:.2f} $)"
        if reason:
            try:
                await state.vast.stop_instance(inst.instance_id)
                await state.db.audit("watchdog", "auto_stop", {"instance": inst.instance_id, "reason": reason})
                log.warning("auto-stopped instance %s: %s", inst.instance_id, reason)
            except ProviderError as e:
                log.error("auto-stop failed for %s: %s", inst.instance_id, e)


async def run_watchdog(state: AppState, interval: float = 60) -> None:
    while True:
        try:
            await poll_once(state)
        except Exception:
            log.exception("watchdog iteration failed")
        await asyncio.sleep(interval)
