from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session, init_db
from app.models import AccountStatSnapshot, ContentAsset, ContentVariant, ConversionEvent, DispatchJob, DouyinAccount, WorkMetricsSnapshot, WpApiSpendLedger
from app.services.growth_core import add_utm, boost_mix, growth_snapshot, utc_now


def client():
    from app.main import app
    async def loopback(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await app(scope, receive, send)
    return TestClient(loopback, base_url="http://127.0.0.1")


def seed(tmp_path):
    init_db(str(tmp_path / "growth.db"))
    now = utc_now().replace(microsecond=0)
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default", nickname="cn-public"))
        session.add(DouyinAccount(id=5, platform="twitter", region="en", oauth_slot="x-en", nickname="en-public"))
        asset = ContentAsset(asset_uid="abcdef01-2345-4678-9abc-def012345678", region="en", content_format="short_text", pillar="product", title="Public test product", slug="public-test", vault_rel_dir="en/short_text/test", content_hash="a" * 64)
        session.add(asset)
        session.flush()
        variant = ContentVariant(asset_id=asset.id, region="en", platform="twitter", target_format="x_post", body="public", first_comment_text="Try https://example.com/download?lang=en#intro")
        session.add(variant)
        session.flush()
        job = DispatchJob(asset_id=asset.id, variant_id=variant.id, account_id=5, region="en", platform="twitter", execution_channel="x_oauth_api", x_oauth_slot="x-en", content_hash="a" * 64, time_slot="test-slot", idempotency_key="b" * 64, scheduled_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"))
        session.add(job)
        session.flush()
        for account_id, first, last in ((4, 100, 120), (5, 200, 180)):
            for captured, followers in ((now - timedelta(days=2), first), (now, last)):
                session.add(WorkMetricsSnapshot(account_id=account_id, platform="twitter", region="cn" if account_id == 4 else "en", remote_post_id=f"post-{account_id}", asset_id=asset.id if account_id == 5 else None, pillar="product", content_format="short_text", follower_count=followers, impressions=100, likes=10, captured_at=captured.strftime("%Y-%m-%dT%H:%M:%SZ"), bucket_date=captured.strftime("%Y-%m-%d")))
        session.add(AccountStatSnapshot(account_id=4, platform="twitter", follower_count=119, created_at=now - timedelta(days=1)))
        session.add(WpApiSpendLedger(provider="x", action="x_post", cost_usd=10, account_id=5, dispatch_job_id=job.id, created_at=now.strftime("%Y-%m-%dT%H:%M:%SZ")))
        session.commit()
        return {"id": asset.id, "asset_uid": asset.asset_uid}, {"id": variant.id}, {"id": job.id}


def test_goal_baselines_are_idempotent_and_editable(tmp_path):
    seed(tmp_path)
    init_db(str(tmp_path / "growth.db"))
    api = client()
    response = api.get("/api/l5/goals?active_only=true")
    assert response.status_code == 200, response.text
    goals = response.json()["items"]
    assert {item["period_label"] for item in goals} == {"30d-cn-baseline", "30d-en-baseline"}
    en = next(item for item in goals if item["region"] == "en")
    en.update({"revenue_usd_target": 290, "min_roi_target": 8})
    response = api.put(f"/api/l5/goals/{en['id']}", json=en)
    assert response.status_code == 200, response.text
    assert response.json()["revenue_usd_target"] == 290
    assert api.get("/api/l5/goals").json()["total"] == 2


def test_utm_preserves_query_fragment_and_isolated_batch_followup(tmp_path):
    asset, variant, job = seed(tmp_path)
    url = add_utm("https://example.com/download?lang=en&utm_source=old#intro", asset_uid=asset["asset_uid"], job_id=job["id"], platform="twitter", region="en", content_format="short_text")
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    assert query == {"lang": ["en"], "utm_source": ["twitter_en"], "utm_medium": ["short_text"], "utm_campaign": ["abcdef01"], "utm_content": [f"job_{job['id']}"]}
    assert parsed.fragment == "intro"
    api = client()
    response = api.post("/api/l3/dispatch/utm-link", json={"url": "https://example.com/a", "asset_id": asset["id"], "dispatch_job_id": job["id"], "platform": "twitter", "region": "en", "content_format": "short_text"})
    assert response.status_code == 200
    response = api.post("/api/l3/dispatch/batch", json={"asset_id": asset["id"], "auto_utm": True, "targets": [{"variant_id": variant["id"], "account_id": 5, "scheduled_at": (utc_now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}]})
    assert response.status_code == 200, response.text
    with get_session() as session:
        original = session.get(ContentVariant, variant["id"])
        derived = session.get(ContentVariant, response.json()["created_jobs"][0]["variant_id"])
        assert "utm_source" not in original.first_comment_text
        assert f"utm_content=job_{response.json()['created_jobs'][0]['id']}" in derived.first_comment_text
        assert derived.id != original.id


def test_conversion_ingest_dlp_dedup_attribution_and_roi(tmp_path):
    asset, variant, job = seed(tmp_path)
    api = client()
    events = [
        {"dedup_key": "public-event-1", "product_code": "cleannest", "event_kind": "purchase", "utm_campaign": "abcdef01", "utm_content": f"job_{job['id']}", "gross_usd": 100, "net_usd": 100, "external_ref": "abcdef0123456789"},
        {"dedup_key": "public-event-2", "product_code": "cleannest", "event_kind": "refund", "utm_campaign": "abcdef01", "utm_content": f"job_{job['id']}", "gross_usd": 20, "net_usd": 20},
        {"dedup_key": "private-event", "product_code": "cleannest", "event_kind": "purchase", "external_ref": "buyer@example.com"},
        {"dedup_key": "public-event-3", "product_code": "cleannest", "event_kind": "landing_click", "utm_content": f"job_{job['id']}"},
    ]
    response = api.post("/api/l5/conversions/ingest", json={"events": events})
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["created"], result["rejected_pii_or_dlp"]) == (3, 1)
    response = api.post("/api/l5/conversions/ingest", json={"events": events[:1]})
    assert response.json()["skipped_duplicate"] == 1
    assert api.post("/api/l5/conversions/ingest", json={"events": [{"dedup_key": "x", "product_code": "cleannest", "event_kind": "purchase", "buyer_email": "person@example.com"}]}).status_code == 422
    with get_session() as session:
        rows = session.exec(select(ConversionEvent)).all()
        assert len(rows) == 3
        assert all(row.account_id == 5 and row.asset_id == asset["id"] for row in rows)
        assert next(row for row in rows if row.event_kind == "refund").net_usd == -20
        growth = growth_snapshot(session.connection().connection)
    assert growth["roi_summary"]["net_revenue_usd"] == 80
    assert growth["roi_summary"]["direct_spend_usd"] == 10
    assert growth["roi_summary"]["roi_display"] == "8.00x"
    assert growth["by_region"]["cn"]["roi_summary"]["roi_display"] == "0.00x"
    assert growth["conversion_funnel"]["landing_click"] == 1
    assert growth["top_roi_works"][0]["asset_id"] == asset["id"]
    assert api.get("/api/l5/conversions?event_kind=purchase&region=en").json()["total"] == 1


def test_net_followers_single_snapshot_and_natural_roi(tmp_path):
    asset, _, _ = seed(tmp_path)
    with get_session() as session:
        growth = growth_snapshot(session.connection().connection)
        assert growth["by_region"]["cn"]["followers_gained"] == 20
        assert growth["by_region"]["en"]["followers_gained"] == -20
        assert growth["followers_gained"] == 0
        for spend in session.exec(select(WpApiSpendLedger)).all():
            session.delete(spend)
        session.add(ConversionEvent(dedup_key="organic", product_code="cleannest", event_kind="purchase", asset_id=asset["id"], region="en", net_usd=5, gross_usd=5))
        session.commit()
        natural = growth_snapshot(session.connection().connection)
        assert natural["by_region"]["en"]["roi_summary"]["roi_display"] == "∞ (自然流)"
    init_db(str(tmp_path / "single.db"))
    with get_session() as session:
        session.add(DouyinAccount(id=1, platform="xhs", region="cn"))
        session.add(WorkMetricsSnapshot(account_id=1, platform="xhs", region="cn", remote_post_id="one", follower_count=100, captured_at=utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"), bucket_date="2026-12-10"))
        session.commit()
        assert growth_snapshot(session.connection().connection)["followers_gained"] == 0


def test_no_conversion_keeps_original_mix_and_growth_enriches_snapshot(tmp_path):
    seed(tmp_path)
    weights, slots = {"audit": 0.4, "build_in_public": 0.4, "product": 0.2}, {"audit": 2, "build_in_public": 2, "product": 1}
    empty = {key: {"net_revenue_usd": 0, "conversions": 0, "attributed_followers": 0} for key in weights}
    assert boost_mix(weights, slots, empty) == (weights, slots)
    changed, _ = boost_mix(weights, slots, {**empty, "product": {"net_revenue_usd": 100, "conversions": 1, "attributed_followers": 10}})
    assert changed != weights
    api = client()
    response = api.get("/api/l5/analytics/summary?window_days=7")
    assert response.status_code == 200, response.text
    assert len(response.json()["goals_progress"]) == 2
    response = api.get("/api/l6/report/snapshot")
    assert response.status_code == 200, response.text
    assert response.json()["growth"]["followers_gained"] == 0
    assert "ROI" in api.get("/api/l6/report/render?format=daily_md").text
