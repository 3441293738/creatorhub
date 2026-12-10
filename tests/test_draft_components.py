import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser.xhs_selectors import SELECTOR_GROUPS
from app.platforms.xhs import browser_writes as xhs_writes


def button(text, classes=""):
    return {
        "nodeName": "BUTTON",
        "attributes": ["class", classes] if classes else [],
        "children": [{"nodeName": "#text", "nodeValue": text}],
    }


def component(*buttons):
    return {"nodeName": "XHS-PUBLISH-BTN", "shadowRoots": [{"nodeName": "#document-fragment", "children": list(buttons)}]}


def test_shadow_draft_button_is_selected_without_fallback_to_publish():
    draft = button("暂存离开", "white")
    publish = button("发布", "bg-red")
    root = component(publish, draft)

    assert xhs_writes._find_publish_component_button(root, save_as_draft=True) is draft
    assert xhs_writes._find_publish_component_button(component(publish), save_as_draft=True) is None
    assert xhs_writes._find_publish_component_button(component(publish), save_as_draft=False) is publish
    assert SELECTOR_GROUPS["publish.draft"][0].name == "publish_draft_web_component"


def test_web_component_draft_enabled_state_and_click_passthrough(monkeypatch):
    class Host:
        def __init__(self):
            self.attributes = {"save-disabled": "false", "save-loading": "0"}
            self.requests = []

        async def get_attribute(self, name):
            self.requests.append(name)
            return self.attributes.get(name)

    host = Host()
    locator = xhs_writes._PublishWebComponentLocator(object(), host, save_as_draft=True)
    assert asyncio.run(locator.is_enabled()) is True

    host.attributes["save-loading"] = "true"
    assert asyncio.run(locator.is_enabled()) is False
    assert host.requests == ["save-disabled", "save-loading"] * 2

    click = AsyncMock()
    monkeypatch.setattr(xhs_writes, "_click_closed_shadow_publish_button", click)
    asyncio.run(locator.click())
    click.assert_awaited_once_with(locator._page, save_as_draft=True)


def test_draft_count_supports_zero_to_one_without_title_editor(monkeypatch):
    class Text:
        def __init__(self, value):
            self.first = self
            self.value = value

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        async def inner_text(self):
            return self.value

    page = SimpleNamespace(locator=lambda selector: Text("草稿箱(1)") if selector == ".header-draft" else Text(""))
    monkeypatch.setattr(xhs_writes, "find_visible", AsyncMock(return_value=(None, "")))

    assert asyncio.run(xhs_writes._read_draft_count(page)) == 1
    assert asyncio.run(xhs_writes._draft_saved_by_count(page, 0)) is True
    assert asyncio.run(xhs_writes._draft_saved_by_count(page, 2)) is False
