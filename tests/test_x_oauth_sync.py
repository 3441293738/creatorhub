from contextlib import asynccontextmanager
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import runtime as app_runtime
from app.db import get_session, init_db
from app.engine.health_probes import HealthProbeMixin
from app.main import app
from sqlmodel import select

from app.models import DouyinAccount, MatrixGroup
from app.services import login_sessions as login_sessions_service
from app.services import wangpo_oauth
from app.services.session_keepalive import inspect_session_expiry
from app.services.wangpo_oauth import OAUTH_GROUP, OAUTH_STATE_JSON, X_ME_URL


TEST_TOKEN = "synthetic-oauth-token-not-a-credential"
PUBLIC_PROFILE = {
    "uid": "10001",
    "douyin_id": "wangpo_public",
    "sec_uid": "wangpo_public",
    "nickname": "公开测试账号",
    "avatar": "https://img.example/avatar_400x400.jpg",
    "follower_count": 120,
    "following_count": 34,
    "aweme_count": 56,
}


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    path = tmp_path / "oauth.db"
    init_db(str(path))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    return path


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


@pytest.fixture
def mocked_x_api(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"data": {
                "id": PUBLIC_PROFILE["uid"],
                "username": PUBLIC_PROFILE["douyin_id"],
                "name": PUBLIC_PROFILE["nickname"],
                "profile_image_url": "https://img.example/avatar_normal.jpg",
                "public_metrics": {
                    "followers_count": PUBLIC_PROFILE["follower_count"],
                    "following_count": PUBLIC_PROFILE["following_count"],
                    "tweet_count": PUBLIC_PROFILE["aweme_count"],
                },
            }}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            calls.append((url, headers))
            return Response()

    monkeypatch.setattr(wangpo_oauth, "_valid_access_token", AsyncMock(return_value=TEST_TOKEN))
    monkeypatch.setattr(wangpo_oauth.httpx, "AsyncClient", lambda **kwargs: Client())
    return calls


def test_sync_x_account_upserts_group_without_persisting_token(isolated_db, client, mocked_x_api):
    response = client.post("/api/wangpo/sync-x-account")

    assert response.status_code == 200
    data = response.json()
    assert data["login_type"] == "oauth2"
    assert data["group_name"] == OAUTH_GROUP
    assert TEST_TOKEN not in response.text
    assert mocked_x_api[0][0] == X_ME_URL
    assert mocked_x_api[0][1]["Authorization"] == f"Bearer {TEST_TOKEN}"

    with get_session() as session:
        account = session.get(DouyinAccount, data["account_id"])
        assert account.platform == "twitter"
        assert account.uid == PUBLIC_PROFILE["uid"]
        assert account.douyin_id == PUBLIC_PROFILE["douyin_id"]
        assert account.avatar == PUBLIC_PROFILE["avatar"]
        assert account.group_name == OAUTH_GROUP
        assert account.status == "active"
        assert session.exec(select(MatrixGroup).where(MatrixGroup.name == OAUTH_GROUP)).one()

    accounts = client.get("/api/accounts?platform=twitter").json()
    assert accounts[0]["login_type"] == "oauth2"
    assert accounts[0]["has_creator"] is True
    assert accounts[0]["has_read_login"] is True

    with sqlite3.connect(isolated_db) as connection:
        stored = connection.execute(
            "SELECT storage_state, creator_storage_state, cookie FROM douyinaccount WHERE id = ?",
            (data["account_id"],),
        ).fetchone()
    assert stored == (OAUTH_STATE_JSON, OAUTH_STATE_JSON, "")
    assert TEST_TOKEN not in json.dumps(stored, ensure_ascii=False)


def test_oauth_refresh_profile_uses_official_profile(isolated_db, client, mocked_x_api, monkeypatch):
    with get_session() as session:
        account = DouyinAccount(
            platform="twitter", uid="old", douyin_id=PUBLIC_PROFILE["douyin_id"],
            nickname="旧资料", storage_state=OAUTH_STATE_JSON,
            creator_storage_state=OAUTH_STATE_JSON, cookie="",
        )
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id

    async def guarded_read_pair(account_id, kind, fallback_key, operation, **kwargs):
        return await operation()

    monkeypatch.setattr(app_runtime, "engine", SimpleNamespace(guarded_read_pair=guarded_read_pair))
    monkeypatch.setattr(login_sessions_service, "has_active_open_browser", AsyncMock(return_value=False))

    response = client.post(f"/api/accounts/{account_id}/refresh-profile")

    assert response.status_code == 200
    assert response.json()["login_type"] == "oauth2"
    assert response.json()["has_creator"] is True
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        assert account.id == account_id
        assert account.nickname == PUBLIC_PROFILE["nickname"]
        assert account.uid == PUBLIC_PROFILE["uid"]
        assert account.status == "active"
        assert account.cookie == ""
        assert account.storage_state == OAUTH_STATE_JSON


def test_oauth_session_health_does_not_require_web_cookie():
    health = inspect_session_expiry("twitter", OAUTH_STATE_JSON, OAUTH_STATE_JSON)

    assert health["managed_by"] == "wangpo-oauth2"
    assert health["has_refresh_token"] is True
    assert health["expiring_soon"] is False


def test_health_probe_refreshes_oauth_without_browser(isolated_db, monkeypatch):
    with get_session() as session:
        account = DouyinAccount(
            platform="twitter", uid=PUBLIC_PROFILE["uid"],
            douyin_id=PUBLIC_PROFILE["douyin_id"],
            storage_state=OAUTH_STATE_JSON, creator_storage_state=OAUTH_STATE_JSON,
        )
        session.add(account)
        session.commit()
        session.refresh(account)
        account_id = account.id

    class Browser:
        def identity_for(self, account):
            return SimpleNamespace(key=f"test:{account.id}", proxy="", timezone_id="Asia/Shanghai")

        def lock_for(self, key):
            return SimpleNamespace(locked=lambda: False)

        def is_background_headed_context(self, key):
            return False

    class Risk:
        def preflight(self, *args, **kwargs):
            return SimpleNamespace(allowed=True)

        def record_success(self, *args):
            return None

        def record_failure(self, *args):
            return None

    class Probe(HealthProbeMixin):
        def __init__(self):
            self.browser = Browser()
            self.risk = Risk()
            self.cfg = SimpleNamespace(engine=SimpleNamespace(work_health_stat_snapshots=False))

        @asynccontextmanager
        async def _operation_guard(self, *args, **kwargs):
            yield None

        async def _verify_proxy_region(self, *args):
            return None

    monkeypatch.setattr("app.engine.health_probes.has_active_open_browser", AsyncMock(return_value=False))
    fetch = AsyncMock(return_value=PUBLIC_PROFILE)
    monkeypatch.setattr("app.engine.health_probes.fetch_x_public_profile", fetch)

    import asyncio
    result = asyncio.run(Probe().keepalive_account_now(account_id))

    assert result["ok"] is True
    assert result["status"] == "active"
    fetch.assert_awaited_once()
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        assert account.nickname == PUBLIC_PROFILE["nickname"]
        assert account.storage_state == OAUTH_STATE_JSON
        assert account.creator_storage_state == OAUTH_STATE_JSON
        assert account.cookie == ""
