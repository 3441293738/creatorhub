"""小红书抓取:用真实浏览器打开 xiaohongshu.com 页面,拦截它自己发的接口响应,
直接拿到 notes / feed / comments —— 与抖音同一套「浏览器拦截」思路,免签名。
小红书改版时,改下面的接口路径常量与导航 URL 即可。
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
import re

_log = logging.getLogger("creatorhub.browser.xhs")
import urllib.parse
from typing import Dict, List, Optional, Set, Tuple

from .human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_scroll,
    human_wait,
)
from .identity import Identity
from .manager import BrowserManager

USER_POSTED_API = "/api/sns/web/v1/user_posted"
OTHERINFO_API = "/api/sns/web/v1/user/otherinfo"
# 网页端 2026 版已切到 v2；保留 v1 匹配以兼容旧内核/灰度页面。
SEARCH_API = "/api/sns/web/v2/search/notes"
SEARCH_API_LEGACY = "/api/sns/web/v1/search/notes"
FEED_API = "/api/sns/web/v1/feed"
COMMENT_API = "/api/sns/web/v2/comment/page"
SUB_COMMENT_API = "/api/sns/web/v2/comment/sub/page"
# 小红书网页端「当前登录用户」接口(旧的 v1/user/selfinfo 已不再用)
USER_ME_API = "/api/sns/web/v2/user/me"
FAVORITE_BOARDS_API = "/api/sns/web/v1/board/user"
FAVORITE_BOARD_NOTES_API = "/api/sns/web/v1/board/note"
FAVORITE_ALL_API = "/api/sns/web/v2/note/collect/page"

_BASE = "https://www.xiaohongshu.com"


def _is_search_notes_response(url: str) -> bool:
    return any(path in str(url or "") for path in (
        SEARCH_API, SEARCH_API_LEGACY))


def _xhs_search_value(item: dict, field: str) -> int:
    card = item.get("note_card") or item
    if field == "time":
        value = card.get("time") or card.get("create_time") or card.get("createTime") or 0
        try:
            timestamp = int(value)
        except (TypeError, ValueError):
            timestamp = 0
        if timestamp > 10_000_000_000:
            timestamp //= 1000
        if not timestamp:
            note_id = str(card.get("note_id") or item.get("id") or "")
            try:
                timestamp = int(note_id[:8], 16) if len(note_id) >= 8 else 0
            except ValueError:
                timestamp = 0
        return timestamp
    interact = card.get("interact_info") or {}
    value = str(interact.get("liked_count") or interact.get("likedCount") or "0")
    try:
        if "万" in value:
            return int(float(value.replace("万", "")) * 10_000)
        if "亿" in value:
            return int(float(value.replace("亿", "")) * 100_000_000)
        return int(float(value.replace("+", "")))
    except (TypeError, ValueError):
        return 0


def _profile_url(user_id: str, xsec_token: str = "", xsec_source: str = "") -> str:
    url = f"{_BASE}/user/profile/{user_id}"
    qs = {}
    if xsec_token:
        qs["xsec_token"] = xsec_token
    if xsec_source:
        qs["xsec_source"] = xsec_source
    return url + ("?" + urllib.parse.urlencode(qs) if qs else "")


def _decamel(obj):
    """SSR 的 __INITIAL_STATE__ 键是 camelCase(noteCard/displayTitle),
    统一转成接口同款 snake_case,让下游归一函数两种来源通吃。"""
    if isinstance(obj, dict):
        return {re.sub(r"(?<!^)(?=[A-Z])", "_", k).lower(): _decamel(v)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decamel(x) for x in obj]
    return obj


# 用户主页首屏笔记是 SSR 直出的(挂在 window.__INITIAL_STATE__.user.notes),
# 笔记数不满一页时根本不会发 user_posted XHR —— 拦截会一无所获,须直读页面状态。
# notes 结构:[发布列表, 收藏, 赞过](Vue ref 序列化时可能包一层 _rawValue),只取发布列表。
_SSR_NOTES_JS = """() => {
    const marker = 'window.__INITIAL_STATE__=';
    let st = window.__INITIAL_STATE__;
    if (!st || !Object.keys(st).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          st = (new Function('return (' + text.slice(at + marker.length) + ')'))();
        } catch (e) { st = null; }
        break;
      }
    }
    let ns = st && st.user && st.user.notes;
    if (ns && ns._rawValue !== undefined) ns = ns._rawValue;
    if (!Array.isArray(ns)) return '[]';
    const posted = (ns.length && Array.isArray(ns[0])) ? ns[0] : ns;
    return JSON.stringify(posted.filter(x => x && typeof x === 'object'));
}"""


_SSR_NOTE_DETAIL_JS = """(noteId) => {
    const marker = 'window.__INITIAL_STATE__=';
    let st = window.__INITIAL_STATE__;
    if (!st || !Object.keys(st).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          st = (new Function('return (' + text.slice(at + marker.length) + ')'))();
        } catch (e) { st = null; }
        break;
      }
    }
    const unwrap = value => {
      let current = value;
      for (let i = 0; i < 4 && current && typeof current === 'object'; i++) {
        if (current._rawValue !== undefined) current = current._rawValue;
        else if (current.value !== undefined && Object.keys(current).length <= 3) current = current.value;
        else break;
      }
      return current;
    };
    const asNote = value => {
      const item = unwrap(value);
      if (!item || typeof item !== 'object') return null;
      return unwrap(item.note || item.noteCard || item.note_card || item);
    };
    const matches = value => {
      const note = asNote(value);
      const id = note && String(note.noteId || note.note_id || note.id || '');
      return id === String(noteId) ? note : null;
    };
    const noteState = unwrap(st && st.note) || {};
    const map = unwrap(noteState.noteDetailMap || noteState.note_detail_map) || {};
    let note = matches(map[noteId]);
    if (!note) {
      for (const value of Object.values(map)) {
        note = matches(value);
        if (note) break;
      }
    }
    if (!note) {
      for (const key of ['noteDetail', 'note_detail', 'currentNote', 'current_note',
                         'noteInfo', 'note_info', 'noteData', 'note_data']) {
        note = matches(noteState[key]);
        if (note) break;
      }
    }
    return JSON.stringify(note && typeof note === 'object' ? note : {});
}"""


_SSR_NOTE_COMMENTS_JS = """(noteId) => {
    const marker = 'window.__INITIAL_STATE__=';
    let st = window.__INITIAL_STATE__;
    if (!st || !Object.keys(st).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          st = (new Function('return (' + text.slice(at + marker.length) + ')'))();
        } catch (e) { st = null; }
        break;
      }
    }
    let map = st && st.note && st.note.noteDetailMap;
    if (map && map._rawValue !== undefined) map = map._rawValue;
    let entry = map && map[noteId];
    if (entry && entry._rawValue !== undefined) entry = entry._rawValue;
    let comments = entry && entry.comments;
    if (comments && comments._rawValue !== undefined) comments = comments._rawValue;
    const list = comments && (comments.list || comments.comments || comments);
    return JSON.stringify(Array.isArray(list) ? list : []);
}"""


_SSR_PROFILE_AUTHOR_JS = """() => {
    const marker = 'window.__INITIAL_STATE__=';
    let st = window.__INITIAL_STATE__;
    if (!st || !Object.keys(st).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          st = (new Function('return (' + text.slice(at + marker.length) + ')'))();
        } catch (e) { st = null; }
        break;
      }
    }
    const user = st && st.user;
    let profile = user && user.userPageData;
    if (profile && profile._rawValue !== undefined) profile = profile._rawValue;
    return JSON.stringify(profile && typeof profile === 'object' ? profile : {});
}"""


def _note_url(note_id: str, xsec_token: str = "", xsec_source: str = "pc_feed") -> str:
    qs = {}
    if xsec_token:
        qs["xsec_token"] = xsec_token
        qs["xsec_source"] = xsec_source or "pc_feed"
    return f"{_BASE}/explore/{note_id}" + ("?" + urllib.parse.urlencode(qs) if qs else "")


class _ResponseInbox:
    """Capture matching responses before navigation/click actions begin.

    Patchright's Python ``Page`` exposes ``expect_response`` but not
    ``wait_for_response``.  The previous calls to the latter therefore returned
    immediately through broad exception handling and could close the temporary
    page before an async response callback parsed its body.  A synchronous event
    listener feeding a queue works for navigation, clicks and scrolling alike.
    """

    def __init__(self, page, predicate):
        self._queue: asyncio.Queue = asyncio.Queue()
        self._predicate = predicate

        def capture(response):
            try:
                matched = self._predicate(response)
            except Exception:
                matched = False
            if matched:
                self._queue.put_nowait(response)

        self._capture = capture
        page.on("response", capture)

    async def wait(self, timeout_ms: int, handler=None, ready=None):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, timeout_ms) / 1000
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                response = await asyncio.wait_for(
                    self._queue.get(), timeout=remaining)
            except asyncio.TimeoutError:
                return None
            if handler is not None:
                try:
                    await handler(response)
                except Exception:
                    pass
            if ready is None or ready():
                return response


async def _scroll_collection(mgr: BrowserManager, page, collection: dict,
                             max_steps: int, stop_ids: Set[str] | None = None,
                             stagnant_limit: int = 2) -> None:
    stagnant = 0
    for _ in range(max(0, int(max_steps))):
        if stop_ids and stop_ids & set(collection):
            return
        before = len(collection)
        await mgr.xhs_interaction.scroll_step(page)
        if len(collection) == before:
            stagnant += 1
            if stagnant >= max(1, int(stagnant_limit or 1)):
                return
        else:
            stagnant = 0


async def _scroll_profile_notes(
    mgr: BrowserManager,
    page,
    collection: dict,
    max_steps: int,
    *,
    page_batches: List[List[str]],
    get_has_more,
    stop_ids: Set[str] | None = None,
    min_scrolls: int = 2,
) -> None:
    """Multi-stroke damped scrolling for XHS/Rednote creator profile feeds."""
    steps = max(0, min(100, int(max_steps or 0)))
    min_rounds = max(1, min(int(min_scrolls or 1), max(1, steps)))
    stagnant = 0
    for step_idx in range(steps):
        before = len(collection)
        batches_before = len(page_batches)
        strokes = int(DEFAULT_HUMAN_ENGINE.rng.randint(2, 3))
        for _ in range(strokes):
            amount = int(DEFAULT_HUMAN_ENGINE.rng.randint(620, 1120))
            try:
                await mgr.xhs_interaction.scroll_step(page, distance=amount, settle=False)
            except TypeError:
                await mgr.xhs_interaction.scroll_step(page)
            await human_wait(page, int(DEFAULT_HUMAN_ENGINE.rng.randint(480, 860)))
            if len(page_batches) > batches_before or len(collection) > before:
                break
        await human_wait(
            page,
            int(DEFAULT_HUMAN_ENGINE.rng.randint(900, 1450))
            if len(page_batches) > batches_before
            else int(DEFAULT_HUMAN_ENGINE.rng.randint(1450, 2150)),
        )
        fresh_batches = page_batches[batches_before:]
        if (
            stop_ids
            and step_idx + 1 >= min_rounds
            and any(batch and all(nid in stop_ids for nid in batch) for batch in fresh_batches)
        ):
            return
        if len(collection) == before:
            has_more = get_has_more()
            if collection and has_more is False:
                return
            if collection and has_more is True and stagnant < 3:
                try:
                    await mgr.xhs_interaction.scroll_step(
                        page, direction=-1, distance=320, settle=False
                    )
                    await human_wait(page, 260)
                    await mgr.xhs_interaction.scroll_step(
                        page,
                        distance=int(DEFAULT_HUMAN_ENGINE.rng.randint(950, 1400)),
                        settle=False,
                    )
                except TypeError:
                    await mgr.xhs_interaction.scroll_step(page)
                await human_wait(page, 1200)
                if len(collection) > before:
                    stagnant = 0
                    continue
            stagnant += 1
            limit = 4 if has_more is True else 3
            if collection and step_idx + 1 >= min_rounds and stagnant >= limit:
                return
        else:
            stagnant = 0


async def _xhs_reading_pause(
        mgr: BrowserManager, *, content_length: int = 0) -> None:
    pause = getattr(getattr(mgr, "xhs_interaction", None),
                    "reading_pause", None)
    if callable(pause):
        await pause(content_length=content_length)


_MEDIA_BLOCK_BYPASS_MARKERS = (
    "captcha", "verify", "slider", "geetest", "recaptcha", "redcaptcha",
    "passport", "login", "qrcode", "qr_code", "/qr", "sec-", "security",
)
_MEDIA_BLOCK_CDN_MARKERS = (
    "xhscdn.com", "rednotecdn.com", "sns-webpic", "sns-img", "sns-avatar",
    "sns-video", "ci.xiaohongshu.com", "spectrum.xhscdn",
)


@asynccontextmanager
async def _scoped_media_block(page, enabled: bool):
    """在复用的持久化标签页内按作用域屏蔽大体积视频/字体/内容图，退出时务必 unroute，且放行验证码与登录图。"""
    if not enabled or page is None or not callable(getattr(page, "route", None)):
        yield
        return

    async def _route(route):
        try:
            req = route.request
            rtype = str(getattr(req, "resource_type", "") or "").lower()
            url_low = str(getattr(req, "url", "") or "").lower()
            if rtype in ("media", "font"):
                if not any(m in url_low for m in _MEDIA_BLOCK_BYPASS_MARKERS):
                    await route.abort()
                    return
            elif rtype == "image":
                if (
                    not any(m in url_low for m in _MEDIA_BLOCK_BYPASS_MARKERS)
                    and any(c in url_low for c in _MEDIA_BLOCK_CDN_MARKERS)
                ):
                    await route.abort()
                    return
        except Exception:
            pass
        with suppress(Exception):
            await route.continue_()

    installed = False
    try:
        await page.route("**/*", _route)
        installed = True
    except Exception:
        installed = False
    try:
        yield
    finally:
        if installed and callable(getattr(page, "unroute", None)):
            with suppress(Exception):
                await page.unroute("**/*", _route)


@asynccontextmanager
async def _visible_page_scope(
        mgr: BrowserManager, identity: Identity, keep_context: bool, *,
        block_media: bool = False):
    kwargs = {"foreground": False}
    if keep_context:
        kwargs["keep_context"] = True
    try:
        cm = mgr.visible_page(identity, **kwargs)
    except TypeError:  # compatibility with compact manager stubs in integrations
        if keep_context:
            cm = mgr.visible_page(identity, keep_context=True)
        else:
            cm = mgr.visible_page(identity)
    async with cm as page:
        async with _scoped_media_block(page, block_media):
            yield page


async def _xhs_page_failure(page) -> str:
    """Return an explicit auth/risk signal only when the page proves it.

    A missing intercepted response can also mean an empty result set or a page
    revision.  It must not be treated as logged out merely because that is one
    possible explanation.
    """
    raw_url = str(getattr(page, "url", "") or "").strip()
    current_url = raw_url.lower()
    url_suffix = f" ({raw_url})" if raw_url.startswith("https://") and len(raw_url) <= 450 else ""
    if any(marker in current_url for marker in (
        "/website-login/captcha", "/website-login/error", "redcaptcha",
        "error_code=300011", "error_code=300012",
        "error_code=300013", "error_code=300015",
    )):
        return f"captcha:小红书要求安全验证{url_suffix}"
    if "passport" in current_url or "/login" in current_url:
        return "logged_out:小红书登录态已失效"
    if "/404" in current_url:
        return "not_found:当前笔记无法直接访问（若仅填写纯笔记 ID，请改用带 xsec_token 的完整小红书笔记分享链接）"
    try:
        login_visible = await page.get_by_text(
            "登录", exact=True).first.is_visible(timeout=1200)
    except Exception:
        login_visible = False
    if login_visible:
        return "logged_out:小红书登录态已失效"
    # The risk page is occasionally rendered without keeping the captcha URL
    # (or the URL changes after hydration).  Read only short, explicit page
    # messages so an empty/changed result page is not misclassified as risk.
    body_text = ""
    try:
        body_text = await page.locator("body").inner_text(timeout=1200)
    except Exception:
        try:
            body_text = await page.evaluate(
                "() => (document.body && document.body.innerText || '').slice(0, 2000)")
        except Exception:
            body_text = ""
    normalized = " ".join(str(body_text or "").split())
    if any(marker in normalized for marker in (
            "请求太频繁", "请求频繁", "操作频繁", "访问频繁",
            "一分钟后再试", "安全验证", "安全限制", "扫码验证身份",
            "账号异常", "网络连接异常", "人机验证", "滑块验证")):
        return f"captcha:小红书平台频控/安全验证：{normalized[:120]}"
    if len(normalized) <= 320 and any(
        marker in normalized
        for marker in ("当前笔记暂时无法浏览", "你访问的页面不见了", "笔记不存在", "该笔记因违规无法查看")
    ):
        return "not_found:当前笔记无法访问或已不可见（若仅填纯笔记 ID，请粘贴带 xsec_token 的完整笔记分享链接）"
    return ""


async def fetch_xhs_notes(mgr: BrowserManager, identity: Identity, user_id: str,
                          known_ids: Set[str], xsec_token: str = "", xsec_source: str = "",
                          max_scrolls: int = 8, settle_ms: int = 1800,
                          block_media: bool = True, open_url: str = "",
                          ssr_fallback: bool = True,
                          keep_context: bool = False,
                          ) -> Tuple[List[dict], Optional[dict], str]:
    """打开创作者主页并下滑,拦截 user_posted 收集笔记精简卡片。
    返回 (笔记原始项列表, 作者信息dict, error)。
    open_url 非空时直接打开它(如站内「我」入口解析出的自带 xsec_token 链接)。
    ssr_fallback=True 时额外直读 __INITIAL_STATE__ 里 SSR 直出的首屏笔记
    (本账号同步用:首屏不发 user_posted,纯拦截抓不到)。"""
    collected: Dict[str, dict] = {}
    page_batches: List[List[str]] = []
    last_has_more: Optional[bool] = None
    author: Optional[dict] = None
    error = ""
    api_seen = []

    async def on_response(resp):
        nonlocal author, last_has_more
        url = resp.url
        if "xiaohongshu.com" in url and "/api/sns/web/" in url and len(api_seen) < 40:
            api_seen.append(f"{resp.status} {url.split('?')[0].split('xiaohongshu.com')[-1]}")
        try:
            if USER_POSTED_API in url:
                data = (await resp.json()).get("data") or {}
                if "has_more" in data:
                    last_has_more = bool(data.get("has_more"))
                batch_ids: List[str] = []
                for it in (data.get("notes") or []):
                    nid = str(it.get("note_id") or it.get("id") or "")
                    if nid:
                        batch_ids.append(nid)
                        collected[nid] = it
                page_batches.append(batch_ids)
            elif OTHERINFO_API in url and author is None:
                data = (await resp.json()).get("data") or {}
                if data:
                    author = data
        except Exception:
            pass

    final_url = ""
    page_failure = ""
    try:
        async with _visible_page_scope(mgr, identity, keep_context, block_media=block_media) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page,
                lambda r: USER_POSTED_API in r.url and r.status == 200)
            await page.goto(
                open_url or _profile_url(user_id, xsec_token, xsec_source),
                wait_until="domcontentloaded", timeout=30000)
            await responses.wait(
                max(1500, min(5000, settle_ms)), on_response)
            if ssr_fallback:
                try:
                    ssr_first = json.loads(
                        await page.evaluate(_SSR_NOTES_JS) or "[]")
                    for it in ssr_first:
                        it = _decamel(it)
                        nid = str(
                            it.get("note_id") or it.get("id")
                            or (it.get("note_card") or {}).get("note_id") or "")
                        if nid and nid not in collected:
                            collected[nid] = it
                except Exception:
                    pass
            if not collected:
                page_failure = await _xhs_page_failure(page)
            if not page_failure:
                await _xhs_reading_pause(
                    mgr, content_length=min(1200, 120 + len(collected) * 90))
                await _scroll_profile_notes(
                    mgr, page, collected, max_scrolls,
                    page_batches=page_batches,
                    get_has_more=lambda: last_has_more,
                    stop_ids=known_ids)
            # SSR 兜底/补全:首屏笔记直出在页面状态里,和拦截结果合并(不覆盖)
            if ssr_fallback:
                try:
                    ssr_items = json.loads(
                        await page.evaluate(_SSR_NOTES_JS) or "[]")
                    added = 0
                    for it in ssr_items:
                        it = _decamel(it)
                        nid = str(
                            it.get("note_id") or it.get("id")
                            or (it.get("note_card") or {}).get("note_id") or "")
                        if nid and nid not in collected:
                            collected[nid] = it
                            added += 1
                    _log.debug("小红书 SSR 兜底合并笔记: ssr=%d merged=%d", len(ssr_items), added)
                except Exception as e:
                    _log.debug("小红书 SSR 兜底失败: %r", e)
            # otherinfo 也可能不再发 XHR，作者资料和首屏笔记一样从 SSR 读取。
            if author is None:
                try:
                    ssr_author = _decamel(json.loads(
                        await page.evaluate(_SSR_PROFILE_AUTHOR_JS) or "{}"))
                    if ssr_author:
                        ssr_author.setdefault("user_id", user_id)
                        author = ssr_author
                except Exception:
                    pass
            final_url = page.url
            if not collected:
                page_failure = await _xhs_page_failure(page)
        if not collected and not error:
            error = page_failure or "未拦截到笔记（创作者可能暂无公开笔记，或页面接口已调整）"
        if not collected:
            saw = any("user_posted" in a for a in api_seen)
            _log.warning("小红书主页未拦截到笔记: saw_posted_api=%s final_url=%s", saw, final_url)
            _log.debug("小红书主页 api_seen(%d)=%s", len(api_seen), api_seen[:30])
    except Exception as e:
        error = f"打开创作者主页失败: {e!r}"

    new_items = [it for nid, it in collected.items() if nid not in known_ids]
    return new_items, author, error


async def fetch_xhs_search(mgr: BrowserManager, identity: Identity, keyword: str,
                           known_ids: Set[str], max_scrolls: int = 6, settle_ms: int = 1800,
                           block_media: bool = True,
                           keep_context: bool = False,
                           stagnant_limit: int = 2,
                           search_sort: str = "general",
                           content_type: str = "all",
                           ) -> Tuple[List[dict], str]:
    """打开搜索结果页并下滑,拦截 search/notes 收集笔记。返回 (笔记原始项列表, error)。"""
    collected: Dict[str, dict] = {}
    api_seen = []
    error = ""

    async def on_response(resp):
        url = resp.url
        if "xiaohongshu.com" in url and "/api/sns/web/" in url and len(api_seen) < 40:
            api_seen.append(f"{resp.status} {url.split('?')[0].split('xiaohongshu.com')[-1]}")
        if _is_search_notes_response(url):
            try:
                data = (await resp.json()).get("data") or {}
            except Exception:
                return
            for it in (data.get("items") or []):
                if it.get("model_type") not in (None, "note"):
                    continue
                nid = str(it.get("id") or (it.get("note_card") or {}).get("note_id") or "")
                if nid:
                    collected[nid] = it

    final_url = ""
    typed = False
    direct_fallback = False
    page_failure = ""
    try:
        async with _visible_page_scope(mgr, identity, keep_context, block_media=block_media) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page,
                lambda r: (_is_search_notes_response(r.url)
                           and r.status == 200))

            q = urllib.parse.urlencode({
                "keyword": keyword,
                "source": "web_explore_feed",
                "type": "51",
                **({"sort": {
                    "latest": "time_descending",
                    "most_liked": "popularity_descending",
                }[search_sort]} if search_sort in {"latest", "most_liked"} else {}),
                **({"note_type": {
                    "video": "video",
                    "images": "image",
                }[content_type]} if content_type in {"video", "images"} else {}),
            })
            search_url = f"{_BASE}/search_result?{q}"
            response = None
            filtered_search = (
                search_sort in {"latest", "most_liked"}
                or content_type in {"video", "images"}
            )
            if filtered_search:
                # 若当前页不在小红书域内，先经过 /explore 预热再带真实 Referer 跳转结果页，
                # 避免 source=web_explore_feed 搭配空来源直接冷跳触发风控。
                cur_host = str(getattr(page, "url", "") or "").lower()
                if "xiaohongshu.com" not in cur_host:
                    await page.goto(
                        f"{_BASE}/explore",
                        wait_until="domcontentloaded", timeout=30000)
                    await mgr.xhs_interaction.pause(0.8, 1.6)
                await page.goto(
                    search_url,
                    wait_until="domcontentloaded",
                    timeout=30000,
                    referer=f"{_BASE}/explore",
                )
                response = await responses.wait(12000, on_response)
            else:
                # 综合搜索首选正常入口和逐字输入。
                await page.goto(
                    f"{_BASE}/explore",
                    wait_until="domcontentloaded", timeout=30000)
                for sel in (
                        '#search-input', 'input[placeholder*="搜索"]',
                        '.search-input input', 'input.search-input'):
                    try:
                        box = page.locator(sel).first
                        await box.wait_for(state="visible", timeout=2500)
                        await mgr.xhs_interaction.type_short(box, keyword)
                        typed = True
                        break
                    except Exception:
                        continue
                # 搜索响应可能在 Enter/导航完成前就返回，因此用同步事件回调先放入
                # 队列，再精确解析命中的响应。Python Patchright 没有
                # page.wait_for_response，不能依赖该方法等待。
                if typed:
                    await box.press("Enter")
                    response = await responses.wait(4000, on_response)
            if response is None and not filtered_search:
                # 页面尚未完成 hydration 时 Enter 偶尔不生效；直接打开正常搜索
                # 结果 URL。该页面仍由真实浏览器加载并自行发出带签名的 v2 请求。
                direct_fallback = typed
                await page.goto(
                    search_url,
                    wait_until="domcontentloaded", timeout=30000)
                await responses.wait(12000, on_response)
            if not collected:
                page_failure = await _xhs_page_failure(page)
            if not page_failure:
                await _xhs_reading_pause(
                    mgr, content_length=min(
                        1000, len(keyword) * 35 + len(collected) * 70))
                await _scroll_collection(
                    mgr, page, collected, max_scrolls,
                    stagnant_limit=stagnant_limit)
            final_url = page.url
            if not collected:
                page_failure = await _xhs_page_failure(page)
        if not collected and not error:
            error = page_failure or "未拦截到搜索结果（关键词可能无结果，或页面接口已调整）"
        if not collected:
            saw = any("search/notes" in a for a in api_seen)
            _log.warning("小红书页面搜索无结果: saw_search_api=%s final_url=%s", saw, final_url)
            _log.debug("小红书搜索 api_seen(%d)=%s", len(api_seen), api_seen[:30])
    except Exception as e:
        error = f"打开搜索页失败: {e!r}"

    new_items = [it for nid, it in collected.items() if nid not in known_ids]
    if search_sort in {"latest", "most_liked"}:
        field = "time" if search_sort == "latest" else "likes"
        new_items.sort(key=lambda item: _xhs_search_value(item, field), reverse=True)
    return new_items, error


def _favorite_notes(data: dict) -> list[dict]:
    for key in ("notes", "items", "note_list", "noteList"):
        values = data.get(key)
        if isinstance(values, list):
            return [value for value in values if isinstance(value, dict)]
    return []


async def fetch_xhs_favorite_boards(
        mgr: BrowserManager, identity: Identity, user_id: str,
        settle_ms: int = 2500) -> Tuple[List[dict], str]:
    """Open the signed-in profile and capture the favorite-board response."""
    boards: Dict[str, dict] = {}
    error = ""

    async def on_response(resp):
        if FAVORITE_BOARDS_API not in resp.url:
            return
        try:
            data = (await resp.json()).get("data") or {}
        except Exception:
            return
        for value in data.get("boards") or []:
            board_id = str(value.get("id") or value.get("board_id") or "")
            if board_id:
                boards[board_id] = value

    try:
        async with _visible_page_scope(mgr, identity, False) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page, lambda r: FAVORITE_BOARDS_API in r.url and r.status == 200)
            await page.goto(_profile_url(user_id), wait_until="domcontentloaded", timeout=30000)
            for label in ("收藏", "收藏夹"):
                try:
                    control = page.get_by_text(label, exact=True).first
                    if await control.is_visible(timeout=1200):
                        await DEFAULT_HUMAN_ENGINE.click_locator(control, page=page, timeout=3000)
                        break
                except Exception:
                    continue
            await responses.wait(max(1500, min(10000, settle_ms)), on_response)
            if not boards:
                error = await _xhs_page_failure(page)
    except Exception as exc:
        error = f"打开收藏夹失败: {exc!r}"
    if not boards and not error:
        error = "未读取到收藏夹列表（账号可能没有自建收藏夹，或页面接口已调整）"
    return list(boards.values()), error


async def fetch_xhs_favorites(
        mgr: BrowserManager, identity: Identity, user_id: str, *,
        board_id: str = "", board_name: str = "", max_scrolls: int = 12,
        stagnant_limit: int = 3) -> Tuple[List[dict], str]:
    """Capture all favorites or one board from the user's real browser page."""
    collected: Dict[str, dict] = {}
    error = ""
    endpoint = FAVORITE_BOARD_NOTES_API if board_id else FAVORITE_ALL_API

    async def on_response(resp):
        if endpoint not in resp.url:
            return
        try:
            data = (await resp.json()).get("data") or {}
        except Exception:
            return
        for value in _favorite_notes(data):
            note_id = str(value.get("note_id") or value.get("id")
                          or (value.get("note_card") or {}).get("note_id") or "")
            if note_id:
                value.setdefault("xsec_source", "pc_user")
                collected[note_id] = value

    try:
        async with _visible_page_scope(mgr, identity, False) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page, lambda r: endpoint in r.url and r.status == 200)
            await page.goto(_profile_url(user_id), wait_until="domcontentloaded", timeout=30000)
            for label in ("收藏", "收藏夹"):
                try:
                    control = page.get_by_text(label, exact=True).first
                    if await control.is_visible(timeout=1200):
                        await DEFAULT_HUMAN_ENGINE.click_locator(control, page=page, timeout=3000)
                        break
                except Exception:
                    continue
            if board_id:
                # The web UI signs board/note only when a board is opened. Prefer
                # the displayed name; data-id selectors cover compact board cards.
                opened = False
                if board_name:
                    try:
                        board = page.get_by_text(board_name, exact=True).first
                        if await board.is_visible(timeout=2500):
                            await DEFAULT_HUMAN_ENGINE.click_locator(board, page=page, timeout=3000)
                            opened = True
                    except Exception:
                        pass
                if not opened:
                    for selector in (f'[data-board-id="{board_id}"]',
                                     f'[href*="{board_id}"]'):
                        try:
                            board = page.locator(selector).first
                            if await board.is_visible(timeout=1200):
                                await DEFAULT_HUMAN_ENGINE.click_locator(board, page=page, timeout=3000)
                                break
                        except Exception:
                            continue
            await responses.wait(10000, on_response)
            if not collected:
                error = await _xhs_page_failure(page)
            if not error:
                await _scroll_collection(
                    mgr, page, collected, max_scrolls,
                    stagnant_limit=stagnant_limit)
    except Exception as exc:
        error = f"读取收藏笔记失败: {exc!r}"
    if not collected and not error:
        error = "未读取到收藏笔记（收藏夹可能为空，或页面接口已调整）"
    return list(collected.values()), error


async def fetch_xhs_note_detail(mgr: BrowserManager, identity: Identity, note_id: str,
                                xsec_token: str = "", xsec_source: str = "pc_feed",
                                settle_ms: int = 1800, block_media: bool = True,
                                keep_context: bool = False,
                                ) -> Tuple[Optional[dict], str]:
    """打开笔记详情页,拦截 feed 接口拿到完整 note_card(含媒体直链)。
    返回 (note_card dict, error)。"""
    result: dict = {}
    error = ""
    page_failure = ""
    api_failure = ""
    note_page_url = _note_url(note_id, xsec_token, xsec_source)

    async def on_response(resp):
        nonlocal api_failure
        if FEED_API in resp.url:
            if resp.status in (461, 471):
                verify_url = ""
                vtype = ""
                try:
                    raw_hdrs = await resp.all_headers()
                    hdrs = {
                        str(k or "").strip().lower(): str(v or "").strip()
                        for k, v in (raw_hdrs or {}).items()
                        if str(k or "").strip() and str(v or "").strip()
                    }
                    vuuid = hdrs.get("verifyuuid", "")
                    vtype = hdrs.get("verifytype", "")
                    vbiz = hdrs.get("verifybiz", "")
                    if vuuid:
                        verify_url = (
                            f"{_BASE}/website-login/captcha"
                            f"?redirectPath={urllib.parse.quote(note_page_url, safe='')}"
                            f"&verifyUuid={urllib.parse.quote(vuuid, safe='')}"
                            f"&verifyType={urllib.parse.quote(vtype or '102', safe='')}"
                            f"&verifyBiz={urllib.parse.quote(vbiz or str(resp.status), safe='')}"
                        )
                except Exception:
                    pass
                if verify_url or vtype or resp.status == 471:
                    suffix = f" ({verify_url or note_page_url})"
                    api_failure = f"captcha:小红书详情页触发安全验证(HTTP {resp.status}){suffix}"
                else:
                    api_failure = f"http_{resp.status}:小红书详情接口风控(HTTP {resp.status}) ({note_page_url})"
                return
            try:
                data = (await resp.json()).get("data") or {}
            except Exception:
                return
            for it in (data.get("items") or []):
                card = it.get("note_card") or {}
                if str(card.get("note_id") or it.get("id") or "") == note_id or not result:
                    result.update(card)

    try:
        async with _visible_page_scope(mgr, identity, keep_context, block_media=block_media) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page, lambda r: FEED_API in r.url and r.status == 200)
            await page.goto(
                note_page_url,
                wait_until="domcontentloaded", timeout=30000)
            # 详情首屏目前由 SSR 直出，常常不会再请求 v1/feed。优先读取页面
            # 内联状态；老页面没有 SSR 时再等待 feed 响应。
            try:
                ssr_card = _decamel(json.loads(
                    await page.evaluate(_SSR_NOTE_DETAIL_JS, note_id) or "{}"))
                if ssr_card:
                    result.update(ssr_card)
            except Exception:
                pass
            if not result:
                page_failure = await _xhs_page_failure(page)
            if not result and not page_failure:
                await responses.wait(
                    8000, on_response, ready=lambda: bool(result or api_failure)
                )
            if result:
                content_length = sum(len(str(result.get(name) or "")) for name in (
                    "title", "display_title", "desc", "description"))
                await _xhs_reading_pause(
                    mgr, content_length=max(120, content_length))
            if not result:
                page_failure = page_failure or await _xhs_page_failure(page) or api_failure
        if not result:
            error = (page_failure
                     or "页面已打开，但未读取到笔记详情媒体（页面结构可能已调整，或访问参数已过期）")
    except Exception as e:
        error = f"打开笔记详情失败: {e!r}"
    return (result or None), error


async def _focus_xhs_comment_pane(page) -> bool:
    """将鼠标平滑移入笔记详情右侧可滚动评论容器，确保滚轮事件命中局部滚动区而非左侧媒体区。"""
    for sel in (
        "#noteContainer .note-scroller",
        ".note-scroller",
        "#noteContainer .interaction-container",
        ".interaction-container",
        ".comments-container",
        '[class*="note-scroller"]',
        '[class*="comments-container"]',
        "#noteContainer",
    ):
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=400):
                box = await loc.bounding_box()
                if isinstance(box, dict) and float(box.get("width") or 0) > 32 and float(box.get("height") or 0) > 32:
                    tx, ty = DEFAULT_HUMAN_ENGINE.sample_box_point(box)
                    await DEFAULT_HUMAN_ENGINE.move_mouse(page, tx, ty)
                    return True
        except Exception:
            continue
    return False


async def _nudge_xhs_note_scroller(page) -> bool:
    """定位右侧真正具备溢出高度的滚动容器并执行阻尼滚轮推进。"""
    try:
        box = await page.evaluate(
            """() => {
              const sels = [
                '#noteContainer .note-scroller',
                '.note-scroller',
                '#noteContainer .interaction-container',
                '.interaction-container',
                '.comments-container',
                '[class*="note-scroller"]',
                '[class*="comments-container"]'
              ];
              for (const sel of sels) {
                const el = document.querySelector(sel);
                if (el && el.scrollHeight > el.clientHeight + 8) {
                  const r = el.getBoundingClientRect();
                  if (r.width > 40 && r.height > 40) {
                    return { x: r.x, y: r.y, width: r.width, height: r.height };
                  }
                }
              }
              return null;
            }"""
        )
        if not isinstance(box, dict) or not box.get("width"):
            return False
        tx, ty = DEFAULT_HUMAN_ENGINE.sample_box_point(box)
        await DEFAULT_HUMAN_ENGINE.move_mouse(page, tx, ty)
        await human_scroll(page, distance=560, settle=False)
        return True
    except Exception:
        return False


async def fetch_xhs_comments(mgr: BrowserManager, identity: Identity, note_id: str,
                             known_cids: Set[str], xsec_token: str = "",
                             xsec_source: str = "pc_feed", max_scrolls: int = 6,
                             settle_ms: int = 1600, block_media: bool = True,
                             keep_context: bool = False,
                             include_replies: bool = True,
                             meta_out: Optional[dict] = None,
                             ) -> Tuple[List[dict], str]:
    """打开笔记页，拟人聚焦右侧评论区滚动并拦截 comment/page 与 comment/sub/page。返回 (新评论原始列表, error)。"""
    collected: Dict[str, dict] = {}
    page_batches: List[List[str]] = []
    saw_comment_response = False
    has_more_comments = True
    note_card_meta: dict = {}
    error = ""
    page_failure = ""

    async def on_response(resp):
        nonlocal saw_comment_response, has_more_comments
        url = str(resp.url or "")
        if "xiaohongshu.com" not in url:
            return
        if FEED_API in url:
            try:
                fdata = (await resp.json()).get("data") or {}
                for it in (fdata.get("items") or []):
                    card = it.get("note_card") or {}
                    if str(card.get("note_id") or it.get("id") or "") == note_id or not note_card_meta:
                        note_card_meta.update(card)
                        if it.get("xsec_token") and not note_card_meta.get("xsec_token"):
                            note_card_meta["xsec_token"] = it["xsec_token"]
            except Exception:
                pass
            return
        is_root = COMMENT_API in url
        is_sub = SUB_COMMENT_API in url
        if not is_root and not is_sub:
            return
        try:
            payload = await resp.json()
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        if is_root:
            if resp.status == 200 and (payload.get("success") is True or payload.get("code") == 0):
                saw_comment_response = True
                if "has_more" in data:
                    has_more_comments = bool(data.get("has_more"))
            batch_ids: List[str] = []
            for c in (data.get("comments") or []):
                cid = str(c.get("id") or c.get("comment_id") or "")
                if cid:
                    batch_ids.append(cid)
                    prev = collected.get(cid)
                    if prev and prev.get("sub_comments") and not c.get("sub_comments"):
                        c = {**c, "sub_comments": prev["sub_comments"]}
                    collected[cid] = c
            if batch_ids:
                page_batches.append(batch_ids)
        elif is_sub:
            parsed_q = urllib.parse.parse_qs( urllib.parse.urlsplit(url).query )
            root_id = (parsed_q.get("root_comment_id") or [""])[0]
            sub_rows = data.get("comments") or []
            if root_id and root_id in collected and isinstance(sub_rows, list):
                existing = list(collected[root_id].get("sub_comments") or [])
                seen_sub = {str(s.get("id") or s.get("comment_id") or "") for s in existing if isinstance(s, dict)}
                for sub in sub_rows:
                    sid = str(sub.get("id") or sub.get("comment_id") or "")
                    if sid and sid not in seen_sub:
                        existing.append(sub)
                        seen_sub.add(sid)
                collected[root_id] = {**collected[root_id], "sub_comments": existing}
            else:
                for sub in sub_rows:
                    sid = str(sub.get("id") or sub.get("comment_id") or "")
                    if sid:
                        collected[sid] = sub

    try:
        async with _visible_page_scope(mgr, identity, keep_context, block_media=block_media) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page, lambda r: (COMMENT_API in r.url or SUB_COMMENT_API in r.url) and r.status == 200)
            await page.goto(
                _note_url(note_id, xsec_token, xsec_source),
                wait_until="domcontentloaded", timeout=30000)
            try:
                ssr_card = _decamel(json.loads(
                    await page.evaluate(_SSR_NOTE_DETAIL_JS, note_id) or "{}"))
                if ssr_card:
                    for k, v in ssr_card.items():
                        note_card_meta.setdefault(k, v)
            except Exception:
                pass
            # 首屏评论也可能只存在 SSR 状态中，不再单独发 comment/page。
            try:
                ssr_comments = _decamel(json.loads(
                    await page.evaluate(
                        _SSR_NOTE_COMMENTS_JS, note_id) or "[]"))
                for comment in ssr_comments:
                    cid = str(comment.get("id") or comment.get("comment_id") or "")
                    if cid:
                        collected[cid] = comment
            except Exception:
                pass

            ssr_comment_total: Optional[int] = None
            if note_card_meta:
                s_interact = note_card_meta.get("interact_info") or note_card_meta.get("interactInfo") or {}
                if isinstance(s_interact, dict) and ("comment_count" in s_interact or "commentCount" in s_interact):
                    s_raw_cnt = str(s_interact.get("comment_count") if s_interact.get("comment_count") is not None else s_interact.get("commentCount") or "").strip()
                    if s_raw_cnt in {"0", "评论"}:
                        ssr_comment_total = 0
                    elif s_raw_cnt.isdigit():
                        ssr_comment_total = int(s_raw_cnt)

            if not note_card_meta and not collected and not saw_comment_response:
                page_failure = await _xhs_page_failure(page)

            ssr_satisfied = (
                ssr_comment_total is not None
                and (ssr_comment_total == 0 or (ssr_comment_total > 0 and len(collected) >= ssr_comment_total))
            )

            initial_wait_ms = max(3500, min(8000, int(settle_ms or 1600) * 3))
            if not page_failure and not ssr_satisfied and not collected and not saw_comment_response:
                await responses.wait(initial_wait_ms, on_response)

            if not page_failure:
                await _focus_xhs_comment_pane(page)
                if note_card_meta:
                    caption_len = sum(
                        len(str(note_card_meta.get(k) or ""))
                        for k in ("title", "display_title", "desc")
                    )
                    await _xhs_reading_pause(
                        mgr,
                        content_length=(80 if ssr_satisfied else min(900, max(100, caption_len))),
                    )

                if not ssr_satisfied and not collected and not saw_comment_response:
                    if await _nudge_xhs_note_scroller(page):
                        await responses.wait(2600, on_response)

                if not ssr_satisfied and not collected and not saw_comment_response:
                    page_failure = await _xhs_page_failure(page)

            if not page_failure and not ssr_satisfied:
                stagnant = 0
                for step_idx in range(max(0, int(max_scrolls))):
                    if saw_comment_response and not has_more_comments:
                        break
                    before = len(collected)
                    batches_before = len(page_batches)
                    await _focus_xhs_comment_pane(page)
                    await mgr.xhs_interaction.scroll_step(page)
                    if len(collected) == before:
                        await _nudge_xhs_note_scroller(page)
                    await responses.wait(1800, on_response)
                    fresh_batches = page_batches[batches_before:]
                    # 跳过首屏置顶/高赞老热评后，若后续新翻出的一整页评论全部已知，则自然停止翻页
                    if (
                        known_cids
                        and step_idx >= 1
                        and fresh_batches
                        and all(batch and all(cid in known_cids for cid in batch) for batch in fresh_batches)
                    ):
                        break
                    if len(collected) == before:
                        stagnant += 1
                        if stagnant >= 2:
                            break
                    else:
                        stagnant = 0

                if include_replies and collected:
                    for _ in range(min(3, max(1, int(max_scrolls or 2) // 2))):
                        try:
                            more_btns = page.locator('.show-more, [class*="show-more"]')
                            cnt = await more_btns.count()
                            if cnt <= 0:
                                break
                            clicked_any = False
                            for idx in range(min(cnt, 4)):
                                btn = more_btns.nth(idx)
                                if await btn.is_visible(timeout=300):
                                    await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=2000)
                                    clicked_any = True
                                    await mgr.xhs_interaction.pause(0.42, 0.85)
                            if not clicked_any:
                                break
                            await responses.wait(1600, on_response)
                        except Exception:
                            break

            if not collected and not saw_comment_response:
                page_failure = page_failure or await _xhs_page_failure(page)
        if isinstance(meta_out, dict) and note_card_meta:
            meta_out["note_card"] = note_card_meta
        expected_total = 0
        if note_card_meta:
            interact = note_card_meta.get("interact_info") or note_card_meta.get("interactInfo") or {}
            if isinstance(interact, dict):
                raw_cnt = str(interact.get("comment_count") or interact.get("commentCount") or "0").strip()
                if raw_cnt.isdigit():
                    expected_total = int(raw_cnt)
                elif raw_cnt and raw_cnt != "0":
                    expected_total = 1
        if not collected and not error:
            if page_failure:
                error = page_failure
            elif not saw_comment_response and (not note_card_meta or expected_total > 0):
                error = (
                    "未读取到评论区响应（如仅填写纯笔记 ID，建议改填带 xsec_token 的完整小红书笔记分享链接）"
                    if not xsec_token
                    else "未拦截到评论接口响应（笔记可能不可见，或 xsec_token 已过期）"
                )
    except Exception as e:
        error = f"打开笔记页失败: {e!r}"

    new = [c for cid, c in collected.items() if cid not in known_cids]
    return new, error


_XHS_STATE_USER = """
() => {
  try {
    const marker = 'window.__INITIAL_STATE__=';
    let s = window.__INITIAL_STATE__;
    if (!s || !Object.keys(s).length) {
      for (const script of document.scripts) {
        const text = script.textContent || '';
        const at = text.indexOf(marker);
        if (at < 0) continue;
        try {
          s = (new Function('return (' + text.slice(at + marker.length) + ')'))();
        } catch (e) { s = null; }
        break;
      }
    }
    s = s || {};
    const u = s.user || {};
    // 不同页面结构兜底:登录用户资料可能在 userInfo / loginUser / userPageData
    return u.userInfo || u.loginUser || u.userPageData || u.info || null;
  } catch (e) { return null; }
}
"""


async def fetch_creator_published(mgr: BrowserManager, identity: Identity,
                                  settle_ms: int = 2500, block_media: bool = True
                                  ) -> Tuple[List[dict], str]:
    """打开创作平台「笔记管理」页,拦截它自己发的笔记列表接口,拿到已发布笔记。
    返回 (notes, error)。创作平台接口改版时,这里靠"含 note 列表"的启发式自适应。"""
    collected: Dict[str, dict] = {}
    api_seen: list = []
    error = ""

    async def on_response(resp):
        url = resp.url
        if "creator.xiaohongshu.com" not in url or "/api/" not in url:
            return
        try:
            data = await resp.json()
        except Exception:
            return
        d = data.get("data") if isinstance(data, dict) else None
        if not isinstance(d, dict):
            return
        for key in ("notes", "note_infos", "noteList", "list", "items", "noteInfos"):
            arr = d.get(key)
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                it = arr[0]
                if any(k in it for k in ("noteId", "note_id", "id")):
                    for x in arr:
                        nid = str(x.get("noteId") or x.get("note_id") or x.get("id") or "")
                        if nid:
                            collected[nid] = x
                    api_seen.append(f"{url.split('?')[0].split('xiaohongshu.com')[-1]} key={key} n={len(arr)}")
                    break

    try:
        async with _visible_page_scope(mgr, identity, False, block_media=block_media) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page,
                lambda r: (
                    "creator.xiaohongshu.com" in r.url
                    and "/api/" in r.url and r.status == 200))
            for url in (
                    "https://creator.xiaohongshu.com/new/note-manager",
                    "https://creator.xiaohongshu.com/publish/publish?source=official"):
                await page.goto(
                    url, wait_until="domcontentloaded", timeout=40000)
                if "login" in page.url or "passport" in page.url:
                    error = "logged_out:创作平台未登录"
                    break
                await responses.wait(
                    10000, on_response, ready=lambda: bool(collected))
                if collected:
                    break
                await _scroll_collection(mgr, page, collected, 4)
                if collected:
                    break
            final_url = page.url
        if not collected:
            _log.debug("小红书创作者中心作品为空: final_url=%s api_seen=%s", final_url, api_seen[:8])
    except Exception as e:
        error = f"打开创作平台失败: {e!r}"
    return list(collected.values()), error


async def fetch_xhs_self_profile(mgr: BrowserManager, identity: Identity,
                                 timeout_ms: int = 15000, block_media: bool = False,
                                 include_stats: bool = False,
                                 ) -> Tuple[dict, str]:
    """打开主站首页,拦截 v2/user/me 拿当前登录账号资料。

    ``/user/profile/me`` 已不再稳定触发当前用户接口：页面可能只请求配置和
    未读数，随后一直等到超时。主站首页仍会在初始化导航时请求 ``user/me``，
    因此必须在导航前预先挂好响应等待器，避免漏掉 DOMContentLoaded 之前的响应。
    返回 (user dict, error)。error == "logged_out" 表示登录态失效。"""
    me_data: dict = {}
    other_data: dict = {}
    api_seen = []                 # 看到的小红书 API 请求(诊断用)
    user_me_seen = False
    error = ""

    async def on_response(resp):
        nonlocal user_me_seen
        url = resp.url
        if "xiaohongshu.com" in url and "/api/sns/web/" in url and len(api_seen) < 40:
            api_seen.append(f"{resp.status} {url.split('?')[0].split('xiaohongshu.com')[-1]}")
        try:
            if USER_ME_API in url:
                user_me_seen = True
                d = (await resp.json()).get("data") or {}
                if d:
                    me_data.update(d)
            elif OTHERINFO_API in url:
                d = (await resp.json()).get("data") or {}
                if d:
                    other_data.update(d)
        except Exception:
            pass

    logged_out = False
    final_url = ""
    state_user = None
    has_login_btn = None
    page_failure = ""
    creator_stats: dict = {}
    try:
        async with _visible_page_scope(mgr, identity, False, block_media=block_media) as page:
            page.on("response", on_response)
            # user/me 常在 DOMContentLoaded 前返回，导航前先挂同步事件队列。
            responses = _ResponseInbox(
                page, lambda r: USER_ME_API in r.url and r.status == 200)
            await page.goto(
                f"{_BASE}/",
                wait_until="domcontentloaded", timeout=30000)
            await responses.wait(timeout_ms, on_response)
            final_url = page.url
            if "passport" in final_url or "/login" in final_url:
                logged_out = True
            if me_data.get("guest") is True:
                logged_out = True
            try:
                has_login_btn = await page.get_by_text(
                    "登录", exact=True).first.is_visible(timeout=1200)
            except Exception:
                has_login_btn = None
            authenticated_me = bool(
                me_data.get("guest") is not True
                and (me_data.get("user_id") or me_data.get("red_id"))
            )
            # 首页首帧偶尔短暂显示“登录”；有效 user/me 比瞬态 UI 更权威。
            if has_login_btn is True and not authenticated_me:
                logged_out = True
            if not me_data and not other_data:    # 兜底:读 __INITIAL_STATE__
                try:
                    state_user = await page.evaluate(_XHS_STATE_USER)
                except Exception:
                    state_user = None
            if not authenticated_me and not state_user:
                page_failure = await _xhs_page_failure(page)
            elif include_stats and not logged_out and not other_data:
                # 首页 user/me 不返回粉丝与作品数；显式刷新资料时复用同一页面顺带从创作者中心补齐统计。
                from app.browser.login_xhs import (
                    _collect_xhs_creator_stats,
                    _xhs_creator_login_response_handler,
                )
                creator_resp = _xhs_creator_login_response_handler(creator_stats)
                page.on("response", creator_resp)
                try:
                    await page.goto(
                        "https://creator.xiaohongshu.com/new/home",
                        wait_until="domcontentloaded",
                        timeout=15000,
                        referer=f"{_BASE}/",
                    )
                    c_url = str(getattr(page, "url", "") or "").lower()
                    if "creator.xiaohongshu.com" in c_url and "/login" not in c_url and "passport" not in c_url:
                        await _collect_xhs_creator_stats(page, creator_stats)
                except Exception:
                    pass
                finally:
                    try:
                        page.remove_listener("response", creator_resp)
                    except Exception:
                        pass
    except Exception as e:
        error = f"{e!r}"

    # 合并:me 提供身份(user_id/red_id),otherinfo/创作者中心 提供昵称/头像/粉丝/作品
    result: dict = {}
    if creator_stats:
        for k, v in creator_stats.items():
            if not str(k).startswith("_") and v not in (None, ""):
                result[k] = v
    if other_data:
        result.update(other_data)
    if me_data:
        for k in ("user_id", "red_id", "nickname", "images", "guest"):
            if me_data.get(k) not in (None, ""):
                result[k] = me_data[k]
    if not result and state_user:
        result.update(state_user)

    has_user = bool(result.get("user_id") or result.get("nickname")
                    or result.get("red_id")
                    or (result.get("basic_info") or {}).get("nickname"))
    if logged_out or not has_user:
        if page_failure:
            error = page_failure
        elif logged_out:
            error = "logged_out"
        elif not error:
            error = ("no_user_me_xhr" if not user_me_seen
                     else "user/me 无有效用户字段")
        _log.warning(
            "小红书本人资料未获取: err=%s final_url=%s login_btn=%s guest=%s",
            error, final_url, has_login_btn, me_data.get("guest"),
        )
        _log.debug("小红书本人资料 api_seen(%d)=%s", len(api_seen), api_seen[:25])
        return ({} if logged_out else result), error
    return result, error


async def fetch_xhs_creator_profile(
    mgr: BrowserManager, identity: Identity, timeout_ms: int = 15000,
    include_stats: bool = False,
) -> Tuple[dict, str]:
    """在账号浏览器内打开创作者中心首页验证创作者登录态并提取资料，避免混用裸 HTTP。"""
    from app.browser.login_xhs import (
        _collect_xhs_creator_stats,
        _xhs_creator_login_response_handler,
    )

    creator_data: dict = {}
    error = ""
    logged_out = False
    page_failure = ""
    on_response = _xhs_creator_login_response_handler(creator_data)

    try:
        async with _visible_page_scope(mgr, identity, False) as page:
            page.on("response", on_response)
            responses = _ResponseInbox(
                page,
                lambda r: (
                    "creator.xiaohongshu.com" in r.url
                    and any(p in r.url for p in (
                        "/api/galaxy/user/info",
                        "/api/galaxy/creator/home/personal_info",
                    ))
                    and r.status == 200
                ),
            )
            await page.goto(
                "https://creator.xiaohongshu.com/new/home",
                wait_until="domcontentloaded",
                timeout=30000,
            )
            await responses.wait(timeout_ms, on_response)
            final_url = str(page.url or "").lower()
            if "/login" in final_url or "passport" in final_url:
                logged_out = True
            else:
                page_failure = await _xhs_page_failure(page)
                if not page_failure and "creator.xiaohongshu.com" in final_url:
                    creator_data.setdefault("_creator_ok", True)
                    if include_stats:
                        await _collect_xhs_creator_stats(page, creator_data)
    except Exception as exc:
        error = f"{exc!r}"

    if logged_out:
        return {}, "logged_out"
    if page_failure:
        return {}, page_failure
    if not creator_data:
        return {}, error or "未获取到创作者中心登录态"
    normalized = {
        "user_id": str(creator_data.get("user_id") or creator_data.get("userId") or ""),
        "red_id": str(creator_data.get("red_id") or creator_data.get("redId") or creator_data.get("red_num") or ""),
        "nickname": str(
            creator_data.get("userName")
            or creator_data.get("nickname")
            or creator_data.get("nick_name")
            or creator_data.get("nickName")
            or creator_data.get("name")
            or ""
        ),
        "images": str(
            creator_data.get("userImage")
            or creator_data.get("avatar")
            or creator_data.get("head_img")
            or creator_data.get("headPhoto")
            or ""
        ),
        "ok": 1,
    }
    for stat_key in (
        "fans_count", "fansCount", "fans", "fansNum", "follower_count", "followerCount",
        "follow_count", "followCount", "follows", "following_count", "followingCount",
        "faved_count", "favedCount", "interaction_count", "interactionCount",
        "liked_count", "likedCount", "total_favorited",
        "note_count", "noteCount", "notesCount", "publishNoteCount", "posted_count",
    ):
        if creator_data.get(stat_key) not in (None, ""):
            normalized[stat_key] = creator_data[stat_key]
    return normalized, ""


async def fetch_xhs_home_feed(
    mgr: BrowserManager,
    identity: Identity,
    *,
    max_results: int = 15,
    max_scrolls: int = 3,
    settle_ms: int = 2600,
    keep_context: bool = False,
) -> Tuple[List[dict], str]:
    """在置底可见隔离浏览器中打开小红书发现页(/explore)拦截 homefeed 个性化推荐流。

    严格低频翻页 + 拟人停留，不逐条点进详情，完整保留卡片 xsec_token 与 xsec_source。
    """
    limit = max(1, min(30, int(max_results or 15)))
    rounds = max(1, min(4, int(max_scrolls or 3)))
    collected: Dict[str, dict] = {}
    error = ""
    page_failure = ""
    logged_out = False

    def _ingest_items(items) -> None:
        if not isinstance(items, list):
            return
        for it in items:
            if not isinstance(it, dict):
                continue
            model_type = it.get("model_type") or it.get("modelType")
            if model_type not in (None, "", "note", "normal", "video"):
                continue
            card = it.get("note_card") or it.get("noteCard") or it
            nid = str(
                it.get("id")
                or (card.get("note_id") if isinstance(card, dict) else "")
                or (card.get("id") if isinstance(card, dict) else "")
                or ""
            ).strip()
            if nid and nid not in collected:
                collected[nid] = it

    async def on_response(resp):
        nonlocal logged_out, page_failure
        url = str(resp.url or "")
        if "xiaohongshu.com" not in url:
            return
        if "/api/sns/web/v1/homefeed" not in url:
            return
        if resp.status in (401,):
            logged_out = True
            return
        if resp.status in (406, 461, 471, 429):
            page_failure = f"http_{resp.status}:小红书推荐流触发安全验证/风控"
            return
        try:
            body = await resp.json()
        except Exception:
            return
        if not isinstance(body, dict):
            return
        code = body.get("code")
        if code in (-100, -101, 10001):
            logged_out = True
            return
        if code in (300011, 300012, 300013, 300015, 300031, -510001):
            page_failure = f"xhs_risk_code={code}:{body.get('msg') or '触发小红书风控'}"
            return
        data = body.get("data") or {}
        if isinstance(data, dict):
            _ingest_items(data.get("items"))

    try:
        async with _visible_page_scope(mgr, identity, keep_context) as page:
            page.on("response", on_response)
            inbox = _ResponseInbox(
                page,
                lambda r: "/api/sns/web/v1/homefeed" in str(r.url or "") and r.status == 200,
            )
            await page.goto(f"{_BASE}/explore", wait_until="domcontentloaded", timeout=30000)
            await inbox.wait(max(3500, min(10000, settle_ms * 2)), on_response)
            await mgr.xhs_interaction.pause(1.5, 2.8)

            # 首屏有时通过 SSR __INITIAL_STATE__.feed.feeds 注入，作为接口拦截补充
            if len(collected) < limit:
                try:
                    ssr_feeds = await page.evaluate(
                        """() => {
                            const st = window.__INITIAL_STATE__;
                            const feeds = st && st.feed && st.feed.feeds;
                            if (!feeds) return [];
                            const raw = feeds._rawValue || feeds.value || feeds;
                            return Array.isArray(raw) ? raw.slice(0, 40) : [];
                        }"""
                    )
                    _ingest_items(_decamel(ssr_feeds))
                except Exception:
                    pass

            page_failure = page_failure or await _xhs_page_failure(page)
            stagnant = 0
            for _ in range(rounds):
                if page_failure or logged_out or len(collected) >= limit:
                    break
                before = len(collected)
                await mgr.xhs_interaction.scroll_step(page, distance=920)
                await mgr.xhs_interaction.pause(2.6, 5.2)
                page_failure = page_failure or await _xhs_page_failure(page)
                if len(collected) == before:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
    except Exception as exc:
        error = f"打开小红书发现页失败: {exc!r}"

    if logged_out and not collected:
        return [], "logged_out:小红书登录态已失效，请重新扫码登录"
    if page_failure:
        return list(collected.values())[:limit], page_failure
    if not collected:
        return [], error or "未拦截到小红书首页推荐流（可能未登录或触发验证）"
    return list(collected.values())[:limit], ""
