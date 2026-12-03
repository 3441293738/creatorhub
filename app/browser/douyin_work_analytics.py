"""捕获创作者中心本次页面导航和标签点击的分析响应。"""
from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from ..platforms.douyin.detail import detail_response_error
from ..platforms.douyin.work_analytics import AnalyticsResponse, DETAIL_PATHS, KEYWORD, LIST_PATHS
from ..risk import RiskCategory, classify_platform_error
from .douyin_auth import CREATOR_LOGIN_ERROR


_CREATOR_HOST = "creator.douyin.com"
_DETAIL_TABS = ("流量分析", "跳出分析", "观众分析", "评论热词")
_QUERY_FIELDS = {"item_id", "id", "analysis_type", "metrics", "trend_type", "time_unit", "metrics_group"}
_RESPONSE_WINDOW_MS = 2500


def _response_error(status: int, payload=None) -> str | ConnectionError:
    category, signal = classify_platform_error("", status_code=status)
    if category == RiskCategory.AUTH:
        return CREATOR_LOGIN_ERROR
    if category == RiskCategory.RISK:
        return f"risk:{signal}"
    if category == RiskCategory.NETWORK:
        return ConnectionError(f"抖音创作者中心请求失败 ({signal})")
    if isinstance(payload, dict) and status == 200:
        error = detail_response_error(payload)
        if error == "logged_out":
            return CREATOR_LOGIN_ERROR
        if error.startswith("risk:"):
            return error
    return ""


def _page_error(page, document) -> str | ConnectionError:
    url = urlsplit(page.url)
    if "/login" in url.path or "passport" in (url.hostname or "") + url.path:
        return CREATOR_LOGIN_ERROR
    if url.hostname != _CREATOR_HOST:
        return "作品分析页跳出了抖音创作者中心"
    if document and not document.ok:
        return _response_error(document.status) or f"作品分析页返回 HTTP {document.status}"
    return ""


async def _read_responses(responses, page_kind: str, captured: list[AnalyticsResponse]):
    batch = responses[:]
    responses.clear()
    for response, url, query, owner in batch:
        error = _response_error(response.status)
        if error:
            return error
        if not response.ok:
            continue
        payload = await response.json()
        error = _response_error(response.status, payload)
        if error:
            return error
        if isinstance(payload, dict):
            captured.append({"page": page_kind, "path": url.path, "item_id": owner,
                             "query": query, "payload": payload})
    return ""


async def _visit(page, page_url, page_kind, item_id, responses):
    document = await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
    captured: list[AnalyticsResponse] = []
    if error := _page_error(page, document):
        return captured, error
    # DOM 就绪后，各标签还会异步发起分析请求。
    await page.wait_for_timeout(_RESPONSE_WINDOW_MS)
    if error := _page_error(page, document) or await _read_responses(responses, page_kind, captured):
        return captured, error
    if item_id and urlsplit(page.url).path == urlsplit(page_url).path:
        for label in _DETAIL_TABS:
            await page.get_by_text(label, exact=True).first.click(timeout=10000)
            await page.wait_for_timeout(_RESPONSE_WINDOW_MS)
            if error := _page_error(page, document) or await _read_responses(responses, page_kind, captured):
                return captured, error
    return captured, ""


async def capture_work_analytics_page(page, page_url: str, item_id: str = ""):
    """只接收本次主文档发起且属于目标作品的响应。"""
    expected = urlsplit(page_url)
    if expected.scheme != "https" or expected.hostname != _CREATOR_HOST:
        return [], "作品分析页面 URL 必须使用 https://creator.douyin.com"
    page_kind, paths = ("detail", DETAIL_PATHS) if item_id else ("list", LIST_PATHS)
    requests, responses = {}, []
    active_document = False

    def on_navigation(frame):
        nonlocal active_document
        if frame == page.main_frame:
            actual = urlsplit(frame.url)
            active_document = (actual.hostname, actual.path) == (expected.hostname, expected.path)

    def on_request(request):
        url = urlsplit(request.url)
        if (not active_document or request.resource_type not in {"fetch", "xhr"}
                or url.hostname != _CREATOR_HOST or url.path not in paths or request.frame != page.main_frame):
            return
        query = {key: value for key, value in parse_qsl(url.query) if key in _QUERY_FIELDS}
        owner = query.get("id" if url.path == KEYWORD else "item_id", "")
        if not item_id or owner == item_id:
            requests[request] = url, query, owner

    def on_response(response):
        if request := requests.pop(response.request, None):
            responses.append((response, *request))

    listeners = {"framenavigated": on_navigation, "request": on_request, "response": on_response}
    for event, listener in listeners.items():
        page.on(event, listener)
    try:
        return await _visit(page, page_url, page_kind, item_id, responses)
    finally:
        for event, listener in listeners.items():
            page.remove_listener(event, listener)
