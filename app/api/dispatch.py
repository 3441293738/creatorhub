"""L3 unified dispatch preflight, batch creation, cancellation and kill switch."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import select

from app.db import get_session
from app.models import ContentAsset, ContentMediaFile, ContentVariant, DispatchJob, DouyinAccount, PublishTask, WpApiSpendLedger, WpSystemFlag
from app.services.growth_core import add_utm, utm_text
from app.services.region_guard import assert_region_isolation
from app.services.vault_fs import VaultFS
from app.api.vault import DEFAULT_VAULT_ROOT

router = APIRouter()


class DispatchTargetIn(BaseModel):
    variant_id: int
    account_id: int
    scheduled_at: str
    publish_action: str = "publish"
    stagger_minutes: int = 0
    auto_utm: bool = False


class DispatchBatchIn(BaseModel):
    asset_id: int
    targets: list[DispatchTargetIn] = Field(default_factory=list)
    auto_utm: bool = False


class UtmLinkIn(BaseModel):
    url: str
    asset_id: int
    variant_id: Optional[int] = None
    dispatch_job_id: int
    platform: str
    region: str
    content_format: str


class CancelIn(BaseModel):
    reason: str = "cancelled by operator"


class KillSwitchIn(BaseModel):
    paused: bool


def _channel(account: DouyinAccount) -> str:
    return "x_oauth_api" if account.platform == "twitter" else "hub_browser_publish"


def _parse(value: str) -> datetime:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if value.tzinfo else value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(account_id: int, content_hash: str, scheduled_at: str) -> tuple[str, str]:
    slot = scheduled_at[:13]
    return hashlib.sha256(f"{account_id}|{content_hash}|{slot}".encode("utf-8")).hexdigest(), slot


def _job_dict(job: DispatchJob) -> dict:
    return {
        "id": job.id, "asset_id": job.asset_id, "variant_id": job.variant_id,
        "account_id": job.account_id, "region": job.region, "platform": job.platform,
        "execution_channel": job.execution_channel, "x_oauth_slot": job.x_oauth_slot,
        "publish_task_id": job.publish_task_id, "publish_action": job.publish_action,
        "time_slot": job.time_slot, "idempotency_key": job.idempotency_key,
        "scheduled_at": job.scheduled_at, "state": job.state,
        "remote_post_id": job.remote_post_id, "remote_url": job.remote_url,
        "followup_reply_id": job.followup_reply_id, "last_error": job.last_error,
        "legacy_target_id": job.legacy_target_id, "created_at": job.created_at,
        "updated_at": job.updated_at, "published_at": job.published_at,
    }


def _cost(variant: ContentVariant, account: DouyinAccount) -> float:
    if account.platform != "twitter":
        return 0.0
    return 0.03 if variant.target_format == "x_article" else 0.015


def _dlp_ok(text: str) -> bool:
    return not re.search(r"sk-[A-Za-z0-9_\-]{3,}|Bearer\s+[A-Za-z0-9._\-]{4,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", text or "")


def _get(asset_id: int, variant_id: int, account_id: int, session):
    asset = session.get(ContentAsset, int(asset_id))
    variant = session.get(ContentVariant, int(variant_id))
    account = session.get(DouyinAccount, int(account_id))
    if asset is None or variant is None or account is None:
        raise HTTPException(404, "asset, variant or account not found")
    if variant.asset_id != asset.id:
        raise HTTPException(422, {"code": "ERR_REGION_ISOLATION_VIOLATION", "message": "variant does not belong to asset"})
    return asset, variant, account


def _duplicate(session, account_id: int, content_hash: str, scheduled_at: str) -> Optional[DispatchJob]:
    key, slot = _key(account_id, content_hash, scheduled_at)
    return session.exec(select(DispatchJob).where(
        (DispatchJob.idempotency_key == key)
        | ((DispatchJob.account_id == account_id) & (DispatchJob.content_hash == content_hash) & (DispatchJob.time_slot == slot))
    )).first()


@router.post("/api/l3/dispatch/preflight")
def preflight(body: DispatchBatchIn):
    results = []
    with get_session() as session:
        for target in body.targets:
            errors = []
            region_ok = True
            language_ok = True
            try:
                asset, variant, account = _get(body.asset_id, target.variant_id, target.account_id, session)
                channel = _channel(account)
                assert_region_isolation(
                    asset, variant, account, execution_channel=channel,
                    oauth_slot=account.oauth_slot if channel == "x_oauth_api" else "",
                )
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
                gate = detail.get("gate", "hierarchy")
                if gate == "language":
                    language_ok = False
                else:
                    region_ok = False
                errors.append({"code": "ERR_REGION_ISOLATION_VIOLATION", "gate": gate, "message": detail.get("message", "region blocked")})
                asset = session.get(ContentAsset, body.asset_id)
                variant = session.get(ContentVariant, target.variant_id)
                account = session.get(DouyinAccount, target.account_id)
            text = "\n".join((variant.title, variant.body, variant.first_comment_text)) if variant else ""
            dlp_ok = _dlp_ok(text)
            if not dlp_ok:
                errors.append({"code": "DLP_BLOCKED"})
            duplicate = _duplicate(session, target.account_id, asset.content_hash, target.scheduled_at) if asset else None
            if duplicate:
                errors.append({"code": "DUPLICATE_DISPATCH", "existing_job_id": duplicate.id})
            results.append({
                "variant_id": target.variant_id, "account_id": target.account_id,
                "region_ok": region_ok, "language_ok": language_ok, "dlp_ok": dlp_ok,
                "duplicate_ok": duplicate is None, "estimated_cost_usd": _cost(variant, account) if variant and account else 0.0,
                "errors": errors,
            })
    return {"ok": all(not item["errors"] for item in results), "results": results}


def _browser_task(asset: ContentAsset, variant: ContentVariant, account: DouyinAccount, target: DispatchTargetIn, scheduled_at: datetime, session) -> PublishTask:
    media_ids = json.loads(variant.media_file_ids_json or "[]")
    paths = []
    vault = VaultFS(__import__("os").environ.get("WANGPO_VAULT_ROOT", DEFAULT_VAULT_ROOT))
    for media_id in media_ids:
        media = session.get(ContentMediaFile, int(media_id))
        if media and media.asset_id == asset.id:
            paths.append(str(vault.safe_path(media.rel_path)))
    cover = session.get(ContentMediaFile, int(variant.cover_media_id)) if variant.cover_media_id else None
    options = json.loads(variant.platform_options_json or "{}")
    fb_options = dict(options.get("facebook", {}))
    yt_options = dict(options.get("youtube", {}))
    if variant.first_comment_text:
        fb_options["first_comment"] = variant.first_comment_text
        yt_options["first_comment"] = variant.first_comment_text
    task = PublishTask(
        platform=account.platform, account_id=account.id,
        media_type="video" if asset.content_format in {"short_video", "long_video"} else "images",
        title=variant.title or asset.title, desc=variant.body or asset.raw_markdown,
        topics=variant.topics, media_json=json.dumps(paths),
        cover_path=str(vault.safe_path(cover.rel_path)) if cover else "",
        publish_action=target.publish_action, scheduled_at=scheduled_at,
        scheduled_at_is_utc=True, status="pending", asset_id=asset.id,
        variant_id=variant.id, region=asset.region,
        fb_options_json=json.dumps(fb_options, ensure_ascii=False),
        yt_options_json=json.dumps(yt_options, ensure_ascii=False),
    )
    session.add(task)
    session.flush()
    return task


def _auto_utm_enabled(enabled: bool, text: str) -> bool:
    if enabled:
        return True
    domains = {item.strip().lower() for item in os.environ.get("WANGPO_PUBLIC_PRODUCT_DOMAINS", "").split(",") if item.strip()}
    return any(urlsplit(url).hostname in domains for url in re.findall(r"https?://[^\s<>\]\)\"']+", text or ""))


def _job_variant(asset: ContentAsset, variant: ContentVariant, account: DouyinAccount, job_id: int, enabled: bool, session) -> ContentVariant:
    if not _auto_utm_enabled(enabled, variant.first_comment_text):
        return variant
    text = utm_text(variant.first_comment_text, asset_uid=asset.asset_uid, job_id=job_id,
                    platform=account.platform, region=asset.region, content_format=asset.content_format)
    if text == variant.first_comment_text:
        return variant
    values = variant.model_dump(exclude={"id", "legacy_variant_id", "created_at", "updated_at"})
    options = json.loads(values.get("platform_options_json") or "{}")
    options["followup_text"] = text
    values["first_comment_text"] = text
    values["platform_options_json"] = json.dumps(options, ensure_ascii=False)
    values["legacy_variant_id"] = None
    clone = ContentVariant(**values)
    session.add(clone)
    session.flush()
    return clone


@router.post("/api/l3/dispatch/utm-link")
def utm_link(body: UtmLinkIn):
    with get_session() as session:
        asset = session.get(ContentAsset, body.asset_id)
        job = session.get(DispatchJob, body.dispatch_job_id)
        if asset is None or job is None or job.asset_id != asset.id or (body.variant_id and job.variant_id != body.variant_id):
            raise HTTPException(422, "asset、variant 与 dispatch job 必须匹配")
        if body.region != asset.region or body.platform != job.platform:
            raise HTTPException(422, "UTM 赛区与平台必须和派发任务一致")
        try:
            url = add_utm(body.url, asset_uid=asset.asset_uid, job_id=job.id, platform=body.platform, region=body.region, content_format=body.content_format)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True, "url": url, "asset_id": asset.id, "dispatch_job_id": job.id}


@router.post("/api/l3/dispatch/batch")
def batch(body: DispatchBatchIn):
    created = []
    rejected = []
    with get_session() as session:
        for index, target in enumerate(body.targets):
            asset, variant, account = _get(body.asset_id, target.variant_id, target.account_id, session)
            channel = _channel(account)
            assert_region_isolation(
                asset, variant, account, execution_channel=channel,
                oauth_slot=account.oauth_slot if channel == "x_oauth_api" else "",
            )
            if not _dlp_ok("\n".join((variant.title, variant.body, variant.first_comment_text))):
                raise HTTPException(422, {"code": "DLP_BLOCKED", "account_id": account.id})
            if target.publish_action not in {"publish", "draft"}:
                raise HTTPException(422, "publish_action must be publish or draft")
            scheduled = _parse(target.scheduled_at)
            if target.stagger_minutes > 0:
                scheduled += timedelta(minutes=target.stagger_minutes * index)
            scheduled_iso = _iso(scheduled)
            duplicate = _duplicate(session, account.id, asset.content_hash, scheduled_iso)
            if duplicate:
                rejected.append({"account_id": account.id, "variant_id": variant.id, "reason": "duplicate", "existing_job_id": duplicate.id})
                continue
            key, slot = _key(account.id, asset.content_hash, scheduled_iso)
            publish_task = None
            job = DispatchJob(
                asset_id=asset.id, variant_id=variant.id, account_id=account.id,
                region=asset.region, platform=account.platform, execution_channel=channel,
                x_oauth_slot=account.oauth_slot if channel == "x_oauth_api" else "",
                publish_task_id=publish_task.id if publish_task else None,
                publish_action=target.publish_action, content_hash=asset.content_hash,
                time_slot=slot, idempotency_key=key, scheduled_at=scheduled_iso,
            )
            session.add(job)
            session.flush()
            variant = _job_variant(asset, variant, account, job.id, target.auto_utm or body.auto_utm, session)
            job.variant_id = variant.id
            session.add(job)
            if channel == "hub_browser_publish":
                publish_task = _browser_task(asset, variant, account, target, scheduled, session)
                job.publish_task_id = publish_task.id
                session.add(job)
            if publish_task is not None:
                publish_task.dispatch_job_id = job.id
                session.add(publish_task)
            created.append({**_job_dict(job), "created": True})
        session.commit()
    return {"ok": True, "created_jobs": created, "rejected": rejected}


@router.get("/api/l3/dispatch")
def list_dispatch(region: str = "all", execution_channel: str = "", platform: str = "", account_id: int = 0, state: str = "", limit: int = 100):
    with get_session() as session:
        query = select(DispatchJob)
        if region != "all":
            query = query.where(DispatchJob.region == region)
        if execution_channel:
            query = query.where(DispatchJob.execution_channel == execution_channel)
        if platform:
            query = query.where(DispatchJob.platform == platform)
        if account_id:
            query = query.where(DispatchJob.account_id == account_id)
        if state:
            query = query.where(DispatchJob.state == state)
        jobs = session.exec(query.order_by(DispatchJob.scheduled_at, DispatchJob.id).limit(max(1, min(500, limit)))).all()
        asset_titles = {asset.id: asset.title for asset in session.exec(select(ContentAsset).where(ContentAsset.id.in_({job.asset_id for job in jobs}))).all()} if jobs else {}
        account_items = [{
            "id": account.id, "platform": account.platform, "nickname": account.nickname,
            "alias": account.alias, "display_name": account.alias or account.nickname or f"账号 #{account.id}",
            "douyin_id": account.douyin_id, "region": account.region,
            "region_locked": bool(account.region_locked), "oauth_slot": account.oauth_slot,
        } for account in session.exec(select(DouyinAccount)).all()]
        counts = {}
        for job in session.exec(select(DispatchJob)).all():
            counts[job.state] = counts.get(job.state, 0) + 1
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        ledger = session.exec(select(WpApiSpendLedger)).all()
        spend = sum(item.cost_usd for item in ledger if item.created_at.startswith(today) and item.status in {"succeeded", "reserved"})
        flag = session.get(WpSystemFlag, "kill_switch")
        return {
            "items": [{**_job_dict(item), "asset_title": asset_titles.get(item.asset_id, "")} for item in jobs], "accounts": account_items, "counts_by_state": counts,
            "budget": {"spend_today_usd": round(spend, 6), "daily_limit_usd": 0.5, "remaining_usd": round(max(0.0, 0.5 - spend), 6)},
            "paused": bool(flag and flag.value == "1"),
        }


@router.post("/api/l3/dispatch/{job_id}/cancel")
def cancel(job_id: int, body: CancelIn | None = None):
    with get_session() as session:
        job = session.get(DispatchJob, int(job_id))
        if job is None:
            raise HTTPException(404, "dispatch job not found")
        if job.state == "SUCCEEDED":
            raise HTTPException(409, "already succeeded")
        if job.state != "CANCELLED":
            job.state = "CANCELLED"
            job.last_error = (body.reason if body else "cancelled by operator")
            job.lease_owner = None
            job.lease_expires_at = None
            job.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            session.add(job)
            if job.publish_task_id:
                task = session.get(PublishTask, job.publish_task_id)
                if task and task.status in {"pending", "failed"}:
                    task.status = "canceled"
                    task.error = job.last_error
                    session.add(task)
            session.commit()
        return {"ok": True, "id": job.id, "state": job.state}


@router.post("/api/l3/system/kill-switch")
def kill_switch(body: KillSwitchIn):
    with get_session() as session:
        flag = session.get(WpSystemFlag, "kill_switch") or WpSystemFlag(key="kill_switch", value="0")
        flag.value = "1" if body.paused else "0"
        session.add(flag)
        session.commit()
        return {"ok": True, "paused": body.paused, "kill_switch": flag.value}
