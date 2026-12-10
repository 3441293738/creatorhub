import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.platforms.wechat_mp import publish as wechat_publish


class Empty:
    def __init__(self):
        self.first = self

    async def count(self):
        return 0

    def nth(self, index):
        return self


class PublishButton:
    def __init__(self):
        self.first = self

    async def count(self):
        return 1

    def nth(self, index):
        return self

    async def is_visible(self):
        return True

    async def is_enabled(self):
        return True

    async def evaluate(self, script):
        return False


class Page:
    def __init__(self, responses):
        self.url = "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&token=123456"
        self.responses = list(responses)
        self.listeners = {}
        self.button = PublishButton()

    def locator(self, selector):
        if selector in {'button:has-text("发表")', '[role="button"]:has-text("发表")'}:
            return self.button
        return Empty()

    def get_by_text(self, text, exact=False):
        return Empty()

    def on(self, event, callback):
        self.listeners[event] = callback

    def remove_listener(self, event, callback):
        if self.listeners.get(event) is callback:
            self.listeners.pop(event)


def response(url):
    return SimpleNamespace(
        url=url, status=200, request=SimpleNamespace(method="POST"),
        json=AsyncMock(return_value={"base_resp": {"ret": 0}}),
    )


def test_masssend_ignores_precheck_and_accepts_real_submit(monkeypatch):
    page = Page([
        response("https://mp.weixin.qq.com/cgi-bin/masssend?action=check"),
        response("https://mp.weixin.qq.com/cgi-bin/masssend?t=ajax-response"),
    ])

    async def click(locator, **kwargs):
        for item in page.responses:
            await page.listeners["response"](item)

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, url, error = asyncio.run(wechat_publish._publish_wechat_mp_now(page, "123456"))

    assert ok is True
    assert error == ""
    assert "appmsgpublish?sub=list" in url
    assert page.listeners == {}


def test_masssend_precheck_alone_does_not_confirm_publish(monkeypatch):
    page = Page([response("https://mp.weixin.qq.com/cgi-bin/masssend?action=check")])

    async def click(locator, **kwargs):
        await page.listeners["response"](page.responses[0])

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, url, error = asyncio.run(wechat_publish._publish_wechat_mp_now(page, "123456"))

    assert ok is False
    assert url == ""
    assert "未捕获发表成功回执" in error
    assert page.listeners == {}
