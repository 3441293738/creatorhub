"""用账号的创作者中心页面读取抖音指数各标签的文字。"""
from __future__ import annotations

from urllib.parse import quote, urlencode, urlsplit

from ..platforms.douyin.index import RANKING_HEADER, UNINDEXED
from ..risk import RiskCategory, classify_platform_error
from .douyin_auth import CREATOR_LOGIN_ERROR


_HOST = "creator.douyin.com"
_PATH = "/creator-micro/creator-count/arithmetic-index/analysis"
_NOTICE = r"巨量算数[^\n]*已升级为[^\n]*抖音指数"
_OVERVIEW = rf"{UNINDEXED}|本周期[：:]\s*\d{{4}}-\d{{2}}-\d{{2}}"
_RANKINGS = RANKING_HEADER + r"[ \t]*\r?\n(?=[^\n]*\S)[\s\S]+"
_RELEVANCE = RANKING_HEADER + r"[ \t]*\r?\n[^\n]+\n[ \t]*\d+(?:\.\d+)?[ \t]*\r?(?:\n|$)[\s\S]*"
_CROWD = (r"地域分布[\s\S]+分布占比\s+TGI指数\s+\d+\s+[^\n]+\s+[\d.]+%\s+[\d.]+"
          r"[\s\S]+性别分布[\s\S]+(?:男性|女性)\s+占比\s+[\d.]+%\s+TGI\s+[\d.]+")

_TEXT_READY = """({pattern, previous, host, path}) => {
    if (location.hostname !== host || location.pathname !== path) return true;
    const match = new RegExp(pattern, 'm');
    const current = match.exec(document.body?.innerText);
    return current && current[0] !== match.exec(previous)?.[0];
}"""


def _page_error(page, document=None) -> str | ConnectionError:
    url = urlsplit(page.url)
    if "/login" in url.path or "passport" in (url.hostname or "") + url.path:
        return CREATOR_LOGIN_ERROR
    if url.hostname != _HOST:
        return "指数页跳出了抖音创作者中心"
    if document and not document.ok:
        category, signal = classify_platform_error("", status_code=document.status)
        if category == RiskCategory.AUTH:
            return CREATOR_LOGIN_ERROR
        if category == RiskCategory.RISK:
            return f"risk:{signal}"
        if category == RiskCategory.NETWORK:
            return ConnectionError(f"抖音创作者中心请求失败 ({signal})")
        return f"指数页返回 HTTP {document.status}"
    if url.path != _PATH:
        return "未进入抖音指数分析页"
    return ""


async def _navigate(page, keyword: str, tab: str = ""):
    query = {"source": "creator", "keyword": keyword, "appName": "aweme"}
    if tab:
        query["tab"] = tab
    url = f"https://{_HOST}{_PATH}?{urlencode(query, quote_via=quote)}"
    document = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    return _page_error(page, document)


async def _wait_text(page, pattern: str, previous: str = ""):
    # 图谱和榜单异步刷新。切换排序时等榜单文字变化，避免读到上一榜。
    # 按时间轮询：账号窗口在后台时 requestAnimationFrame 会暂停，默认的 raf 轮询永远等不到。
    await page.wait_for_function(_TEXT_READY, arg={"pattern": pattern, "previous": previous,
                                                 "host": _HOST, "path": _PATH},
                                 polling=500, timeout=15000)
    return _page_error(page)


async def _read_text(page, sections: list[dict], tab: str, pattern: str):
    previous = sections[-1]["text"] if sections else ""
    if error := await _wait_text(page, pattern, previous):
        return error
    text = await page.locator("body").inner_text()
    sections.append({"tab": tab, "url": page.url, "text": text})
    return ""


async def _read_overview(page, keyword: str, sections: list[dict]):
    if error := await _navigate(page, keyword) or await _wait_text(page, f"{_NOTICE}|{_OVERVIEW}"):
        return error
    confirm = page.get_by_role("button", name="确认", exact=True)
    if await confirm.is_visible():
        await confirm.click(timeout=10000)
    return await _read_text(page, sections, "总览", _OVERVIEW)


async def _read_correlations(page, keyword: str, sections: list[dict]):
    if error := await _navigate(page, keyword, "correlation"):
        return error
    views = (
        ((), "关联分析", _RELEVANCE),
        (("按涨幅",), "关联分析/按涨幅", _RANKINGS),
        (("内容关联词", "按关联度"), "关联分析/内容关联词", _RELEVANCE),
        (("按涨幅",), "关联分析/内容关联词/按涨幅", _RANKINGS),
    )
    for labels, tab, pattern in views:
        for label in labels:
            await page.get_by_text(label, exact=True).first.click(timeout=10000)
        if error := await _read_text(page, sections, tab, pattern):
            return error
    return ""


async def capture_douyin_index(browser, identity, keyword: str, block_media: bool):
    page = await browser.new_page(identity, block_media)
    # 账号窗口常被缩小，窄屏时指数页换成另一套布局（没有周期、均值要点开才显示），固定桌面尺寸
    await page.set_viewport_size({"width": 1440, "height": 900})
    sections = []
    try:
        if error := await _read_overview(page, keyword, sections):
            return sections, error
        if UNINDEXED in sections[0]["text"]:
            return sections, ""
        if error := await _read_correlations(page, keyword, sections):
            return sections, error
        if error := await _navigate(page, keyword, "crowd"):
            return sections, error
        return sections, await _read_text(page, sections, "人群分析", _CROWD)
    finally:
        await page.close()
