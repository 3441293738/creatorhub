import asyncio
import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.browser import login_platforms


class FakePage:
    def __init__(self, user_after_reload):
        self.url = "https://www.tiktok.com/"
        self.user_after_reload = user_after_reload
        self.context = None
        self.reload_count = 0
        self.reload_options = []

    def is_closed(self):
        return False

    async def evaluate(self, expression):
        return self.context

    async def reload(self, **kwargs):
        self.reload_count += 1
        self.reload_options.append(kwargs)
        if self.user_after_reload:
            self.context = {"user": {"uniqueId": "public_fixture", "nickname": "Public Fixture"}}


class FakeContext:
    def __init__(self, page):
        self.page = page

    async def new_page(self):
        return self.page

    async def cookies(self):
        return [{"name": "sessionid", "domain": ".tiktok.com", "value": " synthetic-session "}]


class FakeManager:
    def __init__(self, context):
        self.context = context

    async def open_headed(self, identity):
        return self.context


def mock_login(monkeypatch, user_after_reload):
    page = FakePage(user_after_reload)
    manager = FakeManager(FakeContext(page))
    monkeypatch.setattr(login_platforms, "_focus", AsyncMock())
    monkeypatch.setattr(login_platforms, "_goto_login_page", AsyncMock(return_value="ok"))
    monkeypatch.setattr(login_platforms, "_open_first_environment_check", AsyncMock())
    monkeypatch.setattr(login_platforms, "human_click_first", AsyncMock())
    monkeypatch.setattr(login_platforms, "human_wait", AsyncMock())
    monkeypatch.setattr(login_platforms, "_close_login_context", AsyncMock())
    monkeypatch.setattr(login_platforms, "capture_context_storage_state", AsyncMock(return_value={"cookies": []}))
    clock = [0.0]

    async def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(login_platforms, "asyncio", SimpleNamespace(
        sleep=sleep,
        get_running_loop=lambda: SimpleNamespace(time=lambda: clock[0]),
    ))
    return manager, page


def test_tiktok_login_defaults_to_900_seconds_and_cookie_shape():
    assert inspect.signature(login_platforms.interactive_tiktok_login).parameters["timeout_seconds"].default == 900
    assert login_platforms._has_tiktok_strong_login_cookie([
        {"name": "sessionid_ss", "domain": ".tiktok.com", "value": " synthetic "},
    ])
    assert not login_platforms._has_tiktok_strong_login_cookie([
        {"name": "sessionid", "domain": ".example.com", "value": "synthetic"},
        {"name": "sid_tt", "domain": ".tiktok.com", "value": "   "},
    ])


def test_tiktok_spa_cookie_triggers_reload_then_hydrates_user(monkeypatch):
    manager, page = mock_login(monkeypatch, user_after_reload=True)
    identity = SimpleNamespace(observed_login_profile={})

    logged, state_json, nickname = asyncio.run(login_platforms.interactive_tiktok_login(manager, identity))

    assert logged is True
    assert page.reload_count == 1
    assert page.reload_options == [{"wait_until": "domcontentloaded"}]
    assert nickname == "Public Fixture"
    assert identity.observed_login_profile["user"]["uniqueId"] == "public_fixture"
    assert json.loads(state_json) == {"cookies": []}


def test_tiktok_spa_persistent_cookie_allows_login_after_two_reloads(monkeypatch):
    manager, page = mock_login(monkeypatch, user_after_reload=False)
    identity = SimpleNamespace(observed_login_profile={})

    logged, state_json, nickname = asyncio.run(login_platforms.interactive_tiktok_login(manager, identity))

    assert logged is True
    assert page.reload_count == 2
    assert nickname == ""
    assert json.loads(state_json) == {"cookies": []}
