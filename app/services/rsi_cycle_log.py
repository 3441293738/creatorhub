"""Durable RSI cycles, nightly policy review and the 09:30 production handoff."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlmodel import select

from app.models import RsiCycleLog
from app.services.growth_core import iso, utc_now
from app.services.rsi_policy import (
    _json, _load, apply_decision, atomic_json_write, cycle_dict, ensure_default_policy,
    evaluate_policy, morning_brief, observe_works, policy_dict, rsi_data_dir,
)

log = logging.getLogger("creatorhub.rsi")
LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def run_rsi_cycle(session, *, trigger_kind: str = "manual", dry_run: bool = False,
                  now: datetime | None = None, schedule_key: str | None = None) -> dict:
    if trigger_kind not in {"manual", "nightly", "l1_dry_run"}:
        raise ValueError("unsupported RSI trigger")
    current = (now or utc_now()).astimezone()
    policy = ensure_default_policy(session)
    observations = observe_works(session)
    decision = evaluate_policy(policy, observations, current)
    public_fields = (
        "asset_id", "region", "pillar", "content_format", "captured_at", "impressions", "engagements",
        "net_revenue_usd", "direct_spend_usd", "purchases", "roi_ratio", "roi_display", "engagement_rate",
        "score", "low_roi", "low_engagement", "sort_at",
    )
    observed = {
        "observation_count": len(observations),
        "works": [{key: work.get(key) for key in public_fields} for work in observations[:100]],
        "source": "aggregate_metrics_and_conversion_ledger", "raw_l1_content": False,
    }
    before = (policy.cooling_set_json, policy.top_roi_works_json, policy.amplification_tasks_json)
    after = (_json(decision["cooling_set"]), _json(decision["top_roi_works"]), _json(decision["amplification_tasks"]))
    if dry_run:
        learning = {"would_change": before != after, "policy_revision": policy.revision, "policy_write": False}
        actions = ["observed", "decision_computed", "no_policy_write"]
        status = "dry_run"
    else:
        learning = apply_decision(session, policy, decision, current)
        actions = ["policy_updated", "cooling_set_upserted", "amplification_tasks_proposed"]
        status = "completed"
    result = {
        "new_cooling_count": len(decision["new_cooling"]), "active_cooling_count": len(decision["cooling_set"]),
        "winner_count": len(decision["top_roi_works"]), "amplification_task_count": len(decision["amplification_tasks"]),
        "external_publish_calls": 0,
    }
    cycle = RsiCycleLog(
        policy_id=policy.id, trigger_kind=trigger_kind, schedule_key=schedule_key,
        triggered_at=iso(current), observed_state_json=_json(observed), decision_json=_json(decision),
        executed_actions_json=_json(actions), result_json=_json(result), learning_delta_json=_json(learning),
        status=status, dry_run=dry_run,
    )
    session.add(cycle)
    session.commit()
    session.refresh(cycle)
    return {"ok": True, "cycle": cycle_dict(cycle), "policy": policy_dict(policy), "decision": decision, "learning_delta": learning}


def _strategy_payload(policy, decision: dict, current: datetime) -> dict:
    local = current.astimezone(LOCAL_TZ)
    strategy_date = (local.date() + timedelta(days=1)).isoformat()
    available_local = datetime.combine(local.date() + timedelta(days=1), time(9, 30), tzinfo=LOCAL_TZ)
    values = policy_dict(policy)
    return {
        "schema_version": 1, "generated_at": iso(current), "strategy_date": strategy_date,
        "available_at": iso(available_local), "timezone": "Asia/Shanghai",
        "policy_key": values["policy_key"], "policy_revision": values["revision"],
        "targets": values["targets"], "constraints": values["constraints"], "scoring": values["scoring"],
        "candidate_actions": values["candidate_actions"], "cooling_set": values["cooling_set"],
        "top_roi_works": values["top_roi_works"], "amplification_tasks": values["amplification_tasks"],
        "decision_summary": {"observation_count": decision["observation_count"], "new_cooling_count": len(decision["new_cooling"])},
        "external_execution": "disabled", "requires_review": True,
    }


def nightly_review(session, *, output_dir: Path | None = None, now: datetime | None = None) -> dict:
    current = (now or utc_now()).astimezone()
    local_date = current.astimezone(LOCAL_TZ).date().isoformat()
    schedule_key = f"nightly:{local_date}"
    existing = session.exec(select(RsiCycleLog).where(RsiCycleLog.schedule_key == schedule_key)).first()
    directory = output_dir or rsi_data_dir(session)
    strategy_path = directory / "tomorrow_strategy.json"
    if existing is not None and strategy_path.is_file():
        from app.services.rsi_policy import read_json_file
        return {"ok": True, "status": "already_reviewed", "strategy": read_json_file(strategy_path), "cycle": cycle_dict(existing)}
    policy = ensure_default_policy(session)
    if existing is None:
        outcome = run_rsi_cycle(session, trigger_kind="nightly", now=current, schedule_key=schedule_key)
        cycle = session.get(RsiCycleLog, outcome["cycle"]["id"])
        decision = outcome["decision"]
        status = "reviewed"
    else:
        cycle = existing
        decision = _load(existing.decision_json, {})
        status = "restored"
    session.refresh(policy)
    strategy = _strategy_payload(policy, decision, current)
    atomic_json_write(strategy_path, strategy)
    result = _load(cycle.result_json, {})
    result.update({"strategy_path": "data/rsi/tomorrow_strategy.json", "available_at": strategy["available_at"], "external_publish_calls": 0})
    cycle.result_json = _json(result)
    session.add(cycle)
    session.commit()
    session.refresh(cycle)
    return {"ok": True, "status": status, "strategy": strategy, "cycle": cycle_dict(cycle)}


def run_due(now: datetime | None = None) -> dict:
    from app.db import get_session
    current = (now or utc_now()).astimezone()
    local = current.astimezone(LOCAL_TZ)
    with get_session() as session:
        if (local.hour, local.minute) == (21, 0):
            return nightly_review(session, now=current)
        if (local.hour, local.minute) == (9, 30):
            return morning_brief(session, now=current)
    return {"ok": True, "status": "not_due"}


async def rsi_schedule_loop():
    while True:
        try:
            await asyncio.to_thread(run_due)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("RSI 定时闭环本轮跳过: %r", exc)
        now = utc_now()
        await asyncio.sleep(max(1, 60 - now.second))
