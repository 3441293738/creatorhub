"""快手 Web 抓取(浏览器自动化 + 拦截 GraphQL 响应),与 douyin/fetcher.py 保持统一返回契约。

快手 PC 站把数据都打在 POST https://www.kuaishou.com/graphql 上,前端拦截响应即可:
  - 打开 /profile/{userId}      -> visionProfile(资料) + visionProfilePhotoList(作品)
  - 打开 /short-video/{photoId} -> visionVideoDetail + visionCommentList(评论)
登录态写在该账号专属持久 profile 里(www 与 cp 同顶域 .kuaishou.com 共享 Cookie)。

⚠️ 全部解析走「多候选键兜底」。快手 GraphQL operationName / 字段随版本变,
   若拿不到数据,优先核对 _dig_* 里的候选键与下面的页面 URL/选择器。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time

_log = logging.getLogger("creatorhub.browser.kuaishou")
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import quote

from .human_interaction import (
    DEFAULT_HUMAN_ENGINE,
    human_click_first,
    human_fill_first,
    human_scroll,
    human_wait,
)
from .identity import Identity
from .manager import BrowserManager

GRAPHQL_API = "/graphql"
# 评论现走 REST v2(实测):/rest/v/photo/comment/list 返回 rootCommentsV2
COMMENT_API = "/rest/v/photo/comment/"
# 作品列表现走 REST(实测 [ks_videos] 只见 /rest/v/profile/feed,无 graphql)
PROFILE_FEED_API = "/rest/v/profile/feed"
SEARCH_FEED_API = "/rest/v/search/feed"
PROFILE_URL = "https://www.kuaishou.com/profile/{uid}"
PHOTO_URL = "https://www.kuaishou.com/short-video/{pid}"
SEARCH_URL = "https://www.kuaishou.com/search/video?searchKey={keyword}"

# 快手新版页面把作品流/评论区放在可滚容器里；只读定位主内容区最大可滚容器包围盒，
# 避免误入窄侧栏，随后将鼠标移入容器并触发拟人惯性滚轮滚动，杜绝 scrollTo / scrollTop 机械跳变。
_FIND_KS_SCROLL_BOX_JS = """() => {
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const docEl = document.scrollingElement || document.documentElement;
  const docRange = docEl ? Math.max(0, (docEl.scrollHeight || 0) - (docEl.clientHeight || vh)) : 0;
  let best = null;
  let bestRange = 0;
  const minW = Math.max(360, vw * 0.4);
  for (const el of document.querySelectorAll('main,section,div,ul')) {
    const style = getComputedStyle(el);
    if (style.overflowY !== 'auto' && style.overflowY !== 'scroll' && style.overflowY !== 'overlay') continue;
    const r = el.getBoundingClientRect();
    if (r.width < minW || r.height < 220) continue;
    const range = (el.scrollHeight || 0) - (el.clientHeight || 0);
    if (range > 40 && range > bestRange) {
      best = r;
      bestRange = range;
    }
  }
  if (best && bestRange >= docRange) {
    return { x: best.x, y: best.y, width: best.width, height: best.height };
  }
  return { x: vw * 0.25, y: vh * 0.2, width: vw * 0.55, height: vh * 0.6 };
}"""


async def _ks_human_scroll(
    page,
    *,
    locate: bool = True,
    distance: int | None = None,
    direction: int = 1,
) -> None:
    if locate:
        try:
            box = await page.evaluate(_FIND_KS_SCROLL_BOX_JS)
            if isinstance(box, dict) and box.get("width") and box.get("height"):
                tx, ty = DEFAULT_HUMAN_ENGINE.sample_box_point(box)
                await DEFAULT_HUMAN_ENGINE.move_mouse(page, tx, ty)
        except Exception:
            pass
    await human_scroll(page, distance=distance, direction=direction, settle=False)


def _rf(d: dict, *keys, default=""):
    for k in keys:
        v = (d or {}).get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def _dig_rest_feeds(data: dict) -> list:
    """从 /rest/v/profile/feed 响应里挖出作品数组(feeds / list / data.feeds 兜底)。"""
    if not isinstance(data, dict):
        return []
    for key in ("feeds", "list", "photos"):
        v = data.get(key)
        if isinstance(v, list):
            return v
    d = data.get("data") or {}
    if isinstance(d, dict):
        for key in ("feeds", "list", "photos"):
            v = d.get(key)
            if isinstance(v, list):
                return v
    return []


def _dig_feeds(data: dict) -> list:
    """从 GraphQL 响应里挖出作品 feeds 数组(profile / search / 推荐都兜底)。"""
    d = (data or {}).get("data") or {}
    for key in ("visionProfilePhotoList", "visionSearchPhoto", "visionProfilePhotoListV2",
                "feeds", "brilliantTypeData"):
        v = d.get(key)
        if isinstance(v, dict) and isinstance(v.get("feeds"), list):
            return v["feeds"]
        if isinstance(v, list):
            return v
    return []


def _feed_id(feed: dict) -> str:
    if not isinstance(feed, dict):
        return ""
    photo = feed.get("photo") if isinstance(feed.get("photo"), dict) else feed
    return str(_rf(photo, "id", "photoId", "photo_id", default="") or "")


def _feed_ts(feed: dict) -> int:
    """从快手 feed 项里取出作品发布时间(秒)。timestamp 是毫秒。"""
    if not isinstance(feed, dict):
        return 0
    photo = feed.get("photo") if isinstance(feed.get("photo"), dict) else feed
    raw = _rf(photo, "timestamp", "createTime", "create_time", default=0)
    try:
        ts = int(raw)
    except (TypeError, ValueError):
        return 0
    return ts // 1000 if ts > 10_000_000_000 else ts


def _ks_page_reaches_boundary(items: list, known_ids: set, stop_before: int = 0) -> bool:
    """一整批作品都已见过 / 早于监控起点时,才认为翻到了历史边界。

    置顶作品会把旧 ID 混在首页,不能因为单个旧 ID 就停止(与抖音
    _page_reaches_boundary)。"""
    rows = [it for it in items if _feed_id(it)]
    if not rows:
        return False
    if known_ids and all(_feed_id(it) in known_ids for it in rows):
        return True
    if stop_before:
        times = [_feed_ts(it) for it in rows]
        return bool(times) and all(ts and ts < stop_before for ts in times)
    return False


def _search_feeds(data: dict) -> list:
    """兼容快手 REST 搜索与 GraphQL 搜索的常见响应外形。"""
    values = _dig_rest_feeds(data)
    if values:
        return values
    values = _dig_feeds(data)
    if values:
        return values
    payload = (data or {}).get("data") if isinstance(data, dict) else None
    if isinstance(payload, dict):
        for key in ("visionSearchPhoto", "searchPhoto", "photoList"):
            value = payload.get(key)
            if isinstance(value, dict):
                values = value.get("feeds") or value.get("list") or []
                if isinstance(values, list):
                    return values
    return []


def _dig_profile(data: dict) -> Optional[dict]:
    """从 visionProfile 响应里挖出 userProfile。"""
    d = (data or {}).get("data") or {}
    vp = d.get("visionProfile") or {}
    up = vp.get("userProfile") if isinstance(vp, dict) else None
    return up if isinstance(up, dict) else None


def _dig_comments(data: dict) -> list:
    """从评论响应里挖出评论数组。兼容多套:
      - REST v2:顶层 rootCommentsV2 / subCommentsV2(现行)
      - REST v2:data.rootCommentsV2 / data.comments / data.commentList
      - 旧 GraphQL:data.visionCommentList / commentListQuery(兜底)
      - 兜底:递归找任意层级「comment 命名键」下的列表(操作名/层级再变也能挖到)"""
    if not isinstance(data, dict):
        return []
    for key in ("rootCommentsV2", "subCommentsV2", "rootComments"):
        v = data.get(key)
        if isinstance(v, list):
            return v
    d = data.get("data") or {}
    if isinstance(d, dict):
        # 评论字段随版本变,先看 data 下直接挂的列表,再看嵌套容器。
        for key in ("rootCommentsV2", "subCommentsV2", "rootComments",
                    "commentList", "comments"):
            v = d.get(key)
            if isinstance(v, list):
                return v
        for key in ("visionCommentList", "commentListQuery"):
            v = d.get(key)
            if isinstance(v, dict):
                # 2026 详情页 commentListQuery 已切到 rootCommentsV2；旧解析只看
                # rootComments，导致页面明明显示评论却返回空列表。
                rc = (v.get("rootCommentsV2") or v.get("rootComments")
                      or v.get("commentList") or v.get("comments"))
                if isinstance(rc, list):
                    return rc
    found = _comment_lists_under_comment_key(data)
    return found[0] if found else []


def _looks_like_comment(item) -> bool:
    """判断单个 dict 是否像一条评论(带评论 id + 文本/作者字段)。"""
    if not isinstance(item, dict):
        return False
    has_id = ("commentId" in item or "comment_id" in item)
    has_text = any(k in item for k in
                   ("content", "text", "comment", "commentText", "comment_text"))
    has_author = any(k in item for k in
                     ("authorName", "author_name", "userName", "user_name", "name"))
    return has_id and (has_text or has_author)


def _comment_lists_under_comment_key(node, depth: int = 0, out: Optional[list] = None) -> list:
    """递归收集任意层级下的评论数组(评论接口改版兜底):
      - 键名含 comment 的 dict 列表;或
      - 首元素本身长得像评论(带 commentId/comment_id)的列表,不管键名。"""
    if out is None:
        out = []
    if depth > 8 or not isinstance(node, (dict, list)):
        return out
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                if ("comment" in str(k).lower()
                        or _looks_like_comment(v[0])):
                    out.append(v)
                    continue
            _comment_lists_under_comment_key(v, depth + 1, out)
    else:
        for item in node:
            _comment_lists_under_comment_key(item, depth + 1, out)
    return out


async def fetch_ks_search(mgr: BrowserManager, identity: Identity, keyword: str,
                          known_ids: Set[str], max_scrolls: int = 12,
                          settle_ms: int = 1800, block_media: bool = True,
                          stagnant_limit: int = 3
                          ) -> Tuple[List[dict], str]:
    """打开快手搜索页并拦截页面签名后的 REST/GraphQL 搜索响应。"""
    collected: Dict[str, dict] = {}
    error = ""
    api_seen: List[str] = []
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        url = resp.url
        is_rest = SEARCH_FEED_API in url
        is_graphql = GRAPHQL_API in url
        if not is_rest and not is_graphql:
            return
        operation = ""
        if is_graphql:
            try:
                post_data = resp.request.post_data or ""
                match = re.search(r'"operationName"\s*:\s*"([^"]+)"', post_data)
                operation = match.group(1) if match else ""
            except Exception:
                pass
            if operation not in {"visionSearchPhoto", "visionSearchPhotoV2"}:
                return
        if len(api_seen) < 40:
            api_seen.append(
                f"{resp.status} {'gql:' + (operation or '?') if is_graphql else SEARCH_FEED_API}")
        try:
            data = await resp.json()
        except Exception:
            return
        for raw in _search_feeds(data):
            if not isinstance(raw, dict):
                continue
            feed = raw if isinstance(raw.get("photo"), dict) else {
                "photo": raw,
                "author": raw.get("author") or raw.get("user") or {},
            }
            photo_id = _feed_id(feed)
            if photo_id:
                collected.setdefault(photo_id, feed)

    page.on("response", on_response)
    final_url = ""
    try:
        await page.goto(
            SEARCH_URL.format(keyword=quote(keyword, safe="")),
            wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        stagnant = 0
        for _ in range(max(1, min(40, int(max_scrolls or 1)))):
            before = len(collected)
            await _ks_human_scroll(page)
            await human_wait(page, settle_ms)
            if len(collected) == before:
                stagnant += 1
                if collected and stagnant >= max(
                        1, min(8, int(stagnant_limit or 1))):
                    break
            else:
                stagnant = 0
        final_url = page.url
        if not collected:
            if "passport" in final_url or "/login" in final_url:
                error = "logged_out:登录态失效,请重新登录"
            else:
                error = "未拦截到快手搜索结果(关键词可能无结果或页面接口已调整)"
    except Exception as exc:
        error = f"打开快手搜索页失败: {exc!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass

    if not collected:
        _log.warning("快手搜索未拦截到结果: final_url=%s api_seen=%d", final_url, len(api_seen))
        _log.debug("快手搜索 api_seen=%s", api_seen[:40])
    return [feed for photo_id, feed in collected.items()
            if photo_id not in known_ids], error


async def fetch_ks_videos(mgr: BrowserManager, identity: Identity, user_id: str,
                          known_ids: Set[str], max_scrolls: int = 12,
                          settle_ms: int = 1800, block_media: bool = True,
                          open_url: str = "", stop_before: int = 0,
                          min_scrolls: int = 2
                          ) -> Tuple[List[dict], Optional[dict], str]:
    """打开创作者主页并下滑,拦截 GraphQL 收集作品 feeds。
    返回 (新作品 feed 列表, 作者 userProfile dict, error)。
    open_url 非空时直接打开它(如站内「我」入口解析出的自己主页链接)。
    stop_before>0 时,翻到整页都早于该时间戳(秒)即停止,用于历史回填边界;
    min_scrolls 保证至少真实滚动几次,避免首屏置顶旧作品直接截断扫描。"""
    collected: Dict[str, dict] = {}
    pages: List[List[dict]] = []   # 每批响应新增的作品(边界判断用,同抖音 post_pages)
    author: Optional[dict] = None
    error = ""
    api_seen: list = []          # 诊断:看到的 GraphQL operation + 其它响应路径
    feed_sample: list = []       # 标定:REST feed 首个作品项样本(字段核对用)
    last_has_more: Optional[bool] = None
    page = await mgr.new_page(identity, block_media)

    def _update_ks_has_more(data: dict) -> None:
        nonlocal last_has_more
        if not isinstance(data, dict):
            return
        candidates = [data]
        inner = data.get("data")
        if isinstance(inner, dict):
            candidates.append(inner)
            for key in ("visionProfilePhotoList", "visionProfilePhotoListV2"):
                sub = inner.get(key)
                if isinstance(sub, dict):
                    candidates.append(sub)
        for obj in candidates:
            if "pcursor" in obj:
                pcursor = str(obj.get("pcursor") or "").strip()
                if pcursor.lower() == "no_more":
                    last_has_more = False
                    return
                if pcursor:
                    last_has_more = True
                    return
            if "hasMore" in obj or "has_more" in obj:
                raw_more = obj.get("hasMore") if "hasMore" in obj else obj.get("has_more")
                last_has_more = bool(raw_more) and str(raw_more).strip().lower() not in {"0", "false"}
                return

    async def on_response(resp):
        nonlocal author
        # 快手作品现走 REST /rest/v/profile/feed(实测项已含嵌套 photo,同 graphql 形状);
        # 直接透传给下游 _norm_ks_work(读 feed.photo),老账号仍走 graphql,两路都收
        if PROFILE_FEED_API in resp.url:
            try:
                data = await resp.json()
            except Exception:
                return
            _update_ks_has_more(data)
            items = _dig_rest_feeds(data)
            batch: List[dict] = []
            for it in items:
                photo = it.get("photo") if isinstance(it, dict) else None
                if not isinstance(photo, dict):
                    continue
                pid = str(_rf(photo, "id", "photoId", "photo_id", default=""))
                if not pid:
                    continue
                if pid not in collected:
                    batch.append(it)
                collected[pid] = it       # 整项带 photo,交 _norm_ks_work 统一归一
                if not feed_sample:
                    feed_sample.append("photo=" + str(photo)[:1100])   # 核对 photo 字段名
                if author is None and it.get("author"):
                    author = {"profile": it["author"]}
            if batch:
                pages.append(batch)
            return
        if GRAPHQL_API in resp.url:
            # GraphQL 都打到 /graphql,operationName 在请求体里 —— 取出来看到底发了哪些查询
            op = ""
            try:
                pd = resp.request.post_data or ""
                m = re.search(r'"operationName"\s*:\s*"([^"]+)"', pd)
                op = m.group(1) if m else ""
            except Exception:
                pass
            if len(api_seen) < 40:
                api_seen.append(f"{resp.status} gql:{op or '?'}")
        elif "kuaishou.com" in resp.url and resp.request.resource_type in ("xhr", "fetch"):
            if len(api_seen) < 40:
                p = resp.url.split("?")[0].split("kuaishou.com")[-1]
                api_seen.append(f"{resp.status} {p}")
        if GRAPHQL_API not in resp.url:
            return
        try:
            data = await resp.json()
        except Exception:
            return
        _update_ks_has_more(data)
        batch = []
        for feed in _dig_feeds(data):
            photo = (feed.get("photo") or {}) if isinstance(feed, dict) else {}
            pid = str(photo.get("id") or feed.get("id") or "")
            if pid:
                if pid not in collected:
                    batch.append(feed)
                collected[pid] = feed
                if author is None and feed.get("author"):
                    author = {"profile": feed["author"]}
        if batch:
            pages.append(batch)
        up = _dig_profile(data)
        if up and author is None:
            author = up

    page.on("response", on_response)
    final_url = ""
    try:
        await page.goto(open_url or PROFILE_URL.format(uid=user_id),
                        wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        stagnant = 0
        scroll_limit = max(1, min(100, int(max_scrolls or 1)))
        min_scrolls = max(1, min(min_scrolls, scroll_limit))
        for scroll_index in range(scroll_limit):
            before = len(collected)
            pages_before = len(pages)
            # 快手主页每页瀑布流高度常超 1800px，多段拟人阻尼滚轮脉冲触底加载，一有新响应即停手。
            for stroke in range(4):
                stroke_distance = int(DEFAULT_HUMAN_ENGINE.rng.randint(850, 1350))
                await _ks_human_scroll(
                    page, locate=(stroke == 0), distance=stroke_distance
                )
                await human_wait(page, 320)
                if len(pages) > pages_before or len(collected) > before:
                    break
            await human_wait(
                page,
                min(settle_ms, 700) if len(pages) > pages_before else settle_ms,
            )
            fresh_pages = pages[pages_before:]
            boundary = any(_ks_page_reaches_boundary(p, known_ids, stop_before)
                           for p in fresh_pages)
            # 至少真实滚动几次,避免首屏里一个置顶旧作品直接截断扫描。
            if scroll_index + 1 >= min_scrolls and boundary:
                break
            if len(collected) == before:
                if collected and last_has_more is False:
                    break
                if collected and last_has_more is True and stagnant < 3:
                    await _ks_human_scroll(page, locate=False, distance=320, direction=-1)
                    await human_wait(page, 280)
                    await _ks_human_scroll(
                        page,
                        locate=True,
                        distance=int(DEFAULT_HUMAN_ENGINE.rng.randint(1000, 1450)),
                    )
                    await human_wait(page, settle_ms)
                    if len(collected) > before:
                        stagnant = 0
                        continue
                stagnant += 1
                stagnant_limit = 4 if last_has_more is True else 3
                if collected and scroll_index + 1 >= min_scrolls and stagnant >= stagnant_limit:
                    break
            else:
                stagnant = 0
        final_url = page.url
        if not collected:
            if "passport" in final_url or "/login" in final_url:
                error = "logged_out:登录态失效,请重新登录"
            else:
                error = "未拦截到作品数据(可能未登录/被风控/该用户无公开作品)"
    except Exception as e:
        error = f"打开主页失败: {e!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass

    if not collected:
        _log.warning("快手主页未拦截到作品: final_url=%s api_seen=%d", final_url, len(api_seen))
        _log.debug("快手主页 api_seen=%s", api_seen[:40])
    if feed_sample:
        _log.debug("快手 REST feed 样本长度=%d", len(feed_sample[0]))

    new_items = [feed for pid, feed in collected.items() if pid not in known_ids]
    return new_items, author, error


async def fetch_ks_comments(mgr: BrowserManager, identity: Identity, photo_id: str,
                            known_cids: Set[str], max_scrolls: int = 6,
                            settle_ms: int = 1600, block_media: bool = True
                            ) -> Tuple[List[dict], str]:
    """打开作品详情页,滚动评论区翻页,拦截评论 GraphQL 收集评论原始 JSON。
    返回 (新评论原始列表, error)。"""
    collected: Dict[str, dict] = {}
    error = ""
    api_seen: list = []       # 诊断:详情页发出的 xhr/fetch 响应路径(核对评论接口是否变更)
    gql_shape: list = []      # 诊断:graphql 响应的 operationName + data 顶层键(定位评论结构)
    gql_sample: list = []     # 诊断:疑似评论 graphql 响应的截断 JSON(定位字段层级)
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        url = resp.url
        is_graphql = GRAPHQL_API in url
        is_rest_comment = "/comment" in url.lower()
        # 快手评论现走 REST v2(/rest/v/photo/comment/*),也可能回退 graphql;
        # 其它 xhr/fetch 路径只记录诊断,便于评论接口改版时核对。
        if "kuaishou.com" in url and resp.request.resource_type in ("xhr", "fetch"):
            if len(api_seen) < 60:
                p = url.split("?")[0].split("kuaishou.com")[-1]
                api_seen.append(f"{resp.status} {p}")
        if not is_graphql and not is_rest_comment:
            return
        operation = ""
        if is_graphql:
            try:
                post_data = resp.request.post_data or ""
                match = re.search(r'"operationName"\s*:\s*"([^"]+)"', post_data)
                operation = match.group(1) if match else ""
            except Exception:
                pass
        try:
            data = await resp.json()
        except Exception:
            return
        if is_graphql and len(gql_shape) < 40:
            d = data.get("data") if isinstance(data, dict) else None
            keys = list(d.keys()) if isinstance(d, dict) else []
            gql_shape.append(f"{operation or '?'}->{keys}")
            # 疑似评论的响应,截断存一份原始 JSON 便于核对字段层级。
            if len(gql_sample) < 6 and (
                    "comment" in operation.lower()
                    or any("comment" in str(k).lower() for k in keys)):
                try:
                    gql_sample.append(
                        f"{operation or '?'}:{json.dumps(d, ensure_ascii=False)[:800]}")
                except Exception:
                    pass
        for c in _dig_comments(data):
            cid = str((c or {}).get("comment_id") or (c or {}).get("commentId")
                      or (c or {}).get("id") or "")
            if cid:
                collected[cid] = c

    page.on("response", on_response)
    final_url = ""
    try:
        await page.goto(PHOTO_URL.format(pid=photo_id),
                        wait_until="domcontentloaded", timeout=30000)
        # 详情页比主页重(视频播放器 + 评论区异步渲染),多等一拍让首屏评论请求发出
        await human_wait(page, settle_ms + 1200)
        stagnant = 0
        for _ in range(max_scrolls):
            before = len(collected)
            await _ks_human_scroll(page)
            await human_wait(page, settle_ms)
            if len(collected) == before:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0
        final_url = page.url
    except Exception as e:
        error = f"打开作品页失败: {e!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass

    if not collected and not error:
        if "passport" in final_url or "/login" in final_url:
            error = "logged_out:登录态失效,请重新登录"
        else:
            _log.warning("快手详情页未拦截到评论: photo_id=%r final_url=%s", photo_id, final_url)
            _log.debug("快手评论诊断: api_seen=%s gql_shape=%s", api_seen, gql_shape)
            sample = gql_sample[0][:600] if gql_sample else "无"
            error = f"未拦截到评论; 评论响应样本={sample}"
    new = [c for cid, c in collected.items() if cid not in known_cids]
    return new, error


_SELF_LINK_RE = re.compile(r"/profile/([0-9a-zA-Z_\-]+)")

# 快手 visionProfile 查询(实测标定,字段与 _dig_profile/parse_self_user 对齐)
_VISION_PROFILE_QUERY = (
    "query visionProfile($userId: String) {\n"
    "  visionProfile(userId: $userId) {\n"
    "    result\n"
    "    hostName\n"
    "    userProfile {\n"
    "      ownerCount { fan photo follow photo_public __typename }\n"
    "      profile { gender user_name user_id headurl user_text __typename }\n"
    "      isFollowing\n"
    "      __typename\n"
    "    }\n"
    "    __typename\n"
    "  }\n"
    "}\n"
)

# 在已登录页面里直接 POST graphql(同源带 Cookie,快手 graphql 无需签名)。
# 传 {op, query, variables},返回解析后的 JSON。
_KS_GQL_JS = """
async (v) => {
  try {
    const r = await fetch("https://www.kuaishou.com/graphql", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({
        operationName: v.op,
        variables: v.variables,
        query: v.query,
      }),
    });
    return await r.json();
  } catch (e) { return { __err: String(e) }; }
}
"""

# 登录后取「本人」资料的 REST 接口(实测 hit:含本人 userId)。先 GET,失败再 POST。
_KS_REST_PROFILE_JS = """
async () => {
  const url = "https://www.kuaishou.com/rest/v/profile/get";
  for (const m of ["GET", "POST"]) {
    try {
      const opt = { method: m, credentials: "include" };
      if (m === "POST") { opt.headers = {"Content-Type":"application/json"}; opt.body = "{}"; }
      const r = await fetch(url, opt);
      const j = await r.json();
      if (j && (j.result === 1 || j.userProfile || j.profile || j.user || j.data)) {
        j.__method = m; return j;
      }
      j.__method = m; j.__nohit = true; return j;
    } catch (e) { /* try next method */ }
  }
  return { __err: "profile/get fetch failed" };
}
"""


def _extract_rest_profile(data: dict):
    """从 /rest/v/profile/get 响应里抽出 userProfile 结构(喂给 parse_self_user)。
    快手该接口字段未知,这里多形状兜底;并把扁平计数归并进 ownerCount。"""
    if not isinstance(data, dict):
        return None, []
    # 2026 /rest/v/profile/get 当前直接返回扁平字段：
    # {eid,userName,userId,userDefineId,userHead,fans,follows,...}。
    # eid 才是 /profile/{id} 可用的公开 id；数字 userId 不能直开主页。
    if data.get("result") in (1, "1") and (
            data.get("userName") or data.get("user_name")):
        public_id = (data.get("eid") or data.get("encryptedUserId")
                     or data.get("user_id") or "")
        display_id = (data.get("userDefineId") or data.get("kwaiId")
                      or data.get("userId") or "")
        profile = {
            "user_id": str(public_id or ""),
            "user_name": data.get("userName") or data.get("user_name") or "",
            "kwaiId": str(display_id or ""),
            "eid": str(public_id or ""),
            "gender": data.get("sex") or data.get("gender") or "",
            "headurl": (data.get("userHead") or data.get("headurl")
                        or data.get("headUrl") or ""),
        }
        counts = {
            "fan": data.get("fans", data.get("fan", 0)),
            "follow": data.get("follows", data.get("follow", 0)),
            "like": data.get("like", data.get("likes", 0)),
            "photo_public": data.get(
                "photo_public", data.get("photoCount", data.get("photo", 0))),
        }
        return {"profile": profile, "ownerCount": counts}, list(data.keys())
    # 1) 已是 graphql 形状
    up = data.get("userProfile")
    if isinstance(up, dict) and up.get("profile"):
        return up, list(up.keys())
    # 2) 找像 profile 的容器
    NAME_KEYS = ("user_name", "userName", "name", "nickName", "nickname")
    for key in ("profile", "user", "userInfo", "data", "owner"):
        c = data.get(key)
        if isinstance(c, dict) and any(k in c for k in NAME_KEYS):
            oc = (c.get("ownerCount") or data.get("ownerCount")
                  or data.get("counts") or {})
            # 扁平计数兜底
            flat = {k: c.get(k) or data.get(k) for k in
                    ("fan", "photo", "photo_public", "follow", "fanCount",
                     "photoCount", "follower", "fans", "follows")}
            merged = {**{k: v for k, v in flat.items() if v is not None}, **oc}
            return {"profile": c, "ownerCount": merged}, list(c.keys())
    # 3) 顶层就是扁平 profile
    if any(k in data for k in NAME_KEYS):
        return ({"profile": data, "ownerCount": data.get("ownerCount") or {}},
                list(data.keys()))
    return None, list(data.keys())


def _harvest_self(node, uid: str, out: list, depth: int = 0):
    """在任意 JSON 里找"含本人数字 userId 的那个对象",抽出 昵称/头像/真实 3x user_id。
    依据:uid(cookie 里的数字 userId)确凿是本人,谁的字段里带它,谁就是自己。"""
    if depth > 8 or out or not uid:
        return
    if isinstance(node, dict):
        # 本对象的标量值里是否出现本人 uid
        hit = any(str(v) == uid for v in node.values()
                  if isinstance(v, (str, int)))
        if hit:
            name = (node.get("user_name") or node.get("userName") or node.get("name")
                    or node.get("nickName") or node.get("nickname") or "")
            head = (node.get("headurl") or node.get("headerUrl") or node.get("avatar")
                    or node.get("headUrl") or "")
            if isinstance(head, list):
                head = (head[0].get("url") if head and isinstance(head[0], dict)
                        else (head[0] if head else "")) or ""
            u3 = (node.get("eid") or node.get("encryptedUserId") or "")
            uid_field = node.get("user_id") or node.get("userId") or node.get("id") or ""
            # user_id 形如 3x... 才是 web profile id;纯数字则不是
            if isinstance(uid_field, str) and uid_field.startswith("3x"):
                u3 = u3 or uid_field
            if name or head or u3:
                out.append({"profile": {"user_name": name, "headurl": head,
                                        "user_id": u3}})
                return
        for v in node.values():
            _harvest_self(v, uid, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _harvest_self(v, uid, out, depth + 1)


_KS_WEB_ORIGIN = "https://www.kuaishou.com/"
_KS_CP_ORIGIN = "https://cp.kuaishou.com/"
_KS_LOGIN_BUTTON_SELECTORS = (
    'span[role="button"]:has-text("登录")',
    'button:has-text("登录")',
    '[class*="login-button"]',
    '[class*="login-btn"]',
)
_KS_CP_LOGIN_BUTTON_SELECTORS = (
    'button:has-text("立即登录")',
    '[role="button"]:has-text("立即登录")',
    'a:has-text("立即登录")',
    'div:text-is("立即登录")',
    'span:text-is("立即登录")',
) + _KS_LOGIN_BUTTON_SELECTORS
_KS_LOGIN_PROMPT_TEXTS = frozenset({
    "登录",
    "立即登录",
    "登录/注册",
    "登录注册",
    "请登录",
    "去登录",
    "扫码登录",
})
_KS_CP_BOILERPLATE_NAMES = frozenset({
    "快手",
    "快手创作者服务平台",
    "创作者服务平台",
    "创作服务平台",
    "立即登录",
    "登录",
    "平台介绍",
    "机构入驻",
    "视频上传",
})


def _is_ks_web_auth_cookie(name: str) -> bool:
    """判断是否为 www.kuaishou.com 实际携带的主站登录会话令牌 Cookie。"""
    clean = str(name or "").strip()
    return (
        clean in {"passToken", "web_st", "kuaishou.server.web_st"}
        or (clean.startswith("kuaishou.server.") and clean.endswith("_st"))
        or clean.endswith(".webday7_st")
        or clean.endswith(".web_st")
    )


def _is_ks_creator_auth_cookie(name: str) -> bool:
    """判断是否为 cp.kuaishou.com 创作者平台会话令牌 Cookie。"""
    clean = str(name or "").strip()
    return (
        clean in {"kuaishou.web.cp.api_st", "kuaishou.web.cp.api_ph"}
        or (clean.startswith("kuaishou.web.cp.") and clean.endswith("_st"))
    )


def _cookie_applies_to_host(cookie: dict, host: str, now: float) -> bool:
    """判断单条 Cookie 是否未过期且会被浏览器发往目标主机。"""
    if not isinstance(cookie, dict):
        return False
    val = str(cookie.get("value") or "").strip()
    if not val:
        return False
    exp = cookie.get("expires")
    if exp is not None and not isinstance(exp, bool):
        try:
            exp_ts = float(exp)
            if exp_ts > 0 and exp_ts <= now:
                return False
        except (TypeError, ValueError):
            pass
    dom = str(cookie.get("domain") or "").strip().lower()
    if not dom:
        return True
    target = str(host or "").strip().lower().lstrip(".")
    if dom.startswith("."):
        root = dom.lstrip(".")
        return target == root or target.endswith("." + root)
    return dom == target


def _cookie_applies_to_ks_web(cookie: dict, now: float) -> bool:
    """判断单条 Cookie 是否未过期且会被浏览器发往 www.kuaishou.com。"""
    return _cookie_applies_to_host(cookie, "www.kuaishou.com", now)


async def _read_ks_web_cookies(context) -> Tuple[List[dict], bool]:
    """读取当前上下文里未过期且作用于 www.kuaishou.com 的 Cookie。

    不能直接用全域名 ``context.cookies()`` 判定主站是否登录：快手主站
    ``kuaishou.server.webday7_st`` / ``.kuaishou.com userId`` 约 7 天过期，
    但 ``id.kuaishou.com`` 下的 ``passToken`` / ``userId`` 仍可能未过期且
    不会被浏览器发往 ``www.kuaishou.com``。
    """
    now = time.time()
    try:
        try:
            raw = await context.cookies([_KS_WEB_ORIGIN])
        except TypeError:
            raw = await context.cookies()
    except Exception:
        return [], False
    return [c for c in (raw or []) if _cookie_applies_to_ks_web(c, now)], True


async def _read_ks_creator_cookies(context) -> Tuple[List[dict], bool]:
    """读取当前上下文里未过期且作用于 cp.kuaishou.com 的 Cookie。"""
    now = time.time()
    try:
        try:
            raw = await context.cookies([_KS_CP_ORIGIN])
        except TypeError:
            raw = await context.cookies()
    except Exception:
        return [], False
    return [
        c for c in (raw or []) if _cookie_applies_to_host(c, "cp.kuaishou.com", now)
    ], True


async def _detect_ks_creator_login_prompt(page) -> Optional[bool]:
    """检测快手创作者平台页面是否处于未登录态（跳护照页或显示「立即登录」）。"""
    try:
        url = (page.url or "").lower()
        if "passport.kuaishou.com" in url or "id.kuaishou.com" in url or "/login" in url:
            return True
    except Exception:
        pass
    saw_check = False
    for selector in _KS_CP_LOGIN_BUTTON_SELECTORS:
        try:
            loc = page.locator(selector)
            cnt = await loc.count()
            saw_check = True
            for idx in range(min(cnt, 6)):
                cand = loc.nth(idx)
                if not await cand.is_visible():
                    continue
                raw_text = await cand.inner_text()
                norm_text = re.sub(r"\s+", "", raw_text or "")
                if norm_text in _KS_LOGIN_PROMPT_TEXTS:
                    return True
        except Exception:
            continue
    return False if saw_check else None


async def _detect_ks_login_prompt(page) -> Optional[bool]:
    """检测快手主站页面是否明确处于未登录态（跳登录页或显示可见登录入口）。"""
    try:
        url = (page.url or "").lower()
        if "passport.kuaishou.com" in url or "id.kuaishou.com" in url or "/login" in url:
            return True
    except Exception:
        pass
    saw_check = False
    try:
        loc = page.locator('[role="button"].sidebar-login-button')
        cnt = await loc.count()
        saw_check = True
        for idx in range(min(cnt, 4)):
            if await loc.nth(idx).is_visible():
                return True
    except Exception:
        pass
    for selector in _KS_LOGIN_BUTTON_SELECTORS:
        try:
            loc = page.locator(selector)
            cnt = await loc.count()
            saw_check = True
            for idx in range(min(cnt, 6)):
                cand = loc.nth(idx)
                if not await cand.is_visible():
                    continue
                raw_text = await cand.inner_text()
                norm_text = re.sub(r"\s+", "", raw_text or "")
                if norm_text in _KS_LOGIN_PROMPT_TEXTS:
                    return True
        except Exception:
            continue
    return False if saw_check else None


async def fetch_ks_self_profile(mgr: BrowserManager, identity: Identity,
                                timeout_ms: int = 15000, block_media: bool = False
                                ) -> Tuple[dict, str]:
    """拿登录账号真实资料。难点:数字 userId 不被 visionProfile 接受,/profile 通配会 404,
    首页 DOM 链接多是推荐位(会抓成别人)。可靠做法:登录 cookie 里的数字 userId 确凿是本人,
    拦截首页所有响应,找出"正文里出现该 userId"的那个响应,从中抽出本人昵称/头像/真实 3x id,
    再用 3x id 调 visionProfile 拿完整粉丝/作品数。
    返回 (userProfile dict, error)。error == "logged_out" 表示登录态失效。"""
    result: dict = {}
    error = ""
    page = await mgr.new_page(identity, block_media)
    logged_out = False
    has_login_btn = None
    attempts: List[str] = []
    profile_seen = asyncio.Event()

    # 先取 www.kuaishou.com 作用域下未过期的 Cookie（在导航前就绪，供响应监听匹配 uid）
    web_cks0, cookies_checked = await _read_ks_web_cookies(page.context)
    has_web_auth = any(_is_ks_web_auth_cookie(c.get("name", "")) for c in web_cks0)
    uid_cookie = next(
        (str(c.get("value") or "") for c in web_cks0
         if c.get("name") == "userId" and c.get("value")),
        "",
    )

    hits: list = []          # 含本人 uid 的响应里抽出的 profile 候选
    hit_urls: list = []      # 命中响应的 URL(诊断用)

    async def on_response(resp):
        nonlocal result
        rt = resp.request.resource_type
        if rt not in ("xhr", "fetch", "document"):
            return
        # 首屏自己的 profile/get 请求由快手页面签过名；直接复用这个响应。
        # 在 page.evaluate 里另发同 URL 会被 result=50「签名验证失败」拒绝。
        if "/rest/v/profile/get" in resp.url:
            try:
                payload = await resp.json()
            except Exception:
                payload = None
            up, keys = _extract_rest_profile(payload or {})
            attempts.append(f"captured_rest:top_keys={keys[:14]}")
            if up and up.get("profile"):
                result = up
                profile_seen.set()
        if not uid_cookie or len(hits) >= 3:
            return
        try:
            txt = await resp.text()
        except Exception:
            return
        if uid_cookie not in txt:
            return
        hit_urls.append(resp.url.split("?")[0])
        try:
            _harvest_self(json.loads(txt), uid_cookie, hits)
        except Exception:
            pass

    page.on("response", on_response)

    async def _vp(uid: str):
        try:
            data = await page.evaluate(_KS_GQL_JS, {
                "op": "visionProfile", "query": _VISION_PROFILE_QUERY,
                "variables": {"userId": str(uid)}})
        except Exception as e:
            attempts.append(f"vp({uid}):eval_err({e!r})")
            return None
        up = _dig_profile(data)
        uname = ((up or {}).get("profile") or {}).get("user_name") or ""
        attempts.append(f"vp({uid}):name={uname or '-'}"
                        + (f",errors={data.get('errors')}" if (data or {}).get("errors") else ""))
        return up if (up and up.get("profile")) else None

    try:
        await page.goto("https://www.kuaishou.com/new-reco",
                        wait_until="domcontentloaded",
                        timeout=30000)
        try:
            await asyncio.wait_for(profile_seen.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            await human_wait(page, 500)
        has_login_btn = await _detect_ks_login_prompt(page)

        # ① 主路径:使用页面首屏已经签名的 /rest/v/profile/get 响应。
        self3x = ""
        if result and result.get("profile"):
            pf = result["profile"]
            # 真实 web profile id 是 3x... 形式,可能落在 user_id / eid / kwaiId 任一字段,
            # 直接扫描所有字符串值找 3x 开头的那个
            self3x = next((str(v) for v in pf.values()
                           if isinstance(v, str) and v.startswith("3x")), "")
            attempts.append(f"captured_profile:name={pf.get('user_name') or pf.get('userName') or pf.get('name') or '-'},"
                            f"3x={self3x or '-'},pf_keys={list(pf.keys())[:14]}")

        # ② 用真实 3x id 调 visionProfile 拿权威资料(含正确头像 + 粉丝/作品数,字段对齐)
        if self3x:
            full = await _vp(self3x)
            if full and full.get("profile"):
                captured = (result or {}).get("profile") or {}
                captured_counts = (result or {}).get("ownerCount") or {}
                # visionProfile 当前不回显用户自定义快手号；保留首屏
                # profile/get 的快手号、性别、关注和获赞，避免补全资料时丢失。
                for key in ("kwaiId", "gender"):
                    if captured.get(key) and not full["profile"].get(key):
                        full["profile"][key] = captured[key]
                full_counts = full.setdefault("ownerCount", {})
                for key in ("follow", "like"):
                    if key in captured_counts and key not in full_counts:
                        full_counts[key] = captured_counts[key]
                result = full      # graphql 字段与 parse_self_user 完全对齐(头像=headurl)

        # ③ 兜底:用"含本人 uid 的响应"里 harvest 出的 3x id / 资料
        if not result and hits:
            best = next((h for h in hits
                         if (h["profile"].get("user_id") or "").startswith("3x")), hits[0])
            h3x = best["profile"].get("user_id") or ""
            attempts.append(f"harvest:name={best['profile'].get('user_name') or '-'},"
                            f"3x={h3x or '-'},urls={hit_urls[:4]}")
            if h3x:
                full = await _vp(h3x)
                if full:
                    result = full
            if not result and (best["profile"].get("user_name")
                               or best["profile"].get("headurl")):
                result = best

        web_cks_after, cookies_checked_after = await _read_ks_web_cookies(page.context)
        if cookies_checked_after:
            has_web_auth = any(
                _is_ks_web_auth_cookie(c.get("name", "")) for c in web_cks_after
            )
            cookies_checked = True

        if has_login_btn is True:
            # uid/passToken 可能仍保存在本地但已被服务端撤销；真实页面显示登录时
            # 不接受 REST、GraphQL 或首页缓存中的旧资料。
            result = {}
            logged_out = True
        elif not result and cookies_checked and not has_web_auth:
            # 页面成功打开但无资料返回，且 www.kuaishou.com 已无有效会话令牌
            # （例如 7 天 webday7_st 到期，仅剩 id.kuaishou.com 的 passToken）。
            logged_out = True
    except Exception as e:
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
        if logged_out and not error:
            error = "logged_out"
        elif not error:
            error = "no_profile_data"
        _log.warning(
            "快手本人资料未获取: err=%s login_btn=%s web_auth=%s hit_urls=%s",
            error, has_login_btn, has_web_auth if cookies_checked else None, hit_urls[:6],
        )
    return result, error


def _normalize_ks_creator_profile(raw: dict) -> dict:
    """将创作者平台响应规范化为 parse_self_user 结构，并避免纯数字 userId 覆盖 3x sec_uid。"""
    profile_in = (raw.get("profile") if isinstance(raw, dict) else None) or {}
    counts_in = (raw.get("ownerCount") if isinstance(raw, dict) else None) or {}
    if not isinstance(profile_in, dict):
        profile_in = {}
    if not isinstance(counts_in, dict):
        counts_in = {}

    public_3x = ""
    for candidate in (
        profile_in.get("eid"),
        profile_in.get("encryptedUserId"),
        profile_in.get("user_id"),
    ):
        text = str(candidate or "").strip()
        if text.startswith("3x"):
            public_3x = text
            break

    raw_name = str(
        profile_in.get("user_name")
        or profile_in.get("userName")
        or profile_in.get("nickName")
        or profile_in.get("nickname")
        or profile_in.get("name")
        or ""
    ).strip()
    if raw_name in _KS_CP_BOILERPLATE_NAMES:
        raw_name = ""

    raw_head = (
        profile_in.get("headurl")
        or profile_in.get("headerUrl")
        or profile_in.get("headUrl")
        or profile_in.get("userHead")
        or profile_in.get("avatar")
        or ""
    )
    if isinstance(raw_head, list):
        first = raw_head[0] if raw_head else ""
        raw_head = first.get("url", "") if isinstance(first, dict) else str(first or "")

    kwai_id = str(
        profile_in.get("kwaiId") or profile_in.get("userDefineId") or ""
    ).strip()
    gender = str(profile_in.get("gender") or profile_in.get("sex") or "").strip()

    stat_keys = ("fan", "fans", "follower", "fanCount", "photo", "photo_public",
                 "photoCount", "work", "follow", "follows", "following", "like", "likes")
    has_stats = any(counts_in.get(k) not in (None, "") for k in stat_keys)
    return {
        "profile": {
            "user_id": public_3x,
            "user_name": raw_name[:40],
            "headurl": str(raw_head or "").strip(),
            "kwaiId": kwai_id,
            "gender": gender,
        },
        "ownerCount": dict(counts_in) if has_stats else {},
        "_creator_only": True,
        "_has_stats": has_stats,
    }


async def fetch_ks_creator_profile(mgr: BrowserManager, identity: Identity,
                                   timeout_ms: int = 15000, block_media: bool = False
                                   ) -> Tuple[dict, str]:
    """校验快手创作者服务平台（cp.kuaishou.com）登录态并尽量补全本人创作者资料。

    当账号仅通过「创作者中心登录」或主站 7 天 webday7_st 过期但 cp.kuaishou.com
    会话仍有效时，避免被主站未登录误判为整体失效。
    """
    result: dict = {}
    error = ""
    page = await mgr.new_page(identity, block_media)
    logged_out = False
    has_login_btn = None
    profile_seen = asyncio.Event()

    cp_cks0, cookies_checked = await _read_ks_creator_cookies(page.context)
    has_cp_auth = any(_is_ks_creator_auth_cookie(c.get("name", "")) for c in cp_cks0)
    uid_cookie = next(
        (str(c.get("value") or "") for c in cp_cks0
         if c.get("name") in {"userId", "bUserId"} and c.get("value")),
        "",
    )
    hits: list = []
    hit_urls: list = []

    async def on_response(resp):
        nonlocal result
        rt = resp.request.resource_type
        if rt not in ("xhr", "fetch"):
            return
        url = str(resp.url or "")
        if "cp.kuaishou.com/" not in url:
            return
        try:
            payload = await resp.json()
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        res_code = payload.get("result")
        if res_code not in (None, 1, "1", 0, "0"):
            return
        url_l = url.lower()
        if any(tok in url_l for tok in (
            "/account", "/personal", "/profile", "/userinfo", "/user/",
            "/authority", "/overview", "/home", "/creator/info",
        )):
            cand = None
            up, _ = _extract_rest_profile(payload)
            if up and up.get("profile"):
                cand = up
            elif isinstance(payload.get("data"), dict):
                up2, _ = _extract_rest_profile(payload["data"])
                if up2 and up2.get("profile"):
                    cand = up2
            if cand:
                norm = _normalize_ks_creator_profile(cand)
                if norm["profile"].get("user_name") or norm["profile"].get("headurl"):
                    result = norm
                    hit_urls.append(url.split("?")[0])
                    profile_seen.set()
                    return
        if uid_cookie and len(hits) < 3:
            try:
                raw_txt = json.dumps(payload, ensure_ascii=False)
            except Exception:
                return
            if uid_cookie in raw_txt:
                hit_urls.append(url.split("?")[0])
                _harvest_self(payload, uid_cookie, hits)

    page.on("response", on_response)
    try:
        await page.goto("https://cp.kuaishou.com/profile",
                        wait_until="domcontentloaded",
                        timeout=30000)
        try:
            await asyncio.wait_for(profile_seen.wait(), timeout=4.5)
        except asyncio.TimeoutError:
            await human_wait(page, 1200)

        has_login_btn = await _detect_ks_creator_login_prompt(page)
        cp_cks_after, cookies_checked_after = await _read_ks_creator_cookies(page.context)
        if cookies_checked_after:
            has_cp_auth = any(
                _is_ks_creator_auth_cookie(c.get("name", "")) for c in cp_cks_after
            )
            cookies_checked = True

        if has_login_btn is True:
            result = {}
            logged_out = True
        elif cookies_checked and not has_cp_auth:
            result = {}
            logged_out = True
        else:
            if not result and hits:
                result = _normalize_ks_creator_profile(hits[0])
            if not result:
                dom_name = ""
                for sel in (
                    '[class*="user-name"]', '[class*="userName"]',
                    '[class*="creator-name"]', '[class*="nick-name"]',
                    '[class*="nickname"]', '.user-name',
                ):
                    try:
                        loc = page.locator(sel)
                        for idx in range(min(await loc.count(), 4)):
                            cand = loc.nth(idx)
                            if not await cand.is_visible():
                                continue
                            txt = (await cand.inner_text() or "").strip()
                            if txt and txt not in _KS_CP_BOILERPLATE_NAMES and len(txt) <= 40:
                                dom_name = txt
                                break
                        if dom_name:
                            break
                    except Exception:
                        continue
                result = {
                    "profile": {
                        "user_id": "",
                        "user_name": dom_name,
                        "headurl": "",
                        "kwaiId": "",
                        "gender": "",
                    },
                    "ownerCount": {},
                    "_creator_only": True,
                    "_has_stats": False,
                }
    except Exception as e:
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
        if logged_out and not error:
            error = "logged_out"
        elif not error:
            error = "no_profile_data"
        _log.warning(
            "快手创作者资料未获取: err=%s login_btn=%s cp_auth=%s hit_urls=%s",
            error, has_login_btn, has_cp_auth if cookies_checked else None, hit_urls[:6],
        )
    return result, error


# ── 快手发评论(浏览器自动化)──
# 评论输入框 / 发送按钮选择器(快手改版时改这里)
_COMMENT_INPUT = [
    'textarea[placeholder*="评论"]',
    'div[contenteditable="true"][placeholder*="评论"]',
    '.comment-editor [contenteditable="true"]',
    'textarea.comment-input',
    'div[contenteditable="true"]',
    'textarea',
]
_COMMENT_SUBMIT = [
    'button:has-text("发送")',
    'button:has-text("发布")',
    '.submit-btn',
    'span:has-text("发送")',
]


async def post_ks_comment(mgr: BrowserManager, identity: Identity, photo_id: str,
                          content: str, reply_to_text: str = "", headed: bool = True,
                          settle_ms: int = 1800, timeout_ms: int = 12000
                          ) -> Tuple[bool, str]:
    """用账号持久 profile(已含登录态)打开作品页,在评论框输入并发送。
    headed=True:弹真实窗口(写操作有头更稳,且能手动过验证码)。
    返回 (ok, error)。⚠️ 选择器随快手改版可能失效,集中在 _COMMENT_INPUT/_COMMENT_SUBMIT。"""
    content = (content or "").strip()
    if not content:
        return False, "空文案"
    ctx = None
    if headed:
        ctx = await mgr.open_headed(identity)
        page = await ctx.new_page()
    else:
        page = await mgr.new_page(identity, block_media=False)
    # 拦截评论提交接口。快手评论读取走 REST v2(/rest/v/photo/comment/list),
    # 提交大概率是同族的 /rest/v/photo/comment/add(result==1 表示成功);
    # 同时兜底 graphql 的 visionAddComment mutation。⚠️ add 端点名需真机抓包确认。
    pub = {"seen": False, "ok": False, "msg": ""}

    async def on_response(resp):
        if pub["seen"]:
            return
        url = resp.url
        is_rest_add = "/rest/v/photo/comment/add" in url or "/comment/add" in url
        if not is_rest_add and GRAPHQL_API not in url:
            return
        try:
            data = await resp.json()
        except Exception:
            return
        if is_rest_add:           # REST v2:顶层 result==1 即成功
            pub["seen"] = True
            pub["ok"] = data.get("result") in (1, "1")
            pub["msg"] = data.get("error_msg") or data.get("errorMsg") or ""
            return
        d = (data or {}).get("data") or {}
        for key in ("visionAddComment", "addComment", "commentAdd"):
            if key in d:
                r = d[key] or {}
                pub["seen"] = True
                pub["ok"] = (r.get("result") in (1, "1", None)) and not r.get("errorMsg")
                pub["msg"] = r.get("errorMsg") or ""
                break

    page.on("response", on_response)
    try:
        await page.goto(PHOTO_URL.format(pid=photo_id),
                        wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, settle_ms)
        if "passport" in page.url or "/login" in page.url:
            return False, "logged_out:账号未登录,无法发评论"

        try:
            await human_scroll(page, distance=520, settle=False)
            await page.wait_for_selector(",".join(_COMMENT_INPUT), timeout=8000,
                                         state="attached")
        except Exception:
            pass

        editor = None
        for sel in _COMMENT_INPUT:
            loc = page.locator(sel).first
            try:
                if await loc.count():
                    editor = loc
                    break
            except Exception:
                continue
        if editor is None:
            return False, "未找到评论输入框(评论区可能未加载/被关闭/页面改版)"

        await DEFAULT_HUMAN_ENGINE.type_text(editor, content, page=page, timeout=timeout_ms)
        await human_wait(page, 500)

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

        for _ in range(27):       # 等提交接口回包,最多 ~8s
            if pub["seen"]:
                break
            await human_wait(page, 300)

        if pub["seen"]:
            if pub["ok"]:
                return True, ""
            return False, (f"快手拒绝评论({pub['msg'] or '未知原因'})—— 多为验证码/频控/风控,"
                           f"请降低频率或换号稍后再试")
        return False, "未捕获到快手提交接口响应,无法确认是否成功(请人工核对该作品评论区)"
    except Exception as e:
        return False, f"发评论异常: {e!r}"
    finally:
        try:
            if page is not None and not page.is_closed():
                await page.close()
        except Exception:
            pass


def _dig_ks_recommend_feeds(data: dict) -> list:
    """兼容快手新版推荐流（GraphQL brilliantTypeData / visionRecommend 与 REST /rest/v/brilliant/feed）。"""
    if not isinstance(data, dict):
        return []
    for key in ("feeds", "list", "photos"):
        val = data.get(key)
        if isinstance(val, list) and val:
            return val
    d = data.get("data")
    if isinstance(d, dict):
        for key in (
            "brilliantTypeData",
            "brilliantData",
            "visionRecommend",
            "visionHotRank",
            "visionFeed",
            "feeds",
            "list",
            "photos",
        ):
            val = d.get(key)
            if isinstance(val, dict):
                for inner in ("feeds", "list", "photos"):
                    arr = val.get(inner)
                    if isinstance(arr, list) and arr:
                        return arr
            elif isinstance(val, list) and val:
                return val
    return _dig_feeds(data) or _dig_rest_feeds(data)


async def fetch_ks_home_feed(
    mgr: BrowserManager,
    identity: Identity,
    *,
    max_results: int = 20,
    max_scrolls: int = 3,
    settle_ms: int = 2600,
    block_media: bool = True,
) -> Tuple[List[dict], str]:
    """在账号隔离浏览器中打开快手推荐页(/new-reco)拦截个性化首页推荐流。"""
    import random

    limit = max(1, min(35, int(max_results or 20)))
    rounds = max(1, min(5, int(max_scrolls or 3)))
    collected: Dict[str, dict] = {}
    error = ""
    risk_hit = ""
    auth_hit = False
    page = await mgr.new_page(identity, block_media)

    async def on_response(resp):
        nonlocal risk_hit, auth_hit
        url = str(resp.url or "")
        is_gql = GRAPHQL_API in url
        is_rest_reco = any(m in url for m in (
            "/rest/v/brilliant/feed",
            "/rest/v/recommend/",
            "/rest/v/feed/",
            "/rest/n/feed/",
        ))
        if not is_gql and not is_rest_reco:
            return
        if is_gql:
            op = ""
            try:
                post_data = resp.request.post_data or ""
                m = re.search(r'"operationName"\s*:\s*"([^"]+)"', post_data)
                op = (m.group(1) if m else "").lower()
            except Exception:
                pass
            if op and not any(k in op for k in ("brilliant", "recommend", "feed", "reco")):
                return
        if resp.status in (401,):
            auth_hit = True
            return
        if resp.status in (403, 429):
            risk_hit = f"http_{resp.status}:快手推荐流触发频控/风控"
            return
        try:
            data = await resp.json()
        except Exception:
            return
        if not isinstance(data, dict):
            return
        result_code = data.get("result")
        if result_code in (2, 109, 401):
            msg = str(data.get("error_msg") or data.get("message") or "").lower()
            if "login" in msg or "登录" in msg:
                auth_hit = True
                return
            if any(k in msg for k in ("verify", "captcha", "验证", "风控", "频繁")):
                risk_hit = f"verification_required:{msg or result_code}"
                return
        for raw in _dig_ks_recommend_feeds(data):
            if not isinstance(raw, dict):
                continue
            feed = raw if isinstance(raw.get("photo"), dict) else {
                "photo": raw,
                "author": raw.get("author") or raw.get("user") or {},
            }
            pid = _feed_id(feed)
            if pid and pid not in collected:
                collected[pid] = feed

    page.on("response", on_response)
    try:
        await page.goto("https://www.kuaishou.com/new-reco", wait_until="domcontentloaded", timeout=30000)
        await human_wait(page, max(2200, int(settle_ms)))
        cur_url = str(getattr(page, "url", "") or "").lower()
        if "passport" in cur_url or "/login" in cur_url:
            auth_hit = True
        elif any(k in cur_url for k in ("captcha", "verify")):
            risk_hit = "verification_required:快手推荐页触发安全验证"

        stagnant = 0
        for _ in range(rounds):
            if risk_hit or auth_hit or len(collected) >= limit:
                break
            before = len(collected)
            await _ks_human_scroll(page)
            await human_wait(page, int(random.uniform(2400, 4800)))
            if len(collected) == before:
                try:
                    await page.keyboard.press("ArrowDown")
                    await human_wait(page, int(random.uniform(1800, 3200)))
                except Exception:
                    pass
            if len(collected) == before:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0

        if risk_hit:
            error = risk_hit
        elif auth_hit and not collected:
            error = "logged_out:快手登录态已失效，请重新登录"
        elif not collected:
            error = "未拦截到快手首页推荐流（请确认账号已登录且未触发滑块验证）"
    except Exception as exc:
        error = f"打开快手推荐页失败: {exc!r}"
    finally:
        try:
            await page.close()
        except Exception:
            pass
    return list(collected.values())[:limit], error


async def fetch_ks_video_detail(
    mgr: BrowserManager,
    identity: Identity,
    photo_id: str,
    *,
    source_url: str = "",
    block_media: bool = False,
) -> Tuple[Optional[dict], str]:
    """在隔离浏览器中打开快手单条作品页，拦截 visionVideoDetail / __APOLLO_STATE__ / 同源 GraphQL 获取实时互动指标。"""
    pid = str(photo_id or "").strip()
    url = str(source_url or "").strip() or (f"https://www.kuaishou.com/short-video/{pid}" if pid else "")
    if not url:
        return None, "missing_photo_id"

    found: Optional[dict] = None
    comment_count_hint: Optional[int] = None
    risk_hit = ""
    auth_hit = False
    page = await mgr.new_page(identity, block_media=block_media)

    async def on_response(resp):
        nonlocal found, comment_count_hint, risk_hit, auth_hit
        u = str(resp.url or "").lower()
        if "kuaishou.com" not in u or ("graphql" not in u and "videodetail" not in u and "photo" not in u):
            return
        if resp.status in (401, 403, 429):
            risk_hit = f"http_{resp.status}:快手单作品页触发限流/验证"
            return
        try:
            data = await resp.json()
        except Exception:
            return
        if not isinstance(data, dict):
            return
        d = data.get("data") if isinstance(data.get("data"), dict) else {}
        vcl = d.get("visionCommentList")
        if isinstance(vcl, dict):
            cc = vcl.get("commentCountV2") if vcl.get("commentCountV2") is not None else vcl.get("commentCount")
            if isinstance(cc, (int, float)) and cc >= 0:
                comment_count_hint = int(cc)
        if found is not None:
            return
        vd = d.get("visionVideoDetail")
        if isinstance(vd, dict) and isinstance(vd.get("photo"), dict):
            photo = vd["photo"]
            cand_id = str(photo.get("id") or photo.get("photoId") or "").strip()
            if cand_id and (not pid or cand_id == pid):
                found = {
                    "photo": dict(photo),
                    "author": dict(vd.get("author")) if isinstance(vd.get("author"), dict) else {},
                }
                return
        for raw in _dig_feeds(data):
            if not isinstance(raw, dict):
                continue
            cand_id = _feed_id(raw)
            if cand_id and (not pid or cand_id == pid):
                found = {
                    "photo": dict(raw["photo"]) if isinstance(raw.get("photo"), dict) else dict(raw),
                    "author": dict(raw.get("author") or raw.get("user") or {}) if isinstance(raw.get("author") or raw.get("user"), dict) else {},
                }
                return

    async def _read_apollo() -> Optional[dict]:
        try:
            apollo_hit = await page.evaluate(
                """(targetId) => {
                    const pickFields = (p) => ({
                        id: p.id || p.photoId || targetId || '',
                        caption: p.caption || p.name || '',
                        likeCount: p.likeCount ?? null,
                        realLikeCount: p.realLikeCount ?? null,
                        viewCount: p.viewCount ?? p.playCount ?? null,
                        commentCount: p.commentCount ?? null,
                        shareCount: p.shareCount ?? null,
                        coverUrl: p.coverUrl || p.cover_url || p.webpCoverUrl || '',
                        photoUrl: p.photoUrl || p.photo_url || '',
                        timestamp: p.timestamp ?? p.createTime ?? null,
                        duration: p.duration ?? null,
                    });
                    const root = window.__APOLLO_STATE__;
                    const client = (root && (root.defaultClient || root)) || null;
                    if (!client || typeof client !== 'object') return null;
                    let photo = null;
                    if (targetId) {
                        photo = client['VisionVideoDetailPhoto:' + targetId] || null;
                    }
                    if (!photo) {
                        for (const [k, v] of Object.entries(client)) {
                            if (!v || typeof v !== 'object') continue;
                            if (k.startsWith('VisionVideoDetailPhoto:') || (targetId && (v.id === targetId || v.photoId === targetId) && (v.likeCount != null || v.realLikeCount != null || v.viewCount != null || v.caption))) {
                                photo = v;
                                break;
                            }
                        }
                    }
                    if (!photo) return null;
                    let author = {};
                    for (const [k, v] of Object.entries(client)) {
                        if (k.startsWith('VisionVideoDetailAuthor:') && v && typeof v === 'object') {
                            author = { id: v.id || '', name: v.name || v.userName || '' };
                            break;
                        }
                    }
                    return { photo: pickFields(photo), author };
                }""",
                pid,
            )
            if isinstance(apollo_hit, dict) and isinstance(apollo_hit.get("photo"), dict) and apollo_hit["photo"].get("id"):
                return apollo_hit
        except Exception as exc:
            _log.debug("fetch_ks_video_detail apollo eval failed: %s", exc)
        return None

    async def _fetch_in_page_graphql() -> Optional[dict]:
        if not pid:
            return None
        try:
            gql_res = await page.evaluate(
                """async (targetId) => {
                    try {
                        const r = await fetch('https://www.kuaishou.com/graphql', {
                            method: 'POST',
                            credentials: 'include',
                            headers: { 'content-type': 'application/json' },
                            body: JSON.stringify({
                                operationName: 'visionVideoDetail',
                                variables: { photoId: targetId, page: 'detail' },
                                query: 'query visionVideoDetail($photoId: String, $type: String, $page: String, $webPageArea: String) { visionVideoDetail(photoId: $photoId, type: $type, page: $page, webPageArea: $webPageArea) { status type author { id name } photo { id duration caption likeCount realLikeCount coverUrl timestamp viewCount } } }'
                            })
                        });
                        const data = await r.json();
                        const vd = data && data.data && data.data.visionVideoDetail;
                        if (vd && vd.photo && vd.photo.id) {
                            return { photo: vd.photo, author: vd.author || {} };
                        }
                    } catch (_) {}
                    return null;
                }""",
                pid,
            )
            if isinstance(gql_res, dict) and isinstance(gql_res.get("photo"), dict):
                return gql_res
        except Exception as exc:
            _log.debug("fetch_ks_video_detail graphql fallback failed: %s", exc)
        return None

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=35000)
        for _ in range(10):
            await human_wait(page, 450)
            cur_url = str(getattr(page, "url", "") or "").lower()
            if "passport" in cur_url or "/login" in cur_url:
                auth_hit = True
                break
            if any(k in cur_url for k in ("captcha", "verify")):
                risk_hit = "verification_required:快手作品页触发安全验证"
                break
            if found is None:
                found = await _read_apollo()
            if found is not None and comment_count_hint is not None:
                break

        if found is None and not risk_hit and not auth_hit:
            found = await _fetch_in_page_graphql()

        if found is not None:
            if comment_count_hint is not None and isinstance(found.get("photo"), dict):
                if found["photo"].get("commentCount") is None:
                    found["photo"]["commentCount"] = comment_count_hint
            return found, ""
        if risk_hit:
            return None, risk_hit
        if auth_hit:
            return None, "logged_out:快手登录态已失效，请重新登录"
        _log.warning("fetch_ks_video_detail 未解析到数据: pid=%s url=%s", pid, getattr(page, "url", ""))
        return None, "未解析到快手作品详情数据"
    except Exception as exc:
        return None, f"打开快手作品页失败: {exc!r}"
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass
        finish = getattr(mgr, "finish_page", None)
        if callable(finish):
            try:
                await finish(identity, page)
            except Exception:
                pass
        else:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass
