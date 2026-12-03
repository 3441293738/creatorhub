"""从创作者中心页面被动捕获作品分析响应。"""
from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from patchright.async_api import Error as BrowserError

from ..platforms.douyin.detail import detail_response_error
from ..platforms.douyin.work_analytics import AnalyticsResponse, ITEM_ID_KEYS, analytics_key
from ..risk import RiskCategory, classify_platform_error
from .douyin_auth import CREATOR_LOGIN_ERROR


_CREATOR_HOST = "creator.douyin.com"
_DATA_PATH = ("data", "analysis", "item", "janus")


def _is_data_request(request) -> bool:
    url = urlsplit(request.url)
    return (request.resource_type in {"fetch", "xhr"} and url.hostname == _CREATOR_HOST
            and any(word in url.path.lower() for word in _DATA_PATH))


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


def _requested_item_id(url) -> str:
    return next((value for key, value in parse_qsl(url.query)
                 if analytics_key(key) in ITEM_ID_KEYS), "")


def _page_kind(actual, expected, item_id: str) -> str:
    if item_id and (actual.path, actual.query, actual.fragment) == (
            expected.path, expected.query, expected.fragment):
        return "detail"
    if item_id and actual.path == expected.path and _requested_item_id(actual) == item_id:
        return "detail"
    return "list"


async def _read_responses(responses, page_kind: str):
    captured: list[AnalyticsResponse] = []
    for response in responses:
        error = _response_error(response.status)
        if error:
            return captured, error
        if not response.ok:
            continue
        try:
            payload = await response.json()
        except (ValueError, BrowserError):
            continue
        error = _response_error(response.status, payload)
        if error:
            return captured, error
        url = urlsplit(response.url)
        captured.append({"page": page_kind, "path": url.path,
                         "item_id": _requested_item_id(url), "payload": payload})
    return captured, ""


async def capture_work_analytics_page(page, page_url: str, item_id: str = ""):
    """仅接收本次导航发起的请求，避免上一条作品的迟到响应串入。"""
    expected = urlsplit(page_url)
    if expected.scheme != "https" or expected.hostname != _CREATOR_HOST:
        return [], "作品分析页面 URL 必须使用 https://creator.douyin.com"
    requests = set()
    responses = []

    def on_request(request):
        if _is_data_request(request):
            requests.add(request)

    def on_response(response):
        if response.request in requests:
            responses.append(response)

    page.on("request", on_request)
    page.on("response", on_response)
    try:
        document = await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1600)
    finally:
        page.remove_listener("response", on_response)
        page.remove_listener("request", on_request)

    actual = urlsplit(page.url)
    if "/login" in actual.path or "passport" in (actual.hostname or "") + actual.path:
        return [], CREATOR_LOGIN_ERROR
    if actual.hostname != _CREATOR_HOST:
        return [], "作品分析页跳出了抖音创作者中心"
    if document:
        error = _response_error(document.status)
        if error or not document.ok:
            return [], error or f"作品分析页返回 HTTP {document.status}"
    return await _read_responses(responses, _page_kind(actual, expected, item_id))
