"""哔哩哔哩、Instagram、X (Twitter)、Facebook 与 YouTube 主页作品监控扫描。"""
from __future__ import annotations

from datetime import datetime
import asyncio
import json
import random

from sqlmodel import select

from app.browser import fetch_bili_videos, fetch_facebook_comments, fetch_facebook_search, fetch_facebook_user_posts, fetch_ig_posts, fetch_twitter_comments, fetch_twitter_search, fetch_twitter_user_tweets, fetch_youtube_channel_videos, fetch_youtube_comments, fetch_youtube_search, fetch_youtube_video_detail
from app.db import get_session
from app.engine.monitor_helpers import _douyin_scan_since, _monitor_content_matches, _monitor_fetch_item_cap, _monitor_strategy, _should_download_monitor_aweme, _utc_ts, log
from app.models import ContentRecord, DouyinAccount, MonitorTarget
from app.platforms.bilibili import BilibiliClient, cookie_map_from_state as bili_cookie_map, parse_bili_aweme
from app.platforms.douyin.extract import Aweme
from app.platforms.facebook import FacebookClient, get_slot_operation, parse_facebook_aweme
from app.platforms.instagram import InstagramClient, parse_ig_aweme
from app.platforms.twitter import TwitterClient, parse_twitter_aweme
from app.platforms.youtube import YouTubeClient, cookie_map_from_state as yt_cookie_map, parse_youtube_aweme, video_url as yt_video_url
from app.progress_hub import progress_hub
from app.risk import RiskCategory, classify_platform_error
from app.services import thumb_cache
from app.settings import get_setting


class SocialTargetScanMixin:
    @staticmethod
    def _sync_social_target_profile(target_id: int, author_name: str, author_avatar: str) -> tuple[str, str]:
        """拿到频道/作者资料后立即回填目标昵称与头像，便于实时入库记录展示正确来源名。"""
        target_name = ""
        target_avatar = ""
        if not author_name and not author_avatar:
            return target_name, target_avatar
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                changed = False
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                    changed = True
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                    changed = True
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                if changed:
                    s.add(t)
                    s.commit()
        return target_name, target_avatar

    @staticmethod
    def _persist_social_records(
        records: list[tuple[ContentRecord, Aweme, bool]],
        *,
        target_id: int,
        platform: str,
        proxy: str,
        total_saved: int,
        processed: int = 0,
        total_candidates: int = 0,
        phase_label: str = "",
    ) -> None:
        """将刚解析完的一条或一批监控作品立即写入数据库，并通知活动进度中心触发前端实时刷新。"""
        if not records:
            return
        with get_session() as s:
            for rec, _, _ in records:
                s.add(rec)
            s.commit()
            for rec, _, _ in records:
                s.refresh(rec)
        covers = [aw.cover for _, aw, dl in records if aw.cover and not dl]
        if covers:
            thumb_cache.schedule_thumb_prewarm(covers, platform=platform, proxy=proxy)
        fields: dict[str, object] = {
            "detail": f"已实时入库 {total_saved} 条",
            "metrics": {"saved": total_saved},
        }
        if phase_label:
            fields["phase"] = "enriching"
            fields["phase_label"] = phase_label
        if total_candidates > 0:
            fields["determinate"] = True
            fields["current"] = min(processed, total_candidates)
            fields["total"] = total_candidates
            fields["unit"] = "items"
        progress_hub.update_if_exists(
            f"monitor_scan:{target_id}",
            immediate=True,
            **fields,
        )

    async def _scan_bilibili_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            acc = s.get(DouyinAccount, target.account_id) if target.account_id else None
            if target.account_id and (not acc or acc.platform != "bilibili" or acc.status != "active"):
                return self._mark_target_skip(
                    target_id, "绑定的哔哩哔哩账号不存在或登录态已失效，请重新绑定/登录"
                )
            if acc and self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad)，已跳过以免暴露真实 IP"
                )
            if acc is not None:
                identity = (
                    self.browser.identity_for(acc)
                    if callable(getattr(self.browser, "identity_for", None))
                    else None
                )
                proxy = acc.proxy or ""
            else:
                identity, proxy = self._anon_identity_proxy("bilibili", session=s)
            state = (acc.storage_state or acc.cookie or "") if acc is not None else ""
            ua = self._direct_request_ua(identity if identity is not None else acc)
            known = set(
                s.exec(select(ContentRecord.aweme_id).where(ContentRecord.target_id == target_id)).all()
            )
            known_create_times = list(
                s.exec(select(ContentRecord.create_time).where(ContentRecord.target_id == target_id)).all()
            )
            sec_uid = (target.sec_uid or "").strip()
            base_dir = target.download_dir or get_setting("download_dir", self.cfg.engine.media_dir)
            quality = target.video_quality or get_setting("video_quality", "highest")
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(target, default_scrolls=4, default_items=0)

        mode = str(getattr(self.cfg.engine, "bilibili_read_mode", "hybrid") or "hybrid").lower()
        bcli = BilibiliClient(
            state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds
        )
        raw_items: list[dict] = []
        author_name = ""
        author_avatar = ""
        error = ""

        async with bcli.session_scope():
            stop_before = 0 if should_backfill and backfill_count != 0 else scan_since
            bili_pages = max(1, min(100, int(strategy["max_scrolls"] or 4)))
            if mode in {"api", "hybrid"}:
                from app.pacing import PagePacer
                bili_pacer = PagePacer(0.65)
                for pn in range(1, bili_pages + 1):
                    await bili_pacer.step()
                    batch, has_more, err = await bcli.fetch_user_videos(
                        sec_uid, pn=pn, ps=30, order="pubdate"
                    )
                    if err:
                        error = err
                        break
                    raw_items.extend(batch)
                    parsed_batch = [
                        aw for r in batch
                        if (aw := parse_bili_aweme(r, require_media=False)) is not None
                    ]
                    hit_known = bool(known and batch and all(str(r.get("bvid") or "") in known for r in batch))
                    hit_cutoff = bool(
                        stop_before
                        and parsed_batch
                        and all(aw.create_time and aw.create_time < stop_before for aw in parsed_batch)
                    )
                    if not has_more or hit_known or hit_cutoff:
                        break

            if (mode == "browser" or (mode == "hybrid" and not raw_items and error)) and identity is not None:
                b_items, b_author, b_err = await fetch_bili_videos(
                    self.browser, identity, sec_uid, known,
                    max_scrolls=bili_pages
                )
                if b_items:
                    raw_items, author_name, error = b_items, b_author, ""
                elif mode == "browser":
                    error = b_err

            candidates: list[Aweme] = []
            seen_ids: set[str] = set()
            for r in raw_items:
                aw = parse_bili_aweme(r, require_media=False)
                if aw is None or aw.aweme_id in known or aw.aweme_id in seen_ids:
                    continue
                seen_ids.add(aw.aweme_id)
                if aw.author_name and not author_name:
                    author_name = aw.author_name
                if aw.avatar and not author_avatar:
                    author_avatar = aw.avatar
                candidates.append(aw)

            candidates.sort(key=lambda a: int(a.create_time or 0), reverse=True)
            if should_backfill:
                if backfill_count == 0:
                    candidates = [a for a in candidates if not a.create_time or a.create_time >= monitor_since]
                elif backfill_count > 0:
                    candidates = candidates[:backfill_count]
            else:
                candidates = [a for a in candidates if not a.create_time or a.create_time >= scan_since]

            self._sync_social_target_profile(target_id, author_name, author_avatar)
            new_records = []
            filtered_count = 0
            from app.pacing import PagePacer as _BiliPlayPacer
            play_pacer = _BiliPlayPacer(0.45, long_pause_every=(5, 8), long_pause_range=(1.2, 2.5))
            total_cands = len(candidates)
            for cand_idx, aw in enumerate(candidates, start=1):
                if not _monitor_content_matches(aw, strategy):
                    filtered_count += 1
                    continue
                if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                    break
                should_download = _should_download_monitor_aweme(
                    aw,
                    auto_download=auto_download,
                    media_filter=media_filter,
                    download_keywords=strategy["download_keywords"],
                )
                play_err = ""
                if should_download and not aw.medias:
                    await play_pacer.step()
                    full_aw, play_err = await bcli.fetch_aweme_by_work(
                        aw.aweme_id, with_play_url=True, quality=quality
                    )
                    if full_aw is not None:
                        aw = full_aw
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
                rec = ContentRecord(
                    platform="bilibili",
                    target_id=target_id,
                    aweme_id=aw.aweme_id,
                    desc=aw.desc,
                    media_type=aw.media_type,
                    quality=aw.quality_label,
                    create_time=aw.create_time,
                    cover_url=aw.cover or "",
                    like_count=aw.like_count,
                    comment_count=aw.comment_count,
                    duration=aw.duration,
                    media_json=media_json,
                    download_status="pending" if (should_download and aw.medias) else (
                        "failed" if should_download else "skipped"
                    ),
                    error=(
                        (play_err or "未获取到视频直链")
                        if (should_download and not aw.medias)
                        else ""
                    ),
                )
                item_tuple = (rec, aw, bool(should_download and aw.medias))
                new_records.append(item_tuple)
                self._persist_social_records(
                    [item_tuple],
                    target_id=target_id,
                    platform="bilibili",
                    proxy=proxy,
                    total_saved=len(new_records),
                    processed=cand_idx,
                    total_candidates=total_cands,
                    phase_label=f"正在读取稿件详情 ({cand_idx}/{total_cands})",
                )

        target_name = ""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                s.add(t)
            else:
                target_avatar = ""
            s.commit()

        if target_avatar:
            thumb_cache.schedule_thumb_prewarm([target_avatar], platform="bilibili", proxy=proxy)

        dl_cookies = bili_cookie_map(state) if state else None
        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": ua,
                    "cookies": dl_cookies,
                    "referer": aw.source_url or "https://www.bilibili.com/",
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )

        if not first_scan and new_records:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        return {
            "ok": not error,
            "new": len(new_records),
            "new_works": len(new_records),
            "scanned": len(candidates),
            "filtered": filtered_count,
            "backfill_count": backfill_count,
            "error": error,
        }

    async def _scan_instagram_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            if not target.account_id:
                return self._mark_target_skip(
                    target_id, "Instagram 主页作品监控必须绑定已登录的 Instagram 账号"
                )
            acc = s.get(DouyinAccount, target.account_id)
            if not acc or acc.platform != "instagram" or acc.status != "active":
                return self._mark_target_skip(
                    target_id, "绑定的 Instagram 账号不存在或登录态已失效，请重新绑定/登录"
                )
            if self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad)，已跳过以免暴露真实 IP"
                )
            identity = (
                self.browser.identity_for(acc)
                if callable(getattr(self.browser, "identity_for", None))
                else None
            )
            proxy = acc.proxy or ""
            state = acc.storage_state or acc.creator_storage_state or acc.cookie or ""
            ua = self._direct_request_ua(identity if identity is not None else acc)
            account_seed = (
                (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                if identity is not None
                else (acc.fp_seed or acc.profile_dir or "")
            )
            tz_id = (
                getattr(identity, "timezone_id", "Asia/Shanghai")
                if identity is not None
                else (acc.timezone_id or "Asia/Shanghai")
            )
            known = set(
                s.exec(select(ContentRecord.aweme_id).where(ContentRecord.target_id == target_id)).all()
            )
            known_create_times = list(
                s.exec(select(ContentRecord.create_time).where(ContentRecord.target_id == target_id)).all()
            )
            sec_uid = (target.sec_uid or "").strip()
            base_dir = target.download_dir or get_setting("download_dir", self.cfg.engine.media_dir)
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(target, default_scrolls=4, default_items=0)

        mode = str(getattr(self.cfg.engine, "instagram_read_mode", "hybrid") or "hybrid").lower()
        icli = InstagramClient(
            state,
            ua,
            proxy=proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
            account_seed=account_seed,
            timezone_id=tz_id,
        )
        raw_items: list[dict] = []
        author_name = ""
        author_avatar = ""
        error = ""

        async with icli.session_scope():
            stop_before = 0 if should_backfill and backfill_count != 0 else scan_since
            ig_pages = max(1, min(100, int(strategy["max_scrolls"] or 4)))
            if mode in {"api", "hybrid"}:
                from app.pacing import PagePacer
                cursor = ""
                ig_pacer = PagePacer(0.85)
                for _ in range(ig_pages):
                    await ig_pacer.step()
                    batch, next_cursor, more, err = await icli.fetch_user_feed(
                        sec_uid, max_id=cursor, count=24
                    )
                    if err:
                        error = err
                        break
                    raw_items.extend(batch)
                    parsed_batch = [
                        aw for r in batch
                        if (aw := parse_ig_aweme(r, require_media=False)) is not None
                    ]
                    hit_known = bool(
                        known and parsed_batch and all(aw.aweme_id in known for aw in parsed_batch)
                    )
                    hit_cutoff = bool(
                        stop_before
                        and parsed_batch
                        and all(aw.create_time and aw.create_time < stop_before for aw in parsed_batch)
                    )
                    if (
                        not more
                        or not next_cursor
                        or next_cursor == cursor
                        or hit_known
                        or hit_cutoff
                    ):
                        break
                    cursor = next_cursor

            err_category = classify_platform_error(error)[0] if error else RiskCategory.BUSINESS
            hard_block = err_category in {RiskCategory.AUTH, RiskCategory.RISK}
            if (
                mode == "browser"
                or (mode == "hybrid" and not raw_items and error and not hard_block)
            ) and identity is not None:
                b_items, b_author, b_err = await fetch_ig_posts(
                    self.browser, identity, sec_uid, known, max_scrolls=ig_pages
                )
                if b_items:
                    raw_items, error = b_items, ""
                    if isinstance(b_author, dict):
                        author_name = str(b_author.get("nickname") or author_name)
                        author_avatar = str(b_author.get("avatar") or author_avatar)
                elif mode == "browser":
                    error = b_err

            candidates: list[Aweme] = []
            seen_ids: set[str] = set()
            for r in raw_items:
                aw = parse_ig_aweme(r, require_media=False)
                if aw is None or aw.aweme_id in known or aw.aweme_id in seen_ids:
                    continue
                seen_ids.add(aw.aweme_id)
                if aw.author_name and not author_name:
                    author_name = aw.author_name
                if aw.avatar and not author_avatar:
                    author_avatar = aw.avatar
                candidates.append(aw)

            candidates.sort(key=lambda a: int(a.create_time or 0), reverse=True)
            if should_backfill:
                if backfill_count == 0:
                    candidates = [a for a in candidates if not a.create_time or a.create_time >= monitor_since]
                elif backfill_count > 0:
                    candidates = candidates[:backfill_count]
            else:
                candidates = [a for a in candidates if not a.create_time or a.create_time >= scan_since]

            self._sync_social_target_profile(target_id, author_name, author_avatar)
            new_records = []
            filtered_count = 0
            total_cands = len(candidates)
            for cand_idx, aw in enumerate(candidates, start=1):
                if not _monitor_content_matches(aw, strategy):
                    filtered_count += 1
                    continue
                if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                    break
                should_download = _should_download_monitor_aweme(
                    aw,
                    auto_download=auto_download,
                    media_filter=media_filter,
                    download_keywords=strategy["download_keywords"],
                )
                media_err = ""
                if should_download and not aw.medias:
                    full_aw, _raw_m, media_err = await icli.fetch_media_info(aw.aweme_id)
                    if full_aw is not None and full_aw.medias:
                        aw = full_aw
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                rec = ContentRecord(
                    platform="instagram",
                    target_id=target_id,
                    aweme_id=aw.aweme_id,
                    desc=aw.desc,
                    media_type=aw.media_type,
                    quality=aw.quality_label,
                    create_time=aw.create_time,
                    cover_url=aw.cover or "",
                    like_count=aw.like_count,
                    comment_count=aw.comment_count,
                    duration=aw.duration,
                    media_json=media_json,
                    download_status="pending" if (should_download and aw.medias) else (
                        "failed" if should_download else "skipped"
                    ),
                    error=(
                        (media_err or "未获取到 Instagram 媒体直链")
                        if (should_download and not aw.medias)
                        else ""
                    ),
                )
                item_tuple = (rec, aw, bool(should_download and aw.medias))
                new_records.append(item_tuple)
                self._persist_social_records(
                    [item_tuple],
                    target_id=target_id,
                    platform="instagram",
                    proxy=proxy,
                    total_saved=len(new_records),
                    processed=cand_idx,
                    total_candidates=total_cands,
                    phase_label=f"正在读取作品详情 ({cand_idx}/{total_cands})",
                )

        target_name = ""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                s.add(t)
            else:
                target_avatar = ""
            s.commit()

        if target_avatar:
            thumb_cache.schedule_thumb_prewarm([target_avatar], platform="instagram", proxy=proxy)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": ua,
                    "referer": "https://www.instagram.com/",
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )

        if not first_scan and new_records:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        return {
            "ok": not error,
            "new": len(new_records),
            "new_works": len(new_records),
            "scanned": len(candidates),
            "filtered": filtered_count,
            "backfill_count": backfill_count,
            "error": error,
        }

    def _make_twitter_client(self, identity=None, state: str = "", ua: str = "", proxy: str = "") -> TwitterClient:
        raw_state = state
        if not raw_state and identity is not None:
            b_states = getattr(identity, "bridge_states", None) or ()
            if b_states:
                raw_state = b_states[0]
        eff_ua = ua or self._direct_request_ua(identity)
        eff_proxy = proxy or (getattr(identity, "proxy", "") if identity is not None else "") or ""
        eff_locale = (getattr(identity, "locale", "") if identity is not None else "") or "en-US"
        return TwitterClient(
            raw_state,
            eff_ua,
            proxy=eff_proxy,
            locale=eff_locale,
            timeout=self.cfg.engine.request_timeout_seconds,
        )

    async def _tw_read_search(
        self, identity, keyword: str, *, latest: bool = True, content_type: str = "all", max_pages: int = 3, state: str = "", ua: str = "", proxy: str = ""
    ) -> tuple[list[dict], str]:
        mode = (
            self._twitter_effective_read_mode(identity)
            if callable(getattr(self, "_twitter_effective_read_mode", None))
            else str(getattr(self.cfg.engine, "twitter_read_mode", "hybrid") or "hybrid").lower()
        )
        items: list[dict] = []
        err = ""
        if mode in {"api", "hybrid"}:
            tcli = self._make_twitter_client(identity, state=state, ua=ua, proxy=proxy)
            if tcli.has_auth:
                async with tcli.session_scope():
                    items, err = await tcli.search_posts(
                        keyword, max_pages=max_pages, latest=latest, content_type=content_type
                    )
                if items or err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                    return items, ("" if items else err)
        if (mode == "browser" or (mode == "hybrid" and not items)) and identity is not None:
            b_items, b_err = await fetch_twitter_search(
                self.browser,
                identity,
                keyword,
                latest=latest,
                content_type=content_type,
                max_scrolls=max_pages,
                block_media=False,
            )
            if b_items:
                return b_items, ""
            if mode == "browser" or not err:
                err = b_err
        return items, err

    async def _tw_read_user_tweets(
        self,
        identity,
        user_ref: str,
        known: set[str] | None = None,
        *,
        max_pages: int = 3,
        stop_before: int = 0,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], dict, str]:
        mode = (
            self._twitter_effective_read_mode(identity)
            if callable(getattr(self, "_twitter_effective_read_mode", None))
            else str(getattr(self.cfg.engine, "twitter_read_mode", "hybrid") or "hybrid").lower()
        )
        items: list[dict] = []
        uinfo: dict = {}
        err = ""
        if mode in {"api", "hybrid"}:
            tcli = self._make_twitter_client(identity, state=state, ua=ua, proxy=proxy)
            if tcli.has_auth:
                async with tcli.session_scope():
                    items, uinfo, err = await tcli.fetch_user_tweets(
                        user_ref,
                        max_pages=max_pages,
                        known_ids=known,
                        stop_before=stop_before,
                    )
                if items or err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                    return items, uinfo, ("" if items else err)
        if (mode == "browser" or (mode == "hybrid" and not items)) and identity is not None:
            b_items, b_author, b_err = await fetch_twitter_user_tweets(
                self.browser,
                identity,
                user_ref,
                known or set(),
                max_scrolls=max_pages,
                block_media=False,
            )
            if b_items:
                return b_items, (b_author or uinfo), ""
            if mode == "browser" or not err:
                err = b_err
        return items, uinfo, err

    async def _tw_read_comments(
        self, identity, work_id: str, *, max_count: int = 60, include_replies: bool = True, state: str = "", ua: str = "", proxy: str = ""
    ) -> tuple[list[dict], str, str]:
        mode = (
            self._twitter_effective_read_mode(identity)
            if callable(getattr(self, "_twitter_effective_read_mode", None))
            else str(getattr(self.cfg.engine, "twitter_read_mode", "hybrid") or "hybrid").lower()
        )
        rows: list[dict] = []
        err = ""
        source = "api"
        if mode in {"api", "hybrid"}:
            tcli = self._make_twitter_client(identity, state=state, ua=ua, proxy=proxy)
            if tcli.has_auth:
                async with tcli.session_scope():
                    rows, err = await tcli.fetch_comments(
                        work_id, max_count=max_count, include_replies=include_replies
                    )
                if rows or err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                    return rows, ("" if rows else err), "api"
        if (mode == "browser" or (mode == "hybrid" and not rows and err)) and identity is not None:
            b_rows, b_err = await fetch_twitter_comments(
                self.browser,
                identity,
                work_id,
                max_count=max_count,
                include_replies=include_replies,
                block_media=False,
            )
            source = "browser_fallback" if mode == "hybrid" else "browser"
            if b_rows:
                return b_rows, "", source
            if mode == "browser" or not err:
                err = b_err
        return rows, err, source

    async def _scan_twitter_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            if not target.account_id:
                return self._mark_target_skip(
                    target_id, "X (Twitter) 主页作品监控必须绑定已登录的 Twitter 账号"
                )
            acc = s.get(DouyinAccount, target.account_id)
            if not acc or acc.platform != "twitter" or acc.status != "active":
                return self._mark_target_skip(
                    target_id, "绑定的 Twitter 账号不存在或登录态已失效，请重新绑定/登录"
                )
            if self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad)，已跳过以免暴露真实 IP"
                )
            identity = (
                self.browser.identity_for(acc)
                if callable(getattr(self.browser, "identity_for", None))
                else None
            )
            proxy = acc.proxy or ""
            state = acc.storage_state or acc.creator_storage_state or acc.cookie or ""
            ua = self._direct_request_ua(identity if identity is not None else acc)
            known = set(
                s.exec(select(ContentRecord.aweme_id).where(ContentRecord.target_id == target_id)).all()
            )
            known_create_times = list(
                s.exec(select(ContentRecord.create_time).where(ContentRecord.target_id == target_id)).all()
            )
            sec_uid = (target.sec_uid or "").strip()
            base_dir = target.download_dir or get_setting("download_dir", self.cfg.engine.media_dir)
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(target, default_scrolls=4, default_items=0)

        if identity is None:
            return self._mark_target_skip(target_id, "缺少 Twitter 账号浏览器隔离身份")

        raw_items: list[dict] = []
        author_name = ""
        author_avatar = ""
        error = ""
        scrolls = max(1, min(100, int(strategy["max_scrolls"] or 4)))

        raw_items, b_author, error = await self._tw_read_user_tweets(
            identity,
            sec_uid,
            known,
            max_pages=scrolls,
            stop_before=(0 if should_backfill and backfill_count != 0 else scan_since),
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if isinstance(b_author, dict):
            author_name = str(b_author.get("nickname") or author_name)
            author_avatar = str(b_author.get("avatar") or author_avatar)
        if error == "empty":
            error = ""

        candidates: list[Aweme] = []
        seen_ids: set[str] = set()
        for r in raw_items:
            aw = parse_twitter_aweme(r, skip_retweets=True)
            if aw is None or aw.aweme_id in known or aw.aweme_id in seen_ids:
                continue
            seen_ids.add(aw.aweme_id)
            if aw.author_name and not author_name:
                author_name = aw.author_name
            if aw.avatar and not author_avatar:
                author_avatar = aw.avatar
            candidates.append(aw)

        candidates.sort(key=lambda a: int(a.create_time or 0), reverse=True)
        if should_backfill:
            if backfill_count == 0:
                candidates = [a for a in candidates if not a.create_time or a.create_time >= monitor_since]
            elif backfill_count > 0:
                candidates = candidates[:backfill_count]
        else:
            candidates = [a for a in candidates if not a.create_time or a.create_time >= scan_since]

        tcli = TwitterClient(
            state,
            ua,
            proxy=proxy,
            locale=getattr(identity, "locale", "") or "en-US",
            timeout=self.cfg.engine.request_timeout_seconds,
        )
        self._sync_social_target_profile(target_id, author_name, author_avatar)
        new_records = []
        filtered_count = 0
        total_cands = len(candidates)
        async with tcli.session_scope():
            for cand_idx, aw in enumerate(candidates, start=1):
                if not _monitor_content_matches(aw, strategy):
                    filtered_count += 1
                    continue
                if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                    break
                should_download = _should_download_monitor_aweme(
                    aw,
                    auto_download=auto_download,
                    media_filter=media_filter,
                    download_keywords=strategy["download_keywords"],
                )
                if should_download and not aw.medias:
                    full_aw, _raw_m, _m_err = await tcli.fetch_tweet_syndication(
                        aw.source_url or aw.aweme_id
                    )
                    if full_aw is not None and full_aw.medias:
                        aw = full_aw
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                # 纯文本推文无附件属于正常情况，标记 skipped 避免误报下载失败
                dl_status = (
                    "pending"
                    if (should_download and aw.medias)
                    else "skipped"
                )
                rec = ContentRecord(
                    platform="twitter",
                    target_id=target_id,
                    aweme_id=aw.aweme_id,
                    desc=aw.desc,
                    media_type=aw.media_type,
                    quality=aw.quality_label,
                    create_time=aw.create_time,
                    cover_url=aw.cover or "",
                    like_count=aw.like_count,
                    comment_count=aw.comment_count,
                    duration=aw.duration,
                    media_json=media_json,
                    download_status=dl_status,
                    error="",
                )
                item_tuple = (rec, aw, bool(should_download and aw.medias))
                new_records.append(item_tuple)
                self._persist_social_records(
                    [item_tuple],
                    target_id=target_id,
                    platform="twitter",
                    proxy=proxy,
                    total_saved=len(new_records),
                    processed=cand_idx,
                    total_candidates=total_cands,
                    phase_label=f"正在读取推文详情 ({cand_idx}/{total_cands})",
                )

        target_name = ""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                s.add(t)
            else:
                target_avatar = ""
            s.commit()

        if target_avatar:
            thumb_cache.schedule_thumb_prewarm([target_avatar], platform="twitter", proxy=proxy)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": ua,
                    "referer": "https://x.com/",
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )

        if not first_scan and new_records:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        return {
            "ok": not error,
            "new": len(new_records),
            "new_works": len(new_records),
            "scanned": len(candidates),
            "filtered": filtered_count,
            "backfill_count": backfill_count,
            "error": error,
        }

    def _make_facebook_client(self, identity=None, state: str = "", ua: str = "", proxy: str = "") -> FacebookClient:
        raw_state = state
        if not raw_state and identity is not None:
            b_states = getattr(identity, "bridge_states", None) or ()
            if b_states:
                raw_state = b_states[0]
        eff_ua = ua or self._direct_request_ua(identity)
        eff_proxy = proxy or (getattr(identity, "proxy", "") if identity is not None else "") or ""
        return FacebookClient(
            raw_state,
            eff_ua,
            proxy=eff_proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
        )

    @staticmethod
    def _fb_merge_posts(primary: list[dict], extra: list[dict]) -> list[dict]:
        by_id: dict[str, dict] = {}
        scores: dict[str, int] = {}
        for row in (*primary, *extra):
            aw = parse_facebook_aweme(row)
            if aw is None or not aw.aweme_id:
                continue
            sc = (
                (10 if aw.medias else 0)
                + (4 if aw.desc else 0)
                + (3 if aw.author_name else 0)
                + (3 if aw.create_time else 0)
                + (2 if aw.like_count else 0)
                + (2 if aw.comment_count else 0)
            )
            if aw.aweme_id not in by_id or sc > scores.get(aw.aweme_id, -1):
                by_id[aw.aweme_id] = row
                scores[aw.aweme_id] = sc
        return list(by_id.values())

    async def _fb_read_search(
        self,
        identity,
        keyword: str,
        *,
        recent: bool = False,
        content_type: str = "all",
        max_pages: int = 4,
        max_items: int = 40,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], str]:
        mode = str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
        fcli = self._make_facebook_client(identity, state=state, ua=ua, proxy=proxy)
        items: list[dict] = []
        err = ""
        if mode in {"api", "hybrid"} and fcli.has_login_cookies:
            async with fcli.session_scope():
                items, err = await fcli.search_posts(
                    keyword,
                    max_pages=max_pages,
                    max_items=max_items,
                    content_type=content_type,
                    recent=recent,
                )
            if err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                return items, err
        need_fallback = (
            mode == "browser"
            or (
                mode == "hybrid"
                and (
                    not items
                    or (
                        max_pages > 1
                        and len(items) < min(max_items or 12, 8)
                        and get_slot_operation("search_posts") is None
                    )
                )
            )
        )
        if need_fallback and identity is not None:
            b_items, b_err = await fetch_facebook_search(
                self.browser,
                identity,
                keyword,
                max_scrolls=max_pages,
                max_items=max_items,
                content_type=content_type,
                recent=recent,
            )
            if b_items:
                items = self._fb_merge_posts(b_items, items) if items else b_items
                return items, ""
            if mode == "browser" or not items:
                err = b_err or err
        if err in {"empty", "api_empty_search"}:
            err = "" if items else err
        return items, err

    async def _fb_read_user_posts(
        self,
        identity,
        user_ref: str,
        known: set[str] | None = None,
        *,
        max_pages: int = 4,
        max_items: int = 40,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], dict, str]:
        mode = str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
        fcli = self._make_facebook_client(identity, state=state, ua=ua, proxy=proxy)
        slot = "group_posts" if "/groups/" in str(user_ref or "").lower() else "profile_posts"
        items: list[dict] = []
        uinfo: dict = {}
        err = ""
        if mode in {"api", "hybrid"} and fcli.has_login_cookies:
            async with fcli.session_scope():
                items, uinfo, err = await fcli.fetch_user_posts(
                    user_ref,
                    known_ids=known,
                    max_pages=max_pages,
                    max_items=max_items,
                )
            if err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                return items, uinfo, err
        known_hit = bool(
            known
            and any((parse_facebook_aweme(r) is not None and parse_facebook_aweme(r).aweme_id in known) for r in items)  # type: ignore[union-attr]
        )
        need_fallback = (
            mode == "browser"
            or (
                mode == "hybrid"
                and (
                    not items
                    or (
                        not known_hit
                        and max_pages > 1
                        and len(items) < (max_items or 12)
                        and get_slot_operation(slot) is None
                    )
                )
            )
        )
        if need_fallback and identity is not None:
            b_items, b_author, b_err = await fetch_facebook_user_posts(
                self.browser,
                identity,
                user_ref,
                known or set(),
                max_scrolls=max_pages,
                max_items=max_items,
            )
            if b_items:
                items = self._fb_merge_posts(b_items, items) if items else b_items
                return items, (b_author or uinfo), ""
            if mode == "browser" or not items:
                err = b_err or err
        if err in {"empty", "api_empty_timeline"}:
            err = "" if items else err
        return items, uinfo, err

    async def _fb_read_comments(
        self,
        identity,
        post_url_raw: str,
        *,
        max_pages: int = 4,
        max_count: int = 60,
        include_replies: bool = True,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], str, str]:
        mode = str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
        fcli = self._make_facebook_client(identity, state=state, ua=ua, proxy=proxy)
        rows: list[dict] = []
        err = ""
        source = "api"
        if mode in {"api", "hybrid"} and fcli.has_login_cookies:
            async with fcli.session_scope():
                rows, err = await fcli.fetch_post_comments(
                    post_url_raw,
                    max_pages=max_pages,
                    max_count=max_count,
                    include_replies=include_replies,
                )
            if err.startswith(("logged_out:", "verification_required:", "rate_limit:")):
                return rows, err, "api"
        is_reel_or_video = any(p in str(post_url_raw or "").lower() for p in ("/reel/", "/reels/", "/videos/", "/watch"))
        need_fallback = (
            mode == "browser"
            or (
                mode == "hybrid"
                and (
                    (not rows and bool(err))
                    or (
                        len(rows) < min(max_count, 12)
                        and (
                            get_slot_operation("post_comments") is None
                            or (is_reel_or_video and get_slot_operation("reel_comments") is None)
                        )
                    )
                )
            )
        )
        if need_fallback and identity is not None:
            b_rows, b_err = await fetch_facebook_comments(
                self.browser,
                identity,
                post_url_raw,
                max_scrolls=max(2, min(12, max_pages)),
            )
            source = "browser_fallback" if mode == "hybrid" else "browser"
            if b_rows:
                by_cid: dict[str, dict] = {}
                for c in (*b_rows, *rows):
                    cid = str(c.get("comment_id") or "")
                    if cid and cid not in by_cid:
                        by_cid[cid] = c
                merged = list(by_cid.values())
                if not include_replies:
                    merged = [c for c in merged if not c.get("reply_to")]
                return merged[:max_count], "", source
            if mode == "browser" or not rows:
                err = b_err or err
        if err in {"empty", "api_empty_comments"}:
            err = ""
        if not include_replies:
            rows = [c for c in rows if not c.get("reply_to")]
        return rows[:max_count], err, source

    async def _scan_facebook_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            acc = s.get(DouyinAccount, target.account_id) if target.account_id else None
            if not acc or acc.platform != "facebook" or acc.status != "active":
                return self._mark_target_skip(
                    target_id, "绑定的 Facebook 账号不存在或登录态已失效，请重新绑定/登录"
                )
            if self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad)，已跳过以免暴露真实 IP"
                )
            identity = (
                self.browser.identity_for(acc)
                if callable(getattr(self.browser, "identity_for", None))
                else None
            )
            proxy = acc.proxy or ""
            state = acc.storage_state or acc.creator_storage_state or acc.cookie or ""
            ua = self._direct_request_ua(identity if identity is not None else acc)
            known = set(
                s.exec(select(ContentRecord.aweme_id).where(ContentRecord.target_id == target_id)).all()
            )
            known_create_times = list(
                s.exec(select(ContentRecord.create_time).where(ContentRecord.target_id == target_id)).all()
            )
            sec_uid = (target.sec_uid or "").strip()
            base_dir = target.download_dir or get_setting("download_dir", self.cfg.engine.media_dir)
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(target, default_scrolls=4, default_items=0)

        fb_mode = str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
        if identity is None and (fb_mode == "browser" or not state):
            return self._mark_target_skip(target_id, "缺少 Facebook 账号浏览器隔离身份")

        raw_items: list[dict] = []
        author_name = ""
        author_avatar = ""
        error = ""
        scrolls = max(1, min(100, int(strategy["max_scrolls"] or 4)))
        fb_fetch_limit = _monitor_fetch_item_cap(
            strategy,
            pages=scrolls,
            per_page_estimate=15,
            floor=40,
            backfill_count=backfill_count,
            should_backfill=should_backfill,
        )

        raw_items, b_author, error = await self._fb_read_user_posts(
            identity,
            sec_uid,
            known,
            max_pages=scrolls,
            max_items=fb_fetch_limit,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if isinstance(b_author, dict):
            author_name = str(b_author.get("nickname") or author_name)
            author_avatar = str(b_author.get("avatar") or author_avatar)
        if error in {"empty", "api_empty_search", "api_empty_timeline"}:
            error = ""

        candidates: list[Aweme] = []
        seen_ids: set[str] = set()
        for r in raw_items:
            aw = parse_facebook_aweme(r)
            if aw is None or aw.aweme_id in known or aw.aweme_id in seen_ids:
                continue
            seen_ids.add(aw.aweme_id)
            if aw.author_name and not author_name:
                author_name = aw.author_name
            if aw.avatar and not author_avatar:
                author_avatar = aw.avatar
            candidates.append(aw)

        candidates.sort(key=lambda a: int(a.create_time or 0), reverse=True)
        if should_backfill:
            if backfill_count == 0:
                candidates = [a for a in candidates if not a.create_time or a.create_time >= monitor_since]
            elif backfill_count > 0:
                candidates = candidates[:backfill_count]
        else:
            candidates = [a for a in candidates if not a.create_time or a.create_time >= scan_since]

        fcli = FacebookClient(
            state,
            ua,
            proxy=proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
        )
        self._sync_social_target_profile(target_id, author_name, author_avatar)
        new_records = []
        filtered_count = 0
        total_cands = len(candidates)
        async with fcli.session_scope():
            for cand_idx, aw in enumerate(candidates, start=1):
                if not _monitor_content_matches(aw, strategy):
                    filtered_count += 1
                    continue
                if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                    break
                should_download = _should_download_monitor_aweme(
                    aw,
                    auto_download=auto_download,
                    media_filter=media_filter,
                    download_keywords=strategy["download_keywords"],
                )
                if should_download and not aw.medias and aw.source_url:
                    full_aw, _m_err = await fcli.fetch_post_detail(aw.source_url)
                    if full_aw is not None and full_aw.medias:
                        aw = full_aw
                media_json = json.dumps([
                    {
                        "url": m.url,
                        "kind": m.kind,
                        "ext": m.ext,
                        "index": m.index,
                    }
                    for m in aw.medias
                ])
                # 纯文本帖无附件属于正常情况，标记 skipped 避免误报下载失败
                dl_status = (
                    "pending"
                    if (should_download and aw.medias)
                    else "skipped"
                )
                rec = ContentRecord(
                    platform="facebook",
                    target_id=target_id,
                    aweme_id=aw.aweme_id,
                    desc=aw.desc,
                    media_type=aw.media_type,
                    quality=aw.quality_label,
                    create_time=aw.create_time,
                    cover_url=aw.cover or "",
                    like_count=aw.like_count,
                    comment_count=aw.comment_count,
                    duration=aw.duration,
                    media_json=media_json,
                    download_status=dl_status,
                    error="",
                )
                item_tuple = (rec, aw, bool(should_download and aw.medias))
                new_records.append(item_tuple)
                self._persist_social_records(
                    [item_tuple],
                    target_id=target_id,
                    platform="facebook",
                    proxy=proxy,
                    total_saved=len(new_records),
                    processed=cand_idx,
                    total_candidates=total_cands,
                    phase_label=f"正在读取帖子详情 ({cand_idx}/{total_cands})",
                )

        target_name = ""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                s.add(t)
            else:
                target_avatar = ""
            s.commit()

        if target_avatar:
            thumb_cache.schedule_thumb_prewarm([target_avatar], platform="facebook", proxy=proxy)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": ua,
                    "referer": "https://www.facebook.com/",
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )

        if not first_scan and new_records:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        return {
            "ok": not error,
            "new": len(new_records),
            "new_works": len(new_records),
            "scanned": len(candidates),
            "filtered": filtered_count,
            "backfill_count": backfill_count,
            "error": error,
        }

    def _make_youtube_client(self, identity=None, state: str = "", ua: str = "", proxy: str = "") -> YouTubeClient:
        raw_state = state
        if not raw_state and identity is not None:
            b_states = getattr(identity, "bridge_states", None) or ()
            if b_states:
                raw_state = b_states[0]
        eff_ua = ua or self._direct_request_ua(identity)
        eff_proxy = proxy or (getattr(identity, "proxy", "") if identity is not None else "") or ""
        return YouTubeClient(
            raw_state,
            eff_ua,
            proxy=eff_proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
        )

    async def _yt_read_search(
        self,
        identity,
        keyword: str,
        *,
        upload_date: str = "",
        duration: str = "",
        sort_by: str = "",
        max_pages: int = 4,
        max_items: int = 30,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], str]:
        mode = str(getattr(self.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
        ycli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
        items: list[dict] = []
        err = ""
        if mode in {"api", "hybrid"}:
            async with ycli.session_scope():
                items, err = await ycli.search_videos(
                    keyword,
                    max_items=max_items,
                    max_pages=max_pages,
                    upload_date=upload_date,
                    duration=duration,
                    sort_by=sort_by,
                )
            if err.startswith(("verification_required:", "rate_limit:")) or (mode == "api" and err.startswith("logged_out:")):
                return items, err
        if (mode == "browser" or (mode == "hybrid" and not items)) and identity is not None:
            b_items, b_err = await fetch_youtube_search(
                self.browser,
                identity,
                keyword,
                max_scrolls=max_pages,
                limit=max_items,
                upload_date=upload_date,
                duration=duration,
                sort_by=sort_by,
                block_media=self.cfg.engine.block_media_resources,
            )
            if b_items:
                return b_items, ""
            if mode == "browser" or not items:
                err = b_err or err
        return items, ("" if items or err == "empty" else err)

    async def _yt_read_channel_videos(
        self,
        identity,
        channel_ref: str,
        *,
        max_pages: int = 4,
        max_items: int = 30,
        include_shorts: bool = True,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], dict, str]:
        mode = str(getattr(self.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
        ycli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
        items: list[dict] = []
        author: dict = {}
        err = ""
        if mode in {"api", "hybrid"}:
            async with ycli.session_scope():
                items, author, err = await ycli.fetch_channel_videos(
                    channel_ref,
                    tab="videos",
                    max_items=max_items,
                    max_pages=max_pages,
                    include_shorts=include_shorts,
                )
            if err.startswith(("verification_required:", "rate_limit:")) or (mode == "api" and err.startswith("logged_out:")):
                return items, author, err
        if (mode == "browser" or (mode == "hybrid" and not items)) and identity is not None:
            b_items, b_author, b_err = await fetch_youtube_channel_videos(
                self.browser,
                identity,
                channel_ref,
                tab="videos",
                max_scrolls=max_pages,
                limit=max_items,
                include_shorts=include_shorts,
                block_media=self.cfg.engine.block_media_resources,
            )
            if b_items:
                return b_items, (b_author or author), ""
            if mode == "browser" or not items:
                err = b_err or err
        return items, author, ("" if items or err == "empty" else err)

    async def _yt_read_comments(
        self,
        identity,
        target_url: str,
        *,
        max_pages: int = 5,
        max_count: int = 100,
        include_replies: bool = True,
        state: str = "",
        ua: str = "",
        proxy: str = "",
    ) -> tuple[list[dict], str, str]:
        mode = str(getattr(self.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
        ycli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
        rows: list[dict] = []
        err = ""
        source = "api"
        if mode in {"api", "hybrid"}:
            async with ycli.session_scope():
                rows, err = await ycli.fetch_video_comments(
                    target_url,
                    max_items=max_count,
                    max_pages=max_pages,
                )
            if err.startswith(("verification_required:", "rate_limit:")) or (mode == "api" and err.startswith("logged_out:")):
                if not include_replies:
                    rows = [c for c in rows if not c.get("reply_to")]
                return rows[:max_count], err, source
        if (mode == "browser" or (mode == "hybrid" and not rows)) and identity is not None:
            b_rows, b_err = await fetch_youtube_comments(
                self.browser,
                identity,
                target_url,
                max_scrolls=max_pages,
                limit=max_count,
                block_media=self.cfg.engine.block_media_resources,
            )
            if b_rows:
                rows = b_rows
                err = ""
                source = "browser"
            elif mode == "browser":
                err = b_err or err
                source = "browser"
        if not include_replies:
            rows = [c for c in rows if not c.get("reply_to")]
        return rows[:max_count], ("" if rows or err == "empty" else err), source

    async def _enrich_youtube_awemes(
        self,
        awemes: list[Aweme],
        *,
        target_id: int,
        identity=None,
        state: str = "",
        ua: str = "",
        proxy: str = "",
        quality: str = "highest",
        yt_mode: str = "hybrid",
        label_prefix: str = "正在补全视频点赞/评论",
        progress_offset: int = 0,
        progress_total: int | None = None,
        client: YouTubeClient | None = None,
        saved_count: int = 0,
    ) -> dict[str, object]:
        """受控并发补查 YouTube 视频详情页，补齐点赞数、评论数、时长与发布时间。"""
        if not awemes:
            return {"enriched": 0, "failed": 0, "aborted": False, "fetched_ids": set()}

        batch_total = len(awemes)
        overall_total = max(progress_offset + batch_total, int(progress_total or 0))
        done = 0
        enriched = 0
        failed = 0
        aborted = False
        fetched_ids: set[str] = set()
        task_key = f"monitor_scan:{target_id}"

        def _report(immediate: bool = False) -> None:
            cur = progress_offset + done
            extra_fields: dict[str, object] = {}
            if saved_count > 0:
                extra_fields["detail"] = f"已实时入库 {saved_count} 条"
                extra_fields["metrics"] = {"saved": saved_count}
            progress_hub.update_if_exists(
                task_key,
                immediate=immediate,
                phase="enriching",
                phase_label=f"{label_prefix} ({cur}/{overall_total})",
                determinate=True,
                current=cur,
                total=overall_total,
                unit="items",
                **extra_fields,
            )

        def _merge_detail(aw: Aweme, full_aw: Aweme) -> None:
            aw.like_count = max(int(aw.like_count or 0), int(full_aw.like_count or 0))
            aw.comment_count = max(int(aw.comment_count or 0), int(full_aw.comment_count or 0))
            if not aw.duration and full_aw.duration:
                aw.duration = full_aw.duration
            if not aw.create_time and full_aw.create_time:
                aw.create_time = full_aw.create_time

        _report(immediate=(progress_offset == 0))

        if yt_mode == "browser" and identity is not None:
            for idx, aw in enumerate(awemes):
                if aborted:
                    break
                if idx > 0:
                    await asyncio.sleep(random.uniform(0.25, 0.55))
                try:
                    det, derr = await fetch_youtube_video_detail(
                        self.browser,
                        identity,
                        aw.source_url or aw.aweme_id,
                        block_media=self.cfg.engine.block_media_resources,
                    )
                    full_aw = (
                        parse_youtube_aweme(det, quality=quality or "highest")
                        if det is not None
                        else None
                    )
                    if full_aw is not None:
                        _merge_detail(aw, full_aw)
                        fetched_ids.add(aw.aweme_id)
                        enriched += 1
                    elif derr:
                        failed += 1
                        if str(derr).startswith(("rate_limit:", "verification_required:", "logged_out:")):
                            aborted = True
                            log.warning(
                                "YouTube 浏览器详情补查触发风控/登录态异常(target=%s, video=%s): %s，停止本轮剩余补查",
                                target_id, aw.aweme_id, derr,
                            )
                        else:
                            log.debug(
                                "YouTube 浏览器详情补查失败(target=%s, video=%s): %s",
                                target_id, aw.aweme_id, derr,
                            )
                except Exception as exc:
                    failed += 1
                    log.debug(
                        "YouTube 浏览器详情补查异常(target=%s, video=%s): %s",
                        target_id, aw.aweme_id, exc,
                    )
                finally:
                    done += 1
                    _report(immediate=(done == batch_total or done % 3 == 0))
            return {
                "enriched": enriched,
                "failed": failed,
                "aborted": aborted,
                "fetched_ids": fetched_ids,
            }

        sem = asyncio.Semaphore(3)

        async def _run_with_client(active_cli: YouTubeClient) -> None:
            async def _one(idx: int, aw: Aweme) -> None:
                nonlocal done, enriched, failed, aborted
                if aborted:
                    return
                async with sem:
                    if aborted:
                        return
                    if idx > 0 or progress_offset > 0:
                        await asyncio.sleep(random.uniform(0.15, 0.42))
                    if aborted:
                        return
                    try:
                        full_aw, _det, derr = await active_cli.fetch_video_detail(
                            aw.source_url or aw.aweme_id,
                            quality=quality or "highest",
                        )
                        if full_aw is not None:
                            _merge_detail(aw, full_aw)
                            fetched_ids.add(aw.aweme_id)
                            enriched += 1
                        elif derr:
                            failed += 1
                            if str(derr).startswith(("rate_limit:", "verification_required:")):
                                aborted = True
                                log.warning(
                                    "YouTube 详情补查触发限流/风控(target=%s, video=%s): %s，停止本轮剩余补查",
                                    target_id, aw.aweme_id, derr,
                                )
                            else:
                                log.debug(
                                    "YouTube 详情补查失败(target=%s, video=%s): %s",
                                    target_id, aw.aweme_id, derr,
                                )
                    except Exception as exc:
                        failed += 1
                        log.debug(
                            "YouTube 详情补查异常(target=%s, video=%s): %s",
                            target_id, aw.aweme_id, exc,
                        )
                    finally:
                        done += 1
                        _report(immediate=(done == batch_total or done % 3 == 0))

            await asyncio.gather(*(_one(i, aw) for i, aw in enumerate(awemes)))

        try:
            if client is not None:
                await _run_with_client(client)
            else:
                enrich_cli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
                async with enrich_cli.session_scope():
                    await _run_with_client(enrich_cli)
        except Exception as exc:
            log.warning("YouTube 详情补查会话异常(target=%s): %s", target_id, exc)
        return {
            "enriched": enriched,
            "failed": failed,
            "aborted": aborted,
            "fetched_ids": fetched_ids,
        }

    async def _scan_youtube_target_locked(self, target_id: int) -> dict:
        """扫描单个 YouTube 频道主页监控目标（支持 Videos & Shorts 与 yt-dlp 无损下载）。"""
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "目标不存在"}
            first_scan = target.last_scan_at is None
            acc = s.get(DouyinAccount, target.account_id) if target.account_id else None
            if target.account_id and (not acc or acc.platform != "youtube" or acc.status != "active"):
                return self._mark_target_skip(
                    target_id, "绑定的 YouTube 账号不存在、平台不匹配或登录态已失效，请重新绑定/登录"
                )
            if acc and self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, f"账号 {acc.nickname or acc.id} 绑定的代理当前不可用"
                )
            identity = self.browser.identity_for(acc) if (acc and self.browser is not None) else None
            state = (acc.storage_state or acc.creator_storage_state or acc.cookie or "") if acc else ""
            ua = self._direct_request_ua(identity if identity is not None else acc)
            proxy = (acc.proxy or "") if acc else ""
            sec_uid = target.sec_uid or ""
            base_dir = target.download_dir or get_setting("download_dir", self.cfg.engine.media_dir)
            quality = target.video_quality or get_setting("video_quality", "highest")
            auto_download = bool(target.download_enabled)
            media_filter = target.media_filter or "all"
            backfill_count = int(target.initial_backfill_count) if target.initial_backfill_count is not None else 0
            known = set(
                s.exec(
                    select(ContentRecord.aweme_id).where(ContentRecord.target_id == target_id)
                ).all()
            )
            known_create_times = list(
                s.exec(
                    select(ContentRecord.create_time).where(ContentRecord.target_id == target_id)
                ).all()
            )
            should_backfill = first_scan or (backfill_count != 0 and not known)
            monitor_since = _utc_ts(target.created_at) if target.created_at else 0
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            strategy = _monitor_strategy(target, default_scrolls=4, default_items=0)

        yt_mode = str(getattr(self.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
        if identity is None and yt_mode == "browser":
            return self._mark_target_skip(target_id, "YouTube 浏览器模式需要绑定有效的 YouTube 账号")

        raw_items: list[dict] = []
        author_name = ""
        author_avatar = ""
        error = ""
        yt_pages = max(1, min(100, int(strategy["max_scrolls"] or 4)))
        yt_fetch_limit = _monitor_fetch_item_cap(
            strategy,
            pages=yt_pages,
            per_page_estimate=35,
            floor=60,
            backfill_count=backfill_count,
            should_backfill=should_backfill,
        )
        raw_items, prof, error = await self._yt_read_channel_videos(
            identity,
            sec_uid,
            max_pages=yt_pages,
            max_items=yt_fetch_limit,
            include_shorts=True,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if isinstance(prof, dict):
            author_name = str(prof.get("nickname") or "")
            author_avatar = str(prof.get("avatar") or "")

        if error and not raw_items:
            with get_session() as s:
                t = s.get(MonitorTarget, target_id)
                if t:
                    t.last_scan_at = datetime.utcnow()
                    t.last_error = error
                    s.add(t)
                    s.commit()
            return {"ok": False, "new": 0, "error": error}

        candidates: list[Aweme] = []
        seen_ids: set[str] = set()
        for r in raw_items:
            aw = parse_youtube_aweme(r, quality=quality)
            if aw is None or aw.aweme_id in known or aw.aweme_id in seen_ids:
                continue
            seen_ids.add(aw.aweme_id)
            if not author_name and aw.author_name:
                author_name = aw.author_name
            if not author_avatar and aw.avatar:
                author_avatar = aw.avatar
            candidates.append(aw)

        candidates.sort(key=lambda a: int(a.create_time or 0), reverse=True)
        if should_backfill:
            if backfill_count == 0:
                candidates = [a for a in candidates if not a.create_time or a.create_time >= monitor_since]
            elif backfill_count > 0:
                candidates = candidates[:backfill_count]
        else:
            candidates = [a for a in candidates if not a.create_time or a.create_time >= scan_since]

        self._sync_social_target_profile(target_id, author_name, author_avatar)
        new_records: list[tuple[ContentRecord, Aweme, bool]] = []
        filtered_count = 0
        needs_metric_filter = bool(strategy["min_likes"] or strategy["min_comments"])
        pre_strategy = (
            {**strategy, "min_likes": 0, "min_comments": 0}
            if needs_metric_filter
            else strategy
        )
        pre_matched: list[Aweme] = []
        for aw in candidates:
            if not _monitor_content_matches(aw, pre_strategy):
                filtered_count += 1
                continue
            if not needs_metric_filter and strategy["max_items"] and len(pre_matched) >= strategy["max_items"]:
                break
            pre_matched.append(aw)

        def _build_yt_record(aw: Aweme) -> tuple[ContentRecord, Aweme, bool]:
            should_download = _should_download_monitor_aweme(
                aw,
                auto_download=auto_download,
                media_filter=media_filter,
                download_keywords=strategy["download_keywords"],
            )
            media_json = json.dumps([
                {"url": m.url, "kind": m.kind, "ext": m.ext, "index": m.index}
                for m in aw.medias
            ])
            dl_status = "pending" if (should_download and aw.medias) else "skipped"
            rec = ContentRecord(
                platform="youtube",
                target_id=target_id,
                aweme_id=aw.aweme_id,
                desc=aw.desc,
                media_type=aw.media_type,
                quality=quality or aw.quality_label,
                create_time=aw.create_time,
                cover_url=aw.cover or "",
                like_count=aw.like_count,
                comment_count=aw.comment_count,
                duration=aw.duration,
                media_json=media_json,
                download_status=dl_status,
                error="",
            )
            return (rec, aw, bool(should_download and aw.medias))

        # YouTube 列表页不返回点赞数与总评论数：按 6 条一小批受控并发补查并立刻入库，前端实时可见
        enrich_aborted = False
        batch_size = 6
        total_pre = len(pre_matched)

        async def _process_yt_batches(active_cli: YouTubeClient | None) -> None:
            nonlocal filtered_count, enrich_aborted
            processed = 0
            for start in range(0, total_pre, batch_size):
                batch = pre_matched[start : start + batch_size]
                batch_need = [aw for aw in batch if aw.like_count == 0 or aw.comment_count == 0]
                if batch_need and not enrich_aborted:
                    e_res = await self._enrich_youtube_awemes(
                        batch_need,
                        target_id=target_id,
                        identity=identity,
                        state=state,
                        ua=ua,
                        proxy=proxy,
                        quality=quality or "highest",
                        yt_mode=yt_mode,
                        progress_offset=processed,
                        progress_total=total_pre,
                        client=active_cli,
                        saved_count=len(new_records),
                    )
                    enrich_aborted = bool(e_res.get("aborted"))
                processed += len(batch)
                batch_to_save: list[tuple[ContentRecord, Aweme, bool]] = []
                for aw in batch:
                    if needs_metric_filter and not _monitor_content_matches(aw, strategy):
                        filtered_count += 1
                        continue
                    if strategy["max_items"] and (len(new_records) + len(batch_to_save)) >= strategy["max_items"]:
                        break
                    batch_to_save.append(_build_yt_record(aw))
                if batch_to_save:
                    new_records.extend(batch_to_save)
                    self._persist_social_records(
                        batch_to_save,
                        target_id=target_id,
                        platform="youtube",
                        proxy=proxy,
                        total_saved=len(new_records),
                        processed=processed,
                        total_candidates=total_pre,
                        phase_label=f"正在补全视频点赞/评论 ({processed}/{total_pre})",
                    )
                if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                    break

        if pre_matched:
            if yt_mode == "browser" and identity is not None:
                await _process_yt_batches(None)
            else:
                shared_cli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
                async with shared_cli.session_scope():
                    await _process_yt_batches(shared_cli)

        target_name = ""
        target_avatar = ""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author_name and (not t.nickname or t.nickname == t.sec_uid):
                    t.nickname = author_name
                if author_avatar and not t.avatar:
                    t.avatar = author_avatar
                target_name = t.nickname or t.sec_uid
                target_avatar = t.avatar or ""
                s.add(t)
            s.commit()

        if target_avatar:
            thumb_cache.schedule_thumb_prewarm([target_avatar], platform="youtube", proxy=proxy)

        # 顺带补齐此前因旧版 20 条补查上限而落库为 0 赞 / 0 评的同目标存量作品（分批实时写回，每轮最多 60 条）
        if not enrich_aborted:
            new_rec_ids = {rec.id for rec, _, _ in new_records if rec.id is not None}
            checked_zero: set[int] = self.__dict__.setdefault("_yt_zero_checked_ids", set())
            with get_session() as s:
                stale_rows = list(
                    s.exec(
                        select(ContentRecord)
                        .where(ContentRecord.target_id == target_id)
                        .where(ContentRecord.platform == "youtube")
                        .where(ContentRecord.like_count == 0)
                        .where(ContentRecord.comment_count == 0)
                        .order_by(ContentRecord.id.desc())
                    ).all()
                )
                stale_targets = [
                    (r.id, r.aweme_id, int(r.duration or 0), int(r.create_time or 0))
                    for r in stale_rows
                    if r.id is not None and r.id not in new_rec_ids and r.id not in checked_zero
                ][:60]
            if stale_targets:
                stale_stubs: list[tuple[int, int, int, Aweme]] = []
                for rid, vid, old_dur, old_ct in stale_targets:
                    stub = Aweme(
                        aweme_id=vid,
                        desc="",
                        create_time=old_ct,
                        author_name=author_name,
                        media_type="video",
                        medias=[],
                        like_count=0,
                        comment_count=0,
                        duration=old_dur,
                        platform="youtube",
                        source_url=yt_video_url(vid),
                    )
                    stale_stubs.append((rid, old_dur, old_ct, stub))

                stale_total = len(stale_stubs)
                stale_updated_count = 0

                async def _process_stale_batches(active_cli: YouTubeClient | None) -> None:
                    nonlocal stale_updated_count
                    stale_aborted = False
                    for start in range(0, stale_total, batch_size):
                        if stale_aborted:
                            break
                        chunk = stale_stubs[start : start + batch_size]
                        backfill_res = await self._enrich_youtube_awemes(
                            [item[3] for item in chunk],
                            target_id=target_id,
                            identity=identity,
                            state=state,
                            ua=ua,
                            proxy=proxy,
                            quality=quality or "highest",
                            yt_mode=yt_mode,
                            label_prefix="正在补齐历史作品点赞/评论",
                            progress_offset=start,
                            progress_total=stale_total,
                            client=active_cli,
                        )
                        stale_aborted = bool(backfill_res.get("aborted"))
                        fetched_ids = backfill_res.get("fetched_ids") or set()
                        chunk_updated = 0
                        with get_session() as s:
                            for rid, old_dur, old_ct, stub in chunk:
                                if stub.aweme_id not in fetched_ids:
                                    continue
                                changed = (
                                    stub.like_count > 0
                                    or stub.comment_count > 0
                                    or (not old_dur and stub.duration > 0)
                                    or (not old_ct and stub.create_time > 0)
                                )
                                if changed:
                                    rec_row = s.get(ContentRecord, rid)
                                    if rec_row is not None:
                                        rec_row.like_count = max(int(rec_row.like_count or 0), int(stub.like_count or 0))
                                        rec_row.comment_count = max(int(rec_row.comment_count or 0), int(stub.comment_count or 0))
                                        if not rec_row.duration and stub.duration:
                                            rec_row.duration = stub.duration
                                        if not rec_row.create_time and stub.create_time:
                                            rec_row.create_time = stub.create_time
                                        s.add(rec_row)
                                        chunk_updated += 1
                                else:
                                    checked_zero.add(rid)
                            if chunk_updated:
                                s.commit()
                        if chunk_updated:
                            stale_updated_count += chunk_updated
                            progress_hub.update_if_exists(
                                f"monitor_scan:{target_id}",
                                immediate=True,
                                detail=f"已更新历史作品 {stale_updated_count} 条",
                                metrics={"updated": stale_updated_count},
                            )

                if yt_mode == "browser" and identity is not None:
                    await _process_stale_batches(None)
                else:
                    stale_cli = self._make_youtube_client(identity, state=state, ua=ua, proxy=proxy)
                    async with stale_cli.session_scope():
                        await _process_stale_batches(stale_cli)

        yt_cookies = yt_cookie_map(state) if state else None
        yt_dl_jobs: list[dict] = []
        for rec, aw, should_download in new_records:
            if not should_download or rec.id is None:
                continue
            aw.quality_label = quality or aw.quality_label
            yt_dl_jobs.append(
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": ua,
                    "cookies": yt_cookies,
                    "referer": "https://www.youtube.com/",
                }
            )
        await self._run_monitor_downloads(
            target_id,
            yt_dl_jobs,
            total_new=len(new_records),
        )

        if not first_scan and new_records:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        return {
            "ok": not error,
            "new": len(new_records),
            "new_works": len(new_records),
            "scanned": len(candidates),
            "filtered": filtered_count,
            "backfill_count": backfill_count,
            "error": error,
        }
