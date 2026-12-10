from datetime import datetime
from types import SimpleNamespace

import pytest

from app.config import load_config
from app.risk import OperationKind, RiskCategory, RiskController, classify_platform_error


@pytest.fixture
def cfg(tmp_path):
    return load_config(str(tmp_path / "missing.yaml"))


@pytest.mark.unit
def test_active_modules_defaults_and_toggles(cfg):
    controller = RiskController(cfg)
    assert controller.active_modules() == [
        "cooldown", "pacing", "network_guard", "jitter",
    ]

    cfg.risk_control.write_limits_enabled = True
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.native_write_gate_enabled = True
    assert controller.active_modules() == [
        "cooldown", "write_limits", "pacing", "quiet_hours",
        "network_guard", "jitter", "native_write_gate",
    ]

    cfg.risk_control.enabled = False
    assert controller.active_modules() == ["native_write_gate"]


@pytest.mark.unit
def test_classify_platform_error_branches():
    assert classify_platform_error(ValueError("x"), 429) == (RiskCategory.RISK, "http_429")
    assert classify_platform_error(ValueError("x"), 401) == (RiskCategory.AUTH, "http_401")
    assert classify_platform_error(ValueError("x"), 407) == (RiskCategory.NETWORK, "proxy_auth")
    assert classify_platform_error(ValueError("x"), 502)[0] == RiskCategory.NETWORK
    assert classify_platform_error(ValueError("x"), 200, {}) == (
        RiskCategory.RISK,
        "ambiguous_empty_response",
    )
    assert classify_platform_error(TimeoutError("t")) == (
        RiskCategory.NETWORK,
        "network_failure",
    )
    assert classify_platform_error(ConnectionError("c"))[0] == RiskCategory.NETWORK

    ambiguous = "未拦截到响应，可能未登录/无结果"
    assert classify_platform_error(ValueError(ambiguous)) == (
        RiskCategory.BUSINESS,
        "ambiguous_browser_result",
    )
    assert classify_platform_error(ValueError("登录态已失效")) == (
        RiskCategory.AUTH,
        "auth_expired",
    )
    assert classify_platform_error(ValueError("net::ERR_PROXY_CONNECTION_FAILED"))[0] == (
        RiskCategory.NETWORK
    )
    assert classify_platform_error(ValueError("触发安全验证"))[0] == RiskCategory.RISK
    assert classify_platform_error(ValueError("verification_required:captcha")) == (
        RiskCategory.RISK,
        "verification_required",
    )
    assert classify_platform_error(ValueError("普通业务错误")) == (
        RiskCategory.BUSINESS,
        "business_error",
    )


@pytest.mark.unit
def test_classify_platform_error_explicit_fields():
    explicit = classify_platform_error(
        SimpleNamespace(category=RiskCategory.AUTH, signal="sig")
    )
    assert explicit == (RiskCategory.AUTH, "sig")
    as_string = classify_platform_error(SimpleNamespace(category="network"))
    assert as_string[0] == RiskCategory.NETWORK
    assert as_string[1] == RiskCategory.NETWORK.value
    invalid = classify_platform_error(SimpleNamespace(category="nope"))
    assert invalid == (RiskCategory.BUSINESS, RiskCategory.BUSINESS.value)
    status = classify_platform_error(SimpleNamespace(status_code=403))
    assert status == (RiskCategory.RISK, "http_403")


@pytest.mark.unit
def test_limits_custom_and_conservative(cfg):
    controller = RiskController(cfg)
    assert controller._limits(OperationKind.PUBLISH) == (3600, 2, 5)
    assert controller._limits(OperationKind.READ_LIGHT) == (8, 0, 0)
    assert controller._limits(OperationKind.LOGIN) == (0, 0, 0)

    cfg.risk_control.mode = "conservative"
    cfg.risk_control.publish_min_gap_seconds = 10
    cfg.risk_control.publish_hourly_cap = 100
    cfg.risk_control.publish_daily_cap = 1000
    assert controller._limits(OperationKind.PUBLISH) == (7200, 1, 3)


@pytest.mark.unit
def test_shared_gap_combined_caps_and_concurrency(cfg):
    controller = RiskController(cfg)
    assert controller._shared_write_gap() == 180
    assert controller._combined_action_caps() == (6, 20)
    assert controller._network_concurrency() == 1

    cfg.risk_control.network_group_concurrency = 3
    assert controller._network_concurrency() == 3

    cfg.risk_control.mode = "conservative"
    cfg.risk_control.shared_write_gap_seconds = 10
    cfg.risk_control.combined_action_hourly_cap = 100
    cfg.risk_control.combined_action_daily_cap = 1000
    assert controller._shared_write_gap() == 300
    assert controller._combined_action_caps() == (3, 10)
    assert controller._network_concurrency() == 1


@pytest.mark.unit
def test_active_window_and_next_start(cfg):
    account = SimpleNamespace(id=1, timezone_id="Asia/Shanghai")
    controller = RiskController(cfg)

    assert controller._in_active_window(account, datetime(2026, 1, 2, 16, 0)) is True

    cfg.engine.quiet_hours_enabled = True
    cfg.engine.active_hours_start = 8
    cfg.engine.active_hours_end = 24
    cfg.engine.quiet_hours_wake_jitter_minutes = 0

    assert controller._in_active_window(account, datetime(2026, 1, 2, 1, 0)) is True
    assert controller._in_active_window(account, datetime(2026, 1, 2, 15, 0)) is True
    assert controller._in_active_window(account, datetime(2026, 1, 2, 16, 0)) is False
    assert controller._next_active_window_start_utc(
        account, datetime(2026, 1, 2, 16, 0)
    ) == datetime(2026, 1, 3, 0, 0)


@pytest.mark.unit
def test_active_window_crosses_midnight(cfg):
    account = SimpleNamespace(id=1, timezone_id="Asia/Shanghai")
    controller = RiskController(cfg)
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.active_hours_start = 20
    cfg.engine.active_hours_end = 25
    cfg.engine.quiet_hours_wake_jitter_minutes = 0

    assert controller._in_active_window(account, datetime(2026, 1, 2, 13, 0)) is True
    assert controller._in_active_window(account, datetime(2026, 1, 2, 18, 0)) is False


@pytest.mark.unit
def test_circadian_offsets_are_deterministic(cfg):
    controller = RiskController(cfg)
    account = SimpleNamespace(id=1)

    assert controller._circadian_offsets_seconds(account, "2026-01-02", 0) == (0, 0)

    first = controller._circadian_offsets_seconds(account, "2026-01-02", 60)
    second = controller._circadian_offsets_seconds(account, "2026-01-02", 60)
    assert first == second
    wake, sleep = first
    assert 0 <= wake <= 3600
    assert -1800 <= sleep <= 1800


@pytest.mark.unit
@pytest.mark.parametrize(
    "error, signal, expected",
    [
        (None, "verification_required", True),
        (None, "business_error", False),
        ("账号已被停用", "risk", True),
        ("普通业务错误", "business_error", False),
    ],
)
def test_needs_manual_review(error, signal, expected):
    assert RiskController._needs_manual_review(error, signal) is expected
