"""十一平台「首页个性化推荐流采集」任务管理、筛选去重列表、分账号发现记录与延迟批量下载接口。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, or_
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.engine.cadence import row_deadline
from app.engine.feed_fetch import (
    FEED_PLATFORM_SPECS,
    FEED_PLATFORMS,
    default_channel_for_platform,
    get_feed_platform_spec,
)
from app.engine.feed_insights import compute_feed_insights, work_signal_summary
from app.engine.feed_watches import _account_display_label, _account_local_day
from app.models import (
    AccountRiskState,
    DouyinAccount,
    FeedCollectionTask,
    FeedDiscovery,
    FeedWork,
    WorkGrowthRule,
    WorkGrowthWatch,
)
from app.reporting import build_feed_works_report
from app.progress_hub import progress_hub
from app.risk import network_key
from app.scheduling import utc_iso
from app.services import contents as contents_service
from app.services import download_paths as download_paths_service
from app.services import metadata as metadata_service
from app.services import share_downloads as share_downloads_service
from app.services import thumb_cache

router = APIRouter()

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


class FeedTaskCreateIn(BaseModel):
    platform: str = "douyin"
    account_id: int | None = None
    name: str = ""
    feed_channel: str = ""
    schedule_mode: str = ""
    enabled: bool = True
    interval_seconds: int | None = None
    max_items_per_run: int | None = None
    download_dir: str = ""
    video_quality: str = "highest"


class FeedTaskUpdateIn(BaseModel):
    name: str | None = None
    schedule_mode: str | None = None
    enabled: bool | None = None
    interval_seconds: int | None = None
    max_items_per_run: int | None = None
    download_dir: str | None = None
    video_quality: str | None = None


class FeedBatchDownloadIn(BaseModel):
    work_ids: list[int] = PydanticField(default_factory=list)
    download_dir: str = ""
    video_quality: str = ""


class FeedBatchDeleteIn(BaseModel):
    work_ids: list[int] = PydanticField(default_factory=list)
    with_file: bool = False


def _validate_feed_task_config(
    platform: str,
    *,
    feed_channel: str,
    schedule_mode: str,
    interval_seconds: int | None,
    max_items_per_run: int | None,
    download_dir: str,
    video_quality: str,
) -> dict[str, Any]:
    pf = str(platform or "").strip().lower()
    if pf not in FEED_PLATFORM_SPECS:
        raise HTTPException(400, f"不支持的推荐流采集平台: {platform}")
    spec = FEED_PLATFORM_SPECS[pf]
    allowed_channels = {c["value"] for c in spec["channels"]}
    ch = str(feed_channel or "").strip().lower() or default_channel_for_platform(pf)
    if ch not in allowed_channels:
        raise HTTPException(400, f"{spec['label']} 不支持该推荐流频道: {ch}")

    smode = str(schedule_mode or "").strip().lower() or str(spec["default_schedule_mode"])
    if smode not in {"manual", "interval"}:
        raise HTTPException(400, "采集模式须为 manual（仅手动）或 interval（定时）")

    min_iv = int(spec["min_interval_seconds"])
    iv = int(interval_seconds) if interval_seconds is not None else int(spec["default_interval_seconds"])
    if iv < min_iv:
        raise HTTPException(
            400,
            f"为防止触发 {spec['label']} 平台风控及洗偏账号画像，定时采集间隔不能低于 {min_iv // 60} 分钟（{min_iv} 秒）",
        )
    if iv > 86400 * 7:
        raise HTTPException(400, "定时采集间隔不能超过 7 天")

    max_cap = int(spec["max_items_cap"])
    max_items = int(max_items_per_run) if max_items_per_run is not None else int(spec["default_max_items"])
    if not 5 <= max_items <= max_cap:
        raise HTTPException(400, f"{spec['label']} 单次采集数量须在 5~{max_cap} 条之间（受平台风控硬顶保护）")

    quality = str(video_quality or "highest").strip() or "highest"
    if quality not in metadata_service.QUALITY_CHOICES:
        raise HTTPException(400, f"画质取值无效: {quality}")

    try:
        clean_dir, _ = download_paths_service.ensure_writable_download_dir(
            download_dir, allow_empty=True, collapse_default=False
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {
        "platform": pf,
        "feed_channel": ch,
        "schedule_mode": smode,
        "interval_seconds": iv,
        "max_items_per_run": max_items,
        "download_dir": clean_dir,
        "video_quality": quality,
    }


def _resolve_feed_account(session, *, platform: str, account_id: int | None) -> tuple[int, DouyinAccount | None]:
    spec = get_feed_platform_spec(platform)
    aid = int(account_id or 0)
    account = session.get(DouyinAccount, aid) if aid else None

    if account is not None and str(account.account_role or "hybrid").strip().lower() == "publish":
        raise HTTPException(
            400,
            "该账号角色设为「发布主号 (publish)」，已物理禁止执行首页推荐流采集以免连坐主号；请改用「仅采集号 (crawler)」或「混合号 (hybrid)」",
        )

    if spec["requires_account"]:
        if (
            account is None
            or account.platform != platform
            or account.status != "active"
            or not (account.storage_state or account.cookie)
        ):
            raise HTTPException(400, "所选账号不存在、登录态失效或与当前平台不匹配")
        return int(account.id or 0), account

    # 视频号：支持 0 = 本机桌面微信通道，也允许标记归属某个视频号（仍由本机微信执行）
    if account is not None and account.platform != platform:
        raise HTTPException(400, "所选账号与当前平台不匹配")
    return (int(account.id or 0), account) if account is not None else (0, None)


def _task_dict(
    task: FeedCollectionTask,
    account: DouyinAccount | None = None,
    risk_state: AccountRiskState | None = None,
) -> dict[str, Any]:
    spec = FEED_PLATFORM_SPECS.get(task.platform, {})
    now = datetime.utcnow()
    today = _account_local_day(account, now)
    used_today = int(task.daily_run_count or 0) if task.daily_run_date == today else 0
    daily_cap = int(spec.get("daily_run_cap") or 12)
    next_auto = row_deadline(task, app_runtime.cfg, kind="feed_task") if app_runtime.cfg else None
    cooldown_until = None
    manual_review = False
    account_risk_reason = ""
    saved_verify_url = ""
    if risk_state is not None:
        if risk_state.cooldown_until and risk_state.cooldown_until > now:
            cooldown_until = risk_state.cooldown_until
        manual_review = bool(risk_state.manual_review_required)
        account_risk_reason = str(getattr(risk_state, "last_risk_reason", "") or "").strip()
        if manual_review or cooldown_until:
            from app.risk import sanitize_verification_url
            saved_verify_url = sanitize_verification_url(
                task.platform,
                str(getattr(risk_state, "verification_url", "") or ""),
            )
    return {
        "id": task.id,
        "platform": task.platform,
        "platform_label": spec.get("label", task.platform),
        "account_id": task.account_id,
        "account_label": _account_display_label(account, platform=task.platform),
        "account_avatar": getattr(account, "avatar", "") if account else "",
        "account_role": getattr(account, "account_role", "") if account else ("local_wechat" if task.platform == "shipinhao" else ""),
        "account_status": (
            (str(account.status or "active") if (account is not None and account.platform == task.platform) else "missing")
            if task.account_id
            else ""
        ),
        "proxy_status": getattr(account, "proxy_status", "") if account else "",
        "has_proxy": bool(getattr(account, "proxy", "")) if account else False,
        "name": task.name or f"{spec.get('label', task.platform)} · {_account_display_label(account, platform=task.platform)}",
        "feed_channel": task.feed_channel,
        "schedule_mode": task.schedule_mode,
        "enabled": bool(task.enabled),
        "interval_seconds": int(task.interval_seconds or 3600),
        "max_items_per_run": int(task.max_items_per_run or 20),
        "download_dir": task.download_dir or "",
        "video_quality": task.video_quality or "highest",
        "last_scan_at": utc_iso(task.last_scan_at),
        "last_success_at": utc_iso(task.last_success_at),
        "last_manual_run_at": utc_iso(task.last_manual_run_at),
        "next_auto_run_at": utc_iso(next_auto),
        "last_run_fetched": int(task.last_run_fetched or 0),
        "last_run_new": int(task.last_run_new or 0),
        "total_discovered": int(task.total_discovered or 0),
        "daily_run_used": used_today,
        "daily_run_cap": daily_cap,
        "daily_run_remaining": max(0, daily_cap - used_today),
        "consecutive_failures": int(task.consecutive_failures or 0),
        "auto_paused_reason": task.auto_paused_reason or "",
        "last_error": task.last_error or "",
        "blocked_reason": task.blocked_reason or "",
        "blocked_signal": task.blocked_signal or "",
        "next_allowed_at": utc_iso(task.next_allowed_at or cooldown_until),
        "manual_review_required": manual_review,
        "account_risk_reason": account_risk_reason,
        "verify_url": saved_verify_url or spec.get("verify_url", ""),
        "risk_level": spec.get("risk_level", "medium"),
        "risk_label": spec.get("risk_label", ""),
        "transport_label": spec.get("transport_label", ""),
        "created_at": utc_iso(task.created_at),
    }


def _local_media_paths(work: FeedWork) -> list[Path]:
    raw = str(work.local_path or "").strip()
    if not raw:
        return []
    p = Path(raw)
    if p.is_file():
        # 图集首图落盘时同目录可能包含 _0, _1, ...
        if work.media_type == "images" and p.parent.is_dir():
            prefix = f"{work.item_id}_"
            siblings = sorted(
                child for child in p.parent.iterdir()
                if child.is_file() and child.name.startswith(prefix) and child.suffix.lower() in _IMAGE_EXTS
            )
            if siblings:
                return siblings
        return [p]
    if p.is_dir():
        return sorted(
            child for child in p.iterdir()
            if child.is_file() and child.suffix.lower() in (_IMAGE_EXTS | _VIDEO_EXTS)
        )
    return []


def _work_dict(
    work: FeedWork,
    discovered_accounts: list[dict[str, Any]] | None = None,
    *,
    tracked_growth_watch_id: int | None = None,
    signal_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    local_paths = _local_media_paths(work)
    has_local = bool(local_paths)
    has_cover = bool(thumb_cache.find_work_local_cover(work.local_path, work.item_id) or work.cover_url)
    sig = signal_meta if signal_meta is not None else work_signal_summary(work, time.time())
    return {
        "id": work.id,
        "platform": work.platform,
        "platform_label": FEED_PLATFORM_SPECS.get(work.platform, {}).get("label", work.platform),
        "item_id": work.item_id,
        "source_url": work.source_url,
        "desc": work.desc,
        "media_type": work.media_type,
        "cover_url": f"/api/feed-works/{work.id}/cover" if has_cover else "",
        "raw_cover_url": work.cover_url or "",
        "author_id": work.author_id,
        "author_name": work.author_name,
        "author_avatar": (
            thumb_cache.local_thumb_api_url(work.author_avatar, platform=work.platform)
            if work.author_avatar else ""
        ),
        "publish_time": int(work.publish_time or 0),
        "duration": int(work.duration or 0),
        "like_count": work.like_count,
        "comment_count": work.comment_count,
        "collect_count": work.collect_count,
        "share_count": work.share_count,
        "play_count": work.play_count if (work.play_count or 0) > 0 else None,
        "download_status": work.download_status,
        "local_path": work.local_path if has_local else "",
        "has_local_media": has_local,
        "download_error": work.download_error or "",
        "quality": work.quality or "",
        "first_seen_at": utc_iso(work.first_seen_at),
        "last_seen_at": utc_iso(work.last_seen_at),
        "discovery_count": int(work.discovery_count or 1),
        "distinct_account_count": int(work.distinct_account_count or 1),
        "last_account_id": int(work.last_account_id or 0),
        "discovered_accounts": discovered_accounts or [],
        "tracked_growth_watch_id": tracked_growth_watch_id,
        "breakout_score": sig.get("breakout_score", 0),
        "collect_ratio": sig.get("collect_ratio", 0),
        "comment_ratio": sig.get("comment_ratio", 0),
        "signals": sig.get("signals", []),
    }


@router.get("/api/feed-tasks/capabilities")
async def feed_task_capabilities():
    """返回全部 11 平台的首页推荐流风控规格、视频号本机微信通道状态及同出口关联提醒。"""
    proxy_state = await asyncio.to_thread(app_runtime.channels_proxy.status)
    shared_exit_warnings: list[dict[str, Any]] = []
    with get_session() as s:
        tasks = s.exec(select(FeedCollectionTask).where(FeedCollectionTask.enabled == True)).all()  # noqa: E712
        by_exit: dict[tuple[str, str], list[str]] = {}
        for t in tasks:
            if not t.account_id:
                continue
            acc = s.get(DouyinAccount, t.account_id)
            if acc is None:
                continue
            ek = network_key(acc.proxy, getattr(acc, "exit_ip", ""))
            by_exit.setdefault((t.platform, ek), []).append(_account_display_label(acc, platform=t.platform))
        for (pf, ek), names in by_exit.items():
            if len(names) >= 2:
                shared_exit_warnings.append({
                    "platform": pf,
                    "platform_label": FEED_PLATFORM_SPECS.get(pf, {}).get("label", pf),
                    "exit_label": "本机直连" if ek == "direct" else "同一代理出口",
                    "accounts": names,
                })

    ready_pages_list = [
        p for p in (proxy_state.get("pages") or [])
        if isinstance(p, dict) and p.get("ready")
    ]
    has_recommend_protocol = any(
        isinstance(p.get("capabilities"), dict)
        and any(
            p["capabilities"].get(cap)
            for cap in ("finderPcFlow", "finderGetRecommend", "finderStream")
        )
        for p in ready_pages_list
    )

    return {
        "platforms": list(FEED_PLATFORM_SPECS.values()),
        "channels_proxy": {
            "running": bool(proxy_state.get("running")),
            "state": proxy_state.get("state", "stopped"),
            "ready_pages": int(proxy_state.get("ready_pages") or 0),
            "connected_pages": int(proxy_state.get("connected_pages") or 0),
            "has_recommend_protocol": has_recommend_protocol,
            "passive_feed_batches": int(proxy_state.get("passive_feed_batches") or 0),
            "passive_feed_items": int(proxy_state.get("passive_feed_items") or 0),
            "last_passive_feed_at": proxy_state.get("last_passive_feed_at") or 0,
            "bridge_entry_url": proxy_state.get("bridge_entry_url") or "",
        },
        "shared_exit_warnings": shared_exit_warnings,
    }


@router.get("/api/feed-tasks/summary")
async def feed_summary(platform: str = ""):
    pf = str(platform or "").strip().lower()
    if pf == "all":
        pf = ""
    with get_session() as s:
        t_filters = [FeedCollectionTask.platform == pf] if pf in FEED_PLATFORM_SPECS else []
        w_filters = [FeedWork.platform == pf] if pf in FEED_PLATFORM_SPECS else []
        d_filters = [FeedDiscovery.platform == pf] if pf in FEED_PLATFORM_SPECS else []
        task_total = int(s.exec(select(func.count(FeedCollectionTask.id)).where(*t_filters)).one() or 0)
        task_active = int(
            s.exec(
                select(func.count(FeedCollectionTask.id)).where(*t_filters, FeedCollectionTask.enabled == True)  # noqa: E712
            ).one() or 0
        )
        task_paused_risk = int(
            s.exec(
                select(func.count(FeedCollectionTask.id)).where(
                    *t_filters,
                    FeedCollectionTask.enabled == False,  # noqa: E712
                    FeedCollectionTask.auto_paused_reason != "",
                )
            ).one() or 0
        )
        work_total = int(s.exec(select(func.count(FeedWork.id)).where(*w_filters)).one() or 0)
        multi_acc_works = int(
            s.exec(
                select(func.count(FeedWork.id)).where(*w_filters, FeedWork.distinct_account_count >= 2)
            ).one() or 0
        )
        downloaded_works = int(
            s.exec(
                select(func.count(FeedWork.id)).where(*w_filters, FeedWork.download_status == "done")
            ).one() or 0
        )
        discovery_total = int(s.exec(select(func.count(FeedDiscovery.id)).where(*d_filters)).one() or 0)
    return {
        "task_total": task_total,
        "task_active": task_active,
        "task_paused_risk": task_paused_risk,
        "work_total": work_total,
        "multi_account_works": multi_acc_works,
        "downloaded_works": downloaded_works,
        "discovery_total": discovery_total,
    }


@router.get("/api/feed-tasks")
async def list_feed_tasks(
    platform: str = "",
    page: int | None = None,
    page_size: int = 20,
):
    pf = str(platform or "").strip().lower()
    if pf == "all":
        pf = ""
    with get_session() as s:
        stmt = select(FeedCollectionTask).order_by(FeedCollectionTask.id.desc())
        if pf in FEED_PLATFORM_SPECS:
            stmt = stmt.where(FeedCollectionTask.platform == pf)
        if page is not None:
            safe_page = max(1, int(page or 1))
            safe_size = max(1, min(100, int(page_size or 20)))
            count_stmt = select(func.count(FeedCollectionTask.id))
            if pf in FEED_PLATFORM_SPECS:
                count_stmt = count_stmt.where(FeedCollectionTask.platform == pf)
            total = int(s.exec(count_stmt).one() or 0)
            pages = max(1, (total + safe_size - 1) // safe_size)
            safe_page = min(safe_page, pages)
            tasks = s.exec(stmt.offset((safe_page - 1) * safe_size).limit(safe_size)).all()
        else:
            tasks = s.exec(stmt).all()
            safe_page, safe_size, total, pages = 1, max(1, len(tasks)), len(tasks), 1
        acc_ids = {int(t.account_id) for t in tasks if t.account_id}
        acc_map = {
            int(a.id): a
            for a in s.exec(select(DouyinAccount).where(DouyinAccount.id.in_(acc_ids))).all()
        } if acc_ids else {}
        risk_map = {
            int(r.account_id): r
            for r in s.exec(select(AccountRiskState).where(AccountRiskState.account_id.in_(acc_ids))).all()
        } if acc_ids else {}
        items = [_task_dict(t, acc_map.get(t.account_id), risk_map.get(t.account_id)) for t in tasks]
        if page is not None:
            return {
                "items": items,
                "page": safe_page,
                "page_size": safe_size,
                "total": total,
                "pages": pages,
                "has_prev": safe_page > 1,
                "has_next": safe_page < pages,
            }
        return items


@router.post("/api/feed-tasks")
async def create_feed_task(body: FeedTaskCreateIn):
    cfg = _validate_feed_task_config(
        body.platform,
        feed_channel=body.feed_channel,
        schedule_mode=body.schedule_mode,
        interval_seconds=body.interval_seconds,
        max_items_per_run=body.max_items_per_run,
        download_dir=body.download_dir,
        video_quality=body.video_quality,
    )
    with get_session() as s:
        acc_id, account = _resolve_feed_account(s, platform=cfg["platform"], account_id=body.account_id)
        dup = s.exec(
            select(FeedCollectionTask).where(
                FeedCollectionTask.platform == cfg["platform"],
                FeedCollectionTask.account_id == acc_id,
                FeedCollectionTask.feed_channel == cfg["feed_channel"],
            )
        ).first()
        if dup is not None:
            raise HTTPException(409, "该账号已存在同频道的首页推荐流任务，请直接编辑或恢复已有任务")
        spec = FEED_PLATFORM_SPECS[cfg["platform"]]
        name = str(body.name or "").strip() or f"{spec['label']} · {_account_display_label(account, platform=cfg['platform'])}"
        task = FeedCollectionTask(
            platform=cfg["platform"],
            account_id=acc_id,
            name=name[:120],
            feed_channel=cfg["feed_channel"],
            schedule_mode=cfg["schedule_mode"],
            enabled=bool(body.enabled),
            interval_seconds=cfg["interval_seconds"],
            max_items_per_run=cfg["max_items_per_run"],
            download_dir=cfg["download_dir"],
            video_quality=cfg["video_quality"],
        )
        s.add(task)
        s.commit()
        s.refresh(task)
        risk_state = s.get(AccountRiskState, acc_id) if acc_id else None
        return _task_dict(task, account, risk_state)


def _ensure_feed_task_account_active(s, task: FeedCollectionTask, *, action: str) -> None:
    spec = FEED_PLATFORM_SPECS.get(task.platform, {})
    if task.account_id:
        acc = s.get(DouyinAccount, task.account_id)
        if not acc or acc.platform != task.platform or acc.status != "active":
            raise HTTPException(
                400,
                f"绑定账号不存在或登录态已失效，无法{action}；请先在「账号矩阵」重新登录",
            )
    elif spec.get("requires_account"):
        raise HTTPException(
            400,
            f"该平台推荐流任务必须绑定有效登录账号，无法{action}",
        )


@router.patch("/api/feed-tasks/{task_id}")
async def update_feed_task(task_id: int, body: FeedTaskUpdateIn):
    with get_session() as s:
        task = s.get(FeedCollectionTask, task_id)
        if not task:
            raise HTTPException(404, "推荐流任务不存在")
        cfg = _validate_feed_task_config(
            task.platform,
            feed_channel=task.feed_channel,
            schedule_mode=body.schedule_mode if body.schedule_mode is not None else task.schedule_mode,
            interval_seconds=body.interval_seconds if body.interval_seconds is not None else task.interval_seconds,
            max_items_per_run=body.max_items_per_run if body.max_items_per_run is not None else task.max_items_per_run,
            download_dir=body.download_dir if body.download_dir is not None else task.download_dir,
            video_quality=body.video_quality if body.video_quality is not None else task.video_quality,
        )
        if body.name is not None:
            task.name = str(body.name).strip()[:120]
        task.schedule_mode = cfg["schedule_mode"]
        task.interval_seconds = cfg["interval_seconds"]
        task.max_items_per_run = cfg["max_items_per_run"]
        task.download_dir = cfg["download_dir"]
        task.video_quality = cfg["video_quality"]
        if body.enabled is not None:
            if body.enabled:
                _ensure_feed_task_account_active(s, task, action="启用推荐流任务")
            task.enabled = bool(body.enabled)
            if task.enabled:
                task.auto_paused_reason = ""
                task.consecutive_failures = 0
                task.blocked_reason = ""
                task.blocked_signal = ""
                task.next_allowed_at = None
        s.add(task)
        s.commit()
        s.refresh(task)
        acc = s.get(DouyinAccount, task.account_id) if task.account_id else None
        risk_state = s.get(AccountRiskState, task.account_id) if task.account_id else None
        return _task_dict(task, acc, risk_state)


@router.post("/api/feed-tasks/{task_id}/toggle")
async def toggle_feed_task(task_id: int):
    """暂停或恢复推荐流采集任务（恢复时清除自动风控暂停标记并重置连败计数）。"""
    with get_session() as s:
        task = s.get(FeedCollectionTask, task_id)
        if not task:
            raise HTTPException(404, "推荐流任务不存在")
        task.enabled = not bool(task.enabled)
        if task.enabled:
            _ensure_feed_task_account_active(s, task, action="恢复推荐流任务")
            risk_state_check = s.get(AccountRiskState, task.account_id) if task.account_id else None
            if risk_state_check is not None and risk_state_check.manual_review_required:
                detail = str(getattr(risk_state_check, "last_risk_reason", "") or "").strip()
                msg = "该账号在「风控中心」仍处于人工核验锁定，请先在账号浏览器处理并在风控中心解除锁定后再恢复"
                if detail:
                    msg = f"{msg}（原记录：{detail[:160]}）"
                raise HTTPException(409, msg)
            task.auto_paused_reason = ""
            task.consecutive_failures = 0
            task.blocked_reason = ""
            task.blocked_signal = ""
            task.next_allowed_at = None
        s.add(task)
        s.commit()
        s.refresh(task)
        acc = s.get(DouyinAccount, task.account_id) if task.account_id else None
        risk_state = s.get(AccountRiskState, task.account_id) if task.account_id else None
        return _task_dict(task, acc, risk_state)


@router.delete("/api/feed-tasks/{task_id}")
async def delete_feed_task(task_id: int):
    with get_session() as s:
        task = s.get(FeedCollectionTask, task_id)
        if not task:
            progress_hub.remove(f"feed_task_run:{task_id}")
            raise HTTPException(404, "推荐流任务不存在")
        s.delete(task)
        s.commit()
    progress_hub.remove(f"feed_task_run:{task_id}")
    return {"ok": True}


@router.post("/api/feed-tasks/{task_id}/run")
async def run_feed_task_now(task_id: int, async_mode: bool = False):
    if app_runtime.engine is None:
        raise HTTPException(503, "后台调度引擎未就绪")
    with get_session() as s:
        task = s.get(FeedCollectionTask, task_id)
        if task is None:
            raise HTTPException(404, "推荐流任务不存在")
        _ensure_feed_task_account_active(s, task, action="立即采集")
        label = str(task.name or f"推荐流 #{task_id}")
        platform = str(task.platform or "")
        account_id = task.account_id
    if not async_mode:
        return await app_runtime.engine.run_feed_task(task_id, manual=True)

    task_key = f"feed_task_run:{task_id}"
    if f"feed:{task_id}" in getattr(app_runtime.engine, "_inflight", set()):
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }

    progress_hub.upsert(
        task_key,
        immediate=True,
        category="feed_scan",
        title=f"推荐流采集 · {label}"[:120],
        platform=platform,
        account_id=account_id,
        source_tab="feed-collections",
        status="running",
        phase="scanning",
        phase_label="正在后台拉取个性化推荐流…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"task_id": task_id},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.run_feed_task(task_id, manual=True)
            if not isinstance(res, dict):
                res = {"ok": True}
            err = str(res.get("error") or "")
            fetched = int(res.get("fetched") or 0)
            new_works = int(res.get("new_works") or 0)
            dedup_works = int(res.get("dedup_works") or 0)
            hint = str(res.get("hint") or "").strip()
            if res.get("skipped") and not fetched:
                phase_label = str(res.get("reason") or hint or "本轮推荐流采集已延后")
                st = "skipped"
            elif (not res.get("ok") or err) and not fetched:
                phase_label = "推荐流采集未成功"
                st = "failed"
            else:
                phase_label = (
                    hint
                    if (hint and not fetched)
                    else f"完成 · 获取 {fetched} 条（新增 {new_works}，去重 {dedup_works}）"
                )
                st = "completed"
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="feed_scan",
                title=f"推荐流采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="feed-collections",
                status=st,
                phase=st,
                phase_label=phase_label,
                error=err[:400],
                determinate=(st == "completed"),
                percent=100.0 if st == "completed" else None,
                cancelable=False,
                extra={"task_id": task_id, "result": res},
            )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="feed_scan",
                title=f"推荐流采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="feed-collections",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="feed_scan",
                title=f"推荐流采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="feed-collections",
                status="failed",
                phase="failed",
                phase_label="推荐流采集失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"task_id": task_id},
            )

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


def _filtered_works_stmt(
    *,
    platform: str = "",
    task_id: int | None = None,
    account_id: int | None = None,
    group_name: str = "",
    preset: str = "",
    q: str = "",
    media_type: str = "",
    download_status: str = "",
    min_likes: int = 0,
    min_accounts: int = 0,
    captured_from: datetime | None = None,
    captured_before: datetime | None = None,
):
    filters: list[Any] = []
    pf = str(platform or "").strip().lower()
    if pf in FEED_PLATFORM_SPECS:
        filters.append(FeedWork.platform == pf)
    if media_type in {"video", "images", "text"}:
        filters.append(FeedWork.media_type == media_type)
    if download_status in {"skipped", "pending", "downloading", "done", "failed"}:
        filters.append(FeedWork.download_status == download_status)
    if min_likes > 0:
        filters.append(FeedWork.like_count >= int(min_likes))
    if min_accounts >= 2:
        filters.append(FeedWork.distinct_account_count >= int(min_accounts))
    if captured_from is not None:
        filters.append(FeedWork.last_seen_at >= captured_from)
    if captured_before is not None:
        filters.append(FeedWork.last_seen_at <= captured_before)

    preset_key = str(preset or "").strip().lower()
    if preset_key == "fresh_72h":
        cutoff_ts = int(time.time() - 72 * 3600)
        filters.append(FeedWork.publish_time >= cutoff_ts)
    elif preset_key == "high_collect":
        filters.append(FeedWork.like_count >= 50)
        filters.append(FeedWork.collect_count >= 20)
        filters.append((FeedWork.collect_count * 100) >= (FeedWork.like_count * 15))
    elif preset_key == "high_discuss":
        filters.append(FeedWork.like_count >= 50)
        filters.append(FeedWork.comment_count >= 20)
        filters.append((FeedWork.comment_count * 1000) >= (FeedWork.like_count * 25))
    elif preset_key == "multi_account":
        filters.append(FeedWork.distinct_account_count >= 2)

    if task_id is not None and int(task_id) > 0:
        sub = select(FeedDiscovery.work_id).where(FeedDiscovery.task_id == int(task_id))
        filters.append(FeedWork.id.in_(sub))
    if account_id is not None and int(account_id) >= 0:
        sub = select(FeedDiscovery.work_id).where(FeedDiscovery.account_id == int(account_id))
        filters.append(FeedWork.id.in_(sub))
    gname = str(group_name or "").strip()
    if gname:
        if gname == "__ungrouped__":
            ungrouped_aids = select(DouyinAccount.id).where(
                or_(DouyinAccount.group_name == "", DouyinAccount.group_name.is_(None))
            )
            sub_g = select(FeedDiscovery.work_id).where(
                or_(FeedDiscovery.account_id == 0, FeedDiscovery.account_id.in_(ungrouped_aids))
            )
            filters.append(FeedWork.id.in_(sub_g))
        else:
            grouped_aids = select(DouyinAccount.id).where(DouyinAccount.group_name == gname)
            sub_g = select(FeedDiscovery.work_id).where(FeedDiscovery.account_id.in_(grouped_aids))
            filters.append(FeedWork.id.in_(sub_g))

    terms = contents_service._content_search_terms(q)
    if terms:
        clauses = []
        for term in terms:
            lowered = term.lower()
            clauses.append(func.lower(FeedWork.desc).contains(lowered, autoescape=True))
            clauses.append(func.lower(FeedWork.author_name).contains(lowered, autoescape=True))
            clauses.append(func.lower(FeedWork.item_id).contains(lowered, autoescape=True))
        filters.append(or_(*clauses))
    return filters


def _sort_clauses(sort: str):
    key = str(sort or "last_seen_desc").strip().lower()
    if key == "first_seen_desc":
        return (FeedWork.first_seen_at.desc(), FeedWork.id.desc())
    if key == "like_desc":
        return (func.coalesce(FeedWork.like_count, -1).desc(), FeedWork.last_seen_at.desc())
    if key == "collect_desc":
        return (func.coalesce(FeedWork.collect_count, -1).desc(), FeedWork.last_seen_at.desc())
    if key == "comment_desc":
        return (func.coalesce(FeedWork.comment_count, -1).desc(), FeedWork.last_seen_at.desc())
    if key == "accounts_desc":
        return (FeedWork.distinct_account_count.desc(), FeedWork.discovery_count.desc(), FeedWork.last_seen_at.desc())
    if key == "publish_desc":
        return (FeedWork.publish_time.desc(), FeedWork.last_seen_at.desc())
    return (FeedWork.last_seen_at.desc(), FeedWork.id.desc())


@router.get("/api/feed-works/insights")
async def feed_works_insights(
    platform: str = "",
    account_id: int | None = None,
    group_name: str = "",
    days: int = 0,
    sort_topics: str = "score",
    limit_topics: int = 24,
    limit_breakouts: int = 12,
):
    """纯本地零风控推荐流选题洞察：话题/关键词效率榜、黑马作品信号、多账号推流画像与重合矩阵。"""
    return await asyncio.to_thread(
        compute_feed_insights,
        platform=platform,
        account_id=account_id,
        group_name=group_name,
        days=days,
        sort_topics=sort_topics,
        limit_topics=max(6, min(60, int(limit_topics or 24))),
        limit_breakouts=max(4, min(30, int(limit_breakouts or 12))),
    )


@router.get("/api/feed-works")
async def list_feed_works(
    platform: str = "",
    task_id: int | None = None,
    account_id: int | None = None,
    group_name: str = "",
    preset: str = "",
    q: str = "",
    media_type: str = "",
    download_status: str = "",
    min_likes: int = 0,
    min_accounts: int = 0,
    sort: str = "last_seen_desc",
    page: int = 1,
    page_size: int = 24,
    captured_from: datetime | None = None,
    captured_before: datetime | None = None,
):
    page = max(1, int(page or 1))
    page_size = max(1, min(100, int(page_size or 24)))
    filters = _filtered_works_stmt(
        platform=platform,
        task_id=task_id,
        account_id=account_id,
        group_name=group_name,
        preset=preset,
        q=q,
        media_type=media_type,
        download_status=download_status,
        min_likes=min_likes,
        min_accounts=min_accounts,
        captured_from=captured_from,
        captured_before=captured_before,
    )
    now_ts = time.time()
    with get_session() as s:
        total = int(s.exec(select(func.count(FeedWork.id)).where(*filters)).one() or 0)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = s.exec(
            select(FeedWork)
            .where(*filters)
            .order_by(*_sort_clauses(sort))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        wids = [int(w.id) for w in rows if w.id is not None]
        disc_by_work: dict[int, list[dict[str, Any]]] = {}
        tracked_watch_map: dict[tuple[str, str], int] = {}
        if wids:
            discs = s.exec(
                select(FeedDiscovery)
                .where(FeedDiscovery.work_id.in_(wids))
                .order_by(FeedDiscovery.discovered_at.desc())
            ).all()
            seen_pairs: set[tuple[int, int]] = set()
            for d in discs:
                pair = (int(d.work_id), int(d.account_id))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                disc_by_work.setdefault(int(d.work_id), []).append({
                    "account_id": int(d.account_id or 0),
                    "account_label": d.account_label or ("本机微信通道" if d.platform == "shipinhao" else f"账号 #{d.account_id}"),
                    "capture_mode": d.capture_mode,
                    "discovered_at": utc_iso(d.discovered_at),
                })
            iids = list({str(w.item_id) for w in rows if w.item_id})
            if iids:
                gws = s.exec(
                    select(WorkGrowthWatch)
                    .where(WorkGrowthWatch.scope_kind == "work")
                    .where(WorkGrowthWatch.target_id_ref.in_(iids))
                ).all()
                for gw in gws:
                    if gw.id is not None and gw.target_id_ref:
                        tracked_watch_map[(str(gw.platform), str(gw.target_id_ref))] = int(gw.id)
        return {
            "items": [
                _work_dict(
                    w,
                    disc_by_work.get(int(w.id or 0), []),
                    tracked_growth_watch_id=tracked_watch_map.get((str(w.platform), str(w.item_id))),
                    signal_meta=work_signal_summary(w, now_ts),
                )
                for w in rows
            ],
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
            "has_prev": page > 1,
            "has_next": page < pages,
        }


@router.post("/api/feed-works/{work_id}/track-growth")
async def track_feed_work_growth(work_id: int):
    """一键将首页推荐流发现的高潜作品转入「作品增长监控」，持续追踪点赞/评论/收藏增速。"""
    with get_session() as s:
        work = s.get(FeedWork, work_id)
        if not work:
            raise HTTPException(404, "推荐流作品不存在")

        existing = s.exec(
            select(WorkGrowthWatch)
            .where(WorkGrowthWatch.platform == work.platform)
            .where(WorkGrowthWatch.scope_kind == "work")
            .where(WorkGrowthWatch.target_id_ref == work.item_id)
        ).first()
        if existing is not None:
            return {
                "ok": True,
                "already_exists": True,
                "watch_id": existing.id,
                "message": "该作品已在「作品增长监控」追踪中",
            }

        # 优先复用发现该作品的采集/混合账号（绝不动用发布主号）
        picked_acc: DouyinAccount | None = None
        if work.last_account_id:
            cand = s.get(DouyinAccount, work.last_account_id)
            if (
                cand is not None
                and cand.platform == work.platform
                and cand.status == "active"
                and str(cand.account_role or "hybrid").strip().lower() != "publish"
            ):
                picked_acc = cand
        if picked_acc is None and work.platform != "shipinhao":
            cands = s.exec(
                select(DouyinAccount)
                .where(DouyinAccount.platform == work.platform)
                .where(DouyinAccount.status == "active")
                .order_by(DouyinAccount.id.asc())
            ).all()
            for cand in cands:
                if str(cand.account_role or "hybrid").strip().lower() != "publish":
                    picked_acc = cand
                    break

        watch = WorkGrowthWatch(
            platform=work.platform,
            scope_kind="work",
            account_id=(picked_acc.id if picked_acc else None),
            target_url=work.source_url or "",
            target_id_ref=work.item_id,
            xsec_token=work.xsec_token or "",
            object_nonce_id=work.object_nonce_id or "",
            author_unique_id=work.author_unique_id or "",
            title=(work.desc or work.item_id)[:120],
            avatar=work.cover_url or "",
            alias="",
            group_name=(picked_acc.group_name if picked_acc else "") or "推荐流黑马",
            tags=json.dumps(["首页推荐流"], ensure_ascii=False),
            interval_seconds=3600,
            enabled=True,
            notify_enabled=True,
            repeat_interval_seconds=3600,
        )
        s.add(watch)
        s.commit()
        s.refresh(watch)

        # 自动配一条温和起步的每小时点赞增速预警规则（用户可随时在作品增长监控内调整）
        base_likes = max(0, int(work.like_count or 0))
        rate_threshold = float(max(200, min(5000, int(round(base_likes * 0.04 / 100.0) * 100) or 300)))
        rule = WorkGrowthRule(
            watch_id=int(watch.id),
            name="起量增速预警",
            metric="like_count",
            condition_type="rate_per_hour",
            threshold=rate_threshold,
            window_minutes=60,
            once_per_work=False,
            enabled=True,
        )
        s.add(rule)
        s.commit()
        return {
            "ok": True,
            "already_exists": False,
            "watch_id": watch.id,
            "message": f"已转入「作品增长监控」（每小时追踪，赞增速 ≥ {int(rate_threshold)}/时 预警）",
        }


@router.get("/api/feed-works/{work_id}/discoveries")
async def list_feed_work_discoveries(
    work_id: int,
    page: int = 1,
    page_size: int = 20,
):
    safe_page = max(1, int(page or 1))
    safe_size = max(1, min(100, int(page_size or 20)))
    with get_session() as s:
        work = s.get(FeedWork, work_id)
        if not work:
            raise HTTPException(404, "推荐流作品不存在")
        total = int(
            s.exec(select(func.count(FeedDiscovery.id)).where(FeedDiscovery.work_id == work_id)).one() or 0
        )
        pages = max(1, (total + safe_size - 1) // safe_size)
        safe_page = min(safe_page, pages)
        rows = s.exec(
            select(FeedDiscovery)
            .where(FeedDiscovery.work_id == work_id)
            .order_by(FeedDiscovery.discovered_at.desc(), FeedDiscovery.id.desc())
            .offset((safe_page - 1) * safe_size)
            .limit(safe_size)
        ).all()
        items = []
        for d in rows:
            try:
                metrics = json.loads(d.metrics_snapshot_json or "{}")
            except Exception:
                metrics = {}
            items.append({
                "id": d.id,
                "task_id": d.task_id,
                "platform": d.platform,
                "account_id": d.account_id,
                "account_label": d.account_label or ("本机微信通道" if d.platform == "shipinhao" else f"账号 #{d.account_id}"),
                "capture_mode": d.capture_mode,
                "feed_channel": d.feed_channel,
                "position": int(d.position or 0),
                "run_id": d.run_id,
                "metrics": metrics,
                "discovered_at": utc_iso(d.discovered_at),
            })
        return {
            "work": _work_dict(work),
            "discoveries": items,
            "page": safe_page,
            "page_size": safe_size,
            "total": total,
            "pages": pages,
            "has_prev": safe_page > 1,
            "has_next": safe_page < pages,
        }


@router.api_route("/api/feed-works/{work_id}/cover", methods=["GET", "HEAD"])
async def feed_work_cover(work_id: int):
    with get_session() as s:
        row = s.get(FeedWork, work_id)
        if not row:
            raise HTTPException(404, "作品不存在")
        local_path, item_id, raw_cover, pf = row.local_path, row.item_id, row.cover_url, row.platform
    local_cover = thumb_cache.find_work_local_cover(local_path, item_id)
    if local_cover is not None:
        return thumb_cache.file_thumb_response(local_cover)
    if raw_cover:
        return await thumb_cache.serve_cached_thumb(raw_cover, platform=pf)
    raise HTTPException(404, "封面不存在")


@router.get("/api/feed-works/{work_id}/media")
async def feed_work_media(work_id: int):
    with get_session() as s:
        row = s.get(FeedWork, work_id)
        if not row:
            raise HTTPException(404, "作品不存在")
        local_paths = _local_media_paths(row)
        local_medias = [
            {
                "kind": "image" if p.suffix.lower() in _IMAGE_EXTS else "video",
                "url": f"/api/feed-works/{work_id}/local-media/{idx}",
            }
            for idx, p in enumerate(local_paths)
        ]
        try:
            remote_raw = json.loads(row.media_json or "[]")
        except Exception:
            remote_raw = []
        playable_remote = [
            {
                "kind": str(m.get("kind") or "video"),
                "url": (
                    thumb_cache.local_thumb_api_url(str(m.get("url") or ""), platform=row.platform)
                    if m.get("kind") == "image"
                    else str(m.get("url") or "")
                ),
            }
            for m in (remote_raw if isinstance(remote_raw, list) else [])
            if isinstance(m, dict) and m.get("url") and not m.get("decode_key")
        ]
        medias = local_medias if local_medias else playable_remote
        local_video = next((m for m in local_medias if m["kind"] == "video"), None)
        return {
            "id": row.id,
            "platform": row.platform,
            "desc": row.desc,
            "media_type": row.media_type,
            "cover_url": f"/api/feed-works/{work_id}/cover" if row.cover_url or local_paths else "",
            "local_path": row.local_path,
            "local_url": local_video["url"] if local_video else "",
            "medias": medias,
            "source_url": row.source_url,
        }


@router.api_route("/api/feed-works/{work_id}/local-media/{media_index}", methods=["GET", "HEAD"])
async def feed_work_local_media(work_id: int, media_index: int):
    with get_session() as s:
        row = s.get(FeedWork, work_id)
        if not row:
            raise HTTPException(404, "作品不存在")
        paths = _local_media_paths(row)
    if media_index < 0 or media_index >= len(paths):
        raise HTTPException(404, "本地媒体不存在")
    return FileResponse(paths[media_index])


@router.post("/api/feed-works/{work_id}/reveal")
async def reveal_feed_work(work_id: int, request: Request):
    share_downloads_service._require_local_client(request)
    with get_session() as s:
        row = s.get(FeedWork, work_id)
        if not row or not row.local_path:
            raise HTTPException(404, "作品尚未下载到本地")
        target = Path(row.local_path)
    if not target.exists():
        raise HTTPException(404, "本地文件已不存在")
    await asyncio.to_thread(share_downloads_service._open_in_file_manager, target)
    return {"ok": True}


@router.post("/api/feed-works/{work_id}/download")
async def download_feed_work(work_id: int):
    if app_runtime.engine is None:
        raise HTTPException(503, "后台下载引擎未就绪")
    with get_session() as s:
        if s.get(FeedWork, work_id) is None:
            raise HTTPException(404, "推荐流作品不存在")
    return app_runtime.engine.enqueue_feed_work_downloads([work_id])


@router.post("/api/feed-works/batch-download")
async def batch_download_feed_works(body: FeedBatchDownloadIn):
    if app_runtime.engine is None:
        raise HTTPException(503, "后台下载引擎未就绪")
    ids = [int(x) for x in (body.work_ids or []) if int(x or 0) > 0]
    if not ids:
        raise HTTPException(400, "请先勾选至少一条推荐流作品")
    if len(ids) > 100:
        raise HTTPException(400, "为保护账号免受批量补拉风控，单次批量下载最多勾选 100 条作品")
    try:
        clean_dir, _ = download_paths_service.ensure_writable_download_dir(
            body.download_dir, allow_empty=True, collapse_default=False
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return app_runtime.engine.enqueue_feed_work_downloads(
        ids,
        download_dir=clean_dir,
        video_quality=body.video_quality,
    )


def _delete_work_rows(session, work_ids: list[int], *, with_file: bool) -> int:
    deleted = 0
    for wid in work_ids:
        row = session.get(FeedWork, wid)
        if not row:
            continue
        if with_file and row.local_path:
            for p in _local_media_paths(row):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        for disc in session.exec(select(FeedDiscovery).where(FeedDiscovery.work_id == wid)).all():
            session.delete(disc)
        session.delete(row)
        deleted += 1
    session.commit()
    return deleted


@router.delete("/api/feed-works/{work_id}")
async def delete_feed_work(work_id: int, with_file: bool = False):
    with get_session() as s:
        if s.get(FeedWork, work_id) is None:
            raise HTTPException(404, "推荐流作品不存在")
        _delete_work_rows(s, [work_id], with_file=with_file)
    return {"ok": True}


@router.post("/api/feed-works/batch-delete")
async def batch_delete_feed_works(body: FeedBatchDeleteIn):
    ids = [int(x) for x in (body.work_ids or []) if int(x or 0) > 0]
    if not ids:
        raise HTTPException(400, "请先勾选要删除的记录")
    with get_session() as s:
        deleted = _delete_work_rows(s, ids, with_file=bool(body.with_file))
    return {"ok": True, "deleted": deleted}


@router.get("/api/feed-works/export.xlsx")
async def export_feed_works_xlsx(
    platform: str = "",
    task_id: int | None = None,
    account_id: int | None = None,
    group_name: str = "",
    preset: str = "",
    q: str = "",
    media_type: str = "",
    download_status: str = "",
    min_likes: int = 0,
    min_accounts: int = 0,
    sort: str = "last_seen_desc",
    captured_from: datetime | None = None,
    captured_before: datetime | None = None,
):
    filters = _filtered_works_stmt(
        platform=platform,
        task_id=task_id,
        account_id=account_id,
        group_name=group_name,
        preset=preset,
        q=q,
        media_type=media_type,
        download_status=download_status,
        min_likes=min_likes,
        min_accounts=min_accounts,
        captured_from=captured_from,
        captured_before=captured_before,
    )
    with get_session() as s:
        works = s.exec(
            select(FeedWork).where(*filters).order_by(*_sort_clauses(sort)).limit(5000)
        ).all()
        wids = [int(w.id) for w in works if w.id is not None]
        discoveries = (
            s.exec(
                select(FeedDiscovery)
                .where(FeedDiscovery.work_id.in_(wids))
                .order_by(FeedDiscovery.discovered_at.desc())
                .limit(20000)
            ).all()
            if wids
            else []
        )
        works_copy = [FeedWork.model_validate(w) for w in works]
        discs_copy = [FeedDiscovery.model_validate(d) for d in discoveries]

    labels = {k: v["label"] for k, v in FEED_PLATFORM_SPECS.items()}
    data = await asyncio.to_thread(
        build_feed_works_report,
        works_copy,
        discs_copy,
        platform_labels=labels,
    )
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pf_tag = platform if platform in FEED_PLATFORM_SPECS else "all"
    filename = f"creatorhub_feed_{pf_tag}_{stamp}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
