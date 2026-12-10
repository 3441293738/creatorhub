from datetime import datetime, timedelta

from sqlmodel import select

from app.api.account_works import _record_work_metrics
from app.api.analytics import analytics_asset, analytics_summary
from app.db import get_session, init_db
from app.models import AccountWork, ContentAsset, ContentVariant, DispatchJob, DouyinAccount, WorkMetricsSnapshot


def test_account_work_backfill_and_latest_snapshot_analytics(tmp_path):
    init_db(str(tmp_path / "analytics.db"))
    now = datetime.utcnow()
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default", nickname="中区号"))
        session.add(DouyinAccount(id=2, platform="xhs", region="cn", nickname="小红书号"))
        asset = ContentAsset(asset_uid="33333333-3333-4333-8333-333333333333", region="cn", content_format="short_video", pillar="build_in_public", title="公开视频", slug="public-video", vault_rel_dir="cn/short_video/public-video", raw_markdown="公开正文", content_hash="a" * 64)
        session.add(asset)
        session.flush()
        variant = ContentVariant(asset_id=asset.id, region="cn", platform="douyin", target_format="douyin_video", title="公开视频", body="公开正文")
        session.add(variant)
        session.flush()
        job = DispatchJob(asset_id=asset.id, variant_id=variant.id, account_id=4, region="cn", platform="douyin", execution_channel="hub_browser_publish", content_hash="a" * 64, time_slot="test", idempotency_key="b" * 64, scheduled_at="2026-12-10T00:00:00Z", remote_post_id="post-cn")
        session.add(job)
        session.commit()
        work = AccountWork(platform="douyin", account_id=4, item_id="post-cn", desc="公开视频", like_count=10, comment_count=2, collect_count=3, share_count=1, play_count=100)
        session.add(work)
        session.flush()
        _record_work_metrics(session, work, now)
        assert work.asset_id == asset.id and work.variant_id == variant.id and work.dispatch_job_id == job.id
        later = now + timedelta(hours=1)
        work.play_count = 130
        _record_work_metrics(session, work, later)
        session.add(WorkMetricsSnapshot(account_id=2, platform="xhs", region="cn", remote_post_id="post-xhs", reach_metric_kind="unknown", impressions=0, likes=7, comments=1, shares=0, saves=2, clicks=0, captured_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"), bucket_date=now.strftime("%Y-%m-%d")))
        session.commit()

    summary = analytics_summary(window_days=7, region="all")
    cn_account = next(row for row in summary["by_account"] if row["account_id"] == 4)
    assert cn_account["impressions"] == 130
    assert cn_account["posts"] == 1
    assert summary["by_region"][0]["impressions"] == 130
    xhs_account = next(row for row in summary["by_account"] if row["account_id"] == 2)
    assert xhs_account["engagement_rate"] is None
    assert set(summary["recommended_mix"]) == {"cn", "en"}
    assert summary["top_works"][0]["impressions"] == 130

    detail = analytics_asset(1)
    assert detail["asset"]["title"] == "公开视频"
    assert len(detail["trend"]) == 2
    assert detail["trend"][-1]["impressions"] == 130
    assert len(detail["cross_platform_matrix"]) == 1


def test_analytics_harvest_is_scheduled_only(tmp_path):
    init_db(str(tmp_path / "analytics-harvest.db"))
    from app.api.analytics import harvest_now
    result = harvest_now()
    assert result["ok"] is True
    assert result["harvested_x"] == 0
    assert result["mode"] == "scheduled"
