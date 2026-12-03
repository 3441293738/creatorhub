import pytest

from app.platforms.douyin.work_analytics import parse_creator_overview, parse_work_analytics, recent_item_ids

from douyin_work_analytics_fakes import (
    DETAIL_ITEM, NEWEST_ITEM, NEXT_NEWEST_ITEM, SECOND_ITEM, live_sample, sample_responses,
)


@pytest.fixture
def responses():
    return sample_responses(live_sample())


def test_parse_analytics_prefers_detail_and_uses_matching_list_entry(responses):
    work = parse_work_analytics(responses, DETAIL_ITEM)
    assert work["scalars"] == {
        "play_count": 420, "like_count": 12, "comment_count": 0, "share_count": 2,
        "collect_count": 0, "average_play_duration": 6.25,
        "two_second_bounce_rate": 0.42,
        "five_second_completion_rate": 0.23,
        "completion_rate": 0.08,
        "average_play_ratio": pytest.approx(6.25 / 51.5),
        "follower_gain": 0, "profile_visit_count": 4,
    }
    assert work["item_performance"] == {
        "title": "示例作品 1", "publish_time": "2024-01-01 00:02",
        "play_count_per_client": {"douyin_value": 405, "xigua_value": 0, "yumme_value": 5},
        "average_play_duration_per_client": {"douyin_value": 6.1,
                                             "xigua_value": 0, "yumme_value": 11.5},
    }
    second = parse_work_analytics(responses, SECOND_ITEM)
    assert second["scalars"]["play_count"] == 1800
    assert "share_count" not in second["scalars"]
    assert "audience" not in second
    assert parse_work_analytics(responses, "9999") == {}


def test_parse_retention_and_bounce_keep_both_comparison_curves(responses):
    work = parse_work_analytics(responses, DETAIL_ITEM)
    for chart, group, first, last in [
        ("retention", "current_item", 1, 0.025),
        ("retention", "similar_author", 1, 0.125),
        ("bounce", "current_item", 0.25, 0.025),
        ("bounce", "similar_author", 0.15, 0.125),
    ]:
        points = work[chart][group]
        assert len(points) == 52
        assert points[0] == {"key": "00:00", "value": first}
        assert points[-1] == {"key": "00:51", "value": last}
    assert work["retention"]["current_item"][5]["key"] == "00:05"


def test_parse_trends_sources_and_audience_from_real_paths(responses):
    work = parse_work_analytics(responses, DETAIL_ITEM)
    assert len(work["traffic_sources"]) == 5
    assert work["traffic_sources"][0] == {
        "app_id": 1128, "key": "familiar", "value": 0.05,
        "history_difference": 0.005,
    }
    trend = work["daily_trend"]
    assert set(trend["1"]) == {"view_count", "subscribe_count"}
    assert set(trend["1"]["view_count"]) == {"0", "1", "3"}
    assert trend["1"]["view_count"]["0"][0] == {"date_time": "2024-01-01 00:00:00", "value": "80.000000"}
    assert len(trend["1"]["subscribe_count"]["0"]) == 60
    assert len(trend["2"]["subscribe_count"]["0"]) == 22
    audience = work["audience"]
    assert set(audience) == {
        "gender", "age", "province", "city_level", "career", "active", "new_user",
        "audience_preference", "audience_prefer_topic", "audience_prefer_similar_authors",
        "audience_search_most_keywords",
    }
    assert audience["age"]["tgi_list"][0] == {"key": "18-23", "value": 125.5}
    assert audience["gender"]["ratio_list"][0]["key"] == "female"
    assert audience["audience_search_most_keywords"][0]["keywords"] == "示例搜索词"


def test_parse_supplemental_endpoints_handles_empty_and_non_success_payloads(responses):
    work = parse_work_analytics(responses, DETAIL_ITEM)
    assert work["search_terms"] == {"inspire_search": [], "show_from": []}
    assert work["bullet_analysis"] == {"current_item": [], "similar_author": [], "video_data": None}
    assert work["chapters"] == {"chapter_info": {}, "chapter_top_data": []}
    assert work["comment_word_cloud"] == {}
    assert "comparison" not in work


def test_recent_and_account_overview_use_list_endpoints(responses):
    assert recent_item_ids(responses, 2) == [NEWEST_ITEM, NEXT_NEWEST_ITEM]
    overview = parse_creator_overview(responses)
    assert overview["median_play_count"] == 1020.5
    assert overview["submission_count"] == 16
    assert overview["average_like_count_per_video"] == 20.25
    assert overview["bounce_rate_2s"] == 0.36
    assert overview["completion_rate_5s"] == 0.45
