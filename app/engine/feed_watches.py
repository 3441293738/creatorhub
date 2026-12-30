"""十一平台「首页个性化推荐流」周期调度、九层风控自保、去重入库与本机微信被动捕获 Mixin。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import secrets
from typing import Any

from sqlalchemy import func
from sqlmodel import select

from app.account_lifecycle import AccountUnavailableError
from app.db import get_session
from app.engine.feed_fetch import (
    FeedFetchResult,
    NormalizedFeedItem,
    default_channel_for_platform,
    fetch_feed_items,
    get_feed_platform_spec,
    parse_channels_raw_feed_items,
)
from app.engine.monitor_helpers import _round_robin_by_account, log
from app.models import DouyinAccount, FeedCollectionTask, FeedDiscovery, FeedWork
from app.operations import record_account_operation
from app.progress_hub import progress_hub
from app.risk import OperationKind, RiskCategory, RiskController, _resolve_timezone, classify_platform_error
from app.services import thumb_cache


def _account_local_day(account: DouyinAccount | None, now: datetime) -> str:
    tz_id = str(getattr(account, "timezone_id", "") or "Asia/Shanghai")
    tz = _resolve_timezone(tz_id)
    return now.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%Y-%m-%d")


def _account_display_label(account: DouyinAccount | None, *, platform: str = "") -> str:
    if account is None:
        return "本机微信通道" if platform == "shipinhao" else "未绑定账号"
    return str(account.alias or account.nickname or account.douyin_id or f"账号 #{account.id}")


def _metrics_snapshot_json(item: NormalizedFeedItem) -> str:
    payload: dict[str, int] = {}
    for key in ("like_count", "comment_count", "collect_count", "share_count", "play_count"):
        val = getattr(item, key, None)
        if val is not None:
            payload[key] = int(val)
    return json.dumps(payload, ensure_ascii=False)


def ingest_feed_items(
    *,
    platform: str,
    items: list[NormalizedFeedItem],
    task_id: int = 0,
    account_id: int = 0,
    account_label: str = "",
    feed_channel: str = "recommend",
    capture_mode: str = "active",
    run_id: str = "",
    proxy: str = "",
) -> dict[str, Any]:
    """原子写入推荐流作品：按 (platform, item_id) 全局去重，同时完整保留每账号发现流水。"""
    if not items:
        return {"fetched": 0, "new_works": 0, "dedup_works": 0, "discoveries": 0}

    now = datetime.utcnow()
    batch_run_id = run_id or f"{platform}:{task_id}:{now.strftime('%Y%m%d%H%M%S')}:{secrets.token_hex(3)}"
    new_works = 0
    dedup_works = 0
    discoveries = 0
    covers_to_prewarm: list[str] = []

    with get_session() as s:
        seen_in_batch: set[str] = set()
        for idx, item in enumerate(items, start=1):
            iid = str(item.item_id or "").strip()
            if not iid or iid in seen_in_batch:
                continue
            seen_in_batch.add(iid)

            existing = s.exec(
                select(FeedWork).where(
                    FeedWork.platform == platform,
                    FeedWork.item_id == iid,
                )
            ).first()

            if existing is None:
                work = FeedWork(
                    platform=platform,
                    item_id=iid,
                    source_url=item.source_url or "",
                    desc=item.desc or "",
                    media_type=item.media_type or "video",
                    cover_url=item.cover_url or "",
                    author_id=item.author_id or "",
                    author_name=item.author_name or "",
                    author_avatar=item.author_avatar or "",
                    author_unique_id=item.author_unique_id or "",
                    publish_time=int(item.publish_time or 0),
                    duration=int(item.duration or 0),
                    like_count=item.like_count,
                    comment_count=item.comment_count,
                    collect_count=item.collect_count,
                    share_count=item.share_count,
                    play_count=item.play_count,
                    media_json=item.media_json or "[]",
                    xsec_token=item.xsec_token or "",
                    xsec_source=item.xsec_source or "",
                    object_nonce_id=item.object_nonce_id or "",
                    # 严格采下分离：入库默认 skipped，绝不自动下载全部推荐内容
                    download_status="skipped",
                    first_seen_at=now,
                    last_seen_at=now,
                    discovery_count=1,
                    distinct_account_count=1,
                    last_account_id=int(account_id or 0),
                )
                s.add(work)
                s.flush()
                new_works += 1
            else:
                work = existing
                dedup_works += 1
                if item.source_url and (not work.source_url or "xsec_token=" in item.source_url):
                    work.source_url = item.source_url
                if item.desc and (not work.desc or len(item.desc) > len(work.desc)):
                    work.desc = item.desc
                if item.cover_url:
                    work.cover_url = item.cover_url
                if item.author_id and not work.author_id:
                    work.author_id = item.author_id
                if item.author_name:
                    work.author_name = item.author_name
                if item.author_avatar:
                    work.author_avatar = item.author_avatar
                if item.author_unique_id and not work.author_unique_id:
                    work.author_unique_id = item.author_unique_id
                if item.publish_time and not work.publish_time:
                    work.publish_time = int(item.publish_time)
                if item.duration and not work.duration:
                    work.duration = int(item.duration)
                # 刷新最新可获取互动数据（仅覆盖非 None 值）
                for metric_key in ("like_count", "comment_count", "collect_count", "share_count", "play_count"):
                    fresh_val = getattr(item, metric_key, None)
                    if fresh_val is not None:
                        setattr(work, metric_key, fresh_val)
                # 刷新新鲜 xsec_token / object_nonce_id / media_json，绝不覆盖已下载的 local_path
                if item.xsec_token:
                    work.xsec_token = item.xsec_token
                    if item.xsec_source:
                        work.xsec_source = item.xsec_source
                if item.object_nonce_id:
                    work.object_nonce_id = item.object_nonce_id
                if item.media_json and item.media_json != "[]":
                    work.media_json = item.media_json
                work.last_seen_at = now
                work.discovery_count = int(work.discovery_count or 0) + 1
                if account_id:
                    work.last_account_id = int(account_id)
                s.add(work)

            # 写入分账号/分批次独立发现记录（同一批次内已去重；跨批次/跨账号完整保留）
            disc = FeedDiscovery(
                work_id=int(work.id or 0),
                task_id=int(task_id or 0),
                platform=platform,
                account_id=int(account_id or 0),
                account_label=account_label or ("本机微信通道" if platform == "shipinhao" else ""),
                run_id=batch_run_id,
                capture_mode=capture_mode,
                feed_channel=feed_channel or "recommend",
                position=idx,
                metrics_snapshot_json=_metrics_snapshot_json(item),
                discovered_at=now,
            )
            s.add(disc)
            s.flush()
            discoveries += 1

            # 重算该作品被多少个不同账号（或通道）发现
            distinct_cnt = int(
                s.exec(
                    select(func.count(func.distinct(FeedDiscovery.account_id))).where(
                        FeedDiscovery.work_id == work.id
                    )
                ).one()
                or 1
            )
            if work.distinct_account_count != distinct_cnt:
                work.distinct_account_count = distinct_cnt
                s.add(work)

            if item.cover_url:
                covers_to_prewarm.append(item.cover_url)

        if task_id:
            task = s.get(FeedCollectionTask, task_id)
            if task is not None:
                task.last_run_fetched = len(seen_in_batch)
                task.last_run_new = new_works
                task.total_discovered = int(task.total_discovered or 0) + discoveries
                task.last_success_at = now
                s.add(task)
        s.commit()

    if covers_to_prewarm:
        thumb_cache.schedule_thumb_prewarm(covers_to_prewarm[:40], platform=platform, proxy=proxy)

    return {
        "fetched": len(items),
        "new_works": new_works,
        "dedup_works": dedup_works,
        "discoveries": discoveries,
        "run_id": batch_run_id,
    }


def _should_auto_pause_feed_error(error: str, consecutive_failures: int) -> tuple[bool, str]:
    """判定是否触发自动暂停熔断：防登录失效、验证码/封控或连续失败在后台无限重试烧号。"""
    cat, sig = classify_platform_error(error)
    lowered = str(error or "").lower()
    if cat == RiskCategory.AUTH:
        return True, f"账号登录态失效（{sig}），任务已自动暂停以防异常请求，请重新登录后恢复"
    if RiskController._needs_manual_review(error, sig):
        return True, f"触发平台安全验证/风控限制（{sig}），任务已自动暂停，请先人工过验证再恢复"
    if "地区受限" in error or "/about" in lowered or "region" in sig:
        return True, "命中平台地区访问限制，任务已自动暂停，请更换合规住宅代理后恢复"
    if consecutive_failures >= 3:
        return True, f"连续 {consecutive_failures} 次采集失败，任务已自动暂停保护账号，请排查后恢复"
    return False, ""


class FeedWatchMixin:
    async def ingest_channels_passive_feed(
        self,
        raw_items: list[dict[str, Any]],
        *,
        api_url: str = "",
        page_url: str = "",
    ) -> dict[str, Any]:
        """接收本机桌面微信代理旁路捕获的视频号推荐流并去重落库（零主动发包风控）。"""
        _ = (api_url, page_url)
        items = parse_channels_raw_feed_items(raw_items, quality="highest")
        if not items:
            return {"ok": True, "fetched": 0, "new_works": 0}

        task_id = 0
        account_id = 0
        label = "本机微信通道"
        with get_session() as s:
            active_task = s.exec(
                select(FeedCollectionTask)
                .where(FeedCollectionTask.platform == "shipinhao")
                .where(FeedCollectionTask.enabled == True)  # noqa: E712
                .order_by(FeedCollectionTask.id.asc())
            ).first()
            if active_task is None:
                # 若尚未创建视频号推荐流任务，自动建立一条仅被动/手动任务以承接发现统计
                any_task = s.exec(
                    select(FeedCollectionTask)
                    .where(FeedCollectionTask.platform == "shipinhao")
                    .order_by(FeedCollectionTask.id.asc())
                ).first()
                if any_task is not None:
                    # 明确被用户暂停时不写入，尊重用户的暂停操作
                    return {"ok": True, "skipped": True, "reason": "视频号推荐流任务已暂停"}
                spec = get_feed_platform_spec("shipinhao")
                active_task = FeedCollectionTask(
                    platform="shipinhao",
                    account_id=0,
                    name="本机微信视频号推荐流",
                    feed_channel=default_channel_for_platform("shipinhao"),
                    schedule_mode="manual",
                    enabled=True,
                    interval_seconds=int(spec["default_interval_seconds"]),
                    max_items_per_run=int(spec["default_max_items"]),
                )
                s.add(active_task)
                s.commit()
                s.refresh(active_task)
            task_id = int(active_task.id or 0)
            account_id = int(active_task.account_id or 0)
            if account_id:
                acc = s.get(DouyinAccount, account_id)
                label = _account_display_label(acc, platform="shipinhao")
            else:
                label = active_task.name or "本机微信通道"

        stats = ingest_feed_items(
            platform="shipinhao",
            items=items,
            task_id=task_id,
            account_id=account_id,
            account_label=label,
            feed_channel="recommend",
            capture_mode="passive",
        )
        if task_id:
            with get_session() as s:
                row = s.get(FeedCollectionTask, task_id)
                if row is not None:
                    row.last_scan_at = datetime.utcnow()
                    row.last_error = ""
                    row.consecutive_failures = 0
                    row.auto_paused_reason = ""
                    s.add(row)
                    s.commit()
        log.info(
            "本机微信视频号被动捕获推荐流: fetched=%d new=%d dedup=%d",
            stats["fetched"], stats["new_works"], stats["dedup_works"],
        )
        return {"ok": True, **stats}

    async def _scan_feed_tasks(self) -> None:
        """周期扫描到期的定时推荐流任务（严格遵守平台下限、随机抖动、静默时段与账号互斥）。"""
        from app.services.login_sessions import has_active_open_browser

        now = datetime.utcnow()
        due: list[tuple[int, int | None]] = []
        with get_session() as s:
            tasks = s.exec(
                select(FeedCollectionTask)
                .where(FeedCollectionTask.enabled == True)  # noqa: E712
                .where(FeedCollectionTask.schedule_mode == "interval")
            ).all()
            for task in tasks:
                if task.id is None:
                    continue
                if task.next_allowed_at and task.next_allowed_at > now:
                    continue
                if self._periodic_due(task, "feed_task"):
                    due.append((int(task.id), task.account_id or None))
        if not due:
            return

        ordered = _round_robin_by_account(due)
        for tid, aid in ordered:
            if aid and (
                await has_active_open_browser(aid)
                or self.browser.lock_for(f"acc:{aid}").locked()
            ):
                continue
            # 串行节制调度，避免多平台推荐流同时爆发拉起过多浏览器实例
            await self.run_feed_task(tid, manual=False)

    async def run_feed_task(self, task_id: int, *, manual: bool = False) -> dict[str, Any]:
        """执行一次首页推荐流采集（内建九层风控自保与自动熔断机制）。"""
        key = f"feed:{task_id}"
        if key in self._inflight:
            return {"ok": True, "skipped": True, "reason": "该推荐流任务正在采集中"}
        self._inflight.add(key)
        now = datetime.utcnow()
        try:
            with get_session() as s:
                task = s.get(FeedCollectionTask, task_id)
                if not task:
                    return {"ok": False, "error": "推荐流采集任务不存在"}
                if not manual and not task.enabled:
                    return {"ok": True, "skipped": True, "reason": "任务已暂停"}
                spec = get_feed_platform_spec(task.platform)
                account = s.get(DouyinAccount, task.account_id) if task.account_id else None

                # 层 1：发布主号物理隔离（双层兜底拦截）
                if account is not None and str(account.account_role or "hybrid").strip().lower() == "publish":
                    msg = "该账号角色设为「发布主号 (publish)」，已物理禁止执行首页推荐流采集以防连坐主号"
                    task.enabled = False
                    task.auto_paused_reason = msg
                    task.last_error = msg
                    s.add(task)
                    s.commit()
                    return {"ok": False, "error": msg}

                if spec["requires_account"] or task.account_id:
                    if (
                        account is None
                        or account.platform != task.platform
                        or account.status != "active"
                        or (spec["requires_account"] and not (account.storage_state or account.cookie))
                    ):
                        msg = "所选账号不存在、登录态已失效或平台不匹配，请重新登录后再恢复"
                        task.enabled = False
                        task.auto_paused_reason = msg
                        task.last_error = msg
                        s.add(task)
                        s.commit()
                        return {"ok": False, "error": msg}

                # 层 2：手动触发最小冷却防连点
                manual_cd = int(spec["manual_cooldown_seconds"])
                if manual and task.last_manual_run_at:
                    elapsed = (now - task.last_manual_run_at).total_seconds()
                    if elapsed < manual_cd:
                        wait_sec = max(1, int(manual_cd - elapsed))
                        return {
                            "ok": False,
                            "skipped": True,
                            "error": f"为防平台风控，{spec['label']}手动采集需间隔 {manual_cd} 秒，请 {wait_sec} 秒后再试",
                        }

                # 层 3：单账号/任务每日主动运行配额硬顶
                today = _account_local_day(account, now)
                daily_cap = int(spec["daily_run_cap"])
                used_today = int(task.daily_run_count or 0) if task.daily_run_date == today else 0
                if used_today >= daily_cap:
                    msg = f"今日已达 {spec['label']} 推荐流安全采集上限（{daily_cap} 次/日），次日自动重置以保护账号"
                    task.blocked_reason = msg
                    task.blocked_signal = "daily_feed_cap"
                    task.blocked_at = now
                    s.add(task)
                    s.commit()
                    return {"ok": False, "skipped": True, "error": msg}

                # 层 4：代理健康硬前置校验
                if account is not None and self._proxy_bad(account):
                    msg = "所选账号绑定代理异常（不可用/鉴权失败/被封禁），已中止本次采集以保护账号"
                    task.last_error = msg
                    task.blocked_reason = msg
                    task.blocked_signal = "proxy_bad"
                    task.blocked_at = now
                    s.add(task)
                    s.commit()
                    return {"ok": False, "error": msg}

                task_snap = FeedCollectionTask.model_validate(task)
                acc_snap = DouyinAccount.model_validate(account) if account is not None else None
                account_id = int(account.id or 0) if account is not None else 0

            # 正在手动打开该账号独立浏览器窗口时直接提示先关窗，避免在 acc:<id> Profile 锁上无限卡死
            if account_id:
                from app.services.login_sessions import has_active_open_browser
                if await has_active_open_browser(account_id):
                    return {
                        "ok": False if manual else True,
                        "skipped": True,
                        "error": "该账号的独立浏览器窗口正在打开中，请先关闭该窗口（关窗会自动保存登录态）后再点击「立即采集」" if manual else "",
                        "reason": "账号浏览器窗口正在打开中",
                    }

            # 层 5：全局 RiskController READ_HEAVY 预检（含静默时段、冷却、人工核验锁）
            if account_id:
                decision = self.risk.preflight(account_id, OperationKind.READ_HEAVY)
                if not decision.allowed:
                    with get_session() as s:
                        row = s.get(FeedCollectionTask, task_id)
                        if row is not None:
                            row.blocked_reason = decision.reason
                            row.blocked_signal = decision.signal
                            row.blocked_at = now
                            row.next_allowed_at = decision.next_allowed_at
                            if decision.signal in {"manual_review_required", "auth_required"}:
                                row.enabled = False
                                row.auto_paused_reason = decision.reason
                            s.add(row)
                            s.commit()
                    return {
                        "ok": False if manual else True,
                        "skipped": True,
                        "error": decision.reason if manual else "",
                        "reason": decision.reason,
                        "next_allowed_at": decision.next_allowed_at.isoformat() if decision.next_allowed_at else None,
                    }

            title = task_snap.name or f"{spec['label']} · {_account_display_label(acc_snap, platform=task_snap.platform)}"
            progress_hub.upsert(
                f"feed:{task_id}",
                category="feed",
                title=f"推荐流采集 · {title}"[:120],
                platform=task_snap.platform,
                account_id=account_id or None,
                source_tab="feed-collections",
                status="running",
                phase="queued",
                phase_label=f"正在排队等待 {spec['label']} 通道空闲",
                detail=spec["transport_label"],
                determinate=False,
                extra={"task_id": task_id},
            )

            try:
                # 层 6：全链路账号 + 同出口 IP 串行互斥锁
                async with self._operation_guard(account_id or None, OperationKind.READ_HEAVY, fallback_key=key):
                    if account_id:
                        decision2 = self.risk.preflight(account_id, OperationKind.READ_HEAVY)
                        if not decision2.allowed:
                            progress_hub.upsert(
                                f"feed:{task_id}",
                                immediate=True,
                                status="skipped",
                                phase="blocked",
                                phase_label="等待风控冷却",
                                detail=decision2.reason,
                            )
                            return {"ok": True, "skipped": True, "reason": decision2.reason}

                    progress_hub.upsert(
                        f"feed:{task_id}",
                        immediate=True,
                        status="running",
                        phase="fetching",
                        phase_label=f"正在采集 {spec['label']} 首页推荐流",
                        detail=spec["transport_label"],
                    )

                    # 计入当日运行次数（哪怕后续遇到平台拒绝也计次，防反复撞风控）
                    run_at = datetime.utcnow()
                    with get_session() as s:
                        row = s.get(FeedCollectionTask, task_id)
                        if row is not None:
                            row.last_scan_at = run_at
                            if manual:
                                row.last_manual_run_at = run_at
                            cur_day = _account_local_day(acc_snap, run_at)
                            if row.daily_run_date == cur_day:
                                row.daily_run_count = int(row.daily_run_count or 0) + 1
                            else:
                                row.daily_run_date = cur_day
                                row.daily_run_count = 1
                            s.add(row)
                            s.commit()

                    try:
                        res = await asyncio.wait_for(
                            fetch_feed_items(self, task_snap, acc_snap),
                            timeout=150.0,
                        )
                    except asyncio.TimeoutError:
                        res = FeedFetchResult(
                            items=[],
                            source=spec["transport"],
                            error=f"{spec['label']}推荐流采集超时（>150s），请检查网络/代理或稍后重试",
                        )

                    # 视频号本机微信被动模式提示：不算错误、不计风控失败
                    if res.hint and not res.items and not res.error:
                        with get_session() as s:
                            row = s.get(FeedCollectionTask, task_id)
                            if row is not None:
                                row.last_error = ""
                                row.consecutive_failures = 0
                                self._clear_row_block(row)
                                s.add(row)
                                s.commit()
                        progress_hub.upsert(
                            f"feed:{task_id}",
                            immediate=True,
                            status="completed",
                            phase="completed",
                            phase_label="本机微信被动捕获就绪",
                            detail=res.hint,
                        )
                        return {"ok": True, "fetched": 0, "new_works": 0, "hint": res.hint, "source": res.source}

                    # 有抓到内容时先入库去重（即使末页触发风控也保住本轮已得数据）
                    ingest_stats = {"fetched": 0, "new_works": 0, "dedup_works": 0, "discoveries": 0}
                    if res.items:
                        ingest_stats = ingest_feed_items(
                            platform=task_snap.platform,
                            items=res.items,
                            task_id=task_id,
                            account_id=account_id,
                            account_label=_account_display_label(acc_snap, platform=task_snap.platform),
                            feed_channel=task_snap.feed_channel,
                            capture_mode="active",
                            proxy=str(getattr(acc_snap, "proxy", "") or ""),
                        )

                    if res.error:
                        # 层 7：记录风控失败 + 自动熔断暂停检测
                        fail_decision = None
                        if account_id:
                            fail_decision = self.risk.record_failure(
                                account_id,
                                OperationKind.READ_HEAVY,
                                res.error,
                                verification_url=str(getattr(res, "verification_url", "") or ""),
                            )
                        auto_paused = False
                        auto_reason = ""
                        with get_session() as s:
                            row = s.get(FeedCollectionTask, task_id)
                            if row is not None:
                                row.last_error = str(res.error)[:500]
                                row.consecutive_failures = int(row.consecutive_failures or 0) + 1
                                auto_paused, auto_reason = _should_auto_pause_feed_error(
                                    res.error, row.consecutive_failures
                                )
                                if fail_decision and fail_decision.next_allowed_at:
                                    row.next_allowed_at = fail_decision.next_allowed_at
                                    row.blocked_reason = str(res.error)[:240]
                                    row.blocked_signal = fail_decision.signal
                                    row.blocked_at = datetime.utcnow()
                                if auto_paused:
                                    row.enabled = False
                                    row.auto_paused_reason = auto_reason
                                s.add(row)
                                s.commit()
                        record_account_operation(
                            platform=task_snap.platform,
                            account_id=account_id,
                            task_type="feed_collection",
                            task_id=str(task_id),
                            action="auto_paused" if auto_paused else "failed",
                            status="failed",
                            target=title,
                            channel=res.source,
                            detail=auto_reason or res.error,
                        )
                        progress_hub.upsert(
                            f"feed:{task_id}",
                            immediate=True,
                            status="failed",
                            phase="failed",
                            phase_label="已自动暂停保护账号" if auto_paused else "推荐流采集受阻",
                            detail=auto_reason or res.error,
                            error=res.error,
                        )
                        return {
                            "ok": False,
                            "error": auto_reason or res.error,
                            "raw_error": res.error,
                            "auto_paused": auto_paused,
                            "source": res.source,
                            **ingest_stats,
                        }

                    # 成功闭环
                    if account_id:
                        self.risk.record_success(account_id, OperationKind.READ_HEAVY)
                        self._stamp_active(account_id)
                    with get_session() as s:
                        row = s.get(FeedCollectionTask, task_id)
                        if row is not None:
                            row.last_error = ""
                            row.consecutive_failures = 0
                            row.auto_paused_reason = ""
                            self._clear_row_block(row)
                            s.add(row)
                            s.commit()
                    record_account_operation(
                        platform=task_snap.platform,
                        account_id=account_id,
                        task_type="feed_collection",
                        task_id=str(task_id),
                        action="collected",
                        status="done",
                        target=title,
                        channel=res.source,
                        detail=f"采集 {ingest_stats['fetched']} 条，新增 {ingest_stats['new_works']}，去重 {ingest_stats['dedup_works']}",
                    )
                    progress_hub.upsert(
                        f"feed:{task_id}",
                        immediate=True,
                        status="completed",
                        phase="completed",
                        phase_label="采集完成",
                        detail=f"共 {ingest_stats['fetched']} 条（新增 {ingest_stats['new_works']} / 去重 {ingest_stats['dedup_works']}）",
                    )
                    return {"ok": True, "source": res.source, **ingest_stats}
            except AccountUnavailableError as exc:
                with get_session() as s:
                    row = s.get(FeedCollectionTask, task_id)
                    if row is not None:
                        row.enabled = False
                        row.auto_paused_reason = str(exc)
                        row.last_error = str(exc)
                        s.add(row)
                        s.commit()
                progress_hub.upsert(
                    f"feed:{task_id}",
                    immediate=True,
                    status="failed",
                    phase="failed",
                    phase_label="账号不可用",
                    error=str(exc),
                )
                return {"ok": False, "error": str(exc)}
            except Exception as exc:
                err_msg = f"推荐流采集异常: {exc!r}"
                if account_id:
                    self.risk.record_failure(
                        account_id,
                        OperationKind.READ_HEAVY,
                        err_msg,
                        verification_url=str(getattr(exc, "verification_url", "") or ""),
                    )
                with get_session() as s:
                    row = s.get(FeedCollectionTask, task_id)
                    if row is not None:
                        row.last_error = err_msg[:500]
                        row.consecutive_failures = int(row.consecutive_failures or 0) + 1
                        auto_paused, auto_reason = _should_auto_pause_feed_error(err_msg, row.consecutive_failures)
                        if auto_paused:
                            row.enabled = False
                            row.auto_paused_reason = auto_reason
                        s.add(row)
                        s.commit()
                progress_hub.upsert(
                    f"feed:{task_id}",
                    immediate=True,
                    status="failed",
                    phase="failed",
                    phase_label="采集异常",
                    error=err_msg,
                )
                log.warning("推荐流任务 #%s 异常: %s", task_id, exc)
                return {"ok": False, "error": err_msg}
        finally:
            self._inflight.discard(key)
