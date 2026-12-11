import pytest

from app.services.login_sessions import _login_scope_label, _login_task_state


@pytest.mark.unit
def test_login_scope_label():
    assert _login_scope_label("douyin", False) == "抖音"
    assert _login_scope_label("douyin", True) == "抖音创作者"
    assert _login_scope_label("unknown", False) == "unknown"
    assert _login_scope_label("", False) == "平台"


@pytest.mark.unit
def test_login_task_state_preserves_conflict_metadata():
    state = _login_task_state(
        status="running",
        platform="douyin",
        creator=True,
        account_id=7,
        reason="lease_conflict",
    )
    assert state == {
        "status": "running",
        "platform": "douyin",
        "creator": True,
        "account_id": 7,
        "reason": "lease_conflict",
    }
