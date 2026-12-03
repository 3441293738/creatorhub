"""按作品归属解析创作者中心响应，原始数据由调用者完整保存。"""
from __future__ import annotations

from collections import deque
from math import isfinite
from typing import Any, TypedDict


class AnalyticsResponse(TypedDict):
    page: str
    path: str
    item_id: str
    payload: Any


def analytics_key(key: str) -> str:
    return key.lower().replace("_", "").replace("-", "")


ITEM_ID_KEYS = ("awemeid", "itemid")
_COUNTS = {
    "play_count": ("view_count", "video_play_count", "vv"),
    "like_count": ("digg_count",),
    "comment_count": (),
    "share_count": ("forward_count",),
    "collect_count": ("favorite_count",),
    "follower_gain": ("new_follower_count", "new_fans_count", "increase_fans_count"),
    "profile_visit_count": ("homepage_visit_count", "profile_view_count"),
}
_RATES = {
    "completion_rate": ("finish_rate", "play_finish_rate", "complete_rate"),
    "five_second_completion_rate": ("5s_finish_rate", "finish_rate_5s", "play_5s_rate"),
    "two_second_bounce_rate": ("2s_bounce_rate", "bounce_rate_2s", "play_2s_skip_rate"),
}
_SCALARS = {
    **_COUNTS, **_RATES,
    "average_play_duration": ("avg_play_duration", "avg_play_time", "average_play_time"),
}
_CHARTS = {
    "retention": ("retention_curve", "retention_rate_curve", "viewer_retention", "play_retention"),
    "traffic_sources": ("traffic_source", "traffic_source_distribution", "flow_source"),
    "audience": ("audience_portrait", "viewer_portrait", "audience_profile", "viewer_profile"),
    "search_terms": ("search_keywords", "search_words", "viewer_search_terms"),
    "daily_trend": ("daily_trends", "day_trend", "daily_metrics", "trend_by_day"),
}
_AUDIENCE_AXES = {
    "gender": ("audience_gender", "viewer_gender"),
    "age": ("audience_age", "viewer_age"),
    "region": ("audience_region", "viewer_region"),
    "device": ("audience_device", "viewer_device"),
    "interest": ("audience_interest", "viewer_interest"),
}
_FANS = {"fansportrait", "fansprofile", "followerportrait", "followerprofile",
         "fansdistribution", "followerdistribution"}


def _aliases(fields: dict) -> dict:
    return {analytics_key(key): field
            for field, aliases in fields.items() for key in (field, *aliases)}


_SCALAR_KEYS = _aliases(_SCALARS)
_CHART_KEYS = _aliases(_CHARTS)
_AUDIENCE_KEYS = _aliases(_AUDIENCE_AXES)


def _item_id(fields: dict) -> str:
    for key in ITEM_ID_KEYS:
        value = fields.get(key)
        if type(value) in (int, str):
            return str(value)
    return ""


def _matching_items(payload, item_id: str):
    pending = deque([payload])
    while pending:
        value = pending.popleft()
        if isinstance(value, list):
            pending.extend(value)
        if isinstance(value, dict):
            owner = _item_id({analytics_key(k): v for k, v in value.items()})
            if owner == item_id:
                yield value
            elif not owner:
                pending.extend(value.values())


def _metric_fields(payload, item_id: str = ""):
    pending = deque([payload])
    while pending:
        node = pending.popleft()
        if not isinstance(node, dict):
            continue
        fields = {analytics_key(key): value for key, value in node.items()}
        owner = _item_id(fields)
        if item_id and owner and owner != item_id:
            continue
        for key, value in fields.items():
            yield key, value
            if key not in _CHART_KEYS and key not in _FANS and key not in _AUDIENCE_KEYS:
                pending.append(value)


def _work_payloads(response: AnalyticsResponse, item_id: str):
    if response["item_id"] and response["item_id"] != item_id:
        return
    if _is_fans_path(response):
        return
    yield from _matching_items(response["payload"], item_id)
    if response["page"] == "detail" or response["item_id"] == item_id:
        yield response["payload"]


def responses_for_work(responses: list[AnalyticsResponse], item_id: str):
    return [response for response in responses
            if any(True for _ in _work_payloads(response, item_id))]


def _number(value, field: str) -> float | int | None:
    percentage = False
    if type(value) is str:
        value = value.strip()
        percentage = value.endswith("%") and field in _RATES
        number = value[:-1] if percentage else value
        try:
            value = int(number) if field in _COUNTS else float(number)
        except ValueError:
            return None
    if type(value) is int:
        return value if -(2**63) <= value < 2**63 else None
    if type(value) is not float or not isfinite(value):
        return None
    if field in _COUNTS:
        if value.is_integer() and -(2**63) <= value < 2**63:
            return int(value)
        return None
    return value / 100 if percentage else value


def _parse_fields(fields, result: dict, audience: dict) -> None:
    for key, value in fields:
        if key in _SCALAR_KEYS:
            field = _SCALAR_KEYS[key]
            number = _number(value, field)
            if number is not None:
                result.setdefault(field, number)
        if isinstance(value, (list, dict)) and key in _CHART_KEYS:
            result.setdefault(_CHART_KEYS[key], value)
        if isinstance(value, (list, dict)) and key in _AUDIENCE_KEYS:
            audience.setdefault(_AUDIENCE_KEYS[key], value)


def parse_work_analytics(responses: list[AnalyticsResponse], item_id: str) -> dict:
    result: dict = {}
    audience: dict = {}
    for response in responses:
        for payload in _work_payloads(response, item_id):
            _parse_fields(_metric_fields(payload, item_id), result, audience)
    if audience:
        portrait = result.get("audience", {})
        if isinstance(portrait, dict):
            result["audience"] = {**audience, **portrait}
    return result


def _is_fans_path(response: AnalyticsResponse) -> bool:
    parts = {analytics_key(part) for part in response["path"].split("/")}
    return not response["item_id"] and bool(
        parts & _FANS or parts & {"fans", "follower", "followers"}
        and parts & {"portrait", "profile", "distribution"})


def parse_fans_portrait(response: AnalyticsResponse) -> dict | list | None:
    for key, value in _metric_fields(response["payload"]):
        if key in _FANS and isinstance(value, (dict, list)):
            return value
    if _is_fans_path(response) and isinstance(response["payload"], dict):
        data = response["payload"].get("data")
        if isinstance(data, (dict, list)):
            return data
    return None
