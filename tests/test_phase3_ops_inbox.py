from datetime import datetime, timedelta
import time

from app import runtime as app_runtime
from app.api.ops_inbox import ApproveIn, approve_inbox_item
from app.config import Config
from app.db import get_session, init_db
from app.models import AccountRiskState, CommentTask, DouyinAccount, WpReplyGuard


def _configure(monkeypatch):
    cfg = Config()
    cfg.engine.quiet_hours_enabled = False
    cfg.risk_control.write_limits_enabled = True
    monkeypatch.setattr(app_runtime, "cfg", cfg)
    monkeypatch.setattr(app_runtime, "engine", None)


def test_approve_edited_comment_commits_after_independent_risk_session(tmp_path, monkeypatch):
    _configure(monkeypatch)
    init_db(str(tmp_path / "approve-edit.db"))
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default"))
        session.add(CommentTask(platform="twitter", account_id=4, aweme_id="public-fixture", content="旧回复", status="draft"))
        session.commit()
    started = time.monotonic()
    result = approve_inbox_item("comment", 1, ApproveIn(edited_text="人工改字后的公开回复"))
    assert time.monotonic() - started < 3
    assert result["ok"] is True and result["status"] == "pending"
    with get_session() as session:
        task = session.get(CommentTask, 1)
        assert task.content == "人工改字后的公开回复"
        assert task.status == "pending"
        assert session.get(WpReplyGuard, (4, "twitter", "public-fixture", "reviewed_user")).reply_count == 1


def test_cooldown_preserves_edited_draft_without_sending(tmp_path, monkeypatch):
    _configure(monkeypatch)
    init_db(str(tmp_path / "approve-cooldown.db"))
    with get_session() as session:
        session.add(DouyinAccount(id=4, platform="twitter", region="cn", oauth_slot="default"))
        session.add(AccountRiskState(account_id=4, risk_level=1, cooldown_until=datetime.utcnow() + timedelta(hours=1)))
        session.add(CommentTask(platform="twitter", account_id=4, aweme_id="public-fixture", content="旧回复", status="draft"))
        session.commit()
    result = approve_inbox_item("comment", 1, ApproveIn(edited_text="冷却期保留的人工改字"))
    assert result["ok"] is False and result["status"] == "draft"
    with get_session() as session:
        task = session.get(CommentTask, 1)
        assert task.content == "冷却期保留的人工改字"
        assert task.status == "draft"
        assert task.next_allowed_at is not None
        assert session.get(WpReplyGuard, (4, "twitter", "public-fixture", "reviewed_user")) is None
