"""抖音作品分析的合成样本（沿用实测接口结构）和浏览器替身。"""
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode, urlsplit


HOST = "https://creator.douyin.com"
LIST_URL = f"{HOST}/creator-micro/data-center/content"
DETAIL_URL = f"{HOST}/creator-micro/work-management/work-detail/{{item_id}}?enter_from=item_data"
DETAIL_ITEM = "1000000000000000001"
SECOND_ITEM = "1000000000000000002"
NEWEST_ITEM = "1000000000000000016"
NEXT_NEWEST_ITEM = "1000000000000000015"
SUMMARY_PATH = "/web/api/creator/data/item/summarize/"

_TAB_ENDPOINTS = {
    "流量分析": ("/search/keyword", "/data/item/chapter", "/bullet/analysis/v2",
             "/item/play/source", "?analysis_type=1"),
    "跳出分析": ("?analysis_type=7",),
    "观众分析": ("&trend_type=2", "/fans/item/portrait", "/fans/item/others"),
    "评论热词": ("/item/wordCloud/",),
}


def live_sample():
    path = Path(__file__).parent / "fixtures" / "douyin_work_analytics_live.json"
    return json.loads(path.read_text(encoding="utf-8"))


def sample_responses(sample):
    return [{
        **data, "path": urlsplit(key).path,
        "item_id": data["query"].get("item_id", data["query"].get("id", "")),
    } for key, data in sample.items()]


@dataclass(eq=False)
class _BrowserRequest:
    url: str
    resource_type: str
    frame: object


class AnalyticsPage:
    def __init__(self):
        self.sample = live_sample()
        self.events = {}
        self.visits = []
        self.visit_times = []
        self.clicks = []
        self.steps = []
        self.expired = False
        self.closed = False
        self.detail_status = 200
        self.main_frame = SimpleNamespace(url="about:blank")
        self.url = self.main_frame.url
        self.late = None

    def on(self, event, callback):
        assert event not in self.events
        self.events[event] = callback

    def remove_listener(self, event, callback):
        assert self.events.pop(event) == callback

    def _request(self, url, payload, status=200, resource_type="xhr"):
        request = _BrowserRequest(url, resource_type, self.main_frame)
        self.events["request"](request)
        return SimpleNamespace(request=request, status=status, ok=status == 200,
                               json=AsyncMock(return_value=payload))

    def _emit(self, url, payload, **kwargs):
        self.events["response"](self._request(url, payload, **kwargs))

    def _emit_sample(self, key):
        data = self.sample[key]
        path = urlsplit(key).path
        query = urlencode({**data["query"], "a_bogus": "signature"})
        status = self.detail_status if key == SUMMARY_PATH else 200
        self._emit(f"{HOST}{path}?{query}", data["payload"], status=status)

    async def goto(self, url, **_kwargs):
        self.visits.append(url)
        self.visit_times.append(monotonic())
        self.steps.append("goto")
        self.item_id = urlsplit(url).path.rsplit("/", 1)[-1]
        summary_url = f"{HOST}{SUMMARY_PATH}?item_id={self.item_id}"
        if self.late is not None:
            # 旧文档在新导航提交前仍然可能发起请求。
            self._emit(summary_url, {"old_document": True})
            self.events["response"](self.late)
        self.url = f"{HOST}/login" if self.expired else url
        self.main_frame.url = self.url
        self.events["framenavigated"](self.main_frame)
        if self.expired:
            return
        if url == LIST_URL:
            for key, data in self.sample.items():
                if data["page"] == "list":
                    self._emit_sample(key)
            return
        tab_endpoints = tuple(endpoint for endpoints in _TAB_ENDPOINTS.values() for endpoint in endpoints)
        if self.item_id == DETAIL_ITEM:
            for key, data in self.sample.items():
                if data["page"] == "detail" and not key.endswith(tab_endpoints):
                    self._emit_sample(key)
        self.late = self._request(summary_url, {"status_code": 0, "previous_navigation": True})
        self._emit(summary_url, {"wrong_resource": True}, resource_type="document")
        self._emit(f"{HOST}.example{SUMMARY_PATH}?item_id={self.item_id}", {"wrong_host": True})
        self._emit(f"{HOST}{SUMMARY_PATH}?item_id=9999", {"wrong_owner": True})
        self._emit(f"{HOST}/janus/analysis?item_id={self.item_id}", {"unknown_path": True})

    def get_by_text(self, label, *, exact):
        assert exact

        async def click(**_kwargs):
            self.clicks.append(label)
            self.steps.append(label)
            if self.item_id == DETAIL_ITEM:
                for key in self.sample:
                    if key.endswith(_TAB_ENDPOINTS[label]):
                        self._emit_sample(key)

        return SimpleNamespace(first=SimpleNamespace(click=click))

    async def wait_for_timeout(self, timeout):
        assert timeout >= 2000
        self.steps.append("wait")

    async def close(self):
        self.closed = True
