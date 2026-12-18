"""小红书主站与创作服务平台交互式扫码及安全验证登录流程。"""
from __future__ import annotations

from typing import Tuple
from urllib.parse import parse_qs, urlparse
import asyncio
import json

from app.browser.identity import Identity
from app.browser.login_common import (
    _LOG,
    _focus,
    _goto_login_page,
    _open_first_environment_check,
    _read_xhs_nickname,
)
from app.browser.manager import BrowserManager
from app.browser.storage_state import capture_context_storage_state


# 创作服务平台登录后才会写入的 Cookie(发布需要)
_XHS_CREATOR_SESSION_COOKIES = {
    "galaxy_creator_session_id",
    "access-token-creator.xiaohongshu.com",
    "customer-sso-sid",
    "x-user-id-creator.xiaohongshu.com",
}
_XHS_CREATOR_COOKIES = _XHS_CREATOR_SESSION_COOKIES | {"customerClientId"}

_XHS_CREATOR_IDENTITY_APIS = (
    "/api/galaxy/user/info",
    "/api/galaxy/v2/user/info",
    "/api/galaxy/creator/home/personal_info",
)
_XHS_CREATOR_AUTH_APIS = _XHS_CREATOR_IDENTITY_APIS + (
    "/api/galaxy/v2/creator/note/user/posted",
    "/api/galaxy/creator/note/user/posted",
    "/api/galaxy/creator/home/info",
    "/api/galaxy/creator/home/index",
    "/api/galaxy/creator/home/latest_note",
    "/api/galaxy/creator/datacenter/account/base",
    "/api/galaxy/creator/datacenter/note/list",
)
_XHS_CREATOR_USER_FIELDS = (
    "user_id", "userId", "id", "red_id", "redId", "red_num", "redNumber",
    "userName", "nickname", "nick_name", "nickName", "name",
    "userImage", "avatar", "head_img", "headPhoto", "image", "images",
    "fans_count", "fansCount", "fans", "fansNum", "follower_count", "followerCount",
    "follow_count", "followCount", "follows", "following_count", "followingCount",
    "faved_count", "favedCount", "interaction_count", "interactionCount",
    "liked_count", "likedCount", "liked", "total_favorited",
    "note_count", "noteCount", "notesCount", "posted", "publishNoteCount", "posted_count",
)
_XHS_CREATOR_FANS_KEYS = ("fans_count", "fansCount", "fans", "fansNum", "follower_count", "followerCount")
_XHS_CREATOR_NOTES_KEYS = ("note_count", "noteCount", "notesCount", "publishNoteCount", "posted_count")


def _xhs_creator_login_response_handler(creator_auth: dict):
    async def on_response(response):
        try:
            parsed = urlparse(str(response.url or ""))
            host = (parsed.hostname or "").lower()
            if host not in {"creator.xiaohongshu.com", "customer.xiaohongshu.com"}:
                return
            if int(response.status) != 200:
                return
            path = parsed.path.rstrip("/").lower()
            is_known_auth_api = path in _XHS_CREATOR_AUTH_APIS
            is_galaxy_note_api = path.startswith("/api/galaxy/") and any(
                tok in path for tok in ("note", "personal_info", "home/", "user/info")
            )
            if not (is_known_auth_api or is_galaxy_note_api):
                return
            payload = await response.json()
            if not isinstance(payload, dict):
                return
            if payload.get("success") is False:
                return
            if payload.get("code") in (-100, -101, -104, 401, 403):
                return
            data = payload.get("data")
            if not isinstance(data, dict):
                return
            sources = [data]
            for nested_key in ("personal_info", "personalInfo", "user_info", "userInfo", "base_info", "baseInfo"):
                nested = data.get(nested_key)
                if isinstance(nested, dict):
                    sources.append(nested)
            has_identity = False
            for src in sources:
                for key in _XHS_CREATOR_USER_FIELDS:
                    val = src.get(key)
                    if val not in (None, "") and not isinstance(val, (list, dict)):
                        creator_auth[key] = val
                        if key in ("user_id", "userId", "red_id", "redId", "userName", "nickname", "nick_name", "nickName", "name"):
                            has_identity = True
            tags_total = None
            raw_tags = data.get("tags")
            if isinstance(raw_tags, list):
                for tag in raw_tags:
                    if not isinstance(tag, dict):
                        continue
                    tid = str(tag.get("id") or "")
                    tname = str(tag.get("name") or "")
                    if tid == "special.note_time_desc" or tname in ("所有笔记", "全部笔记"):
                        if tag.get("notes_count") not in (None, ""):
                            try:
                                tags_total = int(tag.get("notes_count"))
                            except (TypeError, ValueError):
                                tags_total = None
                        break
            if tags_total is not None:
                if tags_total >= int(creator_auth.get("note_count") or 0):
                    creator_auth["note_count"] = tags_total
                creator_auth["_notes_seen"] = True
            for list_key in ("notes", "note_infos", "noteList", "noteInfos", "list", "items"):
                arr = data.get(list_key)
                if not isinstance(arr, list):
                    continue
                if arr and isinstance(arr[0], dict) and not any(
                    k in arr[0] for k in ("noteId", "note_id", "id", "display_title", "title")
                ):
                    continue
                raw_total = (
                    data.get("total")
                    if data.get("total") not in (None, "")
                    else data.get("totalCount")
                    if data.get("totalCount") not in (None, "")
                    else data.get("total_count")
                    if data.get("total_count") not in (None, "")
                    else data.get("count")
                )
                try:
                    cnt = int(raw_total) if raw_total not in (None, "") else len(arr)
                except (TypeError, ValueError):
                    cnt = len(arr)
                if cnt >= int(creator_auth.get("note_count") or 0):
                    creator_auth["note_count"] = cnt
                if tags_total is not None or raw_total not in (None, "") or len(arr) > 0 or "/v2/creator/note/user/posted" in path:
                    creator_auth["_notes_seen"] = True
                break
            if path in _XHS_CREATOR_IDENTITY_APIS:
                if has_identity or payload.get("code") == 0:
                    creator_auth["_creator_ok"] = True
                if "personal_info" in path:
                    creator_auth["_personal_info_seen"] = True
            elif is_known_auth_api and (payload.get("code") in (0, None) or payload.get("success") is True):
                creator_auth["_creator_ok"] = True
        except Exception:
            return
    return on_response


_XHS_CREATOR_HOME_STATS_JS = """() => {
  try {
    const parseNum = (raw) => {
      const s = String(raw || '').replace(/,/g, '').replace(/\\+/g, '').trim();
      if (!s) return null;
      const m = s.match(/^(\\d+(?:\\.\\d+)?)\\s*([万wW])?$/);
      if (!m) return null;
      const n = parseFloat(m[1]);
      if (!Number.isFinite(n)) return null;
      return Math.round(m[2] ? n * 10000 : n);
    };
    const txt = (document.body && document.body.innerText) || '';
    const out = {};
    const mFollow = txt.match(/(\\d[\\d,.]*(?:\\.\\d+)?\\s*[万wW]?)\\s*关注数/);
    const mFans = txt.match(/(\\d[\\d,.]*(?:\\.\\d+)?\\s*[万wW]?)\\s*粉丝数/);
    const mFav = txt.match(/(\\d[\\d,.]*(?:\\.\\d+)?\\s*[万wW]?)\\s*获赞与收藏/);
    if (mFollow) { const v = parseNum(mFollow[1]); if (v !== null) out.follow_count = v; }
    if (mFans) { const v = parseNum(mFans[1]); if (v !== null) out.fans_count = v; }
    if (mFav) { const v = parseNum(mFav[1]); if (v !== null) out.faved_count = v; }
    return out;
  } catch (_) {
    return {};
  }
}"""


_XHS_NOTE_MANAGER_COUNT_JS = """() => {
  try {
    const txt = (document.body && document.body.innerText) || '';
    for (const re of [
      /所有笔记\\s*[\\(（]?\\s*(\\d+)\\s*[\\)）]?/,
      /全部笔记\\s*[\\(（]?\\s*(\\d+)\\s*[\\)）]?/,
      /已发布\\s*[\\(（]?\\s*(\\d+)\\s*[\\)）]?/,
      /共\\s*(\\d+)\\s*篇笔记/,
    ]) {
      const m = txt.match(re);
      if (m) {
        const n = parseInt(m[1], 10);
        if (Number.isFinite(n) && n >= 0) return n;
      }
    }
    return null;
  } catch (_) {
    return null;
  }
}"""


async def _read_xhs_creator_home_stats(target_page) -> dict:
    try:
        value = await target_page.evaluate(_XHS_CREATOR_HOME_STATS_JS)
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


async def _read_xhs_note_manager_count(target_page) -> int | None:
    try:
        value = await target_page.evaluate(_XHS_NOTE_MANAGER_COUNT_JS)
    except Exception:
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    return None


def _creator_has_fans_stats(creator_auth: dict) -> bool:
    return bool(creator_auth.get("_personal_info_seen")) or any(
        creator_auth.get(k) not in (None, "") for k in _XHS_CREATOR_FANS_KEYS
    )


def _creator_has_note_stats(creator_auth: dict) -> bool:
    return bool(creator_auth.get("_notes_seen")) or any(
        int(creator_auth.get(k) or 0) > 0 for k in _XHS_CREATOR_NOTES_KEYS
    )


async def _collect_xhs_creator_stats(target_page, creator_auth: dict) -> None:
    """在已登录的创作者中心页面补齐粉丝/关注/获赞与作品数（纯浏览器同源，无额外裸 HTTP）。"""
    if target_page is None or target_page.is_closed():
        return
    try:
        # 1) 在 /new/home 等待 personal_info 落定或从页面 DOM 读取粉丝/关注/获赞
        for _ in range(6):
            if target_page.is_closed():
                return
            if _creator_has_fans_stats(creator_auth):
                break
            dom_stats = await _read_xhs_creator_home_stats(target_page)
            if dom_stats:
                for k, v in dom_stats.items():
                    if creator_auth.get(k) in (None, ""):
                        creator_auth[k] = v
                if "fans_count" in dom_stats:
                    break
            await asyncio.sleep(0.45)
        if not any(creator_auth.get(k) not in (None, "") for k in _XHS_CREATOR_FANS_KEYS):
            dom_stats = await _read_xhs_creator_home_stats(target_page)
            for k, v in dom_stats.items():
                if creator_auth.get(k) in (None, ""):
                    creator_auth[k] = v
        # 2) 若首页接口未返回作品总数，顺带打开「笔记管理」读已发布总数（耗时约 1~2s）
        if not _creator_has_note_stats(creator_auth) and not target_page.is_closed():
            cur_url = str(getattr(target_page, "url", "") or "").lower()
            if "creator.xiaohongshu.com" in cur_url and "/login" not in cur_url and "passport" not in cur_url:
                await target_page.goto(
                    "https://creator.xiaohongshu.com/new/note-manager",
                    wait_until="domcontentloaded",
                    timeout=10000,
                )
                for _ in range(6):
                    if target_page.is_closed():
                        return
                    if _creator_has_note_stats(creator_auth):
                        break
                    dom_cnt = await _read_xhs_note_manager_count(target_page)
                    if dom_cnt is not None:
                        creator_auth["note_count"] = max(int(creator_auth.get("note_count") or 0), dom_cnt)
                        creator_auth["_notes_seen"] = True
                        break
                    await asyncio.sleep(0.45)
    except Exception:
        pass


_XHS_CREATOR_PAGE_PROBE_JS = """async () => {
  try {
    const host = (window.location.hostname || '').toLowerCase();
    const path = (window.location.pathname || '').toLowerCase();
    if (host !== 'creator.xiaohongshu.com') return null;
    if (path === '/login' || path.startsWith('/login/')) return null;
    if (document.readyState === 'loading') return null;
    const isVis = el => {
      if (!el) return false;
      const st = window.getComputedStyle(el);
      if (!st || st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      return r.width > 40 && r.height > 20;
    };
    for (const sel of ['.login-box-container', '.login-container', 'input[placeholder*="手机号"]', 'input[placeholder*="验证码"]']) {
      for (const el of document.querySelectorAll(sel)) {
        if (isVis(el)) return null;
      }
    }
    try {
      const resp = await fetch('/api/galaxy/user/info', { credentials: 'include' });
      if (resp && resp.ok) {
        const body = await resp.json();
        if (body && typeof body === 'object' && body.success !== false
            && ![-100, -101, -104, 401, 403].includes(body.code)
            && body.data && typeof body.data === 'object') {
          const d = body.data;
          const uid = d.userId || d.user_id || d.redId || d.red_id || '';
          const name = d.userName || d.nickname || d.nick_name || d.nickName || d.name || '';
          if (uid || name || body.code === 0) {
            return { ...d, _creator_ok: true, _source: 'api' };
          }
        }
      }
    } catch (_) {}

    const out = { _creator_ok: false, _dom_logged_in: false, _source: 'dom' };
    try {
      for (const key of ['USER_INFO_FOR_BIZ', 'USER_INFO', 'user_info', 'userInfo']) {
        const raw = window.localStorage.getItem(key);
        if (!raw) continue;
        let obj = JSON.parse(raw);
        if (typeof obj === 'string') obj = JSON.parse(obj);
        if (!obj || typeof obj !== 'object') continue;
        const inner = (obj.data && typeof obj.data === 'object') ? obj.data : obj;
        const uid = inner.userId || inner.user_id || inner.redId || inner.red_id || '';
        const name = inner.userName || inner.nickname || inner.nick_name || inner.nickName || inner.name || '';
        if (uid) out.userId = String(uid);
        if (inner.redId || inner.red_id) out.redId = String(inner.redId || inner.red_id);
        if (name) out.userName = String(name);
        if (uid || name) break;
      }
    } catch (_) {}
    const txt = (document.body && document.body.innerText) || '';
    const hasCreatorNav = (
      txt.includes('发布笔记') ||
      txt.includes('笔记管理') ||
      txt.includes('数据看板') ||
      txt.includes('创作服务平台') ||
      txt.includes('粉丝数据')
    );
    const hasLoginPrompt = (
      txt.includes('短信登录') ||
      txt.includes('手机号登录') ||
      txt.includes('扫码登录') ||
      txt.includes('获取验证码')
    );
    if (hasCreatorNav && !hasLoginPrompt) {
      out._dom_logged_in = true;
      return out;
    }
    return null;
  } catch (_) {
    return null;
  }
}"""


async def _probe_xhs_creator_page(target_page) -> dict:
    try:
        value = await target_page.evaluate(_XHS_CREATOR_PAGE_PROBE_JS)
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


class XhsSecurityVerificationRequired(RuntimeError):
    """小红书将当前登录导航到了设备安全验证页。"""


def _is_xhs_security_verification_url(url: str) -> bool:
    """识别小红书设备验证页和已知的 IP/账号风险错误页。"""
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if host != "xiaohongshu.com" and not host.endswith(".xiaohongshu.com"):
        return False
    path = parsed.path.rstrip("/").lower()
    if path in {"/website-login/captcha", "/website-login/error"} or "redcaptcha" in path:
        return True
    err_codes = set(parse_qs(parsed.query).get("error_code", []))
    return bool(err_codes & {"300011", "300012", "300013", "300015"})


async def _xhs_web_session(ctx) -> str:
    """取当前 web_session cookie 值；游客态也可能存在且发生轮换。"""
    try:
        for c in await ctx.cookies():
            if c["name"] == "web_session":
                return c.get("value", "") or ""
    except Exception:
        pass
    return ""


_XHS_USER_ME_API = "/api/sns/web/v2/user/me"


_XHS_QRCODE_STATUS_API = "/api/sns/web/v1/login/qrcode/status"


_XHS_IDENTITY_RECHECK_DELAY_SECONDS = 6.5


_XHS_PAGE_IDENTITY_POLL_SECONDS = 2.0


_XHS_PAGE_IDENTITY_JS = """() => {
  try {
    const marker = 'window.__INITIAL_STATE__=';
    let state = window.__INITIAL_STATE__;
    if (!state || !Object.keys(state).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          state = (new Function(
            'return (' + text.slice(at + marker.length) + ')'))();
        } catch (_) { state = null; }
        break;
      }
    }
    const unwrap = (input) => {
      let value = input;
      for (let i = 0; i < 3 && value && typeof value === 'object'; i++) {
        if (value._rawValue !== undefined) value = value._rawValue;
        else if (value._value !== undefined) value = value._value;
        else break;
      }
      return value;
    };
    const root = unwrap((state || {}).user) || {};
    const candidates = [
      root.userInfo, root.loginUser, root.currentUser, root.me,
      root.userPageData, root.info
    ];
    for (let candidate of candidates) {
      candidate = unwrap(candidate);
      if (!candidate || typeof candidate !== 'object') continue;
      const basic = unwrap(candidate.basicInfo || candidate.basic_info) || {};
      const userId = candidate.userId || candidate.user_id ||
        basic.userId || basic.user_id || '';
      const redId = candidate.redId || candidate.red_id ||
        basic.redId || basic.red_id || '';
      if (!userId && !redId) continue;
      return {
        user_id: String(userId || ''),
        red_id: String(redId || ''),
        nickname: String(candidate.nickname || candidate.nickName ||
          basic.nickname || basic.nickName || ''),
        guest: candidate.guest === true
      };
    }
    return null;
  } catch (_) { return null; }
}"""


async def _xhs_page_identity(page) -> dict:
    try:
        value = await page.evaluate(_XHS_PAGE_IDENTITY_JS)
    except Exception:
        return {}
    if not isinstance(value, dict) or value.get("guest") is True:
        return {}
    if not (value.get("user_id") or value.get("red_id")):
        return {}
    return value


_XHS_LOGIN_MODAL_OPEN_JS = """() => {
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
      '.reds-modal-open .reds-modal'
    ];
    for (const sel of sels) {
      for (const el of document.querySelectorAll(sel)) {
        if (isVis(el)) return true;
      }
    }
    for (const dlg of document.querySelectorAll('div[role="dialog"]')) {
      if (!isVis(dlg)) continue;
      const t = dlg.innerText || '';
      if (
        t.includes('手机号登录') ||
        t.includes('扫码登录') ||
        t.includes('获取验证码') ||
        t.includes('使用手机号或扫码登录') ||
        t.includes('小红书如何扫码')
      ) {
        return true;
      }
    }
  } catch (_) {}
  return false;
}"""


async def _is_xhs_login_modal_open(target_page) -> bool:
    try:
        return bool(await target_page.evaluate(_XHS_LOGIN_MODAL_OPEN_JS))
    except Exception:
        return False


def _has_oauth_flow_page(pages: list) -> bool:
    """第三方 OAuth 授权弹窗（微信/QQ/Apple/Google 等）打开期间，禁止刷新主站登录页。"""
    oauth_markers = (
        "open.weixin.qq.com",
        "graph.qq.com",
        "api.weibo.com",
        "appleid.apple.com",
        "accounts.google.com",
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


def _xhs_login_response_handler(
        authenticated_user: dict, login_signals: dict | None = None):
    async def on_response(response):
        try:
            parsed = urlparse(str(response.url or ""))
            host = (parsed.hostname or "").lower()
            if not (host == "xiaohongshu.com"
                    or host.endswith(".xiaohongshu.com")):
                return
            if int(response.status) != 200:
                return
            payload = await response.json()
            path = parsed.path.rstrip("/").lower()
            if path == _XHS_QRCODE_STATUS_API:
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, dict):
                    data = payload if isinstance(payload, dict) else {}
                code_status = data.get("codeStatus", data.get("code_status"))
                try:
                    code_status = int(code_status)
                except (TypeError, ValueError):
                    code_status = -1
                # Current XHS web client maps 0=waiting, 1=scanned,
                # 2=login completed, 3=expired and emits onLogin for status 2.
                if code_status == 2 and login_signals is not None:
                    login_signals["qr_confirmed"] = True
                    _LOG.info("XHS QR login confirmed by qrcode/status")
                return
            if path != _XHS_USER_ME_API:
                return
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                return
            if data.get("guest") is True:
                if login_signals is not None:
                    login_signals["guest_me_seq"] = int(login_signals.get("guest_me_seq") or 0) + 1
                return
            if not (data.get("user_id") or data.get("red_id")):
                return
            authenticated_user.update(data)
        except Exception:
            return
    return on_response


async def interactive_xhs_login(mgr: BrowserManager, identity: Identity,
                                timeout_seconds: int = 180,
                                force_reauth: bool = False,
                                status_callback=None,
                                ) -> Tuple[bool, str, str]:
    """小红书扫码登录。打开真实窗口让用户扫码,落地登录态。
    返回 (是否成功, storage_state_json, nickname)。

    判定登录:必须同时观察到有效 web_session，以及主站 user/me 返回非游客用户身份。
    游客态 web_session 和登录弹窗 Cookie 都可能在扫码前生成或轮换，不能单独作为
    成功信号。用户中途关掉窗口则视为未登录。"""
    ctx = await mgr.context_for(identity)
    identity.login_abort_reason = ""
    identity.xhs_creator_sso_synced = False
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
    on_response = _xhs_login_response_handler(
        authenticated_user, login_signals)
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
        # A user may open the homepage manually in a second tab after the first
        # clean-Profile navigation receives device verification.  Follow that
        # real tab instead of keeping the login task pinned to the captcha tab.
        for candidate in reversed(context_pages(fallback)):
            try:
                current = str(candidate.url or "")
                parsed = urlparse(current)
                host = (parsed.hostname or "").lower()
                if host != "xiaohongshu.com" and not host.endswith(
                        ".xiaohongshu.com"):
                    continue
                if _is_xhs_security_verification_url(current):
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
    last_rechecked_session = ""
    next_identity_recheck_at = 0.0
    next_page_identity_poll_at = 0.0
    async with mgr.visible_page(identity) as page:
        await _focus(page)
        observe(page)
        context_on = getattr(ctx, "on", None)
        if callable(context_on):
            try:
                context_on("page", observe)
            except Exception:
                pass
        # 从官网首页进入登录流程。直接访问 /explore 会让全新隔离 profile
        # 更容易被重定向到 website-login/captcha 的设备安全验证页。
        nav_state = await _goto_login_page(
            page, "https://www.xiaohongshu.com/", identity=identity
        )
        if nav_state == "closed":
            identity.login_abort_reason = "closed"
            return False, "", ""
        # 等待首屏 SSR hydration 与初始游客 user/me Cookie 落定，把初始游客 web_session 记入忽略集合，
        # 严防刚弹出登录窗口就被误判成“新登录会话”而触发 page.reload() 把弹窗刷没。
        await mgr.xhs_interaction.pause(0.8, 1.2)
        if not authenticated_user:
            init_page_user = await _xhs_page_identity(page)
            if init_page_user:
                authenticated_user.update(init_page_user)
        security_verification_seen = _is_xhs_security_verification_url(page.url)
        initial_ws = await _xhs_web_session(ctx)
        known_guest_sessions: set[str] = set()
        if initial_ws and not authenticated_user:
            known_guest_sessions.add(initial_ws)
            last_rechecked_session = initial_ws
        last_handled_guest_seq = int(login_signals.get("guest_me_seq") or 0)
        pending_ws_value = ""
        pending_ws_changed_at = 0.0
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, timeout_seconds)
        while loop.time() < deadline:
            if page.is_closed():                  # 没登录就关了窗口 -> 视为未登录
                closed_by_user = True
                break
            all_pages = context_pages(page)
            for candidate in all_pages:
                observe(candidate)
            security_verification_seen = (
                security_verification_seen
                or _is_xhs_security_verification_url(page.url)
            )
            if security_verification_seen and not security_notified:
                security_notified = True
                _LOG.info("XHS device verification detected: %s", page.url)
                await report_status(str(page.url or ""))
            active_page = usable_page(page)
            active_url = str(getattr(active_page, "url", "") or "")
            # Device verification is an explicit platform decision.  Keep the
            # visible page available for the account owner, but never navigate
            # around it or issue automated recovery retries.
            if (security_notified and not security_cleared_notified
                    and not _is_xhs_security_verification_url(active_url)
                    and "xiaohongshu.com" in active_url.lower()
                    and "passport" not in active_url.lower()):
                security_cleared_notified = True
                await report_status(active_url)
            ws = await _xhs_web_session(ctx)
            cur_guest_seq = int(login_signals.get("guest_me_seq") or 0)
            if cur_guest_seq != last_handled_guest_seq:
                last_handled_guest_seq = cur_guest_seq
                if ws and not authenticated_user and not login_signals.get("qr_confirmed"):
                    known_guest_sessions.add(ws)
                    last_rechecked_session = ws
                    pending_ws_value = ""
            if ws and len(ws) >= 20 and ws not in known_guest_sessions and ws != last_rechecked_session:
                if ws != pending_ws_value:
                    pending_ws_value = ws
                    pending_ws_changed_at = loop.time()
            # 仅当全新非游客 web_session 稳定超过 8s、且当前没有打开登录弹窗或第三方 OAuth 弹窗时，
            # 才允许执行单次兜底刷新，优先让小红书前端自行完成扫码回调与 b1/websectiga/sec_poison_id 初始化，
            # 并彻底杜绝用户正在扫码或输入验证码时登录弹窗被自动刷新消失。
            if (pending_ws_value and ws == pending_ws_value
                    and not authenticated_user
                    and not login_signals.get("qr_confirmed")
                    and (loop.time() - pending_ws_changed_at) >= max(8.0, _XHS_IDENTITY_RECHECK_DELAY_SECONDS)
                    and loop.time() >= next_identity_recheck_at
                    and "xiaohongshu.com" in active_url.lower()
                    and "passport" not in active_url.lower()
                    and not _is_xhs_security_verification_url(active_url)
                    and not _has_oauth_flow_page(all_pages)):
                if await _is_xhs_login_modal_open(active_page):
                    known_guest_sessions.add(ws)
                    last_rechecked_session = ws
                    pending_ws_value = ""
                else:
                    last_rechecked_session = ws
                    pending_ws_value = ""
                    next_identity_recheck_at = (
                        loop.time() + max(8.0, _XHS_IDENTITY_RECHECK_DELAY_SECONDS))
                    try:
                        _LOG.info(
                            "XHS web_session changed after modal closed; reloading once to verify identity")
                        await active_page.reload(
                            wait_until="domcontentloaded", timeout=30000)
                        active_url = str(active_page.url or "")
                    except Exception as exc:
                        _LOG.warning("XHS identity recheck reload failed: %r", exc)
            # Some successful QR flows update the page's reactive current-user
            # state but neither rotate web_session nor emit another user/me
            # request.  Read only the dedicated current-user branch from the
            # page state; requiring user_id/red_id avoids treating feed authors
            # or a guest web_session as the logged-in account.
            if (not authenticated_user
                    and loop.time() >= next_page_identity_poll_at
                    and "xiaohongshu.com" in active_url.lower()
                    and "passport" not in active_url.lower()
                    and not _is_xhs_security_verification_url(active_url)):
                next_page_identity_poll_at = (
                    loop.time() + _XHS_PAGE_IDENTITY_POLL_SECONDS)
                page_user = await _xhs_page_identity(active_page)
                if page_user:
                    authenticated_user.update(page_user)
                    _LOG.info(
                        "XHS authenticated identity found in page state: %s",
                        page_user.get("user_id") or page_user.get("red_id"))
            # Cookie 只作必要条件；user/me 的非游客身份才是授权完成证据。
            identity_confirmed = bool(
                authenticated_user or login_signals.get("qr_confirmed"))
            if (ws and len(ws) >= 20 and identity_confirmed
                    and "passport" not in active_url
                    and not _is_xhs_security_verification_url(active_url)):
                # 等待登录后前端写入 b1 / websectiga / sec_poison_id 与 localStorage 落盘
                await mgr.xhs_interaction.pause(1.3, 2.2)
                try:
                    identity.observed_login_profile = dict(
                        authenticated_user or {})
                except Exception:
                    pass
                nickname = str(
                    authenticated_user.get("nickname") or "").strip()[:40]
                if not nickname:
                    try:
                        nickname = await _read_xhs_nickname(active_page)
                    except Exception:
                        pass
                front_url = active_url or "https://www.xiaohongshu.com/"
                front_state = None
                try:
                    front_state = await capture_context_storage_state(ctx, platform="xhs")
                except Exception:
                    front_state = None
                # 小红书主站登录后可直接从「创作中心」免扫码进入 creator.xiaohongshu.com；
                # 顺带执行一次同上下文 SSO 同步，落地创作者会话 Cookie 与 localStorage，
                # 让用户一次扫码即可同时采集与发布，无需二次登录创作者中心。
                creator_sso_ok = False
                creator_sso_auth: dict = {}
                creator_on_resp = _xhs_creator_login_response_handler(creator_sso_auth)
                creator_entry_url = "https://creator.xiaohongshu.com/new/home"
                try:
                    found_href = await active_page.evaluate(
                        """() => {
                          try {
                            for (const a of document.querySelectorAll('a[href*="creator.xiaohongshu.com"]')) {
                              const href = String(a.href || '').trim();
                              if (!href) continue;
                              const low = href.toLowerCase();
                              if (low.includes('logout') || low.includes('/login')) continue;
                              return href;
                            }
                          } catch (_) {}
                          return '';
                        }"""
                    )
                    if (
                        isinstance(found_href, str)
                        and "creator.xiaohongshu.com" in found_href.lower()
                        and any(
                            tok in found_href.lower()
                            for tok in ("/new/home", "source=official", "creator.xiaohongshu.com/?", "creator.xiaohongshu.com/")
                        )
                        and not any(tok in found_href.lower() for tok in ("/publish", "/activity", "/help"))
                    ):
                        creator_entry_url = found_href
                except Exception:
                    pass
                try:
                    active_page.on("response", creator_on_resp)
                except Exception:
                    pass
                try:
                    await active_page.goto(
                        creator_entry_url,
                        wait_until="domcontentloaded",
                        timeout=15000,
                        referer=front_url,
                    )
                    sso_start = loop.time()
                    sso_probed = False
                    for _ in range(9):
                        if active_page.is_closed():
                            break
                        cur_creator_url = str(getattr(active_page, "url", "") or "")
                        parsed_c = urlparse(cur_creator_url)
                        c_host = (parsed_c.hostname or "").lower()
                        c_path = parsed_c.path.rstrip("/").lower()
                        if (
                            c_path == "/login"
                            or c_path.startswith("/login/")
                            or "passport" in cur_creator_url.lower()
                            or _is_xhs_security_verification_url(cur_creator_url)
                        ):
                            break
                        cks = await ctx.cookies()
                        ck_names = {c.get("name") for c in cks if c.get("value")}
                        if creator_sso_auth.get("_creator_ok") or (ck_names & _XHS_CREATOR_SESSION_COOKIES):
                            creator_sso_ok = True
                            break
                        if (
                            c_host == "creator.xiaohongshu.com"
                            and not sso_probed
                            and (loop.time() - sso_start) >= 2.2
                        ):
                            sso_probed = True
                            probed = await _probe_xhs_creator_page(active_page)
                            if probed and (probed.get("_creator_ok") or probed.get("_dom_logged_in")):
                                creator_sso_ok = True
                                break
                        await asyncio.sleep(0.6)
                    if creator_sso_ok:
                        await _collect_xhs_creator_stats(active_page, creator_sso_auth)
                        clean_creator = {
                            k: v for k, v in creator_sso_auth.items()
                            if not str(k).startswith("_") and v not in (None, "")
                        }
                        if clean_creator:
                            try:
                                merged_observed = {**clean_creator, **(authenticated_user or {})}
                                identity.observed_login_profile = merged_observed
                            except Exception:
                                pass
                        await mgr.xhs_interaction.pause(0.4, 0.8)
                        _LOG.info(
                            "XHS main login auto-synced creator session via SSO (fans=%s, notes=%s)",
                            creator_sso_auth.get("fans_count", creator_sso_auth.get("fansCount", "")),
                            creator_sso_auth.get("note_count", creator_sso_auth.get("noteCount", "")),
                        )
                except Exception as exc:
                    _LOG.debug("XHS main login creator SSO hop skipped: %r", exc)
                finally:
                    try:
                        active_page.remove_listener("response", creator_on_resp)
                    except Exception:
                        pass
                identity.xhs_creator_sso_synced = bool(creator_sso_ok)
                try:
                    merged_state = await capture_context_storage_state(
                        ctx,
                        platform="xhs",
                        existing_state=front_state,
                    )
                    state_json = json.dumps(merged_state, ensure_ascii=False)
                    logged = True
                except Exception:
                    if front_state is not None:
                        state_json = json.dumps(front_state, ensure_ascii=False)
                        logged = True
                if logged:
                    break
            await mgr.xhs_interaction.pause(0.70, 1.15)
    if not logged and security_verification_seen:
        raise XhsSecurityVerificationRequired(
            "小红书要求完成设备安全验证；请保持当前网络和账号环境稳定，"
            "重新打开登录窗口后按页面提示验证"
        )
    if not logged:
        identity.login_abort_reason = "closed" if closed_by_user else "timeout"
    return logged, state_json, nickname


async def interactive_xhs_creator_login(mgr: BrowserManager, identity: Identity,
                                        timeout_seconds: int = 180,
                                        force_reauth: bool = False,
                                        ) -> Tuple[bool, str, str]:
    """小红书「创作服务平台」登录(发布/已发布列表用)。打开 creator.xiaohongshu.com/login
    扫码或复用主站 SSO 自动登录,落地含创作者会话的登录态。返回 (是否成功, storage_state_json, nickname)。
    支持：1) 创作者中心业务接口 200 权威确认（含主站 SSO 免扫码直入场景）；
    2) 创作者专属会话 Cookie；3) 扫码后 web_session 轮换；4) 页面已稳定进入创作后台兜底校验。"""
    ctx = await mgr.context_for(identity)
    identity.login_abort_reason = ""
    if force_reauth:
        # Only revoke creator cookies so complementing creator auth on an
        # active read account preserves the main-site session in the profile.
        try:
            await ctx.clear_cookies(domain="creator.xiaohongshu.com")
            for cookie_name in _XHS_CREATOR_COOKIES:
                await ctx.clear_cookies(name=cookie_name)
        except TypeError:
            await ctx.clear_cookies()
    await _open_first_environment_check(mgr, identity, ctx)
    logged = False
    closed_by_user = False
    nickname = ""
    state_json = ""
    creator_auth: dict = {}
    on_response = _xhs_creator_login_response_handler(creator_auth)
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

    def usable_creator_page(fallback):
        for candidate in reversed(context_pages(fallback)):
            try:
                if candidate.is_closed():
                    continue
                current = str(getattr(candidate, "url", "") or "")
                parsed = urlparse(current)
                host = (parsed.hostname or "").lower()
                if host == "creator.xiaohongshu.com" and not _is_xhs_security_verification_url(current):
                    return candidate
            except Exception:
                continue
        return fallback

    async with mgr.visible_page(identity) as page:
        await _focus(page)
        observe(page)
        context_on = getattr(ctx, "on", None)
        if callable(context_on):
            try:
                context_on("page", observe)
            except Exception:
                pass
        # creator.xiaohongshu.com/login loads dozens of large script bundles
        # before DOMContentLoaded; return on commit so slow/proxied networks
        # render visibly instead of aborting the browser window at 30s.
        nav_state = await _goto_login_page(
            page,
            "https://creator.xiaohongshu.com/login",
            identity=identity,
            dom_wait_ms=0,
        )
        if nav_state == "closed":
            identity.login_abort_reason = "closed"
            return False, "", ""
        await _focus(page)
        init_ws = await _xhs_web_session(ctx)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, timeout_seconds)
        on_creator_since = 0.0
        next_creator_probe_at = 0.0
        dom_logged_in = False
        while loop.time() < deadline:
            all_pages = context_pages(page)
            for candidate in all_pages:
                observe(candidate)
            active_page = usable_creator_page(page)
            if page.is_closed() and (active_page is page or active_page.is_closed()):
                closed_by_user = True
                break
            try:
                cookies = await ctx.cookies()
            except Exception:
                closed_by_user = True
                break
            names = {c["name"] for c in cookies if c.get("value")}
            ws = next((c.get("value", "") for c in cookies if c["name"] == "web_session"), "")
            active_url = str(getattr(active_page, "url", "") or "")
            parsed_url = urlparse(active_url)
            active_host = (parsed_url.hostname or "").lower()
            active_path = parsed_url.path.rstrip("/").lower()
            on_creator = (
                active_host == "creator.xiaohongshu.com"
                and active_path != "/login"
                and not active_path.startswith("/login/")
                and "passport" not in active_url.lower()
                and not _is_xhs_security_verification_url(active_url)
            )
            now = loop.time()
            if on_creator:
                if on_creator_since <= 0.0:
                    on_creator_since = now
            else:
                on_creator_since = 0.0
                dom_logged_in = False

            # 若主站 SSO 自动带入创作者中心，页面可能无需重新扫码也不轮换 web_session；
            # 稳定停留在创作后台 ≥ 2.0s 且尚未收到被动接口响应时，原地向同源校验一次。
            if (
                on_creator
                and not creator_auth.get("_creator_ok")
                and (now - on_creator_since) >= 2.0
                and now >= next_creator_probe_at
            ):
                next_creator_probe_at = now + 3.5
                probed = await _probe_xhs_creator_page(active_page)
                if probed:
                    for key in _XHS_CREATOR_USER_FIELDS:
                        if probed.get(key) not in (None, ""):
                            creator_auth[key] = probed[key]
                    if probed.get("_creator_ok"):
                        creator_auth["_creator_ok"] = True
                        _LOG.info("XHS creator session confirmed by same-origin user/info probe")
                    elif probed.get("_dom_logged_in"):
                        dom_logged_in = True

            has_creator_session_cookie = bool(names & _XHS_CREATOR_SESSION_COOKIES)
            has_creator_cookie = bool(names & _XHS_CREATOR_COOKIES)
            ws_valid = bool(ws and len(ws) >= 20)
            ws_rotated = bool(ws_valid and ws != init_ws)
            api_confirmed = bool(creator_auth.get("_creator_ok"))
            sso_dom_confirmed = bool(
                on_creator and dom_logged_in and ws_valid and (now - on_creator_since) >= 3.0
            )
            # 创作平台登录成功:
            # 1) 已离开 /login 进入创作中心且创作者接口返回 200 确认登录态（兼容主站 SSO 自动登录）；
            # 2) 已离开 /login 且具备创作者专属会话 Cookie 或新 web_session；
            # 3) 已稳定停留在创作后台且 DOM + web_session 确认为已登录态（无登录弹窗/表单）。
            if (
                (on_creator and (api_confirmed or has_creator_session_cookie or ws_rotated or sso_dom_confirmed))
                or (on_creator and has_creator_cookie and ws_valid and (now - on_creator_since) >= 2.0)
                or (has_creator_cookie and ws_rotated and "/login" not in active_url.lower())
            ):
                if api_confirmed or sso_dom_confirmed:
                    _LOG.info(
                        "XHS creator login confirmed (api=%s, sso_dom=%s, session_cookie=%s, ws_rotated=%s)",
                        api_confirmed,
                        sso_dom_confirmed,
                        has_creator_session_cookie,
                        ws_rotated,
                    )
                await _collect_xhs_creator_stats(active_page, creator_auth)
                await mgr.xhs_interaction.pause(1.0, 1.6)
                try:
                    state_json = json.dumps(
                        await capture_context_storage_state(ctx, platform="xhs"),
                        ensure_ascii=False,
                    )
                    logged = True
                except Exception:
                    pass
                if logged:
                    clean_profile = {
                        k: v for k, v in creator_auth.items()
                        if not str(k).startswith("_")
                    }
                    if clean_profile:
                        try:
                            identity.observed_login_profile = clean_profile
                        except Exception:
                            pass
                    nickname = str(
                        creator_auth.get("userName")
                        or creator_auth.get("nickname")
                        or creator_auth.get("nick_name")
                        or creator_auth.get("nickName")
                        or creator_auth.get("name")
                        or ""
                    ).strip()[:40]
                    if not nickname:
                        try:
                            nickname = await _read_xhs_nickname(active_page)
                        except Exception:
                            pass
                    break
            await mgr.xhs_interaction.pause(0.70, 1.15)
    if not logged:
        identity.login_abort_reason = "closed" if closed_by_user else "timeout"
    return logged, state_json, nickname
