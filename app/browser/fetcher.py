"""用真实浏览器打开用户主页，拦截页面同域作品列表接口响应并提取 `aweme_list`。

优化:屏蔽图片/视频/字体资源(只取数据,省带宽提速)、无新增即提前停止下滑。
"""
from __future__ import annotations

import json
import logging
import os

_log = logging.getLogger("creatorhub.browser.douyin")
import time
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from .douyin_auth import douyin_login_prompt_visible
from .human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_scroll,
    human_wait,
)
from .identity import Identity
from .manager import BrowserManager
from ..platforms.douyin.auth import parse_self_profile_response
from ..platforms.douyin.detail import extract_aweme_detail
from ..platforms.douyin.extract import danmaku_key

POST_API = "aweme/v1/web/aweme/post"
PROFILE_API = "aweme/v1/web/user/profile/other"
SELF_PROFILE_API = "aweme/v1/web/user/profile/self"
COMMENT_API = "aweme/v1/web/comment/list"
DANMAKU_API = "aweme/v1/web/danmaku"
SEARCH_API_MARKERS = (
    "/aweme/v1/web/general/search/stream/",
    "/aweme/v1/web/general/search/single/",
    "/aweme/v1/web/search/item/",
    "/aweme/v1/web/search/feed/",
)
# 与 login.py 的登录成功判据保持一致。资料接口改版时不能再只靠页面“登录”按钮
# 判断登录态：按钮可能未渲染，或者被 AB 页面隐藏。
_LOGIN_COOKIES = {"sessionid", "sessionid_ss", "sid_tt"}
# 重发时必须去掉的一次性签名/风控参数,让抖音的 fetch 拦截器重新签
_SIGN_PARAMS = ("a_bogus", "X-Bogus", "x-bogus", "msToken", "_signature", "verifyFp")

# 抖音主页不一定由 window 承担滚动。只读定位主内容区最大可滚动容器包围盒，
# 避免误把鼠标移进窄侧栏/浮层；随后触发多帧阻尼惯性滚轮滚动（严禁 scrollTo/scrollTop 瞬移）。
_FIND_PROFILE_SCROLL_BOX_JS = """() => {
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const docEl = document.scrollingElement || document.documentElement;
  const docRange = docEl ? Math.max(0, (docEl.scrollHeight || 0) - (docEl.clientHeight || vh)) : 0;
  const nodes = [...document.querySelectorAll('main,section,div')];
  let best = null;
  let bestRange = 0;
  const minW = Math.max(360, vw * 0.4);
  for (const el of nodes) {
    if (!el) continue;
    const s = getComputedStyle(el);
    if (s.overflowY !== 'auto' && s.overflowY !== 'scroll' && s.overflowY !== 'overlay') continue;
    const r = el.getBoundingClientRect();
    if (r.width < minW || r.height < 240) continue;
    const range = (el.scrollHeight || 0) - (el.clientHeight || 0);
    if (range > 40 && range > bestRange) { best = r; bestRange = range; }
  }
  if (best && bestRange >= docRange) {
    return { x: best.x, y: best.y, width: best.width, height: best.height };
  }
  return { x: vw * 0.25, y: vh * 0.2, width: vw * 0.55, height: vh * 0.6 };
}"""

_FIND_SEARCH_SCROLL_BOX_JS = """() => {
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const docEl = document.scrollingElement || document.documentElement;
  const docRange = docEl ? Math.max(0, (docEl.scrollHeight || 0) - (docEl.clientHeight || vh)) : 0;
  const nodes = [...document.querySelectorAll('main,section,div')];
  let best = null;
  let bestRange = 0;
  const minW = Math.max(360, vw * 0.4);
  for (const el of nodes) {
    if (!el) continue;
    const s = getComputedStyle(el);
    if (s.overflowY !== 'auto' && s.overflowY !== 'scroll' && s.overflowY !== 'overlay') continue;
    const r = el.getBoundingClientRect();
    if (r.width < minW || r.height < 240) continue;
    const range = (el.scrollHeight || 0) - (el.clientHeight || 0);
    if (range > 40 && range > bestRange) { best = r; bestRange = range; }
  }
  if (best && bestRange >= docRange) {
    return { x: best.x, y: best.y, width: best.width, height: best.height };
  }
  return { x: vw * 0.25, y: vh * 0.2, width: vw * 0.55, height: vh * 0.6 };
}"""

_SEARCH_BOTTOM_PROBE_JS = """() => {
  const txt = (document.body && document.body.innerText ? document.body.innerText : '').slice(-1500);
  return /暂时没有更多了|没有更多了|已经到底了/.test(txt);
}"""

_DOUYIN_SEARCH_INPUTS = (
    'input[data-e2e="searchbar-input"]',
    'input[data-e2e="search-input"]',
    'input[placeholder*="搜索"]',
    'input[type="search"]',
)


async def _douyin_scroll_box(
    page,
    finder_js: str = "",
    *,
    distance: int | None = None,
    direction: int = 1,
) -> None:
    if finder_js:
        try:
            box = await page.evaluate(finder_js)
            if isinstance(box, dict) and box.get("width") and box.get("height"):
                tx, ty = DEFAULT_HUMAN_ENGINE.sample_box_point(box)
                await DEFAULT_HUMAN_ENGINE.move_mouse(page, tx, ty)
        except Exception:
            pass
    await human_scroll(page, distance=distance, direction=direction, settle=False)


async def _submit_douyin_search(page, keyword: str) -> bool:
    """只操作站内搜索框；不拼装、重放或主动调用抖音搜索接口。"""
    for selector in _DOUYIN_SEARCH_INPUTS:
        try:
            field = page.locator(selector).first
            if not await field.count() or not await field.is_visible(timeout=600):
                continue
            await DEFAULT_HUMAN_ENGINE.type_text(field, keyword, page=page, timeout=3000)
            await human_wait(page, 180)
            await field.press("Enter", timeout=3000)
            return True
        except Exception:
            continue
    return False


def _page_reaches_boundary(items: List[dict], known_ids: Set[str],
                           stop_before: int = 0) -> bool:
    """一整页都已见过/早于监控起点时，才认为翻到了历史边界。

    置顶作品会把旧 ID 混在第一页，不能因为单个旧 ID 就停止。
    """
    rows = [it for it in items if str(it.get("aweme_id") or "")]
    if not rows:
        return False
    if known_ids and all(str(it.get("aweme_id") or "") in known_ids for it in rows):
        return True
    if stop_before:
        times = [int(it.get("create_time") or 0) for it in rows]
        return bool(times) and all(ts and ts < stop_before for ts in times)
    return False


def extract_search_awemes(payload) -> List[dict]:
    """从抖音不同版本的搜索响应中提取作品对象并保持首次出现顺序。

    搜索接口先后出现过 ``data[].aweme_info``、``aweme_list`` 与混合卡片等
    包装；这里只遍历已知容器键，避免把作者推荐卡误判成作品。
    """
    found: Dict[str, dict] = {}
    container_keys = (
        "data", "items", "list", "aweme_list", "aweme_info",
        "aweme_mix_info", "mix_items", "search_result", "card",
    )

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        aid = str(value.get("aweme_id") or "")
        if aid and (value.get("video") or value.get("images")):
            found.setdefault(aid, value)
            return
        for key in container_keys:
            child = value.get(key)
            if child is not None and child is not value:
                visit(child)

    visit(payload)
    return list(found.values())


def decode_douyin_search_payloads(raw: bytes | str) -> List[dict]:
    """Decode normal JSON or Douyin's current chunk-framed search stream.

    The first search page now uses ``general/search/stream`` and exposes the
    HTTP chunk framing to browser response consumers: ``<hex>\r\n<json>``
    repeated until a zero chunk.  Treat each JSON chunk as an independent
    search payload; acknowledgement chunks simply contribute no works.
    """
    data = raw.encode() if isinstance(raw, str) else bytes(raw or b"")
    if not data:
        return []
    try:
        payload = json.loads(data)
        return [payload] if isinstance(payload, dict) else []
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass

    out: List[dict] = []
    position = 0
    while position < len(data):
        line_end = data.find(b"\r\n", position)
        if line_end < 0:
            return []
        size_text = data[position:line_end].split(b";", 1)[0].strip()
        try:
            size = int(size_text, 16)
        except ValueError:
            return []
        position = line_end + 2
        if size == 0:
            break
        chunk_end = position + size
        if chunk_end > len(data):
            return []
        try:
            payload = json.loads(data[position:chunk_end])
        except (UnicodeDecodeError, json.JSONDecodeError):
            return []
        if isinstance(payload, dict):
            out.append(payload)
        position = chunk_end
        if data[position:position + 2] != b"\r\n":
            return []
        position += 2
    return out


def douyin_search_empty_error(page_title: str, page_text: str,
                              final_url: str, api_seen: List[str]) -> str:
    """把空搜索结果区分为验证、掉登录、接口变化和真正的空响应。"""
    diagnostic = f"{page_title}\n{page_text}\n{final_url}".casefold()
    # 登录弹窗本身包含“验证码登录”字样，必须先识别“扫码登录”等登录墙信号，
    # 否则会被下面的安全验证码分支误报成风控验证。
    if any(token in diagnostic for token in (
            "扫码登录", "登录后即可", "登录后查看", "立即登录", "/login")):
        return "抖音登录态已失效；请重新扫码登录后再续跑"
    if any(token in diagnostic for token in (
            "验证码", "安全验证", "访问频繁", "环境异常",
            "captcha", "verify")):
        return ("抖音触发验证码/安全验证；请在账号页点击“打开浏览器”完成验证并关窗保存登录态，"
                "再到「风控中心」点击“解除”后即可恢复续跑")
    if api_seen:
        return "抖音搜索接口有响应，但没有可解析的作品（关键词可能无结果或接口结构已变化）"
    return "抖音搜索页没有发出作品搜索接口（页面可能未完整加载或平台页面已变化）"


def douyin_search_exception_error(exc: Exception) -> str:
    """把用户主动关窗与真正的页面异常分开，避免向界面泄漏超长堆栈文本。"""
    detail = repr(exc)
    if "TargetClosedError" in detail or "has been closed" in detail:
        return "抖音采集窗口被关闭；请续跑任务，并在任务结束前保持窗口打开"
    return f"打开抖音搜索页失败: {detail}"


def _douyin_search_needs_verification(payload) -> bool:
    if not isinstance(payload, dict):
        return False
    nil_info = payload.get("search_nil_info") or {}
    marker = " ".join(str(nil_info.get(key) or "") for key in (
        "search_nil_type", "search_nil_item", "text_type"))
    return "verify" in marker.casefold()


_SEARCH_SORT_CODES = {"general": "0", "most_liked": "1", "latest": "2"}
_SEARCH_TIME_CODES = {"all": "0", "day": "1", "week": "7", "half_year": "180"}
_SEARCH_TIME_SECONDS = {"day": 86400, "week": 7 * 86400, "half_year": 180 * 86400}


def _douyin_search_item_matches(item: dict, *, content_type: str = "all",
                                publish_time: str = "all", min_likes: int = 0,
                                min_comments: int = 0, now: int | None = None) -> bool:
    """对平台返回结果做确定性二次筛选，避免页面筛选未生效时混入错误数据。"""
    if not isinstance(item, dict):
        return False
    if content_type == "video" and not item.get("video"):
        return False
    if content_type == "images" and not item.get("images"):
        return False
    statistics = item.get("statistics") or {}
    if int(statistics.get("digg_count") or 0) < max(0, int(min_likes or 0)):
        return False
    if int(statistics.get("comment_count") or 0) < max(0, int(min_comments or 0)):
        return False
    window = _SEARCH_TIME_SECONDS.get(publish_time)
    created = int(item.get("create_time") or 0)
    # 少数搜索卡片不带 create_time；平台筛选仍可能已生效，未知值不在本地误删。
    if window and created and created < int(now or time.time()) - window:
        return False
    return True


def _sort_douyin_search_items(items: list[dict], search_sort: str) -> list[dict]:
    if search_sort == "latest":
        return sorted(items, key=lambda item: int(item.get("create_time") or 0), reverse=True)
    if search_sort == "most_liked":
        return sorted(
            items,
            key=lambda item: int((item.get("statistics") or {}).get("digg_count") or 0),
            reverse=True,
        )
    return items


# 作品页没拿到数据时,看页面究竟是什么状态:登录墙?空态?还是 tab 没激活?
_WORKS_DOM_PROBE_JS = """() => {
  const txt = (document.body.innerText || '').replace(/\\s+/g, ' ');
  const tabs = [...document.querySelectorAll('[data-e2e*="tab"],[class*="tab"]')]
    .map(e => (e.textContent || '').trim().slice(0, 8))
    .filter(t => t && t.length <= 8).slice(0, 8);
  return {
    tabs: [...new Set(tabs)],
    items: document.querySelectorAll('[data-e2e="user-post-list"] li, li[data-e2e]').length,
    // 这几种文案能把「空态 / 登录墙 / 风控」区分开
    empty: /暂无作品|还没有发布|没有更多了/.test(txt),
    login_wall: /登录后查看|立即登录|扫码登录/.test(txt),
    risk: /访问频繁|环境异常|验证/.test(txt),
    body_len: txt.length,
  };
}"""


async def fetch_videos(mgr: BrowserManager, identity: Identity, sec_uid: str,
                       known_ids: Set[str], max_scrolls: int = 12,
                       settle_ms: int = 1800, block_media: bool = True,
                       stop_before: int = 0, min_scrolls: int = 2,
                       ) -> Tuple[List[dict], Optional[dict], str]:
    """打开主页并下滑,收集作品。返回 (新作品列表, 作者信息dict, error)。"""
    collected: Dict[str, dict] = {}
    author: Optional[dict] = None
    error = ""
    post_hits = []        # 命中的 aweme/post 响应(判断是「没发」还是「发了解不出」)
    post_pages: List[List[dict]] = []  # 保留每页边界，不能拿混合后的 collected 判断停止
    api_seen = []         # 该页发出的抖音 API(post_hits 为空时,靠它看页面到底在请求什么)
    pagination_stalled = False
    last_has_more: Optional[bool] = None

    def _parse_has_more(value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, str):
            return value.strip().lower() not in {"", "0", "false", "none", "null"}
        return bool(value)

    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        nonlocal author, last_has_more
        url = resp.url
        if ("douyin.com" in url and ("/aweme/v1/web/" in url or "/web/api/" in url)
                and len(api_seen) < 40):
            api_seen.append(f"{resp.status} {url.split('?')[0].split('douyin.com')[-1]}")
        if POST_API in url:
            try:
                data = await resp.json()
            except Exception as e:
                # 页面跳转会丢弃 body。别静默 pass,否则「200 却没数据」永远查不出原因
                post_hits.append(f"{resp.status} body_read_failed={e!r}")
                return
            lst = data.get("aweme_list")
            if "has_more" in data:
                last_has_more = _parse_has_more(data.get("has_more"))
            post_hits.append(f"{resp.status} status_code={data.get('status_code')} "
                             f"aweme_list={len(lst) if isinstance(lst, list) else lst!r} "
                             f"has_more={data.get('has_more')} max_cursor={data.get('max_cursor')} "
                             f"keys={sorted(data)[:8]}")
            if isinstance(lst, list):
                post_pages.append(lst)
            for it in (lst or []):
                aid = str(it.get("aweme_id") or "")
                if aid:
                    collected[aid] = it
                    if author is None and it.get("author"):
                        author = it["author"]
        elif PROFILE_API in url and author is None:
            try:
                data = await resp.json()
            except Exception:
                return
            if data.get("user"):
                author = data["user"]

    page.on("response", on_response)

    try:
        await page.goto(f"https://www.douyin.com/user/{sec_uid}",
                        wait_until="domcontentloaded", timeout=30000)
        # 同私信/粉丝入口:没 hydrate 完,作品列表的分页请求根本不会发
        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        await human_wait(page, settle_ms)
        stagnant = 0
        scroll_limit = max(1, min(100, int(max_scrolls or 1)))
        min_scrolls = max(1, min(min_scrolls, scroll_limit))
        for scroll_index in range(scroll_limit):
            before = len(collected)
            pages_before = len(post_pages)
            # 抖音主页每页 18~20 条作品渲染总高约 1500~2600px，单次小幅滚轮难以触底触发下一页；
            # 每轮执行多段拟人阻尼滚轮脉冲，一旦拦截到新分页响应即停手等待。
            for stroke in range(5):
                stroke_distance = int(DEFAULT_HUMAN_ENGINE.rng.randint(900, 1450))
                await _douyin_scroll_box(
                    page,
                    _FIND_PROFILE_SCROLL_BOX_JS if stroke == 0 else "",
                    distance=stroke_distance,
                )
                await human_wait(page, 320)
                if len(post_pages) > pages_before or len(collected) > before:
                    break
            await human_wait(
                page,
                min(settle_ms, 700) if len(post_pages) > pages_before else settle_ms,
            )
            fresh_pages = post_pages[pages_before:]
            boundary = any(_page_reaches_boundary(p, known_ids, stop_before)
                           for p in fresh_pages)
            # 至少真实滚动几次，避免首屏里一个置顶旧作品直接截断扫描。
            if scroll_index + 1 >= min_scrolls and boundary:
                break
            if len(collected) == before:               # 本次下滑无新增
                if collected and last_has_more is False:
                    break
                if (collected and len(post_pages) == pages_before
                        and last_has_more is not True):
                    try:
                        if await page.evaluate(_SEARCH_BOTTOM_PROBE_JS):
                            break
                    except Exception:
                        pass
                # 服务端明确返回 has_more=1 但本次未触发新请求时，轻回拉再下滑以重触发触底哨兵
                if collected and last_has_more is True and stagnant < 3:
                    await _douyin_scroll_box(page, "", distance=320, direction=-1)
                    await human_wait(page, 280)
                    await _douyin_scroll_box(
                        page,
                        _FIND_PROFILE_SCROLL_BOX_JS,
                        distance=int(DEFAULT_HUMAN_ENGINE.rng.randint(1050, 1500)),
                    )
                    await human_wait(page, settle_ms)
                    if len(collected) > before:
                        stagnant = 0
                        continue
                # 一条都没抓到时别提前退:那是「还没开始」,不是「已经到底」。
                # 首屏 XHR 可能比 networkidle 更晚,滚满 max_scrolls 再放弃。
                stagnant += 1
                stagnant_limit = 4 if last_has_more is True else 3
                if (collected and scroll_index + 1 >= min_scrolls
                        and stagnant >= stagnant_limit):
                    pagination_stalled = bool(
                        post_pages and (len(post_pages) == 1 or last_has_more is True)
                    )
                    break
            else:
                stagnant = 0
        if not collected:
            error = "未拦截到作品数据(可能未登录/被风控/该用户无公开作品)"
    except Exception as e:
        error = f"打开主页失败: {e!r}"
    finally:
        final_url = page.url
        dom = {}
        if not collected:
            try:                        # 页面到底渲染成什么样了(tab?空态?登录墙?)
                dom = await page.evaluate(_WORKS_DOM_PROBE_JS)
            except Exception as e:
                dom = {"probe_failed": repr(e)}
        try:
            await page.close()
        except Exception:
            pass

    if not collected:
        _log.warning(
            "抖音主页未拦截到作品: sec_uid=%s… final_url=%s post_hits=%d",
            sec_uid[:20], final_url, len(post_hits),
        )
        _log.debug("抖音主页作品诊断: dom=%s api_seen(%d)=%s", dom, len(api_seen), api_seen[:30])
    elif pagination_stalled:
        _log.info(
            "抖音主页分页提前停滞: sec_uid=%s… collected=%d pages=%d has_more=%s post_hits=%s",
            sec_uid[:20], len(collected), len(post_pages), last_has_more, post_hits[-3:],
        )
    new_items = [it for aid, it in collected.items() if aid not in known_ids]
    return new_items, author, error


async def fetch_douyin_search(mgr: BrowserManager, identity: Identity, keyword: str,
                               max_results: int = 20, max_scrolls: int = 12,
                               stagnant_limit: int = 3,
                               search_sort: str = "general",
                               publish_time: str = "all",
                               content_type: str = "all",
                               min_likes: int = 0,
                               min_comments: int = 0,
                               settle_ms: int = 1800,
                               captcha_wait_seconds: int = 300,
                               block_media: bool = False,
                               context=None) -> Tuple[List[dict], str]:
    """打开抖音视频搜索页，拦截站内搜索响应并返回作品原始对象。"""
    collected: Dict[str, dict] = {}
    seen_raw_ids: Set[str] = set()
    api_seen: List[str] = []
    error = ""
    verification_active = False
    verification_seen = False
    search_candidates_seen = 0
    search_api_responses = 0
    last_has_more: Optional[bool] = None
    search_sort = search_sort if search_sort in _SEARCH_SORT_CODES else "general"
    publish_time = publish_time if publish_time in _SEARCH_TIME_CODES else "all"
    content_type = content_type if content_type in {"all", "video", "images"} else "all"
    stagnant_limit = max(1, min(int(stagnant_limit or 3), 8))
    # 关键词搜索在抖音无头上下文中容易直接落到“验证码中间页”。批量任务可传入
    # 同账号的临时有头 context；普通调用仍沿用后台常驻 context。
    if context is not None:
        page = next((candidate for candidate in context.pages
                     if candidate.url == "about:blank"), None)
        page = page or await context.new_page()
    else:
        page = await mgr.new_page(identity, block_media)

    def collect_payload(payload) -> int:
        nonlocal search_candidates_seen
        raw_before = len(seen_raw_ids)
        for raw in extract_search_awemes(payload):
            search_candidates_seen += 1
            aid = str(raw.get("aweme_id") or "")
            if not aid:
                continue
            seen_raw_ids.add(aid)
            if _douyin_search_item_matches(
                    raw, content_type=content_type, publish_time=publish_time,
                    min_likes=min_likes, min_comments=min_comments):
                collected.setdefault(aid, raw)
        return len(seen_raw_ids) - raw_before

    def _flag(value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        if isinstance(value, str):
            return value.strip().lower() not in {"", "0", "false", "none", "null"}
        return bool(value)

    async def on_response(resp):
        nonlocal verification_active, verification_seen, search_api_responses, last_has_more
        url = resp.url
        # 保留已知接口，同时接受路径中含 search 的新版本网页接口，避免平台只改
        # 路径就被误报成“没有发出搜索接口”。
        is_feed_marker = any(marker in url for marker in SEARCH_API_MARKERS)
        is_search_api = is_feed_marker or (
            "/aweme/v1/web/" in url and "search" in urlsplit(url).path.casefold())
        if not is_search_api:
            return
        if len(api_seen) < 40:
            api_seen.append(f"{resp.status} {url.split('?')[0]}")
        try:
            parsed_json = await resp.json()
            payloads = [parsed_json] if isinstance(parsed_json, dict) else []
        except Exception:
            try:
                payloads = decode_douyin_search_payloads(await resp.body())
            except Exception:
                return
        raw_added_in_resp = 0
        has_feed_container = False
        response_has_more_flag: Optional[bool] = None
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            if _douyin_search_needs_verification(payload):
                verification_active = True
                verification_seen = True
                continue
            added = collect_payload(payload)
            if added:
                raw_added_in_resp += added
                verification_active = False
            if (added or isinstance(payload.get("data"), list)
                    or isinstance(payload.get("aweme_list"), list)):
                has_feed_container = True
            if (is_feed_marker or has_feed_container) and (
                    "has_more" in payload or "has_more_item" in payload):
                flag = _flag(payload.get("has_more")) or _flag(payload.get("has_more_item"))
                response_has_more_flag = (
                    flag if response_has_more_flag is None else (response_has_more_flag or flag)
                )
        if payloads and (is_feed_marker or raw_added_in_resp > 0):
            search_api_responses += 1
        if (is_feed_marker or has_feed_container) and response_has_more_flag is not None:
            last_has_more = response_has_more_flag

    async def wait_for_verification() -> bool:
        """Bring the browser forward and wait for manual verification."""
        if not verification_active:
            return True
        raw_at_start = len(seen_raw_ids)
        try:
            await page.bring_to_front()
        except Exception:
            pass
        rounds = max(1, min(600, int(captcha_wait_seconds)))
        for _ in range(rounds):
            await human_wait(page, 1000)
            if len(seen_raw_ids) > raw_at_start or not verification_active:
                return True
        return False

    page.on("response", on_response)
    final_url = ""
    page_title = ""
    page_text = ""
    try:
        # 先像普通用户一样进入站内搜索结果页，只消费页面自己发出的响应。
        query = urlencode({
            "type": "video" if content_type == "video" else "general",
            "publish_time": _SEARCH_TIME_CODES[publish_time],
            "sort_type": _SEARCH_SORT_CODES[search_sort],
        })
        target = f"https://www.douyin.com/search/{quote(keyword, safe='')}?{query}"
        await page.goto(target, wait_until="domcontentloaded", timeout=30000)
        try:
            await page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        await human_wait(page, settle_ms)

        challenge_error = ""
        if verification_active and not await wait_for_verification():
            challenge_error = (
                "抖音要求完成滑块验证；本次任务已停止后续请求，"
                "请完成验证并等待冷却后再续跑")

        # 某些 AB 页面进入 URL 后不会自动提交首屏搜索。此时只操作一次页面搜索框，
        # 由抖音页面生成参数和签名；不再使用 context.request/page.fetch 兜底。
        if not seen_raw_ids and not challenge_error:
            submitted = await _submit_douyin_search(page, keyword)
            if submitted:
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                await human_wait(page, max(settle_ms, 2200))
                if verification_active and not await wait_for_verification():
                    challenge_error = (
                        "抖音要求完成滑块验证；本次任务已停止后续请求，"
                        "请完成验证并等待冷却后再续跑")

        stagnant = 0
        for _ in range(0 if challenge_error else max(1, min(max_scrolls, 40))):
            if len(collected) >= max_results:
                break
            raw_before = len(seen_raw_ids)
            resp_before = search_api_responses
            # 搜索结果每页卡片总高度通常在 2000~4500px 以上，单次小幅滚轮不足以触底
            # 触发下一页接口；每轮执行多段拟人阻尼滚轮脉冲，一旦拦截到新搜索响应即停手等待。
            for stroke in range(4):
                stroke_distance = int(DEFAULT_HUMAN_ENGINE.rng.randint(850, 1350))
                await _douyin_scroll_box(
                    page,
                    _FIND_SEARCH_SCROLL_BOX_JS if stroke == 0 else "",
                    distance=stroke_distance,
                )
                await human_wait(page, 320)
                if (search_api_responses > resp_before
                        or len(collected) >= max_results
                        or verification_active):
                    break
            await human_wait(page, settle_ms)
            if verification_active and not await wait_for_verification():
                challenge_error = (
                    "抖音要求完成滑块验证；本次任务已停止后续请求，"
                    "请完成验证并等待冷却后再续跑")
                break
            if len(seen_raw_ids) == raw_before:
                stagnant += 1
                if seen_raw_ids and last_has_more is False:
                    break
                if seen_raw_ids and search_api_responses == resp_before:
                    try:
                        if await page.evaluate(_SEARCH_BOTTOM_PROBE_JS):
                            break
                    except Exception:
                        pass
                if seen_raw_ids and stagnant >= stagnant_limit:
                    break
            else:
                stagnant = 0
        final_url = page.url
        if not collected:
            try:
                page_title = (await page.title()).strip()
            except Exception:
                pass
            try:
                page_text = (await page.locator("body").inner_text())[:1200]
            except Exception:
                pass
            filter_error = (
                "抖音搜索有结果，但当前内容类型、发布时间或数据门槛下没有符合条件的作品"
                if search_candidates_seen else "")
            error = challenge_error or filter_error or (
                "抖音触发验证码/安全验证；本次任务已停止后续请求，"
                "请完成验证并等待冷却后再续跑"
                if verification_seen else "") or douyin_search_empty_error(
                page_title, page_text, final_url, api_seen)
        elif challenge_error:
            error = challenge_error
    except Exception as exc:
        error = douyin_search_exception_error(exc)
    finally:
        try:
            final_url = final_url or page.url
            await page.close()
        except Exception:
            pass

    if not collected:
        _log.warning(
            "抖音页面搜索无结果: final_url=%r title=%r api_seen=%d raw_unique=%d",
            final_url, page_title, len(api_seen), len(seen_raw_ids),
        )
        _log.debug("抖音页面搜索 api_seen=%s", api_seen[:10])
    else:
        _log.info(
            "抖音页面搜索完成: keyword=%r api_responses=%d raw_unique=%d matched=%d",
            keyword, search_api_responses, len(seen_raw_ids), min(len(collected), max_results),
        )
    return _sort_douyin_search_items(list(collected.values()), search_sort)[:max_results], error


# 只读定位评论区的可滚动容器包围盒，配合拟人惯性滚轮滚动驱动分页请求
_FIND_COMMENT_SCROLL_BOX_JS = """
() => {
  const item = document.querySelector('[data-e2e="comment-item"]')
            || document.querySelector('[data-e2e="comment-list"]');
  if (!item) return null;
  let el = item;
  while (el && el !== document.body) {
    const oy = getComputedStyle(el).overflowY;
    if ((oy === 'auto' || oy === 'scroll' || oy === 'overlay') && el.scrollHeight > el.clientHeight + 20) {
      const r = el.getBoundingClientRect();
      if (r.width > 80 && r.height > 80) {
        return { x: r.x, y: r.y, width: r.width, height: r.height };
      }
    }
    el = el.parentElement;
  }
  return null;
}
"""


# 只读提取抖音作品详情页内嵌状态与 DOM 标题/作者兜底（不发任何额外网络请求）
_VIDEO_META_SNAPSHOT_JS = """(awemeId) => {
  const roots = [window._ROUTER_DATA, window.__INITIAL_STATE__];
  const render = document.getElementById('RENDER_DATA');
  if (render && render.textContent) {
    try { roots.push(JSON.parse(render.textContent)); }
    catch (_) { try { roots.push(JSON.parse(decodeURIComponent(render.textContent))); } catch (_) {} }
  }
  const seen = new WeakSet();
  let count = 0;
  const visit = (value, depth = 0) => {
    if (!value || typeof value !== 'object' || depth > 12 || count++ > 5000 || seen.has(value)) return null;
    seen.add(value);
    if (String(value.aweme_id || '') === awemeId && (value.video || value.images || value.desc || value.author)) {
      return value;
    }
    for (const child of Object.values(value).slice(0, 200)) {
      const found = visit(child, depth + 1);
      if (found) return found;
    }
    return null;
  };
  const title = (document.title || '').trim();
  const bodyText = (document.body?.innerText || '').slice(0, 8000);
  const verification = /验证码中间页|安全验证|人机验证/.test(title)
    || /请完成安全验证|拖动滑块|访问过于频繁|完成验证后继续/.test(bodyText);
  const item = visit(roots);
  const pickText = (sels) => {
    for (const sel of sels) {
      const el = document.querySelector(sel);
      const t = (el?.textContent || '').trim();
      if (t) return t;
    }
    return '';
  };
  const pickMeta = (sels) => {
    for (const sel of sels) {
      const el = document.querySelector(sel);
      const c = (el?.getAttribute('content') || '').trim();
      if (c) return c;
    }
    return '';
  };
  const pickImg = (sels) => {
    for (const sel of sels) {
      const el = document.querySelector(sel);
      const src = (el?.getAttribute('src') || el?.getAttribute('data-src') || '').trim();
      if (src && /^https?:\\/\\//i.test(src)) return src;
    }
    return '';
  };
  const domDesc = pickText(['[data-e2e="video-desc"]', '[data-e2e="detail-video-info"] h1', 'h1'])
    || pickMeta(['meta[property="og:title"]', 'meta[name="description"]']);
  const domAuthor = pickText([
    '[data-e2e="feed-video-nickname"]',
    '[data-e2e="user-info"] [data-e2e*="name"]',
    '[data-e2e="detail-video-info"] a[href*="/user/"]',
  ]);
  const domAvatar = pickImg([
    '[data-e2e="user-info"] img',
    '[data-e2e="feed-video-avatar"] img',
    'a[href*="/user/"] img[src*="douyinpic.com"]',
  ]);
  return {
    item,
    verification,
    dom: { title, desc: domDesc, author_name: domAuthor, avatar: domAvatar },
  };
}"""


async def fetch_comments(mgr: BrowserManager, identity: Identity, aweme_id: str,
                         known_cids: Set[str], max_scrolls: int = 6,
                         settle_ms: int = 1600, block_media: bool = True,
                         context=None,
                         meta_out: Optional[dict] = None,
                         ) -> Tuple[List[dict], str]:
    """打开作品详情页,滚动评论容器翻页,拦截评论列表接口收集评论原始 JSON。
    返回 (新评论原始列表, error)。注意:抖音评论默认按热度排序,非严格时间序,
    只能尽量翻页扫到前若干页的新评论。
    当传入 meta_out 字典时，顺带捕获同页作品详情或 DOM 标题/作者/头像信息。
    """
    collected: Dict[str, dict] = {}
    detail_item: Optional[dict] = None
    error = ""
    page = (await context.new_page() if context is not None
            else await mgr.new_page(identity, block_media))

    async def on_response(resp):
        nonlocal detail_item
        url = resp.url or ""
        if COMMENT_API in url:
            try:
                data = await resp.json()
            except Exception:
                return
            for c in (data.get("comments") or []):
                cid = str(c.get("cid") or "")
                if cid:
                    collected[cid] = c
            return
        if meta_out is not None and detail_item is None:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower()
            if not any(host == b or host.endswith("." + b) for b in ("douyin.com", "iesdouyin.com")):
                return
            path = parsed.path.rstrip("/")
            if path not in {
                "/aweme/v1/web/aweme/detail",
                "/aweme/v1/web/aweme/post",
                "/aweme/v1/web/aweme/feed",
                "/aweme/v1/web/feed",
            }:
                return
            if path == "/aweme/v1/web/aweme/detail":
                params = dict(parse_qsl(parsed.query))
                if params.get("aweme_id") not in (None, aweme_id):
                    return
            try:
                if resp.status != 200:
                    return
                data = await resp.json()
            except Exception:
                return
            found = extract_aweme_detail(data, aweme_id)
            if found:
                detail_item = found

    async def _capture_page_meta():
        nonlocal detail_item
        if meta_out is None or detail_item is not None:
            return
        try:
            snap = await page.evaluate(_VIDEO_META_SNAPSHOT_JS, aweme_id)
        except Exception:
            return
        if not isinstance(snap, dict) or snap.get("verification"):
            return
        found = extract_aweme_detail(snap.get("item"), aweme_id)
        if not found and isinstance(snap.get("item"), dict) and str(snap["item"].get("aweme_id") or "") == str(aweme_id):
            found = snap["item"]
        if found:
            detail_item = found
        dom = snap.get("dom")
        if isinstance(dom, dict) and any(str(v or "").strip() for v in dom.values()):
            meta_out["dom_meta"] = dom

    page.on("response", on_response)
    try:
        await page.goto(f"https://www.douyin.com/video/{aweme_id}",
                        wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        await _capture_page_meta()
        stagnant = 0
        for _ in range(max_scrolls):
            before = len(collected)
            await _douyin_scroll_box(page, _FIND_COMMENT_SCROLL_BOX_JS)
            await human_wait(page, settle_ms)
            if len(collected) == before:        # 本次没翻出新评论
                stagnant += 1
                if stagnant >= 2:               # 连续两次到底,停
                    break
            else:
                stagnant = 0
        await _capture_page_meta()
    except Exception as e:
        error = f"打开作品页失败: {e!r}"
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        try:
            await page.close()
        except Exception:
            pass

    if meta_out is not None and detail_item is not None:
        meta_out["detail"] = detail_item
    if not collected and not error:
        error = "未拦截到评论(可能未登录/评论区未加载/作品无评论)"
    new = [c for cid, c in collected.items() if cid not in known_cids]
    return new, error


def _dig_danmaku_list(data, depth: int = 0) -> list:
    """从播放页/创作中心响应中递归提取弹幕数组。"""
    if depth > 5:
        return []
    if isinstance(data, list):
        rows = [x for x in data if isinstance(x, dict)]
        if rows and any(any(k in x for k in (
                 "danmaku_id", "barrage_id", "bullet_id", "content",
                 "text", "danmaku_text", "time_point", "video_time", "offset_time"))
                for x in rows):
            return rows
        for value in data:
            found = _dig_danmaku_list(value, depth + 1)
            if found:
                return found
        return []
    if not isinstance(data, dict):
        return []
    for key in ("danmaku_list", "barrage_list", "bullet_list", "danmakus",
                "barrages", "items", "list", "data"):
        value = data.get(key)
        found = _dig_danmaku_list(value, depth + 1)
        if found:
            return found
    for value in data.values():
        if isinstance(value, (dict, list)):
            found = _dig_danmaku_list(value, depth + 1)
            if found:
                return found
    return []


_PROBE_DANMAKU_JS = """async (options) => {
  const video = document.querySelector('video');
  if (!video) {
    return { ok: false, duration: 0 };
  }
  const cfg = (options && typeof options === 'object') ? options : {};
  try { await video.play(); } catch (_) {}
  await new Promise(resolve => setTimeout(resolve, 180));
  const durationHint = Number(cfg.duration || 0);
  const duration = Number.isFinite(video.duration) && video.duration > 0
    ? video.duration : durationHint;
  const start = Math.max(0, Number(cfg.start_ms || 0) / 1000);
  const requestedEnd = Number(cfg.end_ms || 0) / 1000;
  const end = Math.max(start, Math.min(duration || requestedEnd || start, requestedEnd > 0 ? requestedEnd : (duration || start)));
  const step = Math.max(0.25, Number(cfg.step_seconds || 1));
  const maxPoints = Math.max(1, Number(cfg.max_points || 120));
  const span = Math.max(0, end - start);
  const actualStep = span > 0 ? Math.max(step, span / Math.max(1, maxPoints - 1)) : step;
  const points = [];
  if (span <= 0) {
    points.push(start);
  } else {
    for (let point = start; point <= end + 0.01 && points.length < maxPoints; point += actualStep) {
      points.push(Math.min(end, point));
    }
    if (points[points.length - 1] < end - 0.01 && points.length < maxPoints) points.push(end);
  }
  try { await video.play(); } catch (_) {}
  for (const point of points) {
    try {
      if (duration > 0) video.currentTime = Math.max(0, Math.min(duration - .05, point));
      video.dispatchEvent(new Event('timeupdate'));
    } catch (_) {}
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  try { video.pause(); } catch (_) {}
  return { ok: true, duration, points: points.length, start, end };
}"""


def _is_danmaku_url(url: str, creator: bool = False) -> bool:
    low = (url or "").lower()
    if creator and "creator.douyin.com" not in low:
        return False
    return (DANMAKU_API in low or "/danmaku/" in low
            or "danmaku/get" in low or "barrage" in low)


def _danmaku_position_ms(row: dict) -> int:
    for key in ("video_time_ms", "position_ms", "time_ms", "offset_time",
                "offsetTime", "video_offset"):
        value = row.get(key)
        if value not in (None, ""):
            try:
                return max(0, int(float(value)))
            except (TypeError, ValueError):
                pass
    for key in ("time_point", "video_time", "timepoint", "position"):
        value = row.get(key)
        if value not in (None, ""):
            try:
                return max(0, int(float(value) * 1000))
            except (TypeError, ValueError):
                pass
    return 0


async def fetch_danmaku(mgr: BrowserManager, identity: Identity, aweme_id: str,
                        known_ids: Set[str], duration: int = 0,
                        max_rounds: int = 4, settle_ms: int = 1800,
                        block_media: bool = False, start_ms: int = 0,
                        end_ms: int = 0, step_seconds: float = 1.0,
                        max_points: int = 120, max_items: int = 0
                        ) -> Tuple[List[dict], str]:
    """打开公开视频页，拦截播放器弹幕接口并按视频时间点收集弹幕。"""
    collected: Dict[str, dict] = {}
    error = ""
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        if not _is_danmaku_url(resp.url):
            return
        try:
            data = await resp.json()
        except Exception:
            return
        for row in _dig_danmaku_list(data):
            key = danmaku_key(row)
            if key:
                collected[key] = row

    page.on("response", on_response)
    try:
        await page.goto(f"https://www.douyin.com/video/{aweme_id}",
                        wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        stagnant = 0
        attempts = max(1, min(max_rounds, 2 if step_seconds > 0 else 8))
        for _ in range(attempts):
            before = len(collected)
            try:
                probe_res = await page.evaluate(_PROBE_DANMAKU_JS, {
                    "duration": duration, "start_ms": max(0, start_ms),
                    "end_ms": max(0, end_ms),
                    "step_seconds": max(0.25, float(step_seconds or 1)),
                    "max_points": max(1, int(max_points or 120)),
                })
                if isinstance(probe_res, dict) and not probe_res.get("ok"):
                    await human_scroll(page, distance=560, settle=False)
            except Exception:
                pass
            await human_wait(page, settle_ms)
            if len(collected) == before:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0
            if step_seconds > 0 and collected:
                break
    except Exception as e:
        error = f"打开作品页失败: {e!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass

    if not collected and not error:
        error = "未拦截到视频弹幕(可能未开启弹幕/页面未加载/接口已改版)"
    new = [row for key, row in collected.items() if key not in known_ids]
    new.sort(key=lambda row: (_danmaku_position_ms(row), danmaku_key(row)))
    if max_items > 0:
        new = new[:max_items]
    return new, error


async def fetch_creator_danmaku(mgr: BrowserManager, identity: Identity,
                                known_ids: Set[str], page_url: str,
                                aweme_id: str = "", max_scrolls: int = 8,
                                settle_ms: int = 1600,
                                block_media: bool = True, max_items: int = 0
                                ) -> Tuple[List[dict], str]:
    """打开创作中心弹幕管理页，拦截弹幕列表接口。

    创作中心页面/接口属于实验性网页能力，页面地址和字段变化集中在此处适配。
    aweme_id 非空时只保留目标作品；为空时返回账号范围内的弹幕。
    """
    collected: Dict[str, dict] = {}
    error = ""
    capture_path = os.environ.get("CREATORHUB_DANMAKU_CAPTURE", "").strip()
    captured_requests: list[dict] = []
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        if not _is_danmaku_url(resp.url, creator=True):
            return
        if capture_path:
            request = resp.request
            captured_requests.append({
                "url": request.url,
                "method": request.method,
                "post_data": request.post_data or "",
                "status": resp.status,
                "content_type": resp.headers.get("content-type", ""),
            })
        try:
            data = await resp.json()
        except Exception:
            return
        for row in _dig_danmaku_list(data):
            if max_items > 0 and len(collected) >= max_items:
                break
            row_aweme = str(row.get("aweme_id") or row.get("item_id")
                            or row.get("group_id") or row.get("object_id") or "")
            if aweme_id and row_aweme and row_aweme != str(aweme_id):
                continue
            key = danmaku_key(row)
            if key:
                collected[key] = row

    page.on("response", on_response)
    try:
        await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        if "/login" in page.url or "passport" in page.url:
            error = "创作者登录态已失效,请重新创作者登录"
        else:
            stagnant = 0
            for _ in range(max(1, min(max_scrolls, 20))):
                before = len(collected)
                await _douyin_scroll_box(page, _FIND_PROFILE_SCROLL_BOX_JS)
                await human_wait(page, settle_ms)
                if len(collected) == before:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
            if not collected:
                error = error or "未拦截到创作中心弹幕(页面/接口可能已改版)"
    except Exception as e:
        error = f"打开创作中心弹幕页失败: {e!r}"
    finally:
        if capture_path and captured_requests:
            try:
                with open(capture_path, "w", encoding="utf-8") as f:
                    json.dump(captured_requests, f, ensure_ascii=False, indent=2)
            except Exception as exc:
                _log.debug("创作中心弹幕抓包落盘失败: %r", exc)
        try:
            await page.close()
        except Exception:
            pass

    new = [row for key, row in collected.items() if key not in known_ids]
    return new, error


# ── 抖音发评论(浏览器自动化)──
# 评论输入框 / 发送按钮选择器(抖音改版时改这里。data-e2e 较稳,排前)
_COMMENT_INPUT = [
    '[data-e2e="comment-input"]',
    'div.comment-input-inner [contenteditable="true"]',
    'div[data-e2e="comment-publish"] [contenteditable="true"]',
    '.comment-input [contenteditable="true"]',
    'div[contenteditable="true"][data-line-wrapper]',
    'div[contenteditable="true"]',
]
_COMMENT_SUBMIT = [
    '[data-e2e="comment-publish"]',
    'div.comment-input-area button:has-text("发送")',
    'button:has-text("发送")',
    'span:has-text("发送")',
]
# 抖音发表评论接口(权威成功判据:拦截它的响应看 status_code)
_PUBLISH_API = "aweme/v1/web/comment/publish"

# 找不到输入框时,导出页面真实结构,便于对症补选择器
_DIAG_INPUTS = """
() => {
  const ce = [];
  document.querySelectorAll('[contenteditable]').forEach(el => {
    ce.push(((el.tagName || '') + '.' + (typeof el.className === 'string' ? el.className : ''))
      .slice(0, 70) + ' | ph=' +
      (el.getAttribute('data-placeholder') || el.getAttribute('placeholder')
       || el.getAttribute('aria-label') || '').slice(0, 30));
  });
  const e2e = [];
  document.querySelectorAll('[data-e2e]').forEach(el => {
    const v = el.getAttribute('data-e2e');
    if (v && /comment|input|publish|reply|editor/i.test(v)) e2e.push(v);
  });
  return JSON.stringify({ ce: ce.slice(0, 12), e2e: [...new Set(e2e)].slice(0, 20),
                          url: location.href });
}
"""


async def post_comment_browser(mgr: BrowserManager, identity: Identity, aweme_id: str,
                               content: str, reply_to_text: str = "", headed: bool = True,
                               settle_ms: int = 1800, timeout_ms: int = 12000,
                               require_reply: bool = False
                               ) -> Tuple[bool, str]:
    """用账号持久 profile(已含登录态)打开作品页,在评论框输入并发送。
    headed=True:弹真实浏览器窗口(抖音对无头写操作常降级/拦截,有头更稳,且能手动过验证码)。
    成功判据 = 拦截抖音 comment/publish 接口响应的 status_code(0=成功),
    而非"输入框是否清空"(后者会被验证码/频控误判为成功)。
    reply_to_text 非空:尝试定位含该文本的评论、点其「回复」内联输入;失败回退顶层评论。
    返回 (ok, error)。⚠️ 选择器随抖音改版可能失效,集中在 _COMMENT_INPUT/_COMMENT_SUBMIT。"""
    content = (content or "").strip()
    if not content:
        return False, "空文案"
    if require_reply and not (reply_to_text or "").strip():
        return False, "缺少目标评论原文，已跳过回复"
    ctx = None
    if headed:
        ctx = await mgr.open_headed(identity)   # 同 profile 有头窗口(关闭即落盘 Cookie)
        page = await ctx.new_page()
    else:
        page = await mgr.new_page(identity, block_media=False)
    # 拦截发表接口响应(权威判据)
    pub = {"seen": False, "ok": False, "code": None, "msg": ""}

    async def on_response(resp):
        if _PUBLISH_API in resp.url and not pub["seen"]:
            try:
                data = await resp.json()
            except Exception:
                return
            pub["seen"] = True
            pub["code"] = data.get("status_code")
            pub["ok"] = data.get("status_code") == 0
            pub["msg"] = data.get("status_msg") or ""

    page.on("response", on_response)
    try:
        await page.goto(f"https://www.douyin.com/video/{aweme_id}",
                        wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        if "passport" in page.url or "/login" in page.url:
            return False, "logged_out:账号未登录,无法发评论"

        # 评论区懒加载:显式等输入框出现(全是 CSS 选择器,可合并等待),并轻滚一下触发渲染
        try:
            await human_scroll(page, distance=520, settle=False)
            await page.wait_for_selector(",".join(_COMMENT_INPUT), timeout=8000,
                                         state="attached")
        except Exception:
            pass

        editor = None
        # 回复模式:先在评论区找到目标评论,点它的「回复」打开内联框
        if reply_to_text:
            try:
                await _douyin_scroll_box(page, _FIND_COMMENT_SCROLL_BOX_JS)
                await human_wait(page, 1200)
                item = page.locator('[data-e2e="comment-item"]', has_text=reply_to_text[:20]).first
                if await item.count():
                    rbtn = item.get_by_text("回复", exact=False).first
                    await DEFAULT_HUMAN_ENGINE.click_locator(rbtn, page=page, timeout=4000)
                    await human_wait(page, 800)
                    editor = page.locator('[contenteditable="true"]').last
            except Exception:
                editor = None  # 回退到顶层评论框
            if editor is None and require_reply:
                return False, "未找到目标评论回复区，未发送成顶层评论"

        if editor is None:
            for sel in _COMMENT_INPUT:
                loc = page.locator(sel).first
                try:
                    if await loc.count():
                        editor = loc
                        break
                except Exception:
                    continue
        if editor is None:
            diag = ""
            try:
                diag = await page.evaluate(_DIAG_INPUTS)
            except Exception:
                pass
            _log.warning("抖音发评论未找到输入框: aweme=%s diag=%s", aweme_id, diag[:240])
            return False, ("未找到评论输入框(评论区可能未加载/被关闭/页面改版)。"
                           f"页面诊断: {diag[:300]}")

        await DEFAULT_HUMAN_ENGINE.type_text(editor, content, page=page, timeout=timeout_ms)
        await human_wait(page, 500)

        # 优先点发送按钮;找不到则回车提交
        sent = False
        for sel in _COMMENT_SUBMIT:
            try:
                btn = page.locator(sel).first
                if await btn.count() and await btn.is_enabled():
                    await DEFAULT_HUMAN_ENGINE.click_locator(btn, page=page, timeout=3000)
                    sent = True
                    break
            except Exception:
                continue
        if not sent:
            try:
                await page.keyboard.press("Enter")
                sent = True
            except Exception:
                pass
        if not sent:
            return False, "未找到发送按钮且回车提交失败"

        # 等抖音的发表接口回包(权威判据),最多 ~8s
        for _ in range(27):
            if pub["seen"]:
                break
            await human_wait(page, 300)

        if pub["seen"]:
            if pub["ok"]:
                return True, ""
            return False, (f"抖音拒绝评论(status_code={pub['code']}"
                           f"{' ' + pub['msg'] if pub['msg'] else ''})—— 多为验证码/频控/风控,"
                           f"请降低频率或换号稍后再试")

        # 没等到发表接口:多半是点击没真正触发提交,或被前置验证拦下
        try:
            left = (await editor.inner_text())[:50]
        except Exception:
            left = ""
        if content[:8] in left:
            return False, "已输入但未触发发表(可能弹了验证码/发送按钮未激活)"
        return False, "未捕获到抖音发表接口响应,无法确认是否成功(请人工核对该作品评论区)"
    except Exception as e:
        return False, f"发评论异常: {e!r}"
    finally:
        try:
            if page is not None and not page.is_closed():
                await page.close()
        except Exception:
            pass


def _extract_user(data) -> Optional[dict]:
    """从 profile 响应里挖出 user 对象(多结构兜底)。"""
    if not isinstance(data, dict):
        return None
    nested = data.get("data")
    for u in (data.get("user"), data.get("user_info"),
              nested.get("user") if isinstance(nested, dict) else None,
              nested.get("user_info") if isinstance(nested, dict) else None,
              data):
        if isinstance(u, dict) and u.get("sec_uid"):
            return u
    return None


def _extract_post_author(data, expected_sec_uid: str = "") -> Optional[dict]:
    """从本人作品接口里取作者。

    /user/profile/self 偶尔会因页面缓存而不发，但同一页面通常仍会请求
    /aweme/post。只有作者 sec_uid 与本地登录用户一致时才接纳，避免把
    精选页或其它主页的作者误绑到当前账号。
    """
    if not isinstance(data, dict):
        return None
    for item in data.get("aweme_list") or []:
        if not isinstance(item, dict):
            continue
        user = item.get("author")
        if not isinstance(user, dict) or not user.get("sec_uid"):
            continue
        if expected_sec_uid and str(user.get("sec_uid")) != expected_sec_uid:
            continue
        return user
    return None


def _user_from_web_storage(value) -> Optional[dict]:
    """把网页 localStorage 的 user_info 归一成抖音 user 形状。

    2026 版网页会稳定写入：
      {uid: <sec_uid>, nickname: ..., avatarUrl: ...}
    即使 profile/self 被缓存而未发，这份登录用户身份仍可用于打开显式主页。
    数字 uid 是内部账号号，不当作 sec_uid，防止构造错误主页。
    """
    if not isinstance(value, dict):
        return None
    sec_uid = str(value.get("sec_uid") or value.get("secUid") or "")
    if not sec_uid:
        uid = str(value.get("uid") or "")
        if len(uid) >= 24 and not uid.isdigit():
            sec_uid = uid
    if not sec_uid:
        return None
    user = {
        "sec_uid": sec_uid,
        "nickname": value.get("nickname") or value.get("name") or "",
    }
    avatar = value.get("avatarUrl") or value.get("avatar_url") or value.get("avatar")
    if isinstance(avatar, str) and avatar:
        user["avatar_thumb"] = {"url_list": [avatar]}
    return user


_READ_SELF_STORAGE_JS = """() => {
  const out = [];
  const keys = ['user_info', 'userInfo', 'user_info_passport'];
  for (const store of [window.localStorage, window.sessionStorage]) {
    for (const key of keys) {
      try {
        const raw = store.getItem(key);
        if (!raw) continue;
        let value = JSON.parse(raw);
        if (typeof value === 'string') value = JSON.parse(value);
        if (value && typeof value === 'object') out.push(value);
      } catch (_) {}
    }
  }
  return out;
}"""


async def _read_self_from_web_storage(page) -> Optional[dict]:
    try:
        values = await page.evaluate(_READ_SELF_STORAGE_JS)
    except Exception:
        return None
    merged: dict = {}
    for value in values or []:
        user = _user_from_web_storage(value)
        if not user:
            continue
        if merged.get("sec_uid") and user["sec_uid"] != merged["sec_uid"]:
            continue
        for key, item in user.items():
            if item not in (None, "", [], {}):
                merged[key] = item
    return merged or None


def _fill_missing_user_fields(target: dict, source: Optional[dict]) -> None:
    """用弱来源补空字段，不覆盖 profile/self 已返回的权威字段。"""
    for key, value in (source or {}).items():
        if key not in target or target[key] in (None, "", [], {}):
            target[key] = value


async def _refetch_in_page(page, full_url: str) -> Optional[dict]:
    """在 douyin 页面内重发 profile/self。剥掉一次性签名参数后走相对路径,
    抖音自己的 fetch 拦截器会重新补 a_bogus(同 account_hub._fetch_im_user_info)。"""
    try:
        u = urlsplit(full_url)
        qs = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
              if k not in _SIGN_PARAMS]
        path = u.path + (("?" + urlencode(qs)) if qs else "")
        return await page.evaluate(
            """async (p) => {
              try {
                const r = await fetch(p, {credentials:'include',
                                          headers:{'accept':'application/json'}});
                return await r.json();
              } catch (e) { return null; }
            }""", path)
    except Exception as e:
        _log.debug("抖音本人资料页内重拉失败: %r", e)
        return None


def _self_profile_session_is_invalid(has_login_btn, has_login_cookie,
                                     has_result: bool,
                                     profile_user_seen: bool) -> bool:
    """根据页面和 Cookie 证据判断本人登录态是否已经失效。

    登录 Cookie 即使仍在有效期内，也可能已被服务端撤销；页面明确显示可见的
    “登录”入口时，应优先判定为退出状态，避免把 localStorage 或缓存接口中的
    旧资料误当成一次成功的登录校验。
    """
    if has_login_btn is True:
        return True
    return bool(has_result and not profile_user_seen and has_login_cookie is False)


async def fetch_self_profile(mgr: BrowserManager, identity: Identity,
                             timeout_ms: int = 15000, block_media: bool = False
                             ) -> Tuple[dict, str]:
    """打开自己的主页,拦截 user/profile/self 拿登录账号真实资料。
    返回 (user dict, error)。error == "logged_out" 表示登录态失效。

    新版网页可能把 /user/self 重定向到 /jingxuan，且因 user_self_cache AB
    不再发 profile/self。此时从 localStorage.user_info 取得本人 sec_uid，
    再打开 /user/<sec_uid> 触发资料请求；仍未触发时，用同页 aweme/post 中
    sec_uid 完全匹配的 author 补资料。这些弱来源不作为登录有效的证据；
    未取得 profile/self 的成功响应时返回 auth_unconfirmed。

    拦截时若页面正在跳转，Patchright 读 body 会失败，故再补一发页内 refetch
    （抖音自己的 fetch 拦截器会补 a_bogus 签名）。
    注:query/user 不是资料接口,它返回的是设备会话记录(user_uid/browser_name),无 sec_uid。"""
    result: dict = {}
    api_seen = []                   # 看到的抖音 API 请求(诊断用)
    hit_apis = []                   # 命中的 profile/self(判断是"没发"还是"读不到")
    shapes = []                     # 命中但挖不出 user 时的响应结构/读取异常(标定用)
    self_urls: List[str] = []       # profile/self 的完整 URL(带 query),供页内 refetch 复用
    post_users: List[dict] = []     # profile/self 不发时，用本人作品 author 兜底
    storage_uid = ""
    profile_user_seen = False
    self_profile_error = ""
    error = ""
    page = await mgr.new_page(identity, block_media)

    def is_profile(resp):
        # 只认自己的 profile/self:profile/other 是看别人主页时发的,拦了会绑错号
        parsed = urlsplit(resp.url)
        host = (parsed.hostname or "").lower()
        return ((host == "douyin.com" or host.endswith(".douyin.com"))
                and parsed.path.rstrip("/") == "/" + SELF_PROFILE_API)

    async def on_response(resp):
        nonlocal profile_user_seen, self_profile_error
        url = resp.url
        if ("douyin.com" in url and ("/aweme/v1/web/" in url or "/web/api/" in url)
                and len(api_seen) < 40):
            api_seen.append(f"{resp.status} {url.split('?')[0]}")
        if is_profile(resp):
            if resp.status != 200:
                _, self_profile_error = parse_self_profile_response(
                    None, http_status=resp.status)
                return
            path = url.split("?")[0]
            hit_apis.append(path)
            if url not in self_urls:
                self_urls.append(url)
            try:
                data = await resp.json()
            except Exception as e:
                # 页面跳转会丢弃 body。别静默 return,否则日志显示"命中了"却查不出原因
                if len(shapes) < 4:
                    shapes.append(f"{path} body_read_failed={e!r}")
                return
            u, self_profile_error = parse_self_profile_response(data)
            if u:
                result.update(u)
                profile_user_seen = True
            elif isinstance(data, dict) and len(shapes) < 4:
                shapes.append(f"{path} keys={sorted(data)[:12]}")
        elif POST_API in url and resp.status == 200:
            try:
                data = await resp.json()
            except Exception:
                return
            # 此时可能还没读到 localStorage，先暂存；稍后按本人 sec_uid 严格筛选。
            u = _extract_post_author(data)
            if u:
                post_users.append(u)

    page.on("response", on_response)
    logged_out = False
    final_url = ""
    has_login_btn = None
    has_login_cookie = None
    try:
        # 先走本人路由；它即使重定向，登录页脚本通常也已经写好 user_info。
        for url in ("https://www.douyin.com/user/self", "https://www.douyin.com/"):
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # 等 hydrate/XHR；wait_for_response 若在 goto 后调用会漏掉已经返回的响应，
            # 因此统一由上面的 response handler 收集。
            await human_wait(page, min(max(timeout_ms // 4, 1800), 4000))
            final_url = page.url
            has_login_btn = await douyin_login_prompt_visible(page)
            if has_login_btn is True or self_profile_error == "logged_out":
                logged_out = True
                break

            storage_user = await _read_self_from_web_storage(page)
            if storage_user:
                storage_uid = str(storage_user.get("sec_uid") or "")
                _fill_missing_user_fields(result, storage_user)
                # aweme/post 可能比 localStorage 更早返回；现在才能安全确认它是本人。
                post_user = next(
                    (u for u in post_users
                     if str(u.get("sec_uid") or "") == storage_uid),
                    None,
                )
                if post_user:
                    result.update(post_user)
            if result:
                break

        # profile/self 被缓存/路由改写时，显式本人 sec_uid 路由会重新触发它。
        # 已经命中过权威资料接口则无需多跳一次。
        if not logged_out and storage_uid and not profile_user_seen:
            await page.goto(f"https://www.douyin.com/user/{storage_uid}",
                            wait_until="domcontentloaded", timeout=30000)
            await human_wait(page, min(max(timeout_ms // 3, 2200), 5000))
            final_url = page.url
            post_user = next(
                (u for u in reversed(post_users)
                 if str(u.get("sec_uid") or "") == storage_uid),
                None,
            )
            if post_user:
                result.update(post_user)

        if not logged_out and not profile_user_seen and self_urls:
            # 拦到了但 body 读不到:页内重发一次(此时页面已静止,不会再丢 body)
            data = await _refetch_in_page(page, self_urls[-1])
            u, self_profile_error = parse_self_profile_response(data)
            if u:
                result.update(u)
                profile_user_seen = True
            elif isinstance(data, dict) and len(shapes) < 6:
                shapes.append(f"refetch keys={sorted(data)[:12]}")
        # 是否能看到“登录”按钮(看到=其实没登录进去)
        if not logged_out:
            has_login_btn = await douyin_login_prompt_visible(page)
        try:
            cookies = await page.context.cookies("https://www.douyin.com/")
            has_login_cookie = any(c.get("name") in _LOGIN_COOKIES and c.get("value")
                                   for c in cookies)
        except Exception:
            has_login_cookie = None

        # 页面上的可见登录入口是最直接的退出证据。Cookie 可能尚未过期但已被
        # 服务端撤销；localStorage/profile 缓存也可能继续返回旧账号资料。
        if logged_out or self_profile_error == "logged_out" or _self_profile_session_is_invalid(
                has_login_btn, has_login_cookie, bool(result), profile_user_seen):
            result.clear()
            logged_out = True
        elif not profile_user_seen:
            # Cached identity + a session-looking Cookie can survive logout.
            # Public post authors/localStorage are useful for navigation only.
            result.clear()
            error = self_profile_error or "auth_unconfirmed"
    except Exception as e:
        # Navigation failures must not return a half-collected cached profile.
        result.clear()
        error = f"{e!r}"
    finally:
        finish = getattr(mgr, "finish_page", None)
        if callable(finish):
            try:
                await finish(identity, page)
            except Exception:
                pass
        else:
            try:
                await page.close()
            except Exception:
                pass

    if not result:
        if logged_out:
            error = "logged_out"
        elif has_login_cookie is False:
            error = "logged_out"
        elif not error:
            # 区分「接口没发出来」和「发了但取不到 user」——之前一律报后者,误导排查
            error = ("profile/self 命中但取不到 user" if hit_apis else "no_profile_xhr")
        _log.warning(
            "抖音本人资料未获取: err=%s final_url=%s login_btn=%s login_cookie=%s hit=%s",
            error, final_url, has_login_btn, has_login_cookie, hit_apis,
        )
        _log.debug("抖音本人资料诊断: shapes=%s api_seen(%d)=%s", shapes, len(api_seen), api_seen[:25])
    return result, error


def _dig_comment_list(data) -> list:
    """从创作中心各种可能的响应结构里挖出评论数组(防御式)。"""
    if not isinstance(data, dict):
        return []
    for key in ("comments", "comment_list", "comment_infos", "list", "data"):
        v = data.get(key)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):     # 再下钻一层
            for k2 in ("comments", "comment_list", "list"):
                if isinstance(v.get(k2), list):
                    return v[k2]
    return []


async def fetch_creator_comments(mgr: BrowserManager, identity: Identity,
                                 known_cids: Set[str], page_url: str,
                                 max_scrolls: int = 8, settle_ms: int = 1600,
                                 block_media: bool = True
                                 ) -> Tuple[List[dict], str]:
    """⚠️ 实验性:打开创作中心评论管理页,拦截评论列表接口(按时间序、含刚发的)。
    抖音改版时改 page_url 和下面的拦截判断即可。返回 (新评论原始列表, error)。
    创作中心 Cookie 与 www 同在 .douyin.com,故复用账号同一持久 profile。
    """
    collected: Dict[str, dict] = {}
    error = ""
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        url = resp.url
        # 宽松匹配:创作中心域名下任何含 comment 的接口
        if "creator.douyin.com" in url and "comment" in url and "list" in url:
            try:
                data = await resp.json()
            except Exception:
                return
            for c in _dig_comment_list(data):
                cid = str(c.get("cid") or c.get("comment_id") or "")
                if cid:
                    collected[cid] = c

    page.on("response", on_response)
    try:
        await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        # 若被重定向到登录页,说明创作者登录态失效
        if "/login" in page.url or "passport" in page.url:
            error = "创作者登录态已失效,请重新创作者登录"
        else:
            stagnant = 0
            for _ in range(max_scrolls):
                before = len(collected)
                await _douyin_scroll_box(page, _FIND_PROFILE_SCROLL_BOX_JS)
                await human_wait(page, settle_ms)
                if len(collected) == before:
                    stagnant += 1
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
            if not collected:
                error = error or "未拦截到创作中心评论(页面/接口可能已改版,见 README)"
    except Exception as e:
        error = f"打开创作中心失败: {e!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass

    new = [c for cid, c in collected.items() if cid not in known_cids]
    return new, error


async def fetch_douyin_home_feed(
    mgr: BrowserManager,
    identity: Identity,
    *,
    max_results: int = 20,
    max_scrolls: int = 3,
    settle_ms: int = 2600,
    block_media: bool = True,
    context=None,
) -> Tuple[List[dict], str]:
    """在账号隔离浏览器中打开抖音首页「推荐」流并拦截 /aweme/v1/web/tab/feed/ 响应。

    采用低频拟人翻页与阅读停留；遇到登录失效或验证码中间页立刻停止并回报上层熔断。
    """
    import random

    limit = max(1, min(40, int(max_results or 20)))
    rounds = max(1, min(5, int(max_scrolls or 3)))
    collected: Dict[str, dict] = {}
    error = ""
    risk_hit = ""
    auth_hit = False

    if context is not None:
        page = next((candidate for candidate in context.pages
                     if candidate.url == "about:blank"), None)
        page = page or await context.new_page()
    else:
        page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        nonlocal risk_hit, auth_hit
        url = str(resp.url or "")
        if not any(m in url for m in (
            "/aweme/v1/web/tab/feed/",
            "/aweme/v1/web/module/feed/",
            "/aweme/v1/web/aweme/feed/",
        )):
            return
        try:
            payload = await resp.json()
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        if _douyin_search_needs_verification(payload):
            risk_hit = "verification_required:抖音推荐流触发安全验证"
            return
        code = payload.get("status_code")
        if code not in (None, 0, "0"):
            msg = str(payload.get("status_msg") or "").lower()
            if str(code) in {"8", "2483"} or "login" in msg or "未登录" in msg:
                auth_hit = True
            elif any(k in msg for k in ("verify", "captcha", "risk", "验证", "风控")):
                risk_hit = f"verification_required:{msg or code}"
            return
        for raw in (payload.get("aweme_list") or []):
            if not isinstance(raw, dict):
                continue
            if raw.get("is_ads") or raw.get("raw_ad_data") or raw.get("cell_room"):
                continue
            aid = str(raw.get("aweme_id") or "").strip()
            if aid and aid not in collected:
                collected[aid] = raw

    page.on("response", on_response)
    try:
        await page.goto("https://www.douyin.com/?recommend=1", wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, max(2200, int(settle_ms)))
        cur_url = str(getattr(page, "url", "") or "").lower()
        if any(k in cur_url for k in ("verify", "captcha", "verifycenter")):
            risk_hit = "verification_required:抖音首页弹出安全验证页"
        elif await douyin_login_prompt_visible(page) is True and not collected:
            auth_hit = True

        stagnant = 0
        for _ in range(rounds):
            if risk_hit or auth_hit or len(collected) >= limit:
                break
            before = len(collected)
            # 首页推荐流通过下键或滚轮切换，穿插拟人阅读停留避免“0 完播速刷”污染推荐画像
            for _step in range(3):
                if len(collected) >= limit or risk_hit or auth_hit:
                    break
                try:
                    await page.keyboard.press("ArrowDown")
                except Exception:
                    await human_scroll(page, distance=760, direction=1, settle=False)
                await human_wait(page, int(random.uniform(1400, 2600)))
            await human_wait(page, int(random.uniform(1200, 2200)))
            if len(collected) == before:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0

        if risk_hit:
            error = risk_hit
        elif auth_hit and not collected:
            error = "logged_out:抖音登录态已失效，请重新登录"
        elif not collected:
            error = "未拦截到抖音首页推荐流响应（可能页面结构变化或账号需人工验证）"
    except Exception as exc:
        error = f"打开抖音首页推荐流失败: {exc!r}"
    finally:
        if context is None:
            try:
                await page.close()
            except Exception:
                pass
    return list(collected.values())[:limit], error
