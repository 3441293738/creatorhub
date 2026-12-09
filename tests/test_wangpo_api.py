from datetime import datetime
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import app


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def create_overview_db(path):
    today = datetime.now().astimezone().isoformat()
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE campaigns (
                id INTEGER PRIMARY KEY, title TEXT, status TEXT, created_at TEXT, access_token TEXT
            );
            CREATE TABLE variants (
                id INTEGER PRIMARY KEY, campaign_id INTEGER, kind TEXT, status TEXT, created_at TEXT
            );
            CREATE TABLE delivery_targets (
                id INTEGER PRIMARY KEY, campaign_id INTEGER, variant_id INTEGER, platform TEXT,
                kind TEXT, status TEXT, scheduled_at TEXT, published_at TEXT, created_at TEXT,
                remote_id TEXT, remote_url TEXT, post_id TEXT, article_id TEXT, api_key TEXT
            );
            CREATE TABLE api_spend_ledger (
                id INTEGER PRIMARY KEY, amount_usd REAL, created_at TEXT, secret TEXT
            );
            CREATE TABLE post_metrics_snapshots (
                id INTEGER PRIMARY KEY, delivery_target_id INTEGER, post_id TEXT,
                captured_at TEXT, likes INTEGER, replies INTEGER, reposts INTEGER, impressions INTEGER
            );
            """
        )
        connection.execute("INSERT INTO campaigns VALUES (1, '公开测试母稿', 'active', ?, 'must-not-leak')", (today,))
        connection.execute("INSERT INTO variants VALUES (11, 1, 'x_article', 'ready', ?)", (today,))
        connection.execute(
            "INSERT INTO delivery_targets VALUES (21, 1, 11, 'x', 'article', 'published', ?, ?, ?, 'remote-1', 'https://x.com/example/status/1', 'post-1', 'article-1', 'must-not-leak')",
            (today, today, today),
        )
        connection.execute(
            "INSERT INTO delivery_targets VALUES (22, 1, 11, 'x', 'post', 'scheduled', ?, NULL, ?, NULL, NULL, NULL, NULL, 'must-not-leak')",
            (today, today),
        )
        connection.execute("INSERT INTO api_spend_ledger VALUES (1, 0.0123, ?, 'must-not-leak')", (today,))
        connection.execute("INSERT INTO api_spend_ledger VALUES (2, 0.1, '2020-01-01T00:00:00', 'must-not-leak')")
        connection.execute(
            "INSERT INTO post_metrics_snapshots VALUES (31, 21, 'post-1', ?, 8, 3, 2, 120)",
            (today,),
        )


def test_overview_reads_only_whitelisted_fields_and_aggregates(client, monkeypatch, tmp_path):
    db_path = tmp_path / "overview.db"
    create_overview_db(db_path)
    monkeypatch.setenv("WANGPO_DB_PATH", str(db_path))

    response = client.get("/api/wangpo/overview")

    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["campaigns"][0]["title"] == "公开测试母稿"
    assert data["variants"][0]["kind"] == "x_article"
    assert len(data["targets"]) == 2
    assert data["summary"]["campaigns"]["total"] == 1
    assert data["summary"]["campaigns"]["today"] == 1
    assert data["summary"]["targets"]["by_status"]["published"]["total"] == 1
    assert data["summary"]["targets"]["by_status"]["scheduled"]["total"] == 1
    assert data["spend_today_usd"] == pytest.approx(0.0123)
    assert data["spend_total_usd"] == pytest.approx(0.1123)
    assert data["metrics"][0]["impressions"] == 120
    assert "must-not-leak" not in response.text
    assert "access_token" not in response.text
    assert "api_key" not in response.text


def test_missing_database_returns_graceful_fallback(client, monkeypatch, tmp_path):
    monkeypatch.setenv("WANGPO_DB_PATH", str(tmp_path / "missing.db"))

    response = client.get("/api/wangpo/overview")

    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["campaigns"] == []
    assert data["targets"] == []
    assert data["spend_today_usd"] == 0.0
    assert data["metrics"] == []


def test_empty_database_returns_graceful_fallback(client, monkeypatch, tmp_path):
    db_path = tmp_path / "empty.db"
    db_path.touch()
    monkeypatch.setenv("WANGPO_DB_PATH", str(db_path))

    response = client.get("/api/wangpo/overview")

    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["spend_total_usd"] == 0.0
