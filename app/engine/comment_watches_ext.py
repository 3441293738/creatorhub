"""小红书、海外小红书、B站、Instagram 与 Twitter 评论监控拉取。"""
from __future__ import annotations

from typing import Optional
import time

from sqlmodel import select

from app.browser import fetch_bili_comments, fetch_facebook_comments, fetch_facebook_user_posts, fetch_ig_comments, fetch_ig_posts, fetch_rednote_comments, fetch_rednote_notes, fetch_xhs_comments, fetch_xhs_notes
from app.db import get_session
from app.engine.monitor_helpers import log
from app.models import CommentRecord, CommentWatch
from app.platforms.bilibili import BilibiliClient
from app.platforms.facebook import FacebookClient, parse_facebook_aweme, post_url as fb_post_url
from app.platforms.youtube import YouTubeClient, parse_youtube_aweme, video_url as yt_video_url
from app.platforms.instagram import InstagramClient, parse_ig_aweme
from app.platforms.rednote import RednoteApiClient, RednoteApiError, flatten_rednote_comments, parse_rednote_brief, parse_rednote_comment, parse_rednote_detail, parse_rednote_self_user, cookie_str_from_state as rednote_cookie_str_from_state, has_a1 as rednote_has_a1
from app.platforms.twitter import TwitterClient, parse_twitter_aweme
from app.platforms.xhs import XhsApiClient, XhsApiError, cookie_str_from_state, flatten_comments as flatten_xhs_comments, has_a1, parse_note_brief, parse_comment as parse_xhs_comment, parse_self_user as parse_xhs_self_user
from app.progress_hub import progress_hub
from app.risk import RiskCategory, classify_platform_error, is_xhs_family_hard_risk


class CommentWatchPlatformsMixin:
    # ── 小红书与海外小红书评论监控（混合协议直连 + 置底浏览器无缝兜底 + 指纹会话稳定）──
    # 仅针对非验证码类的接口兼容性 406/461 做分域短冷却（30 分钟），避免一次评论接口降级把
    # 创作者列表/增量跳过链路也冻结 2 小时；真正的安全验证/频控则由风控中心与单轮熔断接管。
    _XHS_FAMILY_API_COOLDOWN_SECONDS = 1800.0

    def _xhs_family_account_key(self, platform: str, identity, *, scope: str = "all") -> str:
        ident_key = str(getattr(identity, "key", "") or getattr(identity, "profile_dir", "") or "anon")
        norm_scope = str(scope or "all").strip().lower() or "all"
        return f"{platform}:{norm_scope}:{ident_key}"

    def _xhs_family_api_in_cooldown(self, platform: str, identity, *, scope: str = "all") -> bool:
        store = getattr(self, "_xhs_family_api_cooldown_until", None)
        if not isinstance(store, dict):
            return False
        now = time.time()
        scoped_key = self._xhs_family_account_key(platform, identity, scope=scope)
        if float(store.get(scoped_key) or 0.0) > now:
            return True
        if scope != "all":
            global_key = self._xhs_family_account_key(platform, identity, scope="all")
            if float(store.get(global_key) or 0.0) > now:
                return True
        return False

    @staticmethod
    def _is_xhs_family_hard_risk(exc) -> bool:
        """判断是否属于明确的人机验证/平台账号风控（禁止混合模式静默切浏览器继续撞墙）。"""
        return is_xhs_family_hard_risk(exc)

    @staticmethod
    def _annotate_xhs_family_api_risk_error(exc, platform: str):
        """纯 API 直连命中 406/461 或风控时补充明确的模式切换建议，并保留原始风控分类与信号。"""
        if getattr(exc, "category", "") != "risk" and getattr(exc, "status_code", None) not in (406, 461):
            return exc
        if CommentWatchPlatformsMixin._is_xhs_family_hard_risk(exc):
            return exc
        msg = str(exc or "").strip()
        if "混合读取" in msg or "浏览器" in msg:
            return exc
        pname = "海外小红书" if platform == "rednote" else "小红书"
        hint = f"{msg}（当前{pname}为纯 API 直连模式，建议在「系统设置 → 平台策略」切换为「混合读取」或「浏览器页面」以自动兜底）"
        cls = RednoteApiError if platform == "rednote" else XhsApiError
        return cls(
            hint,
            category=getattr(exc, "category", "risk") or "risk",
            status_code=getattr(exc, "status_code", None),
            signal=getattr(exc, "signal", "") or "risk",
            payload=getattr(exc, "payload", None),
            code=getattr(exc, "code", None),
            verification_url=getattr(exc, "verification_url", "") or "",
        )

    def _mark_xhs_family_api_cooldown(
        self,
        platform: str,
        identity,
        *,
        scope: str = "all",
        seconds: float | None = None,
    ) -> None:
        if not hasattr(self, "_xhs_family_api_cooldown_until") or not isinstance(
            getattr(self, "_xhs_family_api_cooldown_until", None), dict
        ):
            self._xhs_family_api_cooldown_until = {}
        ttl = self._XHS_FAMILY_API_COOLDOWN_SECONDS if seconds is None else max(0.0, float(seconds))
        self._xhs_family_api_cooldown_until[
            self._xhs_family_account_key(platform, identity, scope=scope)
        ] = time.time() + ttl

    def clear_xhs_family_api_cooldown(
        self,
        platform: str | None = None,
        *,
        account_id: int | None = None,
    ) -> int:
        """清除内存中的小红书/海外小红书 API 兼容降级冷却（策略热切换或人工解除风控后立即生效）。"""
        store = getattr(self, "_xhs_family_api_cooldown_until", None)
        if not isinstance(store, dict) or not store:
            return 0
        pf_prefix = f"{str(platform).strip().lower()}:" if platform else ""
        acc_suffix = f":acc:{int(account_id)}" if account_id is not None else ""
        removed = 0
        for key in list(store.keys()):
            if pf_prefix and not key.startswith(pf_prefix):
                continue
            if acc_suffix and not key.endswith(acc_suffix):
                continue
            store.pop(key, None)
            removed += 1
        return removed

    def _set_watch_scan_hint(self, watch_id: int, hint: str) -> None:
        if not hint:
            return
        if not hasattr(self, "_watch_scan_hints") or not isinstance(
            getattr(self, "_watch_scan_hints", None), dict
        ):
            self._watch_scan_hints = {}
        self._watch_scan_hints[watch_id] = str(hint)

    def _browser_channel_label(self, identity) -> str:
        is_ads = (
            str(getattr(identity, "browser_backend", "") or "").strip().lower() == "adspower"
            or (
                callable(getattr(self.browser, "effective_browser_backend", None))
                and self.browser.effective_browser_backend(identity) == "adspower"
            )
        )
        return "AdsPower 指纹浏览器" if is_ads else "隔离浏览器"

    def _update_watch_scan_progress(
        self,
        watch_id: int,
        phase_label: str,
        *,
        current: int | None = None,
        total: int | None = None,
    ) -> None:
        fields: dict = {"phase_label": phase_label}
        if current is not None and total is not None and total > 0:
            fields["current"] = current
            fields["total"] = total
            fields["determinate"] = True
        progress_hub.update_if_exists(
            f"comment_watch_scan:{watch_id}",
            immediate=True,
            **fields,
        )

    def _sync_xhs_family_client_cookies(
        self,
        platform: str,
        account_id: int | None,
        client,
        base_state: str,
    ) -> None:
        if not account_id or client is None or not getattr(self.cfg.engine, "keepalive_cookie_sync_enabled", True):
            return
        try:
            new_state, changed = client.export_refreshed_state(base_state)
            if changed and new_state:
                from app.services.session_keepalive import persist_refreshed_session
                persist_refreshed_session(
                    int(account_id),
                    platform,
                    new_state,
                    expected_state=base_state,
                    scope="read",
                )
        except Exception:
            pass

    @staticmethod
    def _extract_xhs_family_note_meta(
        card: dict | None,
        note_id: str,
        *,
        platform: str = "xhs",
        outer_item: dict | None = None,
    ) -> tuple[dict | None, str, str, int]:
        """从笔记详情卡片提取 (author_meta, work_desc, fresh_xsec_token, expected_comment_count)。"""
        if not isinstance(card, dict) or not card:
            return None, "", "", 0
        from app.platforms.xhs.extract import parse_note_detail

        aw_det = (
            parse_rednote_detail(card, {"note_id": note_id}, require_media=False)
            if platform == "rednote"
            else parse_note_detail(card, {"note_id": note_id}, require_media=False)
        )
        raw_title = " ".join(
            str(
                (aw_det.desc if aw_det and aw_det.desc else "")
                or card.get("title")
                or card.get("display_title")
                or card.get("displayTitle")
                or card.get("desc")
                or ""
            ).split()
        ).strip()
        u_obj = card.get("user") if isinstance(card.get("user"), dict) else {}
        nick = " ".join(
            str((aw_det.author_name if aw_det else "") or u_obj.get("nickname") or u_obj.get("nick_name") or "").split()
        ).strip()
        ava = str(
            (aw_det.avatar if aw_det else "")
            or u_obj.get("avatar")
            or u_obj.get("images")
            or (aw_det.cover if aw_det else "")
            or ""
        ).strip()
        if platform == "rednote" and ava.startswith("http://"):
            from app.platforms.rednote.extract import upgrade_rednote_media_https
            ava = upgrade_rednote_media_https(ava)
        clean_desc = raw_title[:36]
        if nick and clean_desc:
            display_title = f"{nick} · {clean_desc}"
        else:
            display_title = clean_desc or nick
        author_meta = (
            {
                "nickname": display_title,
                "avatar_thumb": {"url_list": [ava] if ava else []},
            }
            if (display_title or ava)
            else None
        )
        fresh_tok = str(
            ((outer_item or {}).get("xsec_token") if isinstance(outer_item, dict) else "")
            or card.get("xsec_token")
            or card.get("xsecToken")
            or ""
        ).strip()
        expected_comments = int(aw_det.comment_count or 0) if aw_det is not None else 0
        if not expected_comments:
            interact = card.get("interact_info") or card.get("interactInfo") or {}
            if isinstance(interact, dict):
                raw_c = str(interact.get("comment_count") or interact.get("commentCount") or "0").strip()
                if raw_c.isdigit():
                    expected_comments = int(raw_c)
                elif raw_c and raw_c != "0":
                    expected_comments = 1
        return author_meta, (raw_title[:80] if raw_title else ""), fresh_tok, expected_comments

    @staticmethod
    def _persist_watch_xsec_token(watch_id: int, fresh_token: str) -> None:
        tok = str(fresh_token or "").strip()
        if not tok:
            return
        with get_session() as s:
            w = s.get(CommentWatch, watch_id)
            if w and w.xsec_token != tok:
                w.xsec_token = tok
                s.add(w)
                s.commit()

    def _select_xhs_family_creator_briefs(
        self,
        watch_id: int,
        all_briefs: list[dict],
        settings: dict,
    ) -> list[dict]:
        """筛选创作者待查笔记：保留置顶作品，并对未显式锁死天数或本机时钟超前场景保底取最新作品。"""
        if not all_briefs:
            return []
        recent_works = max(1, int(settings.get("recent_works") or 5))
        recent_days = max(1, int(settings.get("recent_days") or 7))
        explicit_days = int(settings.get("explicit_recent_days") or 0)
        cutoff = int(time.time()) - recent_days * 86400

        selected: list[dict] = []
        seen_ids: set[str] = set()
        for b in all_briefs:
            nid = str(b.get("note_id") or "")
            if not nid or nid in seen_ids:
                continue
            ct = int(b.get("create_time") or 0)
            if b.get("is_top") or not ct or ct >= cutoff:
                selected.append(b)
                seen_ids.add(nid)
                if len(selected) >= recent_works:
                    return selected

        if not selected:
            if explicit_days <= 0:
                # 用户使用默认“跟随全局”时，若创作者近 7 天未发新作（或本机系统时间偏移），自动保底监控其主页最新 N 篇作品
                for b in all_briefs:
                    nid = str(b.get("note_id") or "")
                    if nid and nid not in seen_ids:
                        selected.append(b)
                        seen_ids.add(nid)
                        if len(selected) >= recent_works:
                            break
            else:
                self._set_watch_scan_hint(
                    watch_id,
                    f"该创作者近 {explicit_days} 天内无新发布笔记（主页共读取到 {len(all_briefs)} 篇历史笔记）",
                )
        return selected[:recent_works]

    def _xhs_client(self, identity, state: str, proxy: str = "") -> Optional[XhsApiClient]:
        cookie_str = cookie_str_from_state(state)
        if not has_a1(cookie_str):
            return None
        return XhsApiClient(
            cookie_str,
            self._direct_request_ua(identity),
            timeout=self.cfg.engine.request_timeout_seconds,
            proxy=proxy,
            storage_state=state,
            account_seed=(
                (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                if identity is not None else ""
            ),
            locale=(getattr(identity, "locale", "zh-CN") if identity is not None else "zh-CN"),
            timezone=(getattr(identity, "timezone_id", "Asia/Shanghai") if identity is not None else "Asia/Shanghai"),
        )

    async def _xhs_fetch_comments(
        self,
        client: XhsApiClient,
        note_id: str,
        xsec_token: str,
        known: set[str],
        *,
        xsec_source: str = "pc_feed",
        max_scrolls: int = 6,
        include_replies: bool = True,
    ) -> list[dict]:
        max_reqs = max(2, min(18, int(max_scrolls or 6) + 2))
        max_c = max(40, min(400, int(max_scrolls or 6) * 25))
        interval = max(1.2, float(getattr(self.cfg.engine, "xhs_item_gap_seconds", 2.0) or 2.0) * 0.72)
        try:
            page = await client.collect_note_comments(
                note_id,
                xsec_token=xsec_token,
                xsec_source=xsec_source or "pc_feed",
                max_comments=max_c,
                max_requests=max_reqs,
                include_replies=include_replies,
                request_interval=interval,
                stop_cids=known,
            )
            raw = page.get("comments") or []
        except XhsApiError:
            raise
        except Exception as e:
            category, _signal = classify_platform_error(e)
            if category in {RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
                raise
            log.info("评论监控(小红书)%s: %s", note_id, e)
            return []
        fresh = [c for c in (parse_xhs_comment(rc) for rc in flatten_xhs_comments(raw)) if c]
        return [c for c in fresh if c["comment_id"] not in known]

    async def _cw_xhs_note(
        self, watch_id, identity, state, note_id, xsec_token, name,
        first_scan, proxy=""
    ):
        from app.pacing import jittered_sleep

        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        known, _, _ = self._load_work_known_and_watermark(watch_id, note_id)

        rmode = self._xhs_effective_read_mode(identity)
        in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "xhs", identity, scope="comments"
        )
        client = (
            self._xhs_client(identity, state, proxy)
            if (rmode in {"api", "hybrid"} and not in_cooldown)
            else None
        )
        if rmode == "api" and client is None:
            raise XhsApiError(
                "小红书直连模式需要绑定账号登录态包含有效 a1 Cookie，请重新扫码登录或切换混合/浏览器读取",
                category="auth",
                signal="auth_expired",
            )

        fresh: list[dict] = []
        work_desc = name
        author_meta = None
        eff_token = str(xsec_token or "").strip()
        need_browser = rmode == "browser" or client is None
        expected_comments = 0
        detail_loaded = False

        if not need_browser and client is not None:
            self._update_watch_scan_progress(watch_id, "正在通过签名接口极速拉取评论区…")
            try:
                async with client.session_scope():
                    try:
                        item = await client.note_detail_raw(
                            note_id, xsec_token=eff_token, xsec_source="pc_feed"
                        )
                        card = (item.get("note_card") if isinstance(item, dict) else None) or {}
                        if card:
                            detail_loaded = True
                            meta_a, meta_desc, fresh_tok, exp_cnt = self._extract_xhs_family_note_meta(
                                card, note_id, platform="xhs", outer_item=item
                            )
                            if meta_a:
                                author_meta = meta_a
                            if meta_desc:
                                work_desc = meta_desc
                            if exp_cnt > 0:
                                expected_comments = exp_cnt
                            if fresh_tok:
                                eff_token = fresh_tok
                                self._persist_watch_xsec_token(watch_id, fresh_tok)
                        await jittered_sleep(0.85, ratio=0.35, min_delay=0.35)
                    except XhsApiError as det_exc:
                        if det_exc.category == "auth" or self._is_xhs_family_hard_risk(det_exc):
                            raise
                        if det_exc.status_code in (406, 461):
                            self._mark_xhs_family_api_cooldown("xhs", identity, scope="comments")
                        if rmode == "api" and det_exc.category == "risk":
                            raise self._annotate_xhs_family_api_risk_error(det_exc, "xhs") from det_exc
                    fresh = await self._xhs_fetch_comments(
                        client,
                        note_id,
                        eff_token,
                        known,
                        xsec_source="pc_feed",
                        max_scrolls=eff_scrolls,
                        include_replies=inc_replies,
                    )
                self._sync_xhs_family_client_cookies("xhs", settings.get("account_id"), client, state)
                if (
                    rmode == "hybrid"
                    and self._xhs_effective_read_mode(identity) != "api"
                    and not fresh
                    and not known
                    and (expected_comments > 0 or (not detail_loaded and not eff_token))
                ):
                    need_browser = True
            except XhsApiError as exc:
                self._sync_xhs_family_client_cookies("xhs", settings.get("account_id"), client, state)
                if exc.category == "auth" or self._is_xhs_family_hard_risk(exc):
                    raise
                if exc.status_code in (406, 461) or exc.category == "risk":
                    self._mark_xhs_family_api_cooldown("xhs", identity, scope="comments")
                if rmode == "api" or self._xhs_effective_read_mode(identity) == "api":
                    raise self._annotate_xhs_family_api_risk_error(exc, "xhs") from exc
                log.info(
                    "评论监控(小红书)%s: 直连命中异常(%s)，已自动切换浏览器兜底",
                    note_id,
                    exc.signal or exc.status_code or exc,
                )
                need_browser = True
            except Exception as exc:
                if (
                    rmode == "api"
                    or self._xhs_effective_read_mode(identity) == "api"
                    or classify_platform_error(exc)[0] == RiskCategory.AUTH
                ):
                    raise
                need_browser = True

        if need_browser:
            if identity is None or not callable(getattr(self.browser, "visible_page", None)):
                if rmode == "browser":
                    raise RuntimeError("小红书浏览器读取通道未就绪")
            else:
                self._update_watch_scan_progress(
                    watch_id,
                    f"正在通过{self._browser_channel_label(identity)}读取笔记评论区…",
                )
                meta_out: dict = {}
                raw, error = await fetch_xhs_comments(
                    self.browser,
                    identity,
                    note_id,
                    known,
                    xsec_token=eff_token,
                    xsec_source="pc_feed",
                    max_scrolls=eff_scrolls,
                    block_media=self.cfg.engine.block_media_resources,
                    include_replies=inc_replies,
                    meta_out=meta_out,
                )
                b_card = meta_out.get("note_card")
                if isinstance(b_card, dict) and b_card:
                    meta_a, meta_desc, fresh_tok, _ = self._extract_xhs_family_note_meta(
                        b_card, note_id, platform="xhs"
                    )
                    if meta_a and not author_meta:
                        author_meta = meta_a
                    if meta_desc and work_desc == name:
                        work_desc = meta_desc
                    if fresh_tok:
                        self._persist_watch_xsec_token(watch_id, fresh_tok)
                if error:
                    log.info("评论监控(小红书)%s: %s", note_id, error)
                    self._raise_severe_xhs_read_error(error)
                    if not raw and not known:
                        raise RuntimeError(str(error))
                fresh = [
                    c for c in (parse_xhs_comment(rc) for rc in flatten_xhs_comments(raw))
                    if c and c["comment_id"] not in known
                ]

        n = await self._ingest(watch_id, note_id, fresh, name, work_desc, first_scan,
                               platform="xhs", xsec_token=eff_token)
        if n == 0 and not (first_scan and settings.get("baseline_only")):
            self._set_watch_scan_hint(watch_id, "已检查该笔记评论区，暂无新增评论")
        return n, author_meta

    async def _cw_xhs_creator(
        self, watch_id, identity, state, user_id, xsec_token, name,
        first_scan, proxy=""
    ):
        import random
        from app.pacing import jittered_sleep

        settings = self._comment_watch_settings(watch_id)
        rmode = self._xhs_effective_read_mode(identity)
        profile_in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "xhs", identity, scope="profile"
        )
        comments_in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "xhs", identity, scope="comments"
        )
        client = (
            self._xhs_client(identity, state, proxy)
            if rmode in {"api", "hybrid"}
            else None
        )
        if rmode == "api" and client is None:
            raise XhsApiError(
                "小红书直连模式需要绑定账号登录态包含有效 a1 Cookie，请重新扫码登录或切换混合/浏览器读取",
                category="auth",
                signal="auth_expired",
            )

        use_browser = rmode == "browser" or client is None or profile_in_cooldown
        briefs_raw: list = []
        author = None
        can_use_browser = identity is not None and callable(getattr(self.browser, "visible_page", None))

        if not use_browser and client is not None:
            try:
                async with client.session_scope():
                    try:
                        author = await client.user_info(user_id)
                    except XhsApiError as u_exc:
                        if u_exc.category == "auth" or self._is_xhs_family_hard_risk(u_exc):
                            raise
                    await jittered_sleep(0.65, ratio=0.35, min_delay=0.25)
                    cursor = ""
                    seen_nids: set[str] = set()
                    max_profile_pages = 2 if int(settings["recent_works"] or 5) > 20 else 1
                    for page_idx in range(max_profile_pages):
                        if page_idx > 0:
                            await self._xhs_gap()
                        d = await client.notes_by_creator(
                            user_id, cursor=cursor, xsec_token=xsec_token, xsec_source="pc_feed"
                        )
                        batch = d.get("notes") or []
                        for it in batch:
                            nid = str((it.get("note_id") or it.get("id") or "") if isinstance(it, dict) else "")
                            if nid and nid not in seen_nids:
                                seen_nids.add(nid)
                                briefs_raw.append(it)
                        next_cursor = str(d.get("cursor") or "")
                        if not d.get("has_more") or not next_cursor or next_cursor == cursor or not batch:
                            break
                        cursor = next_cursor
                if not briefs_raw and rmode == "hybrid" and self._xhs_effective_read_mode(identity) != "api" and can_use_browser:
                    log.info("评论监控(小红书创作者)%s: 直连接口返回 0 篇作品，自动切换浏览器主页读取", user_id)
                    use_browser = True
            except XhsApiError as exc:
                self._sync_xhs_family_client_cookies("xhs", settings.get("account_id"), client, state)
                if exc.category == "auth" or self._is_xhs_family_hard_risk(exc):
                    raise
                if exc.status_code in (406, 461) or exc.category == "risk":
                    self._mark_xhs_family_api_cooldown("xhs", identity, scope="profile")
                if rmode == "api" or self._xhs_effective_read_mode(identity) == "api":
                    raise self._annotate_xhs_family_api_risk_error(exc, "xhs") from exc
                if not can_use_browser:
                    raise
                log.info(
                    "评论监控(小红书创作者)%s: 直连命中异常(%s)，已自动切换浏览器主页读取",
                    user_id,
                    exc.signal or exc.status_code or exc,
                )
                use_browser = True
            except Exception as exc:
                cat, _ = classify_platform_error(exc)
                if (
                    rmode == "api"
                    or self._xhs_effective_read_mode(identity) == "api"
                    or cat in {RiskCategory.AUTH, RiskCategory.NETWORK}
                    or not can_use_browser
                ):
                    raise
                use_browser = True

        if use_browser:
            briefs_raw, b_author, error = await fetch_xhs_notes(
                self.browser,
                identity,
                user_id,
                set(),
                xsec_token=xsec_token,
                xsec_source="pc_feed",
                max_scrolls=4,
                block_media=self.cfg.engine.block_media_resources,
                ssr_fallback=True,
                keep_context=True,
            )
            if b_author:
                author = b_author
            if error:
                log.info("评论监控(小红书创作者)%s: %s", user_id, error)
                self._raise_severe_xhs_read_error(error)
                if not briefs_raw:
                    raise RuntimeError(str(error))

        author_dict = parse_xhs_self_user(author) if author else None
        all_briefs = [b for b in (parse_note_brief(r) for r in briefs_raw) if b]
        if not all_briefs:
            expected_notes = int((author_dict or {}).get("aweme_count") or 0)
            if not use_browser and (expected_notes > 0 or not xsec_token):
                raise RuntimeError(
                    "直连接口未返回创作者公开笔记（xsec_token 可能缺失/已过期或受频控降级）；"
                    "建议在「系统设置 → 平台策略 → 小红书」切换为「混合读取 / 浏览器页面」，或用带 xsec_token 的主页分享链接重新创建"
                )
            self._set_watch_scan_hint(watch_id, "该创作者主页暂无公开可见笔记")
            return 0, (
                {
                    "nickname": author_dict["nickname"],
                    "avatar_thumb": {"url_list": [author_dict["avatar"]]},
                }
                if author_dict
                else None
            )

        briefs = self._select_xhs_family_creator_briefs(watch_id, all_briefs, settings)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        total = 0
        next_rest = random.randint(3, 4)
        scanned_notes = 0
        skipped_notes = 0
        author_nick = str((author_dict or {}).get("nickname") or "")

        async def _scan_creator_notes(active_client: Optional[XhsApiClient], browser_flag: bool) -> int:
            nonlocal total, next_rest, scanned_notes, skipped_notes
            total_notes = len(briefs)
            for index, b in enumerate(briefs):
                nid = b["note_id"]
                note_tok = b.get("xsec_token", "")
                note_src = b.get("xsec_source") or ("pc_feed" if browser_flag else "pc_user")
                listed_cc = int(b.get("comment_count") or 0) if b.get("comment_count_exact") else None
                cc_exact = bool(b.get("comment_count_exact"))
                if self._should_skip_work_by_comment_count(
                    watch_id, "xhs", nid, listed_cc,
                    is_exact=cc_exact, work_index=index, first_scan=first_scan,
                ):
                    skipped_notes += 1
                    continue
                chan_text = self._browser_channel_label(identity) if (browser_flag or active_client is None) else "签名接口"
                self._update_watch_scan_progress(
                    watch_id,
                    f"正在通过{chan_text}抓取近期笔记评论（{index + 1}/{total_notes}）…",
                    current=index,
                    total=total_notes,
                )
                known, _, _ = self._load_work_known_and_watermark(watch_id, nid)
                if scanned_notes > 0:
                    if scanned_notes >= next_rest:
                        await self._xhs_gap(random.uniform(5.2, 8.8))
                        next_rest += random.randint(3, 4)
                    else:
                        await self._xhs_gap()
                scanned_notes += 1
                cur_rmode = self._xhs_effective_read_mode(identity)
                need_b = (cur_rmode == "browser") or (
                    cur_rmode != "api" and (browser_flag or active_client is None)
                )
                fresh: list[dict] = []
                if not need_b and active_client is not None:
                    try:
                        fresh = await self._xhs_fetch_comments(
                            active_client,
                            nid,
                            note_tok,
                            known,
                            xsec_source=note_src,
                            max_scrolls=eff_scrolls,
                            include_replies=inc_replies,
                        )
                    except XhsApiError as exc:
                        if exc.category == "auth" or self._is_xhs_family_hard_risk(exc):
                            raise
                        if exc.status_code in (406, 461) or exc.category == "risk":
                            self._mark_xhs_family_api_cooldown("xhs", identity, scope="comments")
                        if cur_rmode == "api" or self._xhs_effective_read_mode(identity) == "api":
                            raise self._annotate_xhs_family_api_risk_error(exc, "xhs") from exc
                        if not can_use_browser:
                            raise
                        log.info(
                            "评论监控(小红书)%s: 创作者笔记评论直连命中异常(%s)，本轮切换浏览器兜底",
                            nid,
                            exc.signal or exc.status_code or exc,
                        )
                        browser_flag = True
                        need_b = True
                    except Exception as exc:
                        if (
                            cur_rmode == "api"
                            or self._xhs_effective_read_mode(identity) == "api"
                            or classify_platform_error(exc)[0] == RiskCategory.AUTH
                            or not can_use_browser
                        ):
                            raise
                        browser_flag = True
                        need_b = True
                if need_b:
                    raw, read_error = await fetch_xhs_comments(
                        self.browser,
                        identity,
                        nid,
                        known,
                        xsec_token=note_tok,
                        xsec_source="pc_feed",
                        max_scrolls=eff_scrolls,
                        block_media=self.cfg.engine.block_media_resources,
                        keep_context=True,
                        include_replies=inc_replies,
                    )
                    if read_error:
                        log.info("评论监控(小红书)%s: %s", nid, read_error)
                        self._raise_severe_xhs_read_error(read_error)
                    fresh = [
                        c for c in (parse_xhs_comment(rc) for rc in flatten_xhs_comments(raw))
                        if c and c["comment_id"] not in known
                    ]
                total += await self._ingest(
                    watch_id, nid, fresh, name, b.get("title", ""),
                    first_scan, platform="xhs", xsec_token=note_tok,
                    listed_comment_count=listed_cc, comment_count_exact=cc_exact,
                    author_uid=user_id, author_nickname=author_nick,
                )
            return total

        use_browser_comments = (rmode == "browser") or (client is None) or comments_in_cooldown
        if client is not None:
            try:
                async with client.session_scope():
                    await _scan_creator_notes(client, use_browser_comments)
            finally:
                self._sync_xhs_family_client_cookies("xhs", settings.get("account_id"), client, state)
        else:
            await _scan_creator_notes(None, True)

        if total == 0 and briefs and not (first_scan and settings.get("baseline_only")):
            skip_part = f"（增量跳过 {skipped_notes} 篇无变化笔记）" if skipped_notes else ""
            self._set_watch_scan_hint(watch_id, f"已检查 {len(briefs)} 篇近期笔记{skip_part}，暂无新增评论")
        return total, (
            {
                "nickname": author_dict["nickname"],
                "avatar_thumb": {"url_list": [author_dict["avatar"]]},
            }
            if author_dict
            else None
        )

    def _rednote_read_mode(self, identity=None) -> str:
        resolver = getattr(self, "_rednote_effective_read_mode", None)
        if callable(resolver):
            return resolver(identity)
        mode = str(getattr(self.cfg.engine, "rednote_read_mode", "hybrid") or "hybrid").lower()
        return mode if mode in {"browser", "hybrid", "api"} else "hybrid"

    def _rednote_client(self, identity, state: str, proxy: str = "") -> Optional[RednoteApiClient]:
        cookie_str = rednote_cookie_str_from_state(state)
        if not rednote_has_a1(cookie_str):
            return None
        return RednoteApiClient(
            cookie_str,
            self._direct_request_ua(identity),
            timeout=self.cfg.engine.request_timeout_seconds,
            proxy=proxy,
            storage_state=state,
            locale=(getattr(identity, "locale", "en-US") if identity is not None else "en-US"),
            timezone=(getattr(identity, "timezone_id", "UTC") if identity is not None else "UTC"),
            account_seed=(
                (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                if identity is not None else ""
            ),
        )

    async def _rednote_fetch_comments(
        self,
        client: RednoteApiClient,
        note_id: str,
        xsec_token: str,
        known: set[str],
        *,
        xsec_source: str = "pc_feed",
        max_scrolls: int = 6,
        include_replies: bool = True,
    ) -> list[dict]:
        max_reqs = max(2, min(18, int(max_scrolls or 6) + 2))
        max_c = max(40, min(400, int(max_scrolls or 6) * 25))
        interval = max(1.2, float(getattr(self.cfg.engine, "xhs_item_gap_seconds", 2.0) or 2.0) * 0.72)
        try:
            page = await client.collect_note_comments(
                note_id,
                xsec_token=xsec_token,
                xsec_source=xsec_source or "pc_feed",
                max_comments=max_c,
                max_requests=max_reqs,
                include_replies=include_replies,
                request_interval=interval,
                stop_cids=known,
            )
            raw = page.get("comments") or []
        except RednoteApiError:
            raise
        except Exception as e:
            category, _signal = classify_platform_error(e)
            if category in {RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
                raise
            log.info("评论监控(海外小红书)%s: %s", note_id, e)
            return []
        fresh = [c for c in (parse_rednote_comment(rc) for rc in flatten_rednote_comments(raw)) if c]
        return [c for c in fresh if c["comment_id"] not in known]

    async def _cw_rednote_note(
        self, watch_id, identity, state, note_id, xsec_token, name,
        first_scan, proxy=""
    ):
        from app.pacing import jittered_sleep

        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        known, _, _ = self._load_work_known_and_watermark(watch_id, note_id)

        rmode = self._rednote_read_mode(identity)
        in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "rednote", identity, scope="comments"
        )
        client = (
            self._rednote_client(identity, state, proxy)
            if (rmode in {"api", "hybrid"} and not in_cooldown)
            else None
        )
        if rmode == "api" and client is None:
            raise RednoteApiError(
                "海外小红书直连模式需要绑定账号登录态包含有效 a1 Cookie，请重新扫码登录或切换混合/浏览器读取",
                category="auth",
                signal="auth_expired",
            )

        fresh: list[dict] = []
        need_browser = rmode == "browser" or client is None
        work_desc = name
        author_meta = None
        eff_token = str(xsec_token or "").strip()
        expected_comments = 0
        detail_loaded = False

        if not need_browser and client is not None:
            self._update_watch_scan_progress(watch_id, "正在通过海外签名接口极速拉取评论区…")
            try:
                async with client.session_scope():
                    try:
                        item = await client.note_detail_raw(
                            note_id, xsec_token=eff_token, xsec_source="pc_feed"
                        )
                        card = (item.get("note_card") if isinstance(item, dict) else None) or {}
                        if card:
                            detail_loaded = True
                            meta_a, meta_desc, fresh_tok, exp_cnt = self._extract_xhs_family_note_meta(
                                card, note_id, platform="rednote", outer_item=item
                            )
                            if meta_a:
                                author_meta = meta_a
                            if meta_desc:
                                work_desc = meta_desc
                            if exp_cnt > 0:
                                expected_comments = exp_cnt
                            if fresh_tok:
                                eff_token = fresh_tok
                                self._persist_watch_xsec_token(watch_id, fresh_tok)
                        await jittered_sleep(0.85, ratio=0.35, min_delay=0.35)
                    except RednoteApiError as det_exc:
                        if det_exc.category == "auth" or self._is_xhs_family_hard_risk(det_exc):
                            raise
                        if det_exc.status_code in (406, 461):
                            self._mark_xhs_family_api_cooldown("rednote", identity, scope="comments")
                        if rmode == "api" and det_exc.category == "risk":
                            raise self._annotate_xhs_family_api_risk_error(det_exc, "rednote") from det_exc
                    fresh = await self._rednote_fetch_comments(
                        client,
                        note_id,
                        eff_token,
                        known,
                        xsec_source="pc_feed",
                        max_scrolls=eff_scrolls,
                        include_replies=inc_replies,
                    )
                self._sync_xhs_family_client_cookies("rednote", settings.get("account_id"), client, state)
                if (
                    rmode == "hybrid"
                    and self._rednote_read_mode(identity) != "api"
                    and not fresh
                    and not known
                    and (expected_comments > 0 or (not detail_loaded and not eff_token))
                ):
                    need_browser = True
            except RednoteApiError as exc:
                self._sync_xhs_family_client_cookies("rednote", settings.get("account_id"), client, state)
                if exc.category == "auth" or self._is_xhs_family_hard_risk(exc):
                    raise
                if exc.status_code in (406, 461) or exc.category == "risk":
                    self._mark_xhs_family_api_cooldown("rednote", identity, scope="comments")
                if rmode == "api" or self._rednote_read_mode(identity) == "api":
                    raise self._annotate_xhs_family_api_risk_error(exc, "rednote") from exc
                log.info(
                    "评论监控(海外小红书)%s: 直连命中异常(%s)，已自动切换浏览器兜底",
                    note_id,
                    exc.signal or exc.status_code or exc,
                )
                need_browser = True
            except Exception as e:
                if (
                    rmode == "api"
                    or self._rednote_read_mode(identity) == "api"
                    or classify_platform_error(e)[0] == RiskCategory.AUTH
                ):
                    raise
                need_browser = True

        if need_browser:
            if identity is None or not callable(getattr(self.browser, "visible_page", None)):
                if rmode == "browser":
                    raise RuntimeError("海外小红书浏览器读取通道未就绪")
            else:
                self._update_watch_scan_progress(
                    watch_id,
                    f"正在通过{self._browser_channel_label(identity)}读取海外小红书评论区…",
                )
                meta_out: dict = {}
                raw, error = await fetch_rednote_comments(
                    self.browser,
                    identity,
                    note_id,
                    known,
                    xsec_token=eff_token,
                    xsec_source="pc_feed",
                    max_scrolls=eff_scrolls,
                    block_media=self.cfg.engine.block_media_resources,
                    include_replies=inc_replies,
                    meta_out=meta_out,
                )
                b_card = meta_out.get("note_card")
                if isinstance(b_card, dict) and b_card:
                    meta_a, meta_desc, fresh_tok, _ = self._extract_xhs_family_note_meta(
                        b_card, note_id, platform="rednote"
                    )
                    if meta_a and not author_meta:
                        author_meta = meta_a
                    if meta_desc and work_desc == name:
                        work_desc = meta_desc
                    if fresh_tok:
                        self._persist_watch_xsec_token(watch_id, fresh_tok)
                if error:
                    log.info("评论监控(海外小红书)%s: %s", note_id, error)
                    self._raise_severe_xhs_read_error(error)
                    if not raw and not known:
                        raise RuntimeError(str(error))
                fresh = [
                    c for c in (parse_rednote_comment(rc) for rc in flatten_rednote_comments(raw))
                    if c and c["comment_id"] not in known
                ]
        n = await self._ingest(watch_id, note_id, fresh, name, work_desc, first_scan,
                               platform="rednote", xsec_token=eff_token)
        if n == 0 and not (first_scan and settings.get("baseline_only")):
            self._set_watch_scan_hint(watch_id, "已检查该笔记评论区，暂无新增评论")
        return n, author_meta

    async def _cw_rednote_creator(
        self, watch_id, identity, state, user_id, xsec_token, name,
        first_scan, proxy=""
    ):
        import random
        from app.pacing import jittered_sleep

        settings = self._comment_watch_settings(watch_id)
        rmode = self._rednote_read_mode(identity)
        profile_in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "rednote", identity, scope="profile"
        )
        comments_in_cooldown = rmode == "hybrid" and self._xhs_family_api_in_cooldown(
            "rednote", identity, scope="comments"
        )
        client = (
            self._rednote_client(identity, state, proxy)
            if rmode in {"api", "hybrid"}
            else None
        )
        if rmode == "api" and client is None:
            raise RednoteApiError(
                "海外小红书直连模式需要绑定账号登录态包含有效 a1 Cookie，请重新扫码登录或切换混合/浏览器读取",
                category="auth",
                signal="auth_expired",
            )

        use_browser = rmode == "browser" or client is None or profile_in_cooldown
        briefs_raw: list = []
        author = None
        can_use_browser = identity is not None and callable(getattr(self.browser, "visible_page", None))

        if not use_browser and client is not None:
            try:
                async with client.session_scope():
                    try:
                        author = await client.user_info(user_id)
                    except RednoteApiError as u_exc:
                        if u_exc.category == "auth" or self._is_xhs_family_hard_risk(u_exc):
                            raise
                    await jittered_sleep(0.65, ratio=0.35, min_delay=0.25)
                    cursor = ""
                    seen_nids: set[str] = set()
                    max_profile_pages = 2 if int(settings["recent_works"] or 5) > 20 else 1
                    for page_idx in range(max_profile_pages):
                        if page_idx > 0:
                            await self._xhs_gap()
                        d = await client.notes_by_creator(
                            user_id, cursor=cursor, xsec_token=xsec_token, xsec_source="pc_feed"
                        )
                        batch = d.get("notes") or []
                        for it in batch:
                            nid = str((it.get("note_id") or it.get("id") or "") if isinstance(it, dict) else "")
                            if nid and nid not in seen_nids:
                                seen_nids.add(nid)
                                briefs_raw.append(it)
                        next_cursor = str(d.get("cursor") or "")
                        if not d.get("has_more") or not next_cursor or next_cursor == cursor or not batch:
                            break
                        cursor = next_cursor
                if not briefs_raw and rmode == "hybrid" and self._rednote_read_mode(identity) != "api" and can_use_browser:
                    log.info("评论监控(海外小红书创作者)%s: 直连接口返回 0 篇作品，自动切换浏览器主页读取", user_id)
                    use_browser = True
            except RednoteApiError as e:
                self._sync_xhs_family_client_cookies("rednote", settings.get("account_id"), client, state)
                if e.category == "auth" or self._is_xhs_family_hard_risk(e):
                    raise
                if e.status_code in (406, 461) or e.category == "risk":
                    self._mark_xhs_family_api_cooldown("rednote", identity, scope="profile")
                if rmode == "api" or self._rednote_read_mode(identity) == "api":
                    raise self._annotate_xhs_family_api_risk_error(e, "rednote") from e
                if not can_use_browser:
                    raise
                log.info(
                    "评论监控(海外小红书创作者)%s: 直连命中异常(%s)，已自动切换浏览器主页读取",
                    user_id,
                    e.signal or e.status_code or e,
                )
                use_browser = True
            except Exception as e:
                if (
                    rmode == "api"
                    or self._rednote_read_mode(identity) == "api"
                    or classify_platform_error(e)[0] in {RiskCategory.AUTH, RiskCategory.NETWORK}
                    or not can_use_browser
                ):
                    raise
                use_browser = True

        if use_browser:
            briefs_raw, b_author, error = await fetch_rednote_notes(
                self.browser,
                identity,
                user_id,
                set(),
                xsec_token=xsec_token,
                xsec_source="pc_feed",
                max_scrolls=4,
                block_media=self.cfg.engine.block_media_resources,
                ssr_fallback=True,
                keep_context=True,
            )
            if b_author:
                author = b_author
            if error:
                log.info("评论监控(海外小红书创作者)%s: %s", user_id, error)
                self._raise_severe_xhs_read_error(error)
                if not briefs_raw:
                    raise RuntimeError(str(error))

        author_dict = parse_rednote_self_user(author) if author else None
        all_briefs = [b for b in (parse_rednote_brief(r) for r in briefs_raw) if b]
        if not all_briefs:
            expected_notes = int((author_dict or {}).get("aweme_count") or 0)
            if not use_browser and (expected_notes > 0 or not xsec_token):
                raise RuntimeError(
                    "直连接口未返回海外小红书创作者公开笔记（xsec_token 可能缺失/已过期或需实时页面签名）；"
                    "建议在「系统设置 → 平台策略 → 海外小红书」切换为「混合读取 / 仅浏览器」"
                )
            self._set_watch_scan_hint(watch_id, "该创作者主页暂无公开可见笔记")
            return 0, (
                {
                    "nickname": author_dict["nickname"],
                    "avatar_thumb": {"url_list": [author_dict["avatar"]]},
                }
                if author_dict
                else None
            )

        briefs = self._select_xhs_family_creator_briefs(watch_id, all_briefs, settings)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        total = 0
        next_rest = random.randint(3, 4)
        scanned_notes = 0
        skipped_notes = 0
        author_nick = str((author_dict or {}).get("nickname") or "")

        async def _scan_rn_creator_notes(active_client: Optional[RednoteApiClient], browser_flag: bool) -> int:
            nonlocal total, next_rest, scanned_notes, skipped_notes
            total_notes = len(briefs)
            for index, b in enumerate(briefs):
                nid = b["note_id"]
                note_tok = b.get("xsec_token", "")
                listed_cc = int(b.get("comment_count") or 0) if b.get("comment_count_exact") else None
                cc_exact = bool(b.get("comment_count_exact"))
                if self._should_skip_work_by_comment_count(
                    watch_id, "rednote", nid, listed_cc,
                    is_exact=cc_exact, work_index=index, first_scan=first_scan,
                ):
                    skipped_notes += 1
                    continue
                chan_text = self._browser_channel_label(identity) if (browser_flag or active_client is None) else "海外签名接口"
                self._update_watch_scan_progress(
                    watch_id,
                    f"正在通过{chan_text}抓取近期笔记评论（{index + 1}/{total_notes}）…",
                    current=index,
                    total=total_notes,
                )
                note_src = b.get("xsec_source") or ("pc_feed" if browser_flag else "pc_user")
                known, _, _ = self._load_work_known_and_watermark(watch_id, nid)
                if scanned_notes > 0:
                    if scanned_notes >= next_rest:
                        await self._xhs_gap(random.uniform(5.2, 8.8))
                        next_rest += random.randint(3, 4)
                    else:
                        await self._xhs_gap()
                scanned_notes += 1
                cur_rmode = self._rednote_read_mode(identity)
                need_browser_comments = (cur_rmode == "browser") or (
                    cur_rmode != "api" and (browser_flag or active_client is None)
                )
                fresh: list[dict] = []
                if not need_browser_comments and active_client is not None:
                    try:
                        fresh = await self._rednote_fetch_comments(
                            active_client,
                            nid,
                            note_tok,
                            known,
                            xsec_source=note_src,
                            max_scrolls=eff_scrolls,
                            include_replies=inc_replies,
                        )
                    except RednoteApiError as exc:
                        if exc.category == "auth" or self._is_xhs_family_hard_risk(exc):
                            raise
                        if exc.status_code in (406, 461) or exc.category == "risk":
                            self._mark_xhs_family_api_cooldown("rednote", identity, scope="comments")
                        if cur_rmode == "api" or self._rednote_read_mode(identity) == "api":
                            raise self._annotate_xhs_family_api_risk_error(exc, "rednote") from exc
                        if not can_use_browser:
                            raise
                        log.info(
                            "评论监控(海外小红书)%s: 创作者笔记评论直连命中异常(%s)，本轮切换浏览器兜底",
                            nid,
                            exc.signal or exc.status_code or exc,
                        )
                        browser_flag = True
                        need_browser_comments = True
                    except Exception as e:
                        if (
                            cur_rmode == "api"
                            or self._rednote_read_mode(identity) == "api"
                            or classify_platform_error(e)[0] == RiskCategory.AUTH
                            or not can_use_browser
                        ):
                            raise
                        browser_flag = True
                        need_browser_comments = True
                if need_browser_comments:
                    raw, read_error = await fetch_rednote_comments(
                        self.browser,
                        identity,
                        nid,
                        known,
                        xsec_token=note_tok,
                        xsec_source="pc_feed",
                        max_scrolls=eff_scrolls,
                        block_media=self.cfg.engine.block_media_resources,
                        keep_context=True,
                        include_replies=inc_replies,
                    )
                    if read_error:
                        log.info("评论监控(海外小红书)%s: %s", nid, read_error)
                        self._raise_severe_xhs_read_error(read_error)
                    fresh = [
                        c for c in (parse_rednote_comment(rc) for rc in flatten_rednote_comments(raw))
                        if c and c["comment_id"] not in known
                    ]
                total += await self._ingest(
                    watch_id, nid, fresh, name, b.get("title", ""),
                    first_scan, platform="rednote", xsec_token=note_tok,
                    listed_comment_count=listed_cc, comment_count_exact=cc_exact,
                    author_uid=user_id, author_nickname=author_nick,
                )
            return total

        use_browser_comments = (rmode == "browser") or (client is None) or comments_in_cooldown
        if client is not None:
            try:
                async with client.session_scope():
                    await _scan_rn_creator_notes(client, use_browser_comments)
            finally:
                self._sync_xhs_family_client_cookies("rednote", settings.get("account_id"), client, state)
        else:
            await _scan_rn_creator_notes(None, True)

        if total == 0 and briefs and not (first_scan and settings.get("baseline_only")):
            skip_part = f"（增量跳过 {skipped_notes} 篇无变化笔记）" if skipped_notes else ""
            self._set_watch_scan_hint(watch_id, f"已检查 {len(briefs)} 篇近期笔记{skip_part}，暂无新增评论")
        return total, (
            {
                "nickname": author_dict["nickname"],
                "avatar_thumb": {"url_list": [author_dict["avatar"]]},
            }
            if author_dict
            else None
        )

    async def _cw_bilibili_video(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        work_id: str, name: str, first_scan: bool
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        known, _, _ = self._load_work_known_and_watermark(watch_id, work_id)
        mode = str(getattr(self.cfg.engine, "bilibili_read_mode", "hybrid") or "hybrid").lower()
        max_c = max(30, int(eff_scrolls or 4) * 20)
        rows: list[dict] = []
        err = ""
        author_dict = None
        author_uid = ""
        author_nick = ""
        bcli = BilibiliClient(
            state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds
        )
        async with bcli.session_scope():
            if mode in {"api", "hybrid"}:
                detail, _ = await bcli.fetch_video_detail(work_id)
                if isinstance(detail, dict):
                    owner = detail.get("owner") if isinstance(detail.get("owner"), dict) else {}
                    author_uid = str(owner.get("mid") or "")
                    author_nick = str(owner.get("name") or "")
                    if owner.get("name"):
                        author_dict = {
                            "nickname": str(detail.get("title") or owner.get("name") or ""),
                            "avatar_thumb": {"url_list": [str(owner.get("face") or "")]},
                        }
                rows, err = await bcli.fetch_comments(work_id, max_count=max_c, include_replies=inc_replies)
            err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
            hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
            if (
                mode == "browser"
                or (mode == "hybrid" and not rows and err and not hard_block)
            ) and identity is not None:
                b_rows, b_err = await fetch_bili_comments(
                    self.browser, identity, work_id, max_count=max_c
                )
                if b_rows:
                    rows, err = b_rows, ""
                elif mode == "browser":
                    err = b_err
        if err and not rows:
            raise RuntimeError(err)
        fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
        total = await self._ingest(
            watch_id, work_id, fresh, name, name, first_scan, platform="bilibili",
            author_uid=author_uid, author_nickname=author_nick,
        )
        return total, author_dict

    async def _cw_bilibili_user(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        mid: str, name: str, first_scan: bool
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        bcli = BilibiliClient(
            state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds
        )
        total = 0
        author_dict = None
        author_nick = ""
        async with bcli.session_scope():
            vlist, _, err = await bcli.fetch_user_videos(mid, pn=1, ps=30)
            if err and not vlist:
                raise RuntimeError(err)
            cutoff = int(time.time()) - settings["recent_days"] * 86400
            selected: list[tuple[str, str, int | None, bool]] = []
            for v in vlist:
                if not author_dict and v.get("author"):
                    author_nick = str(v["author"])
                    author_dict = {"nickname": author_nick, "avatar_thumb": {"url_list": []}}
                bv = str(v.get("bvid") or "")
                ct = int(v.get("created") or v.get("pubdate") or 0)
                raw_cc = v.get("comment")
                cc_exact = isinstance(raw_cc, int) and not isinstance(raw_cc, bool) and raw_cc >= 0
                if bv and (not cutoff or not ct or ct >= cutoff):
                    selected.append((bv, str(v.get("title") or ""), raw_cc if cc_exact else None, cc_exact))
                if len(selected) >= settings["recent_works"]:
                    break
            from app.pacing import PagePacer
            max_c = max(20, int(eff_scrolls or 4) * 20)
            pacer = PagePacer(0.75)
            for idx, (bv, vtitle, listed_cc, cc_exact) in enumerate(selected):
                if self._should_skip_work_by_comment_count(
                    watch_id, "bilibili", bv, listed_cc,
                    is_exact=cc_exact, work_index=idx, first_scan=first_scan,
                ):
                    continue
                await pacer.step()
                known, _, _ = self._load_work_known_and_watermark(watch_id, bv)
                rows, c_err = await bcli.fetch_comments(bv, max_count=max_c, include_replies=inc_replies)
                if c_err and not rows:
                    self._raise_if_fatal_work_error(c_err)
                fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
                total += await self._ingest(
                    watch_id, bv, fresh, name, vtitle, first_scan, platform="bilibili",
                    listed_comment_count=listed_cc, comment_count_exact=cc_exact,
                    author_uid=mid, author_nickname=author_nick,
                )
        return total, author_dict

    async def _cw_instagram_video(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        work_id: str, name: str, first_scan: bool, work_desc: str = ""
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        known, _, _ = self._load_work_known_and_watermark(watch_id, work_id)
        mode = str(getattr(self.cfg.engine, "instagram_read_mode", "hybrid") or "hybrid").lower()
        max_c = max(30, int(eff_scrolls or 4) * 20)
        rows: list[dict] = []
        err = ""
        author_dict = None
        author_nick = ""
        icli = InstagramClient(
            state,
            ua,
            proxy=proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
            account_seed=(
                (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                if identity is not None
                else ""
            ),
            timezone_id=(
                getattr(identity, "timezone_id", "Asia/Shanghai")
                if identity is not None
                else "Asia/Shanghai"
            ),
        )
        async with icli.session_scope():
            if mode in {"api", "hybrid"}:
                aw_info, _raw_m, _ = await icli.fetch_media_info(work_id)
                if aw_info is not None and (aw_info.author_name or aw_info.desc):
                    author_nick = str(aw_info.author_name or "")
                    clean_desc = " ".join(str(aw_info.desc or "").split())[:36]
                    if aw_info.author_name and clean_desc:
                        display_title = f"{aw_info.author_name} · {clean_desc}"
                    else:
                        display_title = clean_desc or aw_info.author_name
                    if not work_desc and aw_info.desc:
                        work_desc = aw_info.desc[:80]
                    author_dict = {
                        "nickname": display_title,
                        "avatar_thumb": {"url_list": [str(aw_info.avatar or aw_info.cover or "")]},
                    }
                rows, err = await icli.fetch_comments(work_id, max_count=max_c, include_replies=inc_replies)
            err_category = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
            hard_block = err_category in {RiskCategory.AUTH, RiskCategory.RISK}
            if (
                mode == "browser"
                or (mode == "hybrid" and not rows and err and not hard_block)
            ) and identity is not None:
                ig_rows, ig_err = await fetch_ig_comments(
                    self.browser, identity, work_id, max_count=max_c
                )
                if ig_rows:
                    rows, err = ig_rows, ""
                elif mode == "browser":
                    err = ig_err
        if err and not rows:
            raise RuntimeError(err)
        fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
        total = await self._ingest(
            watch_id, work_id, fresh, name, work_desc or name, first_scan, platform="instagram",
            author_nickname=author_nick,
        )
        return total, author_dict

    async def _cw_instagram_user(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        user_ref: str, name: str, first_scan: bool
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        mode = str(getattr(self.cfg.engine, "instagram_read_mode", "hybrid") or "hybrid").lower()
        icli = InstagramClient(
            state,
            ua,
            proxy=proxy,
            timeout=self.cfg.engine.request_timeout_seconds,
            account_seed=(
                (getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""))
                if identity is not None
                else ""
            ),
            timezone_id=(
                getattr(identity, "timezone_id", "Asia/Shanghai")
                if identity is not None
                else "Asia/Shanghai"
            ),
        )
        total = 0
        author_dict = None
        author_nick = ""
        raw_feed: list[dict] = []
        err = ""
        async with icli.session_scope():
            if mode in {"api", "hybrid"}:
                raw_feed, _next, _more, err = await icli.fetch_user_feed(user_ref)
            err_category = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
            hard_block = err_category in {RiskCategory.AUTH, RiskCategory.RISK}
            if (
                mode == "browser"
                or (mode == "hybrid" and not raw_feed and err and not hard_block)
            ) and identity is not None:
                b_items, b_author, b_err = await fetch_ig_posts(
                    self.browser, identity, user_ref, set(), max_scrolls=3
                )
                if b_items:
                    raw_feed, err = b_items, ""
                    if isinstance(b_author, dict) and b_author.get("nickname"):
                        author_nick = str(b_author["nickname"])
                        author_dict = {
                            "nickname": author_nick,
                            "avatar_thumb": {"url_list": [str(b_author.get("avatar") or "")]},
                        }
                elif mode == "browser":
                    err = b_err
            if err and not raw_feed:
                raise RuntimeError(err)
            cutoff = int(time.time()) - settings["recent_days"] * 86400
            selected: list[tuple[str, str, int | None, bool]] = []
            for raw in raw_feed:
                aw = parse_ig_aweme(raw, require_media=False)
                if aw is None:
                    continue
                if not author_dict and aw.author_name:
                    author_nick = str(aw.author_name)
                    author_dict = {
                        "nickname": author_nick,
                        "avatar_thumb": {"url_list": [str(aw.avatar or "")]},
                    }
                if not cutoff or not aw.create_time or aw.create_time >= cutoff:
                    cc_exact = isinstance(aw.comment_count, int) and aw.comment_count >= 0
                    selected.append((aw.aweme_id, aw.desc, aw.comment_count if cc_exact else None, cc_exact))
                if len(selected) >= settings["recent_works"]:
                    break
            from app.pacing import PagePacer
            max_c = max(20, int(eff_scrolls or 4) * 20)
            pacer = PagePacer(1.0)
            for idx, (code, desc, listed_cc, cc_exact) in enumerate(selected):
                if self._should_skip_work_by_comment_count(
                    watch_id, "instagram", code, listed_cc,
                    is_exact=cc_exact, work_index=idx, first_scan=first_scan,
                ):
                    continue
                await pacer.step()
                known, _, _ = self._load_work_known_and_watermark(watch_id, code)
                rows: list[dict] = []
                c_err = ""
                if mode in {"api", "hybrid"}:
                    rows, c_err = await icli.fetch_comments(code, max_count=max_c, include_replies=inc_replies)
                c_err_cat = classify_platform_error(c_err)[0] if c_err else RiskCategory.BUSINESS
                c_hard_block = c_err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                if c_hard_block and not rows:
                    raise RuntimeError(c_err)
                if (
                    mode == "browser"
                    or (mode == "hybrid" and not rows and c_err and not c_hard_block)
                ) and identity is not None:
                    b_rows, b_err = await fetch_ig_comments(
                        self.browser, identity, code, max_count=max_c
                    )
                    if b_rows:
                        rows = b_rows
                    elif b_err:
                        self._raise_if_fatal_work_error(b_err)
                fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
                total += await self._ingest(
                    watch_id, code, fresh, name, desc, first_scan, platform="instagram",
                    listed_comment_count=listed_cc, comment_count_exact=cc_exact,
                    author_uid=user_ref, author_nickname=author_nick,
                )
        return total, author_dict

    async def _cw_twitter_video(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        work_id: str, name: str, first_scan: bool, work_desc: str = ""
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        known, _, _ = self._load_work_known_and_watermark(watch_id, work_id)
        max_c = max(30, int(eff_scrolls or 4) * 20)
        author_dict = None
        tcli = TwitterClient(
            state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds
        )
        async with tcli.session_scope():
            aw_info, _raw_m, _ = await tcli.fetch_tweet_syndication(work_id)
            if aw_info is not None and (aw_info.author_name or aw_info.desc):
                clean_desc = " ".join(str(aw_info.desc or "").split())[:36]
                display_title = (
                    f"{aw_info.author_name} · {clean_desc}"
                    if aw_info.author_name and clean_desc
                    else (clean_desc or aw_info.author_name)
                )
                if not work_desc and aw_info.desc:
                    work_desc = aw_info.desc[:80]
                author_dict = {
                    "nickname": display_title,
                    "avatar_thumb": {"url_list": [str(aw_info.avatar or aw_info.cover or "")]},
                }
        if identity is None:
            raise RuntimeError("缺少 Twitter 账号浏览器隔离身份")
        rows, err, _ = await self._tw_read_comments(
            identity,
            work_id,
            max_count=max_c,
            include_replies=inc_replies,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err != "empty" and not rows:
            raise RuntimeError(err)
        fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
        total = await self._ingest(
            watch_id, work_id, fresh, name, work_desc or name, first_scan, platform="twitter"
        )
        return total, author_dict

    async def _cw_twitter_user(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        user_ref: str, name: str, first_scan: bool
    ):
        _ = (state, ua, proxy)
        if identity is None:
            raise RuntimeError("缺少 Twitter 账号浏览器隔离身份")
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        raw_feed, b_author, err = await self._tw_read_user_tweets(
            identity,
            user_ref,
            set(),
            max_pages=3,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err != "empty" and not raw_feed:
            raise RuntimeError(err)
        author_dict = None
        if isinstance(b_author, dict) and b_author.get("nickname"):
            author_dict = {
                "nickname": str(b_author["nickname"]),
                "avatar_thumb": {"url_list": [str(b_author.get("avatar") or "")]},
            }
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        selected: list[tuple[str, str, int | None, bool]] = []
        for raw in raw_feed:
            aw = parse_twitter_aweme(raw, skip_retweets=True)
            if aw is None:
                continue
            if not author_dict and aw.author_name:
                author_dict = {
                    "nickname": str(aw.author_name),
                    "avatar_thumb": {"url_list": [str(aw.avatar or "")]},
                }
            if not cutoff or not aw.create_time or aw.create_time >= cutoff:
                cc_exact = isinstance(aw.comment_count, int) and aw.comment_count >= 0
                selected.append((aw.aweme_id, aw.desc, aw.comment_count if cc_exact else None, cc_exact))
            if len(selected) >= settings["recent_works"]:
                break
        from app.pacing import PagePacer
        max_c = max(20, int(eff_scrolls or 4) * 20)
        total = 0
        pacer = PagePacer(1.0)
        for idx, (tid, desc, listed_cc, cc_exact) in enumerate(selected):
            if self._should_skip_work_by_comment_count(
                watch_id, "twitter", tid, listed_cc,
                is_exact=cc_exact, work_index=idx, first_scan=first_scan,
            ):
                continue
            await pacer.step()
            known, _, _ = self._load_work_known_and_watermark(watch_id, tid)
            rows, c_err, _ = await self._tw_read_comments(
                identity,
                tid,
                max_count=max_c,
                include_replies=inc_replies,
                state=state,
                ua=ua,
                proxy=proxy,
            )
            if c_err and not rows:
                self._raise_if_fatal_work_error(c_err)
            fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
            total += await self._ingest(
                watch_id, tid, fresh, name, desc, first_scan, platform="twitter",
                listed_comment_count=listed_cc, comment_count_exact=cc_exact,
                author_uid=user_ref,
            )
        return total, author_dict

    async def _cw_facebook_video(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        work_id: str, name: str, first_scan: bool
    ):
        with get_session() as s:
            w = s.get(CommentWatch, watch_id)
            raw_title = str(w.title or "").strip() if w else ""
            work_desc = "" if raw_title.startswith("FB ") else raw_title
            saved_url = str(w.sec_uid or "").strip() if w else ""
        known, _, _ = self._load_work_known_and_watermark(watch_id, work_id)
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        target_url = (
            saved_url
            if saved_url.startswith(("http://", "https://"))
            else (work_id if str(work_id).startswith(("http://", "https://")) else fb_post_url(work_id))
        )
        author_dict = None
        fcli = FacebookClient(state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds)
        async with fcli.session_scope():
            aw_info, _ = await fcli.fetch_post_detail(target_url)
            if aw_info is not None and (aw_info.author_name or aw_info.desc):
                clean_desc = " ".join(str(aw_info.desc or "").split())[:36]
                display_title = (
                    f"{aw_info.author_name} · {clean_desc}"
                    if aw_info.author_name and clean_desc
                    else (clean_desc or aw_info.author_name)
                )
                if not work_desc and aw_info.desc:
                    work_desc = aw_info.desc[:80]
                author_dict = {
                    "nickname": display_title,
                    "avatar_thumb": {"url_list": [str(aw_info.avatar or aw_info.cover or "")]},
                }
        if identity is None and (str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower() == "browser" or not state):
            raise RuntimeError("缺少 Facebook 账号浏览器隔离身份")
        max_c = max(30, int(eff_scrolls or 5) * 20)
        rows, err, _ = await self._fb_read_comments(
            identity,
            target_url,
            max_pages=int(eff_scrolls or 5),
            max_count=max_c,
            include_replies=inc_replies,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err not in {"empty", "api_empty_comments"} and not rows:
            raise RuntimeError(err)
        fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
        total = await self._ingest(
            watch_id, work_id, fresh, name, work_desc or name, first_scan,
            platform="facebook", source_url=target_url
        )
        return total, author_dict

    async def _cw_facebook_user(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        user_ref: str, name: str, first_scan: bool
    ):
        fb_mode = str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
        if identity is None and (fb_mode == "browser" or not state):
            raise RuntimeError("缺少 Facebook 账号浏览器隔离身份")
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        raw_feed, b_author, err = await self._fb_read_user_posts(
            identity,
            user_ref,
            set(),
            max_pages=4,
            max_items=max(20, int(settings["recent_works"] or 10) * 2),
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err not in {"empty", "api_empty_timeline"} and not raw_feed:
            raise RuntimeError(err)
        author_dict = None
        if isinstance(b_author, dict) and b_author.get("nickname"):
            author_dict = {
                "nickname": str(b_author["nickname"]),
                "avatar_thumb": {"url_list": [str(b_author.get("avatar") or "")]},
            }
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        selected: list[tuple[str, str, str]] = []
        for raw in raw_feed:
            aw = parse_facebook_aweme(raw)
            if aw is None:
                continue
            if not author_dict and aw.author_name:
                author_dict = {
                    "nickname": str(aw.author_name),
                    "avatar_thumb": {"url_list": [str(aw.avatar or "")]},
                }
            if not cutoff or not aw.create_time or aw.create_time >= cutoff:
                selected.append((aw.aweme_id, aw.source_url or fb_post_url(aw.aweme_id), aw.desc))
            if len(selected) >= settings["recent_works"]:
                break
        from app.pacing import PagePacer
        max_c = max(20, int(eff_scrolls or 4) * 20)
        total = 0
        pacer = PagePacer(1.0)
        for pid, purl, desc in selected:
            await pacer.step()
            known, _, _ = self._load_work_known_and_watermark(watch_id, pid)
            rows, c_err, _ = await self._fb_read_comments(
                identity,
                purl,
                max_pages=int(eff_scrolls or 4),
                max_count=max_c,
                include_replies=inc_replies,
                state=state,
                ua=ua,
                proxy=proxy,
            )
            if c_err and not rows:
                self._raise_if_fatal_work_error(c_err)
            fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
            total += await self._ingest(
                watch_id, pid, fresh, name, desc, first_scan,
                platform="facebook", source_url=purl
            )
        return total, author_dict

    async def _cw_youtube_video(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        work_id: str, name: str, first_scan: bool
    ):
        with get_session() as s:
            w = s.get(CommentWatch, watch_id)
            raw_title = str(w.title or "").strip() if w else ""
            work_desc = "" if raw_title.startswith("YT ") else raw_title
            saved_url = str(w.sec_uid or "").strip() if w else ""
        known, _, _ = self._load_work_known_and_watermark(watch_id, work_id)
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        target_url = (
            saved_url
            if saved_url.startswith(("http://", "https://"))
            else (work_id if str(work_id).startswith(("http://", "https://")) else yt_video_url(work_id))
        )
        author_dict = None
        ycli = YouTubeClient(state, ua, proxy=proxy, timeout=self.cfg.engine.request_timeout_seconds)
        async with ycli.session_scope():
            aw_info, _raw, _ = await ycli.fetch_video_detail(target_url)
            if aw_info is not None and (aw_info.author_name or aw_info.desc):
                clean_desc = " ".join(str(aw_info.desc or "").split())[:36]
                display_title = (
                    f"{aw_info.author_name} · {clean_desc}"
                    if aw_info.author_name and clean_desc
                    else (clean_desc or aw_info.author_name)
                )
                if not work_desc and aw_info.desc:
                    work_desc = aw_info.desc[:80]
                author_dict = {
                    "nickname": display_title,
                    "avatar_thumb": {"url_list": [str(aw_info.avatar or aw_info.cover or "")]},
                }
        max_c = max(30, int(eff_scrolls or 5) * 20)
        rows, err, _ = await self._yt_read_comments(
            identity,
            target_url,
            max_pages=int(eff_scrolls or 5),
            max_count=max_c,
            include_replies=inc_replies,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err != "empty" and not rows:
            raise RuntimeError(err)
        fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
        total = await self._ingest(
            watch_id, work_id, fresh, name, work_desc or name, first_scan,
            platform="youtube", source_url=target_url
        )
        return total, author_dict

    async def _cw_youtube_user(
        self, watch_id: int, identity, state: str, ua: str, proxy: str,
        user_ref: str, name: str, first_scan: bool
    ):
        settings = self._comment_watch_settings(watch_id)
        eff_scrolls, inc_replies = self._effective_scan_depth(settings, first_scan)
        raw_feed, b_author, err = await self._yt_read_channel_videos(
            identity,
            user_ref,
            max_pages=3,
            max_items=max(20, int(settings["recent_works"] or 10) * 2),
            include_shorts=True,
            state=state,
            ua=ua,
            proxy=proxy,
        )
        if err and err != "empty" and not raw_feed:
            raise RuntimeError(err)
        author_dict = None
        if isinstance(b_author, dict) and b_author.get("nickname"):
            author_dict = {
                "nickname": str(b_author["nickname"]),
                "avatar_thumb": {"url_list": [str(b_author.get("avatar") or "")]},
            }
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        selected: list[tuple[str, str, str]] = []
        for raw in raw_feed:
            aw = parse_youtube_aweme(raw)
            if aw is None:
                continue
            if not author_dict and aw.author_name:
                author_dict = {
                    "nickname": str(aw.author_name),
                    "avatar_thumb": {"url_list": [str(aw.avatar or "")]},
                }
            if not cutoff or not aw.create_time or aw.create_time >= cutoff:
                selected.append((aw.aweme_id, aw.source_url or yt_video_url(aw.aweme_id), aw.desc))
            if len(selected) >= settings["recent_works"]:
                break
        from app.pacing import PagePacer
        max_c = max(20, int(eff_scrolls or 4) * 20)
        total = 0
        pacer = PagePacer(0.85)
        for pid, purl, desc in selected:
            await pacer.step()
            known, _, _ = self._load_work_known_and_watermark(watch_id, pid)
            rows, c_err, _ = await self._yt_read_comments(
                identity,
                purl,
                max_pages=int(eff_scrolls or 4),
                max_count=max_c,
                include_replies=inc_replies,
                state=state,
                ua=ua,
                proxy=proxy,
            )
            if c_err and not rows:
                self._raise_if_fatal_work_error(c_err)
            fresh = [c for c in rows if c and c.get("comment_id") and c["comment_id"] not in known]
            total += await self._ingest(
                watch_id, pid, fresh, name, desc, first_scan,
                platform="youtube", source_url=purl
            )
        return total, author_dict
