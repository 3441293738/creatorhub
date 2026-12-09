import asyncio
from contextlib import asynccontextmanager
import json
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session, init_db
from app.engine.health_probes import HealthProbeMixin
from app.main import app
from app.models import DouyinAccount, MatrixGroup
from app.services import login_sessions as login_sessions_service
from app.services import wangpo_oauth
from app.services.session_keepalive import inspect_session_expiry
from app.services.wangpo_oauth import OAUTH_GROUP, OAUTH_STATE_JSON, X_ME_URL


TEST_TOKENS = {
    "default": "synthetic-default-token-not-a-credential",
    "x-en": "synthetic-x-en-token-not-a-credential",
}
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
EN_PUBLIC_PROFILE = {
    "uid": "20002",
    "douyin_id": "wangpo_english",
    "sec_uid": "wangpo_english",
    "nickname": "Wangpo English",
    "avatar": "https://img.example/en-avatar_400x400.jpg",
    "follower_count": 240,
    "following_count": 68,
    "aweme_count": 112,
}
PROFILES = {"default": PUBLIC_PROFILE, "x-en": EN_PUBLIC_PROFILE}
PROFILE_BY_TOKEN = {TEST_TOKENS[slot]: profile for slot, profile in PROFILES.items()}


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
    monkeypatch.delenv("WANGPO_OAUTH_ACCOUNTS", raising=False)
    return path


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


@pytest.fixture
def mocked_x_api(monkeypatch):
    calls = {"http": [], "has": [], "ensure": []}

    class FakeKeychainStore:
        pass

    def has_stored_token(account, *, keychain):
        assert isinstance(keychain, FakeKeychainStore)
        assert not hasattr(keychain, "ensure_valid_token")
        calls["has"].append(account)
        return account in TEST_TOKENS

    def ensure_valid_token(*, account, keychain):
        assert isinstance(keychain, FakeKeychainStore)
        assert not hasattr(keychain, "ensure_valid_token")
        calls["ensure"].append(account)
        return TEST_TOKENS[account]

    auth = SimpleNamespace(
        KeychainStore=FakeKeychainStore,
        has_stored_token=has_stored_token,
        ensure_valid_token=ensure_valid_token,
    )

    class Response:
        status_code = 200

        def __init__(self, profile):
            self.profile = profile

        def json(self):
            return {"data": {
                "id": self.profile["uid"],
                "username": self.profile["douyin_id"],
                "name": self.profile["nickname"],
                "profile_image_url": self.profile["avatar"].replace("_400x400.", "_normal."),
                "public_metrics": {
                    "followers_count": self.profile["follower_count"],
                    "following_count": self.profile["following_count"],
                    "tweet_count": self.profile["aweme_count"],
                },
            }}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            token = headers["Authorization"].removeprefix("Bearer ")
            calls["http"].append((url, headers, PROFILE_BY_TOKEN[token]["douyin_id"]))
            return Response(PROFILE_BY_TOKEN[token])

    monkeypatch.setattr(wangpo_oauth, "_load_wangpo_auth", lambda: auth)
    monkeypatch.setattr(wangpo_oauth.httpx, "AsyncClient", lambda **kwargs: Client())
    return calls


def add_oauth_account(slot, profile, *, alias=""):
    with get_session() as session:
        account = DouyinAccount(
            platform="twitter", uid=profile["uid"], douyin_id=profile["douyin_id"],
            nickname=profile["nickname"], alias=alias,
            storage_state=wangpo_oauth.oauth_state_json(slot),
            creator_storage_state=wangpo_oauth.oauth_state_json(slot), cookie="",
        )
        session.add(account)
        session.commit()
        session.refresh(account)
        return account.id


def test_sync_x_account_isolates_slots_and_never_persists_tokens(isolated_db, client, mocked_x_api):
    response = client.post("/api/wangpo/sync-x-account")

    assert response.status_code == 200
    data = response.json()
    assert data["login_type"] == "oauth2"
    assert data["group_name"] == OAUTH_GROUP
    assert data["oauth_account"] == "default"
    assert [item["oauth_account"] for item in data["synced"]] == ["default", "x-en"]
    assert mocked_x_api["has"] == ["default", "default", "x-en", "x-en"]
    assert mocked_x_api["ensure"] == ["default", "x-en"]
    assert [item[2] for item in mocked_x_api["http"]] == ["wangpo_public", "wangpo_english"]
    assert mocked_x_api["http"][0][0] == X_ME_URL
    assert mocked_x_api["http"][0][1]["Authorization"] == f"Bearer {TEST_TOKENS['default']}"
    assert mocked_x_api["http"][1][1]["Authorization"] == f"Bearer {TEST_TOKENS['x-en']}"
    assert all(token not in response.text for token in TEST_TOKENS.values())

    with get_session() as session:
        accounts = session.exec(select(DouyinAccount).where(DouyinAccount.platform == "twitter")).all()
        by_slot = {wangpo_oauth.extract_oauth_account(acc.storage_state): acc for acc in accounts}
        assert set(by_slot) == {"default", "x-en"}
        assert by_slot["default"].uid == PUBLIC_PROFILE["uid"]
        assert by_slot["default"].alias == "X 中文主号 (default)"
        assert by_slot["default"].avatar == PUBLIC_PROFILE["avatar"]
        assert by_slot["x-en"].uid == EN_PUBLIC_PROFILE["uid"]
        assert by_slot["x-en"].alias == "X 英文区专号 (x-en)"
        assert by_slot["x-en"].avatar == EN_PUBLIC_PROFILE["avatar"]
        assert by_slot["x-en"].keepalive_note == "X OAuth2 官方直连有效 (x-en)"
        assert all(acc.group_name == OAUTH_GROUP for acc in accounts)
        assert session.exec(select(MatrixGroup).where(MatrixGroup.name == OAUTH_GROUP)).one()

    listed = client.get("/api/accounts?platform=twitter").json()
    assert len(listed) == 2
    assert all(item["login_type"] == "oauth2" and item["has_creator"] and item["has_read_login"] for item in listed)

    with sqlite3.connect(isolated_db) as connection:
        stored = connection.execute(
            "SELECT storage_state, creator_storage_state, cookie FROM douyinaccount WHERE platform = 'twitter'",
        ).fetchall()
    assert len(stored) == 2
    for slot in ("default", "x-en"):
        assert (wangpo_oauth.oauth_state_json(slot), wangpo_oauth.oauth_state_json(slot), "") in stored
    assert all(token not in json.dumps(stored, ensure_ascii=False) for token in TEST_TOKENS.values())


def test_explicit_sync_uses_only_selected_slot(isolated_db, mocked_x_api):
    result = asyncio.run(wangpo_oauth.sync_x_account("x-en"))

    assert result["oauth_account"] == "x-en"
    assert len(result["synced"]) == 1
    assert mocked_x_api["ensure"] == ["x-en"]
    with get_session() as session:
        accounts = session.exec(select(DouyinAccount)).all()
        assert len(accounts) == 1
        assert accounts[0].douyin_id == EN_PUBLIC_PROFILE["douyin_id"]
        assert wangpo_oauth.extract_oauth_account(accounts[0].storage_state) == "x-en"


def test_oauth_refresh_profile_preserves_alias_and_default_slot(isolated_db, client, mocked_x_api, monkeypatch):
    account_id = add_oauth_account("default", PUBLIC_PROFILE, alias="保留的主号别名")

    async def guarded_read_pair(account_id, kind, fallback_key, operation, **kwargs):
        return await operation()

    monkeypatch.setattr(app_runtime, "engine", SimpleNamespace(guarded_read_pair=guarded_read_pair))
    monkeypatch.setattr(login_sessions_service, "has_active_open_browser", AsyncMock(return_value=False))

    response = client.post(f"/api/accounts/{account_id}/refresh-profile")

    assert response.status_code == 200
    assert response.json()["login_type"] == "oauth2"
    assert response.json()["has_creator"] is True
    assert mocked_x_api["ensure"] == ["default"]
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        assert account.id == account_id
        assert account.uid == PUBLIC_PROFILE["uid"]
        assert account.alias == "保留的主号别名"
        assert account.status == "active"
        assert account.cookie == ""
        assert account.storage_state == OAUTH_STATE_JSON


def test_refresh_x_en_uses_its_own_slot_without_overwriting_default(isolated_db, mocked_x_api):
    default_id = add_oauth_account("default", PUBLIC_PROFILE, alias="主号自定义")
    english_id = add_oauth_account("x-en", EN_PUBLIC_PROFILE)

    refreshed = asyncio.run(wangpo_oauth.refresh_oauth_account(english_id))

    assert refreshed.id == english_id
    assert refreshed.uid == EN_PUBLIC_PROFILE["uid"]
    assert refreshed.nickname == EN_PUBLIC_PROFILE["nickname"]
    assert refreshed.alias == "X 英文区专号 (x-en)"
    assert mocked_x_api["ensure"] == ["x-en"]
    with get_session() as session:
        default = session.get(DouyinAccount, default_id)
        assert default.nickname == PUBLIC_PROFILE["nickname"]
        assert default.uid == PUBLIC_PROFILE["uid"]
        assert default.alias == "主号自定义"
        assert wangpo_oauth.extract_oauth_account(default.storage_state) == "default"


def test_health_probe_uses_each_accounts_own_slot(isolated_db, monkeypatch):
    default_id = add_oauth_account("default", PUBLIC_PROFILE)
    english_id = add_oauth_account("x-en", EN_PUBLIC_PROFILE)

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

    async def fetch_profile(slot):
        return PROFILES[slot]

    fetch = AsyncMock(side_effect=fetch_profile)
    monkeypatch.setattr("app.engine.health_probes.has_active_open_browser", AsyncMock(return_value=False))
    monkeypatch.setattr("app.engine.health_probes.fetch_x_public_profile", fetch)
    probe = Probe()

    default_result = asyncio.run(probe.keepalive_account_now(default_id))
    english_result = asyncio.run(probe.keepalive_account_now(english_id))

    assert default_result["ok"] is True
    assert english_result["ok"] is True
    assert fetch.await_args_list == [call("default"), call("x-en")]
    with get_session() as session:
        assert session.get(DouyinAccount, default_id).nickname == PUBLIC_PROFILE["nickname"]
        assert session.get(DouyinAccount, english_id).nickname == EN_PUBLIC_PROFILE["nickname"]
        assert wangpo_oauth.extract_oauth_account(session.get(DouyinAccount, default_id).storage_state) == "default"
        assert wangpo_oauth.extract_oauth_account(session.get(DouyinAccount, english_id).storage_state) == "x-en"


def test_extract_oauth_account_defaults_legacy_marker():
    assert wangpo_oauth.extract_oauth_account('{"managed_by":"wangpo-oauth2"}') == "default"
    assert wangpo_oauth.extract_oauth_account({"oauth_account": "x-en"}) == "x-en"
    assert wangpo_oauth.extract_oauth_account("", None) == "default"


def test_oauth_session_health_does_not_require_web_cookie():
    health = inspect_session_expiry("twitter", OAUTH_STATE_JSON, OAUTH_STATE_JSON)

    assert health["managed_by"] == "wangpo-oauth2"
    assert health["has_refresh_token"] is True
    assert health["expiring_soon"] is False


def test_missing_explicit_slot_raises_auth_error(isolated_db, mocked_x_api):
    with pytest.raises(wangpo_oauth.OAuthAuthError, match="oauth_token_missing"):
        asyncio.run(wangpo_oauth.sync_x_account("missing"))

    assert mocked_x_api["has"] == ["missing"]
    assert mocked_x_api["ensure"] == []


def test_ensure_token_errors_are_normalized_without_raw_details(isolated_db, monkeypatch):
    class FakeKeychainStore:
        pass

    auth = SimpleNamespace(
        KeychainStore=FakeKeychainStore,
        has_stored_token=lambda account, *, keychain: True,
        ensure_valid_token=lambda *, account, keychain: (_ for _ in ()).throw(RuntimeError("raw-token-detail")),
    )
    monkeypatch.setattr(wangpo_oauth, "_load_wangpo_auth", lambda: auth)

    with pytest.raises(wangpo_oauth.OAuthAuthError, match="oauth_reauthorization_required") as error:
        asyncio.run(wangpo_oauth.fetch_x_public_profile("default"))

    assert "raw-token-detail" not in str(error.value)


def test_load_wangpo_auth_registers_module_for_dataclasses(tmp_path, monkeypatch):
    package = tmp_path / "wangpo"
    package.mkdir()
    (package / "auth.py").write_text(
        "from __future__ import annotations\n"
        "from dataclasses import dataclass\n"
        "from typing import Optional\n\n"
        "@dataclass(frozen=True)\n"
        "class StoredToken:\n"
        "    access_token: Optional[str] = None\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(wangpo_oauth, "AUTH_ROOTS", (tmp_path,))
    monkeypatch.setattr(sys, "modules", sys.modules.copy())

    loaded = wangpo_oauth._load_wangpo_auth()

    assert sys.modules[loaded.__name__] is loaded
    assert loaded.StoredToken("public-fixture").access_token == "public-fixture"
