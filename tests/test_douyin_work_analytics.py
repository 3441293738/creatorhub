import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlmodel import select

import app.db as db
import app.main as main
from app.browser.douyin_auth import CREATOR_LOGIN_ERROR
from app.browser.douyin_work_analytics import capture_work_analytics_page
from app.config import Config
from app.engine.monitor import MonitorEngine
from app.models import AccountWork, AccountWorkAnalytics, DouyinAccount, RiskEvent

from douyin_work_analytics_fakes import (
    AnalyticsPage, DETAIL_ITEM, DETAIL_URL, LIST_URL, NEWEST_ITEM, NEXT_NEWEST_ITEM, SECOND_ITEM,
    SUMMARY_PATH, sample_responses,
)


@pytest.fixture
def app_state(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_engine", None)
    database = db.init_db(str(tmp_path / "work-analytics.db"))
    config = Config()
    config.risk_control.read_heavy_gap_seconds = 0
    config.risk_control.operation_gap_min_seconds = 0
    config.risk_control.operation_gap_max_seconds = 0
    config.risk_control.session_operation_limit = 0
    page = AnalyticsPage()
    lock = asyncio.Lock()
    browser = SimpleNamespace(identity_for=lambda acc: acc.id, new_page=AsyncMock(return_value=page),
                              lock_for=lambda _key: lock)
    monitor = MonitorEngine(config, browser)
    monkeypatch.setattr(main, "cfg", config)
    monkeypatch.setattr(main, "browser", browser)
    monkeypatch.setattr(main, "engine", monitor)
    with db.get_session() as session:
        session.add(DouyinAccount(id=1, platform="douyin", status="active"))
        session.add(AccountWork(id=11, account_id=1, item_id=DETAIL_ITEM, create_time=20))
        session.add(AccountWork(id=12, account_id=1, item_id=SECOND_ITEM, create_time=10))
        session.commit()
    yield SimpleNamespace(page=page, config=config, browser=browser)
    database.dispose()


async def _request(method, path, **kwargs):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                 base_url="http://127.0.0.1") as client:
        return await client.request(method, path, **kwargs)


def _sync(account_id=1, **kwargs):
    return asyncio.run(_request("POST", f"/api/accounts/{account_id}/works/analytics/sync", **kwargs))


def test_capture_clicks_four_tabs_and_only_reads_current_navigation():
    page = AnalyticsPage()
    url = DETAIL_URL.format(item_id=DETAIL_ITEM)
    first, first_error = asyncio.run(capture_work_analytics_page(page, url, DETAIL_ITEM))
    second, second_error = asyncio.run(capture_work_analytics_page(page, url, DETAIL_ITEM))
    tabs = ["流量分析", "跳出分析", "观众分析", "评论热词"]

    assert first_error == second_error == ""
    assert page.clicks == tabs + tabs
    steps = ["goto", "wait", *[step for tab in tabs for step in (tab, "wait")]]
    assert page.steps == steps + steps
    expected = [response for response in sample_responses(page.sample) if response["page"] == "detail"]
    assert first == second == expected
    assert page.events == {}


def test_sync_rejects_missing_account_without_opening_page(app_state):
    response = _sync(999)
    assert response.status_code == 404
    assert response.json() == {"detail": "账号不存在"}
    app_state.browser.new_page.assert_not_awaited()


def test_sync_reports_creator_login_expiry(app_state):
    app_state.page.expired = True
    response = _sync()
    assert response.status_code == 400
    assert response.json() == {"detail": CREATOR_LOGIN_ERROR}
    assert app_state.page.closed
    with db.get_session() as session:
        assert session.exec(select(RiskEvent)).one().outcome == "auth"
        assert session.exec(select(AccountWorkAnalytics)).all() == []


def test_sync_reports_expired_creator_api_before_clicking_tabs(app_state):
    app_state.page.sample[SUMMARY_PATH]["payload"] = {"status_code": 10001, "status_msg": "请先登录"}
    response = _sync(json={"item_ids": [DETAIL_ITEM]})
    assert response.status_code == 400
    assert response.json() == {"detail": CREATOR_LOGIN_ERROR}
    assert app_state.page.clicks == []


def test_sync_upserts_and_both_get_routes_preserve_raw(app_state):
    first = _sync()
    assert first.json() == {"ok": True, "fetched": 2, "added": 2,
                            "missing_item_ids": [], "list_only_item_ids": [SECOND_ITEM]}
    app_state.browser.new_page.assert_awaited_once()
    assert app_state.page.visits == [LIST_URL, DETAIL_URL.format(item_id=DETAIL_ITEM),
                                     DETAIL_URL.format(item_id=SECOND_ITEM)]
    with db.get_session() as session:
        existing = {row.item_id: row.id for row in session.exec(select(AccountWorkAnalytics))}
    app_state.page.sample[SUMMARY_PATH]["payload"]["item_list"][0]["statistics"]["play_count"] = 1600
    second = _sync(json={"item_ids": [DETAIL_ITEM]})
    assert second.json() == {"ok": True, "fetched": 1, "added": 0,
                             "missing_item_ids": [], "list_only_item_ids": []}

    work = asyncio.run(_request("GET", "/api/account-works/11/analytics")).json()
    assert work["play_count"] == work["scalars"]["play_count"] == 1600
    assert work["comment_count"] == 0
    assert len(work["retention"]["current_item"]) == 52
    assert work["bounce"]["current_item"][0] == {"key": "00:00", "value": 0.25}
    assert work["comment_word_cloud"] == {}
    captured = sample_responses(app_state.page.sample)
    performance = next(row for row in captured if "items" in row["payload"])
    assert work["raw"] == [row for row in captured if row["page"] == "detail"] + [performance]
    snapshots = asyncio.run(_request("GET", "/api/account-works/analytics?account_id=1")).json()
    assert snapshots["works"][0] == work
    assert snapshots["works"][1]["play_count"] == 1800
    assert snapshots["works"][1]["share_count"] is None
    assert snapshots["account_analytics"]["overview"]["median_play_count"] == 1020.5
    assert snapshots["account_analytics"]["raw"] == [row for row in captured if row["page"] == "list"]
    with db.get_session() as session:
        assert {row.item_id: row.id for row in session.exec(select(AccountWorkAnalytics))} == existing


def test_detail_risk_stops_batch_and_records_heavy_read(app_state):
    listing = next(row["payload"]["items"] for row in app_state.page.sample.values()
                   if "items" in row["payload"])
    listing[0]["publish_time"] = "2024-02-01 00:02"
    app_state.page.detail_status = 429
    response = _sync(json={"recent": 2})
    assert response.status_code == 400
    assert app_state.page.visits == [LIST_URL, DETAIL_URL.format(item_id=DETAIL_ITEM)]
    assert app_state.page.clicks == []
    assert app_state.page.closed
    with db.get_session() as session:
        events = session.exec(select(RiskEvent).order_by(RiskEvent.id)).all()
        assert [(event.operation_kind, event.outcome) for event in events] == [
            ("read_heavy", "success"), ("read_heavy", "risk")]


def test_recent_sync_reads_platform_order_and_keeps_risk_pacing(app_state):
    app_state.config.risk_control.read_heavy_gap_seconds = 1
    response = _sync(json={"recent": 2})
    assert response.json() == {"ok": True, "fetched": 2, "added": 2, "missing_item_ids": [],
                               "list_only_item_ids": [NEWEST_ITEM, NEXT_NEWEST_ITEM]}
    listed, first, second = app_state.page.visit_times
    assert first - listed >= 1
    assert second - first >= 1
    assert app_state.page.visits == [LIST_URL, DETAIL_URL.format(item_id=NEWEST_ITEM),
                                     DETAIL_URL.format(item_id=NEXT_NEWEST_ITEM)]
    app_state.browser.new_page.assert_awaited_once()
    snapshots = asyncio.run(_request("GET", "/api/account-works/analytics?account_id=1")).json()
    assert [(work["item_id"], work["work_id"], work["play_count"]) for work in snapshots["works"]] == [
        (NEWEST_ITEM, None, 950), (NEXT_NEWEST_ITEM, None, 350)]
