"""Focused coverage for app.risk decision paths (deterministic, offline)."""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import select

from app.config import load_config

pytestmark = [
    pytest.mark.integration,
    pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning"),
]

from app.db import get_session, init_db
from app.models import (
    AccountActionTask,
    AccountRiskState,
    CommentTask,
    DouyinAccount,
    ProxyPool,
    PublishTask,
    RiskEvent,
)
from app.risk import (
    OperationKind,
    RiskCategory,
    RiskController,
    _kind_value,
    classify_platform_error,
    network_key,
)

NOW = datetime(2026, 1, 2, 3, 0, 0)


@pytest.fixture
def env(tmp_path):
    cfg = load_config(str(tmp_path / "missing.yaml"))
    init_db(str(tmp_path / "risk.db"))

    def seed(account_id: int = 1, **kwargs):
        status = kwargs.pop("status", "active")
        with get_session() as session:
            session.add(DouyinAccount(id=account_id, platform="douyin",
                                      status=status, **kwargs))
            session.commit()

    seed()
    return cfg, RiskController(cfg), seed


def _set_account(account_id: int, **values) -> None:
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        for key, value in values.items():
            setattr(account, key, value)
        session.add(account)
        session.commit()


# ─────────────── 纯函数与策略分支 ───────────────

def test_kind_value_and_network_key_branches():
    assert _kind_value(OperationKind.PUBLISH) == "publish"
    assert _kind_value("read_light") == "read_light"
    assert network_key("", "203.0.113.9").startswith("ip:")
    assert network_key("http://1.2.3.4:8080").startswith("proxy:")
    assert network_key("") == "direct"


def test_classify_platform_error_extra_branches():
    explicit_enum = classify_platform_error(
        SimpleNamespace(category=RiskCategory.AUTH, signal="sig"))
    assert explicit_enum == (RiskCategory.AUTH, "sig")
    explicit_str = classify_platform_error(SimpleNamespace(category="network"))
    assert explicit_str == (RiskCategory.NETWORK, "network")
    invalid_str = classify_platform_error(SimpleNamespace(category="nope"))
    assert invalid_str == (RiskCategory.BUSINESS, "business")
    explicit_status = classify_platform_error(SimpleNamespace(status_code=429))
    assert explicit_status == (RiskCategory.RISK, "http_429")
    explicit_status_with_arg = classify_platform_error(
        SimpleNamespace(status_code=401), 403)
    assert explicit_status_with_arg == (RiskCategory.RISK, "http_403")

    assert classify_platform_error(ValueError("x"), 407) == (
        RiskCategory.NETWORK, "proxy_auth")
    assert classify_platform_error(ValueError("x"), 200, "") == (
        RiskCategory.RISK, "ambiguous_empty_response")
    assert classify_platform_error(
        ValueError("未拦截到响应，可能未登录/无结果")
    ) == (RiskCategory.BUSINESS, "ambiguous_browser_result")
    assert classify_platform_error(ValueError("登录态已失效")) == (
        RiskCategory.AUTH, "auth_expired")
    assert classify_platform_error(ValueError("net::ERR_TIMED_OUT"))[0] == (
        RiskCategory.NETWORK)
    assert classify_platform_error(
        ValueError("verification_required:captcha")
    ) == (RiskCategory.RISK, "verification_required")


def test_active_modules_when_every_module_disabled(env):
    cfg, controller, _ = env
    cfg.risk_control.cooldown_enabled = False
    cfg.risk_control.write_limits_enabled = False
    cfg.risk_control.pacing_enabled = False
    cfg.risk_control.network_guard_enabled = False
    cfg.risk_control.jitter_enabled = False
    cfg.engine.quiet_hours_enabled = False
    cfg.engine.native_write_gate_enabled = False
    assert controller.active_modules() == []

    # Disabled policy skips all modules but can still expose the native gate flag.
    cfg.risk_control.enabled = False
    cfg.engine.native_write_gate_enabled = True
    assert controller.active_modules() == ["native_write_gate"]


def test_limits_and_caps_conservative_and_custom(env):
    cfg, controller, _ = env
    assert controller._limits(OperationKind.LOGIN) == (0, 0, 0)
    assert controller._limits(OperationKind.READ_HEAVY)[0] > 0
    assert controller._limits(OperationKind.DM) == (
        cfg.risk_control.dm_min_gap_seconds,
        cfg.risk_control.dm_hourly_cap,
        cfg.risk_control.dm_daily_cap,
    )
    assert controller._network_concurrency() == 1

    cfg.risk_control.mode = "conservative"
    cfg.risk_control.publish_min_gap_seconds = 10
    cfg.risk_control.publish_hourly_cap = 100
    cfg.risk_control.publish_daily_cap = 1000
    assert controller._limits(OperationKind.PUBLISH) == (7200, 1, 3)
    cfg.risk_control.publish_hourly_cap = 0
    cfg.risk_control.publish_daily_cap = 0
    assert controller._limits(OperationKind.PUBLISH) == (7200, 1, 3)
    cfg.risk_control.shared_write_gap_seconds = 10
    cfg.risk_control.combined_action_hourly_cap = 100
    cfg.risk_control.combined_action_daily_cap = 1000
    assert controller._shared_write_gap() == 300
    assert controller._combined_action_caps() == (3, 10)
    cfg.risk_control.combined_action_hourly_cap = 0
    cfg.risk_control.combined_action_daily_cap = 0
    assert controller._combined_action_caps() == (3, 10)
    assert controller._network_concurrency() == 1

    cfg.risk_control.mode = "custom"
    cfg.risk_control.network_group_concurrency = 2
    assert controller._network_concurrency() == 2


# ─────────────── preflight 早退与门禁 ───────────────

def test_preflight_disabled_no_account_and_missing(env):
    cfg, controller, _ = env
    cfg.risk_control.enabled = False
    assert controller.preflight(1, OperationKind.READ_LIGHT, now=NOW).allowed is True

    cfg.risk_control.enabled = True
    assert controller.preflight(None, OperationKind.READ_LIGHT, now=NOW).allowed is True
    missing = controller.preflight(999, OperationKind.READ_LIGHT, now=NOW)
    assert missing.allowed is False
    assert missing.signal == "account_missing"


def test_preflight_cooldown_module_disabled_skips_state_gates(env):
    cfg, controller, _ = env
    cfg.risk_control.cooldown_enabled = False
    decision = controller.preflight(1, OperationKind.READ_LIGHT, now=NOW)
    assert decision.allowed is True


def test_preflight_auth_probe_after_gap_and_healthy_pool(env):
    cfg, controller, seed = env
    seed(5, status="invalid")
    with get_session() as session:
        session.add(RiskEvent(
            account_id=5, outcome=RiskCategory.AUTH.value,
            operation_kind=OperationKind.READ_LIGHT.value,
            occurred_at=NOW - timedelta(minutes=30)))
        session.add(ProxyPool(
            id=7, url="http://8.8.8.8:8080", enabled=True, status="ok"))
        session.commit()
    seed(6, proxy="http://8.8.8.8:8080", proxy_status="ok", proxy_id=7)

    # Stale auth failure: the manual probe proceeds past the 15-minute gap.
    assert controller.preflight(
        5, OperationKind.READ_LIGHT, now=NOW, allow_invalid_probe=True
    ).allowed is True
    # Healthy pool row passes the proxy gate.
    assert controller.preflight(6, OperationKind.READ_LIGHT, now=NOW).allowed is True


def test_preflight_network_backoff_signal(env):
    cfg, controller, _ = env
    controller.record_failure(
        1, OperationKind.READ_LIGHT, ConnectionError("x"), now=NOW)
    denied = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=60))
    assert denied.allowed is False
    assert denied.signal == "network_backoff"
    assert denied.next_allowed_at is not None


def test_preflight_read_gap_and_probe_gap_elapsed(env):
    cfg, controller, _ = env
    controller.record_success(1, OperationKind.READ_LIGHT, now=NOW)
    # 10s exceeds the 8s read cadence, so the request proceeds.
    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=10)
    ).allowed is True

    controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=403,
        now=NOW + timedelta(seconds=20))
    later = NOW + timedelta(seconds=1821)
    controller.record_success(1, OperationKind.READ_LIGHT, now=later)
    elapsed = later + timedelta(seconds=cfg.risk_control.recovery_probe_gap_seconds)
    assert controller.preflight(1, OperationKind.READ_LIGHT, now=elapsed).allowed is True


def test_preflight_write_gaps_satisfied(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    with get_session() as session:
        session.add(AccountRiskState(
            account_id=1, last_write_at=NOW - timedelta(seconds=10000)))
        session.add(RiskEvent(
            account_id=1, operation_kind="publish", outcome="success",
            occurred_at=NOW - timedelta(seconds=10000)))
        session.commit()
    assert controller.preflight(1, OperationKind.PUBLISH, now=NOW).allowed is True


def test_preflight_invalid_account_probe_paths(env):
    cfg, controller, seed = env
    seed(2, status="invalid")

    denied = controller.preflight(2, OperationKind.READ_LIGHT, now=NOW)
    assert denied.allowed is False
    assert denied.signal == "auth_required"

    # Login is always allowed through the invalid-account gate.
    assert controller.preflight(2, OperationKind.LOGIN, now=NOW).allowed is True

    # No auth event yet: the manual probe is allowed.
    assert controller.preflight(
        2, OperationKind.READ_LIGHT, now=NOW, allow_invalid_probe=True
    ).allowed is True

    with get_session() as session:
        session.add(RiskEvent(
            account_id=2,
            outcome=RiskCategory.AUTH.value,
            operation_kind=OperationKind.READ_LIGHT.value,
            occurred_at=NOW,
        ))
        session.commit()

    blocked = controller.preflight(
        2, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=60),
        allow_invalid_probe=True,
    )
    assert blocked.allowed is False
    assert blocked.signal == "auth_probe_gap"
    assert blocked.next_allowed_at == NOW + timedelta(minutes=15)


def test_preflight_proxy_unavailable_paths(env, monkeypatch):
    from app.proxy import normalize_proxy

    cfg, controller, seed = env
    seed(2, proxy="http://1.2.3.4:8080", proxy_status="bad")
    assert controller.preflight(
        2, OperationKind.READ_LIGHT, now=NOW
    ).signal == "proxy_unavailable"

    with get_session() as session:
        session.add(ProxyPool(id=5, url="http://5.6.7.8:8080", enabled=False))
        session.commit()
    seed(3, proxy="http://5.6.7.8:8080", proxy_status="ok", proxy_id=5)
    assert controller.preflight(
        3, OperationKind.READ_LIGHT, now=NOW
    ).signal == "proxy_unavailable"

    def fake_resolve(session, raw_proxy):
        norm = normalize_proxy(raw_proxy)
        for row in session.exec(select(ProxyPool)).all():
            if normalize_proxy(row.url) == norm:
                return row
        return None

    # Avoid importing app.profiles (its browser dependencies are optional).
    monkeypatch.setitem(
        sys.modules, "app.profiles",
        SimpleNamespace(resolve_pool_proxy_row=fake_resolve),
    )
    seed(4, proxy="http://9.9.9.9:8080", proxy_status="ok")
    with get_session() as session:
        session.add(ProxyPool(id=6, url="http://9.9.9.9:8080",
                              enabled=True, status="blocked"))
        session.commit()
    assert controller.preflight(
        4, OperationKind.READ_LIGHT, now=NOW
    ).signal == "proxy_unavailable"


def test_preflight_cooldown_probe_only_and_probe_gap(env):
    cfg, controller, _ = env
    controller.record_failure(1, OperationKind.PUBLISH, None, status_code=403, now=NOW)

    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=10)
    ).signal == "cooldown"

    later = NOW + timedelta(seconds=1801)
    probe_only = controller.preflight(1, OperationKind.PUBLISH, now=later)
    assert probe_only.signal == "probe_only"
    assert probe_only.next_allowed_at == NOW + timedelta(seconds=1800)

    assert controller.preflight(1, OperationKind.READ_LIGHT, now=later).allowed is True

    controller.record_success(1, OperationKind.READ_LIGHT, now=later)
    probe_gap = controller.preflight(
        1, OperationKind.READ_LIGHT, now=later + timedelta(seconds=20)
    )
    assert probe_gap.signal == "probe_gap"
    assert probe_gap.next_allowed_at == later + timedelta(
        seconds=cfg.risk_control.recovery_probe_gap_seconds)


def test_preflight_quiet_hours_and_active_windows(env):
    cfg, controller, _ = env
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.quiet_hours_include_reads = True
    cfg.engine.active_hours_start = 8
    cfg.engine.active_hours_end = 22
    cfg.engine.quiet_hours_wake_jitter_minutes = 0

    night = datetime(2026, 1, 2, 15, 0, 0)  # 23:00 Asia/Shanghai
    read = controller.preflight(1, OperationKind.READ_LIGHT, now=night)
    assert read.signal == "quiet_hours"
    assert read.next_allowed_at == datetime(2026, 1, 3, 0, 0, 0)
    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=night, interactive_read=True
    ).allowed is True
    assert controller.preflight(1, OperationKind.PUBLISH, now=night).signal == "quiet_hours"

    # end <= start means the window is disabled (always active).
    cfg.engine.active_hours_start = 22
    cfg.engine.active_hours_end = 8
    assert controller.preflight(1, OperationKind.PUBLISH, now=night).allowed is True

    # Window crossing midnight (end > 24).
    cfg.engine.active_hours_start = 20
    cfg.engine.active_hours_end = 25
    wrapped = controller.preflight(1, OperationKind.PUBLISH, now=NOW)
    assert wrapped.signal == "quiet_hours"
    assert wrapped.next_allowed_at == datetime(2026, 1, 2, 12, 0, 0)


def test_in_active_window_with_jitter_is_deterministic(env):
    cfg, controller, _ = env
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.active_hours_start = 8
    cfg.engine.active_hours_end = 22
    cfg.engine.quiet_hours_wake_jitter_minutes = 30
    account = SimpleNamespace(id=1, timezone_id="Asia/Shanghai")
    first = controller._in_active_window(account, NOW)
    second = controller._in_active_window(account, NOW)
    assert first == second


def test_preflight_read_gap_and_interactive_read(env):
    cfg, controller, _ = env
    controller.record_success(1, OperationKind.READ_LIGHT, now=NOW)
    gap = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=2)
    )
    assert gap.signal == "kind_gap"
    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=2),
        interactive_read=True,
    ).allowed is True


def test_preflight_write_kind_gap_and_shared_gap(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    controller.record_success(1, OperationKind.PUBLISH, now=NOW)
    assert controller.preflight(
        1, OperationKind.PUBLISH, now=NOW + timedelta(seconds=10)
    ).signal == "kind_gap"
    assert controller.preflight(
        1, OperationKind.COMMENT, now=NOW + timedelta(seconds=10)
    ).signal == "shared_write_gap"


def test_preflight_hourly_cap(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.comment_min_gap_seconds = 0
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.comment_hourly_cap = 3
    with get_session() as session:
        for offset in (60, 120, 180):
            session.add(RiskEvent(
                account_id=1, operation_kind="comment", outcome="success",
                occurred_at=NOW - timedelta(seconds=offset)))
        session.commit()
    decision = controller.preflight(1, OperationKind.COMMENT, now=NOW)
    assert decision.signal == "hourly_cap"
    assert decision.next_allowed_at == NOW + timedelta(hours=1)


def test_preflight_daily_cap(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.comment_min_gap_seconds = 0
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.comment_hourly_cap = 0
    cfg.risk_control.comment_daily_cap = 2
    with get_session() as session:
        for offset in (60, 120):
            session.add(RiskEvent(
                account_id=1, operation_kind="comment", outcome="success",
                occurred_at=NOW - timedelta(seconds=offset)))
        session.commit()
    decision = controller.preflight(1, OperationKind.COMMENT, now=NOW)
    assert decision.signal == "daily_cap"
    assert decision.next_allowed_at == datetime(2026, 1, 2, 16, 0, 0)


def test_preflight_combined_action_hourly_cap(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.social_min_gap_seconds = 0
    cfg.risk_control.social_hourly_cap = 0
    cfg.risk_control.social_daily_cap = 0
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.combined_action_hourly_cap = 2
    with get_session() as session:
        for offset in (60, 120):
            session.add(RiskEvent(
                account_id=1, operation_kind="social", outcome="success",
                occurred_at=NOW - timedelta(seconds=offset)))
        session.commit()
    decision = controller.preflight(1, OperationKind.SOCIAL, now=NOW)
    assert decision.signal == "combined_hourly_cap"


def test_preflight_combined_action_daily_cap(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.social_min_gap_seconds = 0
    cfg.risk_control.social_hourly_cap = 0
    cfg.risk_control.social_daily_cap = 0
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.combined_action_hourly_cap = 0
    cfg.risk_control.combined_action_daily_cap = 1
    with get_session() as session:
        session.add(RiskEvent(
            account_id=1, operation_kind="social", outcome="success",
            occurred_at=NOW - timedelta(seconds=60)))
        session.commit()
    decision = controller.preflight(1, OperationKind.SOCIAL, now=NOW)
    assert decision.signal == "combined_daily_cap"


def test_preflight_session_rest_and_operation_pacing(env):
    cfg, controller, _ = env
    with get_session() as session:
        session.add(AccountRiskState(
            account_id=1, session_rest_until=NOW + timedelta(seconds=100)))
        session.commit()
    rest = controller.preflight(1, OperationKind.PUBLISH, now=NOW)
    assert rest.signal == "session_rest"
    assert rest.next_allowed_at == NOW + timedelta(seconds=100)

    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        state.session_rest_until = None
        state.operation_not_before = NOW + timedelta(seconds=100)
        session.add(state)
        session.commit()
    pacing = controller.preflight(1, OperationKind.PUBLISH, now=NOW)
    assert pacing.signal == "operation_pacing"
    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW, interactive_read=True
    ).allowed is True


# ─────────────── record_failure 分支 ───────────────

def test_record_failure_early_exits(env):
    cfg, controller, _ = env
    cfg.risk_control.enabled = False
    uncontrolled = controller.record_failure(
        1, OperationKind.READ_LIGHT, ValueError("普通业务错误"), now=NOW)
    assert uncontrolled.controlled is False
    assert uncontrolled.category == RiskCategory.BUSINESS

    cfg.risk_control.enabled = True
    assert controller.record_failure(
        None, OperationKind.READ_LIGHT, ValueError("x"), now=NOW).controlled
    assert controller.record_failure(
        999, OperationKind.READ_LIGHT, ValueError("x"), now=NOW).controlled


def test_record_failure_without_pacing(env):
    cfg, controller, _ = env
    cfg.risk_control.pacing_enabled = False
    controller.record_failure(1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW)
    with get_session() as session:
        assert session.get(AccountRiskState, 1).operation_not_before is None


def test_record_failure_when_cooldown_disabled(env):
    cfg, controller, _ = env
    cfg.risk_control.cooldown_enabled = False
    risk = controller.record_failure(
        1, OperationKind.PUBLISH, None, status_code=403, now=NOW)
    assert risk.category == RiskCategory.RISK
    assert risk.next_allowed_at is None
    with get_session() as session:
        assert session.get(AccountRiskState, 1).risk_level == 0

    network = controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=500, now=NOW)
    assert network.category == RiskCategory.NETWORK
    assert network.next_allowed_at is None


def test_record_failure_auth_and_business(env):
    cfg, controller, _ = env
    auth = controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=401, now=NOW)
    assert auth.category == RiskCategory.AUTH
    with get_session() as session:
        assert session.get(DouyinAccount, 1).status == "invalid"

    business = controller.record_failure(
        1, OperationKind.READ_LIGHT, ValueError("普通业务错误"), now=NOW)
    assert business.category == RiskCategory.BUSINESS


def test_record_failure_network_without_proxy_resets_counter(env):
    cfg, controller, _ = env
    controller.record_failure(1, OperationKind.READ_LIGHT, None, status_code=500, now=NOW)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.consecutive_network_failures == 0
        assert state.network_failure_key == ""


def test_record_failure_marks_shared_proxy_unavailable(env):
    cfg, controller, _ = env
    proxy = "http://7.7.7.7:8080"
    _set_account(1, proxy=proxy)
    with get_session() as session:
        session.add(ProxyPool(id=9, url=proxy, enabled=True))
        session.add(ProxyPool(id=10, url="http://7.7.7.8:8080", enabled=True))
        session.commit()

    for offset in (0, 10):
        decision = controller.record_failure(
            1, OperationKind.READ_LIGHT, ConnectionError("network down"),
            now=NOW + timedelta(seconds=offset))
        assert decision.category == RiskCategory.NETWORK
        assert decision.signal == "network_failure"

    with get_session() as session:
        assert session.get(DouyinAccount, 1).proxy_status == "bad"
        pool = session.get(ProxyPool, 9)
        assert pool.status == "bad"
        assert pool.last_checked_at == NOW + timedelta(seconds=10)


# ─────────────── 网络出口组熔断 ───────────────

def test_network_group_breaker_requires_two_accounts(env):
    cfg, controller, _ = env
    cfg.risk_control.network_group_risk_accounts = 1
    decision = controller.record_failure(
        1, OperationKind.PUBLISH, None, status_code=403, now=NOW)
    assert decision.next_allowed_at == NOW + timedelta(seconds=1800)


def test_network_group_breaker_pauses_shared_exit(env):
    cfg, controller, seed = env
    shared = "http://10.0.0.1:8080"
    _set_account(1, proxy=shared)
    seed(2, proxy=shared)
    seed(3, proxy="http://10.0.0.2:8080")  # different exit is skipped
    seed(4, proxy=shared)
    with get_session() as session:
        future = NOW + timedelta(seconds=100000)
        session.add(AccountRiskState(
            account_id=4, cooldown_until=future, probe_only_until=future))
        session.commit()

    controller.record_failure(1, OperationKind.PUBLISH, None, status_code=403, now=NOW)
    second_now = NOW + timedelta(seconds=5)
    decision = controller.record_failure(
        2, OperationKind.PUBLISH, None, status_code=403, now=second_now)
    expected = second_now + timedelta(
        seconds=cfg.risk_control.network_group_cooldown_seconds)
    assert decision.next_allowed_at == expected

    with get_session() as session:
        for account_id in (1, 2):
            state = session.get(AccountRiskState, account_id)
            assert state.risk_level == 1
            assert state.cooldown_until == expected
            assert state.probe_only_until == expected
            assert state.last_risk_at == second_now
            assert state.updated_at == second_now
            account = session.get(DouyinAccount, account_id)
            assert account.write_paused_until == expected
            assert account.write_pause_reason


# ─────────────── record_success 分支 ───────────────

def test_record_success_early_exits_and_pacing_disabled(env):
    cfg, controller, _ = env
    cfg.risk_control.enabled = False
    controller.record_success(1, OperationKind.READ_LIGHT, now=NOW)

    cfg.risk_control.enabled = True
    controller.record_success(None, OperationKind.READ_LIGHT, now=NOW)
    controller.record_success(999, OperationKind.READ_LIGHT, now=NOW)

    cfg.risk_control.pacing_enabled = False
    controller.record_success(1, OperationKind.READ_LIGHT, now=NOW)
    with get_session() as session:
        assert session.get(AccountRiskState, 1).operation_not_before is None


def test_record_success_pacing_deadlines_and_session_rest(env):
    cfg, controller, _ = env
    controller.record_success(1, OperationKind.LOGIN, now=NOW)
    controller.record_success(1, OperationKind.DOWNLOAD, now=NOW)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.operation_not_before is None
        assert state.session_operation_count == 0

    cfg.risk_control.operation_gap_min_seconds = 0
    cfg.risk_control.operation_gap_max_seconds = 0
    cfg.risk_control.session_operation_limit = 1
    controller.record_success(1, OperationKind.READ_LIGHT, now=NOW)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.operation_not_before is None
        assert state.session_operation_count == 1
        assert state.session_rest_until is not None

    # A long idle gap resets the session counter before incrementing again.
    controller.record_success(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=1000))
    with get_session() as session:
        assert session.get(AccountRiskState, 1).session_operation_count == 1


def test_record_success_clears_retry_backoff_and_marks_heavy_read(env):
    cfg, controller, _ = env
    controller.record_failure(1, OperationKind.READ_LIGHT, None, status_code=500, now=NOW)
    controller.record_success(
        1, OperationKind.READ_HEAVY, now=NOW + timedelta(seconds=400))
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.retry_not_before is None
        assert state.last_heavy_read_at == NOW + timedelta(seconds=400)


def test_record_success_gradual_recovery_multilevel(env):
    cfg, controller, _ = env
    for _ in range(2):
        controller.record_failure(
            1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW)
    with get_session() as session:
        assert session.get(AccountRiskState, 1).risk_level == 2

    base = NOW + timedelta(seconds=20000)
    for index in range(3):
        controller.record_success(
            1, OperationKind.READ_LIGHT, now=base + timedelta(seconds=index * 700))
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.risk_level == 1
        assert state.recovery_successes == 0


def test_record_success_skips_recovery_inside_probe_gap(env):
    cfg, controller, _ = env
    controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW)
    base = NOW + timedelta(seconds=1801)
    controller.record_success(1, OperationKind.READ_LIGHT, now=base)
    controller.record_success(
        1, OperationKind.READ_LIGHT, now=base + timedelta(seconds=10))
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.recovery_successes == 1
        assert state.last_recovery_at == base


def test_record_success_clears_cooldown_at_zero_risk(env):
    cfg, controller, _ = env
    controller.record_failure(1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW)
    base = NOW + timedelta(seconds=1801)
    for index in range(3):
        controller.record_success(
            1, OperationKind.READ_LIGHT, now=base + timedelta(seconds=index * 700))
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        account = session.get(DouyinAccount, 1)
        assert state.risk_level == 0
        assert state.cooldown_until is None
        assert state.probe_only_until is None
        assert account.write_paused_until is None
        assert account.write_pause_reason == ""


# ─────────────── next_write_at ───────────────

def test_next_write_at_branches(env):
    cfg, controller, _ = env
    cfg.risk_control.enabled = False
    assert controller.next_write_at(1) is None

    cfg.risk_control.enabled = True
    assert controller.next_write_at(1) is None  # no state row yet

    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.cooldown_enabled = False
    cfg.risk_control.pacing_enabled = False
    controller.record_success(1, OperationKind.PUBLISH, now=NOW)
    assert controller.next_write_at(1) == NOW + timedelta(seconds=180)


# ─────────────── legacy 成功统计 ───────────────

def test_latest_success_and_counts_include_legacy_tasks(env):
    cfg, controller, _ = env
    kinds = ["comment", "publish", "dm", "social"]
    with get_session() as session:
        session.add(CommentTask(
            account_id=1, status="done", done_at=NOW - timedelta(seconds=10)))
        session.add(PublishTask(
            account_id=1, status="done", done_at=None,
            created_at=NOW - timedelta(seconds=20)))
        session.add(AccountActionTask(
            account_id=1, status="done", action="send_dm",
            done_at=NOW - timedelta(seconds=30)))
        session.add(AccountActionTask(
            account_id=1, status="done", action="follow",
            done_at=NOW - timedelta(seconds=40)))
        session.commit()

        latest = controller._latest_success(session, 1, kinds)
        assert latest == NOW - timedelta(seconds=10)
        since = NOW - timedelta(seconds=100)
        assert controller._count_successes(session, 1, kinds, since) == 4
        assert controller._latest_success(session, 1, ["read_light"]) is None
        assert controller._count_successes(session, 1, ["read_light"], since) == 0
        # No social legacy row for another account: the social probe is skipped.
        assert controller._latest_success(session, 99, ["social"]) is None
        # No DM legacy row either: the DM probe is skipped as well.
        assert controller._latest_success(session, 99, ["dm"]) is None


def test_active_modules_all_enabled(env):
    cfg, controller, _ = env
    for name in ("cooldown_enabled", "write_limits_enabled", "pacing_enabled",
                 "network_guard_enabled", "jitter_enabled"):
        setattr(cfg.risk_control, name, True)
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.native_write_gate_enabled = True
    assert controller.active_modules() == [
        "cooldown", "write_limits", "pacing", "quiet_hours",
        "network_guard", "jitter", "native_write_gate",
    ]


def test_update_policy_and_load_account_object(env):
    cfg, controller, _ = env
    controller.update_policy(cfg.risk_control)
    with get_session() as session:
        account = session.get(DouyinAccount, 1)
    controller.record_success(account, OperationKind.READ_LIGHT, now=NOW)
    with get_session() as session:
        assert session.get(AccountRiskState, 1).last_operation_at == NOW


def test_preflight_write_limits_allow_when_under_caps(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.comment_min_gap_seconds = 0
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.comment_hourly_cap = 5
    cfg.risk_control.comment_daily_cap = 10
    with get_session() as session:
        session.add(RiskEvent(
            account_id=1, operation_kind="comment", outcome="success",
            occurred_at=NOW - timedelta(seconds=60)))
        session.commit()
    assert controller.preflight(1, OperationKind.COMMENT, now=NOW).allowed is True


def test_preflight_combined_caps_allow(env):
    cfg, controller, _ = env
    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.social_min_gap_seconds = 0
    cfg.risk_control.social_hourly_cap = 5
    cfg.risk_control.social_daily_cap = 10
    cfg.risk_control.shared_write_gap_seconds = 0
    cfg.risk_control.combined_action_hourly_cap = 10
    cfg.risk_control.combined_action_daily_cap = 10
    with get_session() as session:
        session.add(RiskEvent(
            account_id=1, operation_kind="social", outcome="success",
            occurred_at=NOW - timedelta(seconds=60)))
        session.commit()
    assert controller.preflight(1, OperationKind.SOCIAL, now=NOW).allowed is True


def test_preflight_manual_review_required(env):
    cfg, controller, _ = env
    controller.record_failure(
        1, OperationKind.PUBLISH, "verification_required", status_code=403, now=NOW)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.manual_review_required is True
        assert state.manual_review_reason
    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=1)
    ).signal == "manual_review_required"


def test_clear_account_with_and_without_state(env):
    cfg, controller, _ = env
    controller.record_failure(
        1, OperationKind.PUBLISH, "verification_required", status_code=403, now=NOW)
    controller.clear_account(1)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        account = session.get(DouyinAccount, 1)
        assert state.risk_level == 0
        assert state.manual_review_required is False
        assert account.write_paused_until is None
    # Missing state and account must not raise.
    controller.clear_account(999)


def test_prune_events_removes_only_expired(env):
    cfg, controller, _ = env
    with get_session() as session:
        session.add(RiskEvent(account_id=1, outcome="success",
                              occurred_at=NOW - timedelta(days=40)))
        session.add(RiskEvent(account_id=1, outcome="success", occurred_at=NOW))
        session.commit()
    assert controller.prune_events(now=NOW) == 1


def test_next_write_at_uses_state_deadlines(env):
    cfg, controller, _ = env
    with get_session() as session:
        session.add(AccountRiskState(
            account_id=1,
            cooldown_until=NOW + timedelta(seconds=50),
            retry_not_before=NOW + timedelta(seconds=70),
            operation_not_before=NOW + timedelta(seconds=30),
            session_rest_until=NOW + timedelta(seconds=90),
        ))
        session.commit()
    assert controller.next_write_at(1) == NOW + timedelta(seconds=90)


def test_next_write_at_skips_missing_deadlines_and_zero_gap(env):
    cfg, controller, _ = env
    with get_session() as session:
        session.add(AccountRiskState(
            account_id=1,
            cooldown_until=NOW + timedelta(seconds=50),
            retry_not_before=None,
            operation_not_before=NOW + timedelta(seconds=30),
            session_rest_until=None,
        ))
        session.commit()
    assert controller.next_write_at(1) == NOW + timedelta(seconds=50)

    cfg.risk_control.write_limits_enabled = True
    cfg.risk_control.cooldown_enabled = False
    cfg.risk_control.pacing_enabled = False
    cfg.risk_control.shared_write_gap_seconds = 0
    controller.record_success(1, OperationKind.PUBLISH, now=NOW)
    assert controller.next_write_at(1) is None


# ─────────────── network_guard ───────────────

def test_network_guard_paths(env):
    cfg, controller, _ = env
    account = SimpleNamespace(proxy="http://1.1.1.1:8080", exit_ip="")

    async def run():
        async with controller.network_guard(1) as by_id:
            assert by_id == "direct"
        async with controller.network_guard(account) as by_object:
            assert by_object.startswith("proxy:")
        async with controller.network_guard(None) as by_none:
            assert by_none == "direct"
        async with controller.network_guard(account) as again:
            assert again == by_object
        cfg.risk_control.network_guard_enabled = False
        async with controller.network_guard(1) as disabled:
            assert disabled == "disabled"
        cfg.risk_control.enabled = False
        async with controller.network_guard(1) as disabled:
            assert disabled == "disabled"

    asyncio.run(run())
