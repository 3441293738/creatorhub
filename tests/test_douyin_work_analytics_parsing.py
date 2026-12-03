import json
from pathlib import Path

from app.platforms.douyin.work_analytics import parse_work_analytics


def _capture(name, page):
    path = Path(__file__).parent / "fixtures" / f"douyin_work_analytics_{name}.json"
    return {"page": page, "path": "/janus/analysis", "item_id": "",
            "payload": json.loads(path.read_text(encoding="utf-8"))}


def test_parse_analytics_prefers_detail_and_uses_matching_list_entry():
    detail = _capture("detail", "detail")
    extra = _capture("extra", "detail")
    listing = _capture("list", "list")
    detail_data, extra_data = detail["payload"]["data"], extra["payload"]["data"]
    assert parse_work_analytics([detail, extra, listing], "1001") == {
        "play_count": 1500, "completion_rate": 0.275, "five_second_completion_rate": 0.54,
        "two_second_bounce_rate": 0.31, "average_play_duration": 8.6, "like_count": 32,
        "comment_count": 0, "share_count": 12, "collect_count": 23, "follower_gain": 5,
        "profile_visit_count": 49, "retention": detail_data["playRetention"],
        "traffic_sources": detail_data["trafficSources"],
        "audience": {**detail_data["audiencePortrait"], "device": extra_data["audienceDevice"],
                     "interest": extra_data["viewerInterest"]},
        "search_terms": extra_data["searchKeywords"],
        "daily_trend": extra_data["dailyMetrics"],
    }
    assert parse_work_analytics([listing], "1002") == {"play_count": 9, "share_count": 5}
    assert parse_work_analytics([listing], "9999") == {}
