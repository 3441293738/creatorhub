"""主页作品监控周期判断与抖音、快手、TikTok、视频号目标扫描。"""
from __future__ import annotations

from datetime import datetime
import asyncio
import json

from sqlmodel import select

from app.browser import fetch_channels_works, fetch_ks_videos, fetch_videos
from app.browser.tiktok_fetcher import fetch_tiktok_profile_works
from app.db import get_session
from app.engine.cadence import periodic_deadline, row_deadline
from app.engine.monitor_helpers import _douyin_scan_since, _monitor_content_matches, _monitor_fetch_item_cap, _monitor_strategy, _round_robin_by_account, _select_channels_awemes, _select_douyin_awemes, _select_ks_awemes, _select_tiktok_awemes, _should_download_monitor_aweme, _tiktok_download_session, _utc_ts, log
from app.models import ContentRecord, DouyinAccount, MonitorTarget
from app.platforms.channels import ChannelsProtocolClient, parse_self_user as parse_channels_self_user
from app.platforms.douyin import DouyinClient, cookie_from_state as dy_cookie_from_state
from app.platforms.kuaishou import parse_self_user as parse_ks_self_user
from app.platforms.tiktok import TikTokNativeClient, tiktok_display_text
from app.platforms.tiktok.urls import profile_url as tiktok_profile_url
from app.risk import OperationKind, RiskCategory, classify_platform_error, extract_verification_url
from app.services import thumb_cache
from app.settings import get_setting
from app.transport_matrix import douyin_client_environment, resolve_transport


class TargetScanMixin:
    def _due(self, last_scan_at, interval_seconds, *, key: str = "") -> bool:
        rc = getattr(self.cfg, "risk_control", None)
        jitter_on = bool(
            rc is not None
            and getattr(rc, "enabled", False)
            and getattr(rc, "jitter_enabled", True)
        )
        deadline = periodic_deadline(
            last_scan_at, interval_seconds, key=key,
            jitter=self.cfg.engine.scan_jitter if jitter_on else 0.0)
        return deadline is None or datetime.utcnow() >= deadline

    def _periodic_due(self, row, kind: str) -> bool:
        deadline = row_deadline(row, self.cfg, kind=kind)
        return row.enabled and (deadline is None or datetime.utcnow() >= deadline)

    async def _scan_once(self):
        from app.services.login_sessions import has_active_open_browser

        due: list[tuple[int, int | None, datetime | None]] = []
        with get_session() as s:
            targets = s.exec(
                select(MonitorTarget).where(
                    MonitorTarget.enabled == True,  # noqa: E712
                    MonitorTarget.target_kind == "creator",
                )
            ).all()
            for t in targets:
                if t.id is not None and self._periodic_due(t, "monitor"):
                    due.append((int(t.id), t.account_id, t.last_scan_at))
        if not due:
            return

        # 优先调度从未扫描或距上次扫描最久的目标，避免前排目标长期挤占后排
        due.sort(key=lambda item: (item[2] is not None, item[2] or datetime.min, item[0]))

        lanes: dict[tuple[str, int], list[tuple[int, int | None]]] = {}
        for tid, aid, _last_scan_at in due:
            lane_key = ("acc", int(aid)) if aid else ("anon", int(tid))
            lanes.setdefault(lane_key, []).append((tid, aid))

        started_running = bool(getattr(self, "_running", False))

        async def _run_target_lane(
            lane_key: tuple[str, int],
            lane_items: list[tuple[int, int | None]],
        ) -> None:
            same_account_lane = lane_key[0] == "acc"
            for index, (tid, aid) in enumerate(lane_items):
                if started_running and not self._running:
                    return
                if index > 0:
                    with get_session() as s:
                        cur = s.get(MonitorTarget, tid)
                        if cur is None or not cur.enabled or (cur.target_kind or "creator") != "creator":
                            continue
                        cur_aid = cur.account_id
                    if (("acc", int(cur_aid)) if cur_aid else ("anon", int(tid))) != lane_key:
                        continue
                    aid = cur_aid
                if aid and (
                    await has_active_open_browser(aid)
                    or self.browser.lock_for(f"acc:{aid}").locked()
                ):
                    if same_account_lane:
                        return
                    continue
                try:
                    res = await self.scan_target(tid)
                except Exception as exc:
                    log.warning("主页监控 %s 并发调度异常: %s", tid, exc)
                    if same_account_lane:
                        cat_obj, sig_val = classify_platform_error(exc)
                        if cat_obj in {RiskCategory.RISK, RiskCategory.AUTH} or sig_val == "browser_closed":
                            return
                    continue
                if aid and same_account_lane and isinstance(res, dict):
                    if res.get("skipped") is True:
                        return
                    if res.get("ok") is False:
                        err_cat = str(res.get("error_category") or "").strip().lower()
                        err_sig = str(res.get("error_signal") or "").strip().lower()
                        if not err_cat and res.get("error"):
                            cat_obj, sig_val = classify_platform_error(res.get("error"))
                            err_cat = cat_obj.value
                            err_sig = err_sig or sig_val
                        if err_cat in {"risk", "auth"} or err_sig == "browser_closed":
                            remaining = len(lane_items) - index - 1
                            if remaining > 0:
                                log.warning(
                                    "主页监控账号 %s 命中 %s/%s，本轮熔断跳过同账号其余 %d 个监控目标",
                                    aid,
                                    err_cat or "business",
                                    err_sig or "-",
                                    remaining,
                                )
                            return

        lane_entries = list(lanes.items())
        if len(lane_entries) == 1:
            lane_key, lane_items = lane_entries[0]
            await _run_target_lane(lane_key, lane_items)
            return

        results = await asyncio.gather(
            *(_run_target_lane(lane_key, lane_items) for lane_key, lane_items in lane_entries),
            return_exceptions=True,
        )
        for (lane_key, _), res in zip(lane_entries, results):
            if isinstance(res, BaseException):
                if isinstance(res, Exception):
                    log.warning("主页监控并发通道 %s 执行异常: %s", lane_key, res)
                else:
                    raise res

    @staticmethod
    def _target_trigger_url(platform: str, sec_uid: str, xsec_token: str = "") -> str:
        from urllib.parse import quote

        pf = str(platform or "").strip().lower()
        uid = str(sec_uid or "").strip()
        tok = str(xsec_token or "").strip()
        if uid.startswith(("http://", "https://")):
            return uid
        if not uid:
            return ""
        if pf == "rednote":
            base = f"https://www.rednote.com/zh/user/profile/{quote(uid, safe='')}"
            return f"{base}?xsec_token={quote(tok, safe='')}&xsec_source=pc_feed" if tok else base
        if pf == "xhs":
            base = f"https://www.xiaohongshu.com/user/profile/{quote(uid, safe='')}"
            return f"{base}?xsec_token={quote(tok, safe='')}&xsec_source=pc_feed" if tok else base
        if pf == "douyin":
            return f"https://www.douyin.com/user/{quote(uid, safe='')}"
        if pf == "kuaishou":
            return f"https://www.kuaishou.com/profile/{quote(uid, safe='')}"
        if pf == "bilibili":
            return f"https://space.bilibili.com/{quote(uid, safe='')}"
        if pf == "tiktok":
            return f"https://www.tiktok.com/@{quote(uid.lstrip('@'), safe='')}"
        if pf == "instagram":
            return f"https://www.instagram.com/{quote(uid.lstrip('@'), safe='')}/"
        if pf == "twitter":
            return f"https://x.com/{quote(uid.lstrip('@'), safe='')}"
        if pf == "facebook":
            return f"https://www.facebook.com/{quote(uid.lstrip('/'), safe='/')}"
        if pf == "youtube":
            return f"https://www.youtube.com/{uid}" if uid.startswith("@") else f"https://www.youtube.com/channel/{quote(uid, safe='')}"
        return ""

    async def scan_target(self, target_id: int) -> dict:
        if target_id in self._inflight:
            return {"ok": True, "new": 0, "skipped": "正在抓取中"}
        self._inflight.add(target_id)
        try:
            with get_session() as s:
                t = s.get(MonitorTarget, target_id)
                account_id = t.account_id if t else None
                t_platform = str(t.platform or "") if t else ""
                t_sec_uid = str(t.sec_uid or "") if t else ""
                t_xsec = str(getattr(t, "xsec_token", "") or "") if t else ""
            decision = self.risk.preflight(account_id, OperationKind.READ_LIGHT)
            if not decision.allowed:
                return {
                    "ok": True,
                    "new": 0,
                    "skipped": True,
                    "reason": decision.reason,
                    "next_allowed_at": (
                        decision.next_allowed_at.isoformat()
                        if decision.next_allowed_at else None),
                }
            async with self._operation_guard(
                    account_id, OperationKind.READ_LIGHT,
                    fallback_key=f"tgt:{target_id}"):
                decision = self.risk.preflight(account_id, OperationKind.READ_LIGHT)
                if not decision.allowed:
                    return {
                        "ok": True, "new": 0, "skipped": True,
                        "reason": decision.reason,
                        "next_allowed_at": (
                            decision.next_allowed_at.isoformat()
                            if decision.next_allowed_at else None),
                    }
                res = await self._scan_target_locked(target_id)
                error = res.get("error")
                if account_id and res.get("ok") and not res.get("skipped"):
                    self.risk.record_success(account_id, OperationKind.READ_LIGHT)
                    self._stamp_active(account_id)
                elif account_id and error:
                    fallback_vurl = self._target_trigger_url(t_platform, t_sec_uid, t_xsec)
                    v_url = extract_verification_url(
                        error, t_platform, fallback_url=fallback_vurl
                    )
                    self.risk.record_failure(
                        account_id, OperationKind.READ_LIGHT, error,
                        verification_url=v_url)
                if error:
                    err_cat, err_sig = classify_platform_error(error)
                    res = dict(res)
                    res["error_category"] = err_cat.value
                    res["error_signal"] = err_sig
                    if isinstance(error, BaseException):
                        res["error"] = str(error)
                elif isinstance(error, BaseException):
                    res = dict(res)
                    res["error"] = str(error)
            # 用该账号成功抓取过=登录态被有效使用,顺带续期,免得再被闲置保活重复摸
            return res
        except BaseException:
            if hasattr(self, "_settle_interrupted_target_downloads"):
                self._settle_interrupted_target_downloads(target_id)
            raise
        finally:
            self._inflight.discard(target_id)

    async def _scan_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            t0 = s.get(MonitorTarget, target_id)
            if not t0:
                return {"ok": False, "error": "target not found"}
            if (t0.target_kind or "creator") != "creator":
                msg = "历史关键词监控已下线，已自动跳过；按关键词搜索请使用「关键词采集」"
                t0.enabled = False
                t0.last_error = msg
                s.add(t0)
                s.commit()
                return {"ok": False, "new": 0, "skipped": True, "error": msg}
            platform = t0.platform
        if platform == "xhs":
            return await self._scan_xhs_target_locked(target_id)
        if platform == "rednote":
            return await self._scan_rednote_target_locked(target_id)
        if platform == "kuaishou":
            return await self._scan_ks_target_locked(target_id)
        if platform == "tiktok":
            return await self._scan_tiktok_target_locked(target_id)
        if platform == "shipinhao":
            return await self._scan_channels_target_locked(target_id)
        if platform == "bilibili":
            return await self._scan_bilibili_target_locked(target_id)
        if platform == "instagram":
            return await self._scan_instagram_target_locked(target_id)
        if platform == "twitter":
            return await self._scan_twitter_target_locked(target_id)
        if platform == "facebook":
            return await self._scan_facebook_target_locked(target_id)
        if platform == "youtube":
            return await self._scan_youtube_target_locked(target_id)
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None   # 首扫建立时间基线，可按目标配置回填历史
            if not target.account_id:
                return self._mark_target_skip(
                    target_id, "抖音主页作品监控必须绑定已登录账号,匿名主页可能返回陈旧或残缺作品")
            acc = s.get(DouyinAccount, target.account_id)
            if not acc or acc.platform != "douyin" or acc.status != "active":
                return self._mark_target_skip(
                    target_id, "绑定的抖音账号不存在或登录态已失效,请重新绑定/登录")
            if self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad),已跳过以免暴露真实 IP")
            identity, proxy = self._identity_proxy(acc)
            dy_transport = resolve_transport(self.cfg, "douyin", "public_monitor", acc)
            dy_mode = dy_transport["effective_mode"]
            dy_state = acc.storage_state or acc.creator_storage_state or ""
            dy_cookie = dy_cookie_from_state(dy_state) or (acc.cookie or "")
            dy_ua = self._direct_request_ua(identity if identity is not None else acc)
            dy_env = douyin_client_environment(identity if identity is not None else acc)
            # 只取 aweme_id 列,避免把整行作品都加载进内存
            known = set(s.exec(
                select(ContentRecord.aweme_id)
                .where(ContentRecord.target_id == target_id)).all())
            known_create_times = list(s.exec(
                select(ContentRecord.create_time)
                .where(ContentRecord.target_id == target_id)).all())
            sec_uid = target.sec_uid
            # 有效下载目录:目标自定义 > 全局默认 > 配置兜底
            base_dir = target.download_dir or get_setting(
                "download_dir", self.cfg.engine.media_dir)
            # 有效画质:目标自定义 > 全局默认 > highest
            quality = target.video_quality or get_setting("video_quality", "highest")
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(
                target, default_scrolls=12, default_items=0)

        stop_before = 0 if should_backfill and backfill_count != 0 else scan_since
        items: list = []
        author = None
        error = ""
        use_browser = dy_mode == "browser"
        api_items: list = []
        api_author = None
        if dy_mode in {"api", "hybrid"}:
            api_err = ""
            if not dy_cookie:
                api_err = "api_missing_cookie"
            else:
                client = DouyinClient(
                    dy_cookie,
                    dy_ua,
                    timeout=self.cfg.engine.request_timeout_seconds,
                    proxy=proxy,
                    **dy_env,
                )
                try:
                    async with client.session_scope():
                        api_items, api_author, api_err = await client.fetch_creator_videos(
                            sec_uid,
                            max_pages=strategy["max_scrolls"],
                            known_ids=known,
                            stop_before=stop_before,
                        )
                except Exception as exc:
                    api_err = f"api:{type(exc).__name__}"
            hard_block = (
                bool(api_err)
                and classify_platform_error(api_err)[0] in {RiskCategory.AUTH, RiskCategory.RISK}
            )
            if not api_err:
                items, author, error = api_items, api_author, ""
            elif dy_mode == "api" or hard_block:
                items, author, error = api_items, api_author, api_err
            else:
                log.info(
                    "抖音主页监控(target=%s) API 失败或中途截断(%s, 已拉=%d)，回退浏览器补全",
                    target_id, api_err, len(api_items),
                )
                use_browser = True

        if use_browser:
            b_items, b_author, b_err = await fetch_videos(
                self.browser, identity, sec_uid, known,
                max_scrolls=strategy["max_scrolls"],
                block_media=self.cfg.engine.block_media_resources,
                # 默认只监控订阅后的作品；显式首次回填时允许继续向历史翻页。
                stop_before=stop_before)
            if api_items and b_items:
                merged_by_id: dict[str, dict] = {}
                for raw in (*b_items, *api_items):
                    aid = str((raw or {}).get("aweme_id") or "")
                    if aid:
                        merged_by_id.setdefault(aid, raw)
                items = list(merged_by_id.values())
                author = b_author or api_author
                error = ""
            elif b_items:
                items, author, error = b_items, (b_author or api_author), b_err
            elif api_items:
                items, author, error = api_items, (api_author or b_author), b_err
            else:
                items, author, error = [], (b_author or api_author), b_err

        new_records = []
        selected = _select_douyin_awemes(
            items, quality, should_backfill, scan_since, backfill_count)
        filtered_count = 0
        for aw in selected:
            if aw.aweme_id in known:
                continue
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
            media_json = json.dumps([{"url": m.url, "kind": m.kind, "ext": m.ext,
                                      "index": m.index} for m in aw.medias])
            rec = ContentRecord(
                target_id=target_id, aweme_id=aw.aweme_id, desc=aw.desc,
                media_type=aw.media_type, quality=aw.quality_label,
                create_time=aw.create_time, cover_url=aw.cover or "",
                like_count=aw.like_count, comment_count=aw.comment_count,
                duration=aw.duration, media_json=media_json,
                download_status="pending" if should_download else "skipped",
            )
            new_records.append((rec, aw, should_download))

        target_name = ""
        with get_session() as s:
            for rec, _, _ in new_records:
                s.add(rec)
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author:  # 首次抓到时补全昵称/头像
                    if not t.nickname:
                        t.nickname = author.get("nickname", "") or t.nickname
                    if not t.avatar:
                        ava = (author.get("avatar_thumb") or {}).get("url_list") or []
                        t.avatar = ava[0] if ava else t.avatar
                s.add(t)
                target_name = t.nickname or t.sec_uid[:12]
                target_avatar = t.avatar or ""
            else:
                target_avatar = ""
            s.commit()
            for rec, _, _ in new_records:
                s.refresh(rec)

        thumb_cache.schedule_thumb_prewarm(
            [target_avatar, *(aw.cover for _, aw, dl in new_records if aw.cover and not dl)],
            platform="douyin",
            proxy=proxy,
        )

        if new_records and not should_backfill:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )
        return {"ok": not error, "new": len(new_records), "error": error,
                "scanned": len(selected), "filtered": filtered_count,
                "backfill_count": backfill_count}

    # ── 快手:创作者作品监控(浏览器拦截 GraphQL,与抖音同范式)──
    async def _scan_ks_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            identity = None
            proxy = ""
            if target.account_id:
                acc = s.get(DouyinAccount, target.account_id)
                if not acc or acc.platform != "kuaishou" or acc.status != "active":
                    return self._mark_target_skip(
                        target_id, "绑定的快手账号不存在或登录态已失效，请重新绑定/登录或改为匿名抓取")
                if self._proxy_bad(acc):
                    return self._mark_target_skip(
                        target_id, "账号代理标记为不可用(proxy bad),已跳过以免暴露真实 IP")
                identity, proxy = self._identity_proxy(acc, platform="kuaishou", session=s)
            else:
                identity, proxy = self._anon_identity_proxy("kuaishou", session=s)
            known = set(s.exec(
                select(ContentRecord.aweme_id)
                .where(ContentRecord.target_id == target_id)).all())
            known_create_times = list(s.exec(
                select(ContentRecord.create_time)
                .where(ContentRecord.target_id == target_id)).all())
            user_id = target.sec_uid
            base_dir = target.download_dir or get_setting(
                "download_dir", self.cfg.engine.media_dir)
            quality = target.video_quality or get_setting("video_quality", "highest")
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(
                target, default_scrolls=12, default_items=0)

        items, author, error = await fetch_ks_videos(
            self.browser, identity, user_id, known,
            max_scrolls=strategy["max_scrolls"],
            block_media=self.cfg.engine.block_media_resources,
            # 默认只监控订阅后的作品；显式首次回填时允许继续向历史翻页。
            stop_before=(0 if should_backfill and backfill_count != 0 else scan_since))

        selected = _select_ks_awemes(
            items, quality, should_backfill, scan_since, backfill_count)
        new_records = []
        filtered_count = 0
        for aw in selected:
            if aw.aweme_id in known:
                continue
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
            media_json = json.dumps([{"url": m.url, "kind": m.kind, "ext": m.ext,
                                      "index": m.index} for m in aw.medias])
            rec = ContentRecord(
                platform="kuaishou", target_id=target_id, aweme_id=aw.aweme_id,
                desc=aw.desc, media_type=aw.media_type, quality=aw.quality_label,
                create_time=aw.create_time, cover_url=aw.cover or "",
                like_count=aw.like_count, comment_count=aw.comment_count,
                duration=aw.duration, media_json=media_json,
                download_status="pending" if should_download else "skipped",
            )
            new_records.append((rec, aw, should_download))

        target_name = ""
        with get_session() as s:
            for rec, _, _ in new_records:
                s.add(rec)
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = error
                if author:   # author 为 userProfile 形状
                    p = parse_ks_self_user(author)
                    if not t.nickname:
                        t.nickname = p.get("nickname") or t.nickname
                    if not t.avatar:
                        t.avatar = p.get("avatar") or t.avatar
                s.add(t)
                target_name = t.nickname or (user_id[:12] if user_id else "kuaishou")
                target_avatar = t.avatar or ""
            else:
                target_avatar = ""
            s.commit()
            for rec, _, _ in new_records:
                s.refresh(rec)

        thumb_cache.schedule_thumb_prewarm(
            [target_avatar, *(aw.cover for _, aw, dl in new_records if aw.cover and not dl)],
            platform="kuaishou",
            proxy=proxy,
        )

        if new_records and not should_backfill:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )
        return {"ok": not error, "new": len(new_records), "error": error,
                "scanned": len(selected), "filtered": filtered_count,
                "backfill_count": backfill_count}

    async def _scan_tiktok_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            first_scan = target.last_scan_at is None
            if not target.account_id:
                return self._mark_target_skip(
                    target_id, "TikTok 主页作品监控必须绑定已登录账号")
            acc = s.get(DouyinAccount, target.account_id)
            if not acc or acc.platform != "tiktok" or acc.status != "active":
                return self._mark_target_skip(
                    target_id, "绑定的 TikTok 账号不存在或登录态已失效")
            if not (acc.storage_state or acc.creator_storage_state):
                return self._mark_target_skip(
                    target_id, "绑定的 TikTok 账号缺少登录会话，请重新登录")
            if self._proxy_bad(acc):
                return self._mark_target_skip(
                    target_id, "账号代理标记为不可用(proxy bad),已跳过以免暴露真实 IP")
            identity, proxy = self._identity_proxy(acc)
            known = set(s.exec(select(ContentRecord.aweme_id).where(
                ContentRecord.target_id == target_id)).all())
            known_create_times = list(s.exec(select(ContentRecord.create_time).where(
                ContentRecord.target_id == target_id)).all())
            unique_id = target.sec_uid
            base_dir = target.download_dir or get_setting(
                "download_dir", self.cfg.engine.media_dir)
            quality = target.video_quality or get_setting("video_quality", "highest")
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(target, default_scrolls=12, default_items=0)
            tk_state = acc.storage_state or acc.creator_storage_state or ""
            tk_ua = self._direct_request_ua(identity if identity is not None else acc)
            tk_locale = (
                getattr(identity, "locale", "") if identity is not None else ""
            ) or acc.locale or "en-US"
            tk_tz = (
                getattr(identity, "timezone_id", "") if identity is not None else ""
            ) or acc.timezone_id or "America/New_York"
            tk_vp = (
                (getattr(identity, "viewport_w", 0) or acc.viewport_w or 1920),
                (getattr(identity, "viewport_h", 0) or acc.viewport_h or 1080),
            )
            tk_seed = (
                (getattr(identity, "fp_seed", "") if identity is not None else "")
                or acc.fp_seed or str(acc.id or "creatorhub")
            )
            tk_region = (getattr(acc, "exit_country", "") or getattr(acc, "fp_country", "") or "US")
            download_ua, download_cookies = _tiktok_download_session(
                acc, identity, self.cfg.engine.user_agent)

        tk_fetch_limit = _monitor_fetch_item_cap(
            strategy,
            pages=strategy["max_scrolls"],
            per_page_estimate=35,
            floor=100,
            backfill_count=backfill_count,
            should_backfill=should_backfill,
        )
        stop_before = 0 if should_backfill and backfill_count != 0 else scan_since
        tk_mode = str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native").lower()
        items: list = []
        native_items: list = []
        error = ""
        use_browser = tk_mode == "browser"
        if tk_mode in {"native", "auto"}:
            native_client = TikTokNativeClient(
                storage_state=tk_state,
                user_agent=tk_ua,
                proxy=proxy,
                locale=tk_locale,
                timezone=tk_tz,
                viewport=tk_vp,
                region=tk_region,
                device_seed=tk_seed,
                timeout=max(10, int(self.cfg.engine.request_timeout_seconds)),
            )
            async with native_client.session_scope():
                native = await native_client.profile_works(
                    unique_id,
                    max_results=tk_fetch_limit,
                    max_pages=strategy["max_scrolls"],
                    known_ids=known,
                    stop_before=stop_before,
                )
            native_items = list(native.items or [])
            if native.compatible:
                items = native_items
                error = ""
            elif tk_mode == "native" or native.category in {"auth_failure", "verification_required"}:
                items = native_items
                base_err = native.error or "TikTok 离线主页接口不可用"
                error = (
                    f"{base_err}（如需自动回退浏览器，可在设置中将 TikTok 读取模式设为 auto）"
                    if tk_mode == "native" and native.category not in {"auth_failure", "verification_required"}
                    else base_err
                )
            else:
                log.info(
                    "TikTok 主页监控(target=%s) 离线接口失败或截断(%s, HTTP=%s, 已拉=%d)，回退浏览器补全",
                    target_id, native.category, native.http_status, len(native_items),
                )
                use_browser = True
        if use_browser:
            b_items, b_err = await fetch_tiktok_profile_works(
                self.browser, identity, unique_id,
                max_results=tk_fetch_limit,
                max_scrolls=strategy["max_scrolls"],
                block_media=self.cfg.engine.block_media_resources,
                known_ids=known,
                stop_before=stop_before)
            if native_items and b_items:
                items = list(b_items) + list(native_items)
                error = ""
            elif b_items:
                items, error = b_items, b_err
            elif native_items:
                items, error = native_items, b_err
            else:
                items, error = [], b_err
        selected = _select_tiktok_awemes(
            items, quality, should_backfill, scan_since, backfill_count)
        new_records = []
        filtered_count = 0
        for aw in selected:
            if aw.aweme_id in known:
                continue
            if not _monitor_content_matches(aw, strategy):
                filtered_count += 1
                continue
            if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                break
            wants_download = _should_download_monitor_aweme(
                aw,
                auto_download=auto_download,
                media_filter=media_filter,
                download_keywords=strategy["download_keywords"],
            )
            should_download = wants_download and bool(aw.medias)
            media_json = json.dumps([{"url": m.url, "kind": m.kind,
                                      "ext": m.ext, "index": m.index}
                                     for m in aw.medias])
            rec = ContentRecord(
                platform="tiktok", target_id=target_id, aweme_id=aw.aweme_id,
                desc=aw.desc, media_type=aw.media_type, quality=aw.quality_label,
                create_time=aw.create_time, cover_url=aw.cover or "",
                like_count=aw.like_count, comment_count=aw.comment_count,
                duration=aw.duration, media_json=media_json,
                download_status=("pending" if should_download else
                                 "failed" if wants_download else "skipped"),
                error=("" if aw.medias or not wants_download
                       else "TikTok 主页数据未返回媒体直链"),
            )
            new_records.append((rec, aw, should_download))

        target_name = ""
        with get_session() as s:
            for rec, _, _ in new_records:
                s.add(rec)
            target = s.get(MonitorTarget, target_id)
            if target:
                target.last_scan_at = datetime.utcnow()
                target.last_error = error or ""
                first_aweme = next((aw for _, aw, _ in new_records), None)
                if first_aweme:
                    if not tiktok_display_text(target.nickname):
                        target.nickname = (first_aweme.author_name
                                           or f"@{unique_id}")
                    target.avatar = target.avatar or first_aweme.avatar
                s.add(target)
                target_name = (tiktok_display_text(target.nickname)
                               or (f"@{unique_id}" if unique_id else "tiktok"))
                target_avatar = target.avatar or ""
            else:
                target_avatar = ""
            s.commit()
            for rec, _, _ in new_records:
                s.refresh(rec)

        thumb_cache.schedule_thumb_prewarm(
            [target_avatar, *(aw.cover for _, aw, dl in new_records if aw.cover and not dl)],
            platform="tiktok",
            proxy=proxy,
        )

        if new_records and not should_backfill:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)
        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "user_agent": download_ua,
                    "cookies": download_cookies,
                    "referer": aw.source_url or tiktok_profile_url(unique_id),
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )
        return {"ok": not error, "new": len(new_records), "error": error,
                "scanned": len(selected), "filtered": filtered_count,
                "backfill_count": backfill_count}

    # ── 视频号:创作者主页作品监控(优先微信 Finder 本地 CDP 协议 + WxIsaac64 解密下载)──
    async def _scan_channels_target_locked(self, target_id: int) -> dict:
        with get_session() as s:
            target = s.get(MonitorTarget, target_id)
            if not target:
                return {"ok": False, "error": "target not found"}
            is_first_scan = target.last_scan_at is None
            identity = None
            proxy = ""
            acc_sec_uid = ""
            has_active_account = False
            if target.account_id:
                acc = s.get(DouyinAccount, target.account_id)
                if acc:
                    if self._proxy_bad(acc):
                        return self._mark_target_skip(
                            target_id, "账号代理标记为不可用(proxy bad),已跳过以免暴露真实 IP")
                    identity, proxy = self._identity_proxy(acc, platform="shipinhao", session=s)
                    acc_sec_uid = acc.sec_uid or ""
                    has_active_account = (
                        acc.platform == "shipinhao"
                        and acc.status == "active"
                        and bool(acc.storage_state or acc.creator_storage_state)
                    )
            if identity is None and not target.account_id:
                identity, proxy = self._anon_identity_proxy("shipinhao", session=s)
            known = set(s.exec(
                select(ContentRecord.aweme_id)
                .where(ContentRecord.target_id == target_id)).all())
            known_create_times = list(s.exec(
                select(ContentRecord.create_time)
                .where(ContentRecord.target_id == target_id)).all())
            user_id = target.sec_uid
            base_dir = target.download_dir or get_setting(
                "download_dir", self.cfg.engine.media_dir)
            quality = target.video_quality or get_setting("video_quality", "highest")
            monitor_since = _utc_ts(target.created_at)
            scan_since = _douyin_scan_since(monitor_since, known_create_times)
            backfill_count = target.initial_backfill_count
            should_backfill = is_first_scan or (backfill_count != 0 and not known)
            auto_download = target.download_enabled
            media_filter = target.media_filter or "all"
            strategy = _monitor_strategy(
                target, default_scrolls=10, default_items=0)

        read_mode = str(getattr(self.cfg.engine, "channels_read_mode", "auto") or "auto").lower()
        proto_client = (
            ChannelsProtocolClient.from_config(self.cfg)
            if read_mode in {"auto", "protocol"}
            else None
        )
        items: list = []
        author = None
        error = ""
        channels_fetch_limit = _monitor_fetch_item_cap(
            strategy,
            pages=strategy["max_scrolls"],
            per_page_estimate=25,
            floor=60,
            backfill_count=backfill_count,
            should_backfill=should_backfill,
        )
        if proto_client is not None:
            try:
                items, author, error = await proto_client.fetch_user_feeds(
                    user_id,
                    max_results=channels_fetch_limit,
                    max_pages=strategy["max_scrolls"],
                    stop_before=(0 if should_backfill and backfill_count != 0 else scan_since),
                )
            finally:
                await proto_client.close()
        if not items and (proto_client is None or (read_mode == "auto" and error)):
            if has_active_account and (not user_id or user_id == acc_sec_uid):
                scan_pages = max(
                    int(strategy["max_scrolls"] or 8),
                    ((channels_fetch_limit + 19) // 20) + 1,
                )
                items, author, browser_err = await fetch_channels_works(
                    self.browser, identity, known,
                    max_scrolls=strategy["max_scrolls"],
                    block_media=self.cfg.engine.block_media_resources,
                    max_pages=min(120, scan_pages),
                )
                error = browser_err or ("" if items else error)
            elif proto_client is None:
                return self._mark_target_skip(
                    target_id,
                    "视频号外部创作者监控需要连接本机已登录微信，请先在「设置 → 视频号微信通道」开启一键本地代理并检测连通",
                )

        selected = _select_channels_awemes(
            items, quality, should_backfill, scan_since, backfill_count)
        new_records = []
        filtered_count = 0
        for aw in selected:
            if aw.aweme_id in known:
                continue
            if not _monitor_content_matches(aw, strategy):
                filtered_count += 1
                continue
            if strategy["max_items"] and len(new_records) >= strategy["max_items"]:
                break
            wants_download = _should_download_monitor_aweme(
                aw,
                auto_download=auto_download,
                media_filter=media_filter,
                download_keywords=strategy["download_keywords"],
            )
            should_download = wants_download and bool(aw.medias)
            media_rows = []
            for m in aw.medias:
                entry = {"url": m.url, "kind": m.kind, "ext": m.ext, "index": m.index}
                if getattr(m, "decode_key", ""):
                    entry["decode_key"] = m.decode_key
                media_rows.append(entry)
            media_json = json.dumps(media_rows, ensure_ascii=False)
            rec = ContentRecord(
                platform="shipinhao", target_id=target_id, aweme_id=aw.aweme_id,
                desc=aw.desc, media_type=aw.media_type, quality=aw.quality_label,
                create_time=aw.create_time, cover_url=aw.cover or "",
                like_count=aw.like_count, comment_count=aw.comment_count,
                duration=aw.duration, media_json=media_json,
                xsec_token=aw.object_nonce_id or "",
                download_status="pending" if should_download else "skipped",
                error=("" if aw.medias or not wants_download
                       else "视频号助手未返回媒体直链，仅保存作品元数据"),
            )
            new_records.append((rec, aw, should_download))

        target_name = ""
        with get_session() as s:
            for rec, _, _ in new_records:
                s.add(rec)
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = str(error or "")
                if author:
                    p = parse_channels_self_user(author)
                    if not t.nickname:
                        t.nickname = p.get("nickname") or t.nickname
                    if not t.avatar:
                        t.avatar = p.get("avatar") or t.avatar
                first_aw = next((aw for _, aw, _ in new_records), None)
                if first_aw:
                    if not t.nickname and first_aw.author_name:
                        t.nickname = first_aw.author_name
                    if not t.avatar and first_aw.avatar:
                        t.avatar = first_aw.avatar
                s.add(t)
                target_name = t.nickname or (user_id[:16] if user_id else "shipinhao")
                target_avatar = t.avatar or ""
            else:
                target_avatar = ""
            s.commit()
            for rec, _, _ in new_records:
                s.refresh(rec)

        thumb_cache.schedule_thumb_prewarm(
            [target_avatar, *(aw.cover for _, aw, dl in new_records if aw.cover and not dl)],
            platform="shipinhao",
            proxy=proxy,
        )

        if new_records and not should_backfill:
            await self._notify_new(target_name, [aw for _, aw, _ in new_records], target_id=target_id)

        await self._run_monitor_downloads(
            target_id,
            [
                {
                    "record_id": rec.id,
                    "aweme": aw,
                    "base_dir": base_dir,
                    "proxy": proxy,
                    "referer": "https://channels.weixin.qq.com/",
                }
                for rec, aw, should_download in new_records
                if should_download and rec.id is not None
            ],
            total_new=len(new_records),
        )
        return {"ok": not error, "new": len(new_records), "error": error,
                "scanned": len(selected), "filtered": filtered_count,
                "backfill_count": backfill_count}

    def _mark_target_skip(self, target_id: int, msg: str) -> dict:
        """把跳过原因写到目标 last_error,并推进 last_scan_at(避免下轮立刻重试)。"""
        with get_session() as s:
            t = s.get(MonitorTarget, target_id)
            if t:
                t.last_scan_at = datetime.utcnow()
                t.last_error = msg
                s.add(t); s.commit()
        return {"ok": False, "new": 0, "error": msg, "skipped": True}
