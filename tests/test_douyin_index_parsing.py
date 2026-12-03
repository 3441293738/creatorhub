import json
from pathlib import Path

import pytest

from app.platforms.douyin.index import parse_douyin_index


@pytest.fixture
def pages():
    return json.loads(Path(__file__).with_name("fixtures").joinpath("douyin_index_live.json").read_text(encoding="utf-8"))


def test_index_overview_reads_page_period_and_displayed_metrics(pages):
    result = parse_douyin_index(pages["比熊"])
    assert result["indexed"] is True
    assert (result["search_index_avg"], result["search_index_yoy"], result["search_index_mom"]) == (
        262000, "-8.55%", "-4.51%")
    assert (result["composite_index_avg"], result["composite_index_yoy"], result["composite_index_mom"]) == (
        103000, "-2.64%", "-4.93%")
    assert result["period"] == {"start": "2026-11-01", "end": "2026-12-01"}
    assert result["trend"] == []


def test_index_associations_read_ranks_and_omit_pagination(pages):
    related = parse_douyin_index(pages["比熊"])["related"]
    words = related["related_words"]
    assert words[0] == {"rank": 1, "keyword": "比熊犬", "relevance": 100}
    assert words[3] == {"rank": 4, "keyword": "哈比熊", "relevance": 40}
    assert related["content_related_words"][0] == {"rank": 1, "keyword": "小比熊", "relevance": 100}
    assert related["related_search_terms"] == ["比熊犬"]
    assert related["rising_search_term"] == "来宝"
    growth = related["search_growth"]
    assert growth[0] == {"rank": 1, "keyword": "来宝", "growth_rate": None}
    assert growth[16] == {"rank": 17, "keyword": "免费领养", "growth_rate": "273.79%"}
    assert len(words) == len(growth) == len(related["content_related_words"]) == 20


def test_index_crowd_reads_visible_provinces_gender_and_age_summary(pages):
    crowd = parse_douyin_index(pages["比熊"])["crowd"]
    assert crowd["provinces"][0] == {"rank": 1, "province": "河南", "share": "8.56%", "tgi": 120}
    assert crowd["provinces"][-1] == {"rank": 34, "province": "澳门", "share": "0.00%", "tgi": 0}
    assert crowd["gender"] == [{"gender": "男性", "share": "35%", "tgi": 66},
                               {"gender": "女性", "share": "65%", "tgi": 140}]
    assert crowd["age"] == {"highest_share": "31-40岁", "highest_tgi": "18-23岁"}


def test_index_unindexed_page_is_a_result(pages):
    assert parse_douyin_index(pages["狗狗泪痕"]) == {"indexed": False, "trend": [], "related": {}}
