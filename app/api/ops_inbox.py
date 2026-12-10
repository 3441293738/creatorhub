"""L4 human-review inbox, guarded approval and read-only sync scheduling."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.models import AccountActionTask, AccountRiskState, CommentRecord, CommentTask, ContentAsset, DispatchJob, DouyinAccount, WpReplyGuard
from app.risk import OperationKind, RiskController
from app.services.l1_ingest import dlp_hit

router = APIRouter()


def _risk() -> RiskController:
    return app_runtime.engine.risk if app_runtime.engine else RiskController(app_runtime.cfg)


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _inbox_item(task, *, kind: str, account: DouyinAccount, risk_state: AccountRiskState | None, asset: ContentAsset | None, next_allowed_at) -> dict:
    is_comment = kind == "comment"
    return {
        "item_key": ("C" if is_comment else "D") + str(task.id),
        "kind": kind,
        "id": task.id,
        "account_id": account.id,
        "region": account.region,
        "platform": account.platform,
        "asset_id": asset.id if asset else None,
        "asset_title": asset.title if asset else "",
        "inbound_text": (task.target_text if is_comment else task.ai_context_summary) or task.work_desc if is_comment else task.ai_context_summary,
        "draft_reply": task.content,
        "task_kind": task.task_kind if is_comment else task.action,
        "risk_level": int(getattr(risk_state, "risk_level", 0) or 0),
        "risk_state": "cooldown" if getattr(risk_state, "cooldown_until", None) else "normal",
        "next_allowed_at": _iso(next_allowed_at),
        "status": task.status,
    }


@router.get("/api/l4/ops/inbox")
def list_inbox(region: str = "all", kind: str = "all", status: str = "draft", limit: int = 50):
    with get_session() as session:
        comments = session.exec(select(CommentTask).where(CommentTask.status == status).order_by(CommentTask.id.desc()).limit(limit)).all()
        actions = session.exec(select(AccountActionTask).where(AccountActionTask.status == status).order_by(AccountActionTask.id.desc()).limit(limit)).all()
        items = []
        for task in comments:
            if kind == "dm":
                continue
            account = session.get(DouyinAccount, task.account_id)
            if account is None or (region != "all" and account.region != region):
                continue
            state = session.get(AccountRiskState, account.id)
            asset = session.get(ContentAsset, task.asset_id) if task.asset_id else None
            items.append(_inbox_item(task, kind="comment", account=account, risk_state=state, asset=asset, next_allowed_at=task.next_allowed_at or task.scheduled_at))
        for task in actions:
            if kind == "comment":
                continue
            account = session.get(DouyinAccount, task.account_id)
            if account is None or (region != "all" and account.region != region):
                continue
            state = session.get(AccountRiskState, account.id)
            job = session.get(DispatchJob, task.dispatch_job_id) if task.dispatch_job_id else None
            asset = session.get(ContentAsset, job.asset_id) if job else None
            items.append(_inbox_item(task, kind="dm", account=account, risk_state=state, asset=asset, next_allowed_at=task.next_allowed_at or task.scheduled_at))
        items.sort(key=lambda item: item["id"], reverse=True)
        return {"items": items[:max(1, min(100, limit))], "counts": {"comment": sum(1 for item in items if item["kind"] == "comment"), "dm": sum(1 for item in items if item["kind"] == "dm"), "total": len(items)}}


class ApproveIn(BaseModel):
    edited_text: str = ""


class RejectIn(BaseModel):
    reason: str = "rejected by reviewer"


@router.post("/api/l4/ops/inbox/{kind}/{task_id}/approve")
def approve_inbox_item(kind: str, task_id: int, body: ApproveIn | None = None):
    if kind not in {"comment", "dm"}:
        raise HTTPException(422, "kind must be comment or dm")
    with get_session() as session:
        task = session.get(CommentTask if kind == "comment" else AccountActionTask, int(task_id))
        if task is None:
            raise HTTPException(404, "review item not found")
        if task.status != "draft":
            raise HTTPException(409, "only draft items can be approved")
        edited = str((body.edited_text if body else "") or "").strip()
        if dlp_hit(edited or task.content):
            raise HTTPException(422, {"code": "DLP_BLOCKED"})
        post_id = (task.aweme_id if kind == "comment" else task.target_uid) or task.conv_id or str(task.id)
        user_id = (task.target_nick if kind == "comment" else task.target_uid) or ("first_comment" if kind == "comment" and task.task_kind == "first_comment" else "reviewed_user")
        guard = session.get(WpReplyGuard, (task.account_id, task.platform, post_id, user_id))
        if guard and guard.reply_count >= 1:
            raise HTTPException(409, "该账号在此作品下已回复过同一用户，已防重拦截")
        decision = _risk().preflight(task.account_id, OperationKind.COMMENT if kind == "comment" else OperationKind.DM)
        if not decision.allowed:
            if edited:
                task.content = edited
            task.next_allowed_at = decision.next_allowed_at
            task.scheduled_at = decision.next_allowed_at
            session.add(task)
            session.commit()
            return {"ok": False, "status": "draft", "next_allowed_at": _iso(decision.next_allowed_at), "reason": decision.reason, "dlp_passed": True}
        if guard is None:
            guard = WpReplyGuard(account_id=task.account_id, platform=task.platform, post_id=post_id, user_id=user_id, reply_count=0)
        guard.reply_count = int(guard.reply_count or 0) + 1
        guard.updated_at = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        if edited:
            task.content = edited
        task.status = "pending"
        task.next_allowed_at = decision.next_allowed_at
        task.scheduled_at = decision.next_allowed_at or datetime.utcnow()
        if kind == "dm":
            task.reviewed_by = "local-operator"
            task.reviewed_at = datetime.utcnow()
        session.add(task)
        session.add(guard)
        session.commit()
        return {"ok": True, "status": "pending", "next_allowed_at": _iso(task.next_allowed_at), "dlp_passed": True}


@router.post("/api/l4/ops/inbox/{kind}/{task_id}/reject")
def reject_inbox_item(kind: str, task_id: int, body: RejectIn | None = None):
    if kind not in {"comment", "dm"}:
        raise HTTPException(422, "kind must be comment or dm")
    with get_session() as session:
        task = session.get(CommentTask if kind == "comment" else AccountActionTask, int(task_id))
        if task is None:
            raise HTTPException(404, "review item not found")
        task.status = "canceled"
        task.error = body.reason if body else "rejected by reviewer"
        session.add(task)
        session.commit()
        return {"ok": True, "status": "canceled"}


def sync_mentions_to_comment_records(session, mentions: list[dict], account_id: int) -> int:
    account = session.get(DouyinAccount, int(account_id))
    if account is None or account.platform != "twitter":
        return 0
    added = 0
    for mention in mentions:
        mention_id = str(mention.get("id") or "").strip()
        if not mention_id:
            continue
        existing = session.exec(select(CommentRecord).where(CommentRecord.platform == "twitter", CommentRecord.comment_id == mention_id)).first()
        if existing is not None:
            continue
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(mention.get("text") or ""))[:4000]
        author_id = str(mention.get("author_id") or mention.get("user_id") or "unknown")
        session.add(CommentRecord(
            platform="twitter", watch_id=0, target_id=account.id,
            aweme_id=str(mention.get("conversation_id") or mention_id), comment_id=mention_id,
            text=text, user_nickname=author_id, user_sec_uid=author_id,
            create_time=int(time.time()),
        ))
        added += 1
    return added


class SyncNowIn(BaseModel):
    region: str = "all"
    account_ids: list[int] = Field(default_factory=list)
    mentions: dict[str, list[dict]] = Field(default_factory=dict)


@router.post("/api/l4/ops/sync-now")
def sync_now(body: SyncNowIn | None = None):
    payload = body or SyncNowIn()
    with get_session() as session:
        query = select(DouyinAccount)
        if payload.region != "all":
            query = query.where(DouyinAccount.region == payload.region)
        if payload.account_ids:
            query = query.where(DouyinAccount.id.in_(payload.account_ids))
        accounts = session.exec(query.order_by(DouyinAccount.dispatch_priority, DouyinAccount.id)).all()
        mention_records = 0
        for account in accounts:
            slot = "x-en" if account.oauth_slot == "x-en" else "default"
            mention_records += sync_mentions_to_comment_records(session, payload.mentions.get(slot, []), account.id)
        session.commit()
        return {"ok": True, "queued_accounts": [account.id for account in accounts], "mention_records": mention_records}
