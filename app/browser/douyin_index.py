"""从抖音指数页面被动捕获当前关键词的 JSON 响应。"""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from ..risk import RiskCategory, classify_platform_error


INDEX_HOST = "trendinsight.oceanengine.com"
INDEX_LOGIN_REQUIRED = "index_login_required"
INDEX_LOGIN_MESSAGE = "抖音指数未登录，请在账号浏览器里登录一次 trendinsight.oceanengine.com"


def is_index_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == INDEX_HOST


def _json_content_type(response) -> bool:
    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media_type == "application/json" or media_type.endswith("+json")


def _http_error(status: int) -> str | ConnectionError:
    category, signal = classify_platform_error("", status_code=status)
    if category == RiskCategory.AUTH:
        return INDEX_LOGIN_REQUIRED
    if category == RiskCategory.RISK:
        return f"risk:{signal}"
    if category == RiskCategory.NETWORK:
        return ConnectionError(f"抖音指数请求失败 ({signal})")
    return ""


def _is_login_url(url: str) -> bool:
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path.lower()
    return ("passport" in host.split(".") or "sso" in host.split(".")
            or any(segment.removesuffix(".html") in {"login", "passport", "sso"}
                   for segment in path.split("/")))


async def _capture_response(response) -> dict:
    url = urlsplit(response.url)
    captured = {"path": url.path, "payload": await response.json()}
    if keywords := parse_qs(url.query).get("keyword"):
        captured["keyword"] = keywords[0]
    return captured


async def _read_responses(responses):
    captured = []
    for response in responses:
        error = _http_error(response.status)
        if error:
            return captured, error
        if response.ok and _json_content_type(response):
            captured.append(await _capture_response(response))
    if not captured:
        return [], "未拦截到抖音指数 JSON，请检查指数页 URL"
    return captured, ""


async def capture_douyin_index(browser, identity, page_url: str, block_media: bool):
    # 独立页面让一个词的迟到响应无法混入下一词。
    page = await browser.new_page(identity, block_media)
    responses = []

    def on_response(response):
        if response.request.resource_type in {"fetch", "xhr"} and is_index_url(response.url):
            responses.append(response)

    page.on("response", on_response)
    try:
        document = await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        # 给页面在 DOM 就绪后发起图表请求留出时间，沿用作品分析的采集窗口。
        if is_index_url(page.url) and not _is_login_url(page.url):
            await page.wait_for_timeout(1600)
        if _is_login_url(page.url):
            return [], INDEX_LOGIN_REQUIRED
        if not is_index_url(page.url):
            return [], "指数页跳出了 trendinsight.oceanengine.com"
        if document is not None and not document.ok:
            return [], _http_error(document.status) or f"指数页返回 HTTP {document.status}"
        return await _read_responses(tuple(responses))
    finally:
        page.remove_listener("response", on_response)
        await page.close()
