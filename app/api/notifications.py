"""消息通知渠道配置测试、推送历史与 Webhook 订阅及事件投递管理接口。"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import time
from typing import Any, Dict
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field as PydanticField
from sqlmodel import select

from app.db import get_session
from app.event_center import (
    WEBHOOK_EVENTS,
    WEBHOOK_EVENT_LABELS,
    dispatch_event,
    dispatch_pending,
    merge_and_validate_headers,
    normalize_timeout,
    parse_headers,
    redact_headers,
    test_webhook_subscription,
)
from app.models import (
    NotificationChannel,
    NotificationDeliveryLog,
    WebhookEvent,
    WebhookSubscription,
)
from app.notification_config import (
    EVENT_LABELS,
    NOTIFICATION_EVENTS,
    config_summary_tags,
    merge_config,
    normalize_events,
    parse_config,
    parse_events,
    redact_config,
    redact_detail,
    validate_channel_config,
)
from app.monitor_notify import export_monitor_notify_schemas
from app.notifier import CHANNEL_TYPES, record_delivery, send_one
from app.services import collections as collections_service
from app.services import metadata as metadata_service

router = APIRouter()


class WebhookSubscriptionIn(BaseModel):
    name: str = ""
    url: str
    secret: str = ""
    headers: Dict[str, Any] = PydanticField(default_factory=dict)
    timeout_seconds: int = 10
    event_types: list[str] = PydanticField(default_factory=lambda: ["*"])
    enabled: bool = True


class WebhookSubscriptionUpdate(BaseModel):
    name: str | None = None
    url: str | None = None
    secret: str | None = None
    clear_secret: bool = False
    headers: Dict[str, Any] | None = None
    timeout_seconds: int | None = None
    event_types: list[str] | None = None
    enabled: bool | None = None


class WebhookDraftTestIn(BaseModel):
    url: str
    name: str = ""
    secret: str | None = None
    clear_secret: bool = False
    headers: Dict[str, Any] | None = None
    timeout_seconds: int = 10
    webhook_id: int | None = None


def _validate_webhook_url(value: str) -> str:
    value = value.strip()
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise HTTPException(422, "Webhook URL 无效") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(422, "Webhook URL 必须是完整的 HTTP(S) 地址")
    if parsed.username or parsed.password or len(value) > 2000:
        raise HTTPException(422, "Webhook URL 不能包含账号密码且长度须合理")
    return value


def _normalize_webhook_events(raw: list[str] | None) -> list[str]:
    values = collections_service._collection_keywords(raw or [])
    cleaned: list[str] = []
    for item in values:
        val = str(item or "").strip()
        if not val:
            continue
        if val == "*":
            return ["*"]
        if val not in cleaned:
            cleaned.append(val[:80])
    return cleaned or ["*"]


def _webhook_subscription_dict(row: WebhookSubscription) -> dict:
    raw_headers = parse_headers(getattr(row, "headers_json", "{}"))
    return {
        "id": row.id,
        "name": row.name,
        "url": row.url,
        "secret_configured": bool(row.secret),
        "headers": redact_headers(raw_headers),
        "headers_count": len(raw_headers),
        "timeout_seconds": normalize_timeout(getattr(row, "timeout_seconds", 10)),
        "event_types": json.loads(row.event_types or "[]"),
        "enabled": row.enabled,
        "last_status": getattr(row, "last_status", "") or "",
        "last_status_code": int(getattr(row, "last_status_code", 0) or 0),
        "last_error": getattr(row, "last_error", "") or "",
        "last_sent_at": metadata_service._queue_iso(getattr(row, "last_sent_at", None)),
        "created_at": metadata_service._queue_iso(row.created_at),
        "updated_at": metadata_service._queue_iso(row.updated_at),
    }


@router.get("/api/webhooks/meta")
async def webhook_meta():
    return {
        "events": list(WEBHOOK_EVENTS),
        "headers": [
            {"name": "X-CreatorHub-Event", "desc": "事件类型，如 publish.completed / account.operation / webhook.test"},
            {"name": "X-CreatorHub-Delivery", "desc": "唯一事件投递 ID（可用于接收端幂等去重）"},
            {"name": "X-CreatorHub-Timestamp", "desc": "Unix 秒级时间戳"},
            {"name": "X-CreatorHub-Signature-256", "desc": "HMAC-SHA256 签名，格式 sha256=<hex(HMAC_SHA256(secret, raw_body))>"},
        ],
    }


@router.get("/api/webhooks/stats")
async def webhook_stats():
    cutoff = datetime.utcnow() - timedelta(hours=24)
    with get_session() as session:
        recent = session.exec(
            select(WebhookEvent.status, WebhookEvent.delivered_count)
            .where(WebhookEvent.created_at >= cutoff)
        ).all()
        pending_count = len(session.exec(
            select(WebhookEvent.id).where(WebhookEvent.status == "pending")
        ).all())
        failed_count = len(session.exec(
            select(WebhookEvent.id).where(WebhookEvent.status.in_(["failed", "partial"]))
        ).all())
    delivered_24h = sum(1 for st, dc in recent if st == "delivered" and int(dc or 0) > 0)
    failed_24h = sum(1 for st, _ in recent if st in {"failed", "partial"})
    skipped_24h = sum(1 for st, dc in recent if st == "skipped" or (st == "delivered" and int(dc or 0) == 0))
    return {
        "total_24h": len(recent),
        "delivered_24h": delivered_24h,
        "failed_24h": failed_24h,
        "skipped_24h": skipped_24h,
        "pending_total": pending_count,
        "failed_total": failed_count,
    }


@router.post("/api/webhooks/test-draft")
async def test_draft_webhook(body: WebhookDraftTestIn):
    url = _validate_webhook_url(body.url)
    base_secret = ""
    base_headers: dict[str, str] = {}
    if body.webhook_id is not None:
        with get_session() as session:
            existing = session.get(WebhookSubscription, body.webhook_id)
            if not existing:
                raise HTTPException(404, "Webhook 不存在")
            base_secret = existing.secret or ""
            base_headers = parse_headers(existing.headers_json)
    if body.clear_secret:
        secret = ""
    elif body.secret is not None and body.secret != "":
        secret = body.secret
    else:
        secret = base_secret
    headers = merge_and_validate_headers(base_headers, body.headers)
    return await test_webhook_subscription(
        url=url,
        secret=secret,
        custom_headers=headers,
        timeout_seconds=normalize_timeout(body.timeout_seconds),
        subscription_id=body.webhook_id,
        subscription_name=body.name.strip() or "Webhook",
        persist_health=False,
    )


@router.get("/api/webhooks")
async def list_webhooks():
    with get_session() as session:
        rows = session.exec(select(WebhookSubscription).order_by(
            WebhookSubscription.created_at.desc())).all()
    return [_webhook_subscription_dict(row) for row in rows]


@router.post("/api/webhooks")
async def create_webhook(body: WebhookSubscriptionIn):
    headers = merge_and_validate_headers({}, body.headers)
    with get_session() as session:
        row = WebhookSubscription(
            name=body.name.strip()[:120] or "Webhook",
            url=_validate_webhook_url(body.url),
            secret=body.secret,
            headers_json=json.dumps(headers, ensure_ascii=False),
            timeout_seconds=normalize_timeout(body.timeout_seconds),
            event_types=json.dumps(_normalize_webhook_events(body.event_types), ensure_ascii=False),
            enabled=body.enabled,
        )
        session.add(row); session.commit(); session.refresh(row)
        return _webhook_subscription_dict(row)


@router.patch("/api/webhooks/{webhook_id}")
async def update_webhook(webhook_id: int, body: WebhookSubscriptionUpdate):
    with get_session() as session:
        row = session.get(WebhookSubscription, webhook_id)
        if not row:
            raise HTTPException(404, "Webhook 不存在")
        if body.name is not None:
            row.name = body.name.strip()[:120] or "Webhook"
        if body.url is not None:
            row.url = _validate_webhook_url(body.url)
        if body.clear_secret:
            row.secret = ""
        elif body.secret is not None:
            row.secret = body.secret
        if body.headers is not None:
            merged_headers = merge_and_validate_headers(parse_headers(row.headers_json), body.headers)
            row.headers_json = json.dumps(merged_headers, ensure_ascii=False)
        if body.timeout_seconds is not None:
            row.timeout_seconds = normalize_timeout(body.timeout_seconds)
        if body.event_types is not None:
            row.event_types = json.dumps(_normalize_webhook_events(body.event_types), ensure_ascii=False)
        if body.enabled is not None:
            row.enabled = body.enabled
        row.updated_at = datetime.utcnow()
        session.add(row); session.commit(); session.refresh(row)
        return _webhook_subscription_dict(row)


@router.post("/api/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: int):
    with get_session() as session:
        row = session.get(WebhookSubscription, webhook_id)
        if not row:
            raise HTTPException(404, "Webhook 不存在")
        url = row.url
        secret = row.secret or ""
        headers = parse_headers(row.headers_json)
        timeout_seconds = normalize_timeout(row.timeout_seconds)
        name = row.name or f"Webhook #{row.id}"
    res = await test_webhook_subscription(
        url=url,
        secret=secret,
        custom_headers=headers,
        timeout_seconds=timeout_seconds,
        subscription_id=webhook_id,
        subscription_name=name,
        persist_health=True,
    )
    with get_session() as session:
        refreshed = session.get(WebhookSubscription, webhook_id)
        sub_dict = _webhook_subscription_dict(refreshed) if refreshed else None
    return {**res, "subscription": sub_dict}


@router.delete("/api/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: int):
    with get_session() as session:
        row = session.get(WebhookSubscription, webhook_id)
        if row:
            session.delete(row); session.commit()
    return {"ok": True}


@router.get("/api/webhook-events")
async def list_webhook_events(status: str = "", event_type: str = "", limit: int = 100):
    with get_session() as session:
        stmt = select(WebhookEvent)
        if status == "skipped":
            stmt = stmt.where(
                (WebhookEvent.status == "skipped")
                | ((WebhookEvent.status == "delivered") & (WebhookEvent.delivered_count == 0))
            )
        elif status == "delivered":
            stmt = stmt.where(
                (WebhookEvent.status == "delivered") & (WebhookEvent.delivered_count > 0)
            )
        elif status:
            stmt = stmt.where(WebhookEvent.status == status)
        if event_type:
            stmt = stmt.where(WebhookEvent.event_type == event_type)
        rows = session.exec(stmt.order_by(
            WebhookEvent.created_at.desc()).limit(max(1, min(limit, 1000)))).all()
    return [
        {
            "id": row.id,
            "event_type": row.event_type,
            "event_label": WEBHOOK_EVENT_LABELS.get(row.event_type, row.event_type),
            "aggregate_type": row.aggregate_type,
            "aggregate_id": row.aggregate_id,
            "payload": json.loads(row.payload_json or "{}"),
            "status": "skipped" if (row.status == "delivered" and int(row.delivered_count or 0) == 0) else row.status,
            "attempts": row.attempts,
            "delivered_count": row.delivered_count,
            "last_error": row.last_error,
            "created_at": metadata_service._queue_iso(row.created_at),
            "delivered_at": metadata_service._queue_iso(row.delivered_at),
        }
        for row in rows
    ]


@router.delete("/api/webhook-events")
async def clear_webhook_events(scope: str = "done"):
    with get_session() as session:
        stmt = select(WebhookEvent)
        if scope != "all":
            stmt = stmt.where(WebhookEvent.status.in_(["delivered", "skipped", "failed"]))
        rows = session.exec(stmt).all()
        deleted = len(rows)
        for row in rows:
            session.delete(row)
        session.commit()
    return {"ok": True, "deleted": deleted}


@router.post("/api/webhook-events/{event_id}/dispatch")
async def dispatch_webhook_event(event_id: int):
    result = await dispatch_event(event_id)
    if not result.get("ok") and result.get("error") == "事件不存在":
        raise HTTPException(404, result["error"])
    return result


@router.post("/api/webhook-events/dispatch-pending")
async def dispatch_pending_webhook_events(limit: int = 20):
    results = await dispatch_pending(limit)
    return {"ok": all(value.get("ok") for value in results), "count": len(results), "results": results}


# ─────────── 通知渠道 ───────────
class ChannelIn(BaseModel):
    name: str = ""
    type: str
    config: Dict[str, Any] = PydanticField(default_factory=dict)
    events: list[str] | None = None
    enabled: bool = True


class ChannelUpdate(BaseModel):
    name: str | None = None
    config: Dict[str, Any] | None = None
    events: list[str] | None = None
    enabled: bool | None = None


class ChannelTestIn(BaseModel):
    title: str = ""
    text: str = ""


class ChannelDraftTestIn(BaseModel):
    type: str
    config: Dict[str, Any] = PydanticField(default_factory=dict)
    channel_id: int | None = None
    title: str = ""
    text: str = ""


def _channel_dict(c: NotificationChannel) -> dict:
    config = parse_config(c.config)
    return {
        "id": c.id,
        "name": c.name,
        "type": c.type,
        "enabled": c.enabled,
        "events": parse_events(c.events),
        "config": redact_config(c.type, config),
        "summary_tags": config_summary_tags(c.type, config),
        "last_status": c.last_status or "",
        "last_error": c.last_error or "",
        "last_sent_at": metadata_service._queue_iso(c.last_sent_at),
        "created_at": metadata_service._queue_iso(c.created_at),
        "updated_at": metadata_service._queue_iso(c.updated_at),
    }


def _delivery_log_dict(row: NotificationDeliveryLog) -> dict:
    return {
        "id": row.id,
        "channel_id": row.channel_id,
        "channel_name": row.channel_name,
        "channel_type": row.channel_type,
        "event_type": row.event_type,
        "event_label": EVENT_LABELS.get(row.event_type, row.event_type),
        "title": row.title,
        "body_preview": row.body_preview,
        "ok": row.ok,
        "detail": row.detail,
        "latency_ms": row.latency_ms,
        "created_at": metadata_service._queue_iso(row.created_at),
    }


@router.get("/api/notifications/meta")
async def notification_meta():
    return {
        "channel_types": list(CHANNEL_TYPES),
        "events": list(NOTIFICATION_EVENTS),
        "monitor_notify_schemas": export_monitor_notify_schemas(),
    }


@router.post("/api/notifications/test-draft")
async def test_draft_channel(body: ChannelDraftTestIn):
    ch_type = (body.type or "").strip().lower()
    if ch_type not in CHANNEL_TYPES:
        raise HTTPException(400, f"渠道类型须为 {CHANNEL_TYPES}")
    base_cfg: dict[str, Any] = {}
    if body.channel_id is not None:
        with get_session() as s:
            existing = s.get(NotificationChannel, body.channel_id)
            if not existing:
                raise HTTPException(404, "通知渠道不存在")
            if existing.type == ch_type:
                base_cfg = parse_config(existing.config)
    merged = merge_config(base_cfg, body.config or {})
    validated = validate_channel_config(ch_type, merged)
    title = (body.title or "").strip() or "CreatorHub · 测试通知"
    text = (body.text or "").strip() or "这是一条测试消息，收到说明渠道配置正常 ✓"
    started = time.perf_counter()
    ok, detail = await send_one(ch_type, validated, title, text, event_type="test", level="success")
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    return {
        "ok": ok,
        "detail": redact_detail(ch_type, validated, detail),
        "latency_ms": latency_ms,
    }


@router.get("/api/notifications/history")
async def list_notification_history(
    channel_id: int | None = None,
    status: str = "",
    event_type: str = "",
    limit: int = 80,
):
    cutoff = datetime.utcnow() - timedelta(hours=24)
    with get_session() as s:
        stmt = select(NotificationDeliveryLog)
        if channel_id is not None:
            stmt = stmt.where(NotificationDeliveryLog.channel_id == channel_id)
        if status == "ok":
            stmt = stmt.where(NotificationDeliveryLog.ok == True)  # noqa: E712
        elif status == "failed":
            stmt = stmt.where(NotificationDeliveryLog.ok == False)  # noqa: E712
        if event_type:
            stmt = stmt.where(NotificationDeliveryLog.event_type == event_type)
        rows = s.exec(
            stmt.order_by(NotificationDeliveryLog.id.desc())
            .limit(max(1, min(int(limit or 80), 300)))
        ).all()
        recent_24h = s.exec(
            select(NotificationDeliveryLog.ok).where(NotificationDeliveryLog.created_at >= cutoff)
        ).all()
    ok_24h = sum(1 for item in recent_24h if item)
    total_24h = len(recent_24h)
    return {
        "items": [_delivery_log_dict(r) for r in rows],
        "stats": {
            "total_24h": total_24h,
            "ok_24h": ok_24h,
            "failed_24h": total_24h - ok_24h,
        },
    }


@router.delete("/api/notifications/history")
async def clear_notification_history():
    with get_session() as s:
        rows = s.exec(select(NotificationDeliveryLog)).all()
        for row in rows:
            s.delete(row)
        s.commit()
    return {"ok": True}


@router.post("/api/notifications/history/{log_id}/resend")
async def resend_notification_log(log_id: int):
    with get_session() as s:
        row = s.get(NotificationDeliveryLog, log_id)
        if not row:
            raise HTTPException(404, "推送记录不存在")
        if row.channel_id is None:
            raise HTTPException(400, "该记录未关联可重发渠道")
        ch = s.get(NotificationChannel, row.channel_id)
        if not ch:
            raise HTTPException(404, "原通知渠道已删除，无法重发")
        ch_id = ch.id
        ch_name = ch.name or ch.type
        ch_type = ch.type
        cfg = parse_config(ch.config)
        event_type = row.event_type or "general"
        title = row.title or "CreatorHub 通知"
        body_text = row.body_preview or title
    level = (
        "error" if event_type in {"account_invalid", "publish_fail"}
        else "warn" if event_type == "work_health"
        else "success" if event_type in {"publish_ok", "test"}
        else "info"
    )
    started = time.perf_counter()
    ok, detail = await send_one(ch_type, cfg, title, body_text, event_type=event_type, level=level)
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    safe_detail = redact_detail(ch_type, cfg, detail)
    record_delivery(
        channel_id=ch_id,
        channel_name=ch_name,
        channel_type=ch_type,
        event_type=event_type,
        title=title,
        text=body_text,
        ok=ok,
        detail=safe_detail,
        latency_ms=latency_ms,
    )
    return {"ok": ok, "detail": safe_detail, "latency_ms": latency_ms}


@router.get("/api/notifications")
async def list_channels():
    with get_session() as s:
        rows = s.exec(select(NotificationChannel).order_by(NotificationChannel.id.desc())).all()
        return [_channel_dict(c) for c in rows]


@router.post("/api/notifications")
async def add_channel(body: ChannelIn):
    ch_type = (body.type or "").strip().lower()
    if ch_type not in CHANNEL_TYPES:
        raise HTTPException(400, f"渠道类型须为 {CHANNEL_TYPES}")
    merged = merge_config({}, body.config or {})
    validated = validate_channel_config(ch_type, merged)
    events = normalize_events(body.events)
    default_names = {"feishu": "飞书机器人", "dingtalk": "钉钉机器人", "wecom": "企业微信机器人", "bark": "Bark 推送", "telegram": "Telegram Bot"}
    with get_session() as s:
        c = NotificationChannel(
            name=(body.name or "").strip()[:60] or default_names.get(ch_type, ch_type),
            type=ch_type,
            config=json.dumps(validated, ensure_ascii=False),
            events=json.dumps(events, ensure_ascii=False),
            enabled=body.enabled,
            updated_at=datetime.utcnow(),
        )
        s.add(c); s.commit(); s.refresh(c)
        return _channel_dict(c)


@router.put("/api/notifications/{cid}")
async def update_channel(cid: int, body: ChannelUpdate):
    with get_session() as s:
        c = s.get(NotificationChannel, cid)
        if not c:
            raise HTTPException(404, "通知渠道不存在")
        if body.name is not None:
            c.name = body.name.strip()[:60] or c.type
        if body.config is not None:
            merged = merge_config(parse_config(c.config), body.config)
            validated = validate_channel_config(c.type, merged)
            c.config = json.dumps(validated, ensure_ascii=False)
        if body.events is not None:
            c.events = json.dumps(normalize_events(body.events), ensure_ascii=False)
        if body.enabled is not None:
            c.enabled = body.enabled
        c.updated_at = datetime.utcnow()
        s.add(c); s.commit(); s.refresh(c)
        return _channel_dict(c)


@router.delete("/api/notifications/{cid}")
async def del_channel(cid: int):
    with get_session() as s:
        c = s.get(NotificationChannel, cid)
        if c:
            s.delete(c); s.commit()
    return {"ok": True}


@router.post("/api/notifications/{cid}/test")
async def test_channel(cid: int, body: ChannelTestIn | None = Body(default=None)):
    with get_session() as s:
        c = s.get(NotificationChannel, cid)
        if not c:
            raise HTTPException(404, "通知渠道不存在")
        ch_id = c.id
        ch_name = c.name or c.type
        ch_type = c.type
        cfg = parse_config(c.config)
    title = ((body.title if body else "") or "").strip() or "CreatorHub · 测试通知"
    text = ((body.text if body else "") or "").strip() or "这是一条测试消息，收到说明渠道配置正常 ✓"
    started = time.perf_counter()
    ok, detail = await send_one(ch_type, cfg, title, text, event_type="test", level="success")
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    safe_detail = redact_detail(ch_type, cfg, detail)
    record_delivery(
        channel_id=ch_id,
        channel_name=ch_name,
        channel_type=ch_type,
        event_type="test",
        title=title,
        text=text,
        ok=ok,
        detail=safe_detail,
        latency_ms=latency_ms,
    )
    with get_session() as s:
        refreshed = s.get(NotificationChannel, cid)
        channel_data = _channel_dict(refreshed) if refreshed else None
    return {
        "ok": ok,
        "detail": safe_detail,
        "latency_ms": latency_ms,
        "channel": channel_data,
    }
