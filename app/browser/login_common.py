"""交互式浏览器登录公共焦点控制、慢代理导航、首次环境自检页与昵称读取辅助。"""
from __future__ import annotations

import asyncio
import logging

from app.browser.identity import Identity
from app.browser.manager import BrowserManager


_LOG = logging.getLogger(__name__)


# 登录后才会出现的 Cookie(用于判断是否已登录)
_LOGIN_COOKIES = {"sessionid", "sessionid_ss", "sid_tt"}

# 海外及重型 SPA 平台在慢代理下首屏脚本下载常超过 45 秒，
# 交互式登录采用 commit 阶段返回 + 非致命 DOMContentLoaded 宽限等待，
# 避免页面正在缓慢渲染时直接抛出 TimeoutError 并关闭窗口。
_SLOW_NAV_PLATFORMS = {"youtube", "tiktok", "instagram", "twitter", "facebook", "rednote"}


def _default_login_commit_timeout_ms(identity: Identity | None) -> int:
    if identity is None:
        return 90_000
    platform = str(getattr(identity, "platform", "") or "").strip().lower()
    backend = str(getattr(identity, "browser_backend", "") or "").strip().lower()
    has_proxy = bool(str(getattr(identity, "proxy", "") or "").strip())
    if has_proxy or backend == "bitbrowser" or platform in _SLOW_NAV_PLATFORMS:
        return 120_000
    return 90_000


def _is_page_closed(page) -> bool:
    try:
        return bool(page.is_closed())
    except Exception:
        return True


def _is_target_closed_exc(page, exc: Exception) -> bool:
    if _is_page_closed(page):
        return True
    name = type(exc).__name__
    low = str(exc or "").lower()
    return name == "TargetClosedError" or any(
        tok in low
        for tok in (
            "target page, context or browser has been closed",
            "browser has been closed",
            "context has been closed",
        )
    )


def _is_playwright_timeout_exc(exc: Exception) -> bool:
    """区分 Playwright 客户端等待超时与 Chromium 底层 net::ERR_TIMED_OUT。"""
    if isinstance(exc, asyncio.TimeoutError):
        return True
    name = type(exc).__name__
    low = str(exc or "").lower()
    return name == "TimeoutError" or ("timeout" in low and "exceeded" in low)


def _has_committed_url(page) -> bool:
    try:
        cur = str(getattr(page, "url", "") or "").strip().lower()
    except Exception:
        return False
    if not cur or cur == "about:blank":
        return False
    return not cur.startswith(("chrome-error://", "edge-error://", "about:"))


async def _goto_login_page(
    page,
    url: str,
    *,
    identity: Identity | None = None,
    commit_timeout_ms: int | None = None,
    dom_wait_ms: int = 15_000,
    focus: bool = True,
) -> str:
    """面向慢代理的交互式页面导航，不在 DOMContentLoaded 慢加载阶段误杀窗口。

    返回值：
    - ``"ready"``：已 commit 且在 ``dom_wait_ms`` 内完成了 ``domcontentloaded``。
    - ``"committed"``：已拿到响应头并开始渲染（页面仍在慢速下载脚本/资源），
      调用方应直接进入交互等待循环而不是关闭浏览器窗口。
    - ``"closed"``：加载过程中用户主动关闭了标签页/窗口。
    """
    nav_timeout = (
        int(commit_timeout_ms)
        if commit_timeout_ms is not None
        else _default_login_commit_timeout_ms(identity)
    )
    try:
        await page.goto(url, wait_until="commit", timeout=nav_timeout)
    except Exception as exc:
        if _is_target_closed_exc(page, exc):
            return "closed"
        low = str(exc or "").lower()
        if (_is_playwright_timeout_exc(exc) or "err_aborted" in low) and _has_committed_url(page):
            _LOG.info(
                "交互页面导航在慢代理下已跳转至 %s（%s），保留可见窗口继续等待",
                getattr(page, "url", ""),
                type(exc).__name__,
            )
            return "committed"
        raise

    if focus:
        await _focus(page)
    if dom_wait_ms <= 0:
        return "committed"

    wait_load = getattr(page, "wait_for_load_state", None)
    if not callable(wait_load):
        return "ready"
    try:
        await wait_load("domcontentloaded", timeout=int(dom_wait_ms))
        return "ready"
    except Exception as exc:
        if _is_target_closed_exc(page, exc):
            return "closed"
        if _is_playwright_timeout_exc(exc) or _has_committed_url(page):
            _LOG.info(
                "交互页面已开始加载但 DOMContentLoaded 超过 %dms（%s），保留可见窗口继续等待",
                int(dom_wait_ms),
                url,
            )
            return "committed"
        raise


async def _focus(page):
    """把扫码窗口提到前台(否则有头浏览器常开在其它窗口后面)。"""
    try:
        await page.bring_to_front()
    except Exception:
        pass


async def _open_first_environment_check(
        mgr: BrowserManager, identity: Identity, ctx) -> None:
    """Best-effort first-run diagnostic; never block the platform login flow."""
    opener = getattr(mgr, "open_environment_check", None)
    if not callable(opener):
        return
    try:
        await opener(identity, context=ctx)
    except Exception as exc:
        _LOG.warning("Fingerprint environment check page failed to open: %r", exc)


async def _reuse_or_create_login_page(ctx):
    """兼容旧调用：复用持久 Context 的空白页，否则创建一个新页。"""
    for candidate in ctx.pages:
        try:
            if candidate.url == "about:blank" and not candidate.is_closed():
                return candidate
        except Exception:
            continue
    return await ctx.new_page()


async def _read_ks_nickname(page) -> str:
    for sel in ('.profile-user-name', '[class*="user-name"]', '[class*="userName"]',
                '.user-name', 'span.name'):
        try:
            t = await page.inner_text(sel, timeout=1500)
            if t and t.strip():
                return t.strip()[:40]
        except Exception:
            continue
    return ""


async def _read_xhs_nickname(page) -> str:
    for sel in ('.user .name', '.reds-avatar + * .name', 'span.name'):
        try:
            t = await page.inner_text(sel, timeout=1500)
            if t and t.strip():
                return t.strip()[:40]
        except Exception:
            continue
    return ""


async def _read_nickname(page) -> str:
    # 新版抖音会把登录用户写进 localStorage；优先读它，避免三个 DOM 选择器
    # 逐个超时（旧实现最坏会额外等待 4.5 秒）。
    try:
        nickname = await page.evaluate(
            """() => {
              for (const store of [window.localStorage, window.sessionStorage]) {
                for (const key of ['user_info', 'userInfo', 'user_info_passport']) {
                  try {
                    const raw = store.getItem(key);
                    if (!raw) continue;
                    let value = JSON.parse(raw);
                    if (typeof value === 'string') value = JSON.parse(value);
                    const name = value && (value.nickname || value.name);
                    if (name) return String(name).trim().slice(0, 40);
                  } catch (_) {}
                }
              }
              return '';
            }"""
        )
        if nickname and str(nickname).strip():
            return str(nickname).strip()[:40]
    except Exception:
        pass

    for sel in ('[data-e2e="user-info-nickname"]', 'span.nickname',
                '[data-e2e="live-avatar"] + * span'):
        try:
            t = await page.inner_text(sel, timeout=600)
            if t and t.strip():
                return t.strip()[:40]
        except Exception:
            continue
    return ""
