import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.api.publishing import _publish_title_cap
from app.platforms.wechat_mp import MAX_WECHAT_MP_TITLE_LEN
from app.platforms.wechat_mp import publish as wechat_publish


class EmptyCollection:
    def __init__(self):
        self.first = self

    async def count(self):
        return 0

    def nth(self, index):
        return self


class Collection:
    def __init__(self, items):
        self.items = items
        self.first = items[0] if items else EmptyCollection()

    async def count(self):
        return len(self.items)

    def nth(self, index):
        return self.items[index]


def test_create_type_8_title_cap_is_20():
    assert MAX_WECHAT_MP_TITLE_LEN == 20
    assert _publish_title_cap("wechat_mp") == 20


def test_webuploader_file_chooser_uploads_real_images_and_waits_for_thumbnails(tmp_path, monkeypatch):
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    class UploadNode:
        def __init__(self, name):
            self.name = name
            self.first = self
            self.hovered = False
            self.files = None

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        async def hover(self):
            self.hovered = True

        async def set_input_files(self, files):
            self.files = files

    class ChooserContext:
        def __init__(self, page):
            self.page = page

        async def __aenter__(self):
            async def value():
                return self.page.chooser

            return SimpleNamespace(value=value())

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    class Page:
        def __init__(self):
            self.trigger = UploadNode("webuploader-trigger")
            self.add = UploadNode("image-selector-add")
            self.hidden_input = UploadNode("hidden-template-input")
            self.chooser = SimpleNamespace(set_files=AsyncMock())
            self.thumbnails = [
                SimpleNamespace(evaluate=AsyncMock(return_value='url("https://mmbiz.qpic.cn/first")')),
                SimpleNamespace(evaluate=AsyncMock(return_value='url("https://mmbiz.qpic.cn/second")')),
            ]
            self.chooser_timeouts = []

        def locator(self, selector):
            if selector == '.js_upload_btn_container .webuploader-pick':
                return Collection([self.trigger])
            if selector == '.image-selector__add':
                return Collection([self.add])
            if selector == '.image-selector__bottom-list-item':
                return Collection(self.thumbnails)
            if selector.startswith('input[type="file"]'):
                return Collection([self.hidden_input])
            return EmptyCollection()

        def expect_file_chooser(self, timeout):
            self.chooser_timeouts.append(timeout)
            return ChooserContext(self)

    page = Page()
    clicks = []

    async def click(locator, **kwargs):
        clicks.append(locator.name)

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)

    uploaded = asyncio.run(wechat_publish._upload_wechat_mp_images(page, [first, second]))
    ready = asyncio.run(wechat_publish._wait_wechat_mp_thumbnails(page, 2))

    assert uploaded is True
    assert ready is True
    assert page.chooser_timeouts == [4500]
    assert clicks == ["webuploader-trigger"]
    assert page.add.hovered is True
    assert page.hidden_input.files is None
    page.chooser.set_files.assert_awaited_once_with([str(first), str(second)])


def test_thumbnail_wait_leaves_legacy_editor_within_three_polls(monkeypatch):
    class Page:
        url = "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit&type=10&token=123456"

        def locator(self, selector):
            if selector == '.ProseMirror[contenteditable="true"]':
                return Collection([SimpleNamespace(is_visible=AsyncMock(return_value=True))])
            return EmptyCollection()

    wait = AsyncMock()
    monkeypatch.setattr(wechat_publish, "human_wait", wait)

    ready = asyncio.run(wechat_publish._wait_wechat_mp_thumbnails(Page(), 1))

    assert ready is False
    assert wait.await_count <= 3


def test_body_fallback_uses_visible_prosemirror_without_contenteditable(monkeypatch):
    class Editor:
        def __init__(self, name, placeholder=""):
            self.name = name
            self.placeholder = placeholder
            self.focused = False

        async def is_visible(self):
            return True

        async def get_attribute(self, name):
            if name == "placeholder":
                return self.placeholder
            return ""

        async def evaluate(self, expression):
            if "focus()" in expression:
                self.focused = True
            return "div"

    title = Editor("title", "请输入标题")
    body = Editor("body")

    class Page:
        def __init__(self):
            self.keyboard = SimpleNamespace(press=AsyncMock(), insert_text=AsyncMock())
            self.active = None

        def locator(self, selector):
            if selector == '.ProseMirror':
                return Collection([title, body])
            return EmptyCollection()

    page = Page()

    async def click(locator, **kwargs):
        page.active = locator.name

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish.sys, "platform", "darwin")

    ok = asyncio.run(wechat_publish._fill_wechat_mp_body_fallback(page, "贴图描述正文"))

    assert ok is True
    assert page.active == "body"
    page.keyboard.press.assert_awaited_once_with("Meta+A")
    page.keyboard.insert_text.assert_awaited_once_with("贴图描述正文")
