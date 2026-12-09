import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser.xhs_selectors import SELECTOR_GROUPS
from app.platforms.wechat_mp import publish as wechat_publish
from app.platforms.xhs import browser_writes as xhs_writes


class EmptyLocator:
    def __init__(self):
        self.first = self

    async def count(self):
        return 0

    def nth(self, index):
        return self


class GuidePage:
    def __init__(self):
        self.overlay_style = {}
        self.editor_style = {}
        self.keyboard = SimpleNamespace(press=AsyncMock())

    def locator(self, selector):
        return EmptyLocator()

    async def evaluate(self, script):
        assert '.ProseMirror' in script
        assert 'res.wx.qq.com/op_res/' in script
        assert 'hasConfirmation' in script
        self.overlay_style = {"pointerEvents": "none", "display": "none"}


def test_guide_only_hides_pure_overlay_without_touching_editor():
    page = GuidePage()

    asyncio.run(wechat_publish._dismiss_editor_guide(page))

    assert page.overlay_style == {"pointerEvents": "none", "display": "none"}
    assert page.editor_style == {}
    page.keyboard.press.assert_awaited_once_with("Escape")


def test_editor_click_interception_falls_back_to_dom_focus(monkeypatch):
    class Editor:
        def __init__(self):
            self.first = self
            self.focused = False

        async def count(self):
            return 1

        def nth(self, index):
            return self

        async def is_visible(self):
            return True

        async def evaluate(self, expression):
            if "focus()" in expression:
                self.focused = True
            return "div"

    editor = Editor()
    page = SimpleNamespace(
        keyboard=SimpleNamespace(press=AsyncMock(), insert_text=AsyncMock()),
        locator=lambda selector: editor,
        evaluate=AsyncMock(),
    )
    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", AsyncMock(side_effect=TimeoutError("overlay intercept")))

    ok = asyncio.run(wechat_publish._fill_editor(page, ('.ProseMirror[contenteditable="true"]',), "公开测试正文"))

    assert ok is True
    assert editor.focused is True
    page.keyboard.press.assert_awaited_with("Meta+A")
    page.keyboard.insert_text.assert_awaited_once_with("公开测试正文")


def test_xhs_submit_prioritizes_real_button_over_sidebar_note_link():
    candidates = SELECTOR_GROUPS["publish.submit"]
    names = [candidate.name for candidate in candidates]

    assert names == [
        "publish_web_component",
        "publish_page_red_button",
        "publish_page_button",
        "publish_submit_red_button",
        "publish_submit_button",
        "publish_button",
        "publish_note_text",
    ]
    assert candidates[-2].value == 'button:text-is("发布")'
    assert all(candidate.value != 'button:has-text("发布")' for candidate in candidates[:-2])


def test_xhs_response_markers_and_success_texts_cover_creator_receipts():
    assert "发布笔记成功" in xhs_writes._SUCCESS_TEXTS
    assert "笔记发布成功" in xhs_writes._SUCCESS_TEXTS
    evidence = {"responses": []}
    handler = xhs_writes._publish_response_handler(evidence, {"clicked": True})
    urls = (
        "https://creator.xiaohongshu.com/api/galaxy/creator/note/create",
        "https://creator.xiaohongshu.com/sns/v1/note",
        "https://creator.xiaohongshu.com/sns/v2/note",
    )
    for url in urls:
        response = SimpleNamespace(url=url, status=200, request=SimpleNamespace(method="POST"))
        handler(response)

    assert len(evidence["responses"]) == 3


def test_xhs_confirm_title_matches_normalized_prefix():
    class Match:
        def __init__(self, present):
            self.first = self
            self.present = present

        async def count(self):
            return int(self.present)

        async def is_visible(self):
            return self.present

    class Page:
        url = xhs_writes.PUBLISH_MANAGER_URL

        def __init__(self):
            self.calls = []

        def get_by_text(self, text, exact=False):
            self.calls.append((text, exact))
            return Match(not exact and text == "ABCDEFGHIJKL")

    page = Page()
    interaction = SimpleNamespace(pause=AsyncMock())

    confirmed = asyncio.run(xhs_writes._confirm_published_title(
        page, "ＡＢＣＤＥＦＧＨＩＪＫＬ标题截断…", interaction, attempts=1,
    ))

    assert confirmed is True
    assert page.calls[-1] == ("ABCDEFGHIJKL", False)


def test_xhs_prepare_button_closes_suggestions_and_scrolls_with_fallback():
    button = SimpleNamespace(evaluate=AsyncMock())
    page = SimpleNamespace(keyboard=SimpleNamespace(press=AsyncMock()))

    asyncio.run(xhs_writes._prepare_publish_button(page, button))

    page.keyboard.press.assert_awaited_once_with("Escape")
    button.evaluate.assert_awaited_once_with("el => el.scrollIntoView({block: 'center', inline: 'center'})")
