"""全站统一任务队列聚合检索、异常结果人工核对、批量停止、删除与一键清理接口。"""
from __future__ import annotations

from datetime import datetime
from typing import Any
import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import case, func, or_, update
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.models import (
    AccountActionTask,
    CommentTask,
    ContentRecord,
    DouyinAccount,
    KeywordCollectionComment,
    KeywordCollectionContent,
    KeywordCollectionJob,
    MonitorTarget,
    PublishTask,
    RiskAdminAudit,
)
from app.operations import record_account_operation
from app.progress_hub import progress_hub
from app.risk import RiskCategory, classify_platform_error
from app.services import metadata as metadata_service
from app.services.task_liveness import is_task_live
from app.services.task_rules import collection_requires_account, login_attention

router = APIRouter()


# ─────────── 统一任务队列 ───────────
_QUEUE_TYPES = {
    "collections", "publishes", "comments", "actions",
    "monitor_downloads", "collection_downloads",
}


_QUEUE_STATES = {"active", "pending", "running", "blocked", "failed", "completed", "all"}


_QUEUE_RUNNING = {"running", "publishing", "doing", "downloading"}


_QUEUE_COMPLETED = {"done", "canceled", "skipped"}


def _queue_state(status: str, *, blocked_reason: str = "",
                 next_allowed_at: datetime | None = None) -> str:
    status = str(status or "").lower()
    if status in metadata_service._QUEUE_FAILED:
        return "failed"
    if status in _QUEUE_COMPLETED:
        return "completed"
    if blocked_reason or (next_allowed_at and next_allowed_at > datetime.utcnow()):
        return "blocked"
    if status in _QUEUE_RUNNING:
        return "running"
    return "pending"


def _failure_help(item: dict, account: DouyinAccount | None) -> dict:
    """One suggested next step. Never replay a write or override a live restriction."""
    queue = item["queue_type"]
    if item["status"] == "uncertain":
        return {"reason": "平台结果未确认，先查原记录，避免重复执行。"}
    if item["orphan_target"]:
        return {"reason": "原监控或采集任务已删除，无法直接重试。"}
    if queue == "collections" and item["source_type"] != "keyword":
        return {"reason": "历史采集方式已下线，仍可查看已有结果。"}
    signal = item["blocked_signal"]
    raw = item["blocked_reason"] or item["error"]
    category, _ = classify_platform_error(raw)
    if signal in {"verification_required", "checkpoint_required", "challenge_required"} or category == RiskCategory.RISK:
        return {"reason": "平台要求验证或限制操作，请先检查账号状态。", "action": "risk"}
    if item["next_allowed_at"] and item["next_allowed_at"] > metadata_service._queue_iso(datetime.utcnow()):
        return {"reason": "仍在等待允许执行的时间，请稍后处理。"}

    collection = queue == "collections"
    publish = queue == "publishes"
    download = queue in {"collection_downloads", "monitor_downloads"}
    # 视频号关键词采集使用本机微信，与历史绑定的网页账号无关。
    local_collection = collection and not collection_requires_account(item["platform"])
    if local_collection:
        account = None
    action = ""
    if item["state"] == "failed":
        action = "resume" if collection else "edit" if publish else "download" if download else ""
    if not local_collection and item["account_id"] and (not account or account.platform != item["platform"]):
        if download:
            source = "采集任务" if queue == "collection_downloads" else "主页监控"
            return {"reason": f"原账号已删除或平台不匹配，请检查{source}的账号绑定。"}
        return {"reason": "原账号已删除或平台不匹配，请更换绑定账号。", "action": action}
    if account:
        role = (account.account_role or "hybrid").lower()
        if (collection and role == "publish") or (publish and role == "crawler"):
            return {"reason": "账号角色与任务不符，请更换账号。", "action": action}
        purpose = "read" if collection or queue == "collection_downloads" else "publish" if publish else "monitor" if download else "other"
        issue = login_attention(account, purpose=purpose)
        if issue:
            return {"reason": issue["label"] + "，请先补登再处理任务。", "action": "login", "login": issue,
                    "can_change": action in {"edit", "resume"}}
    if item["state"] == "blocked":
        return {"reason": "任务暂未执行，请检查限制原因。", "action": "risk" if signal else ""}
    if category == RiskCategory.NETWORK:
        reason = "连接失败，请检查网络后重试。"
    elif category == RiskCategory.AUTH or signal in {"auth_invalid", "auth_expired"}:
        reason = "上次执行时登录异常，请核对账号后再试。"
    elif item["status"] == "partial":
        reason = "部分关键词未完成，续跑会保留已有结果。"
    elif any(word in raw for word in ("文件不存在", "素材不存在", "路径不存在", "No such file")):
        reason = "本地文件缺失，请重新选择素材。" if publish else "请检查本地文件和下载目录。"
    else:
        reason = "" if raw else "未返回具体原因，请查看原任务。"
    return {"reason": reason, "action": action}


def _queue_keywords(value: str) -> str:
    try:
        values = json.loads(value or "[]")
    except (TypeError, ValueError):
        values = []
    if isinstance(values, list):
        text = "、".join(str(item).strip() for item in values if str(item).strip())
        if text:
            return text
    return str(value or "").strip() or "未命名关键词任务"


def _clear_block_fields(row: Any) -> None:
    for name, value in (
        ("blocked_reason", ""),
        ("blocked_signal", ""),
        ("blocked_operation", ""),
        ("blocked_at", None),
        ("next_allowed_at", None),
    ):
        if hasattr(row, name):
            setattr(row, name, value)


def _is_task_live(queue_type: str, row: Any) -> bool:
    return is_task_live(app_runtime.engine, queue_type, row)


def _item_capabilities(
    queue_type: str,
    status: str,
    *,
    is_live: bool,
    orphan_target: bool = False,
) -> tuple[bool, bool, bool]:
    """返回 (stuck, can_stop, can_delete) 能力标记，驱动前端勾选框与操作按钮。"""
    st = str(status or "").lower()
    if queue_type in {"monitor_downloads", "collection_downloads"}:
        stuck = st in {"pending", "downloading"} and (not is_live or orphan_target)
        can_stop = st in {"pending", "downloading", "failed"}
        can_delete = True
        return stuck, can_stop, can_delete
    if queue_type == "collections":
        stuck = st == "running" and not is_live
        can_stop = st in {"pending", "running", "failed", "partial"}
        can_delete = (st != "running") or (not is_live)
        return stuck, can_stop, can_delete
    if queue_type in {"publishes", "comments"}:
        transient = "publishing" if queue_type == "publishes" else "doing"
        stuck = st == transient and not is_live
        can_stop = st in {"draft", "pending", "failed"} or stuck
        can_delete = st in {"draft", "pending", "failed", "canceled", "done"}
        return stuck, can_stop, can_delete
    if queue_type == "actions":
        stuck = st == "doing" and not is_live
        can_stop = st in {"draft", "pending", "failed"} or stuck
        can_delete = st in {"draft", "pending", "failed", "canceled"}
        return stuck, can_stop, can_delete
    return False, False, False


@router.get("/api/task-queue/summary")
async def task_queue_summary(platform: str | None = None):
    """轻量 SQL 聚合接口：供侧边栏角标与概览卡片读取，避免全表加载到内存。"""
    platform = str(platform or "").strip().lower()
    if platform == "all":
        platform = ""
    now_utc = datetime.utcnow()
    summary = {name: 0 for name in (
        "total", "active", "pending", "running", "blocked", "failed", "completed")}
    failed_set = tuple(metadata_service._QUEUE_FAILED)
    completed_set = tuple(_QUEUE_COMPLETED)
    running_set = tuple(_QUEUE_RUNNING)

    model_specs = (
        (KeywordCollectionJob, KeywordCollectionJob.status, True),
        (PublishTask, PublishTask.status, True),
        (CommentTask, CommentTask.status, True),
        (AccountActionTask, AccountActionTask.status, True),
        (ContentRecord, ContentRecord.download_status, False),
        (KeywordCollectionContent, KeywordCollectionContent.download_status, False),
    )
    with get_session() as session:
        for model, status_col, has_block in model_specs:
            if has_block:
                blocked_cond = or_(
                    model.blocked_reason != "",
                    model.next_allowed_at > now_utc,
                )
                state_expr = case(
                    (status_col.in_(failed_set), "failed"),
                    (status_col.in_(completed_set), "completed"),
                    (blocked_cond, "blocked"),
                    (status_col.in_(running_set), "running"),
                    else_="pending",
                )
            else:
                state_expr = case(
                    (status_col.in_(failed_set), "failed"),
                    (status_col.in_(completed_set), "completed"),
                    (status_col.in_(running_set), "running"),
                    else_="pending",
                )
            stmt = select(state_expr, func.count()).where(
                status_col.notin_(completed_set)
            ).group_by(state_expr)
            if hasattr(model, "archived"):
                stmt = stmt.where(model.archived == False)  # noqa: E712
            if platform:
                stmt = stmt.where(model.platform == platform)
            for st_name, cnt in session.exec(stmt).all():
                c = int(cnt or 0)
                if st_name in summary:
                    summary[st_name] += c
                    summary["total"] += c
                    if st_name in {"pending", "running", "blocked"}:
                        summary["active"] += c
    return {
        "summary": summary,
        "generated_at": metadata_service._queue_iso(now_utc),
    }


@router.get("/api/task-queue")
async def list_task_queue(platform: str | None = None, queue_type: str = "",
                          state: str = "active", q: str = "", page: int = 1,
                          page_size: int = 20):
    """Return persistent jobs from every worker queue in one normalized view."""
    platform = str(platform or "").strip().lower()
    if platform == "all":
        platform = ""
    queue_type = str(queue_type or "").strip().lower()
    state = str(state or "active").strip().lower()
    if queue_type and queue_type not in _QUEUE_TYPES:
        raise HTTPException(400, "未知队列类型")
    if state not in _QUEUE_STATES:
        raise HTTPException(400, "未知队列状态")
    q_text = str(q or "").strip()[:200]
    q_folded = q_text.casefold()
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 100))
    include_completed = state in {"completed", "all"}

    with get_session() as session:
        accounts = {row.id: row for row in session.exec(select(DouyinAccount)).all()}
        targets = {row.id: row for row in session.exec(select(MonitorTarget)).all()}
        jobs = {row.id: row for row in session.exec(select(KeywordCollectionJob)).all()}
        items: list[dict[str, Any]] = []

        def account_name(account_id: int | None) -> str:
            account = accounts.get(account_id)
            return (account.nickname or account.douyin_id or account.sec_uid) if account else ""

        def add(*, queue: str, queue_label: str, row_id: int | None,
                row_platform: str, account_id: int | None, title: str, detail: str,
                status: str, created_at: datetime | None,
                source_tab: str, source_type: str = "", scheduled_at: datetime | None = None,
                schedule_is_utc: bool = True,
                blocked_reason: str = "", blocked_signal: str = "",
                next_allowed_at: datetime | None = None, error: str = "",
                progress: dict[str, Any] | None = None,
                is_live: bool = False, orphan_target: bool = False, parent_id: int | None = None) -> None:
            queue_state = _queue_state(
                status, blocked_reason=blocked_reason,
                next_allowed_at=next_allowed_at)
            stuck, can_stop, can_delete = _item_capabilities(
                queue, status, is_live=is_live, orphan_target=orphan_target,
            )
            items.append({
                "key": f"{queue}:{row_id}",
                "queue_type": queue,
                "queue_label": queue_label,
                "id": row_id,
                "platform": row_platform,
                "account_id": account_id,
                "account_name": account_name(account_id),
                "title": str(title or "未命名任务")[:500],
                "detail": str(detail or "")[:1000],
                "status": str(status or "pending"),
                "state": queue_state,
                "scheduled_at": (metadata_service._queue_iso(scheduled_at) if schedule_is_utc
                                 else scheduled_at.isoformat() if scheduled_at else None),
                "schedule_needs_confirmation": bool(scheduled_at and not schedule_is_utc),
                "created_at": metadata_service._queue_iso(created_at),
                "next_allowed_at": metadata_service._queue_iso(next_allowed_at),
                "blocked_reason": str(blocked_reason or "")[:1000],
                "blocked_signal": str(blocked_signal or "")[:120],
                "error": str(error or "")[:1000],
                "source_tab": source_tab,
                "source_type": source_type,
                "progress": progress,
                "stuck": stuck,
                "can_stop": can_stop,
                "can_delete": can_delete,
                "orphan_target": orphan_target,
                "parent_id": parent_id,
            })

        task_specs = (
            (KeywordCollectionJob,
             ["pending", "running", "failed", "partial"], ["done", "canceled"]),
            (PublishTask,
             ["draft", "pending", "publishing", "failed", "uncertain"], ["done", "canceled"]),
            (CommentTask,
             ["draft", "pending", "doing", "failed", "uncertain"], ["done", "canceled"]),
            (AccountActionTask,
             ["draft", "pending", "doing", "failed", "uncertain"], ["done", "canceled"]),
            (ContentRecord,
             ["pending", "downloading", "failed"], ["done"]),
            (KeywordCollectionContent,
             ["pending", "downloading", "failed"], ["done", "skipped"]),
        )
        loaded: dict[type, list[Any]] = {}
        for model, current_statuses, finished_statuses in task_specs:
            status_column = (model.download_status
                             if model in {ContentRecord, KeywordCollectionContent}
                             else model.status)
            active_statuses = [value for value in current_statuses
                               if value not in metadata_service._QUEUE_FAILED]
            failed_statuses = [value for value in current_statuses
                               if value in metadata_service._QUEUE_FAILED]
            active_q = select(model).where(status_column.in_(active_statuses))
            if hasattr(model, "archived"):
                active_q = active_q.where(model.archived == False)  # noqa: E712
            rows = list(session.exec(
                active_q.order_by(model.created_at.desc())).all())
            # 活动任务必须完整展示；历史失败/完成记录只取每类最近 1000 条，
            # 避免长期运行后“已完成”筛选一次性加载全部媒体记录。
            if failed_statuses:
                failed_q = select(model).where(status_column.in_(failed_statuses))
                if hasattr(model, "archived"):
                    failed_q = failed_q.where(model.archived == False)  # noqa: E712
                rows.extend(session.exec(
                    failed_q.order_by(model.created_at.desc()).limit(1000)).all())
            if include_completed:
                done_q = select(model).where(status_column.in_(finished_statuses))
                if hasattr(model, "archived"):
                    done_q = done_q.where(model.archived == False)  # noqa: E712
                rows.extend(session.exec(
                    done_q.order_by(model.created_at.desc()).limit(1000)).all())
            loaded[model] = rows

        for row in loaded[KeywordCollectionJob]:
            collection_title = (_queue_keywords(row.keywords)
                                if row.source_type == "keyword"
                                else row.source_name or row.source_type or "采集任务")
            live_col = progress_hub.get(f"collection:{row.id}")
            if live_col is not None:
                col_progress = {
                    "percent": live_col.get("percent"),
                    "determinate": bool(live_col.get("determinate")),
                    "phase_label": live_col.get("phase_label") or row.current_step or "",
                    "speed_bps": live_col.get("speed_bps"),
                    "eta_seconds": live_col.get("eta_seconds"),
                }
            else:
                kw_total = max(1, len(json.loads(row.keywords or "[]")) if row.source_type == "keyword" else 1)
                kw_done = min(kw_total, max(0, int(row.processed_keyword_count or 0)))
                it_total = max(0, int(row.current_item_total or 0))
                it_idx = min(it_total, max(0, int(row.current_item_index or 0)))
                frac = (it_idx / it_total) if (it_total and kw_done < kw_total) else 0.0
                pct = 100.0 if row.status == "done" else round(min(100.0, (kw_done + frac) * 100.0 / kw_total), 1)
                col_progress = {
                    "percent": pct if (row.status == "done" or it_total > 0 or kw_done > 0) else None,
                    "determinate": bool(row.status == "done" or it_total > 0 or kw_done > 0),
                    "phase_label": row.current_step or "等待执行",
                    "speed_bps": None,
                    "eta_seconds": None,
                }
            add(
                queue="collections", queue_label="关键词采集", row_id=row.id,
                row_platform=row.platform, account_id=row.account_id,
                title=collection_title,
                detail=(f"{col_progress['phase_label'] or '等待执行'} · 已采集 {row.content_count} 个作品 / "
                        f"{row.comment_count} 条评论"),
                status=row.status, created_at=row.created_at,
                scheduled_at=row.started_at, source_tab="collections", source_type=row.source_type,
                blocked_reason=row.blocked_reason, blocked_signal=row.blocked_signal,
                next_allowed_at=row.next_allowed_at, error=row.error,
                progress=col_progress,
                is_live=_is_task_live("collections", row))

        for row in loaded[PublishTask]:
            live_pub = progress_hub.get(f"publish:{row.id}")
            live_stage = (
                (live_pub.get("phase_label") if live_pub else "")
                or (app_runtime.engine.get_publish_stage(row.id)
                    if (app_runtime.engine and hasattr(app_runtime.engine, "get_publish_stage")) else "")
            )
            pub_progress = None
            if live_pub is not None:
                pub_progress = {
                    "percent": live_pub.get("percent"),
                    "determinate": bool(live_pub.get("determinate")),
                    "phase_label": live_stage or "发布中",
                    "steps": live_pub.get("steps") or [],
                }
            elif row.status == "publishing" or live_stage:
                pub_progress = {
                    "percent": None,
                    "determinate": False,
                    "phase_label": live_stage or "发布中",
                    "steps": [],
                }
            pub_action = str(getattr(row, "publish_action", "publish") or "publish").strip().lower()
            action_tag = "平台草稿" if pub_action == "draft" else ""
            cover_tag = "含自定义封面" if str(getattr(row, "cover_path", "") or "").strip() else ""
            meta_prefix = " · ".join(x for x in (action_tag, cover_tag) if x)
            base_detail = live_stage or (row.desc if row.title else (row.topics or row.media_type))
            full_detail = f"{meta_prefix} · {base_detail}" if (meta_prefix and base_detail) else (meta_prefix or base_detail)
            add(
                queue="publishes", queue_label="内容草稿" if pub_action == "draft" else "内容发布", row_id=row.id,
                row_platform=row.platform, account_id=row.account_id,
                title=row.title or row.desc or f"{row.media_type} 发布任务",
                detail=full_detail,
                status=row.status, created_at=row.created_at,
                scheduled_at=row.scheduled_at, source_tab="publish",
                schedule_is_utc=row.scheduled_at_is_utc,
                blocked_reason=row.blocked_reason, blocked_signal=row.blocked_signal,
                next_allowed_at=row.next_allowed_at, error=row.error,
                progress=pub_progress,
                is_live=_is_task_live("publishes", row))

        for row in loaded[CommentTask]:
            target = f"回复 {row.target_nick}" if row.target_nick else f"作品 {row.aweme_id}"
            add(
                queue="comments", queue_label="自动评论", row_id=row.id,
                row_platform=row.platform, account_id=row.account_id,
                title=row.content or "待发送评论", detail=target,
                status=row.status, created_at=row.created_at,
                scheduled_at=row.scheduled_at, source_tab="autocomment",
                blocked_reason=row.blocked_reason, blocked_signal=row.blocked_signal,
                next_allowed_at=row.next_allowed_at, error=row.error,
                is_live=_is_task_live("comments", row))

        action_labels = {"follow": "关注", "unfollow": "取关", "send_dm": "发送私信"}
        for row in loaded[AccountActionTask]:
            action_label = action_labels.get(row.action, row.action or "账号动作")
            target = row.target_nick or row.target_uid or row.target_sec_uid or "目标账号"
            add(
                queue="actions", queue_label="账号动作", row_id=row.id,
                row_platform=row.platform, account_id=row.account_id,
                title=f"{action_label} · {target}", detail=row.content,
                status=row.status, created_at=row.created_at,
                scheduled_at=row.scheduled_at, source_tab="hub",
                blocked_reason=row.blocked_reason, blocked_signal=row.blocked_signal,
                next_allowed_at=row.next_allowed_at, error=row.error,
                is_live=_is_task_live("actions", row))

        for row in loaded[ContentRecord]:
            target = targets.get(row.target_id)
            account_id = target.account_id if target else None
            target_name = ((target.alias or target.nickname or target.keyword)
                           if target else "监控目标已删除")
            live_dl = progress_hub.get(f"download:content:{row.id}")
            dl_progress = None
            if live_dl is not None:
                dl_progress = {
                    "percent": live_dl.get("percent"),
                    "determinate": bool(live_dl.get("determinate")),
                    "phase_label": live_dl.get("phase_label") or "下载中",
                    "speed_bps": live_dl.get("speed_bps"),
                    "eta_seconds": live_dl.get("eta_seconds"),
                    "current": live_dl.get("current"),
                    "total": live_dl.get("total"),
                    "unit": live_dl.get("unit"),
                }
            add(
                queue="monitor_downloads", queue_label="监控下载", row_id=row.id,
                row_platform=row.platform, account_id=account_id,
                title=row.desc or f"作品 {row.aweme_id}", detail=target_name,
                status=row.download_status, created_at=row.created_at,
                source_tab="monitors", error=row.error, parent_id=row.target_id,
                progress=dl_progress,
                is_live=_is_task_live("monitor_downloads", row),
                orphan_target=target is None)

        for row in loaded[KeywordCollectionContent]:
            job = jobs.get(row.job_id)
            live_cdl = progress_hub.get(f"download:collection:{row.id}")
            cdl_progress = None
            if live_cdl is not None:
                cdl_progress = {
                    "percent": live_cdl.get("percent"),
                    "determinate": bool(live_cdl.get("determinate")),
                    "phase_label": live_cdl.get("phase_label") or "下载中",
                    "speed_bps": live_cdl.get("speed_bps"),
                    "eta_seconds": live_cdl.get("eta_seconds"),
                    "current": live_cdl.get("current"),
                    "total": live_cdl.get("total"),
                    "unit": live_cdl.get("unit"),
                }
            add(
                queue="collection_downloads", queue_label="采集下载", row_id=row.id,
                row_platform=row.platform,
                account_id=job.account_id if job else None,
                title=row.desc or f"作品 {row.aweme_id}",
                detail=(f"关键词：{row.keyword}" if row.keyword else "关键词采集媒体")
                if job is not None else "采集任务已删除",
                status=row.download_status, created_at=row.created_at,
                source_tab="collections", error=row.error, parent_id=row.job_id,
                progress=cdl_progress,
                is_live=_is_task_live("collection_downloads", row),
                orphan_target=job is None)

    if platform:
        items = [item for item in items if item["platform"] == platform]
    if queue_type:
        items = [item for item in items if item["queue_type"] == queue_type]
    if q_folded:
        def matches(item: dict[str, Any]) -> bool:
            haystack = " ".join(str(item.get(key) or "") for key in (
                "queue_label", "title", "detail", "account_name", "status",
                "blocked_reason", "blocked_signal", "error", "platform"))
            return q_folded in haystack.casefold()
        items = [item for item in items if matches(item)]

    summary = {name: 0 for name in (
        "total", "active", "pending", "running", "blocked", "failed", "completed", "stuck")}
    summary["total"] = len(items)
    for item in items:
        item_state = item["state"]
        summary[item_state] += 1
        if item_state in {"pending", "running", "blocked"}:
            summary["active"] += 1
        if item.get("stuck"):
            summary["stuck"] += 1

    if state == "active":
        filtered = [item for item in items if item["state"] in {"pending", "running", "blocked"}]
    elif state == "all":
        filtered = items
    else:
        filtered = [item for item in items if item["state"] == state]

    state_rank = {"running": 0, "blocked": 1, "pending": 2, "failed": 3, "completed": 4}

    def sort_key(item: dict[str, Any]) -> tuple[int, float]:
        timestamp = item.get("scheduled_at") or item.get("created_at") or ""
        try:
            epoch = datetime.fromisoformat(timestamp.rstrip("Z")).timestamp()
        except (TypeError, ValueError):
            epoch = 0.0
        rank = state_rank.get(item["state"], 9)
        if item["state"] in {"failed", "completed"}:
            epoch = -epoch
        return rank, epoch

    filtered.sort(key=sort_key)
    total = len(filtered)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    visible = filtered[start:start + page_size]
    for item in visible:
        if item["state"] in {"failed", "blocked"}:
            item["help"] = _failure_help(item, accounts.get(item["account_id"]))
    return {
        "items": visible,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "summary": summary,
        "history_limit_per_queue": 1000,
        "generated_at": metadata_service._queue_iso(datetime.utcnow()),
    }


class TaskResolutionIn(BaseModel):
    outcome: str
    note: str = PydanticField(min_length=1, max_length=500)


@router.post("/api/task-queue/{queue_type}/{task_id}/resolve")
async def resolve_task_result(queue_type: str, task_id: int,
                              body: TaskResolutionIn, request: Request):
    """Record a human platform-result check; never execute or retry a write."""
    actor = metadata_service._require_risk_admin(request)
    model = {"publishes": PublishTask, "comments": CommentTask,
             "actions": AccountActionTask}.get(queue_type)
    if model is None or body.outcome not in {"done", "canceled"}:
        raise HTTPException(422, "仅支持将写操作核对为已完成或取消，不会自动重试")
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "请填写平台核对说明")
    with get_session() as session:
        row = session.get(model, task_id)
        if row is None:
            raise HTTPException(404, "任务不存在")
        if row.status != "uncertain":
            raise HTTPException(409, "只有结果待确认的任务可以人工核对")
        account_id, previous_error = row.account_id, row.error
        result = session.exec(update(model).where(
            model.id == task_id, model.status == "uncertain").values(
                status=body.outcome, scheduled_at=None,
                done_at=datetime.utcnow() if body.outcome == "done" else None,
                error="已人工核对：" + note,
                blocked_reason="", blocked_signal="", blocked_operation="",
                blocked_at=None, next_allowed_at=None))
        if result.rowcount != 1:
            raise HTTPException(409, "任务状态已变化，请刷新后再核对")
        session.add(RiskAdminAudit(
            action="task_result_resolved", account_id=account_id, actor=actor,
            detail=json.dumps({"queue_type": queue_type, "task_id": task_id,
                               "outcome": body.outcome, "note": note,
                               "previous_error": previous_error[:1000]}, ensure_ascii=False)))
        session.commit()
    if queue_type == "publishes":
        progress_hub.update_if_exists(
            f"publish:{task_id}",
            status="completed" if body.outcome == "done" else "canceled",
            phase="done" if body.outcome == "done" else "canceled",
            phase_label=(
                "已人工核对：平台已生效" if body.outcome == "done"
                else "已人工核对：取消后续处理"
            ),
            error="",
            action_required=None,
            next_allowed_at=None,
            cancelable=False,
            immediate=True,
        )
    return {"ok": True, "status": body.outcome}


class BatchStopItem(BaseModel):
    queue_type: str
    id: int


class BatchStopIn(BaseModel):
    items: list[BatchStopItem] = PydanticField(default_factory=list)
    account_ids: list[int] = PydanticField(default_factory=list)
    platform: str = ""


class BatchDeleteIn(BaseModel):
    items: list[BatchStopItem] = PydanticField(default_factory=list, max_length=1000)
    delete_download_records: bool = True


class TaskQueueClearIn(BaseModel):
    platform: str = ""
    queue_type: str = ""
    scope: str = "stuck"  # stuck | active_downloads | failed_canceled | all
    delete_download_records: bool = False


async def _cancel_live_download_item(queue_type: str, task_id: int) -> None:
    engine = app_runtime.engine
    if queue_type == "monitor_downloads":
        if engine is not None and hasattr(engine, "cancel_content_download"):
            await engine.cancel_content_download(task_id, clear_error=False)
        else:
            progress_hub.unregister_cancel(f"download:content:{task_id}")
            progress_hub.remove(f"download:content:{task_id}")
    elif queue_type == "collection_downloads":
        kc = getattr(engine, "keyword_collector", None) if engine is not None else None
        if kc is not None and hasattr(kc, "cancel_collection_download"):
            await kc.cancel_collection_download(task_id, clear_error=False)
        else:
            progress_hub.unregister_cancel(f"download:collection:{task_id}")
            progress_hub.remove(f"download:collection:{task_id}")


def _settle_collection_job_contents(session, job_id: int) -> list[int]:
    settled: list[int] = []
    for crow in session.exec(
        select(KeywordCollectionContent)
        .where(KeywordCollectionContent.job_id == job_id)
        .where(KeywordCollectionContent.download_status.in_(("pending", "downloading")))
    ).all():
        crow.download_status = "skipped"
        session.add(crow)
        if crow.id is not None:
            settled.append(crow.id)
    return settled


def _refresh_collection_job_counts(session, job_ids: set[int]) -> None:
    for job_id in job_ids:
        job = session.get(KeywordCollectionJob, job_id)
        if job is None:
            continue
        job.content_count = int(
            session.exec(
                select(func.count(KeywordCollectionContent.id))
                .where(KeywordCollectionContent.job_id == job_id)
            ).one()
            or 0
        )
        job.comment_count = int(
            session.exec(
                select(func.count(KeywordCollectionComment.id))
                .where(KeywordCollectionComment.job_id == job_id)
            ).one()
            or 0
        )
        session.add(job)


@router.post("/api/task-queue/batch-stop")
async def batch_stop_tasks(body: BatchStopIn):
    specs = {
        "collections": KeywordCollectionJob,
        "publishes": PublishTask,
        "comments": CommentTask,
        "actions": AccountActionTask,
        "monitor_downloads": ContentRecord,
        "collection_downloads": KeywordCollectionContent,
    }
    requested = {(item.queue_type, item.id) for item in body.items}
    stopped: list[dict] = []
    skipped: list[dict] = []
    cancel_live_collections: list[int] = []
    cancel_live_downloads: list[tuple[str, int]] = []
    settled_col_content_ids: list[int] = []

    with get_session() as session:
        targets_map = {row.id: row for row in session.exec(select(MonitorTarget)).all()}
        jobs_map = {row.id: row for row in session.exec(select(KeywordCollectionJob)).all()}
        candidates = []
        if requested:
            for queue_type, task_id in requested:
                model = specs.get(queue_type)
                row = session.get(model, task_id) if model else None
                candidates.append((queue_type, row, task_id))
        else:
            if not body.account_ids and not body.platform:
                raise HTTPException(422, "请选择任务，或指定账号/平台范围")
            acc_set = set(int(i) for i in body.account_ids)
            for queue_type, model in specs.items():
                stmt = select(model)
                if hasattr(model, "archived"):
                    stmt = stmt.where(model.archived == False)  # noqa: E712
                if body.platform:
                    stmt = stmt.where(model.platform == body.platform)
                if body.account_ids and hasattr(model, "account_id"):
                    stmt = stmt.where(model.account_id.in_(body.account_ids))
                for row in session.exec(stmt).all():
                    if body.account_ids and not hasattr(model, "account_id"):
                        if queue_type == "monitor_downloads":
                            tgt = targets_map.get(row.target_id)
                            if not tgt or tgt.account_id not in acc_set:
                                continue
                        elif queue_type == "collection_downloads":
                            job_row = jobs_map.get(row.job_id)
                            if not job_row or job_row.account_id not in acc_set:
                                continue
                    candidates.append((queue_type, row, row.id))
        now_utc = datetime.utcnow()
        for queue_type, row, task_id in candidates:
            if row is None or getattr(row, "archived", False):
                skipped.append({"queue_type": queue_type, "id": task_id,
                                "reason": "任务不存在或已清理"})
                continue
            if queue_type in {"monitor_downloads", "collection_downloads"}:
                if row.download_status in {"pending", "downloading", "failed"}:
                    row.download_status = "skipped"
                    row.error = ""
                    if hasattr(row, "next_retry_at"):
                        row.next_retry_at = None
                    session.add(row)
                    cancel_live_downloads.append((queue_type, int(task_id)))
                    acc_id = (
                        targets_map.get(row.target_id).account_id
                        if (queue_type == "monitor_downloads" and targets_map.get(row.target_id))
                        else (jobs_map.get(row.job_id).account_id
                              if (queue_type == "collection_downloads" and jobs_map.get(row.job_id))
                              else None)
                    )
                    stopped.append({
                        "queue_type": queue_type, "id": task_id,
                        "account_id": acc_id, "platform": row.platform,
                        "status": "skipped",
                    })
                else:
                    skipped.append({"queue_type": queue_type, "id": task_id,
                                    "reason": f"状态 {row.download_status} 无需停止"})
                continue

            if queue_type == "collections" and row.status == "running":
                row.cancel_requested = True
                if _is_task_live("collections", row):
                    row.current_step = "正在安全停止"
                    cancel_live_collections.append(int(task_id))
                else:
                    row.status = "canceled"
                    row.current_step = "已取消"
                    row.finished_at = row.finished_at or now_utc
                    settled_col_content_ids.extend(_settle_collection_job_contents(session, int(task_id)))
            elif queue_type in {"publishes", "comments", "actions"} and row.status in {"publishing", "doing"}:
                if not _is_task_live(queue_type, row):
                    row.status = "uncertain"
                    if hasattr(row, "scheduled_at"):
                        row.scheduled_at = None
                    _clear_block_fields(row)
                    row.error = "检测到任务执行已中断，已转为结果待确认，请核对平台结果后处理"
                else:
                    skipped.append({"queue_type": queue_type, "id": task_id,
                                    "reason": f"执行中的写操作（{row.status}）不支持强制中断"})
                    continue
            elif row.status in {"pending", "draft", "failed", "partial"}:
                row.status = "canceled"
                if hasattr(row, "cancel_requested"):
                    row.cancel_requested = True
                if hasattr(row, "current_step"):
                    row.current_step = "已取消"
                if hasattr(row, "scheduled_at"):
                    row.scheduled_at = None
                if hasattr(row, "finished_at"):
                    row.finished_at = now_utc
                _clear_block_fields(row)
                if queue_type == "collections":
                    settled_col_content_ids.extend(_settle_collection_job_contents(session, int(task_id)))
            else:
                skipped.append({"queue_type": queue_type, "id": task_id,
                                "reason": f"状态 {row.status} 不支持安全停止"})
                continue
            session.add(row)
            stopped.append({"queue_type": queue_type, "id": task_id,
                            "account_id": getattr(row, "account_id", None),
                            "platform": row.platform,
                            "status": row.status})
        session.commit()

    for qtype, tid in cancel_live_downloads:
        await _cancel_live_download_item(qtype, tid)
    for jid in cancel_live_collections:
        if app_runtime.engine is not None and hasattr(app_runtime.engine, "cancel_collection_job"):
            await app_runtime.engine.cancel_collection_job(jid)
    for cid in settled_col_content_ids:
        await _cancel_live_download_item("collection_downloads", cid)

    for item in stopped:
        qtype = item["queue_type"]
        tid = item["id"]
        if qtype == "collections" and item["status"] == "canceled":
            progress_hub.unregister_cancel(f"collection:{tid}")
            progress_hub.update_if_exists(
                f"collection:{tid}",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                error="",
                action_required=None,
                next_allowed_at=None,
                cancelable=False,
                immediate=True,
            )
        elif qtype == "publishes" and item["status"] in {"canceled", "uncertain"}:
            progress_hub.update_if_exists(
                f"publish:{tid}",
                status="canceled" if item["status"] == "canceled" else "waiting_user",
                phase="canceled" if item["status"] == "canceled" else "uncertain",
                phase_label="已取消" if item["status"] == "canceled" else "结果待人工核对",
                error="",
                action_required=None,
                next_allowed_at=None,
                cancelable=False,
                immediate=True,
            )
        if item.get("account_id") is not None:
            record_account_operation(
                platform=item["platform"], account_id=int(item["account_id"] or 0),
                task_type=qtype, task_id=tid,
                action="batch_stop", status=item["status"], channel="api")
    return {"ok": True, "stopped": stopped, "skipped": skipped,
            "stopped_count": len(stopped), "skipped_count": len(skipped)}


@router.post("/api/task-queue/batch-delete")
async def batch_delete_tasks(body: BatchDeleteIn):
    """批量删除或清理任务队列中选中的任务，支持监控下载/采集下载等全类型队列。"""
    specs = {
        "collections": KeywordCollectionJob,
        "publishes": PublishTask,
        "comments": CommentTask,
        "actions": AccountActionTask,
        "monitor_downloads": ContentRecord,
        "collection_downloads": KeywordCollectionContent,
    }
    requested = list(dict.fromkeys((item.queue_type, int(item.id)) for item in body.items if int(item.id) > 0))
    if not requested:
        raise HTTPException(422, "请先选择要删除的任务")

    # 先中断在途的下载协程，再进入数据库清理，避免锁竞争或协程写回旧状态。
    for qtype, tid in requested:
        if qtype in {"monitor_downloads", "collection_downloads"}:
            await _cancel_live_download_item(qtype, tid)

    deleted: list[dict] = []
    skipped: list[dict] = []
    removed = archived = stopped = 0
    progress_keys_to_remove: list[str] = []
    touched_collection_jobs: set[int] = set()

    with get_session() as session:
        for qtype, tid in requested:
            model = specs.get(qtype)
            row = session.get(model, tid) if model else None
            if row is None or getattr(row, "archived", False):
                skipped.append({"queue_type": qtype, "id": tid, "reason": "任务不存在或已清理"})
                continue

            if qtype == "monitor_downloads":
                if body.delete_download_records:
                    session.delete(row)
                    removed += 1
                    outcome = "removed"
                elif row.download_status != "done":
                    row.download_status = "skipped"
                    row.error = ""
                    row.next_retry_at = None
                    session.add(row)
                    stopped += 1
                    outcome = "stopped"
                else:
                    skipped.append({"queue_type": qtype, "id": tid, "reason": "已下载作品无需取消下载"})
                    continue
                progress_keys_to_remove.append(f"download:content:{tid}")
                deleted.append({"queue_type": qtype, "id": tid, "outcome": outcome})
                continue

            if qtype == "collection_downloads":
                if body.delete_download_records:
                    job_id = row.job_id
                    for cmt in session.exec(
                        select(KeywordCollectionComment)
                        .where(KeywordCollectionComment.content_id == tid)
                    ).all():
                        session.delete(cmt)
                    session.delete(row)
                    if job_id is not None:
                        touched_collection_jobs.add(int(job_id))
                    removed += 1
                    outcome = "removed"
                elif row.download_status != "done":
                    row.download_status = "skipped"
                    row.error = ""
                    session.add(row)
                    stopped += 1
                    outcome = "stopped"
                else:
                    skipped.append({"queue_type": qtype, "id": tid, "reason": "已下载作品无需取消下载"})
                    continue
                progress_keys_to_remove.append(f"download:collection:{tid}")
                deleted.append({"queue_type": qtype, "id": tid, "outcome": outcome})
                continue

            if qtype == "collections":
                if row.status == "running" and _is_task_live("collections", row):
                    skipped.append({"queue_type": qtype, "id": tid, "reason": "请先停止正在执行的采集任务"})
                    continue
                for cmt in session.exec(
                    select(KeywordCollectionComment)
                    .where(KeywordCollectionComment.job_id == tid)
                ).all():
                    session.delete(cmt)
                for crow in session.exec(
                    select(KeywordCollectionContent)
                    .where(KeywordCollectionContent.job_id == tid)
                ).all():
                    if crow.id is not None:
                        progress_keys_to_remove.append(f"download:collection:{crow.id}")
                    session.delete(crow)
                session.delete(row)
                progress_keys_to_remove.append(f"collection:{tid}")
                removed += 1
                deleted.append({"queue_type": qtype, "id": tid, "outcome": "removed"})
                continue

            if qtype == "publishes":
                if row.status in {"publishing", "uncertain"}:
                    skipped.append({"queue_type": qtype, "id": tid,
                                    "reason": "执行中或结果待核对的发布任务受保护"})
                    continue
                if row.status == "done":
                    row.archived = True
                    session.add(row)
                    archived += 1
                    outcome = "archived"
                else:
                    session.delete(row)
                    removed += 1
                    outcome = "removed"
                progress_keys_to_remove.append(f"publish:{tid}")
                deleted.append({"queue_type": qtype, "id": tid, "outcome": outcome})
                continue

            if qtype == "comments":
                if row.status in {"doing", "uncertain"}:
                    skipped.append({"queue_type": qtype, "id": tid,
                                    "reason": "执行中或结果待核对的评论任务受保护"})
                    continue
                if row.status == "done":
                    row.archived = True
                    session.add(row)
                    archived += 1
                    outcome = "archived"
                else:
                    session.delete(row)
                    removed += 1
                    outcome = "removed"
                deleted.append({"queue_type": qtype, "id": tid, "outcome": outcome})
                continue

            if qtype == "actions":
                if row.status in {"doing", "uncertain"}:
                    skipped.append({"queue_type": qtype, "id": tid,
                                    "reason": "执行中或结果待核对的账号动作受保护"})
                    continue
                if row.status == "done":
                    skipped.append({"queue_type": qtype, "id": tid,
                                    "reason": "已完成的账号动作记录保留用于风控限额统计"})
                    continue
                session.delete(row)
                removed += 1
                deleted.append({"queue_type": qtype, "id": tid, "outcome": "removed"})

        if touched_collection_jobs:
            _refresh_collection_job_counts(session, touched_collection_jobs)
        session.commit()

    for pkey in progress_keys_to_remove:
        progress_hub.unregister_cancel(pkey)
        progress_hub.remove(pkey)

    return {
        "ok": True,
        "deleted": deleted,
        "skipped": skipped,
        "deleted_count": len(deleted),
        "removed": removed,
        "archived": archived,
        "stopped": stopped,
        "skipped_count": len(skipped),
    }


def _collect_clear_buckets(session, *, platform: str, queue_type: str) -> dict[str, Any]:
    """统计指定平台/队列范围内各一键清理桶的明细键列表与受保护计数。"""
    targets_ids = set(session.exec(select(MonitorTarget.id)).all())
    jobs_ids = set(session.exec(select(KeywordCollectionJob.id)).all())

    buckets: dict[str, set[tuple[str, int]]] = {
        "stuck": set(),
        "active_downloads": set(),
        "failed_canceled": set(),
        "all": set(),
    }
    protected = 0

    def _scope_match(qtype: str) -> bool:
        return not queue_type or queue_type == qtype

    def _query(model):
        stmt = select(model)
        if hasattr(model, "archived"):
            stmt = stmt.where(model.archived == False)  # noqa: E712
        if platform:
            stmt = stmt.where(model.platform == platform)
        return stmt

    if _scope_match("monitor_downloads"):
        for row in session.exec(
            _query(ContentRecord).where(ContentRecord.download_status.in_(("pending", "downloading", "failed")))
        ).all():
            if row.id is None:
                continue
            key = ("monitor_downloads", int(row.id))
            st = row.download_status
            is_live = _is_task_live("monitor_downloads", row)
            orphan = row.target_id not in targets_ids
            if st in {"pending", "downloading"}:
                buckets["active_downloads"].add(key)
                buckets["all"].add(key)
                if not is_live or orphan:
                    buckets["stuck"].add(key)
            elif st == "failed":
                buckets["failed_canceled"].add(key)
                buckets["all"].add(key)

    if _scope_match("collection_downloads"):
        for row in session.exec(
            _query(KeywordCollectionContent).where(
                KeywordCollectionContent.download_status.in_(("pending", "downloading", "failed"))
            )
        ).all():
            if row.id is None:
                continue
            key = ("collection_downloads", int(row.id))
            st = row.download_status
            is_live = _is_task_live("collection_downloads", row)
            orphan = row.job_id not in jobs_ids
            if st in {"pending", "downloading"}:
                buckets["active_downloads"].add(key)
                buckets["all"].add(key)
                if not is_live or orphan:
                    buckets["stuck"].add(key)
            elif st == "failed":
                buckets["failed_canceled"].add(key)
                buckets["all"].add(key)

    if _scope_match("collections"):
        for row in session.exec(
            _query(KeywordCollectionJob).where(
                KeywordCollectionJob.status.in_(("pending", "running", "failed", "partial", "canceled"))
            )
        ).all():
            if row.id is None:
                continue
            key = ("collections", int(row.id))
            st = row.status
            is_live = _is_task_live("collections", row)
            if st == "running":
                if not is_live:
                    buckets["stuck"].add(key)
                    buckets["all"].add(key)
                else:
                    buckets["all"].add(key)
            elif st == "pending":
                buckets["all"].add(key)
            elif st in {"failed", "partial"}:
                buckets["failed_canceled"].add(key)
                buckets["all"].add(key)
            elif st == "canceled" and not ((row.content_count or 0) > 0 or (row.comment_count or 0) > 0):
                buckets["failed_canceled"].add(key)
                buckets["all"].add(key)

    for qtype, model, transient in (
        ("publishes", PublishTask, "publishing"),
        ("comments", CommentTask, "doing"),
        ("actions", AccountActionTask, "doing"),
    ):
        if not _scope_match(qtype):
            continue
        for row in session.exec(
            _query(model).where(
                model.status.in_(("draft", "pending", transient, "failed", "canceled", "uncertain"))
            )
        ).all():
            if row.id is None:
                continue
            key = (qtype, int(row.id))
            st = row.status
            if st == "uncertain":
                protected += 1
            elif st == transient:
                if _is_task_live(qtype, row):
                    protected += 1
                else:
                    buckets["stuck"].add(key)
                    buckets["all"].add(key)
            elif st in {"failed", "canceled"}:
                buckets["failed_canceled"].add(key)
                buckets["all"].add(key)
            elif st in {"draft", "pending"}:
                buckets["all"].add(key)

    dl_types = {"monitor_downloads", "collection_downloads"}
    return {
        "buckets": buckets,
        "stats": {
            "stuck": len(buckets["stuck"]),
            "active_downloads": len(buckets["active_downloads"]),
            "failed_canceled": len(buckets["failed_canceled"]),
            "all": len(buckets["all"]),
            "protected": protected,
            "download_counts": {
                name: sum(1 for qt, _ in keys if qt in dl_types)
                for name, keys in buckets.items()
            },
        },
    }


@router.get("/api/task-queue/clear-stats")
async def task_queue_clear_stats(platform: str | None = None, queue_type: str = ""):
    """返回任务队列「一键清理」弹窗所需的各清理范围实时计数。"""
    pf = str(platform or "").strip().lower()
    if pf == "all":
        pf = ""
    qt = str(queue_type or "").strip().lower()
    if qt and qt not in _QUEUE_TYPES:
        raise HTTPException(400, "未知队列类型")
    with get_session() as session:
        collected = _collect_clear_buckets(session, platform=pf, queue_type=qt)
    return {
        "platform": pf or "all",
        "queue_type": qt,
        **collected["stats"],
    }


@router.post("/api/task-queue/clear")
async def clear_task_queue(body: TaskQueueClearIn):
    """按范围一键清理卡死/下载中/失败或全部可清理的任务队列记录，严格保护执行中写操作与待核对任务。"""
    pf = str(body.platform or "").strip().lower()
    if pf == "all":
        pf = ""
    qt = str(body.queue_type or "").strip().lower()
    if qt and qt not in _QUEUE_TYPES:
        raise HTTPException(400, "未知队列类型")
    scope = str(body.scope or "").strip().lower()
    if scope not in {"stuck", "active_downloads", "failed_canceled", "all"}:
        raise HTTPException(422, "清理范围无效，仅支持 stuck / active_downloads / failed_canceled / all")

    with get_session() as session:
        collected = _collect_clear_buckets(session, platform=pf, queue_type=qt)
        target_keys = list(collected["buckets"][scope])
        protected = int(collected["stats"]["protected"])

    # 先取消在途下载与采集任务，再入库清理。
    for item_qt, item_id in target_keys:
        if item_qt in {"monitor_downloads", "collection_downloads"}:
            await _cancel_live_download_item(item_qt, item_id)
        elif item_qt == "collections" and scope == "all":
            if app_runtime.engine is not None and hasattr(app_runtime.engine, "cancel_collection_job"):
                await app_runtime.engine.cancel_collection_job(item_id)

    cleared = deleted_cnt = stopped_cnt = archived_cnt = uncertain_cnt = 0
    progress_keys_to_remove: list[str] = []
    touched_collection_jobs: set[int] = set()
    now_utc = datetime.utcnow()

    with get_session() as session:
        for item_qt, item_id in target_keys:
            if item_qt == "monitor_downloads":
                row = session.get(ContentRecord, item_id)
                if row is None or row.download_status == "done":
                    continue
                if body.delete_download_records:
                    session.delete(row)
                    deleted_cnt += 1
                else:
                    row.download_status = "skipped"
                    row.error = ""
                    row.next_retry_at = None
                    session.add(row)
                    stopped_cnt += 1
                cleared += 1
                progress_keys_to_remove.append(f"download:content:{item_id}")
                continue

            if item_qt == "collection_downloads":
                row = session.get(KeywordCollectionContent, item_id)
                if row is None or row.download_status == "done":
                    continue
                if body.delete_download_records:
                    job_id = row.job_id
                    for cmt in session.exec(
                        select(KeywordCollectionComment)
                        .where(KeywordCollectionComment.content_id == item_id)
                    ).all():
                        session.delete(cmt)
                    session.delete(row)
                    if job_id is not None:
                        touched_collection_jobs.add(int(job_id))
                    deleted_cnt += 1
                else:
                    row.download_status = "skipped"
                    row.error = ""
                    session.add(row)
                    stopped_cnt += 1
                cleared += 1
                progress_keys_to_remove.append(f"download:collection:{item_id}")
                continue

            if item_qt == "collections":
                row = session.get(KeywordCollectionJob, item_id)
                if row is None:
                    continue
                if row.status == "running" and _is_task_live("collections", row):
                    continue
                has_data = bool((row.content_count or 0) > 0 or (row.comment_count or 0) > 0)
                if scope == "stuck" or has_data:
                    if row.status != "canceled":
                        row.status = "canceled"
                        row.cancel_requested = True
                        row.current_step = "已取消"
                        row.finished_at = row.finished_at or now_utc
                        _clear_block_fields(row)
                        session.add(row)
                        stopped_cnt += 1
                        cleared += 1
                    for cid in _settle_collection_job_contents(session, item_id):
                        progress_keys_to_remove.append(f"download:collection:{cid}")
                    progress_keys_to_remove.append(f"collection:{item_id}")
                else:
                    for cmt in session.exec(
                        select(KeywordCollectionComment)
                        .where(KeywordCollectionComment.job_id == item_id)
                    ).all():
                        session.delete(cmt)
                    for crow in session.exec(
                        select(KeywordCollectionContent)
                        .where(KeywordCollectionContent.job_id == item_id)
                    ).all():
                        if crow.id is not None:
                            progress_keys_to_remove.append(f"download:collection:{crow.id}")
                        session.delete(crow)
                    session.delete(row)
                    deleted_cnt += 1
                    cleared += 1
                    progress_keys_to_remove.append(f"collection:{item_id}")
                continue

            if item_qt == "publishes":
                row = session.get(PublishTask, item_id)
                if row is None or row.archived or row.status in {"done", "uncertain"}:
                    continue
                if row.status == "publishing":
                    if _is_task_live("publishes", row):
                        continue
                    row.status = "uncertain"
                    row.scheduled_at = None
                    _clear_block_fields(row)
                    row.error = "检测到任务执行已中断，已转为结果待确认，请核对平台结果后处理"
                    session.add(row)
                    uncertain_cnt += 1
                    cleared += 1
                    progress_hub.update_if_exists(
                        f"publish:{item_id}",
                        status="waiting_user",
                        phase="uncertain",
                        phase_label="结果待人工核对",
                        error="",
                        action_required=None,
                        next_allowed_at=None,
                        cancelable=False,
                        immediate=True,
                    )
                else:
                    session.delete(row)
                    deleted_cnt += 1
                    cleared += 1
                    progress_keys_to_remove.append(f"publish:{item_id}")
                continue

            if item_qt == "comments":
                row = session.get(CommentTask, item_id)
                if row is None or row.archived or row.status in {"done", "uncertain"}:
                    continue
                if row.status == "doing":
                    if _is_task_live("comments", row):
                        continue
                    row.status = "uncertain"
                    row.scheduled_at = None
                    _clear_block_fields(row)
                    row.error = "检测到任务执行已中断，已转为结果待确认，请核对平台结果后处理"
                    session.add(row)
                    uncertain_cnt += 1
                    cleared += 1
                else:
                    row.archived = True
                    row.scheduled_at = None
                    _clear_block_fields(row)
                    session.add(row)
                    archived_cnt += 1
                    cleared += 1
                continue

            if item_qt == "actions":
                row = session.get(AccountActionTask, item_id)
                if row is None or row.status in {"done", "uncertain"}:
                    continue
                if row.status == "doing":
                    if _is_task_live("actions", row):
                        continue
                    row.status = "uncertain"
                    row.scheduled_at = None
                    _clear_block_fields(row)
                    row.error = "检测到任务执行已中断，已转为结果待确认，请核对平台结果后处理"
                    session.add(row)
                    uncertain_cnt += 1
                    cleared += 1
                else:
                    session.delete(row)
                    deleted_cnt += 1
                    cleared += 1

        if touched_collection_jobs:
            _refresh_collection_job_counts(session, touched_collection_jobs)
        session.commit()

    for pkey in progress_keys_to_remove:
        progress_hub.unregister_cancel(pkey)
        progress_hub.remove(pkey)

    return {
        "ok": True,
        "platform": pf or "all",
        "queue_type": qt,
        "scope": scope,
        "cleared": cleared,
        "deleted": deleted_cnt,
        "stopped": stopped_cnt,
        "archived": archived_cnt,
        "resolved_uncertain": uncertain_cnt,
        "skipped_protected": protected,
    }
