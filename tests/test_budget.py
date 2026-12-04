from __future__ import annotations

import asyncio
import time

import pytest

from xenarch.budget.service import ActionService, BudgetError, BudgetService, Policy


async def test_hourly_limit_blocks(db):
    b = BudgetService(db)
    await b.set_policy(Policy("global", None, None, 1.0, None, None, False))
    await db.execute("INSERT INTO instances (provider, instance_id, first_seen, last_status, last_dph)"
                     " VALUES ('vast','1',?, 'running', 0.8)", (time.time(),))
    d = await b.evaluate_rent(dph=0.3, project_id=None, provider_balance=10)
    assert not d.allowed and "hourly" in d.reasons[0]
    assert (await b.evaluate_rent(dph=0.1, project_id=None, provider_balance=10)).allowed


async def test_work_budget_and_min_balance(db):
    b = BudgetService(db)
    await b.set_policy(Policy("global", None, 5.0, None, None, 2.0, False))
    await b.record_cost(provider="vast", kind="compute", amount_usd=5.0)
    d = await b.evaluate_rent(dph=0.1, project_id=None, provider_balance=1.0)
    assert not d.allowed and len(d.reasons) == 2
    d2 = await b.evaluate_rent(dph=0.1, project_id=None, provider_balance=None)
    assert any("unknown" in r for r in d2.reasons)


async def test_project_scope(db):
    b = BudgetService(db)
    await b.set_policy(Policy("project", "p1", 1.0, None, None, None, False))
    await b.record_cost(provider="vast", kind="compute", amount_usd=1.0, project_id="p1")
    assert not (await b.evaluate_rent(dph=0.1, project_id="p1", provider_balance=50)).allowed
    assert (await b.evaluate_rent(dph=0.1, project_id="p2", provider_balance=50)).allowed


async def test_thresholds_once(db):
    b = BudgetService(db)
    await b.set_policy(Policy("global", None, 10.0, None, None, None, False))
    await b.record_cost(provider="vast", kind="compute", amount_usd=7.6)
    first = await b.check_thresholds()
    assert sorted(a["threshold"] for a in first) == [50, 75]
    assert await b.check_thresholds() == []


async def test_negative_rejected(db):
    with pytest.raises(BudgetError):
        await BudgetService(db).set_policy(Policy("global", None, -1, None, None, None, False))


async def test_action_single_use_under_concurrency(db):
    a = ActionService(db, BudgetService(db))
    act = await a.prepare("rent", {"offer_id": "1"}, "x", 0.1)

    async def try_claim():
        try:
            await a.claim(act["action_id"])
            return True
        except BudgetError:
            return False

    results = await asyncio.gather(*[try_claim() for _ in range(10)])
    assert results.count(True) == 1


async def test_action_expiry(db):
    a = ActionService(db, BudgetService(db))
    act = await a.prepare("stop", {"instance_id": "1"}, "x", None)
    await db.execute("UPDATE pending_actions SET expires_at=? WHERE id=?", (time.time() - 1, act["action_id"]))
    with pytest.raises(BudgetError):
        await a.claim(act["action_id"])


async def test_agent_view_is_sanitized(db):
    v = await BudgetService(db).agent_view()
    assert set(v) == {"running_cost_per_hour_usd", "spent_24h_usd_estimated", "work_budget_remaining_usd",
                      "remaining_runtime_hours"}
