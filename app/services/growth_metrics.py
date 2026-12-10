"""SQLite-backed growth projection, shared with the Autopilot implementation."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlmodel import select

from app.models import ContentAsset, ConversionEvent, DispatchJob, GrowthGoal
from app.services.growth_core import add_utm, contract, conversion_privacy_error, growth_snapshot, utc_now


class GoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_kind: str = "region"
    region: str = "all"
    account_id: Optional[int] = None
    period_kind: str = "monthly"
    period_label: str = ""
    window_days: int = Field(30, ge=1, le=365)
    followers_gain_target: int = Field(0, ge=0)
    impressions_target: int = Field(0, ge=0)
    engagements_target: int = Field(0, ge=0)
    conversions_target: int = Field(0, ge=0)
    revenue_usd_target: float = Field(0, ge=0)
    min_roi_target: float = Field(0, ge=0)
    active: bool = True

    @field_validator("scope_kind")
    @classmethod
    def valid_scope(cls, value):
        if value not in {"region", "account", "global"}:
            raise ValueError("scope_kind must be region, account or global")
        return value

    @field_validator("region")
    @classmethod
    def valid_region(cls, value):
        if value not in {"cn", "en", "all"}:
            raise ValueError("region must be cn, en or all")
        return value

    @field_validator("period_kind")
    @classmethod
    def valid_period(cls, value):
        if value not in {"weekly", "monthly"}:
            raise ValueError("period_kind must be weekly or monthly")
        return value

    @field_validator("period_label")
    @classmethod
    def valid_label(cls, value):
        if not value.strip() or len(value.strip()) > 120:
            raise ValueError("period_label must be 1-120 characters")
        return value.strip()


class ConversionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dedup_key: str = Field(min_length=1, max_length=160)
    product_code: str
    event_kind: str
    region: str = ""
    platform: str = ""
    account_id: Optional[int] = None
    asset_id: Optional[int] = None
    variant_id: Optional[int] = None
    dispatch_job_id: Optional[int] = None
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    utm_content: str = ""
    quantity: int = Field(1, ge=1)
    gross_usd: float = Field(0, ge=0)
    net_usd: float = 0.0
    currency: str = "USD"
    external_ref: str = ""
    occurred_at: Optional[str] = None

    @field_validator("event_kind")
    @classmethod
    def valid_kind(cls, value):
        if value not in {"landing_click", "trial_download", "checkout_init", "purchase", "refund"}:
            raise ValueError("unknown conversion event_kind")
        return value

    @field_validator("region")
    @classmethod
    def valid_event_region(cls, value):
        if value not in {"", "cn", "en"}:
            raise ValueError("region must be cn, en or empty")
        return value

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value):
        if value != "USD":
            raise ValueError("Phase 4 ROI ledger accepts USD only")
        return value


class ConversionBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[ConversionIn] = Field(default_factory=list, max_length=500)


def connection(session):
    raw = session.connection().connection
    return raw


def _time(value: str | None) -> str:
    if not value:
        return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise HTTPException(422, "occurred_at must be an ISO timestamp") from exc


def ingest_conversions(session, payload: ConversionBatchIn) -> dict:
    result = {"ok": True, "created": 0, "skipped_duplicate": 0, "rejected_pii_or_dlp": 0, "items": []}
    for index, event in enumerate(payload.events):
        raw = event.model_dump()
        if conversion_privacy_error(raw):
            result["rejected_pii_or_dlp"] += 1
            result["items"].append({"index": index, "action": "rejected_pii_or_dlp"})
            continue
        if session.exec(select(ConversionEvent).where(ConversionEvent.dedup_key == event.dedup_key)).first():
            result["skipped_duplicate"] += 1
            result["items"].append({"index": index, "action": "skipped_duplicate"})
            continue
        values = raw
        job = session.get(DispatchJob, event.dispatch_job_id) if event.dispatch_job_id else None
        if job is None and event.utm_content.startswith("job_") and event.utm_content[4:].isdigit():
            job = session.get(DispatchJob, int(event.utm_content[4:]))
        asset = session.get(ContentAsset, event.asset_id) if event.asset_id else (session.get(ContentAsset, job.asset_id) if job else None)
        if asset is None and event.utm_campaign:
            asset = session.exec(select(ContentAsset).where(ContentAsset.asset_uid.startswith(event.utm_campaign))).first()
        if job is None and event.utm_content.startswith("job_"):
            result["items"].append({"index": index, "action": "unmatched_attribution"})
        if job:
            values.update({"dispatch_job_id": job.id, "asset_id": job.asset_id, "variant_id": job.variant_id,
                           "account_id": job.account_id, "region": job.region, "platform": job.platform})
        elif asset:
            values.update({"asset_id": asset.id, "region": event.region or asset.region})
        if event.event_kind == "purchase":
            values["gross_usd"] = event.gross_usd or max(0.0, event.net_usd)
            values["net_usd"] = event.net_usd or event.gross_usd
        elif event.event_kind == "refund":
            values["net_usd"] = -abs(event.net_usd or event.gross_usd)
        else:
            values["gross_usd"] = values["net_usd"] = 0.0
        values["occurred_at"] = _time(event.occurred_at)
        item = ConversionEvent(**values)
        session.add(item)
        session.flush()
        result["created"] += 1
        result["items"].append({"index": index, "action": "created", "id": item.id})
    session.commit()
    return result


def snapshot(session, *, window_days: int = 7, region: str = "all") -> dict:
    conn = connection(session)
    result = growth_snapshot(conn, window_days=window_days, region=region)
    result["goals_progress"] = goal_progress(conn, window_days=window_days, region=region, growth=result)
    return result


def goal_progress(conn, *, window_days: int, region: str, growth: dict) -> list[dict]:
    from app.services.growth_core import _goal_progress
    return _goal_progress(conn, growth["since_iso"], growth["generated_at"], region, growth["followers_by_account"], _latest(conn, growth["since_iso"]), growth)


def _latest(conn, since: str) -> list[dict]:
    from app.services.growth_core import _latest_metrics
    return _latest_metrics(conn, since)


__all__ = ["GoalIn", "ConversionBatchIn", "add_utm", "contract", "growth_snapshot", "ingest_conversions", "snapshot"]
