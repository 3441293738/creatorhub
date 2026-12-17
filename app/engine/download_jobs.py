"""新作品/评论/弹幕通知推送、媒体文件下载及失败重试。"""
from __future__ import annotations

from datetime import datetime, timedelta
import asyncio
import json
import random

from sqlmodel import select

from app.browser import fetch_facebook_post_detail, fetch_rednote_note_detail, fetch_twitter_tweet_detail, fetch_xhs_note_detail, fetch_youtube_video_detail
from app.db import get_session
from app.services.task_liveness import is_task_live
from app.engine.monitor_helpers import MAX_AUTO_RETRY, _loads, _loads_list, _tiktok_download_session, log
from app.models import CommentWatch, ContentRecord, DanmakuWatch, DouyinAccount, MonitorTarget
from app.monitor_notify import (
    format_new_comment_notification,
    format_new_danmaku_notification,
    format_new_work_notification,
    parse_channel_ids_json,
    parse_notify_payload_json,
)
from app.notifier import broadcast_notification
from app.pacing import download_stagger
from app.platforms.bilibili import BilibiliClient, cookie_map_from_state as bili_cookie_map
from app.platforms.douyin.extract import Aweme, MediaItem
from app.platforms.facebook import FacebookClient, parse_facebook_aweme, post_url as fb_post_url
from app.platforms.youtube import YouTubeClient, cookie_map_from_state as yt_cookie_map, parse_youtube_aweme, video_url as yt_video_url
from app.platforms.instagram import InstagramClient
from app.platforms.rednote import parse_rednote_detail
from app.platforms.tiktok.urls import profile_url as tiktok_profile_url, video_url as tiktok_video_url
from app.platforms.twitter import TwitterClient, parse_twitter_aweme
from app.platforms.xhs import parse_note_detail
from app.progress_hub import progress_hub
from app.risk import OperationKind
from app.settings import get_setting


def _collect_comment_work_ids(aweme_id: str, comments: list) -> list[str]:
    ids: list[str] = []
    primary = str(aweme_id or "").strip()
    if primary:
        ids.append(primary)
    for c in comments or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("aweme_id") or "").strip()
        if cid and cid not in ids:
            ids.append(cid)
    return ids


def _format_comment_notification_body(
    work_desc: str,
    comments: list,
    *,
    aweme_id: str = "",
) -> str:
    head = " ".join(str(work_desc or "").split())[:20]
    work_ids = _collect_comment_work_ids(aweme_id, comments)
    lines: list[str] = []
    if head or not work_ids:
        lines.append(f"作品：{head}")
    if work_ids:
        if len(work_ids) == 1:
            lines.append(f"作品 ID：{work_ids[0]}")
        else:
            shown = "、".join(work_ids[:6])
            if len(work_ids) > 6:
                shown += f" 等 {len(work_ids)} 个"
            lines.append(f"作品 ID：{shown}")
    multi_work = len(work_ids) > 1
    for c in (comments or [])[:6]:
        nick = c.get("user_nickname") or "用户"
        content = (c.get("text") or "")[:40]
        cid = str(c.get("aweme_id") or "").strip()
        if multi_work and cid:
            lines.append(f"· [{cid}] {nick}: {content}")
        else:
            lines.append(f"· {nick}: {content}")
    if len(comments or []) > 6:
        lines.append(f"… 等共 {len(comments)} 条")
    return "\n".join(lines)


class MediaDownloadMixin:
    async def _notify_comments(
        self,
        target_name: str,
        work_desc: str,
        comments: list,
        *,
        aweme_id: str = "",
        platform: str = "",
        watch_id: int | None = None,
        xsec_token: str = "",
        author_unique_id: str = "",
        source_url: str = "",
    ):
        channel_ids: list[int] = []
        payload_cfg: dict | None = None
        watch_meta: dict[str, object] = {
            "watch_id": watch_id,
            "platform": platform,
            "target_name": target_name,
            "alias": "",
            "group_name": "",
            "tags": [],
            "sec_uid": "",
            "xsec_token": xsec_token,
        }
        if watch_id is not None:
            with get_session() as s:
                w = s.get(CommentWatch, watch_id)
                if w is not None:
                    if not bool(getattr(w, "notify_enabled", True)):
                        return
                    channel_ids = parse_channel_ids_json(getattr(w, "notify_channel_ids_json", "[]"))
                    payload_cfg = parse_notify_payload_json("comment", getattr(w, "notify_payload_json", "{}"))
                    watch_meta.update({
                        "platform": str(platform or w.platform or ""),
                        "target_name": w.alias or target_name or w.title or w.aweme_id or w.sec_uid,
                        "alias": str(w.alias or ""),
                        "group_name": str(w.group_name or ""),
                        "tags": _loads_list(w.tags),
                        "sec_uid": str(w.sec_uid or ""),
                        "xsec_token": str(xsec_token or w.xsec_token or ""),
                    })
        title, body, url, webhook_extra = format_new_comment_notification(
            watch_meta,
            work_desc,
            comments,
            payload_cfg,
            aweme_id=str(aweme_id or ""),
            xsec_token=str(xsec_token or ""),
            author_unique_id=str(author_unique_id or ""),
            source_url=str(source_url or ""),
        )
        try:
            await broadcast_notification(
                "new_comment",
                title,
                body,
                level="info",
                url=url,
                channel_ids=channel_ids or None,
                webhook_payload=webhook_extra,
            )
        except Exception as e:
            log.warning("评论通知失败: %s", e)

    async def _notify_danmaku(
        self,
        target_name: str,
        work_desc: str,
        danmakus: list,
        *,
        aweme_id: str = "",
        platform: str = "douyin",
        watch_id: int | None = None,
    ):
        channel_ids: list[int] = []
        payload_cfg: dict | None = None
        watch_meta: dict[str, object] = {
            "watch_id": watch_id,
            "platform": platform,
            "target_name": target_name,
            "alias": "",
            "group_name": "",
            "tags": [],
        }
        if watch_id is not None:
            with get_session() as s:
                w = s.get(DanmakuWatch, watch_id)
                if w is not None:
                    if not bool(getattr(w, "notify_enabled", True)):
                        return
                    channel_ids = parse_channel_ids_json(getattr(w, "notify_channel_ids_json", "[]"))
                    payload_cfg = parse_notify_payload_json("danmaku", getattr(w, "notify_payload_json", "{}"))
                    watch_meta.update({
                        "platform": str(platform or w.platform or "douyin"),
                        "target_name": w.alias or target_name or w.title or w.aweme_id or w.sec_uid,
                        "alias": str(w.alias or ""),
                        "group_name": str(w.group_name or ""),
                        "tags": _loads_list(w.tags),
                    })
        title, body, url, webhook_extra = format_new_danmaku_notification(
            watch_meta,
            work_desc,
            danmakus,
            payload_cfg,
            aweme_id=str(aweme_id or ""),
        )
        try:
            await broadcast_notification(
                "new_danmaku",
                title,
                body,
                level="info",
                url=url,
                channel_ids=channel_ids or None,
                webhook_payload=webhook_extra,
            )
        except Exception as e:
            log.warning("弹幕通知失败: %s", e)

    async def _notify_new(
        self,
        target_name: str,
        awemes: list,
        *,
        target_id: int | None = None,
        platform: str = "",
        tokens_by_id: dict[str, tuple[str, str]] | None = None,
    ):
        """有新作品时按该监控配置的渠道与内容字段推送通知。"""
        channel_ids: list[int] = []
        payload_cfg: dict | None = None
        target_meta: dict[str, object] = {
            "target_id": target_id,
            "platform": platform,
            "target_name": target_name,
            "alias": "",
            "group_name": "",
            "tags": [],
            "sec_uid": "",
        }
        if target_id is not None:
            with get_session() as s:
                t = s.get(MonitorTarget, target_id)
                if t is not None:
                    if not bool(getattr(t, "notify_enabled", True)):
                        return
                    channel_ids = parse_channel_ids_json(getattr(t, "notify_channel_ids_json", "[]"))
                    payload_cfg = parse_notify_payload_json("monitor", getattr(t, "notify_payload_json", "{}"))
                    target_meta.update({
                        "platform": str(platform or t.platform or ""),
                        "target_name": t.alias or target_name or t.nickname or t.sec_uid,
                        "alias": str(t.alias or ""),
                        "group_name": str(t.group_name or ""),
                        "tags": _loads_list(t.tags),
                        "sec_uid": str(t.sec_uid or ""),
                    })
        title, body, url, webhook_extra = format_new_work_notification(
            target_meta,
            awemes,
            payload_cfg,
            tokens_by_id=tokens_by_id,
        )
        try:
            await broadcast_notification(
                "new_work",
                title,
                body,
                level="info",
                url=url,
                channel_ids=channel_ids or None,
                webhook_payload=webhook_extra,
            )
        except Exception as e:
            log.warning("通知发送失败: %s", e)

    @staticmethod
    def _publish_download_progress(
        record_id: int,
        aweme,
        data: dict,
        *,
        target_id: int | None = None,
    ) -> None:
        dl = int(data.get("downloaded_bytes") or 0)
        tot = int(data.get("total_bytes") or 0)
        raw_pct = data.get("percent")
        if raw_pct is not None:
            pct = round(max(0.0, min(99.5, float(raw_pct))), 1)
        elif tot > 0:
            pct = round(min(99.5, (dl * 100.0) / tot), 1)
        else:
            pct = None
        extra: dict[str, object] = {"record_id": record_id}
        if target_id is not None:
            extra["target_id"] = target_id
        progress_hub.upsert(
            f"download:content:{record_id}",
            category="monitor_download",
            title=str(getattr(aweme, "desc", "") or getattr(aweme, "aweme_id", "") or f"作品 #{record_id}")[:120],
            platform=str(getattr(aweme, "platform", "") or ""),
            source_tab="monitors",
            status="running",
            phase=str(data.get("phase") or "downloading"),
            phase_label=str(data.get("phase_label") or "正在下载媒体"),
            determinate=bool(pct is not None),
            percent=pct,
            current=dl,
            total=tot,
            unit="bytes",
            speed_bps=data.get("speed_bps"),
            eta_seconds=data.get("eta_seconds"),
            extra=extra,
        )

    def _settle_interrupted_target_downloads(self, target_id: int) -> int:
        """扫描异常中止时，回收该目标下未由独立手动队列接管的 pending/downloading 下载记录。"""
        inflight: set[int] = self.__dict__.setdefault("_manual_dl_inflight", set())
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        settled_ids: list[int] = []
        with get_session() as s:
            rows = s.exec(
                select(ContentRecord)
                .where(ContentRecord.target_id == target_id)
                .where(ContentRecord.download_status.in_(("pending", "downloading")))
            ).all()
            for rec in rows:
                rid = rec.id
                if rid is None:
                    continue
                if rid in inflight:
                    continue
                live = task_map.get(rid)
                if live is not None and not live.done():
                    continue
                rec.download_status = "skipped"
                rec.next_retry_at = None
                s.add(rec)
                settled_ids.append(rid)
            if settled_ids:
                s.commit()
        for rid in settled_ids:
            progress_hub.unregister_cancel(f"download:content:{rid}")
            progress_hub.remove(f"download:content:{rid}")
        return len(settled_ids)

    async def cancel_content_download(
        self,
        record_id: int,
        *,
        clear_error: bool = True,
        timeout: float = 1.5,
    ) -> bool:
        """立即取消单条监控作品的在途或排队下载，落库为 skipped 并释放进度总线。"""
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        canceled_set: set[int] = self.__dict__.setdefault("_canceled_content_downloads", set())
        inflight: set[int] = self.__dict__.setdefault("_manual_dl_inflight", set())
        canceled_set.add(record_id)
        task = task_map.get(record_id)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await asyncio.wait({task}, timeout=max(0.1, float(timeout)))
            except Exception:
                pass
        if task_map.get(record_id) is task:
            task_map.pop(record_id, None)
        inflight.discard(record_id)
        progress_hub.unregister_cancel(f"download:content:{record_id}")
        changed = False
        with get_session() as s:
            rec = s.get(ContentRecord, record_id)
            if rec and rec.download_status in {"pending", "downloading", "failed"}:
                rec.download_status = "skipped"
                rec.next_retry_at = None
                if clear_error:
                    rec.error = ""
                s.add(rec)
                s.commit()
                changed = True
            elif rec and rec.download_status == "skipped":
                changed = True
        progress_hub.remove(f"download:content:{record_id}")
        canceled_set.discard(record_id)
        return changed

    async def _download(self, record_id: int, aweme, base_dir: str = "", proxy: str = "",
                        *, user_agent: str = "", cookies=None, referer: str = "",
                        target_id: int | None = None) -> bool:
        title = str(getattr(aweme, "desc", "") or getattr(aweme, "aweme_id", "") or f"作品 #{record_id}")[:120]
        pf = str(getattr(aweme, "platform", "") or "")
        extra: dict[str, object] = {"record_id": record_id}
        if target_id is not None:
            extra["target_id"] = target_id
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        cur_task = asyncio.current_task()
        registered_self = False
        owner = task_map.get(record_id)
        if owner is not None and owner is not cur_task and not owner.done():
            return False
        if cur_task is not None and (owner is None or owner.done()):
            task_map[record_id] = cur_task
            registered_self = True
        progress_hub.register_cancel(
            f"download:content:{record_id}",
            lambda rid=record_id: self.cancel_content_download(rid),
        )
        try:
            await download_stagger(0.15, 0.6)
            async with self._sem:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if not rec or rec.download_status in {"done", "skipped"}:
                        return bool(rec and rec.download_status == "done")
                    rec.download_status = "downloading"
                    rec.error = ""
                    s.add(rec); s.commit()
                progress_hub.upsert(
                    f"download:content:{record_id}",
                    immediate=True,
                    category="monitor_download",
                    title=title,
                    platform=pf,
                    source_tab="monitors",
                    status="running",
                    phase="downloading",
                    phase_label="开始下载媒体",
                    determinate=False,
                    percent=None,
                    unit="bytes",
                    cancelable=True,
                    extra=extra,
                )
                try:
                    ok, path, err = await self.downloader.download_aweme(
                        aweme, base_dir, self._dl_proxy(proxy), user_agent=user_agent,
                        cookies=cookies, referer=referer,
                        on_progress=lambda d: self._publish_download_progress(
                            record_id, aweme, d, target_id=target_id
                        ),
                    )
                except asyncio.CancelledError:
                    with get_session() as s:
                        rec = s.get(ContentRecord, record_id)
                        if rec and rec.download_status in {"pending", "downloading"}:
                            rec.download_status = "skipped"
                            rec.next_retry_at = None
                            s.add(rec); s.commit()
                    progress_hub.upsert(
                        f"download:content:{record_id}",
                        immediate=True,
                        category="monitor_download",
                        title=title,
                        platform=pf,
                        source_tab="monitors",
                        status="canceled",
                        phase="canceled",
                        phase_label="已取消",
                        determinate=False,
                        percent=None,
                        cancelable=False,
                        extra=extra,
                    )
                    raise
                except Exception as exc:
                    ok, path, err = False, "", str(exc)[:300]
                progress_hub.upsert(
                    f"download:content:{record_id}",
                    immediate=True,
                    category="monitor_download",
                    title=title,
                    platform=pf,
                    source_tab="monitors",
                    status="completed" if ok else "failed",
                    phase="completed" if ok else "failed",
                    phase_label="下载完成" if ok else "下载失败",
                    error="" if ok else str(err or ""),
                    determinate=True if ok else False,
                    percent=100.0 if ok else None,
                    cancelable=False,
                    extra=extra,
                )
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.download_status = "done" if ok else "failed"
                        rec.local_path = path
                        rec.error = err
                        s.add(rec); s.commit()
                return bool(ok)
        except asyncio.CancelledError:
            with get_session() as s:
                rec = s.get(ContentRecord, record_id)
                if rec and rec.download_status in {"pending", "downloading"}:
                    rec.download_status = "skipped"
                    rec.next_retry_at = None
                    s.add(rec); s.commit()
            progress_hub.update_if_exists(
                f"download:content:{record_id}",
                immediate=True,
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        finally:
            if registered_self and task_map.get(record_id) is cur_task:
                task_map.pop(record_id, None)
            progress_hub.unregister_cancel(f"download:content:{record_id}")

    async def _run_monitor_downloads(
        self,
        target_id: int,
        download_jobs: list[dict],
        *,
        total_new: int = 0,
    ) -> dict[str, int]:
        """统一调度全平台主页监控新增作品的并发下载，并实时推送队列、下载进度与父扫描阶段。"""
        if not download_jobs:
            return {"total": 0, "ok": 0, "failed": 0}

        total_dl = len(download_jobs)
        scan_key = f"monitor_scan:{target_id}"
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        canceled_set: set[int] = self.__dict__.setdefault("_canceled_content_downloads", set())
        for job in download_jobs:
            rid = int(job["record_id"])
            aw = job["aweme"]
            title = str(getattr(aw, "desc", "") or getattr(aw, "aweme_id", "") or f"作品 #{rid}")[:120]
            pf = str(getattr(aw, "platform", "") or "")
            progress_hub.upsert(
                f"download:content:{rid}",
                immediate=True,
                category="monitor_download",
                title=title,
                platform=pf,
                source_tab="monitors",
                status="queued",
                phase="queued",
                phase_label="等待下载队列",
                determinate=False,
                percent=None,
                unit="bytes",
                cancelable=True,
                extra={"record_id": rid, "target_id": target_id},
            )
            progress_hub.register_cancel(
                f"download:content:{rid}",
                lambda _rid=rid: self.cancel_content_download(_rid),
            )

        done_dl = 0
        ok_dl = 0
        fail_dl = 0

        def _sync_scan_progress(immediate: bool = True) -> None:
            prefix = f"已入库 {total_new} 条，" if total_new else ""
            detail = (
                f"成功 {ok_dl}" + (f" · 失败 {fail_dl}" if fail_dl else "")
                if done_dl
                else f"共 {total_dl} 条媒体待下载"
            )
            progress_hub.update_if_exists(
                scan_key,
                immediate=immediate,
                phase="downloading",
                phase_label=f"{prefix}正在下载媒体 ({done_dl}/{total_dl})",
                detail=detail,
                determinate=True,
                current=done_dl,
                total=total_dl,
                unit="items",
            )

        _sync_scan_progress(immediate=True)

        async def _run_one(job: dict) -> None:
            nonlocal done_dl, ok_dl, fail_dl
            rid = int(job["record_id"])
            try:
                ok = await self._download(
                    rid,
                    job["aweme"],
                    str(job.get("base_dir") or ""),
                    str(job.get("proxy") or ""),
                    user_agent=str(job.get("user_agent") or ""),
                    cookies=job.get("cookies"),
                    referer=str(job.get("referer") or ""),
                    target_id=target_id,
                )
            except asyncio.CancelledError:
                if rid in canceled_set:
                    canceled_set.discard(rid)
                    done_dl += 1
                    _sync_scan_progress(immediate=True)
                    return
                raise
            finally:
                cur = asyncio.current_task()
                if cur is not None and task_map.get(rid) is cur:
                    task_map.pop(rid, None)
            done_dl += 1
            if ok:
                ok_dl += 1
            else:
                fail_dl += 1
            _sync_scan_progress(immediate=True)

        child_tasks: list[tuple[int, asyncio.Task]] = []
        for job in download_jobs:
            rid = int(job["record_id"])
            t = asyncio.create_task(_run_one(job))
            task_map[rid] = t
            child_tasks.append((rid, t))
        try:
            await asyncio.gather(*(t for _, t in child_tasks))
        except asyncio.CancelledError:
            for _, t in child_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*(t for _, t in child_tasks), return_exceptions=True)
            rem_ids = [rid for rid, _ in child_tasks]
            with get_session() as s:
                for rec in s.exec(
                    select(ContentRecord)
                    .where(ContentRecord.id.in_(rem_ids))
                    .where(ContentRecord.download_status.in_(("pending", "downloading")))
                ).all():
                    rec.download_status = "skipped"
                    rec.next_retry_at = None
                    s.add(rec)
                s.commit()
            for rid in rem_ids:
                progress_hub.unregister_cancel(f"download:content:{rid}")
                progress_hub.remove(f"download:content:{rid}")
            raise
        finally:
            for rid, t in child_tasks:
                if task_map.get(rid) is t:
                    task_map.pop(rid, None)
        return {"total": total_dl, "ok": ok_dl, "failed": fail_dl}

    # ── 失败重试 ──
    def _rebuild_aweme(self, rec: ContentRecord, author_name: str) -> Aweme:
        aw = Aweme(aweme_id=rec.aweme_id, desc=rec.desc, create_time=rec.create_time,
                   author_name=author_name, media_type=rec.media_type,
                   cover=rec.cover_url or None,
                   quality_label=rec.quality or "",
                   object_nonce_id=rec.xsec_token if rec.platform == "shipinhao" else "")
        aw.platform = rec.platform or "douyin"
        for m in _loads_list(rec.media_json) if rec.media_json else []:
            if not isinstance(m, dict) or not m.get("url"):
                continue
            aw.medias.append(MediaItem(
                url=m["url"],
                kind=m.get("kind", "video"),
                ext=m.get("ext", "mp4"),
                index=m.get("index", 0),
                decode_key=str(m.get("decode_key") or ""),
                audio_url=str(m.get("audio_url") or ""),
            ))
        return aw

    async def retry_download(self, record_id: int, *, automatic: bool = False) -> dict:
        """重新下载某条作品(用入库时存下的媒体直链;直链可能过期则需重抓目标)。
        小红书:若当初连详情都没拿到(无媒体快照),这里会用 xsec_token 重新拉一次详情。"""
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        cur_task = asyncio.current_task()
        registered_self = False
        owner = task_map.get(record_id)
        if owner is not None and owner is not cur_task and not owner.done():
            return {"ok": False, "error": "该作品正在下载，请勿重复提交"}
        if automatic:
            with get_session() as s:
                row = s.get(ContentRecord, record_id)
                target = s.get(MonitorTarget, row.target_id) if row else None
                if (not row or not target or not target.enabled or not target.download_enabled
                        or target.platform != row.platform or row.download_status != "failed"
                        or row.retry_count >= MAX_AUTO_RETRY or is_task_live(self, "monitor_downloads", row)
                        or (row.next_retry_at and row.next_retry_at > datetime.utcnow())):
                    return {"ok": False, "skipped": True}
        if cur_task is not None and (owner is None or owner.done()):
            task_map[record_id] = cur_task
            registered_self = True
        progress_hub.register_cancel(
            f"download:content:{record_id}",
            lambda rid=record_id: self.cancel_content_download(rid),
        )
        try:
            return await self._retry_download_body(record_id)
        except asyncio.CancelledError:
            with get_session() as s:
                rec = s.get(ContentRecord, record_id)
                if rec and rec.download_status in {"pending", "downloading"}:
                    rec.download_status = "skipped"
                    rec.next_retry_at = None
                    s.add(rec)
                    s.commit()
            progress_hub.update_if_exists(
                f"download:content:{record_id}",
                immediate=True,
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        except Exception as exc:
            err_msg = (str(exc) or repr(exc))[:300]
            log.warning("重新下载作品异常(record=%s): %s", record_id, exc)
            with get_session() as s:
                rec = s.get(ContentRecord, record_id)
                if rec and rec.download_status in {"pending", "downloading"}:
                    rec.download_status = "failed"
                    rec.error = err_msg
                    rec.retry_count = (rec.retry_count or 0) + 1
                    backoff_sec = min(1800.0, 120.0 * (2 ** max(0, int(rec.retry_count or 1) - 1)))
                    rec.next_retry_at = datetime.utcnow() + timedelta(
                        seconds=backoff_sec * random.uniform(0.85, 1.35)
                    )
                    s.add(rec)
                    s.commit()
            progress_hub.update_if_exists(
                f"download:content:{record_id}",
                immediate=True,
                status="failed",
                phase="failed",
                phase_label="下载失败",
                error=err_msg,
                determinate=False,
                percent=None,
                cancelable=False,
            )
            return {"ok": False, "error": err_msg}
        finally:
            if registered_self and task_map.get(record_id) is cur_task:
                task_map.pop(record_id, None)
            progress_hub.unregister_cancel(f"download:content:{record_id}")

    async def _retry_download_body(self, record_id: int) -> dict:
        with get_session() as s:
            rec = s.get(ContentRecord, record_id)
            if not rec:
                return {"ok": False, "error": "记录不存在"}
            t = s.get(MonitorTarget, rec.target_id)
            base_dir = (t.download_dir if t else "") or get_setting(
                "download_dir", self.cfg.engine.media_dir)
            author_name = (t.nickname if t else "") or ""
            platform = rec.platform or "douyin"
            note_id = rec.aweme_id
            note_tok = rec.xsec_token or ""
            note_source = rec.xsec_source or ""
            kind = (t.target_kind if t else "creator")
            account_id = t.account_id if t else None
            acc_state = ""
            acc_proxy = ""
            acc = None
            identity = None
            if t and t.account_id:
                acc = s.get(DouyinAccount, t.account_id)
                if acc:
                    acc_state = acc.storage_state or ""
                    acc_proxy = acc.proxy or ""
                    identity_for = getattr(self.browser, "identity_for", None)
                    if callable(identity_for):
                        identity = identity_for(acc)
            media_json = rec.media_json
            aw = self._rebuild_aweme(rec, author_name)
            if platform == "tiktok" and t and t.sec_uid:
                aw.author_unique_id = t.sec_uid
                aw.source_url = tiktok_video_url(aw.aweme_id, t.sec_uid)
            needs_xhs_refetch = platform in {"xhs", "rednote"} and (
                not media_json or not aw.medias)
            needs_bili_refetch = platform == "bilibili" and (
                not media_json or not aw.medias)
            needs_ig_refetch = platform == "instagram" and (
                not media_json or not aw.medias)
            needs_tw_refetch = platform == "twitter" and (
                not media_json or not aw.medias)
            needs_fb_refetch = platform == "facebook" and (
                not media_json or not aw.medias)
            needs_yt_refetch = platform == "youtube" and (
                not media_json or not aw.medias)
            target_id = rec.target_id
            rec.download_status = "downloading"
            rec.error = ""
            if not needs_xhs_refetch and not needs_bili_refetch and not needs_ig_refetch and not needs_tw_refetch and not needs_fb_refetch and not needs_yt_refetch:
                rec.retry_count = (rec.retry_count or 0) + 1
            s.add(rec); s.commit()

        retry_title = str(getattr(aw, "desc", "") or getattr(aw, "aweme_id", "") or f"作品 #{record_id}")[:120]
        retry_extra: dict[str, object] = {"record_id": record_id}
        if target_id is not None:
            retry_extra["target_id"] = target_id
        progress_hub.upsert(
            f"download:content:{record_id}",
            immediate=True,
            category="monitor_download",
            title=retry_title,
            platform=str(platform or ""),
            source_tab="monitors",
            status="running",
            phase="downloading",
            phase_label="正在准备下载媒体",
            determinate=False,
            percent=None,
            unit="bytes",
            extra=retry_extra,
        )

        def _fail_retry(err_msg: str) -> dict:
            progress_hub.upsert(
                f"download:content:{record_id}",
                immediate=True,
                category="monitor_download",
                title=retry_title,
                platform=str(platform or ""),
                source_tab="monitors",
                status="failed",
                phase="failed",
                phase_label="下载失败",
                error=str(err_msg or "")[:300],
                determinate=False,
                percent=None,
                extra=retry_extra,
            )
            return {"ok": False, "error": err_msg}

        if platform == "youtube" and (not media_json or not aw.medias):
            aw.source_url = aw.source_url or yt_video_url(note_id)
            aw.medias = [MediaItem(url=aw.source_url, kind="video", ext="mp4", index=0)]
            media_json = json.dumps([{"url": aw.source_url, "kind": "video", "ext": "mp4", "index": 0}])
            with get_session() as s:
                rec = s.get(ContentRecord, record_id)
                if rec:
                    rec.retry_count = (rec.retry_count or 0) + 1
                    rec.media_json = media_json
                    s.add(rec); s.commit()

        if platform == "facebook" and (not media_json or not aw.medias):
            async def _refetch_fb():
                target_u = aw.source_url or (note_id if str(note_id).startswith("http") else fb_post_url(note_id))
                fcli = FacebookClient(
                    acc_state,
                    self._direct_request_ua(identity if identity is not None else acc),
                    proxy=acc_proxy,
                    timeout=self.cfg.engine.request_timeout_seconds,
                )
                async with fcli.session_scope():
                    aw_f, err_f = await fcli.fetch_post_detail(target_u)
                if (aw_f is None or not aw_f.medias) and identity is not None:
                    raw_node, b_err = await fetch_facebook_post_detail(self.browser, identity, target_u)
                    if raw_node:
                        aw_f = parse_facebook_aweme(raw_node)
                    err_f = err_f or b_err
                return aw_f, err_f or ""

            if account_id:
                aw2, _fb_err = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_fb,
                    empty_result=None,
                )
            else:
                aw2, _fb_err = await _refetch_fb()
            if aw2 and aw2.medias:
                aw = aw2
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.media_json = media_json
                        s.add(rec); s.commit()

        if platform == "twitter" and (not media_json or not aw.medias):
            async def _refetch_tw():
                tcli = TwitterClient(
                    acc_state,
                    self._direct_request_ua(identity if identity is not None else acc),
                    proxy=acc_proxy,
                    timeout=self.cfg.engine.request_timeout_seconds,
                )
                async with tcli.session_scope():
                    aw_t, _raw_t, err_t = await tcli.fetch_tweet_syndication(note_id)
                if (aw_t is None or not aw_t.medias) and identity is not None:
                    raw_node, b_err = await fetch_twitter_tweet_detail(
                        self.browser, identity, note_id, block_media=self.cfg.engine.block_media_resources
                    )
                    if raw_node:
                        aw_t = parse_twitter_aweme(raw_node)
                    err_t = err_t or b_err
                return aw_t, err_t or ""

            if account_id:
                aw2, tw_err = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_tw,
                    empty_result=None,
                )
            else:
                aw2, tw_err = await _refetch_tw()
            if aw2 and aw2.medias:
                aw = aw2
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.media_json = media_json
                        s.add(rec); s.commit()
            else:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.download_status = "failed"
                        rec.error = tw_err or "重拉 Twitter 推文详情仍无可用媒体直链(可能为纯文本推文)"
                        s.add(rec); s.commit()
                return _fail_retry(tw_err or "重拉 Twitter 推文详情仍无可用媒体直链")

        if platform == "instagram" and (not media_json or not aw.medias):
            async def _refetch_ig():
                icli = InstagramClient(
                    acc_state,
                    self._direct_request_ua(identity if identity is not None else acc),
                    proxy=acc_proxy,
                    timeout=self.cfg.engine.request_timeout_seconds,
                    account_seed=(
                        (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                        if identity is not None
                        else (acc.fp_seed or acc.profile_dir or "" if acc else "")
                    ),
                    timezone_id=(
                        getattr(identity, "timezone_id", "America/New_York")
                        if identity is not None
                        else (acc.timezone_id or "America/New_York" if acc else "America/New_York")
                    ),
                )
                async with icli.session_scope():
                    aw_i, _raw_m, err_i = await icli.fetch_media_info(note_id)
                return aw_i, err_i or ""

            if account_id:
                aw2, ig_err = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_ig,
                    empty_result=None,
                )
            else:
                aw2, ig_err = await _refetch_ig()
            if aw2 and aw2.medias:
                aw = aw2
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.media_json = media_json
                        s.add(rec); s.commit()
            else:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.download_status = "failed"
                        rec.error = ig_err or "重拉 Instagram 作品详情仍无可用媒体直链"
                        s.add(rec); s.commit()
                return _fail_retry(ig_err or "重拉 Instagram 作品详情仍无可用媒体直链")

        if platform == "bilibili" and (not media_json or not aw.medias):
            async def _refetch_bili():
                bcli = BilibiliClient(
                    acc_state,
                    self._direct_request_ua(identity if identity is not None else acc),
                    proxy=acc_proxy,
                    timeout=self.cfg.engine.request_timeout_seconds,
                )
                async with bcli.session_scope():
                    return await bcli.fetch_aweme_by_work(note_id, with_play_url=True)

            if account_id:
                aw2, berr = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_bili,
                    empty_result=None,
                )
            else:
                aw2, berr = await _refetch_bili()
            if aw2 and aw2.medias:
                aw = aw2
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                        **(
                            {"audio_url": m.audio_url}
                            if getattr(m, "audio_url", "")
                            else {}
                        ),
                    }
                    for m in aw.medias
                ])
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.media_json = media_json
                        s.add(rec); s.commit()
            else:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.retry_count = (rec.retry_count or 0) + 1
                        rec.download_status = "failed"
                        rec.error = berr or "重拉 B 站稿件详情仍无可用直链"
                        s.add(rec); s.commit()
                return _fail_retry(berr or "重拉 B 站稿件详情仍无可用直链")

        # 小红书 / 海外小红书:无媒体快照时,重新拉详情补齐媒体直链
        if platform == "rednote" and (not media_json or not aw.medias):
            rmode = self._rednote_read_mode()
            rcli = (
                self._rednote_client(identity, acc_state, acc_proxy)
                if rmode in {"api", "hybrid"}
                else None
            )
            use_browser = rmode == "browser" or rcli is None
            if not account_id:
                derr = "监控目标未绑定海外小红书账号,请先编辑监控并选择账号"
            else:
                async def _refetch_rn_detail():
                    try:
                        if not use_browser and rcli is not None:
                            try:
                                async with rcli.session_scope():
                                    detail = await rcli.note_detail(
                                        note_id, xsec_token=note_tok,
                                        xsec_source=note_source or ("pc_search" if kind == "keyword" else "pc_user"))
                                if detail or rmode == "api":
                                    return detail, ""
                            except Exception as api_exc:
                                if rmode == "api":
                                    return {}, str(api_exc)
                        if identity is None:
                            return {}, "缺少浏览器身份"
                        return await fetch_rednote_note_detail(
                            self.browser, identity, note_id,
                            xsec_token=note_tok,
                            xsec_source=note_source or ("pc_search" if kind == "keyword" else "pc_feed"),
                            block_media=self.cfg.engine.block_media_resources)
                    except Exception as exc:
                        return {}, str(exc)

                card, derr = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_rn_detail,
                    empty_result={})
                if not str(derr or "").startswith("risk_deferred:"):
                    with get_session() as s:
                        rec = s.get(ContentRecord, record_id)
                        if rec:
                            rec.retry_count = (rec.retry_count or 0) + 1
                            s.add(rec); s.commit()
            aw2 = parse_rednote_detail(card or {}, {"note_id": note_id}) if (account_id and card) else None
            if aw2 and aw2.medias:
                aw = aw2
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.media_type = aw.media_type
                        rec.create_time = aw.create_time or rec.create_time
                        rec.like_count = aw.like_count or rec.like_count
                        rec.comment_count = aw.comment_count or rec.comment_count
                        rec.cover_url = aw.cover or rec.cover_url
                        rec.media_json = json.dumps([{"url": m.url, "kind": m.kind,
                                                      "ext": m.ext, "index": m.index}
                                                     for m in aw.medias])
                        s.add(rec); s.commit()
            else:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.download_status = "failed"
                        rec.error = derr or "重拉海外小红书详情仍无媒体(笔记可能已删/私密)"
                        s.add(rec); s.commit()
                return _fail_retry(derr or "重拉海外小红书详情仍无媒体")
        elif platform == "xhs" and (not media_json or not aw.medias):
            browser_reads = bool(identity is not None and self._xhs_browser_reads_enabled(identity))
            client = None if browser_reads else self._xhs_client(
                identity, acc_state, acc_proxy)
            if not account_id:
                derr = "监控目标未绑定小红书账号,请先编辑监控并选择账号"
            elif browser_reads or client:
                derr = ""
            else:
                derr = "账号登录态缺少 a1,请重新扫码登录"
            card = {}
            if browser_reads or client:
                async def _refetch_note_detail():
                    try:
                        if browser_reads:
                            return await fetch_xhs_note_detail(
                                self.browser, identity, note_id,
                                xsec_token=note_tok,
                                xsec_source=note_source or ("pc_search" if kind == "keyword"
                                             else "pc_feed"),
                                block_media=self.cfg.engine.block_media_resources)
                        detail = await client.note_detail(
                            note_id, xsec_token=note_tok,
                            xsec_source=note_source or ("pc_search" if kind == "keyword"
                                         else "pc_user"))
                        return detail, ""
                    except Exception as exc:
                        return {}, str(exc)

                card, derr = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY,
                    f"retry-download:{record_id}", _refetch_note_detail,
                    empty_result={})
                if not str(derr or "").startswith("risk_deferred:"):
                    with get_session() as s:
                        rec = s.get(ContentRecord, record_id)
                        if rec:
                            rec.retry_count = (rec.retry_count or 0) + 1
                            s.add(rec)
                            s.commit()
            aw2 = parse_note_detail(card or {}, {"note_id": note_id}) if card else None
            if aw2 and aw2.medias:
                aw = aw2
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.media_type = aw.media_type
                        rec.create_time = aw.create_time or rec.create_time
                        rec.like_count = aw.like_count or rec.like_count
                        rec.comment_count = aw.comment_count or rec.comment_count
                        rec.cover_url = aw.cover or rec.cover_url
                        rec.media_json = json.dumps([{"url": m.url, "kind": m.kind,
                                                      "ext": m.ext, "index": m.index}
                                                     for m in aw.medias])
                        s.add(rec); s.commit()
            else:
                with get_session() as s:
                    rec = s.get(ContentRecord, record_id)
                    if rec:
                        rec.download_status = "failed"
                        rec.error = derr or "重拉详情仍无媒体(笔记可能已删/私密)"
                        s.add(rec); s.commit()
                return _fail_retry(derr or "重拉详情仍无媒体")
        elif not media_json or not aw.medias:
            with get_session() as s:
                rec = s.get(ContentRecord, record_id)
                if rec:
                    rec.download_status = "failed"
                    rec.error = "无媒体直链快照,请对该目标重新抓取"
                    s.add(rec); s.commit()
            return _fail_retry("无媒体直链快照")

        download_ua = ""
        download_cookies = None
        download_referer = ""
        if platform == "tiktok" and acc is not None and identity is not None:
            download_ua, download_cookies = _tiktok_download_session(
                acc, identity, self.cfg.engine.user_agent)
            download_referer = aw.source_url or tiktok_profile_url(
                t.sec_uid if t else "")
        elif platform == "bilibili":
            download_ua = self._direct_request_ua(identity if identity is not None else acc)
            if acc_state:
                download_cookies = bili_cookie_map(acc_state)
            download_referer = aw.source_url or f"https://www.bilibili.com/video/{note_id}"
        elif platform == "instagram":
            download_ua = self._direct_request_ua(identity if identity is not None else acc)
            download_referer = "https://www.instagram.com/"
        elif platform == "twitter":
            download_ua = self._direct_request_ua(identity if identity is not None else acc)
            download_referer = "https://x.com/"
        elif platform == "facebook":
            download_ua = self._direct_request_ua(identity if identity is not None else acc)
            download_referer = "https://www.facebook.com/"
        elif platform == "youtube":
            download_ua = self._direct_request_ua(identity if identity is not None else acc)
            download_referer = "https://www.youtube.com/"
            if acc_state:
                download_cookies = yt_cookie_map(acc_state)
        dl_progress_cb = lambda d: self._publish_download_progress(record_id, aw, d, target_id=target_id)
        ok, path, err = await self.downloader.download_aweme(
            aw, base_dir, self._dl_proxy(acc_proxy), user_agent=download_ua,
            cookies=download_cookies, referer=download_referer,
            on_progress=dl_progress_cb,
        )
        if not ok and platform == "bilibili" and not needs_bili_refetch and "403" in str(err):
            # B 站 CDN 防盗链签名过期时自动重拉一次最新直链重试下载
            bcli_refresh = BilibiliClient(
                acc_state,
                download_ua or self.cfg.engine.user_agent,
                proxy=acc_proxy,
                timeout=self.cfg.engine.request_timeout_seconds,
            )
            async with bcli_refresh.session_scope():
                aw_fresh, _ = await bcli_refresh.fetch_aweme_by_work(note_id, with_play_url=True)
            if aw_fresh and aw_fresh.medias:
                aw = aw_fresh
                ok, path, err = await self.downloader.download_aweme(
                    aw, base_dir, self._dl_proxy(acc_proxy), user_agent=download_ua,
                    cookies=download_cookies, referer=download_referer,
                    on_progress=lambda d: self._publish_download_progress(record_id, aw, d, target_id=target_id),
                )
        elif not ok and platform == "instagram" and not needs_ig_refetch and "403" in str(err):
            icli_refresh = InstagramClient(
                acc_state,
                download_ua or self.cfg.engine.user_agent,
                proxy=acc_proxy,
                timeout=self.cfg.engine.request_timeout_seconds,
            )
            async with icli_refresh.session_scope():
                aw_fresh, _raw_m, _ = await icli_refresh.fetch_media_info(note_id)
            if aw_fresh and aw_fresh.medias:
                aw = aw_fresh
                ok, path, err = await self.downloader.download_aweme(
                    aw, base_dir, self._dl_proxy(acc_proxy), user_agent=download_ua,
                    cookies=download_cookies, referer=download_referer,
                    on_progress=lambda d: self._publish_download_progress(record_id, aw, d, target_id=target_id),
                )
        elif not ok and platform == "twitter" and not needs_tw_refetch and "403" in str(err):
            tcli_refresh = TwitterClient(
                acc_state,
                download_ua or self.cfg.engine.user_agent,
                proxy=acc_proxy,
                timeout=self.cfg.engine.request_timeout_seconds,
            )
            async with tcli_refresh.session_scope():
                aw_fresh, _raw_t, _ = await tcli_refresh.fetch_tweet_syndication(note_id)
            if aw_fresh and aw_fresh.medias:
                aw = aw_fresh
                ok, path, err = await self.downloader.download_aweme(
                    aw, base_dir, self._dl_proxy(acc_proxy), user_agent=download_ua,
                    cookies=download_cookies, referer=download_referer,
                    on_progress=lambda d: self._publish_download_progress(record_id, aw, d, target_id=target_id),
                )
        with get_session() as s:
            rec = s.get(ContentRecord, record_id)
            if rec:
                rec.download_status = "done" if ok else "failed"
                rec.local_path = path
                rec.error = err
                if ok:
                    rec.next_retry_at = None
                else:
                    backoff_sec = min(1800.0, 120.0 * (2 ** max(0, int(rec.retry_count or 1) - 1)))
                    rec.next_retry_at = datetime.utcnow() + timedelta(
                        seconds=backoff_sec * random.uniform(0.85, 1.35)
                    )
                s.add(rec); s.commit()
        progress_hub.upsert(
            f"download:content:{record_id}",
            immediate=True,
            category="monitor_download",
            title=str(getattr(aw, "desc", "") or getattr(aw, "aweme_id", "") or f"作品 #{record_id}")[:120],
            platform=str(platform or ""),
            source_tab="monitors",
            status="completed" if ok else "failed",
            phase="completed" if ok else "failed",
            phase_label="下载完成" if ok else "下载失败",
            error="" if ok else str(err or ""),
            determinate=True if ok else False,
            percent=100.0 if ok else None,
            extra=retry_extra,
        )
        return {"ok": ok, "error": err}

    def enqueue_batch_content_downloads(self, record_ids: list[int]) -> dict:
        """把多条未下载/失败的监控作品投入后台异步下载队列，受下载信号量限流。"""
        from app import runtime as app_runtime
        from app.services import contents as contents_service

        inflight: set[int] = self.__dict__.setdefault("_manual_dl_inflight", set())
        task_map: dict[int, asyncio.Task] = self.__dict__.setdefault("_content_download_tasks", {})
        queued_ids: list[int] = []
        skipped_done = 0
        skipped_running = 0
        missing = 0

        with get_session() as s:
            for rid in record_ids:
                rec = s.get(ContentRecord, rid)
                if rec is None:
                    missing += 1
                    continue
                if rid in inflight or (rid in task_map and not task_map[rid].done()):
                    skipped_running += 1
                    continue
                if rec.download_status == "done" and contents_service._content_local_media_paths(rec):
                    skipped_done += 1
                    continue
                rec.download_status = "pending"
                rec.error = ""
                rec.next_retry_at = None
                s.add(rec)
                inflight.add(rid)
                queued_ids.append(rid)
                progress_hub.upsert(
                    f"download:content:{rid}",
                    immediate=True,
                    category="monitor_download",
                    title=str(rec.desc or rec.aweme_id or f"作品 #{rid}")[:120],
                    platform=str(rec.platform or ""),
                    source_tab="monitors",
                    status="queued",
                    phase="queued",
                    phase_label="已加入批量下载队列",
                    determinate=False,
                    percent=None,
                    unit="bytes",
                    cancelable=True,
                    extra={"record_id": rid},
                )
                progress_hub.register_cancel(
                    f"download:content:{rid}",
                    lambda _rid=rid: self.cancel_content_download(_rid),
                )
            if queued_ids:
                s.commit()

        async def _run_one(rid: int) -> None:
            try:
                await download_stagger(0.15, 0.5)
                async with self._sem:
                    await self.retry_download(rid)
            except asyncio.CancelledError:
                with get_session() as s:
                    rec = s.get(ContentRecord, rid)
                    if rec and rec.download_status in {"pending", "downloading"}:
                        rec.download_status = "skipped"
                        rec.next_retry_at = None
                        s.add(rec)
                        s.commit()
                progress_hub.remove(f"download:content:{rid}")
                raise
            except Exception as exc:
                log.warning("批量补下载异常(record=%s): %s", rid, exc)
                with get_session() as s:
                    rec = s.get(ContentRecord, rid)
                    if rec and rec.download_status != "done":
                        rec.download_status = "failed"
                        rec.error = str(exc)[:300]
                        s.add(rec)
                        s.commit()
                progress_hub.upsert(
                    f"download:content:{rid}",
                    immediate=True,
                    category="monitor_download",
                    title=f"作品 #{rid}",
                    source_tab="monitors",
                    status="failed",
                    phase="failed",
                    phase_label="下载失败",
                    error=str(exc)[:300],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"record_id": rid},
                )
            finally:
                inflight.discard(rid)
                cur = asyncio.current_task()
                if cur is not None and task_map.get(rid) is cur:
                    task_map.pop(rid, None)
                progress_hub.unregister_cancel(f"download:content:{rid}")

        for rid in queued_ids:
            bg_task = asyncio.create_task(_run_one(rid))
            task_map[rid] = bg_task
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

    async def _retry_failed(self):
        """自动重试可安全复用媒体快照的失败作品(带指数退避与单轮并发限流)。"""
        now = datetime.utcnow()
        with get_session() as s:
            rows = s.exec(
                select(ContentRecord.id, ContentRecord.platform, ContentRecord.media_json, ContentRecord.target_id)
                .join(MonitorTarget, ContentRecord.target_id == MonitorTarget.id)
                .where(ContentRecord.download_status == "failed",
                       ContentRecord.retry_count < MAX_AUTO_RETRY,
                       (ContentRecord.next_retry_at.is_(None)) | (ContentRecord.next_retry_at <= now),
                       MonitorTarget.enabled.is_(True), MonitorTarget.download_enabled.is_(True),
                       MonitorTarget.platform == ContentRecord.platform)
                .order_by(ContentRecord.next_retry_at, ContentRecord.id)
                .execution_options(yield_per=64))
            ids = []
            for record in rows:
                if is_task_live(self, "monitor_downloads", record):
                    continue
                if record.platform in {"xhs", "rednote"}:
                    media = _loads(record.media_json)
                    if not isinstance(media, list) or not any(
                            isinstance(item, dict) and isinstance(item.get("url"), str)
                            and item["url"].strip() for item in media):
                        continue
                ids.append(record.id)
                if len(ids) >= 3:
                    break
        for rid in ids:
            # 单条下载取消只终止它自己的协程，不能将主轮询协程登记为下载任务。
            result, = await asyncio.gather(self.retry_download(rid, automatic=True), return_exceptions=True)
            if isinstance(result, Exception):
                log.warning("自动重试下载 #%s 失败: %s", rid, result)
