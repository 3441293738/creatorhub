"""推荐流作品「采下分离」异步下载队列（单号串行错峰、风控即停、全 11 平台过期直链自动补拉）。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import random
from typing import Any, Sequence

from sqlmodel import select

from app.browser import (
    fetch_facebook_post_detail,
    fetch_ks_video_detail,
    fetch_rednote_note_detail,
    fetch_twitter_tweet_detail,
    fetch_xhs_note_detail,
)
from app.db import get_session
from app.engine.monitor_helpers import _tiktok_download_session, log
from app.engine.share_downloader import ShareDownloader
from app.models import DouyinAccount, FeedCollectionTask, FeedWork
from app.pacing import download_stagger
from app.platforms.bilibili import BilibiliClient, cookie_map_from_state as bili_cookie_map
from app.platforms.channels import ChannelsProtocolClient, parse_channels_feed
from app.platforms.douyin import DouyinClient, cookie_from_state as douyin_cookie_from_state, parse_aweme
from app.platforms.douyin.extract import Aweme, MediaItem
from app.platforms.facebook import FacebookClient, parse_facebook_aweme
from app.platforms.instagram import InstagramClient, parse_ig_aweme
from app.platforms.kuaishou import parse_ks_feed
from app.platforms.rednote import (
    RednoteApiClient,
    cookie_str_from_state as rednote_cookie_str_from_state,
    has_a1 as rednote_has_a1,
    parse_rednote_detail,
)
from app.platforms.twitter import TwitterClient, parse_twitter_aweme
from app.platforms.xhs import XhsApiClient, cookie_str_from_state, has_a1, parse_note_detail
from app.progress_hub import progress_hub
from app.risk import OperationKind, RiskCategory, classify_platform_error
from app.services import share_downloads as share_downloads_service
from app.settings import get_setting
from app.transport_matrix import douyin_client_environment


def _deserialize_medias(media_json: str) -> list[MediaItem]:
    try:
        rows = json.loads(media_json or "[]")
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    out: list[MediaItem] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict) or not str(row.get("url") or "").strip():
            continue
        out.append(MediaItem(
            url=str(row["url"]).strip(),
            kind=str(row.get("kind") or "video"),
            ext=str(row.get("ext") or ("jpeg" if row.get("kind") == "image" else "mp4")),
            index=int(row.get("index") if row.get("index") is not None else idx),
            decode_key=str(row.get("decode_key") or ""),
            audio_url=str(row.get("audio_url") or ""),
            backup_urls=list(row.get("backup_urls") or []),
        ))
    return out


def _serialize_medias(medias: Sequence[MediaItem]) -> str:
    rows = []
    for m in medias:
        if not m.url:
            continue
        entry: dict[str, Any] = {
            "url": m.url,
            "kind": m.kind,
            "ext": m.ext,
            "index": int(m.index),
        }
        if m.decode_key:
            entry["decode_key"] = m.decode_key
        if m.audio_url:
            entry["audio_url"] = m.audio_url
        if m.backup_urls:
            entry["backup_urls"] = list(m.backup_urls)[:3]
        rows.append(entry)
    return json.dumps(rows, ensure_ascii=False)


def _feed_base_dir(engine, platform: str, custom_dir: str = "") -> str:
    from app.services import download_paths as download_paths_service

    if custom_dir and custom_dir.strip():
        try:
            cleaned, _ = download_paths_service.normalize_user_dir_input(custom_dir)
            if cleaned:
                return str(Path(cleaned).expanduser())
        except ValueError:
            return custom_dir.strip()
    root = download_paths_service.get_effective_download_root()
    return str(root / "feed_works" / (platform or "unknown"))


class FeedDownloadMixin:
    def _ensure_feed_dl_state(self) -> None:
        if not hasattr(self, "_feed_download_tasks"):
            self._feed_download_tasks: dict[int, asyncio.Task] = {}
        if not hasattr(self, "_feed_download_canceled"):
            self._feed_download_canceled: set[int] = set()
        if not hasattr(self, "_feed_dl_global_sem"):
            # 全局最多 2 个不同账号并行下载，单账号内部严格串行
            self._feed_dl_global_sem = asyncio.Semaphore(2)
        if not hasattr(self, "_feed_dl_account_locks"):
            self._feed_dl_account_locks: dict[str, asyncio.Lock] = {}

    def _pick_feed_download_account(self, session, work: FeedWork) -> DouyinAccount | None:
        if work.platform == "shipinhao":
            return None
        if work.last_account_id:
            acc = session.get(DouyinAccount, work.last_account_id)
            if acc and acc.platform == work.platform and acc.status == "active":
                return acc
        # 优先选择 crawler / hybrid 活跃账号，避免动用 publish 主号
        candidates = session.exec(
            select(DouyinAccount)
            .where(DouyinAccount.platform == work.platform)
            .where(DouyinAccount.status == "active")
            .order_by(DouyinAccount.id.asc())
        ).all()
        for acc in candidates:
            if str(acc.account_role or "hybrid").strip().lower() != "publish":
                return acc
        return None

    async def _refresh_feed_work_aweme(
        self,
        work: FeedWork,
        account: DouyinAccount | None,
        quality: str,
    ) -> tuple[Aweme | None, str]:
        """当列表未给媒体直链或缓存 CDN 签名已过期时，按平台风控门禁补拉单条详情。"""
        pf = work.platform
        account_id = int(account.id or 0) if account is not None else 0

        if account_id:
            decision = self.risk.preflight(account_id, OperationKind.READ_HEAVY)
            if not decision.allowed:
                return None, f"risk_deferred:{decision.reason}"

        identity = self.browser.identity_for(account) if account is not None else None
        direct_ua = self._direct_request_ua(identity) if identity is not None else self.cfg.engine.user_agent
        proxy = str(getattr(account, "proxy", "") or "")

        try:
            if pf == "douyin":
                if account is None:
                    return None, "缺少可用抖音采集账号，无法刷新视频直链"
                env = douyin_client_environment(identity or account)
                cookie = douyin_cookie_from_state(account.storage_state or "") or (account.cookie or "")
                client = DouyinClient(
                    cookie,
                    direct_ua,
                    timeout=float(self.cfg.engine.request_timeout_seconds),
                    proxy=proxy,
                    storage_state=account.storage_state or "",
                    **env,
                )
                async with client.session_scope():
                    detail = await client.fetch_video_detail(work.item_id)
                if detail:
                    aw = parse_aweme(detail, quality=quality)
                    if aw and aw.medias:
                        return aw, ""
                return None, client.last_error or "刷新抖音作品详情失败（作品可能已删除或触发验证）"

            if pf == "xhs":
                if account is None or identity is None:
                    return None, "缺少可用小红书采集账号"
                use_browser = self._xhs_browser_reads_enabled(account) or not has_a1(account.storage_state or "")
                card: dict[str, Any] = {}
                err = ""
                if use_browser:
                    card, err = await fetch_xhs_note_detail(
                        self.browser,
                        identity,
                        work.item_id,
                        xsec_token=work.xsec_token or "",
                        xsec_source=work.xsec_source or "pc_feed",
                        block_media=self.cfg.engine.block_media_resources,
                    )
                else:
                    cstr = cookie_str_from_state(account.storage_state or "") or (account.cookie or "")
                    client = XhsApiClient(
                        cstr,
                        user_agent=direct_ua,
                        timeout=float(self.cfg.engine.request_timeout_seconds),
                        proxy=proxy,
                        storage_state=account.storage_state or "",
                    )
                    async with client.session_scope():
                        card = await client.note_detail(
                            work.item_id,
                            xsec_token=work.xsec_token or "",
                            xsec_source=work.xsec_source or "pc_feed",
                        )
                if card:
                    aw = parse_note_detail(card, {"note_id": work.item_id})
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "小红书笔记详情不可用（可能 xsec_token 已过期，建议点击原链查看）"

            if pf == "rednote":
                if account is None or identity is None:
                    return None, "缺少可用海外小红书采集账号"
                card = {}
                err = ""
                if rednote_has_a1(account.storage_state or "") and str(getattr(self.cfg.engine, "rednote_read_mode", "hybrid")) != "browser":
                    cstr = rednote_cookie_str_from_state(account.storage_state or "") or (account.cookie or "")
                    client = RednoteApiClient(
                        cstr,
                        user_agent=direct_ua,
                        timeout=float(self.cfg.engine.request_timeout_seconds),
                        proxy=proxy,
                        storage_state=account.storage_state or "",
                    )
                    try:
                        async with client.session_scope():
                            card = await client.note_detail(
                                work.item_id,
                                xsec_token=work.xsec_token or "",
                                xsec_source=work.xsec_source or "pc_feed",
                            )
                    except Exception as exc:
                        err = str(exc)
                if not card:
                    card, err = await fetch_rednote_note_detail(
                        self.browser,
                        identity,
                        work.item_id,
                        xsec_token=work.xsec_token or "",
                        xsec_source=work.xsec_source or "pc_feed",
                        block_media=self.cfg.engine.block_media_resources,
                    )
                if card:
                    aw = parse_rednote_detail(card, {"note_id": work.item_id})
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "海外小红书详情不可用（可能令牌已过期）"

            if pf == "bilibili":
                if account is None:
                    return None, "缺少可用 B 站账号"
                client = BilibiliClient(
                    storage_state=account.storage_state or "",
                    user_agent=direct_ua,
                    proxy=proxy,
                    timeout=float(self.cfg.engine.request_timeout_seconds),
                    account_seed=(identity.fp_seed if identity else str(account.id or "bili")),
                )
                async with client.session_scope():
                    aw, err = await client.fetch_aweme_by_work(work.item_id, with_play_url=True, quality=quality)
                if aw and aw.medias:
                    return aw, ""
                return None, err or "拉取 B 站视频流失败"

            if pf == "shipinhao":
                proto_client = ChannelsProtocolClient.from_config(self.cfg)
                if proto_client is None:
                    return None, "刷新视频号加密视频直链需要本机微信代理通道在线"
                async with proto_client:
                    raw, err = await proto_client.fetch_feed_detail(
                        object_id=work.item_id,
                        object_nonce_id=work.object_nonce_id or "",
                    )
                if raw:
                    aw = parse_channels_feed(raw, quality=quality)
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "刷新视频号详情失败"

            if pf == "instagram":
                if account is None:
                    return None, "缺少可用 Instagram 采集账号"
                client = InstagramClient(
                    storage_state=account.storage_state or "",
                    user_agent=direct_ua,
                    proxy=proxy,
                    timeout=float(self.cfg.engine.request_timeout_seconds),
                )
                async with client.session_scope():
                    aw, _raw, err = await client.fetch_media_info(work.source_url or work.item_id)
                if aw and aw.medias:
                    return aw, ""
                return None, err or "刷新 Instagram 媒体详情失败"

            if pf == "twitter":
                if account is None or identity is None:
                    return None, "缺少可用 Twitter/X 采集账号"
                raw, err = await fetch_twitter_tweet_detail(self.browser, identity, work.source_url or work.item_id)
                if raw:
                    aw = parse_twitter_aweme(raw, quality=quality)
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "刷新推文媒体失败（该推文可能为纯文本）"

            if pf == "kuaishou":
                if account is None or identity is None:
                    return None, "缺少可用快手采集账号"
                raw, err = await fetch_ks_video_detail(
                    self.browser,
                    identity,
                    work.item_id,
                    source_url=work.source_url or "",
                    block_media=self.cfg.engine.block_media_resources,
                )
                if raw:
                    aw = parse_ks_feed(raw, quality=quality)
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "刷新快手视频直链失败"

            if pf == "facebook":
                if account is None or identity is None:
                    return None, "缺少可用 Facebook 采集账号"
                raw, err = await fetch_facebook_post_detail(self.browser, identity, work.source_url or work.item_id)
                if raw:
                    aw = parse_facebook_aweme(raw)
                    if aw and aw.medias:
                        return aw, ""
                return None, err or "刷新 Facebook 帖子媒体失败"

            return None, ""
        except Exception as exc:
            return None, f"详情补拉异常: {exc}"

    async def _download_single_feed_work(
        self,
        work_id: int,
        *,
        download_dir: str = "",
        video_quality: str = "",
    ) -> tuple[bool, str, bool]:
        """下载单条推荐流作品。返回 (ok, error, should_halt_batch)。"""
        with get_session() as s:
            work = s.get(FeedWork, work_id)
            if not work:
                return False, "作品不存在", False
            if work.download_status == "done" and work.local_path and Path(work.local_path).exists():
                return True, "", False
            if work.media_type == "text" and work.media_json in ("", "[]"):
                work.download_status = "failed"
                work.download_error = "该条目为纯文本内容，无视频或图片媒体可下载"
                s.add(work)
                s.commit()
                return False, work.download_error, False
            account = self._pick_feed_download_account(s, work)
            # 寻找该平台关联任务的默认下载配置
            task_row = s.exec(
                select(FeedCollectionTask)
                .where(FeedCollectionTask.platform == work.platform)
                .where(FeedCollectionTask.account_id == work.last_account_id)
            ).first()
            eff_dir = download_dir or (task_row.download_dir if task_row else "")
            eff_quality = video_quality or (task_row.video_quality if task_row else "") or "highest"
            work.download_status = "downloading"
            work.download_error = ""
            s.add(work)
            s.commit()
            work_snap = FeedWork.model_validate(work)
            acc_snap = DouyinAccount.model_validate(account) if account is not None else None

        base_dir = _feed_base_dir(self, work_snap.platform, eff_dir)
        account_id = int(acc_snap.id or 0) if acc_snap is not None else 0
        proxy = str(getattr(acc_snap, "proxy", "") or "")
        identity = self.browser.identity_for(acc_snap) if acc_snap is not None else None
        ua = self._direct_request_ua(identity) if identity is not None else self.cfg.engine.user_agent

        def _on_progress(data: dict[str, Any]) -> None:
            dl = int(data.get("downloaded_bytes") or 0)
            tot = int(data.get("total_bytes") or 0)
            pct = data.get("percent")
            if pct is None and tot > 0:
                pct = round(min(99.5, dl * 100.0 / tot), 1)
            progress_hub.upsert(
                f"download:feed:{work_id}",
                category="feed_download",
                title=str(work_snap.desc or work_snap.item_id)[:120],
                platform=work_snap.platform,
                account_id=account_id or None,
                source_tab="feed-collections",
                status="running",
                phase=str(data.get("phase") or "downloading"),
                phase_label=str(data.get("phase_label") or "正在下载推荐作品"),
                determinate=pct is not None,
                percent=pct,
                current=dl,
                total=tot,
                unit="bytes",
                speed_bps=data.get("speed_bps"),
                eta_seconds=data.get("eta_seconds"),
                extra={"work_id": work_id},
            )

        # YouTube 支持通过 ShareDownloader (yt-dlp + 账号 Cookie) 无损下载
        if work_snap.platform == "youtube":
            cookie_file = ""
            try:
                if account_id:
                    try:
                        cookie_file, acc_proxy, acc_ua = share_downloads_service._write_account_cookie_file(account_id)
                        proxy = proxy or acc_proxy
                        ua = acc_ua or ua
                    except Exception:
                        cookie_file = ""
                sdl = ShareDownloader(base_dir, user_agent=ua, timeout=float(self.cfg.engine.download_timeout_seconds))
                res = await sdl.download(
                    work_snap.source_url or f"https://www.youtube.com/watch?v={work_snap.item_id}",
                    quality=eff_quality,
                    proxy=proxy,
                    cookie_file=cookie_file,
                    on_progress=_on_progress,
                )
                media_rows = [f for f in (res.get("files") or []) if isinstance(f, dict) and f.get("role") == "media"]
                saved_path = str((media_rows[0].get("path") if media_rows else "") or res.get("output_dir") or "")
                if saved_path:
                    with get_session() as s:
                        w = s.get(FeedWork, work_id)
                        if w:
                            w.download_status = "done"
                            w.local_path = saved_path
                            w.quality = eff_quality
                            w.download_error = ""
                            s.add(w)
                            s.commit()
                    progress_hub.upsert(
                        f"download:feed:{work_id}",
                        immediate=True,
                        status="completed",
                        phase="completed",
                        phase_label="下载完成",
                    )
                    return True, "", False
                err = "YouTube 媒体下载未产出文件"
            except Exception as exc:
                err = f"YouTube 下载失败: {exc}"
            finally:
                if cookie_file:
                    try:
                        os.unlink(cookie_file)
                    except OSError:
                        pass
            with get_session() as s:
                w = s.get(FeedWork, work_id)
                if w:
                    w.download_status = "failed"
                    w.download_error = err[:400]
                    s.add(w)
                    s.commit()
            progress_hub.upsert(
                f"download:feed:{work_id}",
                immediate=True,
                status="failed",
                phase="failed",
                phase_label="下载失败",
                error=err,
            )
            cat, _ = classify_platform_error(err)
            return False, err, cat in {RiskCategory.RISK, RiskCategory.AUTH}

        # 其余平台：优先复用已有 media_json，缺链或直链失效时按需补拉单条详情
        cached_medias = _deserialize_medias(work_snap.media_json)
        aw = Aweme(
            aweme_id=work_snap.item_id,
            desc=work_snap.desc or work_snap.item_id,
            create_time=int(work_snap.publish_time or 0),
            author_name=work_snap.author_name or "unknown",
            media_type="images" if work_snap.media_type == "images" else "video",
            medias=cached_medias,
            cover=work_snap.cover_url or None,
            platform=work_snap.platform,
            source_url=work_snap.source_url or "",
            author_unique_id=work_snap.author_unique_id or "",
            object_nonce_id=work_snap.object_nonce_id or "",
        )

        cookies: dict[str, str] | None = None
        if work_snap.platform == "bilibili" and acc_snap is not None:
            cookies = bili_cookie_map(acc_snap.storage_state or "")
        elif work_snap.platform == "tiktok" and acc_snap is not None:
            identity_dl = self.browser.identity_for(acc_snap) if self.browser is not None else None
            ua, cookies = _tiktok_download_session(acc_snap, identity_dl, ua)

        ok = False
        local_path = ""
        err = ""
        if aw.medias:
            ok, local_path, err = await self.downloader.download_aweme(
                aw, base_dir=base_dir, proxy=proxy, user_agent=ua, cookies=cookies, on_progress=_on_progress
            )

        if not ok:
            # 缓存直链缺失或已过期，加入拟人延迟后补拉单条详情
            await asyncio.sleep(random.uniform(1.8, 3.6))
            refreshed_aw, refresh_err = await self._refresh_feed_work_aweme(work_snap, acc_snap, eff_quality)
            if refreshed_aw and refreshed_aw.medias:
                refreshed_aw.platform = work_snap.platform
                if not refreshed_aw.author_name:
                    refreshed_aw.author_name = work_snap.author_name or "unknown"
                if not refreshed_aw.desc:
                    refreshed_aw.desc = work_snap.desc or work_snap.item_id
                with get_session() as s:
                    w = s.get(FeedWork, work_id)
                    if w:
                        w.media_json = _serialize_medias(refreshed_aw.medias)
                        w.media_type = refreshed_aw.media_type
                        if refreshed_aw.cover:
                            w.cover_url = refreshed_aw.cover
                        s.add(w)
                        s.commit()
                ok, local_path, err = await self.downloader.download_aweme(
                    refreshed_aw, base_dir=base_dir, proxy=proxy, user_agent=ua, cookies=cookies, on_progress=_on_progress
                )
                if ok and account_id:
                    self.risk.record_success(account_id, OperationKind.READ_HEAVY)
            elif refresh_err:
                err = refresh_err
            elif work_snap.platform in {"kuaishou", "tiktok"} and work_snap.source_url:
                # 快手/TikTok 过期兜底尝试通用链接下载器
                cookie_file = ""
                try:
                    if account_id:
                        try:
                            cookie_file, acc_proxy, acc_ua = share_downloads_service._write_account_cookie_file(account_id)
                            proxy = proxy or acc_proxy
                            ua = acc_ua or ua
                        except Exception:
                            cookie_file = ""
                    sdl = ShareDownloader(base_dir, user_agent=ua, timeout=float(self.cfg.engine.download_timeout_seconds))
                    res = await sdl.download(
                        work_snap.source_url,
                        quality=eff_quality,
                        proxy=proxy,
                        cookie_file=cookie_file,
                        on_progress=_on_progress,
                    )
                    media_rows = [f for f in (res.get("files") or []) if isinstance(f, dict) and f.get("role") == "media"]
                    saved = str((media_rows[0].get("path") if media_rows else "") or res.get("output_dir") or "")
                    if saved:
                        ok, local_path, err = True, saved, ""
                except Exception as exc:
                    err = err or f"补拉下载失败: {exc}"
                finally:
                    if cookie_file:
                        try:
                            os.unlink(cookie_file)
                        except OSError:
                            pass

        with get_session() as s:
            w = s.get(FeedWork, work_id)
            if w:
                if ok and local_path:
                    w.download_status = "done"
                    w.local_path = local_path
                    w.quality = aw.quality_label or eff_quality
                    w.download_error = ""
                else:
                    w.download_status = "failed"
                    w.download_error = (err or "媒体下载失败")[:400]
                s.add(w)
                s.commit()

        if ok:
            progress_hub.upsert(
                f"download:feed:{work_id}",
                immediate=True,
                status="completed",
                phase="completed",
                phase_label="下载完成",
            )
            return True, "", False

        cat, _ = classify_platform_error(err)
        should_halt = cat in {RiskCategory.RISK, RiskCategory.AUTH} or str(err).startswith("risk_deferred:")
        if should_halt and account_id and not str(err).startswith("risk_deferred:"):
            self.risk.record_failure(account_id, OperationKind.READ_HEAVY, err)
        progress_hub.upsert(
            f"download:feed:{work_id}",
            immediate=True,
            status="failed",
            phase="failed",
            phase_label="下载失败",
            error=err,
        )
        return False, err or "媒体下载失败", should_halt

    def enqueue_feed_work_downloads(
        self,
        work_ids: Sequence[int],
        *,
        download_dir: str = "",
        video_quality: str = "",
    ) -> dict[str, Any]:
        """将勾选的推荐流作品按账号分组入队异步下载（单号串行错峰，风控即停）。"""
        self._ensure_feed_dl_state()
        queued: list[int] = []
        skipped: list[int] = []
        by_group: dict[str, list[int]] = {}

        with get_session() as s:
            for raw_id in work_ids:
                wid = int(raw_id or 0)
                if wid <= 0:
                    continue
                if wid in self._feed_download_tasks and not self._feed_download_tasks[wid].done():
                    skipped.append(wid)
                    continue
                w = s.get(FeedWork, wid)
                if not w:
                    continue
                if w.download_status == "done" and w.local_path and Path(w.local_path).exists():
                    skipped.append(wid)
                    continue
                w.download_status = "pending"
                w.download_error = ""
                s.add(w)
                queued.append(wid)
                gkey = f"{w.platform}:{w.last_account_id or 0}"
                by_group.setdefault(gkey, []).append(wid)
            s.commit()

        async def _run_group(group_key: str, ids: list[int]) -> None:
            lock = self._feed_dl_account_locks.setdefault(group_key, asyncio.Lock())
            async with self._feed_dl_global_sem:
                async with lock:
                    halted_reason = ""
                    for idx, wid in enumerate(ids):
                        if wid in self._feed_download_canceled:
                            self._feed_download_canceled.discard(wid)
                            continue
                        if halted_reason:
                            with get_session() as s:
                                w = s.get(FeedWork, wid)
                                if w and w.download_status == "pending":
                                    w.download_status = "failed"
                                    w.download_error = f"同批次命中风控已自动中止剩余下载: {halted_reason}"[:400]
                                    s.add(w)
                                    s.commit()
                            continue
                        if idx > 0:
                            await download_stagger()
                            await asyncio.sleep(random.uniform(1.2, 2.8))
                        ok, err, halt = await self._download_single_feed_work(
                            wid,
                            download_dir=download_dir,
                            video_quality=video_quality,
                        )
                        if not ok and halt:
                            halted_reason = err

        for gkey, ids in by_group.items():
            batch_task = asyncio.create_task(_run_group(gkey, ids))
            for wid in ids:
                self._feed_download_tasks[wid] = batch_task

            def _cleanup(_t, clean_ids=list(ids)):
                for cid in clean_ids:
                    if self._feed_download_tasks.get(cid) is _t:
                        self._feed_download_tasks.pop(cid, None)

            batch_task.add_done_callback(_cleanup)

        return {"ok": True, "queued": len(queued), "skipped": len(skipped), "queued_ids": queued}
