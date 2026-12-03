"""按创作者中心的真实响应路径解析作品与账号分析。"""
from __future__ import annotations

from math import isfinite
from typing import TypedDict


class AnalyticsResponse(TypedDict):
    page: str
    path: str
    item_id: str
    query: dict[str, str]
    payload: dict


_JANUS = "/janus/douyin/creator"
PERFORMANCE = f"{_JANUS}/data/item_analysis/item_performance"
OVERVIEW = f"{_JANUS}/data/item_analysis/overview"
SUMMARY = "/web/api/creator/data/item/summarize/"
TREND = f"{_JANUS}/data/item_analysis/metrics_trend"
COMPARE = f"{_JANUS}/data/diagnose/item_compare"
PLAY_SOURCE = f"{_JANUS}/data/item/play/source"
REALTIME = f"{_JANUS}/data/realtime/analysis/data_center"
KEYWORD = f"{_JANUS}/data/item_analysis/search/keyword"
BULLET = f"{_JANUS}/bff/data/bullet/analysis/v2"
CHAPTER = f"{_JANUS}/data/item/chapter"
PORTRAIT = f"{_JANUS}/data/fans/item/portrait"
PREFERENCES = f"{_JANUS}/data/fans/item/others"
WORD_CLOUD = "/aweme/v1/creator/data/item/wordCloud/"

_LIST_RATES = {"average_play_duration": "average_play_duration",
               "bounce_rate_2s": "two_second_bounce_rate",
               "completion_rate_5s": "five_second_completion_rate"}
_COUNTS = {"play_count": "play_count", "digg_count": "like_count", "comment_count": "comment_count",
           "share_count": "share_count", "collect_count": "collect_count"}
_SUMMARY_COUNTS = {"new_fans_count": "follower_gain", "home_page_view_count": "profile_visit_count"}
_SUMMARY_RATES = {"play_avg_time": "average_play_duration", "play_finish_ratio": "completion_rate"}
SCALAR_FIELDS = tuple(dict.fromkeys((
    *_COUNTS.values(), *_LIST_RATES.values(), *_SUMMARY_COUNTS.values(), *_SUMMARY_RATES.values(),
    "average_play_ratio",
)))

_DETAIL_FIELDS = {
    PLAY_SOURCE: ("traffic_sources", {"play_source": list}),
    KEYWORD: ("search_terms", {"show_from": list, "inspire_search": list}),
    PORTRAIT: ("audience", {"gender": dict, "age": dict, "province": dict, "city_level": dict,
                            "career": list, "active": list, "new_user": list}),
    PREFERENCES: ("audience", {"audience_preference": dict, "audience_prefer_topic": list,
                               "audience_prefer_similar_authors": list,
                               "audience_search_most_keywords": list}),
    COMPARE: ("comparison", {"compare_item_ids": list, "item": dict, "metrics": list,
                             "punish_info": dict, "selected_metrics": list, "view_count_metric": dict}),
    BULLET: ("bullet_analysis", {"current_item": list, "similar_author": list,
                                  "video_data": (dict, type(None))}),
    CHAPTER: ("chapters", {"chapter_info": dict, "chapter_top_data": list}),
}
LIST_PATHS = {PERFORMANCE, OVERVIEW, f"{_JANUS}/data/item_analysis/involved_vertical"}
DETAIL_PATHS = {*_DETAIL_FIELDS, SUMMARY, TREND, REALTIME, WORD_CLOUD}


def successful(response: AnalyticsResponse) -> bool:
    payload = response["payload"]
    status = payload.get("status_code")
    # 弹幕分析的实际响应直接返回数据，没有通用状态字段。
    return type(status) is int and status == 0 or (
        response["path"] == BULLET and "status_code" not in payload)


def _object_rows(value) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _listed_items(responses: list[AnalyticsResponse]) -> list[dict]:
    for response in reversed(responses):
        if response["path"] == PERFORMANCE and response["page"] == "list" and successful(response):
            return _object_rows(response["payload"].get("items"))
    return []


def recent_item_ids(responses: list[AnalyticsResponse], limit: int) -> list[str]:
    rows = [item for item in _listed_items(responses)
            if isinstance(item.get("publish_time"), str) and isinstance(item.get("item_id"), str)]
    # 页面时间的固定格式可直接按字符串排序。
    recent = sorted(rows, key=lambda item: item["publish_time"], reverse=True)
    return list(dict.fromkeys(item["item_id"] for item in recent))[:limit]


def _is_work_detail(response: AnalyticsResponse, item_id: str) -> bool:
    return (response["page"] == "detail" and response["path"] in DETAIL_PATHS
            and response["item_id"] == item_id)


def responses_for_work(responses: list[AnalyticsResponse], item_id: str) -> list[AnalyticsResponse]:
    return [response for response in responses if _is_work_detail(response, item_id) or (
        response["page"] == "list" and response["path"] == PERFORMANCE and successful(response)
        and any(item.get("item_id") == item_id for item in _object_rows(response["payload"].get("items")))
    )]


def _fields(payload: dict, schema: dict[str, type | tuple[type, ...]]) -> dict:
    return {name: payload[name] for name, kind in schema.items() if isinstance(payload.get(name), kind)}


def _numbers(payload, names: dict[str, str], *, counts: bool = False) -> dict:
    if not isinstance(payload, dict):
        return {}
    return {target: value for source, target in names.items() if (
        type(value := payload.get(source)) is int and -(2**63) <= value < 2**63
        or not counts and type(value) is float and isfinite(value)
    )}


def _parse_list(item: dict) -> dict:
    scalars = _numbers(item, _LIST_RATES)
    plays = item.get("play_count")
    if isinstance(plays, str) and plays.isascii() and plays.isdecimal() and len(plays) <= 19:
        scalars.update(_numbers({"play_count": int(plays)}, {"play_count": "play_count"}, counts=True))
    return {"scalars": scalars, "item_performance": _fields(item, {
        "title": str, "publish_time": str, "play_count_per_client": dict,
        "average_play_duration_per_client": dict,
    })}


def _summary_scalars(payload: dict, item_id: str) -> dict:
    item = next((row for row in _object_rows(payload.get("item_list"))
                 if str(row.get("item_id")) == item_id), {})
    summary = item.get("summarize_data")
    scalars = {**_numbers(item.get("statistics"), _COUNTS, counts=True),
               **_numbers(summary, _SUMMARY_COUNTS, counts=True), **_numbers(summary, _SUMMARY_RATES)}
    duration = item.get("duration")
    if type(duration) is int and 0 < duration < 2**63 and "average_play_duration" in scalars:
        scalars["average_play_ratio"] = scalars["average_play_duration"] / (duration / 1000)
    return scalars


def _parse_trend(result: dict, response: AnalyticsResponse) -> None:
    bucket = response["query"].get("trend_type")
    metric = response["query"].get("metrics")
    trend_map = response["payload"].get("trend_map")
    if bucket in {"1", "2"} and metric in {"view_count", "subscribe_count"} and isinstance(trend_map, dict):
        groups = trend_map.get(metric)
        if isinstance(groups, dict):
            result.setdefault("daily_trend", {}).setdefault(bucket, {})[metric] = groups


def _parse_detail(result: dict, response: AnalyticsResponse, item_id: str) -> None:
    path, payload = response["path"], response["payload"]
    if path == SUMMARY:
        result["scalars"].update(_summary_scalars(payload, item_id))
    elif path == TREND:
        _parse_trend(result, response)
    elif path == REALTIME:
        field = {"1": "retention", "7": "bounce"}.get(response["query"].get("analysis_type"))
        if field and isinstance(trend := payload.get("analysis_trend"), dict):
            result[field] = _fields(trend, {"current_item": list, "similar_author": list})
    elif path == WORD_CLOUD:
        result["comment_word_cloud"] = {name: value for name, value in payload.items()
                                        if name not in {"status_code", "status_msg", "extra"}}
    else:
        field, schema = _DETAIL_FIELDS[path]
        data = _fields(payload, schema)
        if field == "audience":
            result.setdefault(field, {}).update(data)
        elif field == "traffic_sources" and "play_source" in data:
            result[field] = data["play_source"]
        elif field != "traffic_sources":
            result[field] = data


def parse_work_analytics(responses: list[AnalyticsResponse], item_id: str) -> dict:
    """scalars 包含播放、点赞、评论、分享、收藏、平均播放时长（秒）、2 秒跳出率、
    5 秒完播率、完播率、平均播放占比、涨粉及主页访问，样本未提供脱粉。
    平均播放占比由平均播放时长除以作品时长。趋势按口径、指标、分组保留。
    """
    item = next((row for row in _listed_items(responses) if row.get("item_id") == item_id), None)
    result = _parse_list(item) if item is not None else {"scalars": {}}
    for response in responses:
        if _is_work_detail(response, item_id) and successful(response):
            _parse_detail(result, response, item_id)
    return result if result["scalars"] or len(result) > 1 else {}


def parse_creator_overview(responses: list[AnalyticsResponse]) -> dict | None:
    for response in reversed(responses):
        if response["path"] == OVERVIEW and response["page"] == "list" and successful(response):
            return {name: value for name, metric in response["payload"].items()
                    if isinstance(metric, dict) and type(value := metric.get("metric_value")) in (int, float)}
    return None
