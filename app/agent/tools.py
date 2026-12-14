"""Read-only business & bounded local-media tools. Never serialize a database row wholesale."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_
from sqlmodel import select

from ..db import get_session
from ..models import (
    AccountActionTask,
    AccountOperationLog,
    AccountStatSnapshot,
    AccountWork,
    CommentTask,
    CommentWatch,
    ContentRecord,
    ContentTranscript,
    DanmakuWatch,
    DouyinAccount,
    FeedCollectionTask,
    FeedDiscovery,
    FeedWork,
    KeywordCollectionContent,
    KeywordCollectionJob,
    MatrixGroup,
    MonitorTarget,
    PublishTask,
    RemixJob,
    RemixProject,
    RiskEvent,
    ShareDownloadRecord,
    WorkGrowthAlertLog,
    WorkGrowthWatch,
)
from ..risk import classify_platform_error
from ..services.task_rules import has_collection_session, has_monitor_session, has_publish_session
from .config import get_settings
from .media import (
    MEDIA_EXTENSIONS,
    compress_attachments_to_data_uris,
    default_media_roots,
    list_images_in_roots,
    validate_local_image,
)
from .privacy import redact

Platform = Literal[
    "",
    "douyin",
    "xhs",
    "rednote",
    "kuaishou",
    "shipinhao",
    "tiktok",
    "bilibili",
    "instagram",
    "twitter",
    "facebook",
    "youtube",
]
TranscriptPlatform = Literal[
    "",
    "douyin",
    "xhs",
    "rednote",
    "kuaishou",
    "shipinhao",
    "tiktok",
    "bilibili",
    "instagram",
    "twitter",
    "facebook",
    "youtube",
    "generic",
]
TranscriptSourceKind = Literal["", "monitor", "collection", "share", "own", "local"]
MediaHubSourceKind = Literal["", "all", "monitor", "collection", "own", "share", "local", "remix"]
TaskType = Literal[
    "collections",
    "publishes",
    "comments",
    "actions",
    "monitors",
    "comment_watches",
    "danmaku_watches",
    "feed_tasks",
    "growth_watches",
]
TASK_MODELS = {
    "collections": KeywordCollectionJob,
    "publishes": PublishTask,
    "comments": CommentTask,
    "actions": AccountActionTask,
    "monitors": MonitorTarget,
    "comment_watches": CommentWatch,
    "danmaku_watches": DanmakuWatch,
    "feed_tasks": FeedCollectionTask,
    "growth_watches": WorkGrowthWatch,
}


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    platform: Platform = ""
    account_id: int | None = Field(default=None, gt=0)


class ListArgs(Scope):
    limit: int = Field(default=20, ge=1, le=50)


class MetricsArgs(Scope):
    days: int = Field(default=7, ge=1, le=31)


class TaskArgs(Scope):
    task_type: TaskType
    task_id: int = Field(gt=0)


class ListTranscriptsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    platform: TranscriptPlatform = ""
    account_id: int | None = Field(default=None, gt=0)
    source_kind: TranscriptSourceKind = ""
    status: Literal["", "done", "failed", "queued", "preparing", "transcribing", "analyzing", "canceled"] = "done"
    q: str = Field(default="", max_length=120)
    limit: int = Field(default=20, ge=1, le=50)


class GetTranscriptArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    platform: TranscriptPlatform = ""
    account_id: int | None = Field(default=None, gt=0)
    transcript_id: int | None = Field(default=None, gt=0)
    source_kind: TranscriptSourceKind = ""
    source_id: int | None = Field(default=None, gt=0)


class SearchMediaHubArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    platform: Platform = ""
    account_id: int | None = Field(default=None, gt=0)
    source_kind: MediaHubSourceKind = "all"
    media_type: Literal["", "video", "images"] = ""
    local_only: bool = False
    min_likes: int = Field(default=0, ge=0, le=2_000_000_000)
    q: str = Field(default="", max_length=120)
    limit: int = Field(default=20, ge=1, le=50)


class ListFeedWorksArgs(Scope):
    media_type: Literal["", "video", "images", "text"] = ""
    min_likes: int = Field(default=0, ge=0, le=2_000_000_000)
    q: str = Field(default="", max_length=120)
    sort: Literal["latest", "likes"] = "likes"
    limit: int = Field(default=20, ge=1, le=50)


class ListGrowthAlertsArgs(Scope):
    days: int = Field(default=7, ge=1, le=31)
    limit: int = Field(default=20, ge=1, le=50)


class CopywritingPresetsArgs(Scope):
    pass


class ListLocalImagesArgs(Scope):
    directory: str = Field(default="", max_length=500)
    media_type: Literal["all", "images", "video"] = "all"
    q: str = Field(default="", max_length=120)
    limit: int = Field(default=20, ge=1, le=50)


class InspectLocalImageArgs(Scope):
    paths: list[str] = Field(min_length=1, max_length=4)
    question: str = Field(default="", max_length=400)
    analyze_visual: bool = True


def iso(value):
    return value.isoformat() + "Z" if isinstance(value, datetime) else value


def fields(row, names: str) -> dict:
    return redact({name: iso(getattr(row, name, None)) for name in names.split()})


def scoped(query, model, args: Scope):
    if args.platform and hasattr(model, "platform"):
        query = query.where(model.platform == args.platform)
    if args.account_id is not None:
        if model is DouyinAccount:
            query = query.where(model.id == args.account_id)
        elif hasattr(model, "account_id"):
            query = query.where(model.account_id == args.account_id)
    return query


def _account_capabilities(row: DouyinAccount) -> tuple[bool, bool, str]:
    role = str(getattr(row, "account_role", "hybrid") or "hybrid").strip().lower()
    active = row.status == "active"
    can_publish = active and role != "crawler" and has_publish_session(row)
    can_collect = active and role != "publish" and (row.platform == "shipinhao" or has_collection_session(row))
    return can_publish, can_collect, role


def list_accounts(args: ListArgs, **_) -> dict:
    with get_session() as s:
        query = scoped(select(DouyinAccount), DouyinAccount, args)
        rows = s.exec(query.order_by(DouyinAccount.id).limit(args.limit + 1)).all()
        groups = s.exec(select(MatrixGroup).order_by(MatrixGroup.id)).all()
        accounts = []
        for row in rows[: args.limit]:
            item = fields(
                row,
                "id platform nickname alias group_name account_role status proxy_status follower_count aweme_count",
            )
            can_publish, can_collect, role = _account_capabilities(row)
            item["account_role"] = role
            item["can_publish"] = can_publish
            item["can_collect"] = can_collect
            item["can_monitor"] = row.status == "active" and role != "publish" and has_monitor_session(row)
            accounts.append(item)
        return {
            "accounts": accounts,
            "matrix_groups": [fields(g, "name description") for g in groups[:30]],
            "truncated": len(rows) > args.limit,
            "note": "仅当前本地记录；未刷新平台，也不包含登录凭据。publish 角色禁采，crawler 角色禁发。",
        }


def task_record(row, kind) -> dict:
    record = fields(
        row,
        "id platform account_id status error blocked_reason blocked_signal "
        "current_step next_allowed_at created_at started_at finished_at",
    )
    record["task_type"] = kind
    record["evidence_id"] = f"task:{kind}:{row.id}"
    if kind == "monitors":
        record.update(fields(row, "enabled last_error last_scan_at interval_seconds nickname alias group_name"))
    elif kind == "publishes":
        record.update(fields(row, "media_type title publish_action scheduled_at result_url"))
        try:
            record["media_count"] = len(json.loads(getattr(row, "media_json", "[]") or "[]"))
        except Exception:
            record["media_count"] = 0
    elif kind == "collections":
        try:
            record["keywords"] = redact(json.loads(getattr(row, "keywords", "[]") or "[]"))
        except Exception:
            record["keywords"] = []
        record.update(fields(row, "search_sort publish_time content_type download_media"))
    elif kind == "comment_watches":
        record.update(fields(row, "kind title alias group_name enabled comment_count interval_seconds last_scan_at last_error"))
    elif kind == "danmaku_watches":
        record.update(fields(row, "kind title alias group_name enabled interval_seconds last_scan_at last_error"))
    elif kind == "feed_tasks":
        record.update(fields(row, "name feed_channel schedule_mode enabled interval_seconds max_items_per_run last_scan_at last_error auto_paused_reason"))
    elif kind == "growth_watches":
        record.update(fields(row, "scope_kind title alias group_name enabled interval_seconds tracked_work_count alert_count last_scan_at last_error"))
    return record


def list_tasks(args: ListArgs, **_) -> dict:
    rows = []
    per_kind = max(4, min(args.limit, 12))
    with get_session() as s:
        for kind, model in TASK_MODELS.items():
            items = s.exec(
                scoped(select(model), model, args)
                .order_by(model.created_at.desc(), model.id.desc())
                .limit(per_kind + 1)
            ).all()
            rows.extend(task_record(row, kind) for row in items[:per_kind])
    rows.sort(key=lambda row: row.get("created_at") or "", reverse=True)
    return {
        "tasks": rows[: args.limit],
        "truncated": len(rows) > args.limit,
        "note": "覆盖采集、发布、评论、动作、主页监控、评论监控、弹幕监控、推荐流和增长监控的当前状态",
    }


def get_risk_events(args: ListArgs, **_) -> dict:
    with get_session() as s:
        account_ids = scoped(select(DouyinAccount.id), DouyinAccount, args)
        query = select(RiskEvent).where(RiskEvent.account_id.in_(account_ids))
        rows = s.exec(query.order_by(RiskEvent.occurred_at.desc(), RiskEvent.id.desc()).limit(args.limit + 1)).all()
        return {
            "events": [
                dict(
                    fields(row, "id account_id operation_kind outcome signal detail occurred_at"),
                    evidence_id=f"risk:{row.id}",
                )
                for row in rows[: args.limit]
            ],
            "truncated": len(rows) > args.limit,
            "note": "账号级事件；时间接近不代表已证明因果关系",
        }


def get_task(args: TaskArgs, **_) -> dict:
    model = TASK_MODELS[args.task_type]
    with get_session() as s:
        row = s.exec(scoped(select(model).where(model.id == args.task_id), model, args)).first()
        if row is None:
            raise ValueError("所选范围内没有此任务")
        result = {"task": task_record(row, args.task_type)}
        if args.task_type == "publishes":
            result["task"]["desc"] = redact((getattr(row, "desc", "") or "")[:1200])
            result["task"]["topics"] = redact((getattr(row, "topics", "") or "")[:300])
        account_id = getattr(row, "account_id", None) or None
        account = s.get(DouyinAccount, account_id) if account_id else None
        result["account"] = fields(account, "id platform nickname alias account_role status proxy_status") if account else None
        types = {
            args.task_type,
            {
                "collections": "collection",
                "publishes": "publish",
                "comments": "comment",
                "actions": "account-action",
                "monitors": "monitor",
                "comment_watches": "comment_watch",
                "danmaku_watches": "danmaku_watch",
                "feed_tasks": "feed_task",
                "growth_watches": "growth_watch",
            }.get(args.task_type, args.task_type),
        }
        if account_id:
            query = select(AccountOperationLog).where(
                AccountOperationLog.task_id == str(row.id),
                AccountOperationLog.task_type.in_(types),
                AccountOperationLog.platform == row.platform,
                AccountOperationLog.account_id == account_id,
            )
            logs = s.exec(query.order_by(AccountOperationLog.created_at.desc()).limit(20)).all()
        else:
            logs = []
        result["operations"] = [
            dict(
                fields(log, "id action status risk_signal detail duration_ms created_at"),
                evidence_id=f"operation:{log.id}",
            )
            for log in logs
        ]
        error = (
            getattr(row, "error", "")
            or getattr(row, "last_error", "")
            or getattr(row, "blocked_reason", "")
            or getattr(row, "auto_paused_reason", "")
        )
        category, signal = classify_platform_error(error)
        checks = {
            "auth": ["检查账号登录状态，必要时重新登录", "登录恢复后先做只读检查"],
            "network": ["检查本机网络、代理连通性和超时", "对比同时间其他任务是否出现相同错误"],
            "risk": ["查看现有风险事件和允许恢复时间", "保持冷却与写操作保护，按平台提示处理"],
            "business": ["检查任务参数、素材要求和执行阶段", "补充对应步骤日志；当前证据尚不足以确认根因"],
        }
        result["triage"] = {
            "classification": category.value if error else "no_error_recorded",
            "signal": signal if error else "",
            "basis": "现有错误文本的规则分类，不等同于根因确认",
            "checks": checks[category.value] if error else ["当前没有错误记录，核对任务是否尚在等待执行"],
        }
        if getattr(row, "status", "") == "uncertain":
            result["triage"]["checks"].insert(0, "平台写入结果不确定：先核对是否已发布或发送，避免重复执行")
        result["gaps"] = [] if logs else ["该任务缺少统一操作流水；仅能使用当前任务字段分析"]
    if account_id:
        result["account_risk_events"] = get_risk_events(
            ListArgs(platform=row.platform, account_id=account_id, limit=10)
        )
    return result


def get_metrics(args: MetricsArgs, **_) -> dict:
    now = datetime.utcnow()
    since = now - timedelta(days=args.days)
    counts = {}
    watch_counts = {}
    status_kinds = ("collections", "publishes", "comments", "actions")
    watch_kinds = ("monitors", "comment_watches", "danmaku_watches", "feed_tasks", "growth_watches")
    with get_session() as s:
        for kind in status_kinds:
            model = TASK_MODELS[kind]
            query = scoped(select(model.status, func.count()).where(model.created_at >= since), model, args)
            counts[kind] = dict(s.exec(query.group_by(model.status)).all())
        for kind in watch_kinds:
            model = TASK_MODELS[kind]
            total = s.exec(scoped(select(func.count()).select_from(model), model, args)).one()
            enabled = s.exec(
                scoped(select(func.count()).select_from(model).where(model.enabled == True), model, args)  # noqa: E712
            ).one()
            watch_counts[kind] = {"total": int(total or 0), "enabled": int(enabled or 0)}
        operations = scoped(
            select(func.count(), func.avg(AccountOperationLog.duration_ms)).where(
                AccountOperationLog.created_at >= since, AccountOperationLog.duration_ms > 0
            ),
            AccountOperationLog,
            args,
        )
        samples, mean = s.exec(operations).one()
        accounts = s.exec(scoped(select(func.count()).select_from(DouyinAccount), DouyinAccount, args)).one()
        works = s.exec(
            scoped(select(AccountWork), AccountWork, args)
            .order_by(AccountWork.like_count.desc(), AccountWork.id.desc())
            .limit(10)
        ).all()
        snapshots = s.exec(
            scoped(
                select(AccountStatSnapshot).where(AccountStatSnapshot.date >= since.date().isoformat()),
                AccountStatSnapshot,
                args,
            )
            .order_by(AccountStatSnapshot.date.desc(), AccountStatSnapshot.id.desc())
            .limit(100)
        ).all()
        return {
            "window": {"start": iso(since), "end": iso(now), "timezone": "UTC"},
            "accounts": accounts,
            "task_status_counts": counts,
            "watch_counts": watch_counts,
            "duration": {
                "samples": samples,
                "mean_ms": round(mean, 1) if mean is not None else None,
                "coverage": "仅已记录且耗时大于零的操作，不代表所有请求",
            },
            "top_works": [
                fields(row, "id account_id platform desc like_count comment_count play_count fetched_at")
                for row in works
            ],
            "account_snapshots": [
                fields(row, "id account_id date follower_count aweme_count total_like total_comment total_play")
                for row in snapshots
            ],
            "limitations": [
                "任务计数按创建时间筛选，再统计当前状态，不是历史成功率",
                "作品为当前已同步记录，按点赞排序；不是时间窗口内新增互动",
                "部分平台缺失播放数据时旧记录为 0；不据此推断零播放或限流",
                "账号每日快照按账号时区记日，最多返回最近 100 条，可能不连续",
                "未主动访问平台；数据新鲜度以各记录同步时间为准",
            ],
        }


def _account_source_ids(account_id: int):
    """Only sources with a verifiable account association belong to an account scope."""
    return {
        "monitor": select(ContentRecord.id).join(
            MonitorTarget, ContentRecord.target_id == MonitorTarget.id
        ).where(MonitorTarget.account_id == account_id),
        "collection": select(KeywordCollectionContent.id).join(
            KeywordCollectionJob, KeywordCollectionContent.job_id == KeywordCollectionJob.id
        ).where(KeywordCollectionJob.account_id == account_id),
        "share": select(ShareDownloadRecord.id).where(ShareDownloadRecord.account_id == account_id),
        "own": select(AccountWork.id).where(AccountWork.account_id == account_id),
    }


def validate_transcript_source(session, kind: str, source_id: int, *, platform: str, account_id: int | None):
    """Use the same ownership rules for extraction as for browsing."""
    model = {
        "monitor": ContentRecord, "collection": KeywordCollectionContent, "share": ShareDownloadRecord,
        "own": AccountWork, "local": ContentTranscript,
    }[kind]
    stmt = select(model.id).where(model.id == source_id)
    if kind == "local":
        stmt = stmt.where(ContentTranscript.source_kind == "local")
    if platform:
        stmt = stmt.where(model.platform == platform)
    if account_id is not None:
        ids = _account_source_ids(account_id).get(kind)
        if ids is None:
            raise ValueError("该素材没有账号归属，请切换到全部账号后操作")
        stmt = stmt.where(model.id.in_(ids))
    if session.exec(stmt).first() is None:
        raise ValueError("目标素材不存在或超出本次平台、账号范围")


def _transcript_query(args):
    query = select(ContentTranscript)
    if args.platform:
        query = query.where(ContentTranscript.platform == args.platform)
    if args.account_id is not None:
        query = query.where(or_(*(
            (ContentTranscript.source_kind == kind) & ContentTranscript.source_id.in_(ids)
            for kind, ids in _account_source_ids(args.account_id).items()
        )))
    return query


def list_media_transcripts(args: ListTranscriptsArgs, **_) -> dict:
    q_low = args.q.strip().lower()
    with get_session() as s:
        query = _transcript_query(args)
        if args.source_kind:
            query = query.where(ContentTranscript.source_kind == args.source_kind)
        if args.status:
            query = query.where(ContentTranscript.status == args.status)
        rows = s.exec(query.order_by(ContentTranscript.id.desc()).limit(250 if q_low else args.limit + 1)).all()
        if q_low:
            rows = [
                r
                for r in rows
                if q_low in f"{r.title} {r.author_name} {r.item_key} {r.polished_text} {r.raw_transcript}".lower()
            ]
        out = []
        for row in rows[: args.limit]:
            try:
                st_obj = json.loads(row.structured_json or "{}")
                summary = str(st_obj.get("summary") or "")[:240] if isinstance(st_obj, dict) else ""
            except Exception:
                summary = ""
            item = fields(
                row,
                "id source_kind source_id platform item_key title author_name media_type "
                "duration_seconds extract_source analysis_preset status local_media_path "
                "sidecar_md_path sidecar_srt_path created_at finished_at",
            )
            item["summary"] = redact(summary)
            item["polished_preview"] = redact((row.polished_text or row.raw_transcript or "")[:260])
            item["evidence_id"] = f"transcript:{row.id}"
            out.append(item)
        return {
            "transcripts": out,
            "truncated": len(rows) > args.limit,
            "note": "仅返回本地已提取的文案记录，不触发付费语音转写或访问外部平台",
        }


def get_media_transcript(args: GetTranscriptArgs, **_) -> dict:
    if args.transcript_id is None and not (args.source_kind and args.source_id):
        raise ValueError("请提供 transcript_id，或同时提供 source_kind 与 source_id")
    with get_session() as s:
        query = _transcript_query(args)
        if args.transcript_id is not None:
            query = query.where(ContentTranscript.id == args.transcript_id)
        else:
            query = query.where(
                ContentTranscript.source_kind == args.source_kind,
                ContentTranscript.source_id == args.source_id,
            ).order_by(ContentTranscript.id.desc())
        row = s.exec(query).first()
        if row is None:
            raise ValueError("所选范围内没有找到对应的媒体文案提取记录")
        try:
            segs = json.loads(row.segments_json or "[]")
            if not isinstance(segs, list):
                segs = []
        except Exception:
            segs = []
        try:
            structured = json.loads(row.structured_json or "{}")
            if not isinstance(structured, dict):
                structured = {}
        except Exception:
            structured = {}
        record = fields(
            row,
            "id source_kind source_id platform item_key title author_name media_type "
            "duration_seconds language extract_source asr_model llm_model analysis_preset "
            "status error local_media_path sidecar_md_path sidecar_srt_path created_at finished_at",
        )
        record["raw_transcript"] = redact((row.raw_transcript or "")[:24000])
        record["visual_ocr_text"] = redact((row.visual_ocr_text or "")[:12000])
        record["polished_text"] = redact((row.polished_text or "")[:24000])
        record["segments"] = redact(segs[:400])
        record["segments_truncated"] = len(segs) > 400
        record["structured"] = redact(structured)
        record["evidence_id"] = f"transcript:{row.id}"
        return {"transcript": record}


def search_media_hub(args: SearchMediaHubArgs, **_) -> dict:
    from ..transcript.media_prep import resolve_record_local_files

    src = args.source_kind or "all"
    q_low = args.q.strip().lower()
    items: list[tuple[float, dict]] = []
    source_ids = _account_source_ids(args.account_id) if args.account_id is not None else {}

    def local_paths(kind, record):
        return [str(p) for p in resolve_record_local_files(kind, record)
                if p.suffix.lower() in MEDIA_EXTENSIONS][:18]

    with get_session() as s:
        if src in {"all", "monitor"}:
            q_stmt = select(ContentRecord)
            if source_ids:
                q_stmt = q_stmt.where(ContentRecord.id.in_(source_ids["monitor"]))
            if args.platform:
                q_stmt = q_stmt.where(ContentRecord.platform == args.platform)
            for r in s.exec(q_stmt.order_by(ContentRecord.id.desc()).limit(150)).all():
                mtype = "images" if r.media_type == "images" else "video"
                if args.media_type and mtype != args.media_type:
                    continue
                if int(r.like_count or 0) < args.min_likes:
                    continue
                if q_low and q_low not in f"{r.desc} {r.aweme_id} {r.local_path}".lower():
                    continue
                local_files = local_paths("monitor", r)
                if args.local_only and not local_files:
                    continue
                ts = r.created_at.timestamp() if r.created_at else 0.0
                items.append((
                    ts,
                    {
                        "source_kind": "monitor",
                        "source_id": r.id,
                        "platform": r.platform,
                        "media_type": mtype,
                        "title": redact((r.desc or "")[:180]),
                        "like_count": int(r.like_count or 0),
                        "comment_count": int(r.comment_count or 0),
                        "local_ready": bool(local_files),
                        "local_files": local_files,
                        "created_at": iso(r.created_at),
                        "evidence_id": f"media:monitor:{r.id}",
                    },
                ))

        if src in {"all", "collection"}:
            q_stmt = select(KeywordCollectionContent)
            if source_ids:
                q_stmt = q_stmt.where(KeywordCollectionContent.id.in_(source_ids["collection"]))
            if args.platform:
                q_stmt = q_stmt.where(KeywordCollectionContent.platform == args.platform)
            for r in s.exec(q_stmt.order_by(KeywordCollectionContent.id.desc()).limit(150)).all():
                mtype = "images" if r.media_type == "images" else "video"
                if args.media_type and mtype != args.media_type:
                    continue
                if int(r.like_count or 0) < args.min_likes:
                    continue
                if q_low and q_low not in f"{r.desc} {r.author_name} {r.keyword} {r.aweme_id} {r.local_path}".lower():
                    continue
                local_files = local_paths("collection", r)
                if args.local_only and not local_files:
                    continue
                ts = r.created_at.timestamp() if r.created_at else 0.0
                items.append((
                    ts,
                    {
                        "source_kind": "collection",
                        "source_id": r.id,
                        "job_id": r.job_id,
                        "platform": r.platform,
                        "media_type": mtype,
                        "title": redact((r.desc or "")[:180]),
                        "author_name": redact((r.author_name or "")[:80]),
                        "keyword": redact((r.keyword or "")[:60]),
                        "like_count": int(r.like_count or 0),
                        "comment_count": int(r.comment_count or 0),
                        "local_ready": bool(local_files),
                        "local_files": local_files,
                        "created_at": iso(r.created_at),
                        "evidence_id": f"media:collection:{r.id}",
                    },
                ))

        if src in {"all", "own"} and not args.local_only:
            stmt = scoped(select(AccountWork), AccountWork, args).where(AccountWork.like_count >= args.min_likes)
            if args.media_type:
                stmt = stmt.where(AccountWork.media_type == args.media_type)
            for r in s.exec(stmt.order_by(AccountWork.id.desc()).limit(150)):
                if q_low and q_low not in f"{r.desc} {r.item_id}".lower():
                    continue
                items.append((r.created_at.timestamp(), {
                    "source_kind": "own", "source_id": r.id, "platform": r.platform,
                    "media_type": r.media_type, "title": redact((r.desc or "")[:180]),
                    "like_count": r.like_count, "comment_count": r.comment_count,
                    "local_ready": False, "local_files": [], "created_at": iso(r.created_at),
                    "evidence_id": f"media:own:{r.id}",
                }))

        if src in {"all", "share"} and not args.min_likes:
            q_stmt = select(ShareDownloadRecord)
            if source_ids:
                q_stmt = q_stmt.where(ShareDownloadRecord.account_id == args.account_id)
            if args.platform:
                q_stmt = q_stmt.where(ShareDownloadRecord.platform == args.platform)
            for r in s.exec(q_stmt.order_by(ShareDownloadRecord.id.desc()).limit(120)).all():
                mtype = "images" if r.media_type in {"images", "image", "gallery"} else "video"
                if args.media_type and mtype != args.media_type:
                    continue
                if q_low and q_low not in f"{r.title} {r.author} {r.source_url} {r.files_json}".lower():
                    continue
                local_files = local_paths("share", r)
                if args.local_only and not local_files:
                    continue
                ts = r.created_at.timestamp() if r.created_at else 0.0
                items.append((
                    ts,
                    {
                        "source_kind": "share",
                        "source_id": r.id,
                        "platform": r.platform,
                        "media_type": mtype,
                        "title": redact((r.title or "")[:180]),
                        "author_name": redact((r.author or "")[:80]),
                        "local_ready": bool(local_files),
                        "local_files": local_files,
                        "created_at": iso(r.created_at),
                        "evidence_id": f"media:share:{r.id}",
                    },
                ))

        if src in {"all", "local"} and not source_ids and not args.min_likes:
            q_stmt = select(ContentTranscript).where(ContentTranscript.source_kind == "local")
            if args.platform:
                q_stmt = q_stmt.where(ContentTranscript.platform == args.platform)
            for r in s.exec(q_stmt.order_by(ContentTranscript.id.desc()).limit(100)).all():
                mtype = "images" if r.media_type == "images" else "video"
                if args.media_type and mtype != args.media_type:
                    continue
                if q_low and q_low not in f"{r.title} {r.polished_text} {r.local_media_path} {r.media_paths_json}".lower():
                    continue
                local_files = local_paths("local", r)
                if args.local_only and not local_files:
                    continue
                ts = r.created_at.timestamp() if r.created_at else 0.0
                items.append((
                    ts,
                    {
                        "source_kind": "local",
                        "source_id": r.id,
                        "platform": r.platform,
                        "media_type": mtype,
                        "title": redact((r.title or "")[:180]),
                        "local_ready": bool(local_files),
                        "local_files": local_files,
                        "created_at": iso(r.created_at),
                        "evidence_id": f"media:local:{r.id}",
                    },
                ))

        if src in {"all", "remix"} and not source_ids and not args.min_likes:
            q_stmt = select(RemixJob, RemixProject).join(RemixProject, RemixProject.id == RemixJob.project_id).where(
                RemixJob.status == "completed", RemixJob.job_kind.in_(("render_video", "render_carousel"))
            )
            if args.platform:
                q_stmt = q_stmt.where(RemixProject.target_platform == args.platform)
            for r, project in s.exec(q_stmt.order_by(RemixJob.id.desc()).limit(80)):
                mtype = "images" if getattr(r, "job_kind", "") == "render_carousel" else "video"
                if args.media_type and mtype != args.media_type:
                    continue
                title = project.title or f"二创成片 #{r.id}"
                if q_low and q_low not in f"{title} {r.output_paths_json}".lower():
                    continue
                local_files = local_paths("remix", r)
                if args.local_only and not local_files:
                    continue
                ts = r.created_at.timestamp() if getattr(r, "created_at", None) else 0.0
                items.append((
                    ts,
                    {
                        "source_kind": "remix",
                        "source_id": r.id,
                        "platform": project.target_platform,
                        "has_cover": bool(r.cover_path and Path(r.cover_path).is_file()),
                        "media_type": mtype,
                        "title": redact(title[:180]),
                        "local_ready": bool(local_files),
                        "local_files": local_files,
                        "created_at": iso(getattr(r, "created_at", None)),
                        "evidence_id": f"media:remix:{r.id}",
                    },
                ))

    items.sort(key=lambda pair: pair[0], reverse=True)
    out = [item for _, item in items[: args.limit]]
    return {
        "items": out,
        "truncated": len(items) > args.limit,
        "note": "local_files 可用于发布；除二创成品 remix 外，source_kind + source_id 可用于 create_transcript",
    }


def list_copywriting_presets(_args: CopywritingPresetsArgs, **_) -> dict:
    from ..ai_copywriting import all_presets

    presets = all_presets()
    return {
        "presets": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "style_prompt": p.style_prompt,
                "max_chars": p.max_chars,
                "language_mode": p.language_mode,
                "builtin": p.builtin,
            }
            for p in presets
        ],
        "note": "来自「AI 文案配置中心」的内置及自定义人设预设，可用于保持平台口吻一致",
    }


def list_feed_works(args: ListFeedWorksArgs, **_) -> dict:
    q_low = args.q.strip().lower()
    with get_session() as s:
        stmt = select(FeedWork)
        if args.account_id is not None:
            stmt = stmt.where(FeedWork.id.in_(select(FeedDiscovery.work_id).where(
                FeedDiscovery.account_id == args.account_id
            )))
        if args.platform:
            stmt = stmt.where(FeedWork.platform == args.platform)
        if args.media_type:
            stmt = stmt.where(FeedWork.media_type == args.media_type)
        if args.min_likes > 0:
            stmt = stmt.where(FeedWork.like_count >= args.min_likes)
        if args.sort == "likes":
            stmt = stmt.order_by(FeedWork.like_count.desc(), FeedWork.id.desc())
        else:
            stmt = stmt.order_by(FeedWork.id.desc())
        rows = s.exec(stmt.limit(200 if q_low else args.limit + 1)).all()
        if q_low:
            rows = [r for r in rows if q_low in f"{r.desc} {r.author_name} {r.item_id}".lower()]
        works = [
            dict(
                fields(
                    r,
                    "id platform item_id desc author_name media_type like_count comment_count "
                    "collect_count play_count source_url local_path download_status",
                ),
                evidence_id=f"feed:{r.id}",
            )
            for r in rows[: args.limit]
        ]
        return {
            "works": works,
            "truncated": len(rows) > args.limit,
            "note": "首页推荐流已发现作品；未主动刷新平台",
        }


def list_growth_alerts(args: ListGrowthAlertsArgs, **_) -> dict:
    since = datetime.utcnow() - timedelta(days=args.days)
    with get_session() as s:
        w_stmt = scoped(select(WorkGrowthWatch), WorkGrowthWatch, args).order_by(WorkGrowthWatch.id.desc())
        watches = s.exec(w_stmt.limit(30)).all()
        watch_ids = [w.id for w in watches if w.id is not None]
        a_stmt = select(WorkGrowthAlertLog).where(WorkGrowthAlertLog.created_at >= since)
        if args.platform:
            a_stmt = a_stmt.where(WorkGrowthAlertLog.platform == args.platform)
        if args.account_id is not None:
            if watch_ids:
                a_stmt = a_stmt.where(WorkGrowthAlertLog.watch_id.in_(watch_ids))
            else:
                a_stmt = a_stmt.where(WorkGrowthAlertLog.watch_id == -1)
        alerts = s.exec(
            a_stmt.order_by(WorkGrowthAlertLog.created_at.desc(), WorkGrowthAlertLog.id.desc()).limit(args.limit + 1)
        ).all()
        return {
            "watches": [
                dict(
                    fields(
                        w,
                        "id platform scope_kind account_id title alias enabled tracked_work_count alert_count last_scan_at last_error",
                    ),
                    evidence_id=f"task:growth_watches:{w.id}",
                )
                for w in watches
            ],
            "alerts": [
                dict(
                    fields(
                        a,
                        "id watch_id platform item_id work_title rule_label metric condition_type "
                        "threshold current_value delta_value rate_per_hour created_at",
                    ),
                    evidence_id=f"growth_alert:{a.id}",
                )
                for a in alerts[: args.limit]
            ],
            "truncated": len(alerts) > args.limit,
            "note": "作品播放/点赞增长预警与异常健康记录",
        }


def list_local_images(args: ListLocalImagesArgs, *, allowed_media_dirs=None, **_) -> dict:
    dirs = get_settings().local_media_dirs if allowed_media_dirs is None else allowed_media_dirs
    roots = default_media_roots(dirs)
    return list_images_in_roots(
        args.directory,
        allowed_roots=roots,
        q=args.q,
        media_type=args.media_type,
        limit=args.limit,
    )


def _resolve_vlm_route_for_tool(vlm_route: dict | None = None) -> dict | None:
    if vlm_route:
        return vlm_route
    try:
        from ..transcript.config import resolve_runtime_vision

        route = resolve_runtime_vision()
        if route and route.get("base_url") and route.get("model"):
            return route
    except Exception:
        pass
    cfg = get_settings()
    if cfg.base_url and cfg.model:
        return {
            "provider": cfg.provider,
            "base_url": cfg.base_url,
            "api_key": cfg.api_key,
            "api_path_mode": cfg.api_path_mode,
            "model": cfg.model,
            "output_token_parameter": cfg.output_token_parameter,
            "timeout": cfg.timeout_seconds,
            "proxy_mode": "direct",
            "proxy_url": "",
            "source_label": cfg.display_name or "AI 助手渠道",
        }
    return None


def _run_coro_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def inspect_local_image(
    args: InspectLocalImageArgs,
    *,
    allowed_media_dirs=None,
    extra_allowed_paths: set[Path] | None = None,
    vlm_route: dict | None = None,
    **_,
) -> dict:
    dirs = get_settings().local_media_dirs if allowed_media_dirs is None else allowed_media_dirs
    roots = default_media_roots(dirs)
    validated: list[dict] = []
    for raw in args.paths:
        validated.append(validate_local_image(raw, allowed_roots=roots, allowed_exact=extra_allowed_paths))

    visual_summary = ""
    visual_error = ""
    visual_model = ""
    if args.analyze_visual:
        route = _resolve_vlm_route_for_tool(vlm_route)
        if route:
            visual_model = str(route.get("model") or "")
            try:
                from ..transcript.asr import extract_visual_text_vlm

                uris = compress_attachments_to_data_uris(validated, max_images=len(validated))
                if uris:
                    title_hint = args.question.strip() or "请识别图片里的核心主体、场景氛围、关键文字与卖点，便于写社媒文案"
                    text, _usage = _run_coro_sync(
                        extract_visual_text_vlm(
                            uris,
                            platform=args.platform or "",
                            title=title_hint,
                            media_type="images",
                            route=route,
                        )
                    )
                    visual_summary = redact(text[:8000])
            except Exception as exc:
                visual_error = redact(str(exc))[:300]
        else:
            visual_error = "未配置可用视觉模型路由，仅返回图片文件元信息"

    return {
        "images": validated,
        "visual_model": visual_model,
        "visual_analysis": visual_summary,
        "visual_error": visual_error,
        "note": "已校验为合法本地图片文件；路径可直接用于 create_publish / create_matrix_publish",
    }


READ_TOOLS = {
    "list_accounts": (
        ListArgs,
        list_accounts,
        "查询本地账号状态、矩阵分组、职能角色(publish/crawler/hybrid)及可发布/可采集标识，不读取凭据或刷新平台。",
    ),
    "list_tasks": (
        ListArgs,
        list_tasks,
        "查询最近全部类型任务与监控状态（采集、发布、评论、动作、主页监控、评论监控、弹幕监控、推荐流、增长监控）。",
    ),
    "get_task": (
        TaskArgs,
        get_task,
        "读取指定任务证据、操作流水、账号风险事件和规则初步分类。",
    ),
    "get_metrics": (
        MetricsArgs,
        get_metrics,
        "计算本地任务统计、监控概览、已同步作品和账号快照，包含统计口径与数据缺口。",
    ),
    "get_risk_events": (
        ListArgs,
        get_risk_events,
        "读取范围内账号的风险事件；不解除风险状态。",
    ),
    "list_media_transcripts": (
        ListTranscriptsArgs,
        list_media_transcripts,
        "按平台、来源或关键词查询本地已提取的视频/图文文案与 AI 拆解摘要。",
    ),
    "get_media_transcript": (
        GetTranscriptArgs,
        get_media_transcript,
        "获取指定记录的完整逐字稿、画面 OCR 文字、时间戳分段、精校文案、AI 拆解结果及本地媒体路径。",
    ),
    "search_media_hub": (
        SearchMediaHubArgs,
        search_media_hub,
        "检索汇总预览库中的监控/采集/下载/本地上传/二创成片素材，返回点赞数与可直接用于发布或提文案的本地文件路径。",
    ),
    "list_copywriting_presets": (
        CopywritingPresetsArgs,
        list_copywriting_presets,
        "读取内置与自定义 AI 文案人设预设（如小红书种草、B站玩梗、海外社媒），用于按品牌口吻写文案。",
    ),
    "list_feed_works": (
        ListFeedWorksArgs,
        list_feed_works,
        "查询首页个性化推荐流已发现的作品列表，按点赞或时间排序，用于选题洞察。",
    ),
    "list_growth_alerts": (
        ListGrowthAlertsArgs,
        list_growth_alerts,
        "查询作品播放/点赞增长监控配置及近期爆款里程碑或 0 播异常预警记录。",
    ),
    "list_local_images": (
        ListLocalImagesArgs,
        list_local_images,
        "浏览 CreatorHub 默认素材目录及用户授权本地目录中的图片/视频文件（返回完整本地路径，供看图、看帧或 11 平台发布使用）。",
    ),
    "inspect_local_image": (
        InspectLocalImageArgs,
        inspect_local_image,
        "校验并读取 1–4 张授权目录或本轮附带的本地图片，返回尺寸信息并调用视觉模型识别画面与文字。",
    ),
}


def tool_definitions() -> list[dict]:
    return [
        {"name": name, "description": spec[2], "inputSchema": spec[0].model_json_schema()}
        for name, spec in READ_TOOLS.items()
    ]


def read_tool(
    name: str,
    arguments: dict,
    *,
    platform: str = "",
    account_id: int | None = None,
    allowed_media_dirs=None,
    extra_allowed_paths: set[Path] | None = None,
    vlm_route: dict | None = None,
) -> dict:
    if name not in READ_TOOLS:
        raise ValueError("未开放此工具")
    schema, handler, _ = READ_TOOLS[name]
    args = schema.model_validate(arguments)
    if platform and hasattr(args, "platform"):
        if args.platform and args.platform != platform:
            raise ValueError("工具平台超出本次选择范围")
        args.platform = platform
    if account_id is not None and hasattr(args, "account_id"):
        if args.account_id is not None and args.account_id != account_id:
            raise ValueError("工具账号超出本次选择范围")
        args.account_id = account_id
    return {
        "scope": {"platform": getattr(args, "platform", ""), "account_id": getattr(args, "account_id", None)},
        "observed_at": iso(datetime.utcnow()),
        **handler(
            args,
            allowed_media_dirs=allowed_media_dirs,
            extra_allowed_paths=extra_allowed_paths,
            vlm_route=vlm_route,
        ),
    }
