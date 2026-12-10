import asyncio
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import runtime as app_runtime
from app.config import Config
from app.db import get_session, init_db
from app.engine.publish_jobs import PublishJobMixin
from app.main import app
from app.models import (
    AccountRiskState, CommentTask, CommentWatch, ContentAsset, ContentVariant,
    DispatchJob, DouyinAccount, PublishTask, RiskEvent, WpReplyGuard,
)
from app.risk import OperationKind, RiskController
from app.api.ops_inbox import approve_inbox_item


def with_loopback_peer(application):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": ("127.0.0.1", 50000)}
        await application(scope, receive, send)
    return wrapped


@pytest.fixture
def client():
    return TestClient(with_loopback_peer(app), base_url="http://127.0.0.1")


def _cfg():
    cfg = Config()
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.mode = "conservative"
    cfg.engine.quiet_hours_enabled = False
    return cfg


def test_platform_specific_rules_custom_cap_and_cold_start(tmp_path):
    init_db(str(tmp_path / "risk-rules.db"))
    now = datetime(2026, 12, 10, 12, 0, 0)
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default"))
        session.add(DouyinAccount(id=5, platform="twitter", region="en", oauth_slot="x-en"))
        session.add(DouyinAccount(id=1, platform="douyin", region="cn"))
        session.add(DouyinAccount(id=6, platform="wechat_mp", region="cn"))
        session.add(DouyinAccount(id=10, platform="facebook", region="en", cold_start_until=now + timedelta(days=1)))
        session.commit()
        accounts = {account.id: account for account in session.exec(select(DouyinAccount)).all()}
    controller = RiskController(_cfg())
    assert controller._limits(OperationKind.PUBLISH, accounts[4], now=now) == (7200, 1, 3)
    assert controller._limits(OperationKind.PUBLISH, accounts[5], now=now) == (21600, 1, 2)
    assert controller._limits(OperationKind.PUBLISH, accounts[1], now=now) == (10800, 1, 2)
    assert controller._limits(OperationKind.PUBLISH, accounts[6], now=now) == (14400, 1, 3)
    assert controller._limits(OperationKind.PUBLISH, accounts[10], now=now) == (43200, 1, 1)

    custom = _cfg()
    custom.risk_control.mode = "custom"
    custom_controller = RiskController(custom)
    assert custom_controller._limits(OperationKind.PUBLISH, accounts[5], now=now) == (3600, 2, 5)
    with get_session() as session:
        account = session.get(DouyinAccount, 5)
        account.daily_post_cap = 1
        session.add(account)
        session.commit()
        session.refresh(account)
        accounts[5] = account
    assert custom_controller._limits(OperationKind.PUBLISH, accounts[5], now=now) == (3600, 2, 1)


def test_draft_uses_social_and_first_comment_uses_comment(tmp_path):
    init_db(str(tmp_path / "risk-draft.db"))
    now = datetime.utcnow()
    with get_session() as session:
        account = DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default")
        session.add(account)
        session.commit()
        account_id = account.id
        for index in range(3):
            session.add(RiskEvent(account_id=account_id, operation_kind="publish", outcome="success", occurred_at=now))
        session.commit()
    controller = RiskController(_cfg())
    later = now + timedelta(hours=3)
    assert controller.preflight(account_id, OperationKind.PUBLISH, now=later).allowed is False
    assert controller.preflight(account_id, OperationKind.PUBLISH, now=later, publish_action="draft").allowed is True
    assert controller.preflight(account_id, OperationKind.COMMENT, now=later).allowed is True
    controller.record_success(account_id, OperationKind.PUBLISH, now=later, publish_action="draft")
    with get_session() as session:
        latest = session.exec(select(RiskEvent).order_by(RiskEvent.id.desc())).first()
        assert latest.operation_kind == "social"


def test_publish_first_comment_watch_and_approve_cooldown(tmp_path, monkeypatch):
    init_db(str(tmp_path / "l4-publish.db"))
    monkeypatch.setattr(app_runtime, "cfg", Config())
    with get_session() as session:
        account = DouyinAccount(id=1, platform="douyin", region="cn")
        asset = ContentAsset(asset_uid="22222222-2222-4222-8222-222222222222", region="cn", content_format="short_video", pillar="build_in_public", title="公开视频", slug="public-video", vault_rel_dir="cn/short_video/public-video", raw_markdown="公开正文", content_hash="d" * 64)
        variant = ContentVariant(asset_id=1, region="cn", platform="douyin", target_format="douyin_video", title="公开视频", body="公开正文", first_comment_text="首评补充公开机制")
        session.add_all([account, asset, variant])
        session.flush()
        task = PublishTask(id=1, platform="douyin", account_id=1, media_type="video", title="公开视频", desc="公开正文", publish_action="publish", status="pending", asset_id=1, variant_id=1, dispatch_job_id=1, region="cn")
        session.add(task)
        session.flush()
        job = DispatchJob(id=1, asset_id=1, variant_id=1, account_id=1, region="cn", platform="douyin", execution_channel="hub_browser_publish", publish_task_id=1, content_hash="d" * 64, time_slot="test", idempotency_key="e" * 64, scheduled_at="2026-12-10T00:00:00Z")
        session.add(job)
        session.commit()
    engine = PublishJobMixin()
    engine.risk = RiskController(Config())
    engine._emit_publish_progress = lambda *args, **kwargs: None
    result = asyncio.run(engine._finish_publish(1, True, "https://www.douyin.com/video/123456789", "", platform="douyin"))
    assert result["ok"] is True
    with get_session() as session:
        comment = session.exec(select(CommentTask).where(CommentTask.task_kind == "first_comment")).first()
        assert comment is not None and comment.status == "pending"
        watch = session.exec(select(CommentWatch).where(CommentWatch.dispatch_job_id == 1)).first()
        assert watch.source_origin == "own_published"
        job = session.get(DispatchJob, 1)
        assert job.followup_comment_task_id == comment.id
        comment.status = "draft"
        comment.content = "AI 拟稿回复"
        session.add(comment)
        state = session.get(AccountRiskState, 1)
        state.cooldown_until = datetime.utcnow() + timedelta(hours=1)
        session.add(state)
        session.commit()
        comment_id = comment.id

    blocked = approve_inbox_item("comment", comment_id)
    assert blocked["ok"] is False and blocked["status"] == "draft"
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        state.cooldown_until = None
        state.operation_not_before = None
        state.session_rest_until = None
        state.last_write_at = None
        session.add(state)
        comment = session.get(CommentTask, comment_id)
        comment.next_allowed_at = None
        comment.scheduled_at = None
        session.add(comment)
        session.commit()
    approved = approve_inbox_item("comment", comment_id)
    assert approved["ok"] is True and approved["status"] == "pending"
    with get_session() as session:
        guard = session.get(WpReplyGuard, (1, "douyin", "123456789", "first_comment"))
        assert guard is not None and guard.reply_count == 1
        comment = session.get(CommentTask, comment_id)
        assert comment.status == "pending"
    with pytest.raises(Exception):
        approve_inbox_item("comment", comment_id)


def test_dm_rule_allows_twitter_and_requires_review(tmp_path, monkeypatch, client):
    init_db(str(tmp_path / "dm-rule.db"))
    monkeypatch.setattr(app_runtime, "browser", None)
    monkeypatch.setattr(app_runtime, "engine", None)
    monkeypatch.setattr(app_runtime, "login_tasks", {})
    monkeypatch.setenv("WANGPOHUB_DISABLE_X_SYNC", "1")
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default"))
        session.commit()
        account_id = 4
    response = client.post("/api/dm/auto-reply-rules", json={
        "account_id": account_id, "name": "公开测试", "match_mode": "all", "reply_templates": ["收到，人工复核后回复"],
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["platform"] == "twitter"
    assert data["review_before_send"] is True
