import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import runtime as app_runtime
from app.api.matrix import ALL_PLATFORMS
from app.db import get_session, init_db
from app.main import app
from app.models import DouyinAccount
from app.platforms.wechat_mp import (
    MP_HOME_URL,
    MAX_WECHAT_MP_TITLE_LEN,
    fetch_wechat_mp_profile,
    interactive_wechat_mp_login,
    parse_wechat_mp_profile,
    publish_wechat_mp,
    validate_wechat_mp_publish,
    wechat_mp_compose_url,
    wechat_mp_draft_url,
    wechat_mp_session_ready,
    wechat_mp_setting_url,
)
from app.profiles import DOMESTIC_PLATFORMS
from app.services import login_flows
from app.transport_matrix import TRANSPORT_SPECS


PROFILE_HTML = """
<div class="account_nickname">公开测试公众号</div>
<img class="head_img" src="https://img.example/mp-avatar.png">
<p>微信号：mp_public</p><p>AppID：wx1234567890abcdef</p><p>粉丝数：1.2万</p>
"""


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "wechat.db"
    init_db(str(path))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setattr(app_runtime, "login_tasks", {})
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    return path


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def test_platform_registration_and_transport_contract():
    assert "wechat_mp" in ALL_PLATFORMS
    assert len(ALL_PLATFORMS) == 12
    assert "wechat_mp" in DOMESTIC_PLATFORMS
    specs = [item for item in TRANSPORT_SPECS if item["platform"] == "wechat_mp"]
    assert specs
    assert all(item["fixed"] == "browser" and not item["api"] for item in specs)
    guide = json.loads((Path(__file__).resolve().parents[1] / "guide/platforms.json").read_text())
    assert guide["wechat_mp"]["name"] == "微信公众号"
    assert any(getattr(route, "path", "") == "/api/contents/{cid}/repost-wechat_mp" for route in app.routes)


def test_json_profile_parser_decodes_common_fields():
    html = r'''{"nick_name":"JSON 公开账号","alias":"gh_public","appid":"wx123abc","round_head_img":"https:\/\/img.example\/mp-json.png"}'''

    profile = parse_wechat_mp_profile(html)

    assert profile["nickname"] == "JSON 公开账号"
    assert profile["douyin_id"] == "gh_public"
    assert profile["uid"] == "wx123abc"
    assert profile["avatar"] == "https://img.example/mp-json.png"


def test_session_ready_requires_backend_url_token_and_cookie():
    url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=123456"
    cookies = [{"name": "slave_sid", "value": "synthetic-session"}]
    assert wechat_mp_session_ready(url, cookies)
    assert not wechat_mp_session_ready("https://mp.weixin.qq.com/", cookies)
    assert not wechat_mp_session_ready(url.replace("&token=123456", "&token="), cookies)
    assert not wechat_mp_session_ready(url, [])


def test_setting_page_profile_parser():
    profile = parse_wechat_mp_profile(PROFILE_HTML, "https://mp.weixin.qq.com/cgi-bin/settingpage")

    assert profile["nickname"] == "公开测试公众号"
    assert profile["douyin_id"] == "mp_public"
    assert profile["uid"] == "wx1234567890abcdef"
    assert profile["avatar"] == "https://img.example/mp-avatar.png"
    assert profile["follower_count"] == 12000


def test_profile_fetch_reads_settings_when_homepage_is_sparse():
    home_url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=123456"

    class Page:
        def __init__(self):
            self.url = home_url
            self.current_html = "<html>公众号首页</html>"
            self.visited = []

        async def goto(self, url, **kwargs):
            self.url = home_url if url == "https://mp.weixin.qq.com/" else url
            self.visited.append(self.url)
            self.current_html = PROFILE_HTML if "settingpage" in self.url else "<html>公众号首页</html>"

        async def wait_for_timeout(self, milliseconds):
            return None

        async def content(self):
            return self.current_html

        async def close(self):
            return None

    class Context:
        async def new_page(self):
            return page

        async def cookies(self):
            return [{"name": "slave_user", "value": "synthetic-user"}]

    class Manager:
        async def open_headed(self, identity):
            return Context()

    page = Page()
    profile, error = asyncio.run(fetch_wechat_mp_profile(Manager(), object()))

    assert error == ""
    assert profile["nickname"] == "公开测试公众号"
    assert profile["uid"] == "wx1234567890abcdef"
    assert page.visited == [home_url, wechat_mp_setting_url("123456")]


def test_interactive_login_defaults_to_900_seconds(monkeypatch):
    state_json = '{"cookies": [{"name": "slave_sid", "value": "synthetic"}]}'

    class Page:
        url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456"

        def is_closed(self):
            return False

        async def goto(self, url, **kwargs):
            self.url = url

        async def content(self):
            return PROFILE_HTML

    class Context:
        async def new_page(self):
            return Page()

        async def cookies(self):
            return [{"name": "slave_sid", "value": "synthetic"}]

        async def close(self):
            return None

    class Manager:
        close_context = AsyncMock()

        async def open_headed(self, identity):
            return Context()

    monkeypatch.setattr("app.platforms.wechat_mp.login._focus", AsyncMock())
    monkeypatch.setattr("app.platforms.wechat_mp.login._goto_login_page", AsyncMock(return_value="ok"))
    monkeypatch.setattr("app.platforms.wechat_mp.login._open_first_environment_check", AsyncMock())
    monkeypatch.setattr("app.platforms.wechat_mp.login.capture_context_storage_state", AsyncMock(return_value=json.loads(state_json)))
    identity = SimpleNamespace(observed_login_profile={}, key="test-profile")

    logged, saved_state, nickname = asyncio.run(interactive_wechat_mp_login(Manager(), identity))

    assert logged is True
    assert saved_state == state_json
    assert nickname == "公开测试公众号"
    assert identity.observed_login_profile["douyin_id"] == "mp_public"
    Manager.close_context.assert_awaited_once_with("test-profile")


def test_login_start_is_registered_without_launching_browser(isolated_db, client, monkeypatch):
    run_login = AsyncMock()
    monkeypatch.setattr(app_runtime, "browser", object())
    monkeypatch.setattr(login_flows, "_validate_login_browser_backend", lambda *args, **kwargs: ("local", ""))
    monkeypatch.setattr(login_flows, "_validate_prelogin_fingerprint", lambda *args: {})
    monkeypatch.setattr(login_flows, "_run_login", run_login)
    monkeypatch.setattr("app.services.login_sessions._reuse_or_reject_interactive_login", AsyncMock(return_value=None))

    response = client.post("/api/login/wechat_mp/start?proxy=&browser_backend=local")
    asyncio.run(asyncio.sleep(0))

    assert response.status_code == 200
    assert response.json()["status"] == "opening"
    run_login.assert_awaited_once()
    assert run_login.await_args.kwargs["platform"] == "wechat_mp"
    assert run_login.await_args.kwargs["creator"] is False


def test_login_flow_persists_public_profile_and_both_states(isolated_db, monkeypatch, tmp_path):
    saved_state = '{"cookies": [{"name": "slave_sid", "value": "synthetic"}], "origins": []}'

    class Browser:
        backend_status = None

        def effective_browser_backend(self, identity):
            return "local"

        def environment_snapshot(self, identity, headless=False):
            return {"backend": "local"}

        rebind_context = AsyncMock()
        close_context = AsyncMock()

    async def fake_login(browser, identity, **kwargs):
        assert kwargs["timeout_seconds"] == 900
        identity.observed_login_profile = {
            "nickname": "公开测试公众号", "douyin_id": "mp_public",
            "uid": "wx1234567890abcdef", "avatar": "https://img.example/mp-avatar.png",
            "follower_count": 12000,
        }
        return True, saved_state, "公开测试公众号"

    monkeypatch.setattr(app_runtime, "browser", Browser())
    monkeypatch.setattr(login_flows, "interactive_wechat_mp_login", fake_login)
    monkeypatch.setattr(login_flows, "allocate_profile_dir", lambda root: str(tmp_path / "isolated-profile"))
    monkeypatch.setattr("app.services.account_profiles._enrich_account_profile", AsyncMock(return_value="ok"))

    asyncio.run(login_flows._run_login("test-task", platform="wechat_mp", proxy_choice="", browser_backend="local"))

    task = app_runtime.login_tasks["test-task"]
    assert task["status"] == "confirmed"
    with get_session() as session:
        account = session.get(DouyinAccount, task["account_id"])
        assert account.platform == "wechat_mp"
        assert account.nickname == "公开测试公众号"
        assert account.douyin_id == "mp_public"
        assert account.uid == "wx1234567890abcdef"
        assert account.follower_count == 12000
        assert account.storage_state == saved_state
        assert account.creator_storage_state == saved_state


def test_publish_validation_and_draft_url(tmp_path):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    paths, error = validate_wechat_mp_publish("images", [image], "题" * MAX_WECHAT_MP_TITLE_LEN, "正文")
    assert error == ""
    assert paths == [image]
    assert validate_wechat_mp_publish("images", [image], "题" * (MAX_WECHAT_MP_TITLE_LEN + 1), "正文")[1]
    assert validate_wechat_mp_publish("video", [image], "标题", "正文")[1]
    assert "action=list_card" in wechat_mp_draft_url("123456")


def test_publish_route_preserves_platform_publish_action(isolated_db, client, tmp_path):
    image = tmp_path / "publish.png"
    image.write_bytes(b"png-for-isolated-test")
    with get_session() as session:
        account = DouyinAccount(platform="wechat_mp", nickname="公开测试公众号", storage_state='{"cookies":[]}', creator_storage_state='{"cookies":[]}')
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id

    response = client.post("/api/publish", json={
        "account_id": account_id, "media_type": "images", "media_paths": [str(image)],
        "title": "公开测试标题", "desc": "公开测试正文", "publish_action": "publish",
    })

    assert response.status_code == 200
    data = response.json()
    assert data["platform"] == "wechat_mp"
    assert data["publish_action"] == "publish"


def test_matrix_batch_preserves_wechat_publish_action(isolated_db, client, tmp_path):
    image = tmp_path / "matrix-publish.png"
    image.write_bytes(b"png-for-isolated-test")
    with get_session() as session:
        account = DouyinAccount(platform="wechat_mp", nickname="公开测试公众号", storage_state='{"cookies":[]}', creator_storage_state='{"cookies":[]}')
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id

    response = client.post("/api/matrix/publish-batch", json={
        "account_ids": [account_id], "media_type": "images", "media_paths": [str(image)],
        "title": "公开测试标题", "desc": "公开测试正文", "publish_action": "publish",
    })

    assert response.status_code == 200
    data = response.json()
    assert data["created_count"] == 1
    assert data["tasks"][0]["platform"] == "wechat_mp"
    assert data["tasks"][0]["publish_action"] == "publish"


def test_unsupported_collection_and_comment_monitor_fail_closed(isolated_db, client):
    collection = client.post("/api/collections", json={"platform": "wechat_mp", "keywords": ["公开测试"]})
    watch = client.post("/api/comment-watches", json={"platform": "wechat_mp", "url_or_id": "public-test", "kind": "user"})

    assert collection.status_code == 422
    assert "不支持关键词采集" in collection.json()["detail"]
    assert watch.status_code == 422
    assert "暂不支持评论监控" in watch.json()["detail"]


def test_cookie_import_rejects_wechat_without_fallback(isolated_db, client):
    response = client.post("/api/login/cookie", json={"platform": "wechat_mp", "cookie": "synthetic-not-a-session"})

    assert response.status_code == 422
    assert "扫码选号登录" in response.json()["detail"]


def test_work_sync_does_not_fall_back_to_douyin(isolated_db, client, monkeypatch):
    monkeypatch.setattr(app_runtime, "engine", object())
    with get_session() as session:
        account = DouyinAccount(platform="wechat_mp", nickname="公开测试公众号", storage_state='{"cookies":[]}')
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id

    response = client.post(f"/api/accounts/{account_id}/works/sync")

    assert response.status_code == 422
    assert "暂不支持作品同步" in response.json()["detail"]


def test_mocked_composer_only_clicks_save_draft_once(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    clicks = []
    saved_values = []
    submitted = []

    class Locator:
        def __init__(self, tag="input", text=""):
            self.tag = tag
            self.text = text

        @property
        def first(self):
            return self

        def nth(self, index):
            return self

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        async def is_enabled(self):
            return True

        async def evaluate(self, expression):
            return self.tag

        async def fill(self, value):
            saved_values.append((self.tag, value))

        async def set_input_files(self, paths):
            saved_values.append(("files", paths))

    class Page:
        def __init__(self):
            self.url = "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit&action=edit&token=123456&lang=zh_CN&type=10"
            self.keyboard = SimpleNamespace(press=AsyncMock(), insert_text=AsyncMock())

        def locator(self, selector):
            if 'button:has-text("保存为草稿")' in selector:
                locator = Locator(text="保存为草稿")
                clicks.append(locator)
                return locator
            if "textarea" in selector or "contenteditable" in selector:
                return Locator(tag="textarea")
            return Locator()

        def get_by_text(self, text, exact=False):
            return Locator(text=text)

    class Context:
        def __init__(self):
            self.page = Page()

        async def new_page(self):
            return self.page

        async def cookies(self):
            return [{"name": "slave_sid", "value": "synthetic"}]

    class Manager:
        def __init__(self):
            self.context = Context()

        async def open_headed(self, identity):
            return self.context

    async def click(locator, **kwargs):
        assert locator.text in {"保存为草稿", "我知道了", ""}

    async def notify_submit():
        submitted.append(True)

    monkeypatch.setattr("app.platforms.wechat_mp.publish.DEFAULT_HUMAN_ENGINE.click_locator", click)
    monkeypatch.setattr("app.platforms.wechat_mp.publish.human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(publish_wechat_mp(
        Manager(), object(), "", "images", "公开测试标题", "公开测试正文", [image],
        save_as_draft=True, on_submit=notify_submit,
    ))

    assert ok is True
    assert error == ""
    assert "action=list_card" in result_url
    assert submitted == [True]
    assert len(clicks) == 1
    assert ("textarea", "公开测试标题") in saved_values
    assert ("textarea", "公开测试正文") in saved_values


def test_composer_without_token_visits_home_before_editor(tmp_path, monkeypatch):
    image = tmp_path / "image.png"
    image.write_bytes(b"png-for-isolated-test")
    visited = []
    home_url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=123456"

    class Locator:
        def __init__(self):
            self.first = self

        def nth(self, index):
            return self

        async def count(self):
            return 1

        async def is_visible(self):
            return True

        async def is_enabled(self):
            return True

        async def set_input_files(self, paths):
            return None

    class Page:
        def __init__(self):
            self.url = "about:blank"

        def locator(self, selector):
            return Locator()

        def get_by_text(self, text, exact=False):
            return Locator()

        async def goto(self, url, **kwargs):
            visited.append(url)
            self.url = home_url if url == MP_HOME_URL else url

        async def close(self):
            return None

    class Context:
        def __init__(self):
            self.page = Page()

        async def new_page(self):
            return self.page

        async def cookies(self):
            return [{"name": "slave_sid", "value": "synthetic"}]

    class Manager:
        def __init__(self):
            self.context = Context()

        async def open_headed(self, identity):
            return self.context

    monkeypatch.setattr("app.platforms.wechat_mp.publish._fill_editor", AsyncMock(return_value=True))
    monkeypatch.setattr("app.platforms.wechat_mp.publish.DEFAULT_HUMAN_ENGINE.click_locator", AsyncMock())
    monkeypatch.setattr("app.platforms.wechat_mp.publish.human_wait", AsyncMock())

    ok, result_url, error = asyncio.run(publish_wechat_mp(
        Manager(), object(), "", "images", "公开测试标题", "公开测试正文", [image],
    ))

    assert ok is True
    assert error == ""
    assert visited == [MP_HOME_URL, wechat_mp_compose_url("123456")]
    assert all("token=&" not in url for url in visited)
    assert "action=list_card" in result_url


def test_wechat_profile_rejects_template_avatar_urls():
    html = '<div class="account_nickname">公开测试公众号</div><img class="head_img" src="{o.wxopen.headimg_url}"><p>微信号：mp_public</p><p>AppID：wx123abc</p>'

    profile = parse_wechat_mp_profile(html)

    assert profile["avatar"] == ""
    assert profile["nickname"] == "公开测试公众号"
    assert profile["douyin_id"] == "mp_public"
