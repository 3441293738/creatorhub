"""RSI policy evaluation with aggregate-only observations and review-gated actions."""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlmodel import select

from app.models import RsiCycleLog, RsiPolicy
from app.services.growth_core import DLP_PATTERNS, PII_PATTERNS, iso, roi_shape, utc_now

DEFAULT_POLICY_KEY = "wangpo-default"
ALLOWED_ACTIONS = ("cooldown", "boost_dispatch", "remix_variant", "slice_shorts")
DEFAULT_TARGETS = {"min_roi": 1.0, "min_engagement_rate": 0.02, "winner_share": 0.20}
DEFAULT_CONSTRAINTS = {"loser_streak": 3, "cooling_days": 14, "external_execution": False, "requires_review": True}
DEFAULT_SCORING = {"roi": 0.55, "engagement": 0.30, "conversion": 0.15}
JSON_FIELDS = ("targets", "constraints", "candidate_actions", "scoring", "cooling_set", "top_roi_works", "amplification_tasks")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _load(value: str, fallback: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return fallback


def _privacy_scan(value: Any) -> None:
    rendered = json.dumps(value, ensure_ascii=False, default=str)
    if any(pattern.search(rendered) for pattern in DLP_PATTERNS + PII_PATTERNS):
        raise ValueError("RSI 策略不得包含 PII、凭据或本机私有路径")


def rsi_data_dir(session=None) -> Path:
    override = os.environ.get("WANGPO_RSI_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if session is not None:
        row = session.execute(text("PRAGMA database_list")).mappings().first()
        filename = str(row["file"] or "") if row is not None else ""
        if filename:
            return Path(filename).resolve().parent / "rsi"
    from desktop.platform_support import default_home
    return default_home() / "data" / "rsi"


def atomic_json_write(path: Path, payload: dict) -> None:
    _privacy_scan(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json_file(path: Path) -> dict | None:
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_key: str = Field(DEFAULT_POLICY_KEY, pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    name: str = Field("王婆 RSI 默认策略", min_length=1, max_length=120)
    targets: dict[str, Any] = Field(default_factory=lambda: dict(DEFAULT_TARGETS))
    constraints: dict[str, Any] = Field(default_factory=lambda: dict(DEFAULT_CONSTRAINTS))
    candidate_actions: list[str] = Field(default_factory=lambda: list(ALLOWED_ACTIONS), max_length=4)
    scoring: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_SCORING))
    roi_threshold: float = Field(1.0, ge=0, le=1000)
    engagement_baseline: float = Field(0.02, ge=0, le=1)
    loser_streak: Literal[3] = 3
    cooling_days: Literal[14] = 14
    winner_share: float = Field(0.20, gt=0, le=1)
    dispatch_boost: float = Field(1.50, ge=1, le=3)
    active: bool = True

    @field_validator("candidate_actions")
    @classmethod
    def valid_actions(cls, value):
        if not value or len(set(value)) != len(value) or any(item not in ALLOWED_ACTIONS for item in value):
            raise ValueError("candidate_actions 仅支持 cooldown/boost_dispatch/remix_variant/slice_shorts 且不可重复")
        return value

    @field_validator("scoring")
    @classmethod
    def valid_scoring(cls, value):
        if set(value) != set(DEFAULT_SCORING) or any(not math.isfinite(item) or item < 0 for item in value.values()) or sum(value.values()) <= 0:
            raise ValueError("scoring 必须包含非负 roi/engagement/conversion 权重")
        return value

    @field_validator("targets", "constraints")
    @classmethod
    def valid_structures(cls, value):
        _privacy_scan(value)
        if len(json.dumps(value, ensure_ascii=False)) > 12000:
            raise ValueError("策略结构过大")
        return value

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        _privacy_scan(value)
        return value.strip()


def policy_dict(policy: RsiPolicy) -> dict:
    values = {key: getattr(policy, key) for key in RsiPolicy.model_fields}
    for key in JSON_FIELDS:
        values[key] = _load(getattr(policy, key + "_json"), {} if key in {"targets", "constraints", "scoring"} else [])
    return values


def ensure_default_policy(session) -> RsiPolicy:
    policy = session.exec(select(RsiPolicy).where(RsiPolicy.policy_key == DEFAULT_POLICY_KEY)).first()
    if policy is not None:
        return policy
    body = PolicyIn()
    policy = RsiPolicy(
        policy_key=body.policy_key, name=body.name, targets_json=_json(body.targets),
        constraints_json=_json(body.constraints), candidate_actions_json=_json(body.candidate_actions),
        scoring_json=_json(body.scoring), roi_threshold=body.roi_threshold,
        engagement_baseline=body.engagement_baseline, loser_streak=body.loser_streak,
        cooling_days=body.cooling_days, winner_share=body.winner_share, dispatch_boost=body.dispatch_boost,
    )
    session.add(policy)
    session.commit()
    session.refresh(policy)
    return policy


def upsert_policy(session, body: PolicyIn) -> RsiPolicy:
    _privacy_scan(body.model_dump())
    policy = session.exec(select(RsiPolicy).where(RsiPolicy.policy_key == body.policy_key)).first()
    if policy is None:
        values = body.model_dump()
    else:
        current = PolicyIn(**{key: value for key, value in policy_dict(policy).items() if key in PolicyIn.model_fields}).model_dump()
        values = {**current, **body.model_dump(exclude_unset=True)}
        values = PolicyIn(**values).model_dump()
    if policy is None:
        policy = RsiPolicy(policy_key=values["policy_key"], revision=0)
    for key in ("policy_key", "name", "roi_threshold", "engagement_baseline", "loser_streak", "cooling_days", "winner_share", "dispatch_boost", "active"):
        setattr(policy, key, values[key])
    for key in ("targets", "constraints", "candidate_actions", "scoring"):
        setattr(policy, key + "_json", _json(values[key]))
    policy.revision += 1
    policy.updated_at = iso()
    session.add(policy)
    session.commit()
    session.refresh(policy)
    return policy


def observe_works(session, limit: int = 500) -> list[dict]:
    rows = session.execute(text("""
        WITH latest AS (
            SELECT m.*, ROW_NUMBER() OVER (PARTITION BY asset_id ORDER BY captured_at DESC, id DESC) AS rn
            FROM work_metrics_snapshot m WHERE asset_id IS NOT NULL
        )
        SELECT a.id AS asset_id, a.region, a.pillar, a.content_format,
               l.captured_at, l.impressions,
               COALESCE(l.likes + l.comments + l.shares + l.saves, 0) AS engagements,
               COALESCE((SELECT SUM(e.net_usd) FROM conversion_event e WHERE e.asset_id = a.id), 0) AS net,
               COALESCE((SELECT SUM(e.quantity) FROM conversion_event e WHERE e.asset_id = a.id AND e.event_kind = 'purchase'), 0) AS purchases,
               COALESCE((SELECT SUM(s.cost_usd) FROM wp_api_spend_ledger s
                         JOIN dispatch_job j ON j.id = s.dispatch_job_id
                         WHERE j.asset_id = a.id AND s.status = 'succeeded'), 0) AS spend,
               COALESCE(l.captured_at, a.updated_at) AS sort_at
        FROM content_asset a
        LEFT JOIN latest l ON l.asset_id = a.id AND l.rn = 1
        WHERE l.asset_id IS NOT NULL OR EXISTS (SELECT 1 FROM conversion_event e WHERE e.asset_id = a.id)
        ORDER BY sort_at DESC, a.id DESC LIMIT :limit
    """), {"limit": max(1, min(500, limit))}).mappings()
    return [{key: value for key, value in dict(row).items() if key != "sort_at"} | {"sort_at": str(row["sort_at"] or "")} for row in rows]


def score_work(work: dict, scoring: dict[str, float]) -> float:
    net, spend = float(work.get("net") or 0), float(work.get("spend") or 0)
    roi = net / spend if spend > 0 else (5.0 if net > 0 else 0.0)
    roi_score = min(1.0, max(0.0, roi) / 5.0)
    impressions = max(0, int(work.get("impressions") or 0))
    engagement_rate = max(0, int(work.get("engagements") or 0)) / impressions if impressions else 0.0
    engagement_score = min(1.0, engagement_rate / 0.10)
    conversion_score = min(1.0, max(0, int(work.get("purchases") or 0)) / 10.0)
    total = sum(float(scoring.get(key, 0)) for key in DEFAULT_SCORING) or 1.0
    weighted = (roi_score * float(scoring.get("roi", 0)) + engagement_score * float(scoring.get("engagement", 0)) + conversion_score * float(scoring.get("conversion", 0))) / total
    return round(weighted * 100, 4)


def _cooling_key(item: dict) -> str:
    return "|".join(str(item.get(key) or "") for key in ("region", "pillar", "content_format"))


def evaluate_policy(policy: RsiPolicy, observations: list[dict], now: datetime | None = None) -> dict:
    current = (now or utc_now()).astimezone(timezone.utc)
    now_iso = iso(current)
    scoring = _load(policy.scoring_json, DEFAULT_SCORING)
    enriched = []
    for work in observations:
        impressions = max(0, int(work.get("impressions") or 0))
        engagements = max(0, int(work.get("engagements") or 0))
        net, spend = float(work.get("net") or 0), float(work.get("spend") or 0)
        roi = roi_shape(net, 0, net, spend)
        organic_positive = spend == 0 and net > 0
        low_roi = (not organic_positive) and (roi["roi_ratio"] or 0) < policy.roi_threshold
        engagement_rate = engagements / impressions if impressions else 0.0
        enriched.append({**work, "engagement_rate": round(engagement_rate, 6), "score": score_work(work, scoring),
                         "low_roi": low_roi, "low_engagement": engagement_rate < policy.engagement_baseline,
                         "roi_ratio": roi["roi_ratio"], "roi_display": roi["roi_display"],
                         "net_revenue_usd": roi["net_revenue_usd"], "direct_spend_usd": spend})

    existing = _load(policy.cooling_set_json, [])
    active = [item for item in existing if str(item.get("until") or "") > now_iso]
    expired = [item for item in existing if item not in active]
    cooling = {_cooling_key(item): item for item in active}
    groups: dict[str, list[dict]] = {}
    for work in enriched:
        if work.get("captured_at"):
            groups.setdefault(_cooling_key(work), []).append(work)
    triggered = []
    for key, works in groups.items():
        recent = sorted(works, key=lambda item: (item["sort_at"], int(item["asset_id"])), reverse=True)[:policy.loser_streak]
        if len(recent) < policy.loser_streak or not all(item["low_roi"] or item["low_engagement"] for item in recent):
            continue
        evidence_ids = [int(item["asset_id"]) for item in recent]
        if key in cooling and cooling[key].get("evidence_asset_ids") == evidence_ids:
            continue
        entry = {
            "key": key, "region": recent[0]["region"], "pillar": recent[0]["pillar"],
            "content_format": recent[0]["content_format"], "since": now_iso,
            "until": iso(current + timedelta(days=policy.cooling_days)),
            "reason": f"连续 {policy.loser_streak} 篇 ROI<{policy.roi_threshold:g} 或互动率<{policy.engagement_baseline:g}",
            "evidence_asset_ids": evidence_ids,
        }
        if key not in cooling:
            triggered.append(entry)
        cooling[key] = entry

    eligible = [item for item in enriched if item["net_revenue_usd"] > 0 and
                (item["roi_ratio"] is None or item["roi_ratio"] >= policy.roi_threshold)]
    eligible.sort(key=lambda item: (float("inf") if item["roi_ratio"] is None else item["roi_ratio"], item["score"], item["net_revenue_usd"]), reverse=True)
    winner_count = max(1, math.ceil(len(eligible) * policy.winner_share)) if eligible else 0
    public_fields = ("asset_id", "region", "pillar", "content_format", "roi_ratio", "roi_display", "net_revenue_usd", "direct_spend_usd", "engagement_rate", "score", "purchases")
    winners = []
    for rank, work in enumerate(eligible[:winner_count], 1):
        winners.append({key: work[key] for key in public_fields} | {"rank": rank})
    tasks = []
    allowed = set(_load(policy.candidate_actions_json, ALLOWED_ACTIONS))
    for winner in winners:
        for action in ("boost_dispatch", "remix_variant", "slice_shorts"):
            if action not in allowed:
                continue
            tasks.append({
                "task_key": f"asset-{winner['asset_id']}:{action}", "action": action,
                "asset_id": winner["asset_id"], "region": winner["region"], "pillar": winner["pillar"],
                "content_format": winner["content_format"],
                "dispatch_weight": policy.dispatch_boost if action == "boost_dispatch" else 1.0,
                "status": "proposed", "requires_review": True, "external_execution": "disabled",
            })
    return {
        "evaluated_at": now_iso, "cooling_set": sorted(cooling.values(), key=lambda item: item["key"]),
        "new_cooling": triggered, "expired_cooling": expired,
        "top_roi_works": winners, "amplification_tasks": tasks,
        "observation_count": len(enriched), "eligible_winner_count": len(eligible),
    }


def apply_decision(session, policy: RsiPolicy, decision: dict, now: datetime | None = None) -> dict:
    previous_cooling = {_cooling_key(item) for item in _load(policy.cooling_set_json, [])}
    previous_winners = [int(item["asset_id"]) for item in _load(policy.top_roi_works_json, [])]
    before = (policy.cooling_set_json, policy.top_roi_works_json, policy.amplification_tasks_json)
    after = (_json(decision["cooling_set"]), _json(decision["top_roi_works"]), _json(decision["amplification_tasks"]))
    changed = before != after
    if changed:
        policy.cooling_set_json, policy.top_roi_works_json, policy.amplification_tasks_json = after
        policy.revision += 1
    policy.last_reviewed_at = iso(now)
    policy.updated_at = iso(now)
    session.add(policy)
    return {
        "changed": changed, "policy_revision": policy.revision,
        "added_cooling": [item["key"] for item in decision["new_cooling"]],
        "expired_cooling": [item["key"] for item in decision["expired_cooling"]],
        "previous_winner_asset_ids": previous_winners,
        "winner_asset_ids": [item["asset_id"] for item in decision["top_roi_works"]],
        "cooling_keys": sorted({_cooling_key(item) for item in decision["cooling_set"]} - previous_cooling),
    }


def cycle_dict(cycle: RsiCycleLog) -> dict:
    values = {key: getattr(cycle, key) for key in RsiCycleLog.model_fields}
    for key in ("observed_state", "decision", "result", "learning_delta"):
        values[key] = _load(getattr(cycle, key + "_json"), {})
    values["executed_actions"] = _load(cycle.executed_actions_json, [])
    return values


def rsi_state(session) -> dict:
    policy = ensure_default_policy(session)
    cycles = session.exec(select(RsiCycleLog).where(RsiCycleLog.policy_id == policy.id).order_by(RsiCycleLog.id.desc()).limit(12)).all()
    strategy = read_json_file(rsi_data_dir(session) / "tomorrow_strategy.json")
    brief = read_json_file(rsi_data_dir(session) / "morning_brief.json")
    return {
        "ok": True, "policy": policy_dict(policy), "recent_cycles": [cycle_dict(item) for item in cycles],
        "tomorrow_strategy": strategy, "morning_brief": brief,
        "schedule": {"nightly_review": "21:00", "morning_brief": "09:30", "timezone": "Asia/Shanghai"},
        "paths": {"tomorrow_strategy": "data/rsi/tomorrow_strategy.json", "morning_brief": "data/rsi/morning_brief.json", "playbook": "RSI-PLAYBOOK.md"},
        "views": [
            {"id": "desktop_web", "label": "桌面启动中心 RSI 摘要", "available": True},
            {"id": "app_web", "label": "本地工作台 RSI 控制环", "available": True},
            {"id": "frontend_matrix", "label": "矩阵总览 RSI 控制环", "available": True},
        ],
        "external_execution": "disabled",
    }


def morning_brief(session, *, output_dir: Path | None = None, now: datetime | None = None) -> dict:
    current = (now or utc_now()).astimezone(timezone.utc)
    directory = output_dir or rsi_data_dir(session)
    strategy = read_json_file(directory / "tomorrow_strategy.json")
    if strategy is None:
        return {"ok": False, "status": "missing_strategy", "brief": None}
    try:
        available_at = datetime.fromisoformat(str(strategy["available_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "status": "invalid_strategy", "brief": None}
    if current < available_at:
        return {"ok": False, "status": "not_due", "available_at": available_at.strftime("%Y-%m-%dT%H:%M:%SZ"), "brief": None}
    policy = ensure_default_policy(session)
    schedule_key = f"morning:{strategy.get('strategy_date', '')}"
    existing = session.exec(select(RsiCycleLog).where(RsiCycleLog.schedule_key == schedule_key)).first()
    brief_path = directory / "morning_brief.json"
    if existing is not None and brief_path.is_file():
        return {"ok": True, "status": "already_read", "brief": read_json_file(brief_path), "cycle": cycle_dict(existing)}
    cooling = strategy.get("cooling_set") if isinstance(strategy.get("cooling_set"), list) else []
    tasks = strategy.get("amplification_tasks") if isinstance(strategy.get("amplification_tasks"), list) else []
    instructions = [
        {"kind": "cooldown", "key": item.get("key"), "until": item.get("until"), "instruction": "暂停该赛区/支柱/体裁的新派题与加投"}
        for item in cooling[:100] if isinstance(item, dict)
    ] + [
        {"kind": item.get("action"), "asset_id": int(item.get("asset_id") or 0),
         "dispatch_weight": float(item.get("dispatch_weight") or 1.0),
         "instruction": "仅生成待审产研任务；复用现有 DLP、赛区与派发预检，不自动外部发布"}
        for item in tasks[:100] if isinstance(item, dict) and item.get("action") in {"boost_dispatch", "remix_variant", "slice_shorts"}
    ]
    brief = {
        "schema_version": 1, "generated_at": iso(current), "strategy_date": strategy.get("strategy_date"),
        "policy_revision": strategy.get("policy_revision"), "instructions": instructions,
        "cooling_set": cooling[:100], "amplification_tasks": tasks[:100],
        "external_execution": "disabled", "requires_review": True,
    }
    atomic_json_write(brief_path, brief)
    cycle = RsiCycleLog(
        policy_id=policy.id, trigger_kind="morning", schedule_key=schedule_key, triggered_at=iso(current),
        observed_state_json=_json({"strategy_generated_at": strategy.get("generated_at"), "strategy_date": strategy.get("strategy_date")}),
        decision_json=_json({"policy_revision": strategy.get("policy_revision"), "instruction_count": len(instructions)}),
        executed_actions_json=_json(["morning_brief_written"]),
        result_json=_json({"brief_path": "data/rsi/morning_brief.json", "instruction_count": len(instructions)}),
        learning_delta_json=_json({"read_by_production_research": True}),
    )
    session.add(cycle)
    session.commit()
    session.refresh(cycle)
    return {"ok": True, "status": "created", "brief": brief, "cycle": cycle_dict(cycle)}
