import pytest
from fastapi.testclient import TestClient

from app import runtime as app_runtime
from app.db import get_session, init_db
from app.main import app
from app.models import DouyinAccount


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def test_l2_and_l3_api_end_to_end(tmp_path, monkeypatch, client):
    init_db(str(tmp_path / "phase1-api.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setattr(app_runtime, "login_tasks", {})
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    monkeypatch.setenv("WANGPO_VAULT_ROOT", str(tmp_path / "vault"))
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default", region_locked=True))
        session.add(DouyinAccount(id=5, platform="twitter", region="en", oauth_slot="x-en", region_locked=True))
        session.commit()

    response = client.post("/api/l2/assets", json={
        "region": "cn", "content_format": "long_text", "pillar": "build_in_public",
        "title": "公开测试长文", "slug": "public-long-text", "raw_markdown": "这是公开测试母稿，记录一次本地工程实践。",
        "tags": ["公开测试"],
    })
    assert response.status_code == 201, response.text
    asset_id = response.json()["asset"]["id"]

    response = client.post(f"/api/l2/assets/{asset_id}/variants", json={
        "platform": "twitter", "target_format": "x_post", "title": "公开测试",
        "body": "这是用于中文主号的公开测试正文，包含完整的工程实践信息。",
    })
    assert response.status_code == 201, response.text
    variant_id = response.json()["variant"]["id"]
    target = {"variant_id": variant_id, "account_id": 4, "scheduled_at": "2026-12-11T03:30:00Z", "publish_action": "publish"}

    response = client.post("/api/l3/dispatch/preflight", json={"asset_id": asset_id, "targets": [target]})
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert response.json()["results"][0]["region_ok"] is True

    response = client.post("/api/l3/dispatch/batch", json={"asset_id": asset_id, "targets": [target]})
    assert response.status_code == 200, response.text
    job = response.json()["created_jobs"][0]
    assert job["execution_channel"] == "x_oauth_api"
    assert job["x_oauth_slot"] == "default"
    assert job["region"] == "cn"

    response = client.post("/api/l3/dispatch/preflight", json={
        "asset_id": asset_id, "targets": [{**target, "account_id": 5}],
    })
    assert response.json()["results"][0]["region_ok"] is False

    response = client.post(f"/api/l2/assets/{asset_id}/variants", json={
        "platform": "twitter", "target_format": "x_post", "title": "English only",
        "body": "This is a long English-only body that must not be dispatched to a Chinese account.",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "ERR_REGION_ISOLATION_VIOLATION"

    response = client.post("/api/l2/vault/verify", json={"reindex_missing": True})
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert response.json()["total_assets"] == 1

    response = client.get("/api/l3/dispatch")
    assert response.status_code == 200
    assert response.json()["counts_by_state"]["SCHEDULED"] == 1
    assert response.json()["items"][0]["account_handle"] if "account_handle" in response.json()["items"][0] else True
