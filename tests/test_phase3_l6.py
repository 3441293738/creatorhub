import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import get_session, init_db
from app.models import (
    CommentTask, ContentAsset, ContentVariant, DispatchJob, DouyinAccount,
    SignalItem, SignalPool, WorkMetricsSnapshot, WpApiSpendLedger,
)
from app.services import rsi_policy
from app.services.l6_snapshot import (
    build_l6_snapshot, render_daily_markdown, render_l6_html, snapshot_contract,
)
from app.services.rsi_cycle_log import nightly_review


def _seed(session, now):
    for args in (
        (4, "twitter", "cn", "default"), (5, "twitter", "en", "x-en"),
        (2, "xhs", "cn", ""), (8, "tiktok", "en", ""),
    ):
        session.add(DouyinAccount(id=args[0], platform=args[1], region=args[2], oauth_slot=args[3], nickname=f"{args[1]}-test", douyin_id=f"handle{args[0]}"))
    assets = {}
    for region, platforms in (("cn", ("twitter", "xhs")), ("en", ("twitter", "tiktok"))):
        asset = ContentAsset(asset_uid=f"33333333-3333-4333-8333-33333333333{1 if region == 'cn' else 2}", region=region, content_format="short_text", pillar="audit", title=f"{region} public fixture", slug=f"{region}-fixture", vault_rel_dir=f"{region}/short_text/fixture", content_hash=region * 64, status="published")
        session.add(asset)
        session.flush()
        assets[region] = asset
        for index, platform in enumerate(platforms):
            variant = ContentVariant(asset_id=asset.id, region=region, platform=platform, target_format="x_post" if platform == "twitter" else "xhs_cards" if platform == "xhs" else "tiktok_video", title=f"{region} {platform}", body="public fixture")
            session.add(variant)
            session.flush()
            job = DispatchJob(asset_id=asset.id, variant_id=variant.id, account_id=4 if region == "cn" and platform == "twitter" else 5 if region == "en" and platform == "twitter" else 2 if region == "cn" else 8, region=region, platform=platform, execution_channel="x_oauth_api" if platform == "twitter" else "hub_browser_publish", x_oauth_slot="default" if region == "cn" and platform == "twitter" else "x-en" if platform == "twitter" else "", content_hash=region * 64, time_slot=f"{region}-{platform}", idempotency_key=f"{region}{index}" * 32, scheduled_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"), state="SCHEDULED" if platform == "twitter" else "SUCCEEDED", published_at=now.strftime("%Y-%m-%dT%H:%M:%SZ") if platform != "twitter" else None, remote_post_id=f"{region}-post")
            session.add(job)
    for cost, status in ((0.015, "succeeded"), (0.03, "succeeded"), (0.2, "refunded")):
        session.add(WpApiSpendLedger(provider="x", action="x_post", cost_usd=cost, status=status, created_at=now.strftime("%Y-%m-%dT%H:%M:%SZ")))
    for region, impressions, likes in (("cn", 100, 10), ("en", 200, 20)):
        for account_id, platform in ((4 if region == "cn" else 5, "twitter"), (2 if region == "cn" else 8, "xhs" if region == "cn" else "tiktok")):
            for older, multiplier in ((True, 1), (False, 2)):
                captured = now - timedelta(hours=1 if older else 0)
                session.add(WorkMetricsSnapshot(account_id=account_id, platform=platform, region=region, remote_post_id=f"{region}-post", asset_id=assets[region].id, content_format="short_text", pillar="audit", impressions=impressions * multiplier, likes=likes * multiplier, comments=2, shares=1, saves=3, clicks=4, follower_count=100, captured_at=captured.strftime("%Y-%m-%dT%H:%M:%SZ"), bucket_date=captured.strftime("%Y-%m-%d")))
    pool = SignalPool(pool_key="baixiaosheng:ai-cn", name="公开测试", source_kind="baixiaosheng")
    session.add(pool)
    session.flush()
    session.add(SignalItem(pool_id=pool.id, dedup_key="a" * 64, content_fingerprint="b" * 64, region="cn", title="公开测试线索", summary="纯本地虚构数据", observed_at=now.strftime("%Y-%m-%dT%H:%M:%SZ")))
    session.add(CommentTask(platform="twitter", account_id=4, aweme_id="cn-post", content="待审公开测试回复", status="draft"))
    session.commit()


def _autopilot_source():
    configured = os.environ.get("WANGPO_AUTOPILOT_SRC")
    candidate = Path(configured) if configured else Path(__file__).resolve().parents[3] / "wangpo-autopilot" / "phase1-single-db"
    if not (candidate / "wangpo" / "visuals" / "dashboard.py").is_file():
        pytest.skip("Autopilot source checkout is required for cross-repository parity")
    return candidate


def test_l6_snapshot_matches_real_autopilot_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("WANGPO_PAUSE_SENTINEL", str(tmp_path / "not-paused"))
    now = datetime.now(timezone.utc).replace(microsecond=0)
    db_path = tmp_path / "l6-parity.db"
    init_db(str(db_path))
    with get_session() as session:
        _seed(session, now)
        hub = build_l6_snapshot(session, sentinel_path=tmp_path / "not-paused")
    sys.path.insert(0, str(_autopilot_source()))
    from wangpo import db as autopilot_db
    from wangpo.l6_contract import dashboard_contract
    from wangpo.visuals.dashboard import build_dashboard_data
    conn = autopilot_db.connect(db_path)
    try:
        autopilot = build_dashboard_data(conn)
    finally:
        conn.close()
    assert snapshot_contract(hub) == dashboard_contract(autopilot)
    assert snapshot_contract(hub)["region_kpis"]["cn"] == {"today_sent": 1, "pending": 1}
    assert snapshot_contract(hub)["spend_today_usd"] == 0.045
    assert snapshot_contract(hub)["analytics"]["cn"]["impressions"] == 200
    assert snapshot_contract(hub)["legacy_totals"] == {"posts": 2, "impressions": 600, "engagements": 72, "clicks": 8}


def test_rsi_strategy_uses_physical_database_across_repositories(tmp_path, monkeypatch):
    monkeypatch.delenv("WANGPO_RSI_DATA_DIR", raising=False)
    monkeypatch.setenv("WANGPO_PAUSE_SENTINEL", str(tmp_path / "not-paused"))
    hub_db = (tmp_path / "hub_db").resolve()
    work_dir = tmp_path / "work_dir"
    code_root = tmp_path / "checkout"
    hub_db.mkdir()
    work_dir.mkdir()
    physical_db = hub_db / "creatorhub.db"
    linked_db = work_dir / "creatorhub.db"
    linked_db.symlink_to(physical_db)
    monkeypatch.setattr(rsi_policy, "__file__", str(code_root / "app/services/rsi_policy.py"))
    init_db(str(linked_db))
    night = datetime.now(timezone.utc).replace(microsecond=0)
    with get_session() as session:
        reviewed = nightly_review(session, now=night)
        assert reviewed["status"] == "reviewed"
        strategy = reviewed["strategy"]
        strategy_path = hub_db / "rsi" / "tomorrow_strategy.json"
        assert rsi_policy.rsi_data_dir(session) == hub_db / "rsi"
        assert strategy_path.is_file()
        assert json.loads(strategy_path.read_text(encoding="utf-8")) == strategy
        assert not (work_dir / "rsi" / "tomorrow_strategy.json").exists()
        assert not (work_dir / "data/rsi/tomorrow_strategy.json").exists()
        assert not (code_root / "data/rsi/tomorrow_strategy.json").exists()
        assert rsi_policy.rsi_state(session)["tomorrow_strategy"] == strategy
        hub = build_l6_snapshot(session, now=night, sentinel_path=tmp_path / "not-paused")
        assert hub["rsi"]["tomorrow_strategy"] == strategy

    sys.path.insert(0, str(_autopilot_source()))
    from wangpo import db as autopilot_db
    from wangpo.l6_contract import dashboard_contract
    from wangpo.rsi import morning_handoff
    from wangpo.visuals.dashboard import build_dashboard_data
    conn = autopilot_db.connect(linked_db)
    try:
        autopilot = build_dashboard_data(conn)
        available_at = datetime.fromisoformat(strategy["available_at"].replace("Z", "+00:00"))
        handoff = morning_handoff(conn, now=available_at)
    finally:
        conn.close()
    assert autopilot["rsi"]["tomorrow_strategy"] == strategy
    assert handoff["status"] == "ready"
    assert handoff["strategy_date"] == strategy["strategy_date"]
    assert handoff["policy_revision"] == strategy["policy_revision"]
    assert handoff["cooling_set"] == strategy["cooling_set"]
    assert handoff["amplification_tasks"] == strategy["amplification_tasks"]
    assert snapshot_contract(hub) == dashboard_contract(autopilot)


def test_l6_http_rendering_is_zero_script(tmp_path, monkeypatch):
    from app.main import app
    init_db(str(tmp_path / "l6-http.db"))
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with get_session() as session:
        _seed(session, now)
    monkeypatch.setenv("WANGPO_PAUSE_SENTINEL", str(tmp_path / "not-paused"))
    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await app(scope, receive, send)
    client = TestClient(loopback, base_url="http://127.0.0.1")
    response = client.get("/api/l6/report/snapshot?window_days=7&region=all")
    assert response.status_code == 200, response.text
    snapshot = response.json()
    assert len(snapshot["funnel_6layer"]) == 6
    assert snapshot["budget"]["daily_limit_usd"] == 0.5
    assert snapshot["l1_top_signals"][0]["title"] == "公开测试线索"
    assert snapshot["l4_pending_drafts"][0]["status"] == "draft"
    for fmt in ("dashboard_html", "daily_html"):
        response = client.get(f"/api/l6/report/render?format={fmt}&window_days=7")
        assert response.status_code == 200, response.text
        assert "<script" not in response.text.lower()
        assert "100vh" not in response.text
        assert ":root" not in response.text
    response = client.get("/api/l6/report/render?format=daily_md")
    assert response.status_code == 200
    assert "CN 中文赛区" in response.text and "EN 英文出海赛区" in response.text
    assert client.get("/api/l6/report/snapshot?region=invalid").status_code == 422


def test_l6_empty_snapshot_and_region_filter(tmp_path):
    init_db(str(tmp_path / "l6-empty.db"))
    with get_session() as session:
        snapshot = build_l6_snapshot(session, region="cn", sentinel_path=tmp_path / "none")
    assert snapshot["region_kpis"]["cn"]["pending"] == 0
    assert snapshot["dispatches_en"] == []
    assert snapshot["l4_pending_count"] == 0
    assert snapshot["analytics_7d"]["battle_regions"]["en"]["totals"]["impressions"] == 0
    assert "正常运行" in render_daily_markdown(snapshot)
    assert "<script" not in render_l6_html(snapshot)
