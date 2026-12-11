"""TikTok Web reads executed inside the account's logged-in page context."""

from __future__ import annotations

from contextlib import suppress
import logging
import re
import time
from typing import Dict, List, Tuple
from urllib.parse import urlsplit

_log = logging.getLogger("creatorhub.browser.tiktok")

_RECOVERABLE_NAV_ERRORS = (
    "err_http_response_code_failure",
    "err_empty_response",
    "err_connection_closed",
    "err_http2_protocol_error",
)
_RECOVERABLE_HTTP_STATUSES = {403, 429, 502, 503, 504}


def _is_recoverable_nav_error(exc: BaseException | None = None, *, http_status: int = 0) -> bool:
    if http_status in _RECOVERABLE_HTTP_STATUSES:
        return True
    if exc is None:
        return False
    low = str(exc).lower()
    return any(tok in low for tok in _RECOVERABLE_NAV_ERRORS)


async def _close_tiktok_page(mgr: BrowserManager, identity: Identity, page) -> None:
    finish = getattr(mgr, "finish_page", None)
    if callable(finish):
        with suppress(Exception):
            await finish(identity, page)
        return
    with suppress(Exception):
        await page.close()


def _context_is_headless(mgr: BrowserManager, identity: Identity) -> bool:
    checker = getattr(mgr, "is_context_headless", None)
    if callable(checker):
        try:
            return bool(checker(identity.key))
        except Exception:
            return False
    return False


async def _goto_tiktok(page, url: str, *, timeout: int = 30000) -> tuple[int, str]:
    response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    status = int(getattr(response, "status", 0) or 0) if response is not None else 0
    return status, str(getattr(page, "url", "") or "")


async def _minimize_headed_page(mgr: BrowserManager, ctx, page) -> None:
    setter = getattr(mgr, "_set_chromium_window_state", None)
    if callable(setter):
        with suppress(Exception):
            await setter(ctx, page, "minimized")


async def _acquire_minimized_headed_page(mgr: BrowserManager, headed_ctx):
    """复用后台有头窗口已最小化的首个 about:blank 标签页，避免 new_page 在 Windows 上把窗口重新弹回前台。"""
    for candidate in list(getattr(headed_ctx, "pages", ()) or ()):
        with suppress(Exception):
            if not candidate.is_closed() and str(getattr(candidate, "url", "") or "") == "about:blank":
                await _minimize_headed_page(mgr, headed_ctx, candidate)
                return candidate, True
    page = await headed_ctx.new_page()
    await _minimize_headed_page(mgr, headed_ctx, page)
    return page, False

from .human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_scroll,
    human_wait,
)
from .identity import Identity
from .manager import BrowserManager
from .storage_state import capture_context_storage_state
from ..platforms.tiktok.extract import (
    _int as _tk_int,
    extract_tiktok_author_stats,
    flatten_tiktok_comments,
    parse_tiktok_app_context,
    parse_tiktok_user,
    parse_tiktok_user_detail,
)
from ..platforms.tiktok.urls import (
    COMMENT_LIST_API,
    COMMENT_REPLY_API,
    SEARCH_USER_API,
    SEARCH_VIDEO_API,
    user_search_url,
    video_search_url,
    video_url,
    profile_url,
)
from ..platforms.tiktok.protocol import (
    protocol_summary,
    signed_request_evidence,
)


_VIDEO_PATH_RE = re.compile(r"/@([^/?#]+)/video/(\d+)", re.I)


def _walk_lists(value, keys: tuple[str, ...]) -> list[dict]:
    """Return dict rows only from arrays whose field name is explicitly allowed."""
    output: list[dict] = []
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            for row in current:
                if isinstance(row, (dict, list)):
                    stack.append(row)
        elif isinstance(current, dict):
            for key, child in current.items():
                if key in keys and isinstance(child, list):
                    output.extend(row for row in child if isinstance(row, dict))
                elif isinstance(child, (dict, list)):
                    stack.append(child)
    return output


def _tiktok_item(value: dict) -> dict:
    if not isinstance(value, dict):
        return {}
    item = value.get("item") or value.get("aweme_info") \
        or value.get("itemStruct") or value
    return item if isinstance(item, dict) else {}


def _tiktok_item_id(value: dict) -> str:
    item = _tiktok_item(value)
    return str(item.get("id") or item.get("aweme_id")
               or item.get("itemId") or "")


def _search_items_from_payload(payload) -> list[dict]:
    """Extract video-shaped items from API and hydration payload variants."""
    output: dict[str, dict] = {}
    stack = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            stack.extend(current)
            continue
        if not isinstance(current, dict):
            continue
        item = _tiktok_item(current)
        item_id = _tiktok_item_id(item)
        author = item.get("author") if isinstance(item, dict) else None
        if item_id and isinstance(author, dict):
            output.setdefault(item_id, current)
        stack.extend(child for child in current.values()
                     if isinstance(child, (dict, list)))
    return list(output.values())


async def _page_hydration_payloads(page) -> list:
    try:
        values = await page.evaluate("""() => {
          const out = [];
          const ids = ['__UNIVERSAL_DATA_FOR_REHYDRATION__', 'SIGI_STATE',
                       '__NEXT_DATA__'];
          for (const id of ids) {
            const el = document.getElementById(id);
            if (!el || !el.textContent) continue;
            try { out.push(JSON.parse(el.textContent)); } catch (_) {}
          }
          return out;
        }""")
        return values if isinstance(values, list) else []
    except Exception:
        return []


def _item_richness(raw: dict) -> int:
    """Rank API/hydration items above sparse DOM video-card stubs."""
    item = _tiktok_item(raw)
    if not item:
        return 0
    score = 0
    if isinstance(item.get("authorStatsV2"), dict) or isinstance(item.get("authorStats"), dict):
        score += 4
    stats_v2 = item.get("statsV2")
    stats = item.get("stats") or item.get("statistics")
    if isinstance(stats_v2, dict) and stats_v2:
        score += 3
    elif isinstance(stats, dict) and len(stats) >= 2:
        score += 3
    elif isinstance(stats, dict) and stats:
        score += 1
    if item.get("createTime") or item.get("create_time"):
        score += 2
    return score


def _store_tiktok_item(collected: Dict[str, dict], item_id: str, raw: dict) -> bool:
    """Insert ``raw`` or upgrade a sparser DOM stub in place. Returns True iff newly added."""
    if not item_id:
        return False
    existing = collected.get(item_id)
    if existing is None:
        collected[item_id] = raw
        return True
    if _item_richness(raw) > _item_richness(existing):
        collected[item_id] = raw
    return False


async def _page_video_cards(page) -> list[dict]:
    """Read rendered cards when TikTok changes or suppresses search/profile XHR."""
    try:
        rows = await page.evaluate(r"""() => {
          const rows = [];
          const seen = new Set();
          for (const anchor of document.querySelectorAll('a[href*="/video/"]')) {
            const href = anchor.href || '';
            const match = href.match(/\/@([^/?#]+)\/video\/(\d+)/i);
            if (!match || seen.has(match[2])) continue;
            seen.add(match[2]);
            const card = anchor.closest('[data-e2e="user-post-item"], [data-e2e*="search"], article, li, div') || anchor;
            const video = card.querySelector('video');
            const image = card.querySelector('img');
            const viewEl = anchor.querySelector('[data-e2e="video-views"], strong[data-e2e*="view"]')
              || card.querySelector('[data-e2e="video-views"], strong[data-e2e*="view"]');
            const viewsText = (viewEl && viewEl.textContent ? viewEl.textContent : '').trim();
            const text = (anchor.getAttribute('aria-label') || card.innerText || '').trim();
            rows.push({
              item: {
                id: match[2], desc: text.slice(0, 500),
                author: { uniqueId: decodeURIComponent(match[1]) },
                stats: viewsText ? { playCount: viewsText } : {},
                video: {
                  playAddr: { urlList: video && video.src ? [video.src] : [] },
                  cover: { urlList: image && image.src ? [image.src] : [] }
                }
              }
            });
          }
          return rows;
        }""")
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


async def _read_profile_page_detail(page, unique_id: str = "") -> dict | None:
    """Read exact creator stats from TikTok profile ``webapp.user-detail`` or DOM counters."""
    clean_uid = str(unique_id or "").strip().lstrip("@").lower()
    try:
        data = await page.evaluate("""() => {
          let detail = null;
          const el = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__');
          if (el && el.textContent) {
            try {
              const parsed = JSON.parse(el.textContent);
              detail = parsed?.__DEFAULT_SCOPE__?.['webapp.user-detail'] || null;
            } catch (_) {}
          }
          const readText = (sel) => {
            const node = document.querySelector(sel);
            return node ? String(node.textContent || '').trim() : null;
          };
          return {
            detail,
            followers: readText('[data-e2e="followers-count"]'),
            following: readText('[data-e2e="following-count"]'),
            likes: readText('[data-e2e="likes-count"]'),
          };
        }""")
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    parsed = parse_tiktok_user_detail(data.get("detail") or {})
    if parsed:
        parsed_uid = str(parsed.get("unique_id") or "").strip().lstrip("@").lower()
        if clean_uid and parsed_uid and parsed_uid != clean_uid:
            parsed = None
    dom_followers = data.get("followers")
    dom_following = data.get("following")
    dom_likes = data.get("likes")
    has_dom = any(v not in (None, "") for v in (dom_followers, dom_following, dom_likes))
    if parsed and parsed.get("has_stats"):
        return parsed
    if has_dom:
        out = dict(parsed or {})
        out["follower_count"] = _tk_int(dom_followers) if dom_followers not in (None, "") else int(out.get("follower_count") or 0)
        out["following_count"] = _tk_int(dom_following) if dom_following not in (None, "") else int(out.get("following_count") or 0)
        out["total_favorited"] = _tk_int(dom_likes) if dom_likes not in (None, "") else int(out.get("total_favorited") or 0)
        out["has_stats"] = True
        out["_dom_only"] = True
        return out
    return parsed


def _merge_profile_detail(profile: dict, detail: dict | None) -> dict:
    """Merge ``webapp.user-detail`` / DOM profile stats into homepage ``app-context`` profile."""
    if not isinstance(detail, dict):
        return profile
    merged = dict(profile)
    for field in ("uid", "sec_uid", "unique_id", "nickname", "avatar", "signature"):
        if not merged.get(field) and detail.get(field):
            merged[field] = detail[field]
    if detail.get("has_stats"):
        merged["follower_count"] = int(detail.get("follower_count") or 0)
        merged["following_count"] = int(detail.get("following_count") or 0)
        merged["total_favorited"] = int(detail.get("total_favorited") or 0)
        if not detail.get("_dom_only") or int(detail.get("video_count") or 0) > 0:
            merged["video_count"] = int(detail.get("video_count") or 0)
        merged["has_stats"] = True
    return merged


async def _trigger_video_search(page, keyword: str) -> bool:
    for selector in (
            'input[data-e2e="search-user-input"]',
            'input[type="search"]',
            'input[placeholder*="Search"]'):
        try:
            field = page.locator(selector).first
            if await field.count() and await field.is_visible():
                await DEFAULT_HUMAN_ENGINE.type_text(field, keyword, page=page, timeout=4000)
                await human_wait(page, 180)
                await field.press("Enter")
                await human_wait(page, 1500)
                return True
        except Exception:
            continue
    return False


async def _merge_page_items(page, collected: Dict[str, dict]) -> int:
    before = len(collected)
    for payload in await _page_hydration_payloads(page):
        for raw in _search_items_from_payload(payload):
            item_id = _tiktok_item_id(raw)
            if item_id:
                _store_tiktok_item(collected, item_id, raw)
    for raw in await _page_video_cards(page):
        item_id = _tiktok_item_id(raw)
        if item_id:
            _store_tiktok_item(collected, item_id, raw)
    return len(collected) - before


async def _wait_for_tiktok_search_results(
        page, collected: Dict[str, dict], *, timeout_ms: int = 20000) -> bool:
    """Wait for slow proxy/render paths without sleeping the full timeout."""
    deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000
    while time.monotonic() < deadline:
        await _merge_page_items(page, collected)
        if collected:
            return True
        await human_wait(page, 750)
    await _merge_page_items(page, collected)
    return bool(collected)


def _request_headers(request) -> dict:
    headers = getattr(request, "headers", {}) or {}
    return headers if isinstance(headers, dict) else {}


async def _page_signer_capabilities(page) -> dict:
    try:
        value = await page.evaluate("""() => ({
          byted_acrawler: !!window.byted_acrawler,
          frontierSign: typeof window.byted_acrawler?.frontierSign === 'function',
          webmssdk: !!window._webmssdk,
          universalHydration: !!document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__')
        })""")
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _is_tiktok_region_blocked_url(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host and not (host == "tiktok.com" or host.endswith(".tiktok.com")):
        return False
    return (parsed.path or "").rstrip("/").lower() == "/about"


async def _page_failure(page) -> str:
    current = str(getattr(page, "url", "") or "").lower()
    if "/login" in current or "login?" in current:
        return "logged_out:登录态失效,请重新登录"
    if _is_tiktok_region_blocked_url(current):
        return "region_blocked:TikTok 当前出口地区不支持访问(已跳转 /about)，请更换支持地区的代理节点"
    try:
        body = (await page.locator("body").inner_text(timeout=1500)).lower()
    except Exception:
        body = ""
    if any(token in body for token in ("captcha", "verify to continue", "security verification")):
        return "captcha: TikTok 要求安全验证"
    return ""


async def fetch_tiktok_search(
        mgr: BrowserManager, identity: Identity, keyword: str, *,
        max_results: int = 20, max_scrolls: int = 12, stagnant_limit: int = 3,
        block_media: bool = False, diagnostics: dict | None = None,
        initial_wait_ms: int = 20000) -> Tuple[List[dict], str]:
    collected: Dict[str, dict] = {}
    seen_responses = 0
    seen_search_paths: set[str] = set()
    signed_requests: dict[str, dict] = {}
    page = await mgr.new_page(identity, block_media)

    def on_request(request):
        low = str(getattr(request, "url", "") or "").lower()
        if "/api/search/" not in low:
            return
        evidence = signed_request_evidence(request.url, _request_headers(request))
        key = evidence.get("path") or request.url.split("?", 1)[0]
        previous = signed_requests.get(key)
        if evidence.get("signed") or previous is None:
            signed_requests[key] = evidence

    async def on_response(response):
        nonlocal seen_responses
        low = str(response.url or "").lower()
        if "/api/search/" in low:
            seen_search_paths.add(low.split("?", 1)[0])
        if (SEARCH_VIDEO_API not in response.url
                and "/api/search/item/" not in low
                and "/api/search/general/" not in low) \
                or response.status != 200:
            return
        seen_responses += 1
        try:
            payload = await response.json()
        except Exception:
            return
        rows = _search_items_from_payload(payload)
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            aweme_id = _tiktok_item_id(raw)
            if aweme_id:
                _store_tiktok_item(collected, aweme_id, raw)

    page.on("request", on_request)
    page.on("response", on_response)
    try:
        await page.goto(video_search_url(keyword), wait_until="domcontentloaded", timeout=30000)
        failure = await _page_failure(page)
        if failure:
            return [], failure
        await _wait_for_tiktok_search_results(
            page, collected, timeout_ms=initial_wait_ms)
        # The preview endpoint can answer successfully with an empty shell before
        # the search UI commits its query.  A response is therefore not evidence
        # that results have been requested; actively submit the visible search
        # field whenever the first adaptive wait produced no cards.
        if not collected:
            await _trigger_video_search(page, keyword)
            failure = await _page_failure(page)
            if failure:
                return [], failure
            await _wait_for_tiktok_search_results(
                page, collected, timeout_ms=min(18000, initial_wait_ms))
        stagnant = 0
        for _ in range(max(1, min(40, int(max_scrolls or 1)))):
            before = len(collected)
            await human_scroll(page, settle=False)
            await human_wait(page, 900)
            await _merge_page_items(page, collected)
            if len(collected) >= max_results:
                break
            stagnant = stagnant + 1 if len(collected) == before else 0
            if stagnant >= max(1, int(stagnant_limit or 1)):
                break
        if collected:
            error = ""
        elif seen_responses:
            error = "TikTok 搜索已响应，但本次结果为空"
        else:
            paths = "、".join(sorted(seen_search_paths)[:4])
            error = ("TikTok 搜索页未返回作品；已尝试接口、页面内嵌数据和可见作品卡"
                     + (f"（观察到：{paths}）" if paths else ""))
        return list(collected.values())[:max_results], error
    except Exception as exc:
        _log.warning(
            "TikTok 搜索页面异常 account=%s keyword=%s headless=%s block_media=%s err=%s",
            identity.account_id, keyword, _context_is_headless(mgr, identity),
            block_media, exc,
        )
        return list(collected.values())[:max_results], f"TikTok 搜索失败: {exc}"
    finally:
        if diagnostics is not None:
            diagnostics.update(protocol_summary())
            diagnostics.update({
                "keyword": str(keyword or ""),
                "observed_search_paths": sorted(seen_search_paths),
                "search_response_count": seen_responses,
                "result_count": len(collected),
                "signed_requests": list(signed_requests.values()),
                "page_signer": await _page_signer_capabilities(page),
            })
        await _close_tiktok_page(mgr, identity, page)


async def probe_tiktok_protocol(
        mgr: BrowserManager, identity: Identity, keyword: str = "claude", *,
        timeout_ms: int = 20000) -> dict:
    diagnostics: dict = {}
    items, error = await fetch_tiktok_search(
        mgr, identity, keyword, max_results=3, max_scrolls=1,
        stagnant_limit=1, block_media=False, diagnostics=diagnostics,
        initial_wait_ms=timeout_ms)
    diagnostics["ok"] = bool(items) and not error
    diagnostics["error"] = error
    diagnostics["sample_item_ids"] = [
        _tiktok_item_id(item) for item in items if _tiktok_item_id(item)
    ][:3]
    return diagnostics


async def fetch_tiktok_profile_works(
        mgr: BrowserManager, identity: Identity, unique_id: str, *,
        max_results: int = 100, max_scrolls: int = 14,
        block_media: bool = False,
        known_ids: set[str] | None = None,
        stop_before: int = 0,
        min_scrolls: int = 2,
        author_stats_out: dict | None = None) -> Tuple[List[dict], str]:
    """Read a creator's public profile works with multi-stroke human scrolling, DOM fallback,
    and automatic minimized headed retry when headless navigation hits TikTok WAF."""
    unique_id = str(unique_id or "").strip().lstrip("@")
    if not unique_id:
        return [], "missing_uid:TikTok 账号缺 unique_id，请先刷新账号资料"
    known = set(known_ids or ())
    target_url = profile_url(unique_id)

    def _item_ts(raw: dict) -> int:
        item = _tiktok_item(raw)
        try:
            ts = int(item.get("createTime") or item.get("create_time") or 0)
        except (TypeError, ValueError):
            return 0
        return ts // 1000 if ts > 10_000_000_000 else ts

    def _page_hits_boundary(rows: List[dict]) -> bool:
        ids = [_tiktok_item_id(r) for r in rows if _tiktok_item_id(r)]
        if not ids:
            return False
        if known and all(iid in known for iid in ids):
            return True
        if stop_before:
            times = [_item_ts(r) for r in rows]
            return bool(times) and all(ts and ts < stop_before for ts in times)
        return False

    async def _run_on_page(page, *, is_headed: bool) -> tuple[List[dict], str, bool]:
        collected: Dict[str, dict] = {}
        response_pages: List[List[dict]] = []
        seen_post_response = False
        post_response_count = 0
        last_has_more: bool | None = None

        async def on_response(response):
            nonlocal seen_post_response, post_response_count, last_has_more
            low = str(response.url or "").lower()
            if ("/api/post/item_list/" not in low
                    and "/api/user/list/" not in low) or response.status != 200:
                return
            seen_post_response = True
            post_response_count += 1
            try:
                payload = await response.json()
            except Exception:
                return
            if isinstance(payload, dict) and ("hasMore" in payload or "has_more" in payload):
                raw_more = payload.get("hasMore") if "hasMore" in payload else payload.get("has_more")
                last_has_more = bool(raw_more) and str(raw_more).strip().lower() not in {"0", "false"}
            batch: List[dict] = []
            for raw in _search_items_from_payload(payload):
                item_id = _tiktok_item_id(raw)
                if item_id:
                    if _store_tiktok_item(collected, item_id, raw):
                        batch.append(raw)
            response_pages.append(batch)

        async def _capture_author_stats() -> None:
            if author_stats_out is None:
                return
            astats = extract_tiktok_author_stats(list(collected.values()))
            if not astats.get("has_stats"):
                detail = await _read_profile_page_detail(page, unique_id)
                if detail and detail.get("has_stats"):
                    astats = {
                        "follower_count": int(detail.get("follower_count") or 0),
                        "following_count": int(detail.get("following_count") or 0),
                        "video_count": int(detail.get("video_count") or 0),
                        "total_favorited": int(detail.get("total_favorited") or 0),
                        "has_stats": True,
                    }
            if astats.get("has_stats"):
                author_stats_out.clear()
                author_stats_out.update(astats)

        page.on("response", on_response)
        http_status = 0
        final_url = ""
        try:
            http_status, final_url = await _goto_tiktok(page, target_url, timeout=30000)
            if _is_recoverable_nav_error(http_status=http_status):
                _log.warning(
                    "TikTok 主页作品导航返回异常状态 account=%s uid=%s status=%d final_url=%s headed=%s block_media=%s",
                    identity.account_id, unique_id, http_status, final_url, is_headed, block_media,
                )
                return [], f"TikTok 本账号作品读取失败: HTTP {http_status}", True
            await human_wait(page, 1400)
            failure = await _page_failure(page)
            if failure:
                _log.warning(
                    "TikTok 主页作品页受限 account=%s uid=%s status=%d final_url=%s err=%s",
                    identity.account_id, unique_id, http_status, final_url, failure,
                )
                return [], failure, False
            await _merge_page_items(page, collected)
            stagnant = 0
            scroll_limit = max(1, min(100, int(max_scrolls or 1)))
            min_rounds = max(1, min(int(min_scrolls or 1), scroll_limit))
            for scroll_index in range(scroll_limit):
                if max_results and len(collected) >= max_results:
                    break
                before = len(collected)
                resp_before = post_response_count
                pages_before = len(response_pages)
                for _ in range(4):
                    stroke_distance = int(DEFAULT_HUMAN_ENGINE.rng.randint(900, 1400))
                    await human_scroll(page, distance=stroke_distance, settle=False)
                    await human_wait(page, 320)
                    if post_response_count > resp_before or (max_results and len(collected) >= max_results):
                        break
                await human_wait(page, 650 if post_response_count > resp_before else 1200)
                await _merge_page_items(page, collected)
                if max_results and len(collected) >= max_results:
                    break
                fresh_pages = response_pages[pages_before:]
                if scroll_index + 1 >= min_rounds and any(_page_hits_boundary(p) for p in fresh_pages):
                    break
                if len(collected) == before:
                    if collected and last_has_more is False:
                        break
                    if collected and last_has_more is True and stagnant < 3:
                        await human_scroll(page, distance=320, direction=-1, settle=False)
                        await human_wait(page, 260)
                        await human_scroll(
                            page,
                            distance=int(DEFAULT_HUMAN_ENGINE.rng.randint(1050, 1450)),
                            settle=False,
                        )
                        await human_wait(page, 1100)
                        await _merge_page_items(page, collected)
                        if len(collected) > before:
                            stagnant = 0
                            continue
                    stagnant += 1
                    stagnant_limit = 4 if last_has_more is True else 3
                    if collected and scroll_index + 1 >= min_rounds and stagnant >= stagnant_limit:
                        break
                else:
                    stagnant = 0
            if collected:
                await _capture_author_stats()
                out = list(collected.values())
                return (out[:max_results] if max_results else out), "", False
            if seen_post_response:
                await _capture_author_stats()
                return [], "TikTok 本账号主页已响应，但没有已发布作品", False
            _log.warning(
                "TikTok 主页未读取到作品 account=%s uid=%s status=%d final_url=%s headed=%s block_media=%s",
                identity.account_id, unique_id, http_status, final_url, is_headed, block_media,
            )
            return [], "TikTok 本账号主页未读取到作品卡片或作品接口", (not is_headed)
        except Exception as exc:
            recoverable = _is_recoverable_nav_error(exc, http_status=http_status)
            _log.warning(
                "TikTok 主页作品读取异常 account=%s uid=%s status=%d final_url=%s headed=%s block_media=%s recoverable=%s err=%s",
                identity.account_id, unique_id, http_status, final_url,
                is_headed, block_media, recoverable, exc,
            )
            out = list(collected.values())
            return (out[:max_results] if max_results else out), f"TikTok 本账号作品读取失败: {exc}", recoverable

    page = await mgr.new_page(identity, block_media)
    was_headless = _context_is_headless(mgr, identity)
    try:
        items, err, should_retry = await _run_on_page(page, is_headed=not was_headless)
    finally:
        await _close_tiktok_page(mgr, identity, page)

    if not items and should_retry and (was_headless or block_media):
        temp_headed = getattr(mgr, "temporary_headed_context", None)
        if callable(temp_headed):
            _log.info(
                "TikTok 主页作品无头受阻，切换后台有头浏览器重试 account=%s uid=%s",
                identity.account_id, unique_id,
            )
            with suppress(Exception):
                await mgr.close_context(identity.key)
            try:
                try:
                    lease = temp_headed(identity, minimized=True)
                except TypeError:
                    lease = temp_headed(identity)
                async with lease as headed_ctx:
                    headed_page, reused_startup = await _acquire_minimized_headed_page(
                        mgr, headed_ctx
                    )
                    try:
                        items, err, _ = await _run_on_page(headed_page, is_headed=True)
                    finally:
                        if not reused_startup:
                            with suppress(Exception):
                                await headed_page.close()
            except Exception as exc:
                _log.warning(
                    "TikTok 主页作品有头回退异常 account=%s uid=%s err=%s",
                    identity.account_id, unique_id, exc,
                )
                err = f"TikTok 本账号作品读取失败: {exc}"
    return items, err


async def fetch_tiktok_users(
        mgr: BrowserManager, identity: Identity, keyword: str, *,
        max_results: int = 50, max_scrolls: int = 12,
        block_media: bool = False) -> Tuple[List[dict], str]:
    collected: Dict[str, dict] = {}
    page = await mgr.new_page(identity, block_media)

    async def on_response(response):
        if SEARCH_USER_API not in response.url or response.status != 200:
            return
        try:
            payload = await response.json()
        except Exception:
            return
        rows = payload.get("user_list") or payload.get("users") or []
        if not isinstance(rows, list):
            rows = _walk_lists(payload, ("user_list", "users"))
        for raw in rows:
            user = parse_tiktok_user(raw)
            if user:
                key = user["sec_uid"] or user["uid"] or user["unique_id"]
                collected.setdefault(key, user)

    page.on("response", on_response)
    try:
        await page.goto(user_search_url(keyword), wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, 1400)
        failure = await _page_failure(page)
        if failure:
            return [], failure
        for _ in range(max(1, min(40, int(max_scrolls or 1)))):
            before = len(collected)
            await human_scroll(page, settle=False)
            await human_wait(page, 850)
            if len(collected) >= max_results or (collected and len(collected) == before):
                break
        return list(collected.values())[:max_results], ""
    except Exception as exc:
        _log.warning(
            "TikTok 用户搜索异常 account=%s keyword=%s err=%s",
            identity.account_id, keyword, exc,
        )
        return list(collected.values())[:max_results], f"TikTok 用户搜索失败: {exc}"
    finally:
        await _close_tiktok_page(mgr, identity, page)


async def fetch_tiktok_self_profile(
        mgr: BrowserManager, identity: Identity, *,
        block_media: bool = False,
        captured_state: dict | None = None) -> Tuple[dict | None, str]:
    """Read the authenticated account from TikTok hydration, with minimized headed retry on WAF blocks."""
    home_url = "https://www.tiktok.com/"

    async def _capture_state(ctx) -> None:
        if captured_state is None or ctx is None:
            return
        with suppress(Exception):
            live = await capture_context_storage_state(ctx, platform="tiktok")
            if isinstance(live, dict) and isinstance(live.get("cookies"), list) and live["cookies"]:
                captured_state.clear()
                captured_state.update(live)

    async def _run_on_page(page, *, is_headed: bool) -> tuple[dict | None, str, bool]:
        http_status = 0
        final_url = ""
        try:
            http_status, final_url = await _goto_tiktok(page, home_url, timeout=30000)
            if _is_recoverable_nav_error(http_status=http_status):
                _log.warning(
                    "TikTok 本人资料首页返回异常状态 account=%s status=%d final_url=%s headed=%s block_media=%s",
                    identity.account_id, http_status, final_url, is_headed, block_media,
                )
                return None, f"TikTok 本人资料读取失败: HTTP {http_status}", True
            await human_wait(page, 1200)
            failure = await _page_failure(page)
            if failure:
                _log.warning(
                    "TikTok 本人资料页受限 account=%s status=%d final_url=%s headed=%s err=%s",
                    identity.account_id, http_status, final_url, is_headed, failure,
                )
                return None, failure, False
            diag = await page.evaluate("""() => {
              const el = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__');
              if (!el || !el.textContent) return { has_el: false, ctx: null };
              try {
                const parsed = JSON.parse(el.textContent);
                const ctx = parsed?.__DEFAULT_SCOPE__?.['webapp.app-context'] || null;
                return { has_el: true, ctx };
              } catch (_) {
                return { has_el: true, parse_err: true, ctx: null };
              }
            }""")
            context = diag.get("ctx") if isinstance(diag, dict) else None
            profile = parse_tiktok_app_context(context or {})
            if profile:
                if not profile.get("has_stats") and profile.get("unique_id"):
                    try:
                        d_status, _ = await _goto_tiktok(
                            page, profile_url(profile["unique_id"]), timeout=25000
                        )
                        if d_status in (0, 200):
                            await human_wait(page, 900)
                            detail = await _read_profile_page_detail(page, profile["unique_id"])
                            if detail:
                                profile = _merge_profile_detail(profile, detail)
                    except Exception as exc:
                        _log.debug(
                            "TikTok 个人页粉丝数据补齐失败 account=%s uid=%s err=%s",
                            identity.account_id, profile.get("unique_id"), exc,
                        )
                await _capture_state(getattr(page, "context", None))
                return profile, "", False
            has_session_cookie = None
            try:
                ctx_obj = getattr(page, "context", None)
                if ctx_obj is not None:
                    cookies = await ctx_obj.cookies("https://www.tiktok.com/")
                    has_session_cookie = any(
                        c.get("name") in ("sessionid", "sessionid_ss", "sid_tt")
                        and c.get("value")
                        for c in cookies
                    )
            except Exception:
                has_session_cookie = None
            has_login_btn = None
            try:
                has_login_btn = bool(await page.evaluate("""() => {
                  const btn = document.querySelector('#header-login-button, [data-e2e="top-login-button"]');
                  if (!btn) return false;
                  const r = btn.getBoundingClientRect();
                  return r.width > 0 && r.height > 0;
                }"""))
            except Exception:
                has_login_btn = None

            if has_session_cookie is False:
                _log.warning(
                    "TikTok 浏览器会话缺少登录 Cookie account=%s final_url=%s headed=%s",
                    identity.account_id, final_url, is_headed,
                )
                return None, "logged_out:TikTok 登录态已失效(缺少会话 Cookie)，请重新登录", False
            if bool(context) and (has_login_btn is True or is_headed):
                _log.warning(
                    "TikTok 首页已加载但呈未登录态 account=%s status=%d final_url=%s headed=%s login_btn=%s",
                    identity.account_id, http_status, final_url, is_headed, has_login_btn,
                )
                return None, "logged_out:TikTok 首页呈未登录态，请重新登录", False

            _log.warning(
                "TikTok 首页未读取到登录账号资料 account=%s status=%d final_url=%s headed=%s block_media=%s has_rehydration=%s has_ctx=%s login_btn=%s session_cookie=%s",
                identity.account_id, http_status, final_url, is_headed, block_media,
                bool(isinstance(diag, dict) and diag.get("has_el")),
                bool(context),
                has_login_btn,
                has_session_cookie,
            )
            return None, "TikTok 首页未读取到登录账号资料", (not is_headed)
        except Exception as exc:
            recoverable = _is_recoverable_nav_error(exc, http_status=http_status)
            _log.warning(
                "TikTok 本人资料读取异常 account=%s status=%d final_url=%s headed=%s block_media=%s recoverable=%s err=%s",
                identity.account_id, http_status, final_url, is_headed, block_media, recoverable, exc,
            )
            return None, f"TikTok 本人资料读取失败: {exc}", recoverable

    page = await mgr.new_page(identity, block_media)
    was_headless = _context_is_headless(mgr, identity)
    try:
        profile, err, should_retry = await _run_on_page(page, is_headed=not was_headless)
    finally:
        await _close_tiktok_page(mgr, identity, page)

    if profile is None and should_retry and (was_headless or block_media):
        temp_headed = getattr(mgr, "temporary_headed_context", None)
        if callable(temp_headed):
            _log.info(
                "TikTok 本人资料无头受阻，切换后台有头浏览器重试 account=%s",
                identity.account_id,
            )
            with suppress(Exception):
                await mgr.close_context(identity.key)
            try:
                try:
                    lease = temp_headed(identity, minimized=True)
                except TypeError:
                    lease = temp_headed(identity)
                async with lease as headed_ctx:
                    headed_page, reused_startup = await _acquire_minimized_headed_page(
                        mgr, headed_ctx
                    )
                    try:
                        profile, err, _ = await _run_on_page(headed_page, is_headed=True)
                    finally:
                        if not reused_startup:
                            with suppress(Exception):
                                await headed_page.close()
            except Exception as exc:
                _log.warning(
                    "TikTok 本人资料有头回退异常 account=%s err=%s",
                    identity.account_id, exc,
                )
                err = f"TikTok 本人资料读取失败: {exc}"
    return profile, err


async def _expand_reply_threads(page, max_clicks: int = 12) -> None:
    selectors = (
        'button:has-text("View more replies")',
        'button:has-text("View replies")',
        '[data-e2e*="view-more-repl"]',
    )
    clicked = 0
    for selector in selectors:
        locator = page.locator(selector)
        try:
            count = min(await locator.count(), max_clicks - clicked)
        except Exception:
            count = 0
        for index in range(count):
            try:
                button = locator.nth(index)
                if await button.is_visible():
                    await DEFAULT_HUMAN_ENGINE.click_locator(button, page=page, timeout=2500)
                    clicked += 1
                    await human_wait(page, 300)
            except Exception:
                continue
            if clicked >= max_clicks:
                return


async def fetch_tiktok_comments(
        mgr: BrowserManager, identity: Identity, aweme_id: str,
        known_ids: set[str] | None = None, *, max_comments: int = 20,
        max_scrolls: int = 12, include_replies: bool = False,
        block_media: bool = False, author_unique_id: str = "",
        target_url: str = "") -> Tuple[List[dict], str]:
    known_ids = known_ids or set()
    collected: Dict[str, dict] = {}
    page = await mgr.new_page(identity, block_media)

    async def on_response(response):
        if (COMMENT_LIST_API not in response.url and COMMENT_REPLY_API not in response.url) \
                or response.status != 200:
            return
        try:
            payload = await response.json()
        except Exception:
            return
        comments = payload.get("comments") or payload.get("comment_list") or []
        parent = ""
        if COMMENT_REPLY_API in response.url:
            try:
                from urllib.parse import parse_qs, urlsplit
                query = parse_qs(urlsplit(response.url).query)
                parent = str((query.get("comment_id") or query.get("item_id") or [""])[0])
            except Exception:
                parent = ""
        rows = flatten_tiktok_comments(
            comments if isinstance(comments, list) else [],
            include_replies=include_replies and not parent)
        for raw in rows:
            cid = str(raw.get("cid") or raw.get("id") or raw.get("comment_id") or "")
            if cid and cid not in known_ids:
                value = dict(raw)
                if parent:
                    value.setdefault("reply_id", parent)
                collected.setdefault(cid, value)

    page.on("response", on_response)
    try:
        url = str(target_url or "").strip() or video_url(aweme_id, author_unique_id)
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, 1400)
        failure = await _page_failure(page)
        if failure:
            return [], failure
        for _ in range(max(1, min(30, int(max_scrolls or 1)))):
            if include_replies:
                await _expand_reply_threads(page)
            await human_scroll(page, settle=False)
            await human_wait(page, 750)
            if len(collected) >= max_comments:
                break
        if not include_replies:
            collected = {key: value for key, value in collected.items()
                         if not (value.get("reply_id") or value.get("replyId"))}
        return list(collected.values())[:max_comments], ""
    except Exception as exc:
        _log.warning(
            "TikTok 评论抓取异常 account=%s aweme_id=%s err=%s",
            identity.account_id, aweme_id, exc,
        )
        return list(collected.values())[:max_comments], f"TikTok 评论抓取失败: {exc}"
    finally:
        await _close_tiktok_page(mgr, identity, page)


async def fetch_tiktok_home_feed(
    mgr: BrowserManager,
    identity: Identity,
    *,
    max_results: int = 20,
    max_scrolls: int = 3,
    settle_ms: int = 2800,
    block_media: bool = False,
) -> Tuple[List[dict], str]:
    """在账号隔离浏览器中打开 TikTok For You 首页并拦截 /api/recommend/item_list/ 推荐流。"""
    import random

    limit = max(1, min(35, int(max_results or 20)))
    rounds = max(1, min(4, int(max_scrolls or 3)))
    collected: Dict[str, dict] = {}
    error = ""
    risk_hit = ""

    async def _run_on_page(page) -> Tuple[List[dict], str]:
        nonlocal risk_hit

        async def on_response(response):
            nonlocal risk_hit
            url = str(response.url or "")
            if not any(m in url for m in (
                "/api/recommend/item_list",
                "/api/explore/item_list",
                "/api/repost/item_list",
            )):
                return
            if response.status in (403, 429):
                risk_hit = f"http_{response.status}:TikTok 推荐流触发风控限制"
                return
            try:
                payload = await response.json()
            except Exception:
                return
            if not isinstance(payload, dict):
                return
            sc = payload.get("statusCode") if "statusCode" in payload else payload.get("status_code")
            if sc in (10000, 10201, 10204):
                risk_hit = f"verification_required:TikTok statusCode={sc}"
                return
            for raw in _walk_lists(payload, ("itemList", "items", "aweme_list")):
                item = _tiktok_item(raw)
                if item.get("isAd") or item.get("adAuthorization"):
                    continue
                iid = _tiktok_item_id(item)
                if iid:
                    _store_tiktok_item(collected, iid, item)

        page.on("response", on_response)
        try:
            http_status, final_url = await _goto_tiktok(page, "https://www.tiktok.com/foryou", timeout=35000)
            if http_status in (403, 429):
                return [], f"http_{http_status}:TikTok 推荐页被拦截"
            if _is_recoverable_nav_error(http_status=http_status) and not collected:
                return [], f"TikTok 推荐页加载失败: HTTP {http_status}"
            if "/about" in final_url.lower():
                return [], "region_blocked:TikTok 地区受限（/about），请检查海外住宅代理"
            await human_wait(page, max(2400, int(settle_ms)))
            failure = await _page_failure(page)
            if failure:
                return list(collected.values())[:limit], failure

            for payload in await _page_hydration_payloads(page):
                for raw in _walk_lists(payload, ("itemList", "items", "aweme_list")):
                    item = _tiktok_item(raw)
                    iid = _tiktok_item_id(item)
                    if iid:
                        _store_tiktok_item(collected, iid, item)

            stagnant = 0
            for _ in range(rounds):
                if risk_hit or len(collected) >= limit:
                    break
                before = len(collected)
                try:
                    await page.keyboard.press("ArrowDown")
                except Exception:
                    pass
                await human_scroll(page, distance=1100, settle=False)
                await human_wait(page, int(random.uniform(2600, 5000)))
                failure = await _page_failure(page)
                if failure:
                    risk_hit = failure
                    break
                if len(collected) == before:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0

            if risk_hit:
                return list(collected.values())[:limit], risk_hit
            return list(collected.values())[:limit], ("" if collected else "未拦截到 TikTok For You 推荐流")
        finally:
            try:
                page.remove_listener("response", on_response)
            except Exception:
                pass

    temp_headed = getattr(mgr, "temporary_headed_context", None)
    if callable(temp_headed):
        try:
            try:
                lease = temp_headed(identity, minimized=True)
            except TypeError:
                lease = temp_headed(identity)
            async with lease as headed_ctx:
                headed_page, reused_startup = await _acquire_minimized_headed_page(mgr, headed_ctx)
                try:
                    return await _run_on_page(headed_page)
                finally:
                    if not reused_startup:
                        with suppress(Exception):
                            await headed_page.close()
        except Exception as exc:
            error = f"TikTok 推荐流抓取异常: {exc!r}"
            return list(collected.values())[:limit], error

    page = await mgr.new_page(identity, block_media)
    try:
        return await _run_on_page(page)
    except Exception as exc:
        return list(collected.values())[:limit], f"TikTok 推荐流抓取异常: {exc!r}"
    finally:
        await _close_tiktok_page(mgr, identity, page)
