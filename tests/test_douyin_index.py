import asyncio
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlmodel import select

from app import db, douyin_index, main
from app.browser.douyin_auth import CREATOR_LOGIN_ERROR
from app.config import Config
from app.engine.monitor import MonitorEngine
from app.models import DouyinAccount, DouyinIndexSnapshot, RiskEvent


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, 17, tzinfo=timezone.utc).astimezone(tz)


class _Page:
    def __init__(self, owner):
        self.owner = owner
        self.closed = False
        self.viewport = None

    async def set_viewport_size(self, size):
        self.viewport = size

    async def goto(self, url, **kwargs):
        self.owner.visits.append(url)
        self.url = self.owner.login_url or url
        query = parse_qs(urlsplit(url).query)
        self.keyword = query["keyword"][0]
        self.tab = {"": "总览", "correlation": "关联分析", "crowd": "人群分析"}[query.get("tab", [""])[0]]
        self.content, self.growth = False, False
        self.notice = self.owner.notice and self.tab == "总览"
        self.text = "「巨量算数」已升级为「抖音指数」" if self.notice else ""
        return SimpleNamespace(status=200, ok=True)

    def get_by_role(self, role, *, name, exact):
        assert (role, name, exact) == ("button", "确认", True)
        return SimpleNamespace(is_visible=AsyncMock(return_value=self.notice),
                               click=AsyncMock(side_effect=self._dismiss_notice))

    async def _dismiss_notice(self, **kwargs):
        assert self.notice
        self.notice = self.owner.notice = False
        self.text = ""
        self.owner.actions.append("确认")

    def get_by_text(self, label, *, exact):
        assert exact and self.tab == "关联分析"
        return SimpleNamespace(first=SimpleNamespace(click=AsyncMock(side_effect=lambda **_: self._click(label))))

    def _click(self, label):
        self.owner.actions.append(label)
        if label == "内容关联词":
            self.content = True
        else:
            self.growth = label == "按涨幅"

    async def wait_for_function(self, _expression, *, arg, timeout, polling="raf"):
        pattern = re.compile(arg["pattern"], re.M)
        previous = pattern.search(arg["previous"])
        ready = pattern.search(self.text)
        if ready and (previous is None or ready[0] != previous[0]):
            return
        tab = self.tab + ("/内容关联词" if self.content else "") + ("/按涨幅" if self.growth else "")
        self.text = self.owner.texts[self.keyword].get(tab, "")
        ready = pattern.search(self.text)
        if not ready or (previous and ready[0] == previous[0]):
            raise TimeoutError("等待指数页文字")

    def locator(self, selector):
        assert selector == "body" and not self.notice
        return SimpleNamespace(inner_text=AsyncMock(return_value=self.text))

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
    sample = json.loads(Path(__file__).with_name("fixtures").joinpath("douyin_index_live.json").read_text(encoding="utf-8"))
    texts = {keyword: {part["tab"]: part["text"] for part in parts} for keyword, parts in sample.items()}
    texts["比熊"]["关联分析/内容关联词/按涨幅"] = "关联词排名\n按关联度\n按涨幅\n宠物\n20%\n1"
    site = SimpleNamespace(visits=[], actions=[], texts=texts, notice=False, login_url="", pages=[])

    async def new_page(identity, block_media):
        assert identity == 1 and block_media is False
        assert all(page.closed for page in site.pages)
        page = _Page(site)
        site.pages.append(page)
        return page

    lock = asyncio.Lock()
    browser = SimpleNamespace(identity_for=lambda account: account.id, new_page=new_page, lock_for=lambda _key: lock)
    engine = MonitorEngine(config, browser)
    site.read = AsyncMock(wraps=engine.guarded_read_pair)
    monkeypatch.setattr(engine, "guarded_read_pair", site.read)
    monkeypatch.setattr(main, "cfg", config)
    monkeypatch.setattr(main, "browser", browser)
    monkeypatch.setattr(main, "engine", engine)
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


def test_index_query_reads_tabs_after_notice_and_preserves_raw(state):
    state.notice = True
    response = _query(" 比熊 ", "狗狗泪痕")
    assert response.status_code == 200, response.text
    bichon, unindexed = response.json()["results"]
    root = "https://creator.douyin.com/creator-micro/creator-count/arithmetic-index/analysis?source=creator"
    overview = root + "&keyword=%E6%AF%94%E7%86%8A&appName=aweme"
    assert state.visits == [overview, overview + "&tab=correlation", overview + "&tab=crowd",
                            root + "&keyword=%E7%8B%97%E7%8B%97%E6%B3%AA%E7%97%95&appName=aweme"]
    assert state.actions == ["确认", "按涨幅", "内容关联词", "按关联度", "按涨幅"]
    assert [call.kwargs["wait_for_pacing"] for call in state.read.await_args_list] == [True, True]
    assert all(page.closed for page in state.pages)
    assert bichon["indexed"] is True and bichon["search_index_avg"] == 262000
    assert bichon["related"]["content_growth"] == [{"rank": 1, "keyword": "宠物", "growth_rate": "20%"}]
    assert {part["tab"]: part["text"] for part in bichon["raw"]} == state.texts["比熊"]
    assert unindexed["indexed"] is False and len(unindexed["raw"]) == 1
    assert _latest(" 比熊 ").json() == bichon
    assert _latest("狗狗泪痕").json() == unindexed
    with db.get_session() as session:
        events = session.exec(select(RiskEvent).order_by(RiskEvent.id)).all()
        assert [(event.operation_kind, event.outcome) for event in events] == [("read_heavy", "success")] * 2


def test_index_redirect_to_creator_login_invalidates_account(state):
    state.login_url = "https://creator.douyin.com/creator-micro/login"
    response = _query("比熊", "狗狗泪痕")
    assert response.status_code == 400 and response.json() == {"detail": CREATOR_LOGIN_ERROR}
    assert len(state.visits) == 1 and state.pages[0].closed
    assert _latest("比熊").status_code == 404
    with db.get_session() as session:
        assert session.get(DouyinAccount, 1).status == "invalid"
        assert session.exec(select(RiskEvent)).one().outcome == "auth"


def test_index_query_rejects_more_than_ten_keywords(state):
    assert _query(*(str(index) for index in range(11))).status_code == 422
    assert state.pages == []


def test_index_latest_from_append_only_history(state):
    state.texts["比熊&宠物"] = state.texts["比熊"].copy()
    texts = state.texts["比熊&宠物"]
    first = _query("比熊&宠物").json()["results"][0]
    texts["总览"] = texts["总览"].replace("26.2万", "30.1万")
    second = _query("比熊&宠物").json()["results"][0]
    assert all("keyword=%E6%AF%94%E7%86%8A%26%E5%AE%A0%E7%89%A9&" in url for url in state.visits)
    assert second["queried_at"] == first["queried_at"] == "2026-12-02T17:00:00Z"
    assert _latest("比熊&宠物").json() == second
    with db.get_session() as session:
        rows = session.exec(select(DouyinIndexSnapshot).order_by(DouyinIndexSnapshot.id)).all()
        assert [row.search_index_avg for row in rows] == [262000, 301000]


def test_index_batch_keeps_saved_words_when_later_page_does_not_render(state):
    state.texts["加载失败"] = {}
    response = _query("狗狗泪痕", "加载失败", "比熊")
    assert response.status_code == 400 and "等待指数页文字" in response.json()["detail"]
    assert len(state.visits) == 2 and all(page.closed for page in state.pages)
    assert _latest("狗狗泪痕").json()["indexed"] is False
    assert _latest("加载失败").status_code == 404


def test_index_latest_reads_a_snapshot_saved_before_the_schema_change(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_engine", None)
    path = tmp_path / "legacy-index.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript("""
            CREATE TABLE douyinindexsnapshot (
                id INTEGER PRIMARY KEY, keyword TEXT, account_id INTEGER, queried_at DATETIME,
                search_index_avg FLOAT, composite_index_avg FLOAT, trend JSON, related JSON, raw_json JSON
            );
            INSERT INTO douyinindexsnapshot VALUES (
                1, '比熊', 1, '2026-12-02 17:00:00', 42, 12, '[{"search_index": 42}]', '{}', '[]'
            );
        """)
    database = db.init_db(str(path))
    result = _latest("比熊").json()
    database.dispose()
    assert result["indexed"] is result["period"] is result["crowd"] is None
    assert result["search_index_avg"] == 42 and result["trend"] == [{"search_index": 42}]
