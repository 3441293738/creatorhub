from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from app.config import load_config

pytestmark = pytest.mark.filterwarnings(
    "ignore:datetime.datetime.utcnow:DeprecationWarning"
)
from app.db import get_session, init_db
from app.models import AccountRiskState, DouyinAccount, RiskEvent
from app.risk import OperationKind, RiskCategory, RiskController

NOW = datetime(2026, 1, 2, 3, 0, 0)


@pytest.fixture
def risk_env(tmp_path):
    cfg = load_config(str(tmp_path / "missing.yaml"))
    init_db(str(tmp_path / "risk.db"))
    with get_session() as session:
        session.add(
            DouyinAccount(
                id=1,
                platform="douyin",
                status="active",
                proxy="",
                timezone_id="Asia/Shanghai",
            )
        )
        session.commit()
    return cfg, RiskController(cfg)


@pytest.mark.integration
def test_risk_cooldown_then_probe_only(risk_env):
    _, controller = risk_env

    decision = controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW
    )
    assert decision.category == RiskCategory.RISK
    assert decision.signal == "http_403"
    assert decision.next_allowed_at == NOW + timedelta(seconds=1800)

    denied = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=60)
    )
    assert denied.allowed is False
    assert denied.signal == "cooldown"

    assert controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=1801)
    ).allowed is True

    write_denied = controller.preflight(
        1, OperationKind.PUBLISH, now=NOW + timedelta(seconds=1801)
    )
    assert write_denied.allowed is False
    assert write_denied.signal == "probe_only"


@pytest.mark.integration
def test_risk_helper_paths(risk_env):
    from types import SimpleNamespace

    from app.risk import _resolve_timezone

    cfg, controller = risk_env
    assert _resolve_timezone("Nope/Nope") is not None

    account = SimpleNamespace(id=7, timezone_id="Asia/Shanghai")
    assert controller._account_id(7) == 7
    assert controller._account_id(None) is None
    assert controller._account_id(account) == 7
    assert controller._timezone(account).key == "Asia/Shanghai"

    assert controller._local_day_start_utc(account, NOW) == datetime(2026, 1, 1, 16, 0, 0)

    cfg.engine.quiet_hours_enabled = False
    assert controller._in_active_window(account, NOW) is True
    cfg.engine.quiet_hours_enabled = True
    cfg.engine.active_hours_start = 8
    cfg.engine.active_hours_end = 22
    assert controller._in_active_window(account, NOW) is True
    cfg.engine.active_hours_start = 22
    cfg.engine.active_hours_end = 8
    assert controller._in_active_window(account, NOW) is True

    cfg.engine.active_hours_start = 8
    cfg.engine.active_hours_end = 22
    nxt = controller._next_active_window_start_utc(account, NOW)
    assert nxt > NOW and nxt.hour == 0

    controller.update_policy(controller.policy)
    for kind in (
        OperationKind.COMMENT,
        OperationKind.SOCIAL,
        OperationKind.DM,
        OperationKind.PUBLISH,
        OperationKind.READ_HEAVY,
        OperationKind.READ_LIGHT,
    ):
        limits = controller._limits(kind)
        assert len(limits) == 3 and limits[0] >= 0

    with get_session() as session:
        assert controller._load_account(session, 1).id == 1
        assert controller._load_account(session, None) is None
        stored = session.get(DouyinAccount, 1)
        assert controller._load_account(session, stored) is stored

        kinds = [
            OperationKind.COMMENT.value,
            OperationKind.PUBLISH.value,
            OperationKind.DM.value,
            OperationKind.SOCIAL.value,
        ]
        assert controller._latest_success(session, 1, kinds) is None
        assert controller._count_successes(session, 1, kinds, NOW) == 0


@pytest.mark.integration
def test_recovery_successes_clear_risk_level(risk_env):
    _, controller = risk_env
    controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=403, now=NOW
    )

    for index in range(3):
        controller.record_success(
            1,
            OperationKind.READ_LIGHT,
            now=NOW + timedelta(seconds=1801 + index * 601),
        )

    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        assert state.risk_level == 0
        assert state.cooldown_until is None
        assert state.probe_only_until is None

    allowed = controller.preflight(
        1, OperationKind.PUBLISH, now=NOW + timedelta(seconds=1801 + 2 * 601 + 10)
    )
    assert allowed.allowed is True


@pytest.mark.integration
def test_auth_failure_marks_account_invalid(risk_env):
    _, controller = risk_env

    decision = controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=401, now=NOW
    )
    assert decision.category == RiskCategory.AUTH

    with get_session() as session:
        assert session.get(DouyinAccount, 1).status == "invalid"

    denied = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=60)
    )
    assert denied.allowed is False
    assert denied.signal == "auth_required"


@pytest.mark.integration
def test_network_failure_sets_backoff(risk_env):
    _, controller = risk_env

    decision = controller.record_failure(
        1, OperationKind.READ_LIGHT, None, status_code=500, now=NOW
    )
    assert decision.category == RiskCategory.NETWORK
    assert decision.next_allowed_at is not None
    assert decision.next_allowed_at >= NOW + timedelta(seconds=300)

    denied = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=60)
    )
    assert denied.allowed is False
    assert denied.signal == "network_backoff"


@pytest.mark.integration
def test_next_write_at_and_clear_account(risk_env):
    _, controller = risk_env
    controller.record_failure(
        1, OperationKind.PUBLISH, None, status_code=403, now=NOW
    )

    assert controller.next_write_at(1) == NOW + timedelta(seconds=1800)

    controller.clear_account(1)
    with get_session() as session:
        state = session.get(AccountRiskState, 1)
        account = session.get(DouyinAccount, 1)
        assert state.risk_level == 0
        assert state.cooldown_until is None
        assert state.manual_review_required is False
        assert account.write_paused_until is None


@pytest.mark.integration
def test_prune_events_removes_only_expired(risk_env):
    _, controller = risk_env
    with get_session() as session:
        session.add(RiskEvent(account_id=1, outcome="success",
                              occurred_at=NOW - timedelta(days=40)))
        session.add(RiskEvent(account_id=1, outcome="success", occurred_at=NOW))
        session.commit()

    assert controller.prune_events(now=NOW) == 1

    with get_session() as session:
        remaining = session.exec(select(RiskEvent)).all()
        assert len(remaining) == 1


@pytest.mark.integration
def test_manual_review_blocks_operations(risk_env):
    _, controller = risk_env
    decision = controller.record_failure(
        1,
        OperationKind.PUBLISH,
        "verification_required",
        status_code=403,
        now=NOW,
    )
    assert decision.category == RiskCategory.RISK

    with get_session() as session:
        assert session.get(AccountRiskState, 1).manual_review_required is True

    denied = controller.preflight(
        1, OperationKind.READ_LIGHT, now=NOW + timedelta(seconds=1)
    )
    assert denied.allowed is False
    assert denied.signal == "manual_review_required"

    login_denied = controller.preflight(
        1, OperationKind.LOGIN, now=NOW + timedelta(seconds=1)
    )
    assert login_denied.allowed is False
    assert login_denied.signal == "cooldown"

    controller.clear_account(1)
    assert controller.preflight(
        1, OperationKind.LOGIN, now=NOW + timedelta(seconds=2)
    ).allowed is True
