"""海外小红书 (RedNote) 主站与创作者中心交互式登录及域隔离验证。"""
from __future__ import annotations

from typing import Tuple
from urllib.parse import parse_qs, urlparse
import asyncio
import json

from app.browser.human_interaction import DEFAULT_HUMAN_ENGINE
from app.browser.identity import Identity
from app.browser.login_common import (
    _LOG,
    _focus,
    _goto_login_page,
    _open_first_environment_check,
    _read_xhs_nickname,
)
from app.browser.login_xhs import _XHS_IDENTITY_RECHECK_DELAY_SECONDS, _XHS_PAGE_IDENTITY_POLL_SECONDS, _XHS_QRCODE_STATUS_API, _XHS_USER_ME_API, _xhs_page_identity
from app.browser.manager import BrowserManager
from app.browser.storage_state import capture_context_storage_state


# ── 海外小红书（Rednote）登录 ──
_REDNOTE_CREATOR_COOKIES = {
    "customerClientId",
    "galaxy_creator_session_id",
    "access-token-creator.rednote.com",
    "customer-sso-sid",
}


class RednoteSecurityVerificationRequired(RuntimeError):
    """海外小红书将当前登录导航到了设备安全验证页。"""


def _is_rednote_cookie_domain(domain: str) -> bool:
    clean = str(domain or "").strip().lstrip(".").lower()
    return not clean or clean == "rednote.com" or clean.endswith(".rednote.com")


def _is_rednote_security_verification_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if host != "rednote.com" and not host.endswith(".rednote.com"):
        return False
    if parsed.path.rstrip("/").lower() == "/website-login/captcha":
        return True
    return "300012" in parse_qs(parsed.query).get("error_code", [])


async def _rednote_web_session(ctx) -> str:
    """取当前 rednote.com 域下的 web_session cookie 值。"""
    try:
        for c in await ctx.cookies():
            if c.get("name") == "web_session" and _is_rednote_cookie_domain(
                c.get("domain", "")
            ):
                return c.get("value", "") or ""
    except Exception:
        pass
    return ""


def _rednote_login_response_handler(
    authenticated_user: dict, login_signals: dict | None = None
):
    async def on_response(response):
        try:
            parsed = urlparse(str(response.url or ""))
            host = (parsed.hostname or "").lower()
            if host != "rednote.com" and not host.endswith(".rednote.com"):
                return
            if int(response.status) != 200:
                return
            payload = await response.json()
            path = parsed.path.rstrip("/").lower()
            if path in (_XHS_QRCODE_STATUS_API, "/web_api/sns/v1/login/qrcode/status"):
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, dict):
                    data = payload if isinstance(payload, dict) else {}
                code_status = data.get("codeStatus", data.get("code_status"))
                try:
                    code_status = int(code_status)
                except (TypeError, ValueError):
                    code_status = -1
                if code_status == 2 and login_signals is not None:
                    login_signals["qr_confirmed"] = True
                    _LOG.info("Rednote QR login confirmed by qrcode/status")
                return
            if path not in (_XHS_USER_ME_API, "/web_api/sns/v2/user/me"):
                return
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                return
            if data.get("guest") is True:
                if login_signals is not None:
                    login_signals["guest_me_seq"] = int(login_signals.get("guest_me_seq") or 0) + 1
                return
            if not (data.get("user_id") or data.get("red_id") or data.get("userId")):
                return
            authenticated_user.update(data)
        except Exception:
            return

    return on_response


_REDNOTE_LOGIN_MODAL_OPEN_JS = """() => {
  try {
    const isVis = el => {
      if (!el) return false;
      const st = window.getComputedStyle(el);
      if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 80 && r.height > 80;
    };
    const sels = [
      '.login-container',
      '.login-modal',
      '.login-box-container',
      '[class*="login-modal"]',
      '[class*="login-container"]',
      '[class*="loginModal"]',
      '[class*="loginBox"]',
      'div[role="dialog"]',
      '.reds-modal-open .reds-modal'
    ];
    for (const sel of sels) {
      for (const el of document.querySelectorAll(sel)) {
        if (isVis(el)) return true;
      }
    }
    const txt = (document.body && document.body.innerText) || '';
    if (
      txt.includes('使用 Google 账号登录') ||
      txt.includes('使用 Apple 账号登录') ||
      txt.includes('使用手机号或扫码登录') ||
      txt.includes('Sign in with Google') ||
      txt.includes('Sign in with Apple') ||
      txt.includes('Continue with Google')
    ) {
      return true;
    }
  } catch (_) {}
  return false;
}"""


async def _is_rednote_login_modal_open(target_page) -> bool:
    try:
        return bool(await target_page.evaluate(_REDNOTE_LOGIN_MODAL_OPEN_JS))
    except Exception:
        return False


def _has_oauth_flow_page(pages: list) -> bool:
    """Google / Apple 等第三方 OAuth 授权弹窗或跳转进行中时，禁止刷新主站登录页。"""
    oauth_markers = (
        "accounts.google.com",
        "appleid.apple.com",
        "facebook.com",
        "line.me",
        "kakao.com",
    )
    for p in pages or ():
        try:
            if p is None or p.is_closed():
                continue
            host = (urlparse(str(getattr(p, "url", "") or "")).hostname or "").lower()
            if host and any(host == m or host.endswith("." + m) for m in oauth_markers):
                return True
        except Exception:
            continue
    return False


async def interactive_rednote_login(
    mgr: BrowserManager,
    identity: Identity,
    timeout_seconds: int = 240,
    force_reauth: bool = False,
    status_callback=None,
) -> Tuple[bool, str, str]:
    """海外小红书（Rednote）主站扫码/网页登录。

    严格使用 ``https://www.rednote.com/zh``（避免无语言前缀 ``/explore`` 被 CDN 302 跳转至
    国内 ``www.xiaohongshu.com``），不接受任何 ``xiaohongshu.com`` Cookie 或响应。
    """
    from app.browser.manager import install_rednote_domain_guard
    from app.platforms.rednote.domains import HOME_PAGE_URL as REDNOTE_CREATOR_HOME_URL, LOGIN_PAGE_URL as REDNOTE_LOGIN_URL

    ctx = await mgr.context_for(identity)
    identity.login_abort_reason = ""
    await install_rednote_domain_guard(ctx)
    if force_reauth:
        await ctx.clear_cookies()
    await _open_first_environment_check(mgr, identity, ctx)
    logged = False
    closed_by_user = False
    nickname = ""
    state_json = ""
    security_verification_seen = False
    authenticated_user: dict = {}
    login_signals: dict = {}
    on_response = _rednote_login_response_handler(authenticated_user, login_signals)
    observed_pages: set[int] = set()

    def observe(candidate) -> None:
        marker = id(candidate)
        if marker in observed_pages:
            return
        observed_pages.add(marker)
        try:
            candidate.on("response", on_response)
        except Exception:
            pass

    def context_pages(fallback) -> list:
        pages = getattr(ctx, "pages", ())
        if not isinstance(pages, (list, tuple)):
            pages = ()
        result = [candidate for candidate in pages if candidate is not None]
        if fallback is not None and fallback not in result:
            result.append(fallback)
        return result

    def usable_page(fallback):
        for candidate in reversed(context_pages(fallback)):
            try:
                current = str(candidate.url or "")
                parsed = urlparse(current)
                host = (parsed.hostname or "").lower()
                if host != "rednote.com" and not host.endswith(".rednote.com"):
                    continue
                if _is_rednote_security_verification_url(current):
                    continue
                if "passport" in current.lower():
                    continue
                return candidate
            except Exception:
                continue
        return fallback

    async def report_status(url: str) -> None:
        if not callable(status_callback):
            return
        try:
            result = status_callback(url)
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            pass

    security_notified = False
    security_cleared_notified = False
    known_guest_sessions: set[str] = set()
    last_handled_guest_seq = 0
    last_rechecked_session = ""
    pending_ws_value = ""
    pending_ws_changed_at = 0.0
    next_identity_recheck_at = 0.0
    next_page_identity_poll_at = 0.0

    async def _open_rednote_login_modal_once(target_page) -> None:
        """首屏未自动弹出登录框且尚未登录时，仅轻点一次「登录」按钮，绝不轮询重入或乱点内部选项。"""
        if authenticated_user or await _is_rednote_login_modal_open(target_page):
            return
        try:
            if await _xhs_page_identity(target_page):
                return
        except Exception:
            pass
        locator_fn = getattr(target_page, "locator", None)
        if not callable(locator_fn):
            return
        try:
            btn = locator_fn(".login-btn, .side-bar .login-btn").first
            if await btn.is_visible(timeout=800):
                await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=target_page, timeout=2500)
        except Exception:
            pass

    async with mgr.visible_page(identity) as page:
        await _focus(page)
        observe(page)
        context_on = getattr(ctx, "on", None)
        if callable(context_on):
            try:
                context_on("page", observe)
            except Exception:
                pass
        nav_state = await _goto_login_page(
            page, REDNOTE_LOGIN_URL, identity=identity
        )
        if nav_state == "closed":
            identity.login_abort_reason = "closed"
            return False, "", ""
        # 等待首屏 SSR hydration 与初始游客 user/me Cookie 落定，把初始游客 web_session 记入忽略集合，
        # 严防刚弹出登录窗口就被误判成“新登录会话”而触发 page.reload() 把弹窗刷没。
        await mgr.xhs_interaction.pause(0.9, 1.4)
        if not authenticated_user:
            init_page_user = await _xhs_page_identity(page)
            if init_page_user:
                authenticated_user.update(init_page_user)
        initial_ws = await _rednote_web_session(ctx)
        if initial_ws and not authenticated_user:
            known_guest_sessions.add(initial_ws)
            last_rechecked_session = initial_ws
        last_handled_guest_seq = int(login_signals.get("guest_me_seq") or 0)
        if not authenticated_user and not _is_rednote_security_verification_url(page.url):
            await _open_rednote_login_modal_once(page)
            # 唤起登录框可能新下发游客 web_session，一并纳入游客集合
            post_modal_ws = await _rednote_web_session(ctx)
            if post_modal_ws and not authenticated_user:
                known_guest_sessions.add(post_modal_ws)
                last_rechecked_session = post_modal_ws
        security_verification_seen = _is_rednote_security_verification_url(page.url)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, timeout_seconds)
        while loop.time() < deadline:
            if page.is_closed():
                closed_by_user = True
                break
            cur_host = (urlparse(str(getattr(page, "url", "") or "")).hostname or "").lower()
            if cur_host == "xiaohongshu.com" or cur_host.endswith(".xiaohongshu.com"):
                try:
                    await page.goto(
                        REDNOTE_LOGIN_URL, wait_until="domcontentloaded", timeout=30000
                    )
                    await mgr.xhs_interaction.pause(0.8, 1.2)
                    await _open_rednote_login_modal_once(page)
                except Exception:
                    pass
            all_pages = context_pages(page)
            for candidate in all_pages:
                observe(candidate)
            security_verification_seen = (
                security_verification_seen
                or _is_rednote_security_verification_url(page.url)
            )
            if security_verification_seen and not security_notified:
                security_notified = True
                _LOG.info("Rednote device verification detected: %s", page.url)
                await report_status(str(page.url or ""))
            active_page = usable_page(page)
            active_url = str(getattr(active_page, "url", "") or "")
            if (
                security_notified
                and not security_cleared_notified
                and not _is_rednote_security_verification_url(active_url)
                and "rednote.com" in active_url.lower()
                and "passport" not in active_url.lower()
            ):
                security_cleared_notified = True
                await report_status(active_url)
            ws = await _rednote_web_session(ctx)
            cur_guest_seq = int(login_signals.get("guest_me_seq") or 0)
            if cur_guest_seq != last_handled_guest_seq:
                last_handled_guest_seq = cur_guest_seq
                if ws and not authenticated_user and not login_signals.get("qr_confirmed"):
                    known_guest_sessions.add(ws)
                    last_rechecked_session = ws
                    pending_ws_value = ""
            if (
                ws
                and len(ws) >= 20
                and ws not in known_guest_sessions
                and ws != last_rechecked_session
            ):
                if ws != pending_ws_value:
                    pending_ws_value = ws
                    pending_ws_changed_at = loop.time()
            # 仅当全新非游客 web_session 稳定超过 8 秒、且当前没有打开登录弹窗或第三方 OAuth 授权窗时，
            # 才允许执行单次兜底刷新校验身份，彻底杜绝操作中途被自动刷新打断。
            if (
                pending_ws_value
                and ws == pending_ws_value
                and not authenticated_user
                and not login_signals.get("qr_confirmed")
                and (loop.time() - pending_ws_changed_at) >= max(8.0, _XHS_IDENTITY_RECHECK_DELAY_SECONDS)
                and loop.time() >= next_identity_recheck_at
                and "rednote.com" in active_url.lower()
                and "passport" not in active_url.lower()
                and not _is_rednote_security_verification_url(active_url)
                and not _has_oauth_flow_page(all_pages)
            ):
                if await _is_rednote_login_modal_open(active_page):
                    # 登录框仍打开说明该 web_session 仅是扫码/验证过程态，记为游客态并不刷新页面
                    known_guest_sessions.add(ws)
                    last_rechecked_session = ws
                    pending_ws_value = ""
                else:
                    last_rechecked_session = ws
                    pending_ws_value = ""
                    next_identity_recheck_at = (
                        loop.time() + max(8.0, _XHS_IDENTITY_RECHECK_DELAY_SECONDS)
                    )
                    try:
                        _LOG.info(
                            "Rednote web_session changed after modal closed; reloading once to verify identity"
                        )
                        await active_page.reload(
                            wait_until="domcontentloaded", timeout=30000
                        )
                        active_url = str(active_page.url or "")
                    except Exception as exc:
                        _LOG.warning("Rednote identity recheck reload failed: %r", exc)
            if (
                not authenticated_user
                and loop.time() >= next_page_identity_poll_at
                and "rednote.com" in active_url.lower()
                and "passport" not in active_url.lower()
                and not _is_rednote_security_verification_url(active_url)
            ):
                next_page_identity_poll_at = (
                    loop.time() + _XHS_PAGE_IDENTITY_POLL_SECONDS
                )
                page_user = await _xhs_page_identity(active_page)
                if page_user:
                    authenticated_user.update(page_user)
                    _LOG.info(
                        "Rednote authenticated identity found in page state: %s",
                        page_user.get("user_id") or page_user.get("red_id"),
                    )
            identity_confirmed = bool(
                authenticated_user or login_signals.get("qr_confirmed")
            )
            if (
                ws
                and len(ws) >= 20
                and identity_confirmed
                and "passport" not in active_url
                and not _is_rednote_security_verification_url(active_url)
            ):
                try:
                    identity.observed_login_profile = dict(
                        authenticated_user or {}
                    )
                except Exception:
                    pass
                nickname = str(
                    authenticated_user.get("nickname") or ""
                ).strip()[:40]
                if not nickname:
                    try:
                        nickname = await _read_xhs_nickname(active_page)
                    except Exception:
                        pass
                # 在跳转到创作者中心之前先采集 www.rednote.com 主站 localStorage (b1/dsllt/sc)
                front_state = None
                try:
                    front_state = await capture_context_storage_state(
                        ctx, platform="rednote", filter_cookies_by_platform=True
                    )
                except Exception:
                    front_state = None
                # Best-effort SSO hop to creator.rednote.com/new/note-manager (matching 22366 frontLogin redirectTo)
                try:
                    await active_page.goto(
                        REDNOTE_CREATOR_HOME_URL,
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                    for _ in range(4):
                        cks = await ctx.cookies()
                        rn_names = {
                            c["name"]
                            for c in cks
                            if _is_rednote_cookie_domain(c.get("domain", "")) and c.get("value")
                        }
                        if rn_names & _REDNOTE_CREATOR_COOKIES:
                            break
                        await asyncio.sleep(0.6)
                except Exception:
                    pass
                try:
                    state_json = json.dumps(
                        await capture_context_storage_state(
                            ctx,
                            platform="rednote",
                            existing_state=front_state,
                            filter_cookies_by_platform=True,
                        ),
                        ensure_ascii=False,
                    )
                    logged = True
                except Exception:
                    pass
                if logged:
                    break
            await mgr.xhs_interaction.pause(0.70, 1.15)
    if not logged and security_verification_seen:
        raise RednoteSecurityVerificationRequired(
            "海外小红书要求完成设备安全验证；请保持当前海外网络与账号环境稳定，"
            "重新打开登录窗口后按页面提示验证"
        )
    if not logged:
        identity.login_abort_reason = "closed" if closed_by_user else "timeout"
    return logged, state_json, nickname


async def interactive_rednote_creator_login(
    mgr: BrowserManager,
    identity: Identity,
    timeout_seconds: int = 240,
    force_reauth: bool = False,
) -> Tuple[bool, str, str]:
    """海外小红书创作服务平台登录（``creator.rednote.com/login``，发布与笔记管理用）。"""
    from app.browser.manager import install_rednote_domain_guard
    from app.platforms.rednote.domains import CREATOR_LOGIN_URL, rednote_listener_decision

    ctx = await mgr.context_for(identity)
    identity.login_abort_reason = ""
    await install_rednote_domain_guard(ctx)
    if force_reauth:
        try:
            await ctx.clear_cookies(domain="creator.rednote.com")
            for cookie_name in _REDNOTE_CREATOR_COOKIES:
                await ctx.clear_cookies(name=cookie_name)
        except TypeError:
            await ctx.clear_cookies()
    await _open_first_environment_check(mgr, identity, ctx)
    logged = False
    closed_by_user = False
    nickname = ""
    state_json = ""
    async with mgr.visible_page(identity) as page:
        await _focus(page)
        nav_state = await _goto_login_page(
            page, CREATOR_LOGIN_URL, identity=identity, dom_wait_ms=0
        )
        if nav_state == "closed":
            identity.login_abort_reason = "closed"
            return False, "", ""
        await _focus(page)
        init_ws = await _rednote_web_session(ctx)
        deadline = asyncio.get_running_loop().time() + max(0, timeout_seconds)
        while asyncio.get_running_loop().time() < deadline:
            if page.is_closed():
                closed_by_user = True
                break
            cookies = await ctx.cookies()
            rn_cookies = [
                c for c in cookies if _is_rednote_cookie_domain(c.get("domain", ""))
            ]
            names = {c["name"] for c in rn_cookies if c.get("value")}
            ws = next(
                (c.get("value", "") for c in rn_cookies if c["name"] == "web_session"),
                "",
            )
            cur_url = str(getattr(page, "url", "") or "")
            decision = rednote_listener_decision(cur_url)
            on_creator = (
                "creator.rednote.com" in cur_url.lower()
                and "/login" not in cur_url.lower()
            )
            if (
                (names & _REDNOTE_CREATOR_COOKIES)
                or (isinstance(decision, dict) and decision.get("login"))
                or (on_creator and ws and len(ws) >= 20)
            ):
                try:
                    state_json = json.dumps(
                        await capture_context_storage_state(
                            ctx, platform="rednote", filter_cookies_by_platform=True
                        ),
                        ensure_ascii=False,
                    )
                    logged = True
                except Exception:
                    pass
                if logged:
                    try:
                        nickname = await _read_xhs_nickname(page)
                    except Exception:
                        pass
                    break
            await mgr.xhs_interaction.pause(0.70, 1.15)
    if not logged:
        identity.login_abort_reason = "closed" if closed_by_user else "timeout"
    return logged, state_json, nickname
