"""评论监控主流程及抖音、快手、视频号、TikTok 评论监听拉取。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import time

from sqlmodel import select

from app.account_lifecycle import AccountUnavailableError
from app.browser import fetch_channels_comments, fetch_channels_works, fetch_comments, fetch_creator_comments, fetch_ks_comments, fetch_ks_videos, fetch_videos
from app.browser.tiktok_fetcher import fetch_tiktok_comments, fetch_tiktok_profile_works
from app.db import get_session
from app.engine.monitor_helpers import log
from app.models import CommentRecord, CommentWatch, DouyinAccount
from app.platforms.channels import ChannelsProtocolClient, flatten_channels_comments, parse_channels_comment, parse_channels_feed, parse_self_user as parse_channels_self_user
from app.platforms.douyin import (
    DouyinClient,
    cookie_from_state as dy_cookie_from_state,
    parse_comment,
    parse_creator_comment,
)
from app.platforms.douyin.extract import pick_douyin_cover
from app.platforms.douyin.web_session import context_key, validated_detail_context
from app.platforms.kuaishou import flatten_ks_comments, parse_ks_comment, parse_ks_feed, parse_self_user as parse_ks_self_user
from app.platforms.rednote import RednoteApiError
from app.platforms.tiktok import TikTokNativeClient, parse_tiktok_aweme, parse_tiktok_comment
from app.platforms.tiktok.urls import video_url as tiktok_video_url
from app.platforms.xhs import XhsApiError
from app.risk import OperationKind, RiskCategory, classify_platform_error
from app.settings import get_setting
from app.transport_matrix import douyin_client_environment


_DOUYIN_GENERIC_TITLES = frozenset({
    "抖音",
    "抖音短视频",
    "抖音-记录美好生活",
    "抖音-记录美好生活的视频平台",
})
_DOUYIN_BLOCKED_TITLE_MARKERS = ("验证码", "安全验证", "人机验证")


def is_placeholder_watch_title(
    title: str | None,
    platform: str,
    kind: str = "",
    aweme_id: str = "",
    sec_uid: str = "",
) -> bool:
    """判断评论监控标题是否仍为系统生成的默认占位文案，便于首轮解析后自动回填真实标题。"""
    t = str(title or "").strip()
    if not t:
        return True
    if (aweme_id and t == aweme_id) or (sec_uid and t == sec_uid):
        return True
    pf = str(platform or "").strip().lower()
    if pf == "douyin":
        return t.startswith("视频 ")
    if pf in {"xhs", "rednote"}:
        return t.startswith("笔记 ")
    if pf == "kuaishou":
        return t.startswith("作品 ")
    if pf == "shipinhao":
        return t.startswith("视频号作品 ")
    if pf == "tiktok":
        return (bool(aweme_id) and t.endswith(f" 视频 {aweme_id}")) or t.startswith("视频 ")
    if pf == "bilibili":
        return t.startswith(("B站稿件 ", "UP主 "))
    if pf == "instagram":
        return t.startswith("IG ") or (kind == "user" and bool(sec_uid) and t == f"@{sec_uid}")
    if pf == "twitter":
        return (
            t.startswith(("推文 ", "X 用户 "))
            or (bool(aweme_id) and f" 推文 {aweme_id}" in t)
            or (kind == "user" and bool(sec_uid) and t == f"@{sec_uid}")
        )
    if pf == "facebook":
        return t.startswith("FB ") or t.startswith(("http://", "https://"))
    if pf == "youtube":
        return t.startswith("YT ") or t.startswith(("http://", "https://"))
    return False


def _first_http_url(urls) -> str:
    if isinstance(urls, str):
        return urls.strip() if urls.strip().startswith(("http://", "https://")) else ""
    for item in (urls or []):
        if isinstance(item, str) and item.strip().startswith(("http://", "https://")):
            return item.strip()
    return ""


def _clean_douyin_dom_title(raw: str) -> str:
    text = " ".join(str(raw or "").split())
    for suffix in (" - 抖音", " - Douyin", "_抖音", "｜抖音", "| 抖音"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    if not text or text in _DOUYIN_GENERIC_TITLES:
        return ""
    if any(marker in text for marker in _DOUYIN_BLOCKED_TITLE_MARKERS):
        return ""
    return text


def format_douyin_video_watch_meta(
    detail: dict | None,
    *,
    dom_meta: dict | None = None,
) -> tuple[str, str, str]:
    """从抖音作品详情 JSON（或页面 DOM 兜底）提取 (展示标题, 头像/封面 URL, 作品描述)。"""
    author_name = ""
    desc = ""
    avatar = ""

    if isinstance(detail, dict):
        author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
        author_name = " ".join(str(author.get("nickname") or "").split())
        desc = " ".join(str(detail.get("desc") or detail.get("preview_title") or "").split())
        for key in ("avatar_thumb", "avatar_medium", "avatar_larger"):
            obj = author.get(key)
            if isinstance(obj, dict):
                avatar = _first_http_url(obj.get("url_list"))
                if avatar:
                    break
        if not avatar:
            avatar = pick_douyin_cover(detail.get("video")) or ""
        if not avatar and isinstance(detail.get("images"), list):
            for img in detail.get("images") or []:
                if isinstance(img, dict):
                    avatar = _first_http_url(img.get("url_list"))
                    if avatar:
                        break

    if isinstance(dom_meta, dict):
        if not author_name:
            cand_author = " ".join(str(dom_meta.get("author_name") or "").split()).lstrip("@").strip()
            if cand_author and not any(m in cand_author for m in _DOUYIN_BLOCKED_TITLE_MARKERS):
                author_name = cand_author
        if not desc:
            cand_desc = _clean_douyin_dom_title(dom_meta.get("desc") or "")
            if not cand_desc:
                cand_desc = _clean_douyin_dom_title(dom_meta.get("title") or "")
            desc = cand_desc
        if not avatar:
            avatar = _first_http_url(dom_meta.get("avatar") or "")

    clean_desc = desc[:36]
    if author_name and clean_desc:
        display_title = f"{author_name} · {clean_desc}"
    else:
        display_title = clean_desc or author_name
    return display_title, avatar, desc[:80]


def douyin_video_author_payload(
    detail: dict | None,
    *,
    dom_meta: dict | None = None,
) -> tuple[dict | None, str]:
    display_title, avatar, work_desc = format_douyin_video_watch_meta(detail, dom_meta=dom_meta)
    if not display_title and not avatar:
        return None, ""
    return {
        "nickname": display_title,
        "avatar_thumb": {"url_list": [avatar] if avatar else []},
    }, work_desc


class CommentWatchMixin:
    # ── 独立评论监控(CommentWatch)──
    def _uses_shared_shipinhao_protocol(self) -> bool:
        read_mode = str(getattr(self.cfg.engine, "channels_read_mode", "auto") or "auto").lower()
        return (
            read_mode in {"auto", "protocol"}
            and ChannelsProtocolClient.from_config(self.cfg) is not None
        )

    def _comment_watch_lane_key(
        self,
        platform: str,
        account_id: int | None,
        watch_id: int,
    ) -> tuple[str, int | str]:
        """计算评论监控的并发通道键（覆盖全平台）：
        - 视频号本地微信协议通道（或无绑定账号）共用单机通道，避免多任务争抢同一桌面微信会话；
        - 绑定账号的监控按账号分通道：同账号有序串行，不同账号与不同平台多线并发；
        - 匿名公开监控按监控 ID 独立分通道，受出口闸门与全局并发上限统一约束。
        """
        pf = str(platform or "").strip().lower()
        if pf == "shipinhao" and (not account_id or self._uses_shared_shipinhao_protocol()):
            return ("shipinhao", "local")
        if account_id:
            return ("acc", int(account_id))
        return ("anon", int(watch_id))

    async def _scan_comment_watches(self):
        from app.services.login_sessions import has_active_open_browser

        due_rows: list[tuple[int, int | None, str, datetime | None]] = []
        with get_session() as s:
            ws = s.exec(select(CommentWatch).where(CommentWatch.enabled == True)).all()  # noqa: E712
            for w in ws:
                if w.id is not None and self._periodic_due(w, "comment_watch"):
                    due_rows.append((int(w.id), w.account_id, str(w.platform or ""), w.last_scan_at))
        if not due_rows:
            return

        # 优先调度从未扫描或距上次扫描最久的监控，避免同账号下前排监控长期挤占后排
        due_rows.sort(key=lambda item: (item[3] is not None, item[3] or datetime.min, item[0]))

        lanes: dict[tuple[str, int | str], list[tuple[int, int | None, str]]] = {}
        for wid, aid, pf, _last_scan_at in due_rows:
            lane_key = self._comment_watch_lane_key(pf, aid, wid)
            lanes.setdefault(lane_key, []).append((wid, aid, pf))

        started_running = bool(getattr(self, "_running", False))

        async def _run_lane(
            lane_key: tuple[str, int | str],
            lane_items: list[tuple[int, int | None, str]],
        ) -> None:
            same_account_lane = lane_key[0] == "acc"
            shared_shipinhao_lane = lane_key == ("shipinhao", "local")
            for index, (wid, aid, pf) in enumerate(lane_items):
                if started_running and not self._running:
                    return
                if index > 0:
                    with get_session() as s:
                        cur = s.get(CommentWatch, wid)
                        if cur is None or not cur.enabled:
                            continue
                        cur_aid = cur.account_id
                        cur_pf = str(cur.platform or "")
                    if self._comment_watch_lane_key(cur_pf, cur_aid, wid) != lane_key:
                        continue
                    aid = cur_aid
                    pf = cur_pf
                if aid and (
                    await has_active_open_browser(aid)
                    or self.browser.lock_for(f"acc:{aid}").locked()
                ):
                    if same_account_lane:
                        return
                    continue
                if shared_shipinhao_lane and not aid and self.browser.lock_for("shipinhao:local").locked():
                    return
                try:
                    res = await self.scan_comment_watch(wid)
                except AccountUnavailableError as exc:
                    log.warning("评论监控 %s (%s) 绑定账号不可用，结束本轮通道: %s", wid, pf, exc)
                    if same_account_lane:
                        return
                    continue
                except Exception as exc:
                    log.warning("评论监控 %s (%s) 并发调度异常: %s", wid, pf, exc)
                    continue
                if aid and isinstance(res, dict) and res.get("skipped") is True:
                    # 账号触发冷却/最小间隔/连续操作休息/夜间静默/登录态或代理不可用时，
                    # 同账号本轮后续监控命中相同闸门，提前结束本账号通道，留待下轮续扫。
                    if same_account_lane:
                        return

        lane_entries = list(lanes.items())
        if len(lane_entries) == 1:
            lane_key, lane_items = lane_entries[0]
            await _run_lane(lane_key, lane_items)
            return

        results = await asyncio.gather(
            *(_run_lane(lane_key, lane_items) for lane_key, lane_items in lane_entries),
            return_exceptions=True,
        )
        for (lane_key, _), res in zip(lane_entries, results):
            if isinstance(res, BaseException):
                if isinstance(res, Exception):
                    log.warning("评论监控并发通道 %s 执行异常: %s", lane_key, res)
                else:
                    raise res

    async def scan_comment_watch(self, watch_id: int, *,
                                 interactive_read: bool = False) -> dict:
        key = f"cw:{watch_id}"
        if key in self._inflight:
            return {"ok": True, "new_comments": 0, "skipped": "正在抓取中"}
        self._inflight.add(key)
        try:
            with get_session() as s:
                w = s.get(CommentWatch, watch_id)
                account_id = w.account_id if w else None
                platform = str(w.platform or "").strip().lower() if w else ""
            fallback_key = (
                "shipinhao:local"
                if platform == "shipinhao" and not account_id
                else key
            )
            return await self._guarded_read_dict(
                account_id, OperationKind.READ_HEAVY, fallback_key,
                lambda: self._scan_comment_watch_locked(watch_id),
                interactive_read=interactive_read,
                use_scan_sem=not interactive_read)
        finally:
            self._inflight.discard(key)

    async def _scan_comment_watch_locked(self, watch_id: int) -> dict:
        with get_session() as s:
            w = s.get(CommentWatch, watch_id)
            if not w:
                return {"ok": False, "error": "watch not found"}
            first_scan = w.last_scan_at is None
            platform = w.platform
            kind, mode = w.kind, w.mode
            aweme_id, sec_uid = w.aweme_id, w.sec_uid
            account_id = w.account_id
            xsec_token = w.xsec_token or ""
            name = w.title or aweme_id or (sec_uid[:12] if sec_uid else "watch")
            need_meta = is_placeholder_watch_title(w.title, platform, kind, aweme_id, sec_uid) or not w.avatar
            state = creator_state = proxy = ""
            ua = self.cfg.engine.user_agent
            identity = None
            has_creator = False
            douyin_detail_context = None
            if account_id:
                acc = s.get(DouyinAccount, account_id)
                if not acc or acc.platform != platform or acc.status != "active":
                    pname = {
                        "douyin": "抖音", "xhs": "小红书", "rednote": "海外小红书",
                        "kuaishou": "快手", "shipinhao": "视频号", "tiktok": "TikTok",
                        "bilibili": "哔哩哔哩", "instagram": "Instagram",
                        "twitter": "Twitter", "facebook": "Facebook", "youtube": "YouTube",
                    }.get(platform, platform)
                    msg = f"绑定的 {pname} 账号不存在或登录态已失效，请重新绑定/登录"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg, "skipped": True}
                if (platform == "tiktok"
                        and not (acc.storage_state
                                 or acc.creator_storage_state)):
                    msg = "绑定的 TikTok 账号缺少登录会话，请重新登录"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg}
                if self._proxy_bad(acc):
                    msg = "账号代理标记为不可用(proxy bad),已跳过以免暴露真实 IP"
                    w2 = s.get(CommentWatch, watch_id)
                    if w2:
                        w2.last_scan_at = datetime.utcnow()
                        w2.last_error = msg
                        s.add(w2); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg, "skipped": True}
                state = acc.storage_state or acc.creator_storage_state or ""
                creator_state = acc.creator_storage_state or ""
                proxy = acc.proxy or ""
                has_creator = bool(creator_state)
                identity = (
                    self.browser.identity_for(acc)
                    if callable(getattr(self.browser, "identity_for", None))
                    else None
                )
                ua = self._direct_request_ua(identity if identity is not None else acc)
                if platform == "douyin" and state:
                    douyin_detail_context = validated_detail_context(
                        get_setting(context_key(account_id), ""), acc, state, ua)
            if identity is None and not account_id:
                identity, anon_px = self._anon_identity_proxy(platform, session=s)
                proxy = proxy or anon_px
            if platform == "tiktok" and not w.account_id:
                msg = "TikTok 评论监控必须绑定已登录账号"
                w.last_scan_at = datetime.utcnow()
                w.last_error = msg
                s.add(w); s.commit()
                return {"ok": False, "new_comments": 0, "error": msg}
            if platform == "instagram":
                acc_ig = s.get(DouyinAccount, w.account_id) if w.account_id else None
                if not w.account_id or not acc_ig or acc_ig.platform != "instagram" or acc_ig.status != "active" or not state:
                    msg = "Instagram 评论监控必须绑定已登录且状态正常的 Instagram 账号"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg}
            if platform == "twitter":
                acc_tw = s.get(DouyinAccount, w.account_id) if w.account_id else None
                if not w.account_id or not acc_tw or acc_tw.platform != "twitter" or acc_tw.status != "active" or not state:
                    msg = "Twitter 评论监控必须绑定已登录且状态正常的 Twitter 账号"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg}
            if platform == "facebook":
                acc_fb = s.get(DouyinAccount, w.account_id) if w.account_id else None
                if not w.account_id or not acc_fb or acc_fb.platform != "facebook" or acc_fb.status != "active" or not state:
                    msg = "Facebook 评论监控必须绑定已登录且状态正常的 Facebook 账号"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg}
            if platform == "youtube":
                acc_yt = s.get(DouyinAccount, w.account_id) if w.account_id else None
                if acc_yt and (acc_yt.platform != "youtube" or acc_yt.status != "active"):
                    msg = "绑定的 YouTube 账号状态异常或已失效，请重新登录"
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
                    return {"ok": False, "new_comments": 0, "error": msg}

        is_adspower_watch = (
            identity is not None
            and not proxy
            and (
                str(getattr(identity, "browser_backend", "") or "").strip().lower() == "adspower"
                or (
                    callable(getattr(self.browser, "effective_browser_backend", None))
                    and self.browser.effective_browser_backend(identity) == "adspower"
                )
            )
        )
        # 公开抖音读取可复用一个带 Cookie 的 Web API 会话；创作中心仍由
        # 浏览器处理。没有登录态时 hybrid 继续允许匿名浏览器回退。AdsPower 账号强制走浏览器代理。
        api_client = None
        if (platform == "douyin" and mode == "public" and not is_adspower_watch
                and self.cfg.engine.douyin_read_mode in {"api", "hybrid"}):
            cookie = dy_cookie_from_state(state)
            if cookie:
                api_client = DouyinClient(
                    cookie, ua,
                    timeout=self.cfg.engine.request_timeout_seconds,
                    proxy=proxy,
                    storage_state=state,
                    detail_context=douyin_detail_context,
                    **douyin_client_environment(identity))

        error = ""
        total_new = 0
        author = None
        if not hasattr(self, "_watch_scan_hints"):
            self._watch_scan_hints = {}
        self._watch_scan_hints.pop(watch_id, None)
        if platform == "xhs" and not state:
            msg = "小红书评论监控需要绑定一个已登录的小红书账号(笔记页需登录)"
            with get_session() as s:
                w = s.get(CommentWatch, watch_id)
                if w:
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
            return {"ok": False, "new_comments": 0, "error": msg}
        if platform == "rednote" and not state:
            msg = "海外小红书评论监控需要绑定一个已登录的海外小红书账号(笔记页需登录)"
            with get_session() as s:
                w = s.get(CommentWatch, watch_id)
                if w:
                    w.last_scan_at = datetime.utcnow()
                    w.last_error = msg
                    s.add(w); s.commit()
            return {"ok": False, "new_comments": 0, "error": msg}
        try:
            if platform == "xhs" and kind == "user":
                total_new, author = await self._cw_xhs_creator(
                    watch_id, identity, state, sec_uid,
                    xsec_token, name, first_scan, proxy)
            elif platform == "xhs":   # 单条笔记
                total_new, author = await self._cw_xhs_note(
                    watch_id, identity, state, aweme_id,
                    xsec_token, name, first_scan, proxy)
            elif platform == "rednote" and kind == "user":
                total_new, author = await self._cw_rednote_creator(
                    watch_id, identity, state, sec_uid,
                    xsec_token, name, first_scan, proxy)
            elif platform == "rednote":
                total_new, author = await self._cw_rednote_note(
                    watch_id, identity, state, aweme_id,
                    xsec_token, name, first_scan, proxy)
            elif platform == "kuaishou" and kind == "user":
                total_new, author = await self._cw_ks_user(watch_id, identity, sec_uid,
                                                           name, first_scan)
            elif platform == "kuaishou":   # 单条作品
                total_new, author = await self._cw_ks_video(watch_id, identity, aweme_id,
                                                            name, first_scan)
            elif platform == "tiktok" and kind == "user":
                total_new, author = await self._cw_tiktok_user(
                    watch_id, identity, state, sec_uid, name, first_scan, proxy)
            elif platform == "tiktok":
                total_new, author = await self._cw_tiktok_video(
                    watch_id, identity, state, aweme_id, sec_uid, name,
                    first_scan, proxy)
            elif platform == "shipinhao" and kind == "user":
                total_new, author = await self._cw_channels_user(
                    watch_id, identity, state, sec_uid, name, first_scan)
            elif platform == "shipinhao":
                total_new, author = await self._cw_channels_video(
                    watch_id, identity, state, aweme_id, xsec_token, name, first_scan)
            elif platform == "bilibili" and kind == "user":
                total_new, author = await self._cw_bilibili_user(
                    watch_id, identity, state, ua, proxy, sec_uid, name, first_scan)
            elif platform == "bilibili":
                total_new, author = await self._cw_bilibili_video(
                    watch_id, identity, state, ua, proxy, aweme_id, name, first_scan)
            elif platform == "instagram" and kind == "user":
                total_new, author = await self._cw_instagram_user(
                    watch_id, identity, state, ua, proxy, sec_uid, name, first_scan)
            elif platform == "instagram":
                total_new, author = await self._cw_instagram_video(
                    watch_id, identity, state, ua, proxy, aweme_id, name, first_scan)
            elif platform == "twitter" and kind == "user":
                total_new, author = await self._cw_twitter_user(
                    watch_id, identity, state, ua, proxy, sec_uid, name, first_scan)
            elif platform == "twitter":
                total_new, author = await self._cw_twitter_video(
                    watch_id, identity, state, ua, proxy, aweme_id, name, first_scan)
            elif platform == "facebook" and kind == "user":
                total_new, author = await self._cw_facebook_user(
                    watch_id, identity, state, ua, proxy, sec_uid, name, first_scan)
            elif platform == "facebook":
                total_new, author = await self._cw_facebook_video(
                    watch_id, identity, state, ua, proxy, aweme_id, name, first_scan)
            elif platform == "youtube" and kind == "user":
                total_new, author = await self._cw_youtube_user(
                    watch_id, identity, state, ua, proxy, sec_uid, name, first_scan)
            elif platform == "youtube":
                total_new, author = await self._cw_youtube_video(
                    watch_id, identity, state, ua, proxy, aweme_id, name, first_scan)
            elif kind == "user" and mode == "creator":
                total_new, author = await self._cw_creator(watch_id, identity, has_creator,
                                                           name, first_scan)
            elif kind == "user":
                total_new, author = await self._cw_user_public(
                    watch_id, identity, sec_uid, name, first_scan,
                    api_client=api_client, watch_account_id=account_id)
            else:  # video
                total_new, author = await self._cw_video(
                    watch_id, identity, aweme_id, name, first_scan,
                    api_client=api_client, watch_account_id=account_id,
                    resolve_meta=need_meta)
        except (XhsApiError, RednoteApiError) as e:
            error = e
            log.warning(
                "评论监控 %s (%s/%s, account=%s) 失败 [%s/%s]: %s",
                watch_id,
                platform,
                kind,
                account_id or "-",
                getattr(e, "category", "") or "api",
                getattr(e, "signal", "") or "-",
                e,
            )
        except Exception as e:
            category, _signal = classify_platform_error(e)
            error = (
                e
                if category in {RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}
                else (str(e) if isinstance(e, RuntimeError) and str(e) else repr(e))
            )
            log.warning(
                "评论监控 %s (%s/%s, account=%s) 失败: %s",
                watch_id,
                platform,
                kind,
                account_id or "-",
                e,
            )

        scan_hint = str(getattr(self, "_watch_scan_hints", {}).pop(watch_id, "") or "")
        with get_session() as s:
            w = s.get(CommentWatch, watch_id)
            if w:
                w.last_scan_at = datetime.utcnow()
                w.last_error = str(error or "")
                if author:
                    if is_placeholder_watch_title(
                        w.title, w.platform, w.kind, w.aweme_id, w.sec_uid
                    ):
                        w.title = author.get("nickname") or w.title
                    ava = (author.get("avatar_thumb") or {}).get("url_list") or []
                    if ava and ava[0] and (not w.avatar or w.platform in {"instagram", "twitter", "facebook", "youtube"}):
                        w.avatar = ava[0]
                w.comment_count = len(s.exec(select(CommentRecord.id)
                                             .where(CommentRecord.watch_id == watch_id)).all())
                s.add(w); s.commit()
        res = {"ok": not error, "new_comments": total_new, "error": error}
        if scan_hint:
            res["hint"] = scan_hint
        return res

    async def _ingest(
        self,
        watch_id,
        aweme_id,
        fresh,
        name,
        work_desc,
        first_scan,
        platform="douyin",
        *,
        xsec_token: str = "",
        author_unique_id: str = "",
        source_url: str = "",
    ) -> int:
        """fresh: parse_comment 结果(无 aweme_id)。入库 + 按时间水位线推送。"""
        if not fresh:
            return 0
        with get_session() as s:
            times = s.exec(select(CommentRecord.create_time)
                           .where(CommentRecord.watch_id == watch_id)
                           .where(CommentRecord.aweme_id == aweme_id)).all()
            prev_max = max([t for t in times if t] or [0])
            for c in fresh:
                s.add(CommentRecord(platform=platform, watch_id=watch_id,
                                    aweme_id=aweme_id, **c))
            s.commit()
        newer = [c for c in fresh if c["create_time"] > prev_max]
        if not first_scan and newer:
            await self._notify_comments(
                name,
                work_desc,
                newer,
                aweme_id=str(aweme_id or ""),
                platform=platform,
                watch_id=watch_id,
                xsec_token=str(xsec_token or ""),
                author_unique_id=str(author_unique_id or ""),
                source_url=str(source_url or ""),
            )
        return len(fresh)

    def _comment_watch_settings(self, watch_id: int) -> dict:
        cfg = self.cfg.engine
        with get_session() as s:
            watch = s.get(CommentWatch, watch_id)
            explicit_days = int(watch.recent_days or 0) if watch else 0
            return {
                "account_id": watch.account_id if watch else None,
                "explicit_recent_days": explicit_days,
                "recent_works": ((watch.recent_works if watch else 0)
                                 or cfg.comment_recent_works),
                "recent_days": (explicit_days or cfg.comment_recent_days),
                "max_scrolls": ((watch.max_scrolls if watch else 0)
                                or cfg.comment_max_scrolls),
            }

    async def _cw_video(self, watch_id, identity, aweme_id, name, first_scan,
                        api_client=None, work_desc="", watch_account_id: int | None = None,
                        resolve_meta: bool = False):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        with get_session() as s:
            known = set(s.exec(select(CommentRecord.comment_id)
                               .where(CommentRecord.watch_id == watch_id)
                               .where(CommentRecord.aweme_id == aweme_id)).all())

        raw, err = [], ""
        author_meta = None
        if api_client is not None and cfg.douyin_read_mode in {"api", "hybrid"}:
            try:
                async with api_client.session_scope():
                    raw = await api_client.fetch_all_comments(aweme_id)
                    comments_err = api_client.last_error or ""
                    if resolve_meta and (raw or not comments_err):
                        try:
                            detail = await api_client.fetch_video_detail(aweme_id)
                            author_meta, detail_desc = douyin_video_author_payload(detail)
                            if detail_desc and not work_desc:
                                work_desc = detail_desc
                        except Exception as meta_exc:
                            log.debug("抖音评论监控(视频=%s) 详情元数据获取失败: %s", aweme_id, meta_exc)
                fresh = [c for c in (parse_comment(rc) for rc in raw)
                         if c and c["comment_id"] not in known]
                # 非空响应即使全部是已知评论也代表 API 成功，不应重复打开浏览器。
                if raw or not comments_err:
                    return (await self._ingest(
                        watch_id, aweme_id, fresh, name, work_desc or name,
                        first_scan), author_meta)
                err = comments_err or "empty_response"
                if cfg.douyin_read_mode == "api":
                    raise RuntimeError(f"douyin_api_comments:{err}")
                log.debug("抖音评论监控(视频=%s) API 空响应(%s)，回退浏览器", aweme_id, err)
            except Exception as exc:
                err = f"api:{type(exc).__name__}"
                if cfg.douyin_read_mode == "api":
                    log.info("评论监控(视频)API 失败 %s: %s", aweme_id, exc)
                    raise
        elif cfg.douyin_read_mode == "api":
            raise RuntimeError("douyin_api_comments:no_cookie")
        meta_out = {} if resolve_meta else None
        raw, browser_err = await fetch_comments(
            self.browser, identity, aweme_id, known,
            max_scrolls=settings["max_scrolls"],
            block_media=cfg.block_media_resources,
            meta_out=meta_out)
        if meta_out:
            author_meta, detail_desc = douyin_video_author_payload(
                meta_out.get("detail"), dom_meta=meta_out.get("dom_meta"))
            if detail_desc and not work_desc:
                work_desc = detail_desc
        err = browser_err or err
        if err:
            log.info("评论监控(视频)%s: %s", aweme_id, err)
        fresh = [c for c in (parse_comment(rc) for rc in raw) if c]
        n = await self._ingest(watch_id, aweme_id, fresh, name,
                               work_desc or name, first_scan)
        return n, author_meta

    async def _cw_user_public(self, watch_id, identity, sec_uid, name, first_scan,
                              api_client=None, watch_account_id: int | None = None):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        items, author, err = [], None, ""
        if api_client is not None and cfg.douyin_read_mode in {"api", "hybrid"}:
            try:
                async with api_client.session_scope():
                    items = await api_client.fetch_all_video_list(sec_uid)
                    author = await api_client.fetch_profile(sec_uid)
                if not items:
                    err = api_client.last_error or "empty_response"
                if not items and cfg.douyin_read_mode == "hybrid":
                    log.debug("抖音评论监控(账号) API 作品空响应(%s)，回退浏览器", err)
            except Exception as exc:
                err = f"api:{type(exc).__name__}"
                if cfg.douyin_read_mode == "api":
                    log.info("评论监控(账号)API 失败 %s: %s", sec_uid, exc)
                    raise
        if not items and cfg.douyin_read_mode != "api":
            items, author, browser_err = await fetch_videos(
                self.browser, identity, sec_uid, set(), max_scrolls=4,
                block_media=cfg.block_media_resources)
            err = browser_err or err
        elif not items and err and cfg.douyin_read_mode == "api":
            raise RuntimeError(f"douyin_api_works:{err}")
        if err:
            log.info("评论监控(账号)%s: %s", sec_uid, err)
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        works = []
        for it in items:
            aid = str(it.get("aweme_id") or "")
            ct = int(it.get("create_time") or 0)
            if aid and (not cutoff or not ct or ct >= cutoff):
                works.append((aid, (it.get("desc") or "")))
        from app.pacing import PagePacer
        works = works[:settings["recent_works"]]
        total = 0
        pacer = PagePacer(0.85)
        for aid, desc in works:
            await pacer.step()
            with get_session() as s:
                known = set(s.exec(select(CommentRecord.comment_id)
                                   .where(CommentRecord.watch_id == watch_id)
                                   .where(CommentRecord.aweme_id == aid)).all())
            n, _ = await self._cw_video(
                watch_id, identity, aid, name, first_scan,
                api_client=api_client, work_desc=desc,
                watch_account_id=watch_account_id)
            total += n
        return total, author

    # ── 快手评论监控(浏览器拦截 GraphQL)──
    async def _cw_ks_video(self, watch_id, identity, photo_id, name, first_scan):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        with get_session() as s:
            known = set(s.exec(select(CommentRecord.comment_id)
                               .where(CommentRecord.watch_id == watch_id)
                               .where(CommentRecord.aweme_id == photo_id)).all())
        raw, err = await fetch_ks_comments(self.browser, identity, photo_id, known,
                                           max_scrolls=settings["max_scrolls"],
                                           block_media=cfg.block_media_resources)
        if err:
            log.info("评论监控(快手作品)%s: %s", photo_id, err)
        fresh = [c for c in (parse_ks_comment(rc) for rc in flatten_ks_comments(raw)) if c]
        n = await self._ingest(watch_id, photo_id, fresh, name, name, first_scan,
                               platform="kuaishou")
        return n, None

    async def _cw_ks_user(self, watch_id, identity, user_id, name, first_scan):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        items, author, err = await fetch_ks_videos(self.browser, identity, user_id, set(),
                                                   max_scrolls=4,
                                                   block_media=cfg.block_media_resources)
        if err:
            log.info("评论监控(快手账号)%s: %s", user_id, err)
        works = []
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        for feed in items:
            aw = parse_ks_feed(feed)
            if aw and (not aw.create_time or aw.create_time >= cutoff):
                works.append((aw.aweme_id, aw.desc))
                if len(works) >= settings["recent_works"]:
                    break
        from app.pacing import PagePacer
        total = 0
        pacer = PagePacer(0.95)
        for pid, desc in works:
            await pacer.step()
            with get_session() as s:
                known = set(s.exec(select(CommentRecord.comment_id)
                                   .where(CommentRecord.watch_id == watch_id)
                                   .where(CommentRecord.aweme_id == pid)).all())
            raw, _e = await fetch_ks_comments(self.browser, identity, pid, known,
                                              max_scrolls=settings["max_scrolls"],
                                              block_media=cfg.block_media_resources)
            fresh = [c for c in (parse_ks_comment(rc) for rc in flatten_ks_comments(raw)) if c]
            total += await self._ingest(watch_id, pid, fresh, name, desc, first_scan,
                                        platform="kuaishou")
        author_dict = parse_ks_self_user(author) if author else None
        return total, ({"nickname": author_dict["nickname"],
                        "avatar_thumb": {"url_list": [author_dict["avatar"]]}}
                       if author_dict else None)

    # ── 视频号评论监控(优先微信 Finder 原生 pc_findergetcommentlist 协议)──
    async def _cw_channels_video(
            self, watch_id, identity, state, object_id, object_nonce_id,
            name, first_scan, work_desc="", proto_client=None):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        read_mode = str(getattr(cfg, "channels_read_mode", "auto") or "auto").lower()
        owns_client = False
        if proto_client is None and read_mode in {"auto", "protocol"}:
            proto_client = ChannelsProtocolClient.from_config(self.cfg)
            owns_client = proto_client is not None

        resolved_oid = str(object_id or "").strip()
        resolved_nid = str(object_nonce_id or "").strip()
        try:
            if proto_client is not None:
                if not resolved_oid.isdecimal() or not resolved_nid:
                    is_obj_or_share = resolved_oid.isdecimal() or resolved_oid.startswith("sph:")
                    detail_obj, detail_err = await proto_client.fetch_feed_detail(
                        object_id=resolved_oid if is_obj_or_share else "",
                        export_id="" if is_obj_or_share else resolved_oid,
                    )
                    if detail_obj:
                        resolved_oid = str(
                            detail_obj.get("id") or detail_obj.get("objectId") or resolved_oid
                        )
                        resolved_nid = str(detail_obj.get("objectNonceId") or resolved_nid)
                        aw_detail = parse_channels_feed(detail_obj)
                        with get_session() as s:
                            w = s.get(CommentWatch, watch_id)
                            if w:
                                w.aweme_id = resolved_oid
                                if resolved_nid:
                                    w.xsec_token = resolved_nid
                                if aw_detail and is_placeholder_watch_title(
                                    w.title, w.platform, w.kind, w.aweme_id, w.sec_uid
                                ):
                                    w.title = aw_detail.desc[:40] or aw_detail.author_name or w.title
                                if aw_detail and not w.avatar:
                                    w.avatar = aw_detail.avatar or aw_detail.cover or w.avatar
                                s.add(w)
                                s.commit()
                    elif read_mode == "protocol" or not state:
                        raise RuntimeError(detail_err or "无法解析视频号作品详情(objectId/objectNonceId)")

                if resolved_oid.isdecimal() and resolved_nid:
                    with get_session() as s:
                        known = set(s.exec(select(CommentRecord.comment_id).where(
                            CommentRecord.watch_id == watch_id,
                            CommentRecord.aweme_id == resolved_oid)).all())
                    comments, _audit, proto_err = await proto_client.collect_comments(
                        resolved_oid,
                        resolved_nid,
                        limit=max(100, settings["max_scrolls"] * 20),
                        include_replies=True,
                        max_pages=max(2, settings["max_scrolls"]),
                    )
                    if comments or not proto_err or read_mode == "protocol" or not state:
                        if proto_err and not comments:
                            raise RuntimeError(proto_err)
                        fresh = [c for c in comments if c and c["comment_id"] not in known]
                        n = await self._ingest(
                            watch_id, resolved_oid, fresh, name,
                            work_desc or name, first_scan, platform="shipinhao",
                            xsec_token=resolved_nid)
                        return n, None
        finally:
            if owns_client and proto_client is not None:
                await proto_client.close()

        if read_mode == "protocol" or not state:
            raise RuntimeError(
                "视频号评论监控需要连接本机已登录微信，请先在「设置 → 视频号微信通道」开启一键本地代理并在微信内打开一次视频号页面"
            )
        with get_session() as s:
            known = set(s.exec(select(CommentRecord.comment_id).where(
                CommentRecord.watch_id == watch_id,
                CommentRecord.aweme_id == resolved_oid)).all())
        raw, err = await fetch_channels_comments(
            self.browser, identity, resolved_oid, known,
            max_scrolls=settings["max_scrolls"],
            block_media=cfg.block_media_resources)
        if err:
            log.info("评论监控(视频号作品)%s: %s", resolved_oid, err)
        fresh = [
            c for c in (parse_channels_comment(rc) for rc in flatten_channels_comments(raw))
            if c and c["comment_id"] not in known
        ]
        n = await self._ingest(
            watch_id, resolved_oid, fresh, name, work_desc or name,
            first_scan, platform="shipinhao", xsec_token=resolved_nid)
        return n, None

    async def _cw_channels_user(self, watch_id, identity, state, user_id, name, first_scan):
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        read_mode = str(getattr(cfg, "channels_read_mode", "auto") or "auto").lower()
        proto_client = (
            ChannelsProtocolClient.from_config(self.cfg)
            if read_mode in {"auto", "protocol"}
            else None
        )
        items: list = []
        author = None
        err = ""
        try:
            if proto_client is not None:
                items, author, err = await proto_client.fetch_user_feeds(
                    user_id,
                    max_results=max(10, settings["recent_works"]),
                    max_pages=4,
                )
            if not items and (proto_client is None or (read_mode == "auto" and err)):
                if state and read_mode != "protocol":
                    cw_pages = max(4, ((max(10, int(settings["recent_works"] or 10)) + 4) // 5) + 1)
                    items, author, err = await fetch_channels_works(
                        self.browser, identity, set(),
                        max_scrolls=4,
                        block_media=cfg.block_media_resources,
                        max_pages=min(40, cw_pages))
                elif proto_client is None:
                    raise RuntimeError(
                        "视频号创作者评论监控需要连接本机已登录微信，请先在「设置 → 视频号微信通道」开启一键本地代理并在微信内打开一次视频号页面"
                    )
                elif err:
                    raise RuntimeError(err)

            cutoff = int(time.time()) - settings["recent_days"] * 86400
            works = []
            for feed in items:
                aw = parse_channels_feed(feed)
                if aw and (not aw.create_time or aw.create_time >= cutoff):
                    works.append((aw.aweme_id, aw.object_nonce_id, aw.desc))
                    if len(works) >= settings["recent_works"]:
                        break

            from app.pacing import PagePacer
            total = 0
            pacer = PagePacer(0.75)
            for oid, nid, desc in works:
                await pacer.step()
                n, _ = await self._cw_channels_video(
                    watch_id, identity, state, oid, nid, name, first_scan,
                    work_desc=desc, proto_client=proto_client)
                total += n
            author_dict = parse_channels_self_user(author) if author else None
            return total, (
                {
                    "nickname": author_dict["nickname"],
                    "avatar_thumb": {"url_list": [author_dict["avatar"]]},
                }
                if author_dict and (author_dict.get("nickname") or author_dict.get("avatar"))
                else None
            )
        finally:
            if proto_client is not None:
                await proto_client.close()

    async def _cw_tiktok_video(self, watch_id, identity, state, aweme_id,
                               author_unique_id, name, first_scan, proxy,
                               work_desc=""):
        if not author_unique_id:
            raise RuntimeError("TikTok 评论监控缺少作品作者 @username")
        settings = self._comment_watch_settings(watch_id)
        with get_session() as s:
            known = set(s.exec(select(CommentRecord.comment_id).where(
                CommentRecord.watch_id == watch_id,
                CommentRecord.aweme_id == aweme_id)).all())
        is_adspower_tk = (
            identity is not None
            and not proxy
            and (
                str(getattr(identity, "browser_backend", "") or "").strip().lower() == "adspower"
                or (
                    callable(getattr(self.browser, "effective_browser_backend", None))
                    and self.browser.effective_browser_backend(identity) == "adspower"
                )
            )
        )
        mode = (
            "browser"
            if is_adspower_tk
            else str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native")
        )
        raw: list = []
        native_error = ""
        target_url = tiktok_video_url(aweme_id, author_unique_id)
        if mode in {"auto", "native"}:
            client = TikTokNativeClient(
                storage_state=state, user_agent=self._direct_request_ua(identity), proxy=proxy,
                locale=identity.locale, timezone=identity.timezone_id,
                viewport=(identity.viewport_w, identity.viewport_h), region="US",
                device_seed=identity.fp_seed or str(identity.account_id or "creatorhub"),
                timeout=max(10, int(self.cfg.engine.request_timeout_seconds)))
            async with client.session_scope():
                native = await client.comments(
                    aweme_id, count=300, include_replies=True,
                    author_unique_id=author_unique_id, target_url=target_url)
            if native.compatible:
                raw = native.items
                native_error = native.error or ""
            elif mode == "native":
                raise RuntimeError(native.error or "TikTok 离线评论接口不可用")
            else:
                native_error = native.error or native.category
        if mode == "browser" or (mode == "auto" and not raw and native_error):
            raw, browser_error = await fetch_tiktok_comments(
                self.browser, identity, aweme_id, known, max_comments=300,
                max_scrolls=settings["max_scrolls"], include_replies=True,
                block_media=self.cfg.engine.block_media_resources,
                author_unique_id=author_unique_id, target_url=target_url)
            if browser_error and not raw:
                raise RuntimeError(browser_error)
        fresh = [c for c in (parse_tiktok_comment(item) for item in raw)
                 if c and c["comment_id"] not in known]
        count = await self._ingest(
            watch_id, aweme_id, fresh, name, work_desc or name, first_scan,
            platform="tiktok", author_unique_id=author_unique_id, source_url=target_url)
        return count, None

    async def _cw_tiktok_user(self, watch_id, identity, state, unique_id,
                              name, first_scan, proxy):
        settings = self._comment_watch_settings(watch_id)
        is_adspower_tk = (
            identity is not None
            and not proxy
            and (
                str(getattr(identity, "browser_backend", "") or "").strip().lower() == "adspower"
                or (
                    callable(getattr(self.browser, "effective_browser_backend", None))
                    and self.browser.effective_browser_backend(identity) == "adspower"
                )
            )
        )
        mode = (
            "browser"
            if is_adspower_tk
            else str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native").lower()
        )
        items: list = []
        error = ""
        use_browser = mode == "browser"
        if mode in {"auto", "native"}:
            client = TikTokNativeClient(
                storage_state=state, user_agent=self._direct_request_ua(identity), proxy=proxy,
                locale=identity.locale, timezone=identity.timezone_id,
                viewport=(identity.viewport_w, identity.viewport_h), region="US",
                device_seed=identity.fp_seed or str(identity.account_id or "creatorhub"),
                timeout=max(10, int(self.cfg.engine.request_timeout_seconds)))
            async with client.session_scope():
                native = await client.profile_works(
                    unique_id, max_results=100, max_pages=4)
            if native.items or native.category == "empty_valid":
                items = native.items
            elif mode == "native" or native.category in {"auth_failure", "verification_required"}:
                error = native.error or "TikTok 离线主页接口不可用"
            else:
                use_browser = True
        if use_browser:
            items, error = await fetch_tiktok_profile_works(
                self.browser, identity, unique_id, max_results=100, max_scrolls=4,
                block_media=self.cfg.engine.block_media_resources)
        if error and not items:
            raise RuntimeError(error)
        works = []
        cutoff = int(time.time()) - settings["recent_days"] * 86400
        for raw in items:
            aw = parse_tiktok_aweme(raw)
            if aw and (not aw.create_time or aw.create_time >= cutoff):
                works.append(aw)
        works.sort(key=lambda aw: (aw.create_time, aw.aweme_id), reverse=True)
        from app.pacing import PagePacer
        works = works[:settings["recent_works"]]
        total = 0
        pacer = PagePacer(1.0)
        for aw in works:
            await pacer.step()
            count, _ = await self._cw_tiktok_video(
                watch_id, identity, state, aw.aweme_id,
                aw.author_unique_id or unique_id, name, first_scan, proxy, aw.desc)
            total += count
        first = works[0] if works else None
        author = ({"nickname": first.author_name,
                   "avatar_thumb": {"url_list": [first.avatar]}}
                  if first else None)
        return total, author

    async def _cw_creator(self, watch_id, identity, has_creator, name, first_scan):
        if not has_creator:
            log.warning("评论监控 %s 选创作中心,但账号无创作者登录态", watch_id)
            return 0, None
        cfg = self.cfg.engine
        settings = self._comment_watch_settings(watch_id)
        with get_session() as s:
            known = set(s.exec(select(CommentRecord.comment_id)
                               .where(CommentRecord.watch_id == watch_id)).all())
            times = s.exec(select(CommentRecord.create_time)
                           .where(CommentRecord.watch_id == watch_id)).all()
            prev_max = max([t for t in times if t] or [0])
        raw, err = await fetch_creator_comments(self.browser, identity, known,
                                                page_url=cfg.creator_comment_url,
                                                max_scrolls=settings["max_scrolls"],
                                                block_media=cfg.block_media_resources)
        if err:
            log.info("评论监控(创作中心): %s", err)
        fresh = [c for c in (parse_creator_comment(rc) for rc in raw) if c]
        if not fresh:
            return 0, None
        with get_session() as s:
            for c in fresh:
                s.add(CommentRecord(watch_id=watch_id, **c))   # c 自带 aweme_id
            s.commit()
        newer = [c for c in fresh if c["create_time"] > prev_max]
        if not first_scan and newer:
            await self._notify_comments(
                name,
                "(创作中心)",
                newer,
                platform="douyin",
                watch_id=watch_id,
            )
        return len(fresh), None
