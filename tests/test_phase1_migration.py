import json
import sqlite3
from datetime import datetime

from app.db import get_session, init_db
from app.models import DouyinAccount, PublishTask
from app.services.vault_fs import VaultFS
from scripts.migrate_wangpo_merge import migrate


def _legacy_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE campaigns(id INTEGER PRIMARY KEY, title TEXT, topic_source TEXT, pillar TEXT, raw_markdown TEXT, assets_json TEXT, content_hash TEXT, created_at TEXT);
        CREATE TABLE variants(id INTEGER PRIMARY KEY, campaign_id INTEGER, channel TEXT, format TEXT, payload_json TEXT, quality_report_json TEXT);
        CREATE TABLE delivery_targets(
            id INTEGER PRIMARY KEY, variant_id INTEGER, account_id TEXT, content_hash TEXT, time_slot TEXT,
            idempotency_key TEXT, scheduled_at TEXT, state TEXT, lease_owner TEXT, lease_expires_at TEXT,
            retry_count INTEGER, next_retry_at TEXT, remote_post_id TEXT, followup_reply_id TEXT,
            last_error TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE api_spend_ledger(id INTEGER PRIMARY KEY, provider TEXT, action TEXT, cost_usd REAL, status TEXT, created_at TEXT);
        CREATE TABLE post_metrics_snapshots(id INTEGER PRIMARY KEY, post_id TEXT, channel TEXT, impressions INTEGER, likes INTEGER, replies INTEGER, reposts INTEGER, bookmarks INTEGER, clicks INTEGER, follower_count INTEGER, captured_at TEXT);
        CREATE TABLE system_flags(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE reply_guard(account_id TEXT, post_id TEXT, user_id TEXT, reply_count INTEGER, updated_at TEXT);
        CREATE TABLE schema_meta(key TEXT PRIMARY KEY, value TEXT);
    """)
    conn.execute("INSERT INTO campaigns VALUES (1, 'English launch', 'unit', 'product', ?, '{}', 'h1', '2026-12-09T00:00:00Z')", ("A long English source article. " * 80,))
    conn.execute("INSERT INTO campaigns VALUES (2, '中文长文', 'unit', 'build_in_public', '中文母稿正文，用于验证合流迁移。', '{}', 'h2', '2026-12-09T00:00:00Z')")
    conn.execute("INSERT INTO variants VALUES (1, 1, 'x', 'x_post', '{\"text\":\"English launch body\"}', '{}')")
    conn.execute("INSERT INTO variants VALUES (2, 2, 'x', 'x_article', '{\"title\":\"中文长文\"}', '{}')")
    conn.execute("INSERT INTO delivery_targets VALUES (1, 1, 'x-en', 'h1', 'slot-en', 'key-en', '2026-12-11T00:00:00Z', 'SCHEDULED', NULL, NULL, 0, NULL, NULL, NULL, NULL, '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')")
    conn.execute("INSERT INTO delivery_targets VALUES (2, 1, 'x-main', 'h1', 'slot-cancel', 'key-cancel', '2026-12-10T00:00:00Z', 'CANCELLED', NULL, NULL, 0, NULL, NULL, NULL, 'wrong region', '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')")
    conn.execute("INSERT INTO delivery_targets VALUES (3, 2, 'x-main', 'h2', 'slot-cn', 'key-cn', '2026-12-09T00:00:00Z', 'SUCCEEDED', NULL, NULL, 0, NULL, '123456', NULL, NULL, '2026-12-09T00:00:00Z', '2026-12-09T00:00:00Z')")
    conn.execute("INSERT INTO api_spend_ledger VALUES (1, 'x', 'x_post', 0.015, 'succeeded', '2026-12-09T00:00:00Z')")
    conn.execute("INSERT INTO post_metrics_snapshots VALUES (1, '123456', 'x', 100, 5, 2, 1, 3, 4, 10, '2026-12-10T00:00:00Z')")
    conn.execute("INSERT INTO post_metrics_snapshots VALUES (2, '123456', 'x', 120, 6, 3, 2, 4, 5, 11, '2026-12-10T01:00:00Z')")
    conn.execute("INSERT INTO system_flags VALUES ('last_mention_id', '100')")
    conn.execute("INSERT INTO schema_meta VALUES ('version', '1')")
    conn.commit()
    conn.close()


def _accounts_and_tasks(hub_db, tmp_path):
    init_db(str(hub_db))
    first = tmp_path / "card-1.png"
    second = tmp_path / "card-2.png"
    video = tmp_path / "opening.mp4"
    first.write_bytes(b"card-1")
    second.write_bytes(b"card-2")
    video.write_bytes(b"video")
    with get_session() as session:
        platforms = {1: "douyin", 2: "xhs", 3: "shipinhao", 4: "twitter", 5: "twitter", 6: "wechat_mp", 7: "facebook", 8: "tiktok", 9: "youtube", 10: "facebook"}
        for account_id, platform in platforms.items():
            region = "cn" if account_id in {1, 2, 3, 4, 6} else "en"
            slot = "default" if account_id == 4 else "x-en" if account_id == 5 else ""
            session.add(DouyinAccount(id=account_id, platform=platform, region=region, oauth_slot=slot, douyin_id=f"handle-{account_id}"))
        session.add(PublishTask(id=1, platform="xhs", account_id=2, media_type="images", title="公开图卡", desc="公开图卡正文", media_json=json.dumps([str(first), str(second)]), status="pending", publish_action="publish", created_at=datetime.utcnow()))
        session.add(PublishTask(id=2, platform="wechat_mp", account_id=6, media_type="images", title="公开贴图", desc="公开贴图正文", media_json=json.dumps([str(first), str(second)]), status="done", publish_action="publish", created_at=datetime.utcnow(), done_at=datetime.utcnow()))
        session.add(PublishTask(id=3, platform="douyin", account_id=1, media_type="video", title="公开视频", desc="公开视频正文", media_json=json.dumps([str(video)]), status="done", result_url="https://www.douyin.com/video/123456", publish_action="publish", created_at=datetime.utcnow(), done_at=datetime.utcnow()))
        session.commit()


def test_merge_migration_is_idempotent_and_copy_verified(tmp_path):
    legacy = tmp_path / "legacy.db"
    hub = tmp_path / "hub.db"
    vault = tmp_path / "vault"
    ip_kit = tmp_path / "ip-kit"
    ip_kit.mkdir()
    (ip_kit / "CHARACTER-BIBLE.md").write_text("public character", encoding="utf-8")
    _legacy_db(legacy)
    _accounts_and_tasks(hub, tmp_path)

    first = migrate(str(hub), str(legacy), str(vault), str(ip_kit), "apply")
    assert first["plan"]["legacy_targets"] == 3
    assert first["new_rows"]["dispatch_job"] == 6
    assert first["new_rows"]["work_metrics_snapshot"] == 2
    assert first["new_rows"]["wp_api_spend_ledger"] == 1
    assert first["new_rows"]["content_media_file"] >= 3

    conn = sqlite3.connect(hub)
    assert conn.execute("SELECT COUNT(*) FROM dispatch_job").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM content_variant WHERE legacy_variant_id < 0").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM wp_system_flag WHERE key IN ('last_mention_id:default', 'last_mention_id:x-en')").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM publishtask WHERE dispatch_job_id IS NOT NULL").fetchone()[0] == 3
    conn.close()
    assert VaultFS(vault).verify()["ok"] is True
    assert (ip_kit / "CHARACTER-BIBLE.md").is_file()

    second = migrate(str(hub), str(legacy), str(vault), str(ip_kit), "apply")
    assert second["new_rows"] == {}
