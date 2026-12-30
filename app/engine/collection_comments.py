"""采集作品入库、媒体下载与各短视频/笔记平台评论抓取持久化。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import math

from sqlmodel import select

from app.browser import fetch_comments, fetch_ks_comments, fetch_xhs_comments
from app.browser.tiktok_fetcher import fetch_tiktok_comments
from app.db import get_session
from app.engine.collection_helpers import _collection_should_download, _content_error_after_download, _media_json, _tiktok_download_session
from app.engine.monitor_helpers import log
from app.models import KeywordCollectionComment, KeywordCollectionContent, KeywordCollectionJob
from app.progress_hub import progress_hub
from app.platforms.bilibili import cookie_map_from_state as bili_cookie_map
from app.platforms.channels import ChannelsProtocolClient
from app.platforms.douyin import (
    DouyinClient,
    cookie_from_state as douyin_cookie_from_state,
    parse_aweme,
    parse_comment,
    safe_title,
)
from app.platforms.douyin.extract import Aweme, MediaItem
from app.platforms.kuaishou import flatten_ks_comments, parse_ks_comment
from app.platforms.tiktok import parse_tiktok_comment
from app.platforms.tiktok.client import TikTokNativeClient
from app.platforms.xhs import XhsApiClient, flatten_comments as flatten_xhs_comments, parse_comment as parse_xhs_comment
from app.services import download_paths as download_paths_service
from app.services import thumb_cache


class CollectionCommentsMixin:
    @staticmethod
    def _upsert_content(job: KeywordCollectionJob, keyword: str, aweme: Aweme,
                        author_id: str, xsec_token: str, xsec_source: str,
                        detail_error: str, *, source_only: bool = False) \
            -> KeywordCollectionContent:
        with get_session() as session:
            # SQLite 先取得写锁，再查重；不在持锁期间等待网络或文件下载。
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = session.exec(
                select(KeywordCollectionContent)
                .where(KeywordCollectionContent.job_id == job.id)
                .where(KeywordCollectionContent.platform == job.platform)
                .where(KeywordCollectionContent.aweme_id == aweme.aweme_id)
                .order_by((KeywordCollectionContent.download_status == "done").desc(),
                          KeywordCollectionContent.id)
            ).first()
            if row is None:
                row = KeywordCollectionContent(
                    job_id=job.id, platform=job.platform, keyword=keyword,
                    aweme_id=aweme.aweme_id,
                )
            elif keyword and keyword not in row.source_keywords:
                row.matched_keywords = json.dumps([*row.source_keywords[1:], keyword], ensure_ascii=False)
            if source_only or row.download_status == "downloading":
                session.add(row)
                session.commit()
                session.refresh(row)
                return row
            row.desc = aweme.desc or row.desc
            row.author_name = aweme.author_name or row.author_name
            row.author_id = author_id or row.author_id
            row.source_url = aweme.source_url or row.source_url
            row.media_type = aweme.media_type
            row.create_time = aweme.create_time or row.create_time
            row.cover_url = aweme.cover or row.cover_url
            row.like_count = aweme.like_count
            row.comment_count = aweme.comment_count
            if aweme.medias:
                row.media_json = _media_json(aweme)
            if xsec_token:
                row.xsec_token = xsec_token
                row.xsec_source = xsec_source
            row.error = detail_error
            wants_download = _collection_should_download(aweme, job)
            if row.download_status == "done":
                # 续跑返回的精简卡片可能没有媒体地址，不得降级已下载的作品。
                pass
            elif wants_download and aweme.medias:
                row.download_status = "pending"
            elif (wants_download and not aweme.medias
                  and job.platform == "shipinhao"):
                row.download_status = "skipped"
                row.error = detail_error or "视频号未提供可直接下载媒体，仅保存作品元数据"
            elif (wants_download and not aweme.medias
                  and job.platform in {"twitter", "facebook"} and not detail_error):
                row.download_status = "skipped"
                row.error = ""
            elif wants_download and not aweme.medias:
                row.download_status = "failed"
                row.error = detail_error or "未取得媒体地址"
            elif not wants_download:
                row.download_status = "skipped"
            session.add(row)
            session.commit()
            session.refresh(row)
        if aweme.cover and not (wants_download and aweme.medias):
            thumb_cache.schedule_thumb_prewarm([aweme.cover], platform=job.platform)
        return row

    def _settle_unfinished_job_downloads(self, job_id: int) -> int:
        """采集任务结束或中断后，回收其仍停留在 pending/downloading 且无在途手动协程的作品。"""
        inflight: set[int] = self.__dict__.setdefault("_manual_col_dl_inflight", set())
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_collection_download_tasks", {})
        settled_ids: list[int] = []
        with get_session() as session:
            rows = session.exec(
                select(KeywordCollectionContent)
                .where(KeywordCollectionContent.job_id == job_id)
                .where(KeywordCollectionContent.download_status.in_(("pending", "downloading")))
            ).all()
            for row in rows:
                cid = row.id
                if cid is None or cid in inflight:
                    continue
                live = task_map.get(cid)
                if live is not None and not live.done():
                    continue
                row.download_status = "skipped"
                session.add(row)
                settled_ids.append(cid)
            if settled_ids:
                session.commit()
        for cid in settled_ids:
            progress_hub.unregister_cancel(f"download:collection:{cid}")
            progress_hub.remove(f"download:collection:{cid}")
        return len(settled_ids)

    async def cancel_collection_download(
        self,
        content_id: int,
        *,
        clear_error: bool = True,
        timeout: float = 1.5,
    ) -> bool:
        """立即取消单条采集作品的在途或排队下载，落库为 skipped 并释放进度总线。"""
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_collection_download_tasks", {})
        canceled_set: set[int] = self.__dict__.setdefault("_canceled_collection_downloads", set())
        inflight: set[int] = self.__dict__.setdefault("_manual_col_dl_inflight", set())
        canceled_set.add(content_id)
        task = task_map.get(content_id)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await asyncio.wait({task}, timeout=max(0.1, float(timeout)))
            except Exception:
                pass
        if task_map.get(content_id) is task:
            task_map.pop(content_id, None)
        inflight.discard(content_id)
        progress_hub.unregister_cancel(f"download:collection:{content_id}")
        changed = False
        with get_session() as session:
            row = session.get(KeywordCollectionContent, content_id)
            if row and row.download_status in {"pending", "downloading", "failed"}:
                row.download_status = "skipped"
                if clear_error:
                    row.error = ""
                session.add(row)
                session.commit()
                changed = True
            elif row and row.download_status == "skipped":
                changed = True
        progress_hub.remove(f"download:collection:{content_id}")
        canceled_set.discard(content_id)
        return changed

    async def _download(self, job: KeywordCollectionJob,
                        content: KeywordCollectionContent, aweme: Aweme,
                        proxy: str, *, account=None, identity=None,
                        force: bool = False,
                        record_job_error: bool = True) -> tuple[bool, str]:
        if (not force and not _collection_should_download(aweme, job)) or not aweme.medias or (not force and content.download_status == "done"):
            return (content.download_status == "done"), ""
        task_key = f"download:collection:{content.id}"
        title = (content.desc or aweme.desc or f"作品 {content.aweme_id}")[:80]
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_collection_download_tasks", {})
        cur_task = asyncio.current_task()
        registered_self = False
        owner = task_map.get(content.id)
        if owner is not None and owner is not cur_task and not owner.done():
            return False, "该作品正在下载，请勿重复提交"
        if cur_task is not None and content.id is not None and (owner is None or owner.done()):
            task_map[content.id] = cur_task
            registered_self = True
        if content.id is not None:
            progress_hub.register_cancel(
                task_key,
                lambda cid=content.id: self.cancel_collection_download(cid),
            )
        with get_session() as session:
            row = session.get(KeywordCollectionContent, content.id)
            if row:
                row.download_status = "downloading"
                session.add(row)
                session.commit()
        progress_hub.upsert(
            task_key,
            immediate=True,
            category="collection_download",
            title=title,
            platform=str(job.platform or ""),
            account_id=job.account_id,
            source_tab="collections",
            status="running",
            phase="downloading",
            phase_label="准备下载媒体",
            detail=f"采集任务 #{job.id} · {content.keyword}",
            determinate=False,
            percent=None,
            unit="bytes",
            cancelable=True,
            extra={"job_id": job.id, "content_id": content.id},
        )
        root = (
            Path(job.download_dir).expanduser()
            if job.download_dir
            else download_paths_service.get_effective_download_root() / "keyword-collections"
        )
        base_dir = root / f"job_{job.id}" / safe_title(content.keyword)
        routed_proxy = proxy if self.cfg.engine.route_download_via_proxy else ""
        download_ua = str(getattr(identity, "ua", "") or "")
        download_cookies = None
        download_referer = ""
        if job.platform == "tiktok" and account is not None:
            download_ua, download_cookies = _tiktok_download_session(
                account, identity, self.cfg.engine.user_agent)
            download_referer = aweme.source_url or "https://www.tiktok.com/"
        elif job.platform == "bilibili":
            if account is not None:
                download_cookies = bili_cookie_map(account.storage_state or account.cookie)
            download_referer = aweme.source_url or "https://www.bilibili.com/"
        elif job.platform == "rednote":
            download_referer = aweme.source_url or "https://www.rednote.com/"
        elif job.platform == "instagram":
            if account is not None:
                download_ua = download_ua or str(getattr(account, "ua", "") or "")
            download_referer = "https://www.instagram.com/"
        elif job.platform == "twitter":
            if account is not None:
                download_ua = download_ua or str(getattr(account, "ua", "") or "")
            download_referer = "https://x.com/"
        elif job.platform == "facebook":
            if account is not None:
                download_ua = download_ua or str(getattr(account, "ua", "") or "")
            download_referer = "https://www.facebook.com/"
        elif job.platform == "youtube":
            if account is not None:
                from app.platforms.youtube import cookie_map_from_state as yt_cookie_map
                download_ua = download_ua or str(getattr(account, "ua", "") or "")
                raw_st = account.storage_state or account.creator_storage_state or account.cookie or ""
                if raw_st:
                    download_cookies = yt_cookie_map(raw_st)
            download_referer = "https://www.youtube.com/"

        def _on_dl_progress(info: dict) -> None:
            downloaded = int(info.get("downloaded_bytes") or 0)
            total = int(info.get("total_bytes") or 0)
            pct = info.get("percent")
            if pct is None and total > 0:
                pct = round(min(99.5, downloaded * 100.0 / total), 1)
            progress_hub.upsert(
                task_key,
                category="collection_download",
                title=title,
                platform=str(job.platform or ""),
                account_id=job.account_id,
                source_tab="collections",
                status="running",
                phase=str(info.get("phase") or "downloading"),
                phase_label=str(info.get("phase_label") or "正在下载媒体"),
                detail=f"采集任务 #{job.id} · {content.keyword}",
                determinate=bool(pct is not None),
                percent=float(pct) if pct is not None else None,
                current=downloaded,
                total=total,
                unit="bytes",
                speed_bps=info.get("speed_bps"),
                eta_seconds=info.get("eta_seconds"),
                cancelable=False,
                extra={"job_id": job.id, "content_id": content.id},
            )

        try:
            ok, local_path, error = await self.downloader.download_aweme(
                aweme, str(base_dir), routed_proxy,
                user_agent=download_ua,
                cookies=download_cookies,
                referer=download_referer,
                on_progress=_on_dl_progress,
            )
        except asyncio.CancelledError:
            with get_session() as session:
                row = session.get(KeywordCollectionContent, content.id)
                if row and row.download_status in {"pending", "downloading"}:
                    row.download_status = "skipped"
                    session.add(row)
                    session.commit()
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="collection_download",
                title=title,
                platform=str(job.platform or ""),
                account_id=job.account_id,
                source_tab="collections",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        except Exception as exc:
            ok, local_path, error = False, "", (str(exc) or repr(exc))[:300]
        finally:
            if registered_self and content.id is not None and task_map.get(content.id) is cur_task:
                task_map.pop(content.id, None)
            progress_hub.unregister_cancel(task_key)
        with get_session() as session:
            row = session.get(KeywordCollectionContent, content.id)
            if row:
                row.download_status = "done" if ok else "failed"
                row.local_path = local_path
                row.error = _content_error_after_download(row.error, error)
                session.add(row)
                session.commit()
        progress_hub.upsert(
            task_key,
            immediate=True,
            category="collection_download",
            title=title,
            platform=str(job.platform or ""),
            account_id=job.account_id,
            source_tab="collections",
            status="completed" if ok else "failed",
            phase="done" if ok else "failed",
            phase_label="下载完成" if ok else "下载失败",
            detail=f"采集任务 #{job.id} · {content.keyword}",
            error="" if ok else str(error or "下载器未返回成功状态")[:300],
            determinate=ok,
            percent=100.0 if ok else None,
            cancelable=False,
            extra={"job_id": job.id, "content_id": content.id},
        )
        if not ok:
            if aweme.cover:
                thumb_cache.schedule_thumb_prewarm([aweme.cover], platform=job.platform, proxy=routed_proxy)
            if record_job_error:
                self._record_error(
                    job.id,
                    f"{content.keyword}/{content.aweme_id}: 媒体下载失败: "
                    f"{error or '下载器未返回成功状态'}",
                )
        return ok, str(error or "")

    async def download_collection_content(self, job_id: int, content_id: int) -> dict:
        """按单条采集作品记录手动补下媒体（用于未命中下载关键词、历史仅采数据或下载失败的条目）。"""
        from app.models import DouyinAccount
        from app.platforms.bilibili import BilibiliClient
        from app.platforms.youtube import video_url as yt_video_url
        from app.profiles import pick_ephemeral_proxy

        with get_session() as session:
            job = session.get(KeywordCollectionJob, job_id)
            row = session.get(KeywordCollectionContent, content_id)
            if not job or not row or row.job_id != job_id:
                return {"ok": False, "error": "采集作品不存在"}
            account = session.get(DouyinAccount, job.account_id) if job.account_id else None
            proxy = (account.proxy or "") if account is not None else pick_ephemeral_proxy(
                session, self.cfg, platform=job.platform
            )

        if account is not None:
            identity = self.browser.identity_for(account)
        else:
            try:
                identity = self.browser.anon_identity(proxy=proxy, platform=job.platform)
            except TypeError:
                identity = self.browser.anon_identity()

        aweme = Aweme(
            aweme_id=row.aweme_id,
            desc=row.desc,
            create_time=row.create_time,
            author_name=row.author_name,
            media_type=row.media_type,
            cover=row.cover_url or "",
            object_nonce_id=row.xsec_token if row.platform == "shipinhao" else "",
        )
        aweme.platform = row.platform or job.platform or "douyin"
        aweme.source_url = row.source_url or ""
        aweme.quality_label = job.video_quality or "highest"
        try:
            raw_medias = json.loads(row.media_json or "[]")
        except Exception:
            raw_medias = []
        for idx, item in enumerate(raw_medias if isinstance(raw_medias, list) else []):
            if not isinstance(item, dict) or not item.get("url"):
                continue
            aweme.medias.append(MediaItem(
                url=str(item["url"]),
                kind=str(item.get("kind") or "video"),
                ext=str(item.get("ext") or "mp4"),
                index=int(item.get("index", idx)),
                decode_key=str(item.get("decode_key") or ""),
                audio_url=str(item.get("audio_url") or ""),
            ))

        if not aweme.medias and aweme.platform == "youtube":
            yt_url = aweme.source_url or yt_video_url(row.aweme_id)
            aweme.source_url = yt_url
            aweme.medias = [MediaItem(url=yt_url, kind="video", ext="mp4", index=0)]
        elif not aweme.medias and aweme.platform == "bilibili":
            bili_state = (account.storage_state or account.cookie) if account is not None else ""
            bcli = BilibiliClient(
                bili_state,
                self._direct_request_ua(identity if identity is not None else account),
                proxy=proxy,
                timeout=self.cfg.engine.request_timeout_seconds,
            )
            async with bcli.session_scope():
                full_aw, _ = await bcli.fetch_aweme_by_work(
                    row.aweme_id,
                    with_play_url=True,
                    quality=job.video_quality or "highest",
                )
            if full_aw is not None and full_aw.medias:
                aweme = full_aw
                aweme.quality_label = job.video_quality or aweme.quality_label
                with get_session() as session:
                    cur = session.get(KeywordCollectionContent, content_id)
                    if cur:
                        cur.media_json = _media_json(aweme)
                        session.add(cur)
                        session.commit()

        elif not aweme.medias and aweme.platform == "douyin" and account is not None:
            dy_state = account.storage_state or account.creator_storage_state or ""
            dy_cookie = douyin_cookie_from_state(dy_state)
            if dy_cookie:
                from app.transport_matrix import douyin_client_environment
                dcli = DouyinClient(
                    dy_cookie,
                    self._direct_request_ua(identity if identity is not None else account),
                    timeout=self.cfg.engine.request_timeout_seconds,
                    proxy=proxy,
                    storage_state=dy_state,
                    **douyin_client_environment(identity),
                )
                try:
                    async with dcli.session_scope():
                        det = await dcli.fetch_video_detail(row.aweme_id)
                    if det:
                        full_aw = parse_aweme(det, job.video_quality or "highest")
                        if full_aw is not None and full_aw.medias:
                            aweme = full_aw
                            aweme.quality_label = job.video_quality or aweme.quality_label
                            with get_session() as session:
                                cur = session.get(KeywordCollectionContent, content_id)
                                if cur:
                                    cur.media_json = _media_json(aweme)
                                    session.add(cur)
                                    session.commit()
                except Exception as exc:
                    log.debug("抖音手动补下详情解析失败(%s): %s", row.aweme_id, exc)

        if not aweme.medias:
            msg = "该作品无可用媒体直链快照（可能为纯文本帖或需重新采集）"
            with get_session() as session:
                cur = session.get(KeywordCollectionContent, content_id)
                if cur:
                    cur.download_status = "failed"
                    cur.error = msg
                    session.add(cur)
                    session.commit()
            return {"ok": False, "error": msg}

        ok, err = await self._download(
            job, row, aweme, proxy,
            account=account, identity=identity,
            force=True, record_job_error=False,
        )
        return {"ok": ok, "error": err}

    def enqueue_batch_collection_downloads(self, job_id: int, content_ids: list[int]) -> dict:
        """将关键词采集结果中的多条作品投入后台异步补下载队列。"""
        from app import runtime as app_runtime
        from app.pacing import download_stagger
        from app.services import collections as collections_service

        inflight: set[int] = self.__dict__.setdefault("_manual_col_dl_inflight", set())
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_collection_download_tasks", {})
        sem: asyncio.Semaphore = self.__dict__.setdefault(
            "_manual_col_dl_sem",
            asyncio.Semaphore(max(1, min(3, int(getattr(self.cfg.engine, "worker_pool_size", 2) or 2)))),
        )
        queued_ids: list[int] = []
        skipped_done = 0
        skipped_running = 0
        missing = 0

        with get_session() as session:
            job = session.get(KeywordCollectionJob, job_id)
            if job is None:
                return {"ok": False, "error": "采集任务不存在", "queued": 0, "queued_ids": []}
            for cid in content_ids:
                row = session.get(KeywordCollectionContent, cid)
                if row is None or row.job_id != job_id:
                    missing += 1
                    continue
                if cid in inflight or (cid in task_map and not task_map[cid].done()):
                    skipped_running += 1
                    continue
                if row.download_status == "done" and collections_service._collection_local_media_paths(row):
                    skipped_done += 1
                    continue
                row.download_status = "pending"
                row.error = ""
                session.add(row)
                inflight.add(cid)
                queued_ids.append(cid)
                progress_hub.upsert(
                    f"download:collection:{cid}",
                    immediate=True,
                    category="collection_download",
                    title=str(row.desc or row.aweme_id or f"作品 #{cid}")[:80],
                    platform=str(job.platform or ""),
                    account_id=job.account_id,
                    source_tab="collections",
                    status="queued",
                    phase="queued",
                    phase_label="已加入批量下载队列",
                    detail=f"采集任务 #{job.id} · {row.keyword}",
                    determinate=False,
                    percent=None,
                    unit="bytes",
                    cancelable=True,
                    extra={"job_id": job.id, "content_id": cid},
                )
                progress_hub.register_cancel(
                    f"download:collection:{cid}",
                    lambda _cid=cid: self.cancel_collection_download(_cid),
                )
            if queued_ids:
                session.commit()

        async def _run_one(cid: int) -> None:
            try:
                await download_stagger(0.15, 0.5)
                async with sem:
                    await self.download_collection_content(job_id, cid)
            except asyncio.CancelledError:
                with get_session() as session:
                    cur = session.get(KeywordCollectionContent, cid)
                    if cur and cur.download_status in {"pending", "downloading"}:
                        cur.download_status = "skipped"
                        session.add(cur)
                        session.commit()
                progress_hub.remove(f"download:collection:{cid}")
                raise
            except Exception as exc:
                log.warning("采集结果批量补下载异常(job=%s content=%s): %s", job_id, cid, exc)
                with get_session() as session:
                    cur = session.get(KeywordCollectionContent, cid)
                    if cur and cur.download_status in {"pending", "downloading"}:
                        cur.download_status = "failed"
                        cur.error = (str(exc) or repr(exc))[:300]
                        session.add(cur)
                        session.commit()
                progress_hub.update_if_exists(
                    f"download:collection:{cid}",
                    immediate=True,
                    status="failed",
                    phase="failed",
                    phase_label="下载失败",
                    error=(str(exc) or repr(exc))[:300],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                )
            finally:
                inflight.discard(cid)
                cur_t = asyncio.current_task()
                if cur_t is not None and task_map.get(cid) is cur_t:
                    task_map.pop(cid, None)
                progress_hub.unregister_cancel(f"download:collection:{cid}")

        for cid in queued_ids:
            bg_task = asyncio.create_task(_run_one(cid))
            task_map[cid] = bg_task
            app_runtime._background_tasks.add(bg_task)
            bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))

        return {
            "ok": True,
            "queued": len(queued_ids),
            "queued_ids": queued_ids,
            "skipped_done": skipped_done,
            "skipped_running": skipped_running,
            "missing": missing,
        }

    async def _douyin_comments(self, account, client: DouyinClient | None,
                                aweme: Aweme, limit: int,
                                include_replies: bool,
                                context=None) -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        mode = str(getattr(
            self.cfg.engine, "douyin_read_mode", "hybrid") or "hybrid").lower()
        if mode not in {"api", "hybrid", "browser"}:
            mode = "hybrid"

        error = ""
        raw: list[dict] = []
        if mode in {"api", "hybrid"} and client is not None:
            try:
                raw = await client.fetch_all_comments(
                    aweme.aweme_id,
                    max_pages=max(1, min(20, math.ceil(limit / 20))),
                    with_replies=include_replies,
                    max_reply_pages=max(1, min(8, math.ceil(limit / 20))),
                )
            except Exception as exc:
                error = f"评论接口失败: {exc}"
        parsed = [item for item in (parse_comment(value) for value in raw) if item]
        if not include_replies:
            parsed = [item for item in parsed if not item.get("reply_to")]

        if mode == "api":
            # API-only 必须保持通道纯净：空 body、验证码、网络和解析失败都直接
            # 返回给任务，绝不偷偷打开页面。作品明确有评论时才把空结果记为异常。
            if not parsed and aweme.comment_count > 0 and not error:
                error = ("评论接口失败: "
                         f"{getattr(client, 'last_error', '') or 'empty_response'}")
            return self._dedupe_comments(parsed, limit), error

        # browser 模式从第一步就走页面；hybrid 仅在直连接口被静默降级时回退。
        if mode == "browser" or (not parsed and aweme.comment_count > 0):
            identity = self.browser.identity_for(account)
            fallback, browser_error = await fetch_comments(
                self.browser, identity, aweme.aweme_id, set(),
                max_scrolls=max(2, min(20, math.ceil(limit / 12))),
                block_media=self.cfg.engine.block_media_resources,
                context=context,
            )
            parsed = [item for item in (parse_comment(value) for value in fallback) if item]
            if not include_replies:
                parsed = [item for item in parsed if not item.get("reply_to")]
            error = "" if parsed else (browser_error or error)
        return self._dedupe_comments(parsed, limit), error

    async def _xhs_comments(self, client: XhsApiClient, note_id: str,
                            xsec_token: str, xsec_source: str, limit: int,
                            include_replies: bool, *,
                            job_id: int | None = None) -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        parsed: list[dict] = []
        error = ""
        try:
            page = await client.collect_note_comments(
                note_id, xsec_token=xsec_token,
                xsec_source=xsec_source or "pc_search",
                max_comments=limit,
                max_requests=max(1, min(20, math.ceil(limit / 10) + 1)),
                include_replies=include_replies,
                request_interval=max(0.5, self.cfg.engine.xhs_item_gap_seconds))
            parsed = [item for item in (
                parse_xhs_comment(value) for value in page["comments"]) if item]
        except Exception as exc:
            error = f"评论抓取失败: {exc}"
            if job_id and hasattr(self, "_remember_verification_url"):
                self._remember_verification_url(job_id, "xhs", exc)
        if not include_replies:
            parsed = [item for item in parsed if not item.get("reply_to")]
        return self._dedupe_comments(parsed, limit), error

    async def _xhs_comments_browser(
            self, identity, note_id: str, xsec_token: str, xsec_source: str,
            limit: int,
            include_replies: bool, *,
            keep_context: bool = True,
            job_id: int | None = None) -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        raw, error = await fetch_xhs_comments(
            self.browser,
            identity,
            note_id,
            set(),
            xsec_token=xsec_token,
            xsec_source=xsec_source or "pc_search",
            max_scrolls=max(1, min(20, math.ceil(limit / 10) + 1)),
            block_media=self.cfg.engine.block_media_resources,
            keep_context=keep_context,
        )
        if error and job_id and hasattr(self, "_remember_verification_url"):
            self._remember_verification_url(job_id, "xhs", error)
        values = flatten_xhs_comments(raw) if include_replies else raw
        parsed = [item for item in
                  (parse_xhs_comment(value) for value in values) if item]
        if not include_replies:
            parsed = [item for item in parsed if not item.get("reply_to")]
        return self._dedupe_comments(parsed, limit), error

    async def _ks_comments(self, identity, photo_id: str, limit: int,
                           include_replies: bool) -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        raw, error = await fetch_ks_comments(
            self.browser,
            identity,
            photo_id,
            set(),
            max_scrolls=max(1, min(20, math.ceil(limit / 10) + 1)),
            block_media=self.cfg.engine.block_media_resources,
        )
        values = flatten_ks_comments(raw) if include_replies else raw
        parsed = [item for item in
                  (parse_ks_comment(value) for value in values) if item]
        if not include_replies:
            parsed = [item for item in parsed if not item.get("reply_to")]
        return self._dedupe_comments(parsed, limit), error

    @staticmethod
    def _extract_channels_audit_counts(audit: Any) -> dict:
        if not isinstance(audit, dict):
            return {}
        pages = (audit.get("main_pagination") or {}).get("pages") or []
        if isinstance(pages, list) and pages and isinstance(pages[0], dict):
            ci = pages[0].get("count_info")
            if isinstance(ci, dict):
                return ci
        return {}

    @staticmethod
    def _backfill_channels_counts(
        content: KeywordCollectionContent,
        *,
        like_count: int = 0,
        comment_count: int = 0,
    ) -> None:
        new_likes = max(int(content.like_count or 0), max(0, int(like_count or 0)))
        new_comments = max(int(content.comment_count or 0), max(0, int(comment_count or 0)))
        if new_likes == content.like_count and new_comments == content.comment_count:
            return
        with get_session() as session:
            row = session.get(KeywordCollectionContent, content.id)
            if row is not None:
                row.like_count = max(int(row.like_count or 0), new_likes)
                row.comment_count = max(int(row.comment_count or 0), new_comments)
                session.add(row)
                session.commit()
        content.like_count = new_likes
        content.comment_count = new_comments

    async def _channels_comments(self, identity, object_id: str, limit: int,
                                 include_replies: bool, *,
                                 object_nonce_id: str = "",
                                 proto_client: ChannelsProtocolClient | None = None,
                                 source_type: str = "keyword") -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        mode = self._channels_read_mode()
        max_proto_pages = max(2, min(50, math.ceil(limit / 15) + 2))
        counts_cache = self.__dict__.setdefault("_last_channels_counts", {})
        if mode in {"protocol", "auto"} and proto_client is not None:
            comments, audit, proto_err = await proto_client.collect_comments(
                object_id,
                object_nonce_id,
                limit=limit,
                include_replies=include_replies,
                max_pages=max_proto_pages,
            )
            counts_cache[object_id] = self._extract_channels_audit_counts(audit)
            return self._dedupe_comments(comments, limit), proto_err

        return (
            [],
            "视频号关键词作品评论采集需要连接本机已登录微信（请在「设置 → 视频号微信通道」开启一键本地代理并在微信内打开一次视频号页面）",
        )

    async def _tiktok_comments(self, identity, aweme_id: str, limit: int,
                               include_replies: bool, *, author_unique_id: str = "",
                               target_url: str = "", account=None) -> tuple[list[dict], str]:
        if limit <= 0:
            return [], ""
        mode = str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native")
        if mode == "native" and account is None:
            return [], "TikTok 离线评论读取缺少账号会话"
        if mode in {"auto", "native"} and account is not None:
            direct_ua = (
                self.browser.direct_request_user_agent(identity)
                if callable(getattr(self.browser, "direct_request_user_agent", None))
                else identity.ua
            )
            client = TikTokNativeClient(
                storage_state=getattr(account, "storage_state", "") or "",
                user_agent=direct_ua,
                proxy=identity.proxy,
                locale=identity.locale,
                timezone=identity.timezone_id,
                viewport=(identity.viewport_w, identity.viewport_h),
                region=(getattr(account, "exit_country", "") or getattr(account, "fp_country", "") or "US"),
                device_seed=identity.fp_seed or str(identity.account_id or "creatorhub"),
                timeout=max(10, int(self.cfg.engine.request_timeout_seconds)),
            )
            async with client.session_scope():
                native = await client.comments(
                    aweme_id, count=limit, include_replies=include_replies,
                    author_unique_id=author_unique_id, target_url=target_url)
            if native.items or native.compatible or mode == "native":
                parsed = [
                    item for item in
                    (parse_tiktok_comment(value) for value in native.items)
                    if item
                ]
                if not include_replies:
                    parsed = [item for item in parsed if not item.get("reply_to")]
                return self._dedupe_comments(parsed, limit), native.error
            log.info(
                "TikTok 评论离线接口兼容失败，回退页面: %s (HTTP=%s, bytes=%s)",
                native.category, native.http_status, native.body_length,
            )
        raw, error = await fetch_tiktok_comments(
            self.browser, identity, aweme_id, set(), max_comments=limit,
            max_scrolls=max(1, min(20, math.ceil(limit / 10) + 1)),
            include_replies=include_replies,
            block_media=self.cfg.engine.block_media_resources,
            author_unique_id=author_unique_id, target_url=target_url)
        parsed = [item for item in (parse_tiktok_comment(value) for value in raw) if item]
        if not include_replies:
            parsed = [item for item in parsed if not item.get("reply_to")]
        return self._dedupe_comments(parsed, limit), error

    @staticmethod
    def _dedupe_comments(values: list[dict], limit: int) -> list[dict]:
        found: dict[str, dict] = {}
        for value in values:
            cid = str(value.get("comment_id") or "")
            if cid:
                found.setdefault(cid, value)
            if len(found) >= limit:
                break
        return list(found.values())[:limit]

    @staticmethod
    def _persist_comments(job_id: int, content_id: int, platform: str,
                          aweme_id: str, comments: list[dict], *, complete: bool) -> int:
        with get_session() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            content = session.get(KeywordCollectionContent, content_id)
            if not content or (content.job_id, content.platform, content.aweme_id) != (job_id, platform, aweme_id):
                return 0
            known = set(session.exec(
                select(KeywordCollectionComment.comment_id)
                .where(KeywordCollectionComment.job_id == job_id)
                .where(KeywordCollectionComment.content_id == content_id)
            ).all())
            added = 0
            for item in comments:
                cid = str(item.get("comment_id") or "").strip()
                if not cid or cid in known:
                    continue
                known.add(cid)
                session.add(KeywordCollectionComment(
                    job_id=job_id, content_id=content_id, platform=platform,
                    aweme_id=aweme_id, comment_id=cid,
                    text=item.get("text") or "",
                    user_nickname=item.get("user_nickname") or "",
                    user_sec_uid=item.get("user_sec_uid") or "",
                    ip_label=item.get("ip_label") or "",
                    like_count=int(item.get("like_count") or 0),
                    create_time=int(item.get("create_time") or 0),
                    reply_to=item.get("reply_to") or "",
                ))
                added += 1
            content.collected_comment_count = len(known)
            content.comments_complete = complete
            session.add(content)
            session.commit()
        return added
