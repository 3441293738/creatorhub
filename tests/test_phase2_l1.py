import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session, init_db
from app.main import app
from app.models import ContentRecord, ContentVariant, SignalItem, SignalPool
from app.services.l1_ingest import ingest_batch, sync_feed

FEED = "/Users/zone/.local/share/personal-digest/wangpo-l1-feed.jsonl"


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def test_l1_dedup_dlp_and_semantic_duplicate(tmp_path):
    init_db(str(tmp_path / "l1-dedup.db"))
    with get_session() as session:
        items = []
        for index in range(10):
            canonical = "https://example.com/a" if index in {0, 1} else "https://example.com/b" if index in {2, 3} else f"https://example.com/{index}"
            items.append({
                "source_platform": "web", "external_id": canonical, "canonical_url": canonical,
                "region": "cn", "title": "同一标题" if index == 0 else f"标题 {index}",
                "summary": "公开摘要", "heat_score": 80 + index,
            })
        items[9]["summary"] = "Bearer fake-secret-value"
        result = ingest_batch(session, "baixiaosheng:ai-cn", items)
        assert result["created"] == 7
        assert result["updated"] == 2
        assert result["rejected_dlp"] == 1
        duplicate = dict(items[0])
        duplicate["canonical_url"] = "https://example.com/semantic"
        duplicate["external_id"] = duplicate["canonical_url"]
        second = ingest_batch(session, "baixiaosheng:ai-cn", [duplicate])
        assert second["skipped_duplicate"] == 1
        assert len(session.exec(select(SignalItem)).all()) == 7


def test_real_feed_twice_and_promote(tmp_path, monkeypatch, client):
    init_db(str(tmp_path / "l1-feed.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setattr(app_runtime, "login_tasks", {})
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    monkeypatch.setenv("WANGPO_VAULT_ROOT", str(tmp_path / "vault"))
    feed_items = [json.loads(line) for line in Path(FEED).read_text().splitlines() if line.strip()]
    unique_by_pool = {}
    for item in feed_items:
        pool = item.get("pool_key") or "baixiaosheng:ai-cn"
        unique_by_pool.setdefault(pool, set()).add(item.get("canonical_url") or item.get("external_id"))
    expected_total = sum(len(keys) for keys in unique_by_pool.values())
    with get_session() as session:
        first = sync_feed(session, FEED)
        second = sync_feed(session, FEED)
        assert first["created"] == expected_total
        assert second["created"] == 0
        assert second["updated"] == expected_total
        pools = session.exec(select(SignalPool).order_by(SignalPool.pool_key)).all()
        assert {pool.pool_key for pool in pools} == set(unique_by_pool)
        for pool in pools:
            expected_count = len(unique_by_pool[pool.pool_key])
            assert len(session.exec(select(SignalItem).where(SignalItem.pool_id == pool.id)).all()) == expected_count
        first_signal = session.exec(select(SignalItem).order_by(SignalItem.heat_score.desc())).first()
        signal_id = first_signal.id

    response = client.post(f"/api/l1/signals/{signal_id}/promote", json={
        "region": "cn", "content_format": "long_text", "pillar": "audit",
        "title": "公开立项", "slug": "public-promote", "target_platforms": ["twitter", "wechat_mp", "xhs"],
    })
    assert response.status_code == 201, response.text
    data = response.json()
    asset_dir = tmp_path / "vault" / data["vault_rel_dir"]
    assert (asset_dir / "master.md").is_file()
    manifest = json.loads((asset_dir / "manifest.json").read_text())
    assert manifest["asset_uid"] == data["asset_uid"]
    assert len(data["variant_ids"]) == 3
    assert len(manifest["variants"]) == 3
    assert "切入角度" in (asset_dir / "master.md").read_text()

    response = client.post(f"/api/l1/signals/{signal_id}/promote", json={
        "region": "cn", "content_format": "long_text", "pillar": "audit",
        "title": "公开立项", "slug": "public-promote", "target_platforms": ["twitter"],
    })
    assert response.status_code == 201
    assert response.json()["asset_id"] == data["asset_id"]

    response = client.get("/api/l1/signals?region=all&page_size=20")
    assert response.status_code == 200
    assert response.json()["total"] == expected_total
    assert any(item["status"] == "promoted" for item in response.json()["items"])


def test_from_hub_and_patch(tmp_path, client):
    init_db(str(tmp_path / "l1-hub.db"))
    with get_session() as session:
        record = ContentRecord(platform="xhs", target_id=1, aweme_id="public-note", desc="公开竞品标题")
        session.add(record)
        session.commit()
        record_id = record.id

    response = client.post("/api/l1/signals/from-hub", json={
        "source_table": "contentrecord", "source_ids": [record_id], "region": "cn", "pool_key": "hub:test",
    })
    assert response.status_code == 200
    signal_id = response.json()["signal_ids"][0]
    response = client.patch(f"/api/l1/signals/{signal_id}", json={"status": "triaged", "tags": ["公开"]})
    assert response.status_code == 200
    assert response.json()["signal"]["status"] == "triaged"
    assert response.json()["signal"]["tags"] == ["公开"]
