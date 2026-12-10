"""L5 latest-snapshot analytics across eight platforms and CN/EN regions."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import select

from app.db import get_session
from app.local_access import local_request
from app.models import ContentAsset, ConversionEvent, DispatchJob, DouyinAccount, GrowthGoal, WorkMetricsSnapshot
from app.services.growth_metrics import ConversionBatchIn, GoalIn, ingest_conversions, snapshot as growth_snapshot

router = APIRouter()
PILLARS = ("audit", "build_in_public", "product")
LATEST_CTE = """
WITH latest AS (
    SELECT w.*, ROW_NUMBER() OVER (
        PARTITION BY w.platform, w.account_id, w.remote_post_id
        ORDER BY w.captured_at DESC, w.id DESC
    ) AS rn
    FROM work_metrics_snapshot w
    WHERE w.captured_at >= :since_iso
)
"""


def _since(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=max(1, min(365, int(days))))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rows(session, sql: str, params: dict) -> list[dict]:
    return [dict(row) for row in session.execute(text(sql), params).mappings()]


def _region_filter(region: str) -> str:
    return "" if region == "all" else " AND l.region = :region"


def _recommend(rows: list[dict], total_posts: int = 5, performance: dict | None = None) -> dict:
    by_pillar = {pillar: {"impressions": 0, "engagements": 0, "clicks": 0, "posts": 0} for pillar in PILLARS}
    for row in rows:
        pillar = row["pillar"] if row["pillar"] in by_pillar else "uncategorized"
        if pillar not in by_pillar:
            continue
        item = by_pillar[pillar]
        item["impressions"] += int(row["impressions"] or 0)
        item["engagements"] += int(row["engagements"] or 0)
        item["clicks"] += int(row["clicks"] or 0)
        item["posts"] += int(row["posts"] or 0)
    efficiencies = {key: (item["engagements"] + item["clicks"] * 1.5) / item["impressions"] for key, item in by_pillar.items() if item["impressions"] > 0}
    base = dict(zip(PILLARS, (0.4, 0.4, 0.2)))
    if efficiencies:
        max_eff = max(efficiencies.values())
        blended = {key: base[key] * 0.7 + (efficiencies.get(key, 0.0) / max_eff if max_eff else 0.0) * 0.3 for key in PILLARS}
    else:
        blended = dict(base)
    total = sum(blended.values()) or 1.0
    weights = {key: max(0.10, min(0.60, value / total)) for key, value in blended.items()}
    weight_sum = sum(weights.values())
    rounded = {key: int(round(value / weight_sum * 100)) for key, value in weights.items()}
    drift = 100 - sum(rounded.values())
    if drift:
        top = max(rounded, key=rounded.get)
        rounded[top] = max(0, rounded[top] + drift)
    slots = {key: int(round(total_posts * rounded[key] / 100.0)) for key in PILLARS}
    while sum(slots.values()) < total_posts:
        top = max(slots, key=slots.get)
        slots[top] += 1
    while sum(slots.values()) > total_posts:
        candidates = [key for key in PILLARS if slots[key] > 0]
        slots[min(candidates, key=slots.get)] -= 1
    weights = {key: rounded[key] / 100.0 for key in PILLARS}
    if performance is not None:
        from app.services.growth_core import boost_mix
        weights, slots = boost_mix(weights, slots, performance, total_posts)
    return {"weights": weights, "slots": slots, "by_pillar": by_pillar}


@router.get("/api/l5/analytics/summary")
def analytics_summary(window_days: int = 7, region: str = "all"):
    params = {"since_iso": _since(window_days), "region": region}
    with get_session() as session:
        account_sql = LATEST_CTE + """
            SELECT l.region, l.account_id, a.platform,
                   COALESCE(NULLIF(a.alias, ''), a.nickname) AS account_name,
                   COUNT(*) AS posts, SUM(l.impressions) AS impressions,
                   SUM(l.likes + l.comments + l.shares + l.saves) AS engagements,
                   SUM(l.likes) AS likes, SUM(l.comments) AS comments,
                   SUM(l.shares) AS shares, SUM(l.saves) AS saves, SUM(l.clicks) AS clicks,
                   ROUND(AVG(l.likes + l.comments * 3.0 + l.saves * 3.0 + l.shares * 4.0 + l.clicks * 2.0), 2) AS avg_weighted_score,
                   CASE WHEN SUM(CASE WHEN l.reach_metric_kind != 'unknown' THEN l.impressions ELSE 0 END) > 0
                        THEN ROUND(SUM(CASE WHEN l.reach_metric_kind != 'unknown' THEN (l.likes + l.comments + l.shares + l.saves) ELSE 0 END) * 1.0
                                   / SUM(CASE WHEN l.reach_metric_kind != 'unknown' THEN l.impressions ELSE 0 END), 4)
                        ELSE NULL END AS engagement_rate
            FROM latest l JOIN douyinaccount a ON a.id = l.account_id
            WHERE l.rn = 1 AND (:region = 'all' OR l.region = :region)
            GROUP BY l.region, l.account_id ORDER BY l.region, engagements DESC
        """
        by_account = _rows(session, account_sql, params)
        format_sql = LATEST_CTE + """
            SELECT l.region, COALESCE(NULLIF(l.content_format, ''), 'unclassified') AS content_format,
                   l.pillar, COUNT(*) AS posts, SUM(l.impressions) AS impressions,
                   SUM(l.likes + l.comments + l.shares + l.saves) AS engagements,
                   SUM(l.clicks) AS clicks,
                   ROUND(AVG(l.likes + l.comments * 3.0 + l.saves * 3.0 + l.shares * 4.0 + l.clicks * 2.0), 2) AS avg_weighted_score,
                   CASE WHEN SUM(l.impressions) > 0
                        THEN ROUND(SUM(l.likes + l.comments + l.shares + l.saves + l.clicks * 1.5) * 1.0 / SUM(l.impressions), 4)
                        ELSE NULL END AS efficiency_score
            FROM latest l WHERE l.rn = 1 AND (:region = 'all' OR l.region = :region)
            GROUP BY l.region, content_format, l.pillar
            ORDER BY l.region, avg_weighted_score DESC
        """
        by_format = _rows(session, format_sql, params)
        by_region = []
        for row in by_account:
            existing = next((item for item in by_region if item["region"] == row["region"]), None)
            if existing is None:
                existing = {"region": row["region"], "accounts": 0, "posts": 0, "impressions": 0, "engagements": 0, "clicks": 0}
                by_region.append(existing)
            existing["accounts"] += 1
            for key in ("posts", "impressions", "engagements", "clicks"):
                existing[key] += int(row[key] or 0)
        growth = growth_snapshot(session, window_days=window_days, region=region)
        recommended = {region_key: _recommend([row for row in by_format if row["region"] == region_key], performance=growth["pillar_performance"][region_key]) for region_key in ("cn", "en")}
        for row in by_region:
            row["followers_gained"] = growth["by_region"].get(row["region"], {}).get("followers_gained", 0)
        for row in by_account:
            row["followers_gained"] = growth["followers_by_account"].get(row["account_id"], {}).get("followers_gained", 0)
        top_sql = LATEST_CTE + """
            SELECT l.platform, l.account_id, l.region, l.remote_post_id,
                   COALESCE(a.title, l.remote_post_id) AS title, l.impressions,
                   l.likes + l.comments + l.shares + l.saves AS engagements,
                   l.clicks, l.captured_at
            FROM latest l LEFT JOIN content_asset a ON a.id = l.asset_id
            WHERE l.rn = 1 AND (:region = 'all' OR l.region = :region)
            ORDER BY l.impressions DESC, engagements DESC LIMIT 8
        """
        top_works = _rows(session, top_sql, params)
        return {
            "window_days": window_days, "by_region": by_region, "by_account": by_account,
            "by_format": by_format, "by_pillar": by_format, "recommended_mix": recommended,
            "top_works": top_works, "followers_gained": growth["followers_gained"],
            "goals_progress": growth["goals_progress"], "roi_summary": growth["roi_summary"],
            "conversion_funnel": growth["conversion_funnel"], "top_roi_works": growth["top_roi_works"],
            "growth": growth,
        }


@router.get("/api/l5/analytics/asset/{asset_id}")
def analytics_asset(asset_id: int):
    with get_session() as session:
        asset = session.get(ContentAsset, int(asset_id))
        if asset is None:
            return {"asset": None, "cross_platform_matrix": [], "trend": []}
        sql = LATEST_CTE + """
            SELECT l.platform, l.account_id, a.nickname, l.impressions, l.likes,
                   l.comments, l.shares, l.saves, l.clicks,
                   (l.likes + l.comments * 3 + l.saves * 3 + l.shares * 4 + l.clicks * 2) AS weighted_score,
                   l.captured_at
            FROM latest l JOIN douyinaccount a ON a.id = l.account_id
            WHERE l.rn = 1 AND l.asset_id = :asset_id
            ORDER BY weighted_score DESC
        """
        matrix = _rows(session, sql, {"asset_id": asset_id, "since_iso": _since(365)})
        trend = [dict(row) for row in session.execute(text("""
            SELECT platform, remote_post_id, impressions, likes, comments, shares, saves, clicks, captured_at
            FROM work_metrics_snapshot WHERE asset_id = :asset_id ORDER BY captured_at, id
        """), {"asset_id": asset_id}).mappings()]
        return {"asset": {"id": asset.id, "title": asset.title, "region": asset.region, "content_format": asset.content_format, "pillar": asset.pillar}, "cross_platform_matrix": matrix, "trend": trend}


def goal_dict(goal: GrowthGoal) -> dict:
    return goal.model_dump()


@router.get("/api/l5/goals")
def list_goals(active_only: bool = False):
    with get_session() as session:
        query = select(GrowthGoal)
        if active_only:
            query = query.where(GrowthGoal.active == True)  # noqa: E712
        items = session.exec(query.order_by(GrowthGoal.region, GrowthGoal.id)).all()
        return {"items": [goal_dict(item) for item in items], "total": len(items)}


@router.post("/api/l5/goals")
def create_goal(body: GoalIn):
    with get_session() as session:
        goal = GrowthGoal(**body.model_dump())
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return goal_dict(goal)


@router.put("/api/l5/goals/{goal_id}")
def update_goal(goal_id: int, body: dict):
    allowed = set(GoalIn.model_fields)
    if set(body) - allowed - {"id", "created_at", "updated_at"}:
        raise HTTPException(422, "目标包含不支持的字段")
    with get_session() as session:
        goal = session.get(GrowthGoal, int(goal_id))
        if goal is None:
            raise HTTPException(404, "目标不存在")
        try:
            values = GoalIn(**{**{key: value for key, value in goal_dict(goal).items() if key in allowed}, **{key: value for key, value in body.items() if key in allowed}}).model_dump()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        for key, value in values.items():
            setattr(goal, key, value)
        goal.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return goal_dict(goal)


@router.post("/api/l5/conversions/ingest")
def ingest_conversion_events(body: ConversionBatchIn, request: Request):
    if not local_request(request):
        raise HTTPException(403, "转化回传仅限本机回环")
    with get_session() as session:
        return ingest_conversions(session, body)


@router.get("/api/l5/conversions")
def list_conversion_events(region: str = "", product_code: str = "", event_kind: str = "", window_days: int = 30, page: int = 1, page_size: int = 50):
    with get_session() as session:
        query = select(ConversionEvent).where(ConversionEvent.occurred_at >= _since(window_days))
        if region and region != "all":
            query = query.where(ConversionEvent.region == region)
        if product_code:
            query = query.where(ConversionEvent.product_code == product_code)
        if event_kind:
            query = query.where(ConversionEvent.event_kind == event_kind)
        rows = session.exec(query.order_by(ConversionEvent.occurred_at.desc(), ConversionEvent.id.desc())).all()
        page, page_size = max(1, page), max(1, min(100, page_size))
        start = (page - 1) * page_size
        return {"items": [row.model_dump() for row in rows[start:start + page_size]], "total": len(rows), "pages": (len(rows) + page_size - 1) // page_size}


class HarvestNowIn(BaseModel):
    region: str = "all"
    include_x: bool = True
    include_hub_platforms: bool = True


@router.post("/api/l5/metrics/harvest-now")
def harvest_now(body: HarvestNowIn | None = None):
    payload = body or HarvestNowIn()
    with get_session() as session:
        query = select(DouyinAccount)
        if payload.region != "all":
            query = query.where(DouyinAccount.region == payload.region)
        accounts = session.exec(query.order_by(DouyinAccount.dispatch_priority, DouyinAccount.id)).all()
        x_accounts = [account.id for account in accounts if account.platform == "twitter"]
        hub_accounts = [account.id for account in accounts if account.platform != "twitter"]
        return {
            "ok": True,
            "harvested_x": 0,
            "queued_x_accounts": x_accounts if payload.include_x else [],
            "queued_hub_accounts": hub_accounts if payload.include_hub_platforms else [],
            "mode": "scheduled",
        }
