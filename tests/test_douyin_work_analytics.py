import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlmodel import select

import app.db as db
import app.main as main
from app.browser.douyin_auth import CREATOR_LOGIN_ERROR
from app.config import Config
from app.engine.monitor import MonitorEngine
from app.models import AccountWork, AccountWorkAnalytics, DouyinAccount, RiskEvent


HOST = "https://creator.douyin.com"
API_PATH = "/janus/analysis"


def _fixture(name):
    return json.loads((Path(__file__).parent / "fixtures" /
                       f"douyin_work_analytics_{name}.json").read_text(encoding="utf-8"))


@dataclass(eq=False)
class _BrowserRequest:
    url: str
    resource_type: str


class _Page:
    def __init__(self):
        self.events = {}
        self.visits = []
        self.visit_times = []
        self.expired = False
        self.closed = False
        self.play_count = "1500"
        self.detail_status = 200

    def on(self, event, callback):
        self.events[event] = callback

    def remove_listener(self, event, callback):
        assert self.events.pop(event) == callback

    def _request(self, url, payload, status=200, resource_type="xhr"):
        request = _BrowserRequest(url, resource_type)
        self.events["request"](request)
        response = SimpleNamespace(request=request, url=url, status=status, ok=status == 200,
                                   json=AsyncMock(return_value=payload))
        return response

    def _emit(self, path, payload, **kwargs):
        self.events["response"](self._request(HOST + path, payload, **kwargs))

    async def goto(self, url, **_kwargs):
        self.visits.append(url)
        self.visit_times.append(monotonic())
        self.url = HOST + "/login" if self.expired else url
        if self.expired:
            return
        if "detail" not in url:
            self._emit(API_PATH, _fixture("list"))
            self.late = self._request(HOST + API_PATH, {"share_count": 666})
            return
        self.events["response"](self.late)
        if url.endswith("1001"):
            detail = _fixture("detail")
            detail["data"]["metrics"]["play_count"] = self.play_count
            self._emit(API_PATH, detail, status=self.detail_status)
            self._emit(API_PATH, _fixture("extra"))
        self._emit("/data?item_id=9999", {"comment_count": 99})
        self._emit("/status?path=data", {"comment_count": 99})
        self._emit(API_PATH, {"comment_count": 99}, resource_type="document")
        wrong_host = self._request(HOST + ".example/data", {"comment_count": 99})
        self.events["response"](wrong_host)

    async def wait_for_timeout(self, _timeout):
        pass

    async def close(self):
        self.closed = True


@pytest.fixture
def app_state(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_engine", None)
    database = db.init_db(str(tmp_path / "work-analytics.db"))
    config = Config()
    config.risk_control.read_heavy_gap_seconds = 0
    config.risk_control.operation_gap_min_seconds = 0
    config.risk_control.operation_gap_max_seconds = 0
    config.risk_control.session_operation_limit = 0
    page = _Page()
    lock = asyncio.Lock()
    browser = SimpleNamespace(identity_for=lambda acc: acc.id, new_page=AsyncMock(return_value=page),
                              lock_for=lambda _key: lock)
    monitor = MonitorEngine(config, browser)
    monkeypatch.setattr(main, "cfg", config)
    monkeypatch.setattr(main, "browser", browser)
    monkeypatch.setattr(main, "engine", monitor)
    with db.get_session() as session:
        session.add(DouyinAccount(id=1, platform="douyin", status="active"))
        session.add(AccountWork(id=11, account_id=1, item_id="1001", create_time=20))
        session.add(AccountWork(id=12, account_id=1, item_id="1002", create_time=10))
        session.commit()
    yield SimpleNamespace(page=page, config=config, browser=browser)
    database.dispose()


async def _request(method, path, **kwargs):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                 base_url="http://127.0.0.1") as client:
        return await client.request(method, path, **kwargs)


def _sync(account_id=1, **kwargs):
    return asyncio.run(_request("POST", f"/api/accounts/{account_id}/works/analytics/sync", **kwargs))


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


def test_sync_upserts_and_both_get_routes_preserve_raw(app_state):
    first = _sync()
    assert first.json() == {"ok": True, "fetched": 2, "added": 2,
                            "missing_item_ids": [], "list_only_item_ids": ["1002"]}
    app_state.browser.new_page.assert_awaited_once()
    assert len(app_state.page.visits) == 3
    with db.get_session() as session:
        existing = {row.item_id: row.id for row in session.exec(select(AccountWorkAnalytics))}
    app_state.page.play_count = "1600"
    second = _sync(json={"item_ids": ["1001"]})
    assert second.json() == {"ok": True, "fetched": 1, "added": 0,
                             "missing_item_ids": [], "list_only_item_ids": []}
    response = asyncio.run(_request("GET", "/api/account-works/11/analytics"))
    work = response.json()
    assert work["play_count"] == 1600
    assert work["comment_count"] == 0
    expected = _fixture("detail")
    expected["data"]["metrics"]["play_count"] = "1600"
    assert [entry["payload"] for entry in work["raw"]] == [
        expected, _fixture("extra"), _fixture("list")]
    response = asyncio.run(_request("GET", "/api/account-works/analytics?account_id=1"))
    snapshots = response.json()
    assert snapshots["works"][0] == work
    assert snapshots["works"][1]["play_count"] == 9
    assert snapshots["works"][1]["share_count"] == 5
    assert snapshots["account_analytics"]["fans_portrait"] == _fixture("list")["data"]["fansPortrait"]
    with db.get_session() as session:
        assert {row.item_id: row.id for row in session.exec(select(AccountWorkAnalytics))} == existing


def test_detail_risk_stops_batch_and_records_heavy_read(app_state):
    app_state.page.detail_status = 429
    response = _sync(json={"recent": 2})
    assert response.status_code == 400
    assert len(app_state.page.visits) == 2
    assert app_state.page.closed
    with db.get_session() as session:
        events = session.exec(select(RiskEvent).order_by(RiskEvent.id)).all()
        assert [(event.operation_kind, event.outcome) for event in events] == [
            ("read_heavy", "success"), ("read_heavy", "risk")]


def test_recent_sync_waits_for_risk_pacing_between_navigations(app_state):
    app_state.config.risk_control.read_heavy_gap_seconds = 1
    response = _sync(json={"recent": 1})
    assert response.json()["fetched"] == 1
    listed, detailed = app_state.page.visit_times
    assert detailed - listed >= 1
    assert app_state.page.visits[-1].endswith("1001")
    app_state.browser.new_page.assert_awaited_once()
