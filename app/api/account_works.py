"""本账号作品同步、作品级评论/弹幕同步、统计快照及海外小红书作品管理接口。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlmodel import select

from app import runtime as app_runtime
from app.browser import fetch_account_works, fetch_douyin_account_works_api
from app.db import get_session
from app.models import AccountStatSnapshot, AccountWork, CommentRecord, DanmakuRecord, DouyinAccount, FollowEdge
from app.progress_hub import progress_hub
from app.platforms.bilibili import BilibiliClient
from app.platforms.douyin import cookie_from_state as douyin_cookie_from_state
from app.platforms.douyin.open_cli import (
    DouyinOpenCliClient,
    find_douyin_open_cli,
    read_account_cli_meta,
)
from app.platforms.facebook import FacebookClient
from app.platforms.instagram import InstagramClient
from app.platforms.rednote import delete_rednote_work, update_rednote_visibility
from app.platforms.tiktok import TikTokNativeClient, extract_tiktok_author_stats
from app.platforms.youtube import YouTubeClient
from app.risk import OperationKind, RiskCategory, classify_platform_error
from app.services import account_profiles as account_profiles_service
from app.services import thumb_cache
from app.services import watch_records as watch_records_service
from app.services.session_keepalive import persist_refreshed_session
from app.transport_matrix import douyin_client_environment, resolve_transport

router = APIRouter()


# ─────────── 本账号管理:作品 ───────────
def _work_dict(w: AccountWork) -> dict:
    return {
        "id": w.id, "platform": w.platform, "account_id": w.account_id,
        "item_id": w.item_id, "desc": w.desc, "media_type": w.media_type,
        "cover_url": thumb_cache.local_thumb_api_url(w.cover_url, platform=w.platform),
        "remote_cover_url": w.cover_url or "",
        "create_time": w.create_time,
        "like_count": w.like_count, "comment_count": w.comment_count,
        "collect_count": w.collect_count, "share_count": w.share_count,
        "play_count": w.play_count, "status": w.status,
        "fetched_at": w.fetched_at.isoformat() if w.fetched_at else None,
    }


@router.get("/api/account-works")
async def list_account_works(account_id: int, limit: int = 1000):
    limit = max(1, min(int(limit or 1000), 2000))
    with get_session() as s:
        q = (select(AccountWork).where(AccountWork.account_id == account_id)
             .order_by(AccountWork.create_time.desc()).limit(limit))
        return [_work_dict(w) for w in s.exec(q).all()]


@router.post("/api/accounts/{account_id}/works/sync")
async def sync_account_works(account_id: int, async_mode: bool = False):
    """打开账号自己的主页,拦截抓取本账号已发布作品,落库(upsert)。"""
    if app_runtime.engine is None:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        if acc.status == "invalid":
            raise HTTPException(400, "账号登录态已失效")
        if app_runtime.engine._proxy_bad(acc):
            raise HTTPException(400, "账号代理不可用")
        acc_label = str(acc.nickname or acc.douyin_id or f"账号 #{account_id}")
        platform = acc.platform
        uid = (
            acc.douyin_id if platform == "tiktok"
            else (acc.douyin_id or acc.sec_uid or acc.uid) if platform == "twitter"
            else (acc.sec_uid or acc.uid or acc.douyin_id) if platform in {"instagram", "facebook", "youtube"}
            else acc.sec_uid
        ) or ""
        transport = (
            resolve_transport(app_runtime.cfg, platform, "account_works", acc)
            if platform in {"douyin", "bilibili", "rednote", "instagram", "twitter", "facebook", "youtube"}
            else None
        )
        effective_mode = (
            transport["effective_mode"]
            if transport
            else (
                str(getattr(app_runtime.cfg.engine, "tiktok_read_mode", "native") or "native").lower()
                if platform == "tiktok"
                else "browser"
            )
        )
        if app_runtime.browser is None and effective_mode in {"browser"}:
            raise HTTPException(503, "浏览器未就绪")
        if app_runtime.browser is None and effective_mode in {"hybrid", "auto"} and platform not in {"bilibili", "rednote", "instagram", "facebook", "youtube", "tiktok"}:
            raise HTTPException(503, "浏览器未就绪")
        identity = (
            None
            if platform in {"douyin", "bilibili", "rednote", "instagram", "facebook", "youtube"} and effective_mode == "api"
            else (
                app_runtime.browser.identity_for(acc)
                if callable(getattr(app_runtime.browser, "identity_for", None))
                else None
            )
        )
        direct_ua = account_profiles_service._direct_request_ua(
            identity if identity is not None else acc)
        direct_environment = douyin_client_environment(
            identity if identity is not None else acc)
        source = "api" if effective_mode in {"api", "native"} else "browser"
        tk_author_stats: dict = {}
        tk_state = (acc.storage_state or acc.creator_storage_state or "") if platform == "tiktok" else ""
        tk_proxy = (acc.proxy or "") if platform == "tiktok" else ""
        tk_sec_uid = (acc.sec_uid or "") if platform == "tiktok" else ""
        tk_locale = (acc.locale or "en-US") if platform == "tiktok" else "en-US"
        tk_tz = (acc.timezone_id or "America/New_York") if platform == "tiktok" else "America/New_York"
        tk_vp = (acc.viewport_w or 1280, acc.viewport_h or 800) if platform == "tiktok" else (1280, 800)
        tk_region = (getattr(acc, "exit_country", "") or getattr(acc, "fp_country", "") or "US") if platform == "tiktok" else "US"
        tk_seed = (acc.fp_seed or str(acc.id or "creatorhub")) if platform == "tiktok" else ""
        bili_state = (acc.storage_state or acc.cookie or "") if platform == "bilibili" else ""
        bili_proxy = (acc.proxy or "") if platform == "bilibili" else ""
        ig_state = (acc.storage_state or acc.creator_storage_state or acc.cookie or "") if platform == "instagram" else ""
        ig_proxy = (acc.proxy or "") if platform == "instagram" else ""
        ig_seed = (acc.fp_seed or acc.profile_dir or "") if platform == "instagram" else ""
        ig_tz = (acc.timezone_id or "Asia/Shanghai") if platform == "instagram" else "Asia/Shanghai"
        fb_state = (acc.storage_state or acc.creator_storage_state or acc.cookie or "") if platform == "facebook" else ""
        fb_proxy = (acc.proxy or "") if platform == "facebook" else ""
        yt_state = (acc.storage_state or acc.creator_storage_state or acc.cookie or "") if platform == "youtube" else ""
        yt_proxy = (acc.proxy or "") if platform == "youtube" else ""
    async def _fetch():
        nonlocal source
        if platform == "douyin" and effective_mode in {"api", "hybrid"}:
            eng = app_runtime.cfg.engine
            cli_path = str(getattr(eng, "douyin_open_cli_path", "") or "")
            data_dir = Path(app_runtime.cfg.db_path).expanduser().resolve().parent
            if (
                bool(getattr(eng, "douyin_open_cli_enabled", False))
                and bool(getattr(eng, "douyin_open_cli_use_for_account_works", True))
                and find_douyin_open_cli(cli_path)
                and read_account_cli_meta(data_dir, account_id).get("logged_in")
            ):
                cli_client = DouyinOpenCliClient(
                    binary_path=cli_path,
                    data_dir=data_dir,
                    account_id=account_id,
                    timeout_seconds=float(getattr(eng, "douyin_open_cli_timeout_seconds", 120) or 120),
                )
                cli_items, cli_err = await cli_client.fetch_own_videos(max_pages=10, count=30)
                if not cli_err:
                    source = "open_cli"
                    return cli_items, ("" if cli_items else "empty_confirmed")
                logging.getLogger("creatorhub.works").info(
                    "抖音官方 CLI 同步本账号作品失败(%s)，账号#%s 回退网页 API/浏览器", cli_err[:120], account_id
                )
            cookie = douyin_cookie_from_state(acc.storage_state or acc.creator_storage_state or "")
            api_items, api_err = await fetch_douyin_account_works_api(
                cookie, direct_ua, uid,
                timeout=app_runtime.cfg.engine.request_timeout_seconds, proxy=acc.proxy or "",
                environment=direct_environment)
            if (
                api_items
                or effective_mode == "api"
                or api_err == "empty"
                or (api_err and classify_platform_error(api_err)[0] in {RiskCategory.AUTH, RiskCategory.RISK})
            ):
                source = "api"
                return api_items, api_err
            logging.getLogger("creatorhub.works").info(
                "抖音本账号作品 API 空响应(%s)，账号#%s 回退浏览器获取", api_err, account_id
            )
            source = "browser_fallback"
        elif platform == "bilibili" and effective_mode in {"api", "hybrid"} and bili_state:
            bcli = BilibiliClient(
                bili_state,
                direct_ua,
                proxy=bili_proxy,
                timeout=app_runtime.cfg.engine.request_timeout_seconds,
            )
            async with bcli.session_scope():
                b_works, b_err = await bcli.fetch_all_creator_archives(max_pages=20)
            if b_works or b_err == "":
                source = "api"
                return b_works, ("" if b_works else "empty_confirmed")
            if effective_mode == "api" or b_err.startswith("logged_out"):
                source = "api"
                return [], b_err or "empty"
            source = "browser_fallback"
        elif platform == "instagram" and effective_mode in {"api", "hybrid"} and ig_state:
            icli = InstagramClient(
                ig_state,
                direct_ua,
                proxy=ig_proxy,
                timeout=app_runtime.cfg.engine.request_timeout_seconds,
                account_seed=ig_seed,
                timezone_id=ig_tz,
            )
            async with icli.session_scope():
                target_u = uid or icli.self_uid
                if not target_u:
                    prof, perr = await icli.fetch_self_profile()
                    if perr:
                        return [], perr
                    target_u = str(prof.get("uid") or prof.get("unique_id") or "")
                ig_works, ig_err = await icli.fetch_all_creator_works(target_u, max_pages=20)
            if ig_works or ig_err == "":
                source = "api"
                return ig_works, ("" if ig_works else "empty_confirmed")
            if (
                effective_mode == "api"
                or (ig_err and classify_platform_error(ig_err)[0] in {RiskCategory.AUTH, RiskCategory.RISK})
                or app_runtime.browser is None
            ):
                source = "api"
                return [], ig_err or "empty"
            source = "browser_fallback"
        elif platform == "facebook" and effective_mode in {"api", "hybrid"} and fb_state:
            fcli = FacebookClient(
                fb_state,
                direct_ua,
                proxy=fb_proxy,
                timeout=app_runtime.cfg.engine.request_timeout_seconds,
            )
            async with fcli.session_scope():
                target_u = uid
                if not target_u:
                    prof, perr = await fcli.fetch_self_profile()
                    if perr.startswith(("logged_out", "verification_required")):
                        source = "api"
                        return [], perr
                    if prof:
                        target_u = str(prof.get("unique_id") or prof.get("sec_uid") or prof.get("uid") or "")
                fb_works, fb_err = await fcli.fetch_all_creator_works(target_u, max_pages=20)
            if fb_works:
                source = "api"
                return fb_works, ""
            if effective_mode == "api" or fb_err.startswith(("logged_out", "verification_required", "rate_limit")) or app_runtime.browser is None:
                source = "api"
                return [], fb_err or "empty"
            source = "browser_fallback"
        elif platform == "youtube" and effective_mode in {"api", "hybrid"} and yt_state:
            ycli = YouTubeClient(
                yt_state,
                direct_ua,
                proxy=yt_proxy,
                timeout=app_runtime.cfg.engine.request_timeout_seconds,
            )
            async with ycli.session_scope():
                target_u = uid
                if "@" in target_u and not target_u.startswith("@") and "." in target_u.split("@", 1)[1]:
                    target_u = ""
                if not target_u:
                    prof, perr = await ycli.fetch_self_profile()
                    if prof:
                        target_u = str(prof.get("unique_id") or prof.get("sec_uid") or prof.get("uid") or "")
                        if not target_u:
                            # 已登录的 Google 账号尚未创建 YouTube 频道或暂无公开句柄 -> 确认 0 作品而非报错
                            source = "api"
                            return [], "empty_confirmed"
                    elif perr and (effective_mode == "api" or app_runtime.browser is None):
                        source = "api"
                        return [], perr
                yt_works, yt_err = (
                    await ycli.fetch_all_creator_works(target_u, max_pages=20)
                    if target_u
                    else ([], "empty")
                )
            if yt_works:
                source = "api"
                return yt_works, ""
            if yt_err == "empty" and target_u:
                source = "api"
                return [], "empty_confirmed"
            if effective_mode == "api" or yt_err.startswith(("verification_required", "rate_limit")) or app_runtime.browser is None:
                source = "api"
                return [], yt_err or "empty"
            source = "browser_fallback"
        elif platform == "tiktok" and effective_mode in {"native", "auto"} and tk_state and (uid or tk_sec_uid):
            from app.browser.hub_works import _norm_tiktok_work
            tcli = TikTokNativeClient(
                storage_state=tk_state,
                user_agent=direct_ua,
                proxy=tk_proxy,
                locale=tk_locale,
                timezone=tk_tz,
                viewport=tk_vp,
                region=tk_region,
                device_seed=tk_seed,
                timeout=max(10, int(app_runtime.cfg.engine.request_timeout_seconds)),
            )
            async with tcli.session_scope():
                tk_res = await tcli.profile_works(
                    uid,
                    sec_uid=tk_sec_uid,
                    max_results=200,
                    max_pages=14,
                )
            tk_works = [w for w in (_norm_tiktok_work(it) for it in (tk_res.items or [])) if w]
            if tk_res.items:
                astats = extract_tiktok_author_stats(tk_res.items)
                if astats.get("has_stats"):
                    tk_author_stats.clear()
                    tk_author_stats.update(astats)
            if tk_works or tk_res.category == "empty_valid":
                if getattr(app_runtime.cfg.engine, "keepalive_cookie_sync_enabled", True):
                    tk_new, tk_changed = tcli.export_refreshed_state(tk_state)
                    if tk_new and tk_changed:
                        persist_refreshed_session(
                            account_id, "tiktok", tk_new,
                            expected_state=tk_state, scope="read",
                            keepalive_note="TikTok 作品同步已刷新 Cookie/msToken",
                        )
                source = "api"
                return tk_works, ("" if tk_works else "empty_confirmed")
            if (
                tk_res.category in {"auth_failure", "verification_required"}
                or app_runtime.browser is None
                or identity is None
            ):
                source = "api"
                return [], tk_res.error or "empty"
            logging.getLogger("creatorhub.works").info(
                "TikTok 本账号作品直连未命中(%s, HTTP=%s)，账号#%s 回退浏览器获取",
                tk_res.category, tk_res.http_status, account_id,
            )
            source = "browser_fallback"
        else:
            source = "browser"
        return await fetch_account_works(
            app_runtime.browser,
            identity,
            platform,
            uid,
            block_media=bool(getattr(app_runtime.cfg.engine, "block_media_resources", False)),
            author_stats_out=tk_author_stats if platform == "tiktok" else None,
        )

    async def _execute_sync() -> dict:
        items, err = await app_runtime.engine.guarded_read_pair(
            account_id, OperationKind.READ_LIGHT, f"account-works:{account_id}",
            _fetch, empty_result=[])
        if err.startswith("risk_deferred:"):
            return {"ok": True, "fetched": 0, "added": 0, "skipped": True,
                    "reason": err.split(":", 1)[-1], "source": "deferred",
                    "configured_mode": (transport["configured_mode"]
                                        if transport else effective_mode)}
        if not items and err == "empty_confirmed":
            if platform == "tiktok" and tk_author_stats.get("has_stats"):
                now = datetime.utcnow()
                with get_session() as s:
                    acc_row = s.get(DouyinAccount, account_id)
                    if acc_row is not None:
                        acc_row.follower_count = int(tk_author_stats.get("follower_count") or 0)
                        acc_row.following_count = int(tk_author_stats.get("following_count") or 0)
                        acc_row.total_favorited = int(tk_author_stats.get("total_favorited") or 0)
                        acc_row.aweme_count = max(int(tk_author_stats.get("video_count") or 0), int(acc_row.aweme_count or 0))
                        s.add(acc_row)
                        day = (now + timedelta(hours=8)).strftime("%Y-%m-%d")
                        snap = s.exec(select(AccountStatSnapshot).where(
                            AccountStatSnapshot.account_id == account_id,
                            AccountStatSnapshot.date == day,
                        )).first()
                        if not snap:
                            snap = AccountStatSnapshot(platform=platform, account_id=account_id, date=day)
                        snap.follower_count = int(acc_row.follower_count or 0) or snap.follower_count
                        snap.aweme_count = int(acc_row.aweme_count or 0) or snap.aweme_count
                        s.add(snap)
                        s.commit()
            return {"ok": True, "fetched": 0, "added": 0, "empty": True,
                    "source": source,
                    "configured_mode": (transport["configured_mode"]
                                        if transport else effective_mode)}
        if not items:
            if err and err.startswith("missing_uid"):
                raise HTTPException(400, err.split(":", 1)[-1])
            raise HTTPException(400, f"未抓到作品:{err or '可能登录态失效/无公开作品'}"
                                     "(详情见服务端控制台日志)")
        now = datetime.utcnow()
        added = 0
        with get_session() as s:
            for w in items:
                existing = s.exec(select(AccountWork).where(
                    AccountWork.account_id == account_id,
                    AccountWork.item_id == w["item_id"])).first()
                if existing:
                    for k, v in w.items():
                        setattr(existing, k, v)
                    existing.fetched_at = now
                    s.add(existing)
                else:
                    s.add(AccountWork(platform=platform, account_id=account_id,
                                      fetched_at=now, **w))
                    added += 1
            acc_row = s.get(DouyinAccount, account_id)
            if acc_row is not None:
                all_works = s.exec(
                    select(AccountWork).where(AccountWork.account_id == account_id)
                ).all()
                total_works = len(all_works)
                acc_dirty = False
                if platform == "tiktok" and tk_author_stats.get("has_stats"):
                    acc_row.follower_count = int(tk_author_stats.get("follower_count") or 0)
                    acc_row.following_count = int(tk_author_stats.get("following_count") or 0)
                    acc_row.total_favorited = int(tk_author_stats.get("total_favorited") or 0)
                    acc_row.aweme_count = max(
                        int(tk_author_stats.get("video_count") or 0),
                        total_works,
                    )
                    acc_dirty = True
                elif not acc_row.aweme_count or acc_row.aweme_count < total_works:
                    acc_row.aweme_count = total_works
                    acc_dirty = True
                if acc_dirty:
                    s.add(acc_row)
                fan_cnt = len(s.exec(
                    select(FollowEdge.id).where(
                        FollowEdge.account_id == account_id,
                        FollowEdge.direction == "fan",
                    )
                ).all())
                day = (now + timedelta(hours=8)).strftime("%Y-%m-%d")
                snap = s.exec(select(AccountStatSnapshot).where(
                    AccountStatSnapshot.account_id == account_id,
                    AccountStatSnapshot.date == day,
                )).first()
                if not snap:
                    snap = AccountStatSnapshot(platform=platform, account_id=account_id, date=day)
                snap.follower_count = int(acc_row.follower_count or 0) or fan_cnt or snap.follower_count
                snap.aweme_count = max(int(acc_row.aweme_count or 0), total_works, int(snap.aweme_count or 0))
                snap.total_like = sum(int(x.like_count or 0) for x in all_works)
                snap.total_comment = sum(int(x.comment_count or 0) for x in all_works)
                snap.total_play = sum(int(x.play_count or 0) for x in all_works)
                s.add(snap)
            s.commit()
        thumb_cache.schedule_thumb_prewarm(
            [str(w.get("cover_url") or "") for w in items],
            platform=platform,
            proxy=(bili_proxy or ig_proxy or fb_proxy or yt_proxy or (acc.proxy if acc else "") or ""),
        )
        return {"ok": True, "fetched": len(items), "added": added,
                "source": source,
                "configured_mode": (transport["configured_mode"]
                                    if transport else effective_mode)}

    if not async_mode:
        return await _execute_sync()

    task_key = f"works_sync:{account_id}"
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="works_sync",
        title=f"同步本账号作品 · {acc_label}"[:120],
        platform=str(platform or ""),
        account_id=account_id,
        source_tab="hub",
        status="running",
        phase="syncing",
        phase_label="正在读取已发布作品…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"account_id": account_id},
    )

    async def _bg_works_sync():
        try:
            res = await _execute_sync()
            if res.get("skipped"):
                reason = str(res.get("reason") or "操作间隔尚未结束")
                label = "风控暂缓"
                st = "skipped"
                phase = "deferred"
                err_msg = reason[:400]
            else:
                label = f"同步完成 · 抓到 {res.get('fetched', 0)} 条，新增 {res.get('added', 0)} 条"
                st = "completed"
                phase = "done"
                err_msg = ""
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=f"同步本账号作品 · {acc_label}"[:120],
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status=st,
                phase=phase,
                phase_label=label,
                error=err_msg,
                determinate=(st == "completed"),
                percent=100.0 if st == "completed" else None,
                cancelable=False,
                extra={"account_id": account_id, "result": res},
            )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=f"同步本账号作品 · {acc_label}"[:120],
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        except HTTPException as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=f"同步本账号作品 · {acc_label}"[:120],
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="failed",
                phase="failed",
                phase_label="同步失败",
                error=str(exc.detail or "同步失败")[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"account_id": account_id},
            )
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=f"同步本账号作品 · {acc_label}"[:120],
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="failed",
                phase="failed",
                phase_label="同步失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"account_id": account_id},
            )

    bg_task = asyncio.create_task(_bg_works_sync())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


# ─────────── 本账号数据分析(粉丝/作品/互动趋势 + 单篇作品表)───────────
@router.get("/api/account-stats/{account_id}")
async def account_stats(account_id: int, days: int = 30):
    """返回该账号近 days 天的每日快照趋势 + 当前本账号作品的单篇互动明细。
    快照由引擎在账号体检/作品健康时写入(见 EngineConfig.work_health_*)。"""
    days = max(1, min(days, 180))
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        snaps = s.exec(select(AccountStatSnapshot)
                       .where(AccountStatSnapshot.account_id == account_id)
                       .order_by(AccountStatSnapshot.date.desc()).limit(days)).all()
        works = s.exec(select(AccountWork)
                       .where(AccountWork.account_id == account_id)
                       .order_by(AccountWork.create_time.desc()).limit(50)).all()
        works_total = len(s.exec(
            select(AccountWork.id).where(AccountWork.account_id == account_id)
        ).all())
        fan_total = len(s.exec(
            select(FollowEdge.id).where(
                FollowEdge.account_id == account_id,
                FollowEdge.direction == "fan",
            )
        ).all())
    trend = [{"date": x.date, "follower_count": x.follower_count,
              "aweme_count": x.aweme_count, "total_like": x.total_like,
              "total_comment": x.total_comment, "total_play": x.total_play}
             for x in reversed(snaps)]
    latest = trend[-1] if trend else {}
    prev = trend[-2] if len(trend) >= 2 else {}
    fans_delta = (latest.get("follower_count", 0) - prev.get("follower_count", 0)
                  if prev else 0)
    return {
        "account": {
            "id": acc.id,
            "platform": acc.platform,
            "nickname": acc.nickname,
            "follower_count": int(acc.follower_count or 0) or fan_total,
            "aweme_count": max(int(acc.aweme_count or 0), works_total),
        },
        "fans_delta": fans_delta,
        "trend": trend,
        "works": [_work_dict(w) for w in works],
    }


# ─────────── 本账号管理:作品评论(抖音直连分页 / 小红书客户端 / 快手拦截)───────────
@router.get("/api/account-works/{work_id}/comments")
async def list_work_comments(work_id: int, limit: int = 300,
                             q: str = "", reply_type: str = "",
                             sort: str = "latest",
                             paginate: bool = False, page: int = 1,
                             page_size: int = 20):
    limit = max(1, min(limit, 1000))
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    with get_session() as s:
        w = s.get(AccountWork, work_id)
        if not w:
            raise HTTPException(404, "作品不存在")
        item_id = w.item_id
        stmt = select(CommentRecord).where(
            CommentRecord.watch_id == 0,
            CommentRecord.aweme_id == item_id,
        )
        text_query = (q or "").strip()[:200]
        if text_query:
            stmt = stmt.where(or_(
                CommentRecord.text.contains(text_query),
                CommentRecord.user_nickname.contains(text_query),
                CommentRecord.user_sec_uid.contains(text_query),
                CommentRecord.ip_label.contains(text_query),
            ))
        if reply_type == "top":
            stmt = stmt.where(func.coalesce(CommentRecord.reply_to, "") == "")
        elif reply_type == "reply":
            stmt = stmt.where(func.coalesce(CommentRecord.reply_to, "") != "")
        if sort == "oldest":
            ordering = (CommentRecord.create_time.asc(), CommentRecord.id.asc())
        elif sort == "likes_desc":
            ordering = (CommentRecord.like_count.desc(), CommentRecord.create_time.desc(), CommentRecord.id.desc())
        else:
            ordering = (CommentRecord.create_time.desc(), CommentRecord.id.desc())
        if not paginate:
            rows = s.exec(stmt.order_by(CommentRecord.id.desc()).limit(limit)).all()
            return [watch_records_service._comment_dict(c) for c in rows]
        total = int(s.exec(select(func.count()).select_from(stmt.subquery())).one() or 0)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = s.exec(
            stmt.order_by(*ordering)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return {
            "items": [watch_records_service._comment_dict(c) for c in rows],
            "total": total, "page": page, "page_size": page_size,
            "pages": pages, "has_prev": page > 1, "has_next": page < pages,
            "platform": w.platform,
        }


_BG_WORK_COMMENT_SYNCS: set[int] = set()
_BG_WORK_DANMAKU_SYNCS: set[int] = set()


@router.post("/api/account-works/{work_id}/comments/sync")
async def sync_work_comments(work_id: int, async_mode: bool = False):
    if app_runtime.engine is None:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        w = s.get(AccountWork, work_id)
        if not w:
            raise HTTPException(404, "作品不存在")
        platform, item_id = w.platform, w.item_id
        account_id, xsec_token = w.account_id, w.xsec_token
        work_title = str((w.desc or "").strip() or w.item_id or f"作品 #{work_id}")[:36]

    if not async_mode:
        res = await app_runtime.engine.sync_work_comments(account_id, platform, item_id, xsec_token)
        if not res.get("ok") and not res.get("added"):
            raise HTTPException(400, f"抓评论失败:{res.get('error') or '未知'}"
                                     "(详情见服务端控制台日志)")
        return res

    task_key = f"work_comments_sync:{work_id}"
    if work_id in _BG_WORK_COMMENT_SYNCS:
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }
    _BG_WORK_COMMENT_SYNCS.add(work_id)
    title = f"作品评论抓取 · {work_title}"[:120]
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="works_sync",
        title=title,
        platform=str(platform or ""),
        account_id=account_id,
        source_tab="hub",
        status="running",
        phase="syncing",
        phase_label="正在后台抓取作品最新评论…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"work_id": work_id, "kind": "work_comments"},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.sync_work_comments(account_id, platform, item_id, xsec_token)
            if res.get("skipped"):
                reason = str(res.get("reason") or "操作间隔尚未结束")
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="skipped",
                    phase="deferred",
                    phase_label="抓取暂缓",
                    error=reason[:400],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_comments", "result": res},
                )
            elif not res.get("ok") and not res.get("added"):
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="failed",
                    phase="failed",
                    phase_label="抓评论失败",
                    error=f"抓评论失败：{res.get('error') or '未知'}"[:400],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_comments", "result": res},
                )
            else:
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="completed",
                    phase="done",
                    phase_label=f"抓取完成 · 读取 {res.get('fetched', 0)} 条，新增 {res.get('added', 0)} 条",
                    error="",
                    determinate=True,
                    percent=100.0,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_comments", "result": res},
                )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"work_id": work_id, "kind": "work_comments"},
            )
            raise
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="failed",
                phase="failed",
                phase_label="抓评论失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"work_id": work_id, "kind": "work_comments"},
            )
        finally:
            _BG_WORK_COMMENT_SYNCS.discard(work_id)

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


# ─────────── 本账号管理:作品弹幕(抖音创作者中心)───────────
@router.get("/api/account-works/{work_id}/danmaku")
async def list_work_danmaku(work_id: int, limit: int = 300):
    with get_session() as s:
        w = s.get(AccountWork, work_id)
        if not w:
            raise HTTPException(404, "作品不存在")
        rows = s.exec(select(DanmakuRecord).where(
            DanmakuRecord.watch_id == 0,
            DanmakuRecord.aweme_id == w.item_id)
            .order_by(DanmakuRecord.id.desc()).limit(limit)).all()
        return [watch_records_service._danmaku_dict(row) for row in rows]


@router.post("/api/account-works/{work_id}/danmaku/sync")
async def sync_work_danmaku(work_id: int, async_mode: bool = False):
    if app_runtime.engine is None:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        w = s.get(AccountWork, work_id)
        if not w:
            raise HTTPException(404, "作品不存在")
        platform, item_id, account_id = w.platform, w.item_id, w.account_id
        work_title = str((w.desc or "").strip() or w.item_id or f"作品 #{work_id}")[:36]

    if not async_mode:
        res = await app_runtime.engine.sync_work_danmaku(account_id, platform, item_id)
        if not res.get("ok") and not res.get("added"):
            raise HTTPException(400, f"抓弹幕失败:{res.get('error') or '未知'}"
                                     "(详情见服务端控制台日志)")
        return res

    task_key = f"work_danmaku_sync:{work_id}"
    if work_id in _BG_WORK_DANMAKU_SYNCS:
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }
    _BG_WORK_DANMAKU_SYNCS.add(work_id)
    title = f"作品弹幕抓取 · {work_title}"[:120]
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="works_sync",
        title=title,
        platform=str(platform or ""),
        account_id=account_id,
        source_tab="hub",
        status="running",
        phase="syncing",
        phase_label="正在后台抓取作品弹幕…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"work_id": work_id, "kind": "work_danmaku"},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.sync_work_danmaku(account_id, platform, item_id)
            if res.get("skipped"):
                reason = str(res.get("reason") or "操作间隔尚未结束")
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="skipped",
                    phase="deferred",
                    phase_label="抓取暂缓",
                    error=reason[:400],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_danmaku", "result": res},
                )
            elif not res.get("ok") and not res.get("added"):
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="failed",
                    phase="failed",
                    phase_label="抓弹幕失败",
                    error=f"抓弹幕失败：{res.get('error') or '未知'}"[:400],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_danmaku", "result": res},
                )
            else:
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="works_sync",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="hub",
                    status="completed",
                    phase="done",
                    phase_label=f"抓取完成 · 读取 {res.get('fetched', 0)} 条，新增 {res.get('added', 0)} 条",
                    error="",
                    determinate=True,
                    percent=100.0,
                    cancelable=False,
                    extra={"work_id": work_id, "kind": "work_danmaku", "result": res},
                )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"work_id": work_id, "kind": "work_danmaku"},
            )
            raise
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="works_sync",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="hub",
                status="failed",
                phase="failed",
                phase_label="抓弹幕失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"work_id": work_id, "kind": "work_danmaku"},
            )
        finally:
            _BG_WORK_DANMAKU_SYNCS.discard(work_id)

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


class RednoteVisibilityIn(BaseModel):
    visibility: Literal["public", "private"] = "public"


@router.post("/api/account-works/{work_id}/rednote-visibility")
async def set_rednote_work_visibility(work_id: int, body: RednoteVisibilityIn):
    """修改海外小红书已发布作品的可见范围（public / private）。"""
    with get_session() as s:
        work = s.get(AccountWork, work_id)
        if not work:
            raise HTTPException(404, "作品不存在")
        if work.platform != "rednote":
            raise HTTPException(400, "该接口仅支持海外小红书作品")
        acc = s.get(DouyinAccount, work.account_id)
        if not acc or acc.platform != "rednote":
            raise HTTPException(400, "绑定账号不存在或非海外小红书账号")
        if acc.status != "active":
            raise HTTPException(400, "该海外小红书账号登录态已失效，请重新登录")
        state = acc.creator_storage_state or acc.storage_state or ""
        proxy = acc.proxy or ""
        ua = account_profiles_service._direct_request_ua(acc)
        item_id = work.item_id
    if not state:
        raise HTTPException(400, "该海外小红书账号尚未登录")
    ok, err = await update_rednote_visibility(
        state,
        item_id,
        body.visibility,
        proxy=proxy,
        user_agent=ua,
    )
    if not ok:
        raise HTTPException(400, err or "修改海外小红书作品可见性失败")
    with get_session() as s:
        work = s.get(AccountWork, work_id)
        if work:
            work.status = "仅自己可见" if body.visibility == "private" else ""
            s.add(work)
            s.commit()
    return {"ok": True, "work_id": work_id, "item_id": item_id, "visibility": body.visibility}


@router.api_route("/api/account-works/{work_id}/rednote-delete", methods=["POST", "DELETE"])
async def remove_rednote_work(work_id: int):
    """删除海外小红书已发布作品（调用 webapi.rednote.com/web_api/sns/capa/postgw/note/delete）。"""
    with get_session() as s:
        work = s.get(AccountWork, work_id)
        if not work:
            raise HTTPException(404, "作品不存在")
        if work.platform != "rednote":
            raise HTTPException(400, "该接口仅支持海外小红书作品")
        acc = s.get(DouyinAccount, work.account_id)
        if not acc or acc.platform != "rednote":
            raise HTTPException(400, "绑定账号不存在或非海外小红书账号")
        if acc.status != "active":
            raise HTTPException(400, "该海外小红书账号登录态已失效，请重新登录")
        state = acc.creator_storage_state or acc.storage_state or ""
        proxy = acc.proxy or ""
        ua = account_profiles_service._direct_request_ua(acc)
        item_id = work.item_id
    if not state:
        raise HTTPException(400, "该海外小红书账号尚未登录")
    ok, err = await delete_rednote_work(
        state, item_id, proxy=proxy, user_agent=ua
    )
    if not ok:
        raise HTTPException(400, err or "删除海外小红书作品失败")
    with get_session() as s:
        work = s.get(AccountWork, work_id)
        if work:
            s.delete(work)
            s.commit()
    return {"ok": True, "work_id": work_id, "item_id": item_id}
