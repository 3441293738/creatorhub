"""账号健康巡检、代理区域校验、风险恢复探测与作品状态巡检。"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import partial
import asyncio
import json
import time

from sqlmodel import select

from app.browser import fetch_account_works, fetch_bili_self_profile, fetch_channels_self_profile, fetch_douyin_account_works_api, fetch_facebook_self_profile, fetch_ig_self_profile, fetch_ks_creator_profile, fetch_ks_self_profile, fetch_rednote_self_profile, fetch_self_profile, fetch_twitter_self_profile, fetch_xhs_self_profile, fetch_youtube_self_profile
from app.browser.tiktok_fetcher import fetch_tiktok_self_profile
from app.db import get_session
from app.engine.cadence import periodic_deadline
from app.engine.monitor_helpers import _AccountCheckBusy, _TZ_COUNTRY, _loads, log
from app.models import AccountActionTask, AccountRiskState, AccountStatSnapshot, AccountWork, CommentTask, DouyinAccount, FollowEdge, KeywordCollectionJob, PublishTask, RiskEvent
from app.netfp import probe_ip_region
from app.notifier import broadcast_notification
from app.progress_hub import progress_hub
from app.services.task_rules import has_collection_session, has_publish_session
from app.platforms.bilibili import BilibiliClient
from app.platforms.channels import parse_self_user as parse_channels_self_user
from app.platforms.douyin import (
    DouyinClient,
    cookie_from_state as dy_cookie_from_state,
    parse_self_user,
)
from app.platforms.facebook import FacebookClient, build_facebook_storage_state
from app.platforms.youtube import YouTubeClient
from app.platforms.instagram import InstagramClient
from app.platforms.kuaishou import parse_self_user as parse_ks_self_user
from app.platforms.rednote import (
    RednoteApiError,
    parse_rednote_self_user,
    rednote_creator_check_with_state,
)
from app.platforms.tiktok import TikTokNativeClient, extract_tiktok_author_stats
from app.platforms.twitter import TwitterClient
from app.platforms.xhs import (
    XhsApiError,
    creator_check_with_state,
    parse_self_user as parse_xhs_self_user,
)
from app.risk import OperationKind, RiskCategory, classify_platform_error, network_key
from app.services import thumb_cache
from app.services.login_sessions import has_active_open_browser
from app.services.session_keepalive import (
    _cookies_meaningfully_changed,
    _parse_state_dict,
    has_required_auth_cookies,
    inspect_session_expiry,
    merge_browser_state,
    persist_refreshed_session,
)
from app.transport_matrix import douyin_client_environment, resolve_transport

_PLATFORM_LABELS = {
    "douyin": "抖音",
    "xhs": "小红书",
    "rednote": "海外小红书",
    "kuaishou": "快手",
    "shipinhao": "微信视频号",
    "tiktok": "TikTok",
    "bilibili": "哔哩哔哩",
    "instagram": "Instagram",
    "twitter": "X (Twitter)",
    "facebook": "Facebook",
    "youtube": "YouTube",
}


class HealthProbeMixin:
    def _stamp_active(self, account_id) -> None:
        """记录账号「刚被成功摸活」的时刻。任何一次成功的网络/浏览器动作都算活跃,
        闲置保活据此跳过近期已活跃的账号,避免重复请求、减少风控暴露面。"""
        if not account_id:
            return
        with get_session() as s:
            a = s.get(DouyinAccount, account_id)
            if a:
                a.last_active_at = datetime.utcnow()
                s.add(a); s.commit()

    def _keepalive_due(self, last_active_at, *, account_id=None) -> bool:
        """历史闲置判定（登录态体检不再使用此条件）。
        在 idle_keepalive_hours 之后稳定地增加错峰等待。
        idle_keepalive_hours<=0 时退回旧行为(每轮都摸)。"""
        hours = self.cfg.engine.idle_keepalive_hours
        if hours <= 0 or last_active_at is None:
            return True
        return self._due(last_active_at, hours * 3600, key=f"keepalive:{account_id}")

    async def _verify_proxy_region(self, account_id, proxy: str, timezone_id: str) -> None:
        """探测代理出口国家,与账号时区期望不一致时告警(best-effort,只记日志)。
        同一账号+代理只探测一次(缓存),失败静默 —— IP 在境外却时区东八区是强关联信号。"""
        if not self.cfg.engine.verify_proxy_region or not proxy:
            return
        if self._geo_checked.get(account_id) == proxy:
            return
        self._geo_checked[account_id] = proxy
        expected = _TZ_COUNTRY.get(timezone_id or "")
        if not expected:
            return
        geo = await probe_ip_region(proxy)
        if not geo:
            return
        # 把代理出口的真实经纬度写回账号 —— geolocation 伪造坐标据此对齐真实出口地,
        # 避免 navigator.geolocation(城市池兜底)与代理 IP 归属地对不上。
        lat, lon = geo.get("lat") or 0.0, geo.get("lon") or 0.0
        if lat and lon:
            try:
                with get_session() as s:
                    acc = s.get(DouyinAccount, account_id)
                    if acc and (round(acc.geo_lat, 3) != round(lat, 3)
                                or round(acc.geo_lon, 3) != round(lon, 3)):
                        acc.geo_lat, acc.geo_lon = lat, lon
                        s.add(acc)
                        s.commit()
            except Exception:
                pass
        if not geo.get("country"):
            return
        if geo["country"] != expected:
            log.warning("账号 %s 代理出口国家 %s 与时区 %s(期望 %s)不一致,IP=%s"
                        " —— 关联/风控风险,建议换地区一致的长效代理或改账号时区",
                        account_id, geo["country"], timezone_id, expected, geo.get("ip"))

    # ── 账号登录态体检 + 风险恢复探测 ──
    def _account_probe_tuple(self, account):
        return (account.id, account.platform, account.storage_state,
                account.creator_storage_state, account.proxy or "",
                self.browser.identity_for(account), account.login_revision)

    def _wake_deferred_tasks(self, account_id: int) -> int:
        """Wake rows that were explicitly deferred by a now-cleared risk gate."""
        woken = 0
        woken_publish_ids: list[int] = []
        woken_collection_ids: list[int] = []
        with get_session() as session:
            account = session.get(DouyinAccount, account_id)
            if not account or account.status != "active":
                return 0
            for model in (PublishTask, CommentTask, AccountActionTask):
                if model is PublishTask and not has_publish_session(account):
                    continue
                rows = session.exec(select(model).where(
                    model.account_id == account_id,
                    model.status == "pending",
                    model.blocked_reason != "",
                )).all()
                for row in rows:
                    row.error = ""
                    self._clear_row_block(row)
                    session.add(row)
                    woken += 1
                    if model is PublishTask and row.id is not None:
                        woken_publish_ids.append(row.id)
            jobs = session.exec(select(KeywordCollectionJob).where(
                KeywordCollectionJob.account_id == account_id,
                KeywordCollectionJob.status == "pending",
                KeywordCollectionJob.blocked_reason != "",
            )).all()
            for job in jobs:
                if account.platform == "xhs" and not has_collection_session(account):
                    continue
                job.current_step = "账号已恢复，等待继续"
                job.error_count = 0
                job.error = ""
                self._clear_row_block(job)
                session.add(job)
                woken += 1
                if job.id is not None:
                    woken_collection_ids.append(job.id)
            if woken:
                session.commit()
        for tid in woken_publish_ids:
            progress_hub.remove(f"publish:{tid}")
        for jid in woken_collection_ids:
            progress_hub.remove(f"collection:{jid}")
        if woken and self._running and not self._collection_tasks:
            try:
                asyncio.create_task(self._process_collection_jobs())
            except RuntimeError:
                pass
        return woken

    async def _sync_browser_session_state(
        self,
        aid: int,
        platform: str,
        identity,
        expected_state: str,
        expected_creator_state: str = "",
        *,
        expected_revision: int,
        scope: str = "read",
        sync_cookie_str: bool = False,
        note: str = "已同步浏览器最新登录态",
    ) -> bool:
        """在确认浏览器探活有效后，将常驻上下文最新 Cookie/localStorage 安全合并回 DB。"""
        if not getattr(self.cfg.engine, "keepalive_cookie_sync_enabled", True):
            return False
        capture = getattr(self.browser, "capture_live_storage_state", None)
        if not callable(capture):
            return False
        try:
            live_state = await capture(identity)
        except Exception:
            return False
        if not live_state:
            return False
        base = expected_creator_state if scope == "creator" else expected_state
        merged, changed = merge_browser_state(base, live_state, platform=platform, scope=scope)
        if not merged or not changed:
            return False
        saved = persist_refreshed_session(
            aid,
            platform,
            merged,
            expected_revision=expected_revision,
            expected_state=expected_state,
            expected_creator_state=expected_creator_state,
            scope=scope,
            sync_cookie_str=sync_cookie_str,
            keepalive_note=note,
        )
        if saved:
            log.info("账号 %s(%s) %s", aid, platform, note)
        return saved

    def _sync_api_session_state(
        self,
        aid: int,
        platform: str,
        new_state: dict | None,
        changed: bool,
        *,
        expected_revision: int,
        expected_state: str = "",
        expected_creator_state: str = "",
        scope: str = "read",
        sync_cookie_str: bool = False,
        note: str = "已同步平台最新 Cookie",
    ) -> bool:
        """在确认 API 探活/续期成功后，将最新 Cookie 安全落库。"""
        if not getattr(self.cfg.engine, "keepalive_cookie_sync_enabled", True):
            return False
        if not new_state or not changed:
            return False
        saved = persist_refreshed_session(
            aid,
            platform,
            new_state,
            expected_revision=expected_revision,
            expected_state=expected_state,
            expected_creator_state=expected_creator_state,
            scope=scope,
            sync_cookie_str=sync_cookie_str,
            keepalive_note=note,
        )
        if saved:
            log.info("账号 %s(%s) %s", aid, platform, note)
        return saved

    async def _notify_account_invalid(
        self,
        aid: int,
        platform: str,
        nickname: str,
        err: object,
    ) -> None:
        """账号从有效变为失效时，向已启用的通知渠道推送掉线提醒。"""
        if not getattr(self.cfg.engine, "keepalive_notify_on_invalid", True):
            return
        try:
            label = _PLATFORM_LABELS.get(platform, platform)
            name = nickname or f"账号{aid}"
            title = f"⚠️ 账号登录态已失效（{label}）"
            body = (
                f"{label}账号「{name}」(#{aid}) 检测到登录态已失效，"
                f"相关自动任务已暂停，请尽快在账号管理中重新登录。"
            )
            await broadcast_notification("account_invalid", title, body, level="error")
        except Exception:
            pass

    async def _probe_account_health(
        self,
        probe,
        *,
        allow_invalid_probe: bool = False,
        interactive_read: bool = False,
        lightweight: bool = False,
    ) -> dict:
        aid, platform, state, creator_state, proxy, identity, revision = probe
        stale = {"ok": False, "deferred": True, "reason": "登录信息已更新", "signal": "session_changed"}
        sync_browser = partial(self._sync_browser_session_state, expected_revision=revision)
        sync_api = partial(self._sync_api_session_state, expected_revision=revision)

        def still_current():
            with get_session() as session:
                return session.exec(select(DouyinAccount.login_revision).where(
                    DouyinAccount.id == aid)).first() == revision
        # A user-held window owns this lock for its whole lifetime. Never let
        # one busy account stall the scheduler and every other account's check.
        if await has_active_open_browser(aid) or self.browser.lock_for(f"acc:{aid}").locked():
            return {"ok": False, "deferred": True, "reason": "account_busy", "signal": "account_busy"}
        decision = self.risk.preflight(
            aid,
            OperationKind.READ_LIGHT,
            allow_invalid_probe=allow_invalid_probe,
            interactive_read=interactive_read,
        )
        if not decision.allowed:
            return {"ok": False, "deferred": True, "reason": decision.reason,
                    "signal": decision.signal,
                    "next_allowed_at": decision.next_allowed_at}
        with get_session() as session:
            before_acc = session.get(DouyinAccount, aid)
            if (not before_acc or before_acc.login_revision != revision
                    or before_acc.storage_state != state or before_acc.creator_storage_state != creator_state):
                return stale
            was_active_before = bool(before_acc and before_acc.status == "active")
            before = session.get(AccountRiskState, aid)
            was_recovering = bool(before and before.risk_level > 0)
            if was_recovering:
                before.last_operation_at = datetime.utcnow()
                before.updated_at = before.last_operation_at
                session.add(before)
                session.commit()
        u, err = {}, ""
        cookie_refreshed = False
        keepalive_notes: list[str] = []
        web_ok: bool | None = None
        creator_ok: bool | None = None
        try:
            async with self._operation_guard(aid, OperationKind.READ_LIGHT, skip_busy=True):
                if not still_current():
                    return stale
                decision = self.risk.preflight(
                    aid,
                    OperationKind.READ_LIGHT,
                    allow_invalid_probe=allow_invalid_probe,
                    interactive_read=interactive_read,
                )
                if not decision.allowed:
                    return {"ok": False, "deferred": True,
                            "reason": decision.reason,
                            "signal": decision.signal,
                            "next_allowed_at": decision.next_allowed_at}
                await self._verify_proxy_region(aid, proxy, identity.timezone_id)
                is_adspower = (
                    (
                        callable(getattr(self.browser, "effective_browser_backend", None))
                        and self.browser.effective_browser_backend(identity) == "adspower"
                    )
                    or str(getattr(identity, "browser_backend", "") or "").strip().lower() == "adspower"
                )
                adspower_force_browser = bool(is_adspower and not proxy and self.browser is not None)

                xhs_wants_browser = (
                    platform == "xhs"
                    and (
                        self.cfg.engine.xhs_read_mode == "browser"
                        or self._xhs_browser_reads_enabled(identity)
                        or (
                            bool(getattr(self.cfg.engine, "xhs_publish_role_force_browser", True))
                            and str(getattr(identity, "account_role", "") or "").strip().lower() == "publish"
                        )
                    )
                )
                if xhs_wants_browser:
                    if not self._xhs_browser_reads_enabled(identity):
                        return {"ok": False, "indeterminate": True,
                                "error": "浏览器读取能力未就绪，已跳过账号探测"}
                    is_adspower = (
                        callable(getattr(self.browser, "effective_browser_backend", None))
                        and self.browser.effective_browser_backend(identity) == "adspower"
                    )
                    try:
                        cookies = json.loads(state or "{}").get("cookies", [])
                        has_web_session = any(
                            cookie.get("name") == "web_session" and cookie.get("value")
                            for cookie in cookies if isinstance(cookie, dict))
                    except (ValueError, TypeError, AttributeError):
                        has_web_session = False
                    if creator_state and not has_web_session and not is_adspower:
                        from app.browser import fetch_xhs_creator_profile
                        u, err = await fetch_xhs_creator_profile(self.browser, identity)
                        creator_ok = True if u else False if err == "logged_out" else None
                        if u:
                            if await sync_browser(
                                aid, "xhs", identity, state,
                                expected_creator_state=creator_state,
                                scope="creator", note="小红书创作者浏览器登录态已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("小红书创作者浏览器登录态已同步")
                    else:
                        u, err = await fetch_xhs_self_profile(self.browser, identity)
                        web_ok = True if u else False if err == "logged_out" else None
                        if web_ok is False and creator_state:
                            from app.browser import fetch_xhs_creator_profile
                            u, err = await fetch_xhs_creator_profile(self.browser, identity)
                            creator_ok = True if u else False if err == "logged_out" else None
                            if u:
                                keepalive_notes.append("创作者有效，主站登录态已失效")
                                if await sync_browser(
                                    aid, "xhs", identity, state,
                                    expected_creator_state=creator_state,
                                    scope="creator", note="小红书创作者态已同步",
                                ):
                                    cookie_refreshed = True
                                    keepalive_notes.append("小红书创作者态已同步")
                        elif u:
                            if await sync_browser(
                                aid, "xhs", identity, state,
                                expected_creator_state=creator_state,
                                scope="read", note="小红书浏览器登录态已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("小红书浏览器登录态已同步")

                elif platform == "douyin":
                    # Login health follows the account-profile transport, not
                    # the public content-read mode. Public profiles prove only
                    # that an account exists, never that its Cookie is valid.
                    mode = (
                        "browser"
                        if adspower_force_browser
                        else resolve_transport(self.cfg, "douyin", "account_profile")["effective_mode"]
                    )
                    dy_base_state = state or creator_state
                    cookie = dy_cookie_from_state(dy_base_state)
                    used_browser = False
                    if mode in {"api", "hybrid"} and cookie:
                        client = DouyinClient(
                            cookie, self._direct_request_ua(identity),
                            timeout=self.cfg.engine.request_timeout_seconds,
                            proxy=proxy,
                            storage_state=dy_base_state,
                            **douyin_client_environment(identity))
                        try:
                            async with client.session_scope():
                                profile = await client.fetch_self_profile()
                            if profile:
                                u, err = profile, ""
                                exported = client.export_storage_state()
                                changed = _cookies_meaningfully_changed(
                                    _parse_state_dict(dy_base_state)["cookies"],
                                    exported.get("cookies") or [],
                                )
                                if sync_api(
                                    aid, "douyin", exported, changed,
                                    expected_state=state,
                                    scope="read",
                                    note="抖音 API 响应 Cookie/msToken 已续期同步",
                                ):
                                    cookie_refreshed = True
                                    keepalive_notes.append("抖音 API Cookie 已同步")
                            else:
                                u, err = {}, client.last_error or "empty_response"
                        except Exception as exc:
                            u, err = {}, exc
                    elif mode == "api":
                        u, err = {}, "logged_out:缺少抖音登录 Cookie"
                    elif mode == "hybrid":
                        u, err = {}, "no_cookie"
                    err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                    if mode == "browser" or (not u and mode == "hybrid" and not hard_block):
                        u, err = await fetch_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "douyin", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            note="抖音浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("抖音浏览器登录态已同步")

                elif platform == "xhs":
                    xhs_ua = self._direct_request_ua(identity)
                    creator_err: object = ""
                    web_data: dict = {}
                    web_err: object = ""
                    try:
                        cookies = json.loads(state or "{}").get("cookies", [])
                        has_web_session = any(
                            cookie.get("name") == "web_session" and cookie.get("value")
                            for cookie in cookies if isinstance(cookie, dict)
                        )
                    except (ValueError, TypeError, AttributeError):
                        has_web_session = False

                    creator_risk_hit = False
                    if creator_state:
                        chk, cerr, c_state, c_changed = await creator_check_with_state(
                            creator_state, proxy=proxy, preserve_error=True, user_agent=xhs_ua
                        )
                        creator_ok = chk
                        creator_err = cerr or ""
                        if chk is True and sync_api(
                            aid, "xhs", c_state, c_changed,
                            expected_creator_state=creator_state,
                            scope="creator",
                            note="小红书创作者 Cookie 已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("创作者 Cookie 已同步")
                        elif chk is None and creator_err:
                            c_cat, _ = classify_platform_error(creator_err)
                            if c_cat == RiskCategory.RISK:
                                creator_risk_hit = True

                    if (has_web_session or not creator_state) and not creator_risk_hit:
                        client = self._xhs_client(identity, state, proxy)
                        if client is None:
                            web_ok = False
                            web_err = "logged_out"
                        else:
                            try:
                                async with client.session_scope():
                                    data = await client.self_info()
                                if data and not data.get("guest"):
                                    web_ok = True
                                    web_data = data
                                    w_state, w_changed = client.export_refreshed_state(state)
                                    if sync_api(
                                        aid, "xhs", w_state, w_changed,
                                        expected_state=state,
                                        scope="read",
                                        note="小红书主站 Cookie 已同步",
                                    ):
                                        cookie_refreshed = True
                                        keepalive_notes.append("主站 Cookie 已同步")
                                else:
                                    web_ok = False
                                    web_err = "logged_out"
                            except XhsApiError as exc:
                                if exc.category == "auth":
                                    web_ok = False
                                    web_err = "logged_out"
                                else:
                                    web_ok = None
                                    web_err = exc

                    checked_results = [
                        res for probed, res in (
                            (bool(creator_state), creator_ok),
                            (bool((has_web_session or not creator_state) and not creator_risk_hit), web_ok),
                        )
                        if probed
                    ]
                    if creator_risk_hit:
                        self.risk.record_failure(aid, OperationKind.READ_LIGHT, creator_err)
                        return {"ok": False, "error": str(creator_err)}
                    if web_ok is True:
                        u, err = web_data, ""
                        if creator_ok is False:
                            keepalive_notes.append("主站有效，创作者登录态已失效")
                    elif creator_ok is True:
                        u, err = {"ok": 1}, ""
                        if web_ok is False:
                            keepalive_notes.append("创作者有效，主站登录态已失效")
                    elif any(res is None for res in checked_results):
                        if isinstance(web_err, XhsApiError):
                            self.risk.record_failure(aid, OperationKind.READ_LIGHT, web_err)
                            return {"ok": False, "error": str(web_err)}
                        if creator_err:
                            c_cat, _ = classify_platform_error(creator_err)
                            if c_cat in {RiskCategory.RISK, RiskCategory.NETWORK}:
                                self.risk.record_failure(aid, OperationKind.READ_LIGHT, creator_err)
                                return {"ok": False, "error": str(creator_err)}
                        return {"ok": False, "indeterminate": True}
                    else:
                        u, err = {}, "logged_out"

                elif platform == "kuaishou":
                    ks_has_read_state = bool(state) and has_required_auth_cookies(
                        "kuaishou", state, scope="read"
                    )
                    ks_has_creator_state = bool(creator_state) and has_required_auth_cookies(
                        "kuaishou", creator_state, scope="creator"
                    )
                    if not ks_has_read_state and ks_has_creator_state:
                        u, err = await fetch_ks_creator_profile(self.browser, identity)
                        if u:
                            if await sync_browser(
                                aid, "kuaishou", identity, state,
                                expected_creator_state=creator_state,
                                scope="creator",
                                note="快手创作者浏览器登录态已保活同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("快手创作者登录态已同步（仅发布可用）")
                            else:
                                keepalive_notes.append("快手创作者登录态有效（仅发布可用；主站读取需主站扫码）")
                    else:
                        u, err = await fetch_ks_self_profile(self.browser, identity)
                        if u:
                            if await sync_browser(
                                aid, "kuaishou", identity, state,
                                expected_creator_state=creator_state,
                                scope="read",
                                note="快手浏览器登录态已保活同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("快手登录态已同步")
                        elif err == "logged_out" and creator_state:
                            cu, cerr = await fetch_ks_creator_profile(self.browser, identity)
                            if cu:
                                u, err = cu, ""
                                if await sync_browser(
                                    aid, "kuaishou", identity, state,
                                    expected_creator_state=creator_state,
                                    scope="creator",
                                    note="快手创作者浏览器登录态已保活同步",
                                ):
                                    cookie_refreshed = True
                                    keepalive_notes.append("快手创作者登录态已同步（主站已过期）")
                                else:
                                    keepalive_notes.append("快手创作者登录态有效（主站已过期；仅发布可用）")
                            elif cerr:
                                err = cerr

                elif platform == "shipinhao":
                    u, err = await fetch_channels_self_profile(self.browser, identity)
                    if u:
                        if await sync_browser(
                            aid, "shipinhao", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            note="视频号助手会话已保活同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("视频号会话 Cookie 已同步")

                elif platform == "tiktok":
                    # TikTok must be checked against its own authenticated home
                    # hydration. Falling through to Douyin's /user/self probe
                    # falsely marks a valid TikTok profile as logged out.
                    tk_mode = (
                        "browser"
                        if adspower_force_browser
                        else str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    native_category = ""
                    if tk_mode in {"native", "auto"} and state:
                        tk_region = "US"
                        with get_session() as _s:
                            _tk_acc = _s.get(DouyinAccount, aid)
                            if _tk_acc is not None:
                                tk_region = getattr(_tk_acc, "exit_country", "") or getattr(_tk_acc, "fp_country", "") or "US"
                        tcli = TikTokNativeClient(
                            storage_state=state,
                            user_agent=self._direct_request_ua(identity),
                            proxy=proxy,
                            locale=identity.locale or "en-US",
                            timezone=identity.timezone_id or "America/New_York",
                            viewport=(identity.viewport_w or 1280, identity.viewport_h or 800),
                            region=tk_region,
                            device_seed=identity.fp_seed or str(aid),
                            timeout=max(10, int(self.cfg.engine.request_timeout_seconds)),
                        )
                        async with tcli.session_scope():
                            tk_prof, tk_res = await tcli.self_profile()
                        native_category = tk_res.category
                        if tk_prof:
                            u, err = tk_prof, ""
                            tk_new, tk_changed = tcli.export_refreshed_state(state)
                            if sync_api(
                                aid, "tiktok", tk_new, tk_changed,
                                expected_state=state, scope="read",
                                note="TikTok 直连 Cookie/msToken 已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("TikTok Cookie 已同步")
                        else:
                            err = tk_res.error or ""
                    hard_stop = native_category in {"auth_failure", "verification_required", "region_blocked"}
                    tk_browser_state: dict = {}
                    if not u and not hard_stop:
                        u, browser_err = await fetch_tiktok_self_profile(
                            self.browser,
                            identity,
                            block_media=bool(getattr(self.cfg.engine, "block_media_resources", False)),
                            captured_state=tk_browser_state,
                        )
                        if u:
                            err = ""
                        elif browser_err:
                            err = browser_err
                        used_browser = True
                    if u and used_browser:
                        synced_browser = False
                        if tk_browser_state and getattr(self.cfg.engine, "keepalive_cookie_sync_enabled", True):
                            merged_tk, changed_tk = merge_browser_state(
                                state, tk_browser_state, platform="tiktok", scope="read"
                            )
                            if merged_tk and changed_tk:
                                synced_browser = persist_refreshed_session(
                                    aid, "tiktok", merged_tk,
                                    expected_revision=revision,
                                    expected_state=state,
                                    expected_creator_state=creator_state,
                                    scope="read",
                                    keepalive_note="TikTok 浏览器登录态已同步至直连快照",
                                )
                        if not synced_browser:
                            synced_browser = await sync_browser(
                                aid, "tiktok", identity, state,
                                expected_creator_state=creator_state,
                                scope="read",
                                note="TikTok 浏览器登录态已同步至直连快照",
                            )
                        if synced_browser:
                            cookie_refreshed = True
                            keepalive_notes.append("TikTok Cookie 已同步")

                elif platform == "bilibili":
                    bmode = (
                        "browser"
                        if adspower_force_browser
                        else str(getattr(self.cfg.engine, "bilibili_read_mode", "hybrid") or "hybrid").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    if bmode in {"api", "hybrid"} and state:
                        bcli = BilibiliClient(
                            state,
                            self._direct_request_ua(identity),
                            proxy=proxy,
                            timeout=self.cfg.engine.request_timeout_seconds,
                            account_seed=getattr(identity, "fp_seed", "") or str(aid),
                        )
                        async with bcli.session_scope():
                            u, err = await bcli.fetch_self_profile(include_stats=not lightweight)
                            if u:
                                if getattr(self.cfg.engine, "bilibili_auto_cookie_refresh", True):
                                    ref = await bcli.maybe_refresh_cookies(state)
                                    if ref.get("refreshed") and ref.get("state"):
                                        if sync_api(
                                            aid, "bilibili", ref["state"], True,
                                            expected_state=state,
                                            scope="read",
                                            note="B站官方 RSA-OAEP Cookie 续期成功",
                                        ):
                                            cookie_refreshed = True
                                            keepalive_notes.append("B站官方 Cookie 续期成功")
                                    elif ref.get("missing_refresh_token"):
                                        bili_browser_at = getattr(self, "_bili_browser_refresh_at", None)
                                        if bili_browser_at is None:
                                            bili_browser_at = {}
                                            self._bili_browser_refresh_at = bili_browser_at
                                        last_bili_browser = float(bili_browser_at.get(aid, 0.0) or 0.0)
                                        can_browser_refresh = (
                                            interactive_read
                                            or not last_bili_browser
                                            or (time.monotonic() - last_bili_browser) >= 43200.0
                                        )
                                        if bmode == "hybrid" and can_browser_refresh:
                                            bili_browser_at[aid] = time.monotonic()
                                            bu, _berr = await fetch_bili_self_profile(self.browser, identity)
                                            if bu:
                                                u = bu
                                                used_browser = True
                                                keepalive_notes.append("B站已通过浏览器触发续期并补采令牌")
                                            else:
                                                keepalive_notes.append("B站建议续期，缺少 ac_time_value")
                                        else:
                                            keepalive_notes.append("B站建议续期，缺少 ac_time_value")
                                    elif ref.get("changed") and ref.get("state"):
                                        if sync_api(
                                            aid, "bilibili", ref["state"], True,
                                            expected_state=state,
                                            scope="read",
                                            note="B站 API 响应 Cookie 已同步",
                                        ):
                                            cookie_refreshed = True
                                            keepalive_notes.append("B站响应 Cookie 已同步")
                                else:
                                    b_state, b_changed = bcli.export_refreshed_state(state)
                                    if sync_api(
                                        aid, "bilibili", b_state, b_changed,
                                        expected_state=state,
                                        scope="read",
                                        note="B站 API 响应 Cookie 已同步",
                                    ):
                                        cookie_refreshed = True
                                        keepalive_notes.append("B站响应 Cookie 已同步")
                    elif bmode == "api" and not state:
                        u, err = {}, "logged_out:缺少 B 站登录态"
                    err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                    if bmode == "browser" or (not u and bmode == "hybrid" and not hard_block):
                        u, err = await fetch_bili_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "bilibili", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            note="B站浏览器登录态与续期令牌已同步",
                        ):
                            cookie_refreshed = True
                            if not keepalive_notes:
                                keepalive_notes.append("B站浏览器登录态已同步")

                elif platform == "rednote":
                    rmode = (
                        "browser"
                        if adspower_force_browser
                        else self._rednote_read_mode(identity)
                    )
                    u, err = {}, ""
                    rn_state = state or creator_state
                    used_browser = False
                    if rmode in {"api", "hybrid"} and rn_state:
                        rcli = self._rednote_client(identity, rn_state, proxy)
                        if rcli is not None:
                            try:
                                async with rcli.session_scope():
                                    data = await rcli.self_info()
                                if data and not data.get("guest"):
                                    u, err = data, ""
                                    rn_scope = "read" if state else "creator"
                                    rn_new, rn_changed = rcli.export_refreshed_state(
                                        rn_state, scope=rn_scope
                                    )
                                    if sync_api(
                                        aid, "rednote", rn_new, rn_changed,
                                        expected_state=(state if rn_scope == "read" else ""),
                                        expected_creator_state=(creator_state if rn_scope == "creator" else ""),
                                        scope=rn_scope,
                                        note="Rednote API 响应 Cookie 已同步",
                                    ):
                                        cookie_refreshed = True
                                        keepalive_notes.append("Rednote Cookie 已同步")
                                    # 若同时存在独立的创作者登录态，顺带保活
                                    if state and creator_state and creator_state != state:
                                        c_ok, c_new, c_changed = await rednote_creator_check_with_state(
                                            creator_state, proxy=proxy,
                                            user_agent=self._direct_request_ua(identity),
                                        )
                                        if c_ok and sync_api(
                                            aid, "rednote", c_new, c_changed,
                                            expected_creator_state=creator_state,
                                            scope="creator",
                                            note="Rednote 创作者 Cookie 已同步",
                                        ):
                                            cookie_refreshed = True
                                            keepalive_notes.append("Rednote 创作者 Cookie 已同步")
                                else:
                                    u, err = {}, "logged_out"
                            except RednoteApiError as exc:
                                if exc.category == "auth":
                                    u, err = {}, "logged_out"
                                elif rmode == "api":
                                    if not still_current():
                                        return stale
                                    self.risk.record_failure(
                                        aid, OperationKind.READ_LIGHT, exc)
                                    return {"ok": False, "error": str(exc)}
                                else:
                                    err = str(exc)
                        elif creator_state:
                            chk, c_new, c_changed = await rednote_creator_check_with_state(
                                creator_state, proxy=proxy,
                                user_agent=self._direct_request_ua(identity),
                            )
                            if chk:
                                u, err = {"ok": 1}, ""
                                if sync_api(
                                    aid, "rednote", c_new, c_changed,
                                    expected_creator_state=creator_state,
                                    scope="creator",
                                    note="Rednote 创作者 Cookie 已同步",
                                ):
                                    cookie_refreshed = True
                                    keepalive_notes.append("Rednote 创作者 Cookie 已同步")
                            elif chk is False and rmode == "api":
                                u, err = {}, "logged_out"
                        elif rmode == "api":
                            u, err = {}, "logged_out"
                    elif rmode == "api":
                        u, err = {}, "logged_out"
                    err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                    if rmode == "browser" or (not u and rmode == "hybrid" and not hard_block):
                        u, err = await fetch_rednote_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "rednote", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            note="Rednote 浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("Rednote 浏览器登录态已同步")

                elif platform == "instagram":
                    imode = (
                        "browser"
                        if adspower_force_browser
                        else str(getattr(self.cfg.engine, "instagram_read_mode", "hybrid") or "hybrid").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    if imode in {"api", "hybrid"} and state:
                        icli = InstagramClient(
                            state,
                            self._direct_request_ua(identity),
                            proxy=proxy,
                            timeout=self.cfg.engine.request_timeout_seconds,
                            account_seed=getattr(identity, "fp_seed", "") or getattr(identity, "profile_dir", ""),
                            timezone_id=getattr(identity, "timezone_id", "Asia/Shanghai"),
                        )
                        async with icli.session_scope():
                            u, err = await icli.fetch_self_profile()
                        if u:
                            ig_new, ig_changed = icli.export_refreshed_state(state)
                            if sync_api(
                                aid, "instagram", ig_new, ig_changed,
                                expected_state=state,
                                scope="read",
                                note="Instagram API 会话凭据/Cookie 已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("Instagram 会话已同步")
                    elif imode == "api" and not state:
                        u, err = {}, "logged_out:缺少 Instagram 登录态"
                    err_category = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_category in {RiskCategory.AUTH, RiskCategory.RISK}
                    if imode == "browser" or (not u and imode == "hybrid" and not hard_block):
                        u, err = await fetch_ig_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "instagram", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            note="Instagram 浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("Instagram 浏览器登录态已同步")

                elif platform == "twitter":
                    tmode = (
                        self._twitter_effective_read_mode(identity)
                        if callable(getattr(self, "_twitter_effective_read_mode", None))
                        else str(getattr(self.cfg.engine, "twitter_read_mode", "hybrid") or "hybrid").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    if tmode in {"api", "hybrid"} and state:
                        tcli = TwitterClient(
                            state,
                            self._direct_request_ua(identity),
                            proxy=proxy,
                            locale=getattr(identity, "locale", "") or "en-US",
                            timeout=self.cfg.engine.request_timeout_seconds,
                        )
                        async with tcli.session_scope():
                            u, err = await tcli.fetch_self_profile()
                        if u:
                            tw_new, tw_changed = tcli.export_refreshed_state(state)
                            if sync_api(
                                aid, "twitter", tw_new, tw_changed,
                                expected_state=state,
                                scope="read",
                                sync_cookie_str=True,
                                note="X (Twitter) API Cookie/ct0 已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("X Cookie/ct0 已同步")
                    elif tmode == "api" and not state:
                        u, err = {}, "logged_out:缺少 X (Twitter) 登录态"
                    err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                    if tmode == "browser" or (not u and tmode == "hybrid" and not hard_block):
                        u, err = await fetch_twitter_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "twitter", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            sync_cookie_str=True,
                            note="X (Twitter) 浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("X 浏览器登录态已同步")

                elif platform == "facebook":
                    fmode = (
                        "browser"
                        if adspower_force_browser
                        else str(getattr(self.cfg.engine, "facebook_read_mode", "hybrid") or "hybrid").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    if fmode in {"api", "hybrid"} and state:
                        fcli = FacebookClient(
                            state,
                            self._direct_request_ua(identity),
                            proxy=proxy,
                            timeout=self.cfg.engine.request_timeout_seconds,
                        )
                        async with fcli.session_scope():
                            u, err = await fcli.fetch_self_profile()
                        if u and fcli.cookie_changed and fcli.has_login_cookies:
                            fb_new = build_facebook_storage_state(fcli.cookies)
                            if sync_api(
                                aid, "facebook", fb_new, True,
                                expected_state=state,
                                scope="read",
                                sync_cookie_str=True,
                                note="Facebook Cookie 会话已同步",
                            ):
                                cookie_refreshed = True
                                keepalive_notes.append("Facebook Cookie 已同步")
                    elif fmode == "api" and not state:
                        u, err = {}, "logged_out:缺少 Facebook 登录态"
                    err_cat = classify_platform_error(err)[0] if err else RiskCategory.BUSINESS
                    hard_block = err_cat in {RiskCategory.AUTH, RiskCategory.RISK}
                    if fmode == "browser" or (not u and fmode == "hybrid" and not hard_block):
                        u, err = await fetch_facebook_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "facebook", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            sync_cookie_str=True,
                            note="Facebook 浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("Facebook 浏览器登录态已同步")

                elif platform == "youtube":
                    ymode = (
                        "browser"
                        if adspower_force_browser
                        else str(getattr(self.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
                    )
                    u, err = {}, ""
                    used_browser = False
                    if ymode in {"api", "hybrid"} and state:
                        ycli = YouTubeClient(
                            state,
                            self._direct_request_ua(identity),
                            proxy=proxy,
                            timeout=self.cfg.engine.request_timeout_seconds,
                            locale=identity.locale or "en-US",
                        )
                        async with ycli.session_scope():
                            u, err = await ycli.fetch_self_profile()
                    elif ymode == "api" and not state:
                        u, err = {}, "logged_out:缺少 YouTube 登录态"
                    hard_block = str(err or "").startswith(("verification_required:", "rate_limit:"))
                    if ymode == "browser" or (not u and ymode == "hybrid" and not hard_block):
                        u, err = await fetch_youtube_self_profile(self.browser, identity)
                        used_browser = True
                    if u and used_browser:
                        if await sync_browser(
                            aid, "youtube", identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                            sync_cookie_str=True,
                            note="YouTube 浏览器登录态已同步",
                        ):
                            cookie_refreshed = True
                            keepalive_notes.append("YouTube 浏览器登录态已同步")

                else:
                    u, err = await fetch_self_profile(self.browser, identity)
                    if u:
                        if await sync_browser(
                            aid, platform, identity, state,
                            expected_creator_state=creator_state,
                            scope="read",
                        ):
                            cookie_refreshed = True

                if not still_current():
                    return stale
                if u:
                    self._record_keepalive_streak(aid, ok=True)
                    self.risk.record_success(aid, OperationKind.READ_LIGHT)
                elif err:
                    self._record_keepalive_streak(aid, ok=False, detail=str(err))
                    log.warning("账号 %s(%s) 体检/保活失败: %s", aid, platform, err)
                    self.risk.record_failure(aid, OperationKind.READ_LIGHT, err)
                is_bg_headed = getattr(self.browser, "is_background_headed_context", None)
                release_task = getattr(self.browser, "release_task_page", None)
                if callable(is_bg_headed) and callable(release_task) and is_bg_headed(identity.key):
                    try:
                        await release_task(identity, None)
                    except Exception:
                        pass
        except _AccountCheckBusy:
            return {"ok": False, "deferred": True, "reason": "account_busy", "signal": "account_busy"}
        except Exception as exc:
            if not still_current():
                return stale
            self._record_keepalive_streak(aid, ok=False, detail=str(exc))
            self.risk.record_failure(aid, OperationKind.READ_LIGHT, exc)
            return {"ok": False, "error": str(exc)}

        got_profile = False
        became_invalid = False
        acc_nickname = ""
        final_note = ""
        with get_session() as session:
            account = session.get(DouyinAccount, aid)
            if not account:
                return {"ok": False, "error": "account_missing"}
            if account.login_revision != revision:
                return stale
            if platform == "xhs":
                if web_ok is not None:
                    account.xhs_read_expired = not web_ok
                if creator_ok is not None:
                    account.xhs_creator_expired = not creator_ok
            was_active = was_active_before or (account.status == "active")
            now_utc = datetime.utcnow()
            if u:
                if platform == "xhs":
                    parsed = parse_xhs_self_user(u)
                elif platform == "rednote":
                    parsed = parse_rednote_self_user(u)
                elif platform == "kuaishou":
                    parsed = parse_ks_self_user(u)
                elif platform == "shipinhao":
                    parsed = parse_channels_self_user(u)
                elif platform == "tiktok":
                    parsed = {
                        "nickname": u.get("nickname") or "",
                        "sec_uid": u.get("sec_uid") or "",
                        "douyin_id": u.get("unique_id") or "",
                        "avatar": u.get("avatar") or "",
                        "follower_count": int(u.get("follower_count") or 0),
                        "following_count": int(u.get("following_count") or 0),
                        "aweme_count": int(u.get("video_count") or 0),
                        "total_favorited": int(u.get("total_favorited") or 0),
                        "has_stats": bool(u.get("has_stats", False)),
                    }
                elif platform in {"bilibili", "instagram", "twitter", "facebook", "youtube"}:
                    parsed = dict(u)
                else:
                    parsed = parse_self_user(u)
                account.status = "active"
                account.last_active_at = now_utc
                account.last_keepalive_at = now_utc
                final_note = (
                    "；".join(keepalive_notes)
                    if keepalive_notes
                    else ("已同步最新登录态" if cookie_refreshed else "登录态有效")
                )
                account.keepalive_note = final_note[:200]
                yt_channel_changed = False
                if platform == "youtube":
                    if account.sec_uid and "@" in account.sec_uid and not account.sec_uid.startswith("@"):
                        account.sec_uid = ""
                    if account.douyin_id and "@" in account.douyin_id and not account.douyin_id.startswith("@"):
                        account.douyin_id = ""
                    if account.uid and ("/signin" in account.uid or (account.uid.isdigit() and len(account.uid) >= 15)):
                        account.uid = ""
                    old_uid = str(account.uid or "").strip()
                    new_uid = str(parsed.get("uid") or "").strip()
                    old_sec = str(account.sec_uid or "").strip()
                    new_sec = str(parsed.get("sec_uid") or parsed.get("unique_id") or "").strip()
                    if old_uid.startswith("UC") and new_uid.startswith("UC"):
                        yt_channel_changed = old_uid != new_uid
                    elif old_sec.startswith("@") and new_sec.startswith("@"):
                        yt_channel_changed = old_sec.lower() != new_sec.lower()
                    elif old_sec.startswith("UC") and new_sec.startswith("UC"):
                        yt_channel_changed = old_sec != new_sec
                if parsed.get("nickname"):
                    account.nickname = parsed["nickname"]
                if yt_channel_changed:
                    account.sec_uid = str(parsed.get("sec_uid") or parsed.get("uid") or "")
                    account.uid = str(parsed.get("uid") or "")
                    account.douyin_id = str(parsed.get("douyin_id") or parsed.get("sec_uid") or parsed.get("uid") or "")
                    account.avatar = str(parsed.get("avatar") or "")
                else:
                    account.sec_uid = parsed.get("sec_uid") or account.sec_uid
                    if parsed.get("uid"):
                        account.uid = str(parsed["uid"])
                    account.douyin_id = parsed.get("douyin_id") or account.douyin_id
                    account.avatar = parsed.get("avatar") or account.avatar
                if platform == "kuaishou" and u.get("_creator_only") and not u.get("_has_stats"):
                    account.follower_count = int(parsed.get("follower_count") or 0) or account.follower_count
                    account.following_count = int(parsed.get("following_count") or 0) or account.following_count
                    account.aweme_count = int(parsed.get("aweme_count") or 0) or account.aweme_count
                    account.total_favorited = int(parsed.get("total_favorited") or 0) or account.total_favorited
                    if parsed.get("gender"):
                        account.gender = str(parsed.get("gender") or "")
                elif platform in {"kuaishou", "bilibili", "instagram", "twitter"}:
                    if parsed.get("has_stats", True):
                        account.follower_count = int(parsed.get("follower_count") or 0)
                        account.following_count = int(parsed.get("following_count") or 0)
                        account.aweme_count = int(parsed.get("aweme_count") or 0)
                        account.total_favorited = int(parsed.get("total_favorited") or 0)
                    if parsed.get("gender"):
                        account.gender = str(parsed.get("gender") or "")
                elif platform == "tiktok":
                    works_cnt = len(session.exec(
                        select(AccountWork.id).where(AccountWork.account_id == aid)
                    ).all())
                    if parsed.get("has_stats"):
                        account.follower_count = int(parsed.get("follower_count") or 0)
                        account.following_count = int(parsed.get("following_count") or 0)
                        account.aweme_count = max(int(parsed.get("aweme_count") or 0), works_cnt)
                        account.total_favorited = int(parsed.get("total_favorited") or 0)
                    else:
                        account.follower_count = int(parsed.get("follower_count") or 0) or account.follower_count
                        account.following_count = int(parsed.get("following_count") or 0) or account.following_count
                        account.aweme_count = max(
                            int(parsed.get("aweme_count") or 0),
                            int(account.aweme_count or 0),
                            works_cnt,
                        )
                        account.total_favorited = int(parsed.get("total_favorited") or 0) or account.total_favorited
                elif platform == "facebook":
                    works_cnt = len(session.exec(
                        select(AccountWork.id).where(AccountWork.account_id == aid)
                    ).all())
                    fan_cnt = len(session.exec(
                        select(FollowEdge.id).where(
                            FollowEdge.account_id == aid,
                            FollowEdge.direction == "fan",
                        )
                    ).all())
                    following_cnt = len(session.exec(
                        select(FollowEdge.id).where(
                            FollowEdge.account_id == aid,
                            FollowEdge.direction == "following",
                        )
                    ).all())
                    raw_fans = int(parsed.get("follower_count") or 0)
                    raw_following = int(parsed.get("following_count") or 0)
                    if raw_fans > 0 and not parsed.get("follower_count_is_friends_fallback"):
                        account.follower_count = raw_fans
                    elif fan_cnt > 0:
                        account.follower_count = fan_cnt
                    elif raw_fans > 0 and not account.follower_count:
                        account.follower_count = raw_fans
                    if raw_following > 0 and not parsed.get("following_count_is_friends_fallback"):
                        account.following_count = raw_following
                    elif following_cnt > 0:
                        account.following_count = following_cnt
                    elif raw_following > 0 and not account.following_count:
                        account.following_count = raw_following
                    account.aweme_count = max(
                        int(parsed.get("aweme_count") or 0),
                        int(account.aweme_count or 0),
                        works_cnt,
                    )
                    account.total_favorited = int(parsed.get("total_favorited") or 0) or account.total_favorited
                    if parsed.get("gender"):
                        account.gender = str(parsed.get("gender") or "")
                elif platform == "youtube":
                    raw_subs = int(parsed.get("follower_count") or 0)
                    raw_works = int(parsed.get("aweme_count") or 0)
                    raw_following = int(parsed.get("following_count") or 0)
                    if yt_channel_changed:
                        account.follower_count = raw_subs
                        account.following_count = raw_following
                        account.aweme_count = raw_works
                        account.total_favorited = int(parsed.get("total_favorited") or 0)
                    else:
                        works_cnt = len(session.exec(
                            select(AccountWork.id).where(AccountWork.account_id == aid)
                        ).all())
                        following_cnt = len(session.exec(
                            select(FollowEdge.id).where(
                                FollowEdge.account_id == aid,
                                FollowEdge.direction == "following",
                            )
                        ).all())
                        if raw_subs > 0:
                            account.follower_count = raw_subs
                        account.following_count = max(
                            raw_following,
                            int(account.following_count or 0),
                            following_cnt,
                        )
                        account.aweme_count = max(
                            raw_works,
                            int(account.aweme_count or 0),
                            works_cnt,
                        )
                        account.total_favorited = int(parsed.get("total_favorited") or 0) or account.total_favorited
                else:
                    account.follower_count = parsed.get("follower_count") or account.follower_count
                    account.aweme_count = parsed.get("aweme_count") or account.aweme_count
                got_profile = True
            elif classify_platform_error(err)[0] == RiskCategory.AUTH:
                account.status = "invalid"
                final_note = "登录态已失效，请重新登录"
                account.keepalive_note = final_note
                became_invalid = was_active
                log.warning("账号 %s(%s)登录态失效", aid, account.nickname)
            elif err:
                err_text = str(err).strip()
                final_note = f"保活失败：{err_text}"[:200]
                account.keepalive_note = final_note
            acc_avatar = account.avatar or ""
            acc_nickname = account.nickname or ""
            session.add(account)
            session.commit()
            risk_state = session.get(AccountRiskState, aid)
            recovered = bool(was_recovering and risk_state
                             and risk_state.risk_level == 0)

        if became_invalid:
            await self._notify_account_invalid(aid, platform, acc_nickname, err)

        if got_profile and acc_avatar:
            thumb_cache.schedule_thumb_prewarm([acc_avatar], platform=platform, proxy=proxy)

        if got_profile and self.cfg.engine.work_health_stat_snapshots:
            try:
                self._write_stat_snapshot(aid, platform, [])
            except Exception:
                pass
        woken = self._wake_deferred_tasks(aid) if recovered else 0
        if recovered:
            log.info("账号 %s 风险恢复完成，已唤醒 %s 条任务", aid, woken)
        return {
            "ok": got_profile,
            "recovered": recovered,
            "woken": woken,
            "cookie_refreshed": cookie_refreshed,
            "keepalive_note": final_note,
            "error": str(err) if isinstance(err, BaseException) else err,
        }

    def _record_keepalive_streak(
        self, account_id: int, *, ok: bool, detail: str = ""
    ) -> None:
        """维护进程内保活连续失败计数（与 RiskEvent 互补，风控总开关关闭时亦生效）。"""
        streaks = getattr(self, "_keepalive_fail_streaks", None)
        if streaks is None:
            streaks = {}
            self._keepalive_fail_streaks = streaks
        if ok:
            streaks.pop(int(account_id), None)
            return
        prev_count = streaks.get(int(account_id), (0, None, ""))[0]
        streaks[int(account_id)] = (prev_count + 1, datetime.utcnow(), str(detail or "").strip()[:240])

    def _keepalive_failure_backoff_until(
        self,
        session,
        account: DouyinAccount,
        now_utc: datetime,
        base_interval: int,
    ) -> datetime | None:
        """对连续保活失败的账号计算退避截止时间（跨重启生效，换代理/重登/成功自动清零）。"""
        aid = account.id
        if not aid:
            return None
        watermarks = [
            ts for ts in (
                getattr(account, "last_keepalive_at", None),
                getattr(account, "last_active_at", None),
            )
            if ts is not None
        ]
        reset_at = max(watermarks) if watermarks else None
        cur_net_key = network_key(account.proxy, getattr(account, "exit_ip", ""))

        db_streak = 0
        db_last_at: datetime | None = None
        db_last_detail = ""
        events = session.exec(
            select(RiskEvent)
            .where(RiskEvent.account_id == aid)
            .where(RiskEvent.operation_kind == OperationKind.READ_LIGHT.value)
            .order_by(RiskEvent.occurred_at.desc())
            .limit(10)
        ).all()
        for ev in events:
            if reset_at is not None and ev.occurred_at <= reset_at:
                break
            if ev.outcome in (RiskCategory.SUCCESS.value, "manual"):
                break
            if ev.network_key and cur_net_key and ev.network_key != cur_net_key:
                break
            db_streak += 1
            if db_last_at is None:
                db_last_at = ev.occurred_at
                db_last_detail = str(ev.detail or "")

        mem_streak = 0
        mem_last_at: datetime | None = None
        mem_last_detail = ""
        streaks = getattr(self, "_keepalive_fail_streaks", None) or {}
        mem_entry = streaks.get(int(aid))
        if mem_entry:
            c_cnt, c_at, c_detail = mem_entry
            if c_at is not None and (reset_at is None or c_at > reset_at):
                mem_streak, mem_last_at, mem_last_detail = c_cnt, c_at, c_detail

        if mem_streak > db_streak and mem_last_at is not None:
            streak, last_at, last_detail = mem_streak, mem_last_at, mem_last_detail
        else:
            streak, last_at, last_detail = db_streak, db_last_at, db_last_detail

        if streak <= 0 or last_at is None:
            return None

        detail_low = last_detail.lower()
        is_region_or_redirect = detail_low.startswith(("region_blocked:", "redirected:"))
        if is_region_or_redirect:
            steps = (7200, 21600, 86400)
            backoff_sec = steps[min(streak - 1, len(steps) - 1)]
        elif streak == 1:
            # 单次偶发失败仅在服务刚重启的短窗口内防重撞，不延迟正常的下个保活周期
            backoff_sec = min(1800, max(300, int(base_interval * 0.75))) if base_interval > 0 else 1800
        elif streak == 2:
            backoff_sec = 7200
        elif streak == 3:
            backoff_sec = 21600
        else:
            backoff_sec = 86400

        until = last_at + timedelta(seconds=backoff_sec)
        return until if until > now_utc else None

    def _effective_keepalive_interval_seconds(
        self,
        platform: str,
        *,
        expiring_soon: bool = False,
    ) -> int:
        """计算指定平台的有效自动保活周期（秒）；全局为 0 时关闭自动保活。"""
        global_interval = max(0, int(getattr(self.cfg.engine, "account_check_interval_seconds", 7200) or 0))
        if global_interval <= 0:
            return 0
        pf = str(platform or "").strip().lower()
        if pf == "shipinhao":
            sph = max(0, int(getattr(self.cfg.engine, "shipinhao_keepalive_interval_seconds", 3600) or 0))
            base = sph if sph > 0 else global_interval
        elif pf == "xhs":
            xhs_i = max(0, int(getattr(self.cfg.engine, "xhs_keepalive_interval_seconds", 14400) or 0))
            base = xhs_i if xhs_i > 0 else global_interval
        elif pf == "twitter":
            tw_i = max(0, int(getattr(self.cfg.engine, "twitter_keepalive_interval_seconds", 14400) or 0))
            base = tw_i if tw_i > 0 else global_interval
        else:
            base = global_interval
        if expiring_soon:
            # 临期账号适度提前检查（周期减半，最低不低于 30 分钟），避免击穿降频保护
            base = min(base, max(1800, base // 2))
        return base

    def _account_keepalive_due(
        self,
        account: DouyinAccount,
        now_utc: datetime,
        effective_interval: int,
    ) -> bool:
        """按数据库持久化时间戳判定账号是否到期（跨重启稳定记忆，并跳过近期已活跃账号）。"""
        if effective_interval <= 0:
            return False
        anchors = [
            ts for ts in (
                getattr(account, "last_keepalive_at", None),
                getattr(account, "last_active_at", None),
                getattr(account, "last_cookie_refresh_at", None),
            )
            if ts is not None
        ]
        last_touch = max(anchors) if anchors else getattr(account, "created_at", None)
        if last_touch is None:
            return True
        rc = getattr(self.cfg, "risk_control", None)
        jitter_on = bool(
            rc is None
            or (getattr(rc, "enabled", True) and getattr(rc, "jitter_enabled", True))
        )
        deadline = periodic_deadline(
            last_touch,
            effective_interval,
            key=f"keepalive:{account.id}",
            jitter=0.25 if jitter_on else 0.0,
        )
        return deadline is None or now_utc >= deadline

    def enqueue_keepalive_accounts(
        self,
        *,
        platform: str = "",
        account_ids: list[int] | None = None,
    ) -> int:
        """将指定或全部有效账号加入后台保活队列，按既有风控错峰节律平滑执行。"""
        pf = str(platform or "").strip().lower()
        target_ids = {int(i) for i in (account_ids or []) if i}
        cooldown_map = getattr(self, "_keepalive_attempt_cooldown", None)
        added = 0
        with get_session() as session:
            manual_review_ids: set[int] = set()
            if self.risk.policy.enabled and self.risk._cooldown_active():
                manual_review_ids = {
                    int(aid) for aid in session.exec(
                        select(AccountRiskState.account_id).where(
                            AccountRiskState.manual_review_required == True  # noqa: E712
                        )
                    ).all()
                    if aid
                }
            for account in session.exec(select(DouyinAccount)).all():
                if not account.id or account.status == "invalid":
                    continue
                if account.id in manual_review_ids:
                    continue
                if not (account.storage_state or account.creator_storage_state):
                    continue
                if pf and pf != "all" and str(account.platform or "").lower() != pf:
                    continue
                if target_ids and account.id not in target_ids:
                    continue
                if isinstance(cooldown_map, dict):
                    cooldown_map.pop(int(account.id), None)
                if account.id not in self._pending_account_checks:
                    self._pending_account_checks.add(account.id)
                    added += 1
        return added

    async def keepalive_account_now(self, account_id: int) -> dict:
        """立即对单个账号执行一次完整保活与 Cookie/Token 续期检查（遵守硬风控门禁）。"""
        with get_session() as session:
            account = session.get(DouyinAccount, account_id)
            if not account:
                return {"ok": False, "error": "账号不存在"}
            if not (account.storage_state or account.creator_storage_state):
                return {"ok": False, "error": "该账号缺少持久化登录态，请先扫码登录"}
            probe = self._account_probe_tuple(account)
        result = await self._probe_account_health(
            probe,
            allow_invalid_probe=True,
            interactive_read=True,
            lightweight=False,
        )
        with get_session() as session:
            acc = session.get(DouyinAccount, account_id)
            if acc is not None:
                result["status"] = acc.status
                result["last_keepalive_at"] = (
                    acc.last_keepalive_at.isoformat() if acc.last_keepalive_at else None
                )
                result["last_cookie_refresh_at"] = (
                    acc.last_cookie_refresh_at.isoformat() if acc.last_cookie_refresh_at else None
                )
                result["session_health"] = inspect_session_expiry(
                    acc.platform, acc.storage_state, acc.creator_storage_state
                )
        return result

    async def _process_risk_recovery(self) -> int:
        """Probe recovering accounts independently of idle keepalive cadence."""
        if not self.risk.policy.enabled or not self.risk._cooldown_active():
            return 0
        now = datetime.utcnow()
        gap = max(1, self.cfg.risk_control.recovery_probe_gap_seconds)
        with get_session() as session:
            probes = []
            states = session.exec(select(AccountRiskState).where(
                AccountRiskState.risk_level > 0)).all()
            for risk_state in states:
                if risk_state.manual_review_required:
                    continue
                account = session.get(DouyinAccount, risk_state.account_id)
                if not account or account.status == "invalid" \
                        or not (account.storage_state or account.creator_storage_state):
                    continue
                if risk_state.cooldown_until and risk_state.cooldown_until > now:
                    continue
                last_attempt = max(
                    [value for value in (risk_state.last_recovery_at,
                                         risk_state.last_operation_at)
                     if value is not None], default=None)
                if last_attempt and (now - last_attempt).total_seconds() < gap:
                    continue
                probes.append(self._account_probe_tuple(account))
        completed = 0
        for probe in probes[:3]:
            result = await self._probe_account_health(probe, lightweight=True)
            if result.get("ok"):
                completed += 1
        return completed

    async def _check_accounts(self):
        import random
        interval = max(0, int(getattr(self.cfg.engine, "account_check_interval_seconds", 7200) or 0))
        mono_now = time.monotonic()
        auto_scan_due = bool(
            interval > 0
            and (self._last_acct_check <= 0.0 or (mono_now - self._last_acct_check) >= 60.0)
        )
        if not auto_scan_due and not self._pending_account_checks:
            return

        cooldown_map = getattr(self, "_keepalive_attempt_cooldown", None)
        if cooldown_map is None:
            cooldown_map = {}
            self._keepalive_attempt_cooldown = cooldown_map

        with get_session() as session:
            now_utc = datetime.utcnow()
            manual_review_ids: set[int] = set()
            risk_cooling_ids: set[int] = set()
            if self.risk.policy.enabled and self.risk._cooldown_active():
                for rs in session.exec(select(AccountRiskState)).all():
                    if not rs.account_id:
                        continue
                    if rs.manual_review_required:
                        manual_review_ids.add(int(rs.account_id))
                    elif (rs.cooldown_until and rs.cooldown_until > now_utc) or (
                        rs.retry_not_before and rs.retry_not_before > now_utc
                    ):
                        risk_cooling_ids.add(int(rs.account_id))
            rows = [
                account for account in session.exec(select(DouyinAccount)).all()
                if (account.storage_state or account.creator_storage_state)
                and account.status != "invalid"
                and account.id not in manual_review_ids
            ]
            probes = [self._account_probe_tuple(account) for account in rows]
            priority_ids: set[int] = set()
            due_ids: set[int] = set()
            effective_intervals: dict[int, int] = {}

            quiet_on = bool(getattr(self.cfg.engine, "quiet_hours_enabled", False))
            quiet_reads = bool(getattr(self.cfg.engine, "quiet_hours_include_reads", False))

            for account in rows:
                if not account.id:
                    continue
                aid = int(account.id)
                expiring_soon = bool(
                    inspect_session_expiry(
                        account.platform, account.storage_state, account.creator_storage_state
                    ).get("expiring_soon")
                )
                if account.platform == "shipinhao" or expiring_soon:
                    priority_ids.add(aid)
                eff_interval = self._effective_keepalive_interval_seconds(
                    account.platform, expiring_soon=expiring_soon
                )
                effective_intervals[aid] = eff_interval
                if not auto_scan_due or eff_interval <= 0:
                    continue
                if aid in risk_cooling_ids:
                    continue
                if account.proxy and account.proxy_status in {"bad", "auth_error", "blocked", "disabled"}:
                    continue
                if float(cooldown_map.get(aid, 0.0) or 0.0) > mono_now:
                    continue
                if self._keepalive_failure_backoff_until(session, account, now_utc, eff_interval) is not None:
                    continue
                if quiet_on and not self.risk._in_active_window(account, now_utc):
                    if account.platform in {"twitter", "xhs"} or quiet_reads:
                        continue
                if self._account_keepalive_due(account, now_utc, eff_interval):
                    due_ids.add(aid)

        eligible = {probe[0] for probe in probes}
        self._pending_account_checks.intersection_update(eligible)
        if auto_scan_due:
            self._last_acct_check = mono_now
            self._last_shipinhao_check = mono_now
            self._pending_account_checks.update(due_ids)

        if not self._pending_account_checks:
            return

        # 临期账号与视频号排在前面优先保活，其余同档随机错峰
        priority_probes = [p for p in probes if p[0] in priority_ids]
        normal_probes = [p for p in probes if p[0] not in priority_ids]
        random.shuffle(priority_probes)
        random.shuffle(normal_probes)
        ordered_probes = priority_probes + normal_probes

        checked_in_tick = 0
        for probe in ordered_probes:
            aid = probe[0]
            if aid not in self._pending_account_checks:
                continue
            if checked_in_tick > 0:
                await asyncio.sleep(random.uniform(2.0, 5.0))
            result = await self._probe_account_health(probe, lightweight=True)
            checked_in_tick += 1
            transient_defer = (
                result.get("deferred")
                and result.get("signal") in {"account_busy", "operation_pacing", "kind_gap", "session_changed"}
            )
            if not transient_defer:
                self._pending_account_checks.discard(aid)
                if result.get("ok"):
                    cooldown_map.pop(aid, None)
                else:
                    eff_sec = effective_intervals.get(aid, interval or 7200)
                    retry_cd = min(1800.0, max(600.0, float(eff_sec) * 0.25))
                    cooldown_map[aid] = time.monotonic() + retry_cd
            # 单轮最多探活 2 个账号，避免整批账号在同一分钟密集请求平台接口或并发拉起多浏览器
            if checked_in_tick >= 2:
                break

    # ── 本账号作品健康监控与每日数据快照 ──
    async def _check_work_health(self):
        """定期同步本账号作品,检测「持续0播 / 违规下架」并推送;顺带写每日数据快照。"""
        import random
        if not self.cfg.engine.work_health_enabled:
            return
        now = time.time()
        target_interval = getattr(
            self, "_next_work_health_interval", float(self.cfg.engine.work_health_interval_seconds)
        )
        if now - getattr(self, "_last_work_health", 0.0) < target_interval:
            return
        self._last_work_health = now
        self._next_work_health_interval = (
            float(self.cfg.engine.work_health_interval_seconds) * random.uniform(0.85, 1.30)
        )
        with get_session() as s:
            accs = [(a.id, a.platform,
                     (a.douyin_id or "") if a.platform == "tiktok"
                     else (a.sec_uid or a.uid or a.douyin_id or "") if a.platform in {"instagram", "twitter", "facebook", "youtube"}
                     else (a.sec_uid or ""),
                     self.browser.identity_for(a))
                    for a in s.exec(select(DouyinAccount)).all()
                    if a.status != "invalid" and (a.storage_state or a.creator_storage_state)]
        for aid, platform, uid, identity in accs:
            if await has_active_open_browser(aid) or self.browser.lock_for(f"acc:{aid}").locked():
                continue
            decision = self.risk.preflight(aid, OperationKind.READ_HEAVY)
            if not decision.allowed:
                continue
            tk_author_stats: dict = {}
            try:
                async with self._operation_guard(aid, OperationKind.READ_HEAVY, skip_busy=True):
                    if not self.risk.preflight(
                            aid, OperationKind.READ_HEAVY).allowed:
                        continue
                    if platform == "douyin" and self.cfg.engine.douyin_read_mode in {"api", "hybrid"}:
                        with get_session() as s:
                            acc_row = s.get(DouyinAccount, aid)
                            state = (acc_row.storage_state or acc_row.creator_storage_state or "") if acc_row else ""
                            ua = self._direct_request_ua(identity if identity is not None else acc_row)
                            proxy = (acc_row.proxy or "") if acc_row else ""
                        items, err = await fetch_douyin_account_works_api(
                            dy_cookie_from_state(state), ua, uid,
                            timeout=self.cfg.engine.request_timeout_seconds,
                            proxy=proxy,
                            environment=douyin_client_environment(identity))
                        if not items and self.cfg.engine.douyin_read_mode == "hybrid":
                            log.debug("抖音作品健康检查 API 空响应(%s)，账号#%s 回退浏览器", err, aid)
                            items, err = await fetch_account_works(
                                self.browser, identity, platform, uid,
                                block_media=bool(self.cfg.engine.block_media_resources))
                    elif platform == "tiktok" and str(getattr(self.cfg.engine, "tiktok_read_mode", "native") or "native").lower() in {"native", "auto"}:
                        from app.browser.hub_works import _norm_tiktok_work
                        with get_session() as s:
                            acc_row = s.get(DouyinAccount, aid)
                            state = (acc_row.storage_state or acc_row.creator_storage_state or "") if acc_row else ""
                            ua = self._direct_request_ua(identity if identity is not None else acc_row)
                            proxy = (acc_row.proxy or "") if acc_row else ""
                            tk_sec_uid = (acc_row.sec_uid or "") if acc_row else ""
                            tk_region = (getattr(acc_row, "exit_country", "") or getattr(acc_row, "fp_country", "") or "US") if acc_row else "US"
                        items, err = [], ""
                        tk_category = ""
                        if state and (uid or tk_sec_uid):
                            tcli = TikTokNativeClient(
                                storage_state=state,
                                user_agent=ua,
                                proxy=proxy,
                                locale=identity.locale or "en-US",
                                timezone=identity.timezone_id or "America/New_York",
                                viewport=(identity.viewport_w or 1280, identity.viewport_h or 800),
                                region=tk_region,
                                device_seed=identity.fp_seed or str(aid),
                                timeout=max(10, int(self.cfg.engine.request_timeout_seconds)),
                            )
                            async with tcli.session_scope():
                                tk_res = await tcli.profile_works(
                                    uid, sec_uid=tk_sec_uid, max_results=100, max_pages=10,
                                )
                            tk_category = tk_res.category
                            if tk_res.items:
                                astats = extract_tiktok_author_stats(tk_res.items)
                                if astats.get("has_stats"):
                                    tk_author_stats.update(astats)
                            items = [w for w in (_norm_tiktok_work(it) for it in (tk_res.items or [])) if w]
                            err = "" if (items or tk_category == "empty_valid") else (tk_res.error or "")
                        if not items and tk_category not in {"empty_valid", "auth_failure", "verification_required", "region_blocked"}:
                            items, err = await fetch_account_works(
                                self.browser, identity, platform, uid,
                                block_media=bool(self.cfg.engine.block_media_resources),
                                author_stats_out=tk_author_stats)
                    else:
                        items, err = await fetch_account_works(
                            self.browser, identity, platform, uid,
                            block_media=bool(self.cfg.engine.block_media_resources),
                            author_stats_out=tk_author_stats if platform == "tiktok" else None)
                    if err:
                        self.risk.record_failure(aid, OperationKind.READ_HEAVY, err)
                    else:
                        self.risk.record_success(aid, OperationKind.READ_HEAVY)
            except _AccountCheckBusy:
                continue
            except Exception as e:
                self.risk.record_failure(aid, OperationKind.READ_HEAVY, e)
                log.warning("作品健康:账号 %s 抓取失败 %s", aid, e)
                continue
            if platform == "tiktok" and tk_author_stats.get("has_stats"):
                try:
                    with get_session() as s:
                        acc_row = s.get(DouyinAccount, aid)
                        if acc_row is not None:
                            acc_row.follower_count = int(tk_author_stats.get("follower_count") or 0)
                            acc_row.following_count = int(tk_author_stats.get("following_count") or 0)
                            acc_row.total_favorited = int(tk_author_stats.get("total_favorited") or 0)
                            acc_row.aweme_count = max(
                                int(tk_author_stats.get("video_count") or 0),
                                len(items),
                            )
                            s.add(acc_row)
                            s.commit()
                except Exception as e:
                    log.debug("作品健康:TikTok 账号 %s 作者统计回写失败 %s", aid, e)
            if not items:
                continue
            self._stamp_active(aid)
            try:
                await self._eval_work_health(aid, platform, items)
            except Exception as e:
                log.warning("作品健康:账号 %s 评估失败 %s", aid, e)

    # 视为「异常/受限」的状态关键词(命中即告警)
    _BAD_STATUS = ("违规", "删除", "下架", "不适宜", "限流", "私密", "仅自己", "审核不")

    async def _eval_work_health(self, account_id, platform, items):
        """upsert 本账号作品 + 判定 0播/违规告警 + 写数据快照。"""
        now = datetime.utcnow()
        zero_hours = self.cfg.engine.work_health_zero_play_hours
        cutoff = time.time() - self.cfg.engine.work_health_recent_days * 86400
        # 该平台是否真的暴露播放量:有任一作品 play>0 才启用「0播」判定,避免对不报播放量的
        # 平台(web 抖音等)误报。
        play_reliable = any((w.get("play_count") or 0) > 0 for w in items)
        alerts = []
        with get_session() as s:
            acc = s.get(DouyinAccount, account_id)
            nick = (acc.nickname if acc else "") or f"账号{account_id}"
            for w in items:
                rec = s.exec(select(AccountWork).where(
                    AccountWork.account_id == account_id,
                    AccountWork.item_id == w["item_id"])).first()
                if rec:
                    for k, v in w.items():
                        setattr(rec, k, v)
                    rec.fetched_at = now
                else:
                    rec = AccountWork(platform=platform, account_id=account_id,
                                      fetched_at=now, **w)
                    s.add(rec); s.flush()
                ct = rec.create_time or 0
                if ct and ct < cutoff:
                    s.add(rec); continue          # 太老,不体检
                title = (rec.desc or rec.item_id or "")[:20]
                st = rec.status or ""
                if st and any(k in st for k in self._BAD_STATUS) and rec.status_alerted != st:
                    alerts.append(("⚠️ 视频号/作品状态异常" if platform == "shipinhao"
                                   else "⚠️ 作品状态异常",
                                   f"{nick}:「{title}」当前状态「{st}」"))
                    rec.status_alerted = st
                if play_reliable and ct:
                    age_h = (time.time() - ct) / 3600
                    if (age_h >= zero_hours and (rec.play_count or 0) == 0
                            and not rec.zero_play_alerted):
                        alerts.append(("⚠️ 作品持续0播",
                                       f"{nick}:「{title}」发布 {age_h:.0f} 小时仍 0 播放,疑似限流"))
                        rec.zero_play_alerted = True
                s.add(rec)
            acc_proxy = (acc.proxy or "") if acc else ""
            s.commit()
        thumb_cache.schedule_thumb_prewarm(
            [str(w.get("cover_url") or "") for w in items],
            platform=platform,
            proxy=acc_proxy,
        )
        if self.cfg.engine.work_health_stat_snapshots:
            self._write_stat_snapshot(account_id, platform, items)
        if alerts:
            try:
                for title, body in alerts:
                    await broadcast_notification("work_health", title, body, level="warn")
                    log.info("作品健康告警: %s | %s", title, body)
            except Exception:
                pass

    def _write_stat_snapshot(self, account_id, platform, items):
        """每账号每天一行数据快照(粉丝/作品/互动合计),供「数据」趋势视图。"""
        day = (datetime.utcnow() + timedelta(hours=8)).strftime("%Y-%m-%d")  # 东八区日期
        with get_session() as s:
            acc = s.get(DouyinAccount, account_id)
            snap = s.exec(select(AccountStatSnapshot).where(
                AccountStatSnapshot.account_id == account_id,
                AccountStatSnapshot.date == day)).first()
            if not snap:
                snap = AccountStatSnapshot(platform=platform, account_id=account_id, date=day)
            snap.follower_count = (acc.follower_count if acc else 0) or snap.follower_count
            snap.aweme_count = (acc.aweme_count if acc else 0) or snap.aweme_count or len(items)
            # 只有带作品列表(作品健康那趟)才更新互动合计;粉丝-only 快照不清零已有合计
            if items:
                snap.total_like = sum((w.get("like_count") or 0) for w in items)
                snap.total_comment = sum((w.get("comment_count") or 0) for w in items)
                snap.total_play = sum((w.get("play_count") or 0) for w in items)
            s.add(snap); s.commit()
