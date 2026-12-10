import asyncio
import random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import runtime as app_runtime
from app.browser.xhs_interaction import XhsInteractionPolicy
from app.db import get_session, init_db
from app.main import app
from app.models import DouyinAccount, PublishTask
from app.platforms.douyin import publish as douyin_publish
from app.platforms.wechat_mp import publish as wechat_publish
from app.platforms.wechat_mp.login import wechat_mp_compose_url, wechat_mp_draft_url


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def test_ai_generated_flag_persists_through_publish_api(client, monkeypatch, tmp_path):
    init_db(str(tmp_path / "publish.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    with get_session() as session:
        account = DouyinAccount(platform="douyin", nickname="公开测试账号", storage_state='{"cookies":[]}')
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")

    response = client.post("/api/publish", json={
        "account_id": account_id, "media_type": "images", "media_paths": [str(image)],
        "title": "公开测试标题", "desc": "公开测试正文", "ai_generated": True,
    })

    assert response.status_code == 200
    assert response.json()["ai_generated"] is True
    with get_session() as session:
        task = session.get(PublishTask, response.json()["id"])
        assert task.ai_generated is True


def test_douyin_public_and_save_permissions_use_actual_radio_labels(monkeypatch):
    class Radio:
        def __init__(self, text):
            self.text = text

        async def inner_text(self):
            return self.text

        async def scroll_into_view_if_needed(self, **kwargs):
            return None

    class Radios:
        def __init__(self, items):
            self.items = items

        @property
        def first(self):
            return self.items[0]

        async def count(self):
            return len(self.items)

        def nth(self, index):
            return self.items[index]

    class Page:
        def __init__(self):
            self.items = [Radio("公开"), Radio("允许")]
            self.selectors = []

        def get_by_role(self, *args, **kwargs):
            return Radios([])

        def locator(self, selector):
            self.selectors.append(selector)
            return Radios(self.items)

    clicked = []

    async def click(locator, **kwargs):
        clicked.append(locator.text)

    monkeypatch.setattr(douyin_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    page = Page()

    error = asyncio.run(douyin_publish._apply_publish_settings(page, "public", True))

    assert error == ""
    assert clicked == ["公开", "允许"]
    assert any("label.radio-d4zkru" in selector for selector in page.selectors)
    assert any('div[class*="container-"] label[class*="radio"]' in selector for selector in page.selectors)


def test_douyin_ai_declaration_uses_modal_and_confirm(monkeypatch):
    class Control:
        def __init__(self, name, page=None):
            self.name = name
            self.page = page
            self.first = self

        async def count(self):
            return 1

        async def is_visible(self):
            return self.page.modal_open if self.name == "modal" else True

        async def scroll_into_view_if_needed(self, **kwargs):
            return None

        def locator(self, selector):
            if "内容由AI生成" in selector:
                return self.page.radio
            if 'button:has-text("确定")' in selector:
                return self.page.confirm
            raise AssertionError(selector)

        async def get_attribute(self, name):
            if name == "disabled":
                return self.page.confirm_disabled
            if name == "class":
                return self.page.confirm_classes
            return None

    class Page:
        def __init__(self):
            self.modal_open = False
            self.confirm_disabled = "disabled"
            self.confirm_classes = "semi-button-disabled"
            self.inner = Control("inner", self)
            self.wrapper = Control("wrapper", self)
            self.radio = Control("ai-radio", self)
            self.modal = Control("modal", self)
            self.confirm = Control("confirm", self)

        def locator(self, selector):
            if "selectBox-buZRzi" in selector:
                return self.inner
            if "controlWrapper-Kt_9Xm" in selector:
                return self.wrapper
            if ".semi-modal" in selector or '[role="dialog"]' in selector:
                return self.modal
            if 'button:has-text("确定")' in selector:
                return self.confirm
            raise AssertionError(selector)

    page = Page()
    clicked = []

    async def click(locator, **kwargs):
        clicked.append(locator.name)
        if locator.name == "wrapper":
            page.modal_open = True
        elif locator.name == "ai-radio":
            page.confirm_disabled = None
            page.confirm_classes = ""
        elif locator.name == "confirm":
            page.modal_open = False

    monkeypatch.setattr(douyin_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(douyin_publish, "human_wait", AsyncMock())

    error = asyncio.run(douyin_publish._apply_ai_declaration(page))

    assert error == ""
    assert clicked == ["inner", "wrapper", "ai-radio", "confirm"]


def test_douyin_dismisses_topic_suggestions_with_escape_and_neutral_heading(monkeypatch):
    page = SimpleNamespace(keyboard=SimpleNamespace(press=AsyncMock()))
    click_first = AsyncMock()
    monkeypatch.setattr(douyin_publish, "_click_first", click_first)

    asyncio.run(douyin_publish._dismiss_topic_suggestions(page))

    page.keyboard.press.assert_awaited_once_with("Escape")
    assert click_first.await_args.args[1] == ["text=基础信息", "text=发布设置"]


def test_douyin_topics_accept_commas_and_whitespace():
    assert douyin_publish._split_topics("#mac ios macos,  AI，工具") == ["mac", "ios", "macos", "AI", "工具"]


def test_xhs_verification_normalizes_prosemirror_whitespace_without_losing_content():
    policy = XhsInteractionPolicy(rng=random.Random(0), sleep=AsyncMock())
    locator = SimpleNamespace(
        input_value=AsyncMock(side_effect=RuntimeError("contenteditable")),
        evaluate=AsyncMock(return_value="第一段\r\n\r\n第二段  \n第三段　结束\n\n"),
    )
    expected = "第一段\n第二段 \n第三段\u00a0结束"

    asyncio.run(policy._verify_text(locator, expected))

    with pytest.raises(RuntimeError, match="文本输入结果与预期不一致"):
        asyncio.run(policy._verify_text(locator, "另一段正文"))


class MpElement:
    def __init__(self, name, *, tag="div", visible=True):
        self.name = name
        self.tag = tag
        self.visible = visible
        self.first = self

    async def count(self):
        return 1

    def nth(self, index):
        return self

    async def is_visible(self):
        return self.visible

    async def is_enabled(self):
        return True

    async def evaluate(self, expression):
        return self.tag

    async def inner_text(self):
        return getattr(self, "text", "")

    async def set_input_files(self, paths):
        return None


class MpCollection:
    def __init__(self, items):
        self.items = items
        self.first = items[0] if items else MpElement("missing", visible=False)

    async def count(self):
        return len(self.items)

    def nth(self, index):
        return self.items[index]


class MpPage:
    def __init__(self):
        self.url = "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit&action=edit&token=123456&lang=zh_CN&type=10"
        self.title = MpElement("title-prosemirror")
        self.body = MpElement("body-prosemirror")
        self.guide = MpElement("guide")
        self.file = MpElement("file", tag="input")
        self.save = MpElement("save")
        self.presses = []
        self.insertions = []
        self.active = None
        self.keyboard = self

    def locator(self, selector):
        if selector == 'button:has-text("我知道了")':
            return MpCollection([self.guide])
        if selector in {'textarea#title[name="title"]', ".js_title"}:
            return MpCollection([MpElement("hidden-title", tag="textarea", visible=False)])
        if selector.startswith('input[type="file"]'):
            return MpCollection([self.file])
        if selector == 'button:has-text("保存为草稿")':
            return MpCollection([self.save])
        if selector.startswith('.ProseMirror[contenteditable="true"]:not('):
            return MpCollection([self.title, self.body])
        if selector == '.ProseMirror[contenteditable="true"]':
            return MpCollection([self.title, self.body])
        if selector.startswith('.ProseMirror[contenteditable="true"]'):
            return MpCollection([])
        return MpCollection([])

    def get_by_text(self, text, exact=False):
        return MpElement("saved")

    async def press(self, key):
        self.presses.append(key)

    async def insert_text(self, value):
        self.insertions.append((self.active, value))

    async def close(self):
        return None


class MpContext:
    def __init__(self):
        self.page = MpPage()

    async def new_page(self):
        return self.page

    async def cookies(self):
        return [{"name": "slave_sid", "value": "synthetic"}]


class MpManager:
    def __init__(self):
        self.context = MpContext()

    async def open_headed(self, identity):
        return self.context


def test_wechat_composer_uses_visible_title_body_and_meta_select_all(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = MpManager()
    page = manager.context.page

    async def click(locator, **kwargs):
        page.active = locator.name

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())
    monkeypatch.setattr(wechat_publish.sys, "platform", "darwin")

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is True, (error, page.insertions, page.presses)
    assert error == ""
    assert "action=list_card" in result_url
    assert page.insertions == [("title-prosemirror", "公开测试标题"), ("body-prosemirror", "公开测试正文")]
    assert page.presses.count("Meta+A") == 2
    assert page.presses.count("Escape") >= 1
    assert page.active == "save"


def test_wechat_editor_uses_control_select_all_outside_macos(monkeypatch):
    page = MpPage()

    async def click(locator, **kwargs):
        page.active = locator.name

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish.sys, "platform", "linux")

    assert asyncio.run(wechat_publish._fill_editor(page, ('.ProseMirror[contenteditable="true"]',), "公开测试正文"))

    assert page.presses == ["Control+A"]
    assert page.insertions == [("title-prosemirror", "公开测试正文")]


class TipTapLocator:
    def __init__(self, page):
        self.page = page
        self.current = ""
        self.fills = []
        self.character_inputs = []

    async def evaluate(self, expression):
        return True

    async def wait_for(self, **kwargs):
        return None

    async def scroll_into_view_if_needed(self, **kwargs):
        return None

    async def is_enabled(self):
        return True

    async def click(self, **kwargs):
        return None

    async def hover(self, **kwargs):
        return None

    async def input_value(self):
        return self.current

    async def press(self, key):
        if key == "Backspace":
            self.current = ""

    async def press_sequentially(self, character, **kwargs):
        self.character_inputs.append(character)

    async def fill(self, value):
        self.fills.append(value)
        self.current = value


class TipTapKeyboard:
    def __init__(self, locator, *, drop_characters=False):
        self.locator = locator
        self.drop_characters = drop_characters
        self.insertions = []
        self.presses = []

    async def insert_text(self, text):
        self.insertions.append(text)
        if self.drop_characters:
            self.locator.current = "Aget"
        else:
            self.locator.current += text

    async def press(self, key):
        self.presses.append(key)
        if key == "Enter":
            self.locator.current += "\n"


def tiptap_fixture(content, *, drop_characters=False):
    page = SimpleNamespace()
    locator = TipTapLocator(page)
    page.keyboard = TipTapKeyboard(locator, drop_characters=drop_characters)
    policy = XhsInteractionPolicy(rng=random.Random(0), sleep=AsyncMock())
    return policy, locator, page


def test_xhs_contenteditable_chunks_respect_words_and_hashtags():
    content = "Agent tools\n#BuildInPublic"
    policy, locator, page = tiptap_fixture(content)

    asyncio.run(policy.insert_long(locator, content, page=page))

    assert page.keyboard.insertions == ["Agent tools", "#BuildInPublic"]
    assert page.keyboard.presses == ["Enter", "Escape"]
    assert locator.character_inputs == []
    assert locator.fills == []


def test_xhs_contenteditable_verification_failure_rewrites_atomically():
    content = "Agent tools\n#BuildInPublic"
    policy, locator, page = tiptap_fixture(content, drop_characters=True)

    asyncio.run(policy.insert_long(locator, content, page=page))

    assert locator.current == content
    assert locator.fills == [content]


class ReceiptPage(MpPage):
    def __init__(self, error_text=""):
        super().__init__()
        self.error_text = error_text
        self.autosave_node = MpElement("autosave")
        self.autosave_node.text = "自动保存"
        self.error_node = MpElement("error", visible=bool(error_text))
        self.error_node.text = error_text

    def locator(self, selector):
        if "js_autosave" in selector:
            return MpCollection([self.autosave_node])
        if selector in {".weui-desktop-tips", ".page_msg"}:
            return MpCollection([self.error_node] if self.error_text else [])
        return super().locator(selector)

    def get_by_text(self, text, exact=False):
        return MpCollection([])


def receipt_manager(error_text=""):
    manager = MpManager()
    manager.context.page = ReceiptPage(error_text)
    return manager


def test_wechat_autosave_change_is_a_valid_draft_receipt(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = receipt_manager()
    page = manager.context.page

    async def click(locator, **kwargs):
        page.active = locator.name
        if locator.name == "save":
            page.autosave_node.text = "已保存"

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is True
    assert error == ""
    assert "action=list_card" in result_url


def test_wechat_missing_cover_error_is_returned_promptly(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = receipt_manager("请上传封面后再保存草稿")
    page = manager.context.page

    async def click(locator, **kwargs):
        page.active = locator.name

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is False
    assert result_url == ""
    assert error.startswith("write_uncertain:")
    assert "请上传封面后再保存草稿" in error


def test_wechat_create_type_8_editor_and_draft_urls():
    editor_url = wechat_mp_compose_url("123456")
    draft_url = wechat_mp_draft_url("123456")

    assert "appmsg_edit_v2" in editor_url
    assert "createType=8" in editor_url
    assert "type=77" in editor_url
    assert "token=123456" in editor_url
    assert "begin=0&count=10&type=77&action=list_card" in draft_url
    assert "token=123456" in draft_url


def test_wechat_operate_appmsg_response_confirms_draft(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = receipt_manager()
    page = manager.context.page
    listeners = {}

    def on(event, callback):
        listeners[event] = callback

    def remove_listener(event, callback):
        listeners.pop(event, None)

    page.on = on
    page.remove_listener = remove_listener
    response = SimpleNamespace(
        url="https://mp.weixin.qq.com/cgi-bin/operate_appmsg",
        status=200,
        request=SimpleNamespace(method="POST"),
        json=AsyncMock(return_value={"base_resp": {"ret": 0}, "appMsgId": "public-draft-id"}),
    )

    async def click(locator, **kwargs):
        page.active = locator.name
        if locator.name == "save":
            await listeners["response"](response)

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is True
    assert error == ""
    assert "action=list_card" in result_url
    assert listeners == {}


def test_wechat_visible_save_success_receipt(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = receipt_manager()
    page = manager.context.page
    success = MpElement("save-success")
    success.text = "已保存"
    original_locator = page.locator

    def locator(selector):
        if selector == "#js_save_success":
            return MpCollection([success])
        return original_locator(selector)

    page.locator = locator

    async def click(locator, **kwargs):
        page.active = locator.name

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is True
    assert error == ""
    assert "action=list_card" in result_url


def test_wechat_autosave_text_is_not_an_error():
    page = ReceiptPage("自动保存")

    assert asyncio.run(wechat_publish._draft_error_text(page)) == ""

    page.error_node.text = "请上传封面后再保存草稿"
    assert "请上传封面" in asyncio.run(wechat_publish._draft_error_text(page))


class MassPage(MpPage):
    def __init__(self, scan_required=False):
        super().__init__()
        self.scan_required = scan_required
        self.publish_node = MpElement("mass-publish")
        self.confirm_node = MpElement("mass-confirm")
        self.confirm_node.text = "继续发表"
        self.confirm_dialog = MpElement("confirm-dialog", visible=False)
        self.confirm_dialog.text = "确认发表这条贴图？"
        self.scan_node = MpElement("scan-dialog", visible=False)
        self.scan_node.text = "扫码验证"
        self.listeners = {}
        self.mass_clicks = []
        self.mass_response = SimpleNamespace(
            url="https://mp.weixin.qq.com/cgi-bin/masssend",
            status=200,
            request=SimpleNamespace(method="POST"),
            json=AsyncMock(return_value={"base_resp": {"ret": 0}}),
        )

    def locator(self, selector):
        if selector in {'button:has-text("发表")', '[role="button"]:has-text("发表")'}:
            visible = not self.confirm_dialog.visible and not self.scan_node.visible
            return MpCollection([self.publish_node] if visible else [])
        if selector in {'h3:has-text("扫码验证")', '.weui-desktop-dialog:has-text("扫码验证")'}:
            return MpCollection([self.scan_node] if self.scan_node.visible else [])
        if selector in {'.weui-desktop-dialog', '[role="dialog"]'}:
            return MpCollection([self.confirm_dialog] if self.confirm_dialog.visible else [])
        if selector == '.weui-desktop-dialog button, [role="dialog"] button':
            return MpCollection([self.confirm_node] if self.confirm_dialog.visible else [])
        return super().locator(selector)

    def get_by_text(self, text, exact=False):
        return MpCollection([])

    def on(self, event, callback):
        self.listeners[event] = callback

    def remove_listener(self, event, callback):
        if self.listeners.get(event) is callback:
            self.listeners.pop(event, None)


def mass_manager(scan_required=False):
    manager = MpManager()
    manager.context.page = MassPage(scan_required)
    return manager


def test_wechat_publish_action_confirms_dialog_and_accepts_masssend_receipt(tmp_path, monkeypatch):
    image = tmp_path / "mass.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = mass_manager()
    page = manager.context.page
    submitted = []

    async def click(locator, **kwargs):
        page.active = locator.name
        if locator.name == "mass-publish":
            page.mass_clicks.append(locator.name)
            page.confirm_dialog.visible = True
        elif locator.name == "mass-confirm":
            page.mass_clicks.append(locator.name)
            page.confirm_dialog.visible = False
            await page.listeners["response"](page.mass_response)

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
        save_as_draft=False, on_submit=lambda: submitted.append(True),
    ))

    assert ok is True
    assert error == ""
    assert "appmsgpublish?sub=list" in result_url
    assert page.mass_clicks == ["mass-publish", "mass-confirm"]
    assert submitted == [True]
    assert page.listeners == {}


def test_wechat_publish_action_stops_at_scan_verification(tmp_path, monkeypatch):
    image = tmp_path / "mass-scan.png"
    image.write_bytes(b"png-for-isolated-test")
    manager = mass_manager(scan_required=True)
    page = manager.context.page

    async def click(locator, **kwargs):
        page.active = locator.name
        if locator.name == "mass-publish":
            page.mass_clicks.append(locator.name)
            page.scan_node.visible = True

    monkeypatch.setattr(wechat_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(wechat_publish, "human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(wechat_publish.publish_wechat_mp(
        manager, object(), "", "images", "公开测试标题", "公开测试正文", [image],
        save_as_draft=False,
    ))

    assert ok is False
    assert result_url == ""
    assert error.startswith("write_uncertain:")
    assert "扫码验证" in error
    assert "风险操作保护" in error
    assert page.mass_clicks == ["mass-publish"]
    assert page.listeners == {}
