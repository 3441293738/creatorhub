"""Read-only L6 projection shared by desktop, mobile dashboard and daily report."""
from __future__ import annotations

import html
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text

from app.services.growth_core import contract as growth_contract

PENDING_STATES = ("SCHEDULED", "RETRY_WAIT", "LEASED", "SUBMITTING")
ATTENTION_STATES = ("FAILED", "FAILED_BUDGET", "AUTH_PAUSED", "UNCERTAIN")
PILLARS = ("audit", "build_in_public", "product")
PILLAR_LABELS = {"audit": "审计 / 拆解", "build_in_public": "Build in Public", "product": "产品信号", "uncategorized": "未归类"}
FORMATS = {"short_text": "短文", "long_text": "长文", "image_set": "图文", "short_video": "短视频", "long_video": "长视频"}


def _rows(session, sql: str, params: dict | None = None) -> list[dict]:
    return [dict(row) for row in session.execute(text(sql), params or {}).mappings()]


def _json_value(value: str, fallback):
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return fallback


def _json_dict(value: str) -> dict:
    parsed = _json_value(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _json_list(value: str) -> list:
    parsed = _json_value(value, [])
    return parsed if isinstance(parsed, list) else []


def _read_json_object(path: Path) -> dict | None:
    try:
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _rsi_data_dir(session) -> Path:
    override = os.environ.get("WANGPO_RSI_DATA_DIR")
    if override:
        return Path(override).expanduser()
    row = session.execute(text("PRAGMA database_list")).mappings().first()
    filename = str(row["file"] or "") if row is not None else ""
    if filename:
        return Path(filename).resolve().parent / "rsi"
    return Path("data/rsi")


def _rsi_snapshot(session) -> dict:
    empty = {
        "available": False,
        "policy_revision": 0,
        "active_cooling_count": 0,
        "winner_count": 0,
        "amplification_task_count": 0,
        "cooling_set": [],
        "top_roi_works": [],
        "amplification_tasks": [],
        "latest_cycle": None,
        "schedule": {"nightly_review": "21:00", "morning_brief": "09:30", "timezone": "Asia/Shanghai"},
        "external_execution": "disabled",
        "requires_review": True,
    }
    has_policy_table = session.execute(text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rsi_policy'")).first()
    if not has_policy_table:
        return empty
    policies = _rows(session, "SELECT * FROM rsi_policy ORDER BY active DESC, id LIMIT 1")
    if not policies:
        return empty
    policy = policies[0]
    values = {key: _json_dict(policy[key + "_json"]) for key in ("targets", "constraints", "scoring")}
    values.update({key: _json_list(policy[key + "_json"]) for key in ("candidate_actions", "cooling_set", "top_roi_works", "amplification_tasks")})
    latest_cycle = None
    has_cycle_table = session.execute(text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rsi_cycle_log'")).first()
    if has_cycle_table:
        cycles = _rows(session, "SELECT * FROM rsi_cycle_log WHERE policy_id = :policy_id ORDER BY id DESC LIMIT 1", {"policy_id": policy["id"]})
        if cycles:
            cycle = cycles[0]
            latest_cycle = {
                "id": int(cycle["id"]),
                "trigger_kind": cycle["trigger_kind"],
                "schedule_key": cycle["schedule_key"],
                "triggered_at": cycle["triggered_at"],
                "status": cycle["status"],
                "dry_run": bool(cycle["dry_run"]),
                "result": _json_dict(cycle["result_json"]),
                "learning_delta": _json_dict(cycle["learning_delta_json"]),
            }
    directory = _rsi_data_dir(session)
    return {
        **empty,
        "available": True,
        "policy_key": policy["policy_key"],
        "policy_revision": int(policy["revision"]),
        "active": bool(policy["active"]),
        "roi_threshold": float(policy["roi_threshold"]),
        "engagement_baseline": float(policy["engagement_baseline"]),
        "dispatch_boost": float(policy["dispatch_boost"]),
        "last_reviewed_at": policy["last_reviewed_at"],
        "active_cooling_count": len(values["cooling_set"]),
        "winner_count": len(values["top_roi_works"]),
        "amplification_task_count": len(values["amplification_tasks"]),
        **values,
        "latest_cycle": latest_cycle,
        "tomorrow_strategy": _read_json_object(directory / "tomorrow_strategy.json"),
        "morning_brief": _read_json_object(directory / "morning_brief.json"),
    }


def _rsi_contract(data: dict) -> dict:
    return {
        "available": bool(data.get("available")),
        "policy_revision": int(data.get("policy_revision", 0) or 0),
        "active_cooling_count": int(data.get("active_cooling_count", 0) or 0),
        "winner_count": int(data.get("winner_count", 0) or 0),
        "amplification_task_count": int(data.get("amplification_task_count", 0) or 0),
        "external_execution": "disabled",
        "requires_review": True,
    }


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _since(now: datetime, days: int) -> str:
    return _iso(now - timedelta(days=max(1, min(365, int(days)))))


def _aggregate(rows: list[dict], region: str | None = None) -> dict:
    by_pillar = {key: {"pillar": key, "label": PILLAR_LABELS[key], "posts": 0, "impressions": 0, "likes": 0, "comments": 0, "shares": 0, "saves": 0, "clicks": 0, "engagements": 0} for key in PILLARS}
    for row in rows:
        if region and row["region"] != region:
            continue
        pillar = row.get("pillar") or "uncategorized"
        if pillar not in by_pillar:
            by_pillar[pillar] = {"pillar": pillar, "label": PILLAR_LABELS.get(pillar, pillar), "posts": 0, "impressions": 0, "likes": 0, "comments": 0, "shares": 0, "saves": 0, "clicks": 0, "engagements": 0}
        item = by_pillar[pillar]
        item["posts"] += 1
        for key in ("impressions", "likes", "comments", "shares", "saves", "clicks"):
            item[key] += int(row.get(key) or 0)
        item["engagements"] += sum(int(row.get(key) or 0) for key in ("likes", "comments", "shares", "saves"))
    for item in by_pillar.values():
        item["engagement_rate"] = round(item["engagements"] / item["impressions"], 4) if item["impressions"] else 0.0
    return by_pillar


def _recommended(by_pillar: dict, total_posts: int = 5, performance: dict | None = None) -> tuple[dict, dict]:
    base = dict(zip(PILLARS, (0.4, 0.4, 0.2)))
    efficiencies = {key: (item["engagements"] + item["clicks"] * 1.5) / item["impressions"] for key, item in by_pillar.items() if key in base and item["impressions"]}
    if efficiencies:
        peak = max(efficiencies.values())
        blended = {key: base[key] * 0.7 + (efficiencies.get(key, 0.0) / peak if peak else 0.0) * 0.3 for key in PILLARS}
        total = sum(blended.values()) or 1.0
        weights = {key: value / total for key, value in blended.items()}
    else:
        weights = base
    clipped = {key: max(0.10, min(0.60, value)) for key, value in weights.items()}
    total = sum(clipped.values())
    rounded = {key: int(round(value / total * 100)) for key, value in clipped.items()}
    if sum(rounded.values()) != 100:
        top = max(rounded, key=rounded.get)
        rounded[top] = max(0, rounded[top] + 100 - sum(rounded.values()))
    slots = {key: int(round(total_posts * rounded[key] / 100.0)) for key in PILLARS}
    while sum(slots.values()) < total_posts:
        slots[max(slots, key=slots.get)] += 1
    while sum(slots.values()) > total_posts:
        candidates = [key for key in PILLARS if slots[key] > 0]
        slots[min(candidates, key=slots.get)] -= 1
    weights = {key: rounded[key] / 100.0 for key in PILLARS}
    if performance is not None:
        from app.services.growth_core import boost_mix
        return boost_mix(weights, slots, performance, total_posts)
    return weights, slots


def _totals(by_pillar: dict) -> dict:
    keys = ("posts", "impressions", "likes", "comments", "shares", "saves", "clicks", "engagements")
    result = {key: sum(int(item[key] or 0) for item in by_pillar.values()) for key in keys}
    result["engagement_rate"] = round(result["engagements"] / result["impressions"], 4) if result["impressions"] else 0.0
    return result


def _legacy_battle(rows: list[dict], followers: list[dict]) -> dict:
    pillars = _aggregate(rows)
    mix, slots = _recommended(pillars)
    latest = int(followers[-1]["follower_count"]) if followers else 0
    first = int(followers[0]["follower_count"]) if followers else 0
    return {"totals": _totals(pillars), "by_pillar": pillars, "recommended_mix": mix, "suggested_slots": slots, "follower_latest": latest, "follower_delta": max(0, latest - first)}


def _inbox(session, region: str) -> list[dict]:
    result = []
    for kind, table, extra in (("comment", "commenttask", "t.target_text AS inbound_text, t.task_kind AS task_kind"), ("dm", "accountactiontask", "t.ai_context_summary AS inbound_text, t.action AS task_kind")):
        for row in _rows(session, f"""
            SELECT t.id, t.platform, t.account_id, t.content AS draft_reply, t.content,
                   a.region, a.douyin_id AS account_handle, r.risk_level,
                   r.cooldown_until, {extra}
            FROM {table} t JOIN douyinaccount a ON a.id = t.account_id
            LEFT JOIN accountriskstate r ON r.account_id = t.account_id
            WHERE t.status = 'draft' AND (:region = 'all' OR a.region = :region)
            ORDER BY t.id DESC LIMIT 8
        """, {"region": region}):
            row.update({"kind": kind, "item_key": ("C" if kind == "comment" else "D") + str(row["id"]), "risk_state": "cooldown" if row.get("cooldown_until") else "normal", "status": "draft"})
            result.append(row)
    return result


def build_l6_snapshot(session, *, window_days: int = 7, region: str = "all", daily_budget_usd: float = 0.50, now: datetime | None = None, sentinel_path: Path | None = None) -> dict:
    if region not in {"all", "cn", "en"}:
        raise ValueError("region must be all, cn or en")
    window_days = max(1, min(365, int(window_days)))
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    since = _since(now, window_days)
    generated_at = _iso(now)
    params = {"region": region, "since": since, "today": generated_at[:10]}
    spend = session.execute(text("SELECT COALESCE(SUM(cost_usd), 0) FROM wp_api_spend_ledger WHERE substr(created_at, 1, 10) = :today AND status IN ('succeeded', 'reserved')"), {"today": generated_at[:10]}).scalar_one()
    flags = {row["key"]: row["value"] for row in _rows(session, "SELECT key, value FROM wp_system_flag")}
    sentinel = sentinel_path if sentinel_path is not None else Path(os.environ.get("WANGPO_PAUSE_SENTINEL", str(Path.home() / ".wangpo_autopilot_PAUSE")))
    paused = flags.get("kill_switch", "0").lower() in {"1", "true", "yes", "on", "paused"} or sentinel.exists()
    state_counts = {row["state"]: int(row["n"]) for row in _rows(session, "SELECT state, COUNT(*) AS n FROM dispatch_job WHERE execution_channel = 'x_oauth_api' GROUP BY state")}
    accounts = _rows(session, """
        SELECT a.id, a.platform, a.nickname, a.alias, a.douyin_id, a.region, a.region_locked,
               a.oauth_slot, a.cold_start_until, a.status, a.dispatch_priority,
               r.risk_level, r.cooldown_until, r.last_risk_reason
        FROM douyinaccount a LEFT JOIN accountriskstate r ON r.account_id = a.id
        ORDER BY a.region, a.dispatch_priority, a.id
    """)
    accounts_health = {key: {"total": 0, "active": 0, "invalid": 0, "risk": 0, "cold_start": 0} for key in ("cn", "en")}
    for account in accounts:
        bucket = accounts_health.get(account["region"])
        if bucket is None:
            continue
        bucket["total"] += 1
        bucket["active" if account["status"] == "active" else "invalid"] += 1
        bucket["risk"] += bool(account.get("risk_level")) or bool(account.get("cooldown_until"))
        bucket["cold_start"] += bool(account.get("cold_start_until"))
    region_kpis = {}
    for key in ("cn", "en"):
        row = _rows(session, """
            SELECT SUM(CASE WHEN state = 'SUCCEEDED' AND substr(COALESCE(published_at, updated_at), 1, 10) = :today THEN 1 ELSE 0 END) AS today_sent,
                   SUM(CASE WHEN state IN ('SCHEDULED','RETRY_WAIT','LEASED','SUBMITTING') THEN 1 ELSE 0 END) AS pending,
                   SUM(CASE WHEN state = 'SUCCEEDED' THEN 1 ELSE 0 END) AS succeeded,
                   SUM(CASE WHEN state IN ('FAILED','FAILED_BUDGET','AUTH_PAUSED','UNCERTAIN') THEN 1 ELSE 0 END) AS attention
            FROM dispatch_job WHERE region = :region
        """, {"today": generated_at[:10], "region": key})[0]
        region_kpis[key] = {name: int(value or 0) for name, value in row.items()}
    metric_rows = _rows(session, """
        SELECT m.*, a.pillar AS asset_pillar FROM work_metrics_snapshot m
        LEFT JOIN content_asset a ON a.id = m.asset_id
        WHERE m.captured_at >= :since ORDER BY m.captured_at DESC, m.id DESC
    """, {"since": since})
    latest = {}
    for row in metric_rows:
        latest.setdefault(row["remote_post_id"], row)
    from app.services.growth_metrics import snapshot as growth_snapshot
    growth = growth_snapshot(session, window_days=window_days, region=region)
    battle_regions = {}
    format_rank = {}
    for key in ("cn", "en"):
        rows = [{**row, "pillar": row["asset_pillar"] or row["pillar"] or "uncategorized"} for row in latest.values() if row["region"] == key]
        pillars = _aggregate(rows)
        mix, slots = _recommended(pillars, performance=growth["pillar_performance"][key])
        by_format = {}
        for row in rows:
            fmt = row["content_format"] or "unclassified"
            item = by_format.setdefault(fmt, {"content_format": fmt, "posts": 0, "impressions": 0, "engagements": 0, "weighted": 0})
            item["posts"] += 1
            item["impressions"] += int(row["impressions"] or 0)
            item["engagements"] += sum(int(row[name] or 0) for name in ("likes", "comments", "shares", "saves"))
            item["weighted"] += int(row["likes"] or 0) + 3 * int(row["comments"] or 0) + 3 * int(row["saves"] or 0) + 4 * int(row["shares"] or 0) + 2 * int(row["clicks"] or 0)
        format_rank[key] = sorted(({"avg_weighted_score": round(item["weighted"] / max(1, item["posts"]), 2), **item} for item in by_format.values()), key=lambda item: item["avg_weighted_score"], reverse=True)
        battle_regions[key] = {"by_pillar": pillars, "recommended_mix": mix, "suggested_slots": slots, "totals": _totals(pillars)}
    followers = _rows(session, "SELECT follower_count, captured_at, region FROM work_metrics_snapshot WHERE captured_at >= :since AND follower_count > 0 ORDER BY captured_at, id", {"since": since})
    legacy_rows = _rows(session, """
        SELECT m.*, c.pillar AS pillar FROM work_metrics_snapshot m
        LEFT JOIN dispatch_job t ON t.remote_post_id = m.remote_post_id AND t.execution_channel = 'x_oauth_api'
        LEFT JOIN content_variant v ON v.id = t.variant_id
        LEFT JOIN content_asset c ON c.id = v.asset_id
        WHERE m.id IN (SELECT m2.id FROM work_metrics_snapshot m2 WHERE m2.remote_post_id = m.remote_post_id ORDER BY captured_at DESC, id DESC LIMIT 1)
          AND m.captured_at >= :since GROUP BY m.remote_post_id
    """, {"since": since})
    from app.api.analytics import analytics_summary
    analytics = analytics_summary(window_days=window_days, region=region)
    analytics.update({"battle_regions": battle_regions, "format_rank": format_rank, "legacy_battle": _legacy_battle(legacy_rows, followers)})
    signals = _rows(session, """
        SELECT i.id, i.region, i.title, i.summary, i.heat_score, i.suggested_formats_json, p.pool_key
        FROM signal_item i JOIN signal_pool p ON p.id = i.pool_id
        WHERE i.status IN ('new','triaged') AND (:region = 'all' OR i.region IN (:region, 'both'))
        ORDER BY i.heat_score DESC, i.id DESC LIMIT 5
    """, {"region": region})
    for signal in signals:
        signal["suggested_formats"] = json.loads(signal.pop("suggested_formats_json") or "[]")
    inbox = _inbox(session, region)
    dispatches = {}
    for key in ("cn", "en"):
        dispatches[key] = [] if region not in {"all", key} else _rows(session, """
            SELECT j.id, j.asset_id, j.variant_id, j.account_id, j.region, j.platform, j.execution_channel,
                   j.x_oauth_slot, j.publish_action, j.scheduled_at, j.state, j.remote_post_id, j.remote_url,
                   j.last_error, j.published_at, a.title AS asset_title, v.target_format, v.title AS variant_title,
                   COALESCE(NULLIF(acc.alias, ''), acc.nickname) AS account_name, acc.douyin_id AS account_handle
            FROM dispatch_job j JOIN content_asset a ON a.id = j.asset_id
            JOIN content_variant v ON v.id = j.variant_id JOIN douyinaccount acc ON acc.id = j.account_id
            WHERE j.region = :region ORDER BY j.scheduled_at, j.id LIMIT 100
        """, {"region": key})
    asset_counts = _rows(session, "SELECT region, content_format, COUNT(*) AS n FROM content_asset WHERE status != 'archived' AND (:region = 'all' OR region = :region) GROUP BY region, content_format", {"region": region})
    counts = {}
    for key, sql in {
        "l1_pending": "SELECT COUNT(*) FROM signal_item WHERE status IN ('new','triaged') AND (:region = 'all' OR region IN (:region, 'both'))",
        "l2_assets": "SELECT COUNT(*) FROM content_asset WHERE status != 'archived' AND (:region = 'all' OR region = :region)",
        "l2_variants": "SELECT COUNT(*) FROM content_variant WHERE status != 'archived' AND (:region = 'all' OR region = :region)",
        "l3_jobs": "SELECT COUNT(*) FROM dispatch_job WHERE (:region = 'all' OR region = :region)",
        "l4_drafts": "SELECT (SELECT COUNT(*) FROM commenttask t JOIN douyinaccount a ON a.id = t.account_id WHERE t.status = 'draft' AND (:region = 'all' OR a.region = :region)) + (SELECT COUNT(*) FROM accountactiontask t JOIN douyinaccount a ON a.id = t.account_id WHERE t.status = 'draft' AND (:region = 'all' OR a.region = :region))",
        "l5_works": "SELECT COUNT(DISTINCT remote_post_id) FROM work_metrics_snapshot WHERE captured_at >= :since AND (:region = 'all' OR region = :region)",
    }.items():
        counts[key] = int(session.execute(text(sql), params).scalar_one())
    funnel = [
        {"id": "l1", "name": "情报线索", "count": counts["l1_pending"], "note": "待筛选与立项"},
        {"id": "l2", "name": "原创内容", "count": counts["l2_assets"], "note": f"{counts['l2_variants']} 份多平台派生稿"},
        {"id": "l3", "name": "统一分发", "count": counts["l3_jobs"], "note": "X API 与浏览器通道"},
        {"id": "l4", "name": "互动运维", "count": counts["l4_drafts"], "note": "待人工批准，绝不自动外发"},
        {"id": "l5", "name": "数据归因", "count": counts["l5_works"], "note": f"窗口内 {window_days} 天有快照的作品"},
        {"id": "l6", "name": "三端同源", "count": sum(item["today_sent"] for item in region_kpis.values()), "note": "今日全平台已发 · 桌面 / 手机 / 战报"},
    ]
    return {
        "generated_at": generated_at, "region": region, "window_days": window_days, "paused": paused,
        "budget": {"spend_today_usd": round(float(spend or 0.0), 6), "daily_limit_usd": daily_budget_usd, "remaining_usd": round(max(0.0, daily_budget_usd - float(spend or 0.0)), 6)},
        "accounts_health": {**accounts_health, "items": accounts}, "funnel_6layer": funnel,
        "asset_counts": asset_counts, "region_kpis": region_kpis,
        "state_counts": state_counts, "scheduled_count": sum(state_counts.get(key, 0) for key in PENDING_STATES),
        "succeeded_count": state_counts.get("SUCCEEDED", 0), "attention_count": sum(state_counts.get(key, 0) for key in ATTENTION_STATES),
        "dispatches_cn": dispatches["cn"], "dispatches_en": dispatches["en"],
        "l1_top_signals": signals, "l4_pending_drafts": inbox, "l4_pending_count": len(inbox),
        "analytics_7d": analytics, "growth": growth,
        "goals_progress": growth["goals_progress"], "roi_summary": growth["roi_summary"],
        "rsi": _rsi_snapshot(session),
    }


def snapshot_contract(snapshot: dict) -> dict:
    return {
        "paused": bool(snapshot["paused"]),
        "spend_today_usd": snapshot["budget"]["spend_today_usd"],
        "region_kpis": {key: {name: snapshot["region_kpis"][key][name] for name in ("today_sent", "pending")} for key in ("cn", "en")},
        "x_api": {key: snapshot[key] for key in ("scheduled_count", "succeeded_count", "attention_count")},
        "analytics": {key: {name: snapshot["analytics_7d"]["battle_regions"][key]["totals"][name] for name in ("posts", "impressions", "engagements", "clicks")} for key in ("cn", "en")},
        "legacy_totals": {name: snapshot["analytics_7d"]["legacy_battle"]["totals"][name] for name in ("posts", "impressions", "engagements", "clicks")},
        "growth": growth_contract(snapshot["growth"]),
        "rsi": _rsi_contract(snapshot.get("rsi") or {}),
    }


def render_daily_markdown(snapshot: dict) -> str:
    lines = ["# 王婆每日战报", "", f"生成时间：{snapshot['generated_at']} · 近 {snapshot['window_days']} 天", "", f"运行状态：{'已急停，暂停新任务' if snapshot['paused'] else '正常运行'} · X API 今日花费 ${snapshot['budget']['spend_today_usd']:.4f} / ${snapshot['budget']['daily_limit_usd']:.2f}", ""]
    for region, label in (("cn", "CN 中文赛区"), ("en", "EN 英文出海赛区")):
        kpi = snapshot["region_kpis"][region]
        total = snapshot["analytics_7d"]["battle_regions"][region]["totals"]
        mix = snapshot["analytics_7d"]["battle_regions"][region]["recommended_mix"]
        lines += [f"## {label}", "", f"今日已发 {kpi['today_sent']} · 待发 {kpi['pending']} · 待处理 {kpi['attention']}。", "", f"作品 {total['posts']} · 曝光 {total['impressions']} · 互动 {total['engagements']} · 点击 {total['clicks']}。", "", "次日 4-4-2 建议：" + " / ".join(f"{PILLAR_LABELS[key]} {round(mix[key] * 100)}%" for key in PILLARS), ""]
    growth = snapshot.get("growth") or {}
    for region, label in (("cn", "CN 中文赛区"), ("en", "EN 英文出海赛区")):
        item = growth.get("by_region", {}).get(region, {})
        roi = item.get("roi_summary", {})
        lines += [f"## {label} · 四大目标", "", f"净涨粉 {item.get('followers_gained', 0)} · 软件净营收 ${roi.get('net_revenue_usd', 0):.2f} · ROI {roi.get('roi_display', '0.00x')}。", ""]
        for goal in growth.get("goals_progress", []):
            if goal.get("region") not in {region, "all"}:
                continue
            actual, targets, progress = goal["actual"], {"followers_gained": goal["followers_gain_target"], "impressions": goal["impressions_target"], "engagements": goal["engagements_target"], "conversions": goal["conversions_target"]}, goal["progress"]
            lines += [f"### {goal['label']}", "", f"涨粉 {actual['followers_gained']} / {targets['followers_gained']}（{progress['followers_gained'] or 0}%） · 阅读 {actual['impressions']} / {targets['impressions']}（{progress['impressions'] or 0}%） · 互动 {actual['engagements']} / {targets['engagements']}（{progress['engagements'] or 0}%） · 购买 {actual['conversions']} / {targets['conversions']}（{progress['conversions'] or 0}%）。", ""]
    lines += ["## 待办", "", f"情报待立项 {snapshot['funnel_6layer'][0]['count']} · 待审互动 {snapshot['l4_pending_count']}。", "", "所有互动草稿须经人工批准后才会进入发送队列。"]
    return "\n".join(lines) + "\n"


def _layout(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>
body{{margin:0;background:var(--orca-bg,#f5f5f7);color:var(--orca-text,#1d1d1f);font:14px/1.65 -apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif}}.wp{{max-width:920px;margin:0 auto;padding:20px 0 36px}}section{{padding:16px 0;border-bottom:1px solid var(--orca-border,#d9dce3)}}h1{{font-size:24px;margin:0 0 8px}}h2{{font-size:17px;margin:0 0 10px}}p{{margin:6px 0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}}.card{{padding:12px;border:1px solid var(--orca-border,#d9dce3);border-radius:10px;background:var(--orca-card-bg,#fff)}}.muted{{color:var(--orca-muted,#6e6e73)}}.kpis{{display:flex;gap:16px;flex-wrap:wrap}}.kpis b{{font-size:20px;display:block}}.warn{{color:var(--orca-warning,#a15c07)}}.bad{{color:var(--orca-danger,#b42318)}}ul{{padding-left:20px}}a{{color:var(--orca-link,#1769aa)}}@media(max-width:600px){{.wp{{padding:12px 0 24px}}section{{padding:12px 0}}}}
</style></head><body><main class="wp">{body}</main></body></html>"""


def render_l6_html(snapshot: dict, *, daily: bool = False) -> str:
    budget = snapshot["budget"]
    parts = [f"<section><h1>{'王婆每日战报' if daily else '王婆 · 全平台同源看板'}</h1><p class='muted'>{html.escape(snapshot['generated_at'])} · 近 {snapshot['window_days']} 天 · {'<span class=bad>已急停</span>' if snapshot['paused'] else '正常运行'}</p><p>X API 今日花费 <b>${budget['spend_today_usd']:.4f}</b> / ${budget['daily_limit_usd']:.2f}，剩余 ${budget['remaining_usd']:.4f}</p></section>"]
    for region, label in (("cn", "CN 中文赛区"), ("en", "EN 英文出海赛区")):
        kpi = snapshot["region_kpis"][region]
        total = snapshot["analytics_7d"]["battle_regions"][region]["totals"]
        parts.append(f"<section><h2>{label}</h2><div class='kpis'><span><b>{kpi['today_sent']}</b>今日已发</span><span><b>{kpi['pending']}</b>待发</span><span><b>{total['impressions']}</b>曝光</span><span><b>{total['engagements']}</b>互动</span></div><p class='muted'>窗口内 {total['posts']} 份作品 · 点击 {total['clicks']} · 待处理 {kpi['attention']}</p></section>")
    growth = snapshot.get("growth") or {}
    goal_cards = []
    for goal in growth.get("goals_progress", []):
        actual, progress = goal["actual"], goal["progress"]
        goal_cards.append(f"<div class='card'><b>{html.escape(goal['label'])}</b><p>净涨粉 {actual['followers_gained']} / {goal['followers_gain_target']} · 阅读 {actual['impressions']} / {goal['impressions_target']}</p><p>互动 {actual['engagements']} / {goal['engagements_target']} · 购买 {actual['conversions']} / {goal['conversions_target']}</p><p>净营收 ${actual['net_revenue_usd']:.2f} · ROI {growth.get('by_region', {}).get(goal['region'], {}).get('roi_summary', {}).get('roi_display', '0.00x')}</p></div>")
    parts.append("<section><h2>四大运维目标与软件购买 ROI</h2><p>总净涨粉 " + str(growth.get("followers_gained", 0)) + " · 净营收 $" + f"{growth.get('roi_summary', {}).get('net_revenue_usd', 0):.2f}" + " · ROI " + html.escape(growth.get("roi_summary", {}).get("roi_display", "0.00x")) + "</p><div class='grid'>" + ("".join(goal_cards) or "<p class='muted'>尚未设置目标</p>") + "</div></section>")
    parts.append("<section><h2>六层流水线</h2><div class='grid'>" + "".join(f"<div class='card'><b>{html.escape(item['name'])} · {item['count']}</b><p class='muted'>{html.escape(item['note'])}</p></div>" for item in snapshot["funnel_6layer"]) + "</div></section>")
    parts.append("<section><h2>需要你处理</h2><ul>" + "".join(f"<li>{html.escape(item['title'])} · {html.escape(item['pool_key'])} · 热度 {item['heat_score']:g}</li>" for item in snapshot["l1_top_signals"]) + "".join(f"<li>{item['item_key']} · {html.escape(item.get('draft_reply') or '')[:120]} · 待人工批准</li>" for item in snapshot["l4_pending_drafts"]) + "</ul></section>")
    if daily:
        parts.append("<section><pre style='white-space:pre-wrap;font:inherit'>" + html.escape(render_daily_markdown(snapshot)) + "</pre></section>")
    return _layout("王婆每日战报" if daily else "王婆全平台同源看板", "".join(parts))
