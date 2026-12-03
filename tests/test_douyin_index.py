import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlmodel import select

from app import db, douyin_index, main
from app.config import Config
from app.engine.monitor import MonitorEngine
from app.models import DouyinAccount, DouyinIndexSnapshot, RiskEvent


HOST = "https://trendinsight.oceanengine.com"


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, 17, tzinfo=timezone.utc).astimezone(tz)


class _Page:
    def __init__(self, owner):
        self.owner = owner
        self.events = {}
        self.closed = False

    def on(self, event, handler):
        self.events[event] = handler

    def remove_listener(self, event, handler):
        assert self.events.pop(event) == handler

    async def goto(self, url, **kwargs):
        self.owner.visits.append(url)
        self.url = self.owner.login_url or url
        self.keyword = parse_qs(urlsplit(url).query)["keyword"][0]
        return SimpleNamespace(status=200, ok=True)

    def emit(self, url, payload, *, kind="xhr", content_type="application/json; charset=utf-8"):
        self.events["response"](SimpleNamespace(
            url=url, request=SimpleNamespace(resource_type=kind), status=200, ok=True,
            headers={"content-type": content_type}, json=AsyncMock(return_value=payload)))

    async def wait_for_timeout(self, _timeout):
        for path, payload in self.owner.payloads[self.keyword].items():
            self.emit(HOST + path, payload, kind="fetch")
        self.emit(HOST + ".example/foreign", {"unknown": 1})
        self.emit(HOST + "/document", {"unknown": 2}, kind="document")
        self.emit(HOST + "/html", {"unknown": 3}, content_type="text/html")

    async def close(self):
        self.closed = True


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_engine", None)
    database = db.init_db(str(tmp_path / "index.db"))
    monkeypatch.setattr(douyin_index, "datetime", _Clock)
    config = Config()
    config.risk_control.read_heavy_gap_seconds = 0
    config.risk_control.operation_gap_min_seconds = 0
    config.risk_control.operation_gap_max_seconds = 0
    site = SimpleNamespace(visits=[], payloads={}, login_url="", pages=[], config=config)

    async def new_page(identity, block_media):
        assert identity == 1 and block_media is False
        assert all(page.closed for page in site.pages)
        page = _Page(site)
        site.pages.append(page)
        return page

    lock = asyncio.Lock()
    browser = SimpleNamespace(identity_for=lambda account: account.id, new_page=AsyncMock(side_effect=new_page),
                              lock_for=lambda _key: lock)
    monkeypatch.setattr(main, "cfg", config)
    monkeypatch.setattr(main, "browser", browser)
    monkeypatch.setattr(main, "engine", MonitorEngine(config, browser))
    with db.get_session() as session:
        session.add(DouyinAccount(id=1, platform="douyin"))
        session.commit()
    yield site
    database.dispose()


def _request(method, path, **kwargs):
    async def call():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                     base_url="http://127.0.0.1") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(call())


def _query(*keywords):
    return _request("POST", "/api/douyin/index/query", json={"account_id": 1, "keywords": keywords})


def _latest(keyword):
    return _request("GET", "/api/douyin/index", params={"keyword": keyword})


def _sample_payloads():
    trend = {"data": {"keyword": "咖啡&甜品", "trend": [
        {"date": "2026-11-03", "searchIndex": 999},
        {"day": 20261104, "search_index": "1,200", "compositeIndex": 10},
        {"date": "2026-12-03", "searchIndex": 0, "compositeIndex": "--"},
        {"date": "2026-12-04", "searchIndex": 999},
        {"date": "2026-12-03", "keyword": "其他词", "compositeIndex": 999},
    ], "compositeIndexTrend": [{"date": "2026-12-03", "value": 30}]}}
    related = {"data": {"relatedWords": {"items": [
        {"word": "甜品店", "relevance": 0.8, "searchVolumeChange": "-12%"},
    ]}, "relatedSearchTerms": ["拿铁", {"keyword": "咖啡教程"}]}}
    prefetch = {"date": "2026-12-02", "searchIndex": 999}
    return {
        "咖啡&甜品": {"/trend": trend, "/words": related, "/prefetch?keyword=other": prefetch},
        "茶": {"/other": ["原样保留"]},
    }


def test_index_query_parses_sequential_captures_and_keeps_raw(state):
    state.payloads = _sample_payloads()
    payloads = state.payloads["咖啡&甜品"]
    response = _query(" 咖啡&甜品 ", "茶")
    assert response.status_code == 200, response.text
    coffee, tea = response.json()["results"]
    assert state.visits == [
        HOST + "/arithmetic-index/analysis?keyword=%E5%92%96%E5%95%A1%26%E7%94%9C%E5%93%81",
        HOST + "/arithmetic-index/analysis?keyword=%E8%8C%B6",
    ]
    assert all(page.closed and not page.events for page in state.pages)
    assert coffee["search_index_avg"] == 600
    assert coffee["composite_index_avg"] == 20
    assert coffee["trend"] == [
        {"date": "2026-11-04", "search_index": 1200, "composite_index": 10},
        {"date": "2026-12-03", "search_index": 0, "composite_index": 30},
    ]
    assert coffee["related"] == {
        "related_words": [{"keyword": "甜品店", "relevance": 0.8, "search_volume_change": "-12%"}],
        "related_search_terms": ["拿铁", "咖啡教程"],
    }
    assert coffee["raw"] == [
        {"path": "/trend", "payload": payloads["/trend"]},
        {"path": "/words", "payload": payloads["/words"]},
        {"path": "/prefetch", "keyword": "other", "payload": payloads["/prefetch?keyword=other"]},
    ]
    assert tea["trend"] == [] and tea["search_index_avg"] is None
    assert tea["raw"] == [{"path": "/other", "payload": ["原样保留"]}]
    assert _latest(" 咖啡&甜品 ").json() == coffee
    with db.get_session() as session:
        events = session.exec(select(RiskEvent).order_by(RiskEvent.id)).all()
        assert [(event.operation_kind, event.outcome) for event in events] == [("read_heavy", "success")] * 2


def test_index_redirect_to_login_does_not_invalidate_douyin_account(state):
    state.login_url = "https://sso.oceanengine.com/login"
    response = _query("咖啡", "茶")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "抖音指数未登录，请在账号浏览器里登录一次 trendinsight.oceanengine.com"}
    assert len(state.visits) == 1 and state.pages[0].closed
    assert _latest("咖啡").status_code == 404
    with db.get_session() as session:
        assert session.get(DouyinAccount, 1).status == "active"
        assert session.exec(select(RiskEvent)).one().outcome == "business"


def test_index_query_rejects_more_than_ten_keywords(state):
    assert _query(*(str(index) for index in range(11))).status_code == 422
    assert state.pages == []


def test_index_latest_from_append_only_history_with_configured_url(state):
    state.config.engine.douyin_index_url = HOST + "/custom?keyword={keyword}"
    state.payloads["茶"] = {"/first": {"date": "2026-12-03", "searchIndex": 12}}
    first = _query("茶").json()["results"][0]
    state.payloads["茶"] = {"/second": {"date": "2026-12-03", "searchIndex": 22}}
    second = _query("茶").json()["results"][0]
    assert state.visits == [HOST + "/custom?keyword=%E8%8C%B6"] * 2
    assert second["queried_at"] == first["queried_at"] == "2026-12-02T17:00:00Z"
    assert _latest("茶").json() == second
    with db.get_session() as session:
        rows = session.exec(select(DouyinIndexSnapshot).order_by(DouyinIndexSnapshot.id)).all()
        assert [row.search_index_avg for row in rows] == [12, 22]


def test_index_batch_keeps_saved_words_when_later_capture_is_empty(state):
    state.payloads = {"茶": {"/trend": {"date": "2026-12-03", "searchIndex": 12}}, "咖啡": {}}
    response = _query("茶", "咖啡", "甜品")
    assert response.status_code == 400
    assert "未拦截到抖音指数 JSON" in response.json()["detail"]
    assert len(state.visits) == 2 and all(page.closed for page in state.pages)
    assert _latest("茶").json()["search_index_avg"] == 12
    assert _latest("咖啡").status_code == 404
