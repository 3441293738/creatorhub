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
        def __init__(self, name, modal=None):
            self.name = name
            self.first = self
            self.modal = modal

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        def filter(self, **kwargs):
            return self

        def locator(self, selector):
            return self.modal

    ai_radio = Control("ai-radio")
    modal = Control("modal", modal=ai_radio)
    control = Control("declaration-control")
    confirm = Control("confirm")

    class Page:
        def locator(self, selector):
            if "controlWrapper-Kt_9Xm" in selector:
                return control
            if ".semi-modal-body" in selector:
                return modal
            if ".semi-modal footer button" in selector:
                return confirm
            raise AssertionError(selector)

    clicked = []

    async def click(locator, **kwargs):
        clicked.append(locator.name)

    monkeypatch.setattr(douyin_publish.DEFAULT_HUMAN_ENGINE, "click_locator", click)
    monkeypatch.setattr(douyin_publish, "human_wait", AsyncMock())

    error = asyncio.run(douyin_publish._apply_ai_declaration(Page()))

    assert clicked == ["declaration-control", "ai-radio", "confirm"], (error, clicked)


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
    assert "appmsg_list" in result_url
    assert page.insertions == [("title-prosemirror", "公开测试标题"), ("body-prosemirror", "公开测试正文")]
    assert page.presses == ["Meta+A", "Meta+A"]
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
