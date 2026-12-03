"""从指数页的 JSON 提取可辨认的日趋势和关联词。"""
from __future__ import annotations

from collections import deque
from datetime import date, timedelta
from math import isfinite
from statistics import mean

_INDEX_KEYS = {
    "search_index": ("searchindex", "searchindextrend", "searchtrend"),
    "composite_index": ("compositeindex", "compositeindextrend", "overallindex", "compositetrend"),
}
_SERIES = {key: metric for metric, keys in _INDEX_KEYS.items() for key in keys}
_RELATED = {
    "related_words": ("relatedwords", "relatedkeywords", "associatedwords"),
    "related_search_terms": ("relatedsearchterms", "relatedsearchwords", "relatedsearchkeywords", "searchterms"),
}
_RELATION_KEYS = {key: group for group, keys in _RELATED.items() for key in keys}


def _index_key(key: str) -> str:
    return key.lower().replace("_", "").replace("-", "")


def _first(fields, *keys):
    return next((fields[key] for key in keys if fields.get(key) is not None), None)


def _day(value) -> date | None:
    if type(value) not in (str, int):
        return None
    text = str(value)
    if len(text) == 8 and text.isascii() and text.isdigit():
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    if len(text) > 10 and text[10] in "T ":
        text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _number(value) -> float | None:
    if type(value) not in (int, float, str):
        return None
    if isinstance(value, str):
        value = value.replace(",", "")
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if isfinite(number) and number >= 0 else None


def _record_day(days, fields, metric, start, end):
    day = _day(_first(fields, "date", "day", "time", "statdate"))
    if day is None or not start <= day <= end:
        return
    for name, keys in _INDEX_KEYS.items():
        value = _first(fields, *keys)
        if value is None and name == metric:
            value = _first(fields, "value", "index", "indexvalue")
        if (number := _number(value)) is not None:
            days.setdefault(day, {}).setdefault(name, number)


def _relation_value(value):
    if isinstance(value, str):
        return value.strip() or None
    if type(value) is int or isinstance(value, float) and isfinite(value):
        return value
    return None


def _related_entries(value):
    if isinstance(value, dict):
        wrapper = {_index_key(key): item for key, item in value.items()}
        value = _first(wrapper, "list", "items", "words", "keywords")
    if not isinstance(value, list):
        return
    for entry in value:
        fields = ({_index_key(key): item for key, item in entry.items()}
                  if isinstance(entry, dict) else {})
        word = (_first(fields, "keyword", "word", "searchterm", "searchword", "query", "name")
                if fields else entry)
        if isinstance(word, str) and word.strip():
            yield {
                "keyword": word.strip(),
                "relevance": _relation_value(_first(fields, "relevance", "relevancescore", "correlation", "score")),
                "search_volume_change": _relation_value(_first(
                    fields, "searchvolumechange", "searchvolumechangerate", "searchchange", "changerate")),
            }


def _read_fields(payload, keyword):
    pending = deque([(payload, None)])
    while pending:
        node, metric = pending.popleft()
        if isinstance(node, list):
            pending.extend((item, metric) for item in node)
        if isinstance(node, dict):
            fields = {_index_key(key): value for key, value in node.items()}
            owner = _first(fields, "keyword", "word")
            if isinstance(owner, str) and owner.strip() and owner.strip() != keyword:
                continue
            yield fields, metric
            pending.extend((value, _SERIES.get(key, metric)) for key, value in fields.items()
                           if key not in _RELATION_KEYS and isinstance(value, (dict, list)))


def _averages(trend):
    averages = {}
    for metric in _INDEX_KEYS:
        values = [point[metric] for point in trend if point[metric] is not None]
        averages[f"{metric}_avg"] = mean(values) if values else None
    return averages


def _record_related(related, fields):
    for key, value in fields.items():
        group = _RELATION_KEYS.get(key)
        if group is not None:
            related[group].update((entry["keyword"], entry) for entry in _related_entries(value))


def parse_douyin_index(responses: list[dict], keyword: str, query_day: date) -> dict:
    start = query_day - timedelta(days=29)
    days = {}
    related = {"related_words": {}, "related_search_terms": {}}
    for response in responses:
        if response.get("keyword", keyword) != keyword:
            continue
        for fields, metric in _read_fields(response["payload"], keyword):
            _record_day(days, fields, metric, start, query_day)
            _record_related(related, fields)
    trend = [{"date": day.isoformat(), **{key: values.get(key) for key in _INDEX_KEYS}}
             for day, values in sorted(days.items())]
    return {"trend": trend, **_averages(trend), "related": {
        "related_words": list(related["related_words"].values()),
        "related_search_terms": list(related["related_search_terms"]),
    }}
