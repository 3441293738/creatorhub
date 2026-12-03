"""解析抖音指数分析页渲染出的文字。"""
from __future__ import annotations

import re
from decimal import Decimal


UNINDEXED = "暂未收录该关键词"
RANKING_HEADER = r"关联词排名\s+按关联度\s+按涨幅"
_NUMBER = r"\d+(?:\.\d+)?"
_PERCENT = rf"[+-]?{_NUMBER}%"
_AVERAGE = r"平均值[ \t]+([\d,]+(?:\.\d+)?)[ \t]*([万亿]?)"
_METRIC = {"搜索": "search_index", "综合": "composite_index"}
_UNIT = {"": 1, "万": 10_000, "亿": 100_000_000}


def _overview(text: str) -> dict:
    cycle = re.search(r"本周期[：:]\s*(\d{4}-\d{2}-\d{2})\s*[~～]\s*(\d{4}-\d{2}-\d{2})", text)
    values = {"period": {"start": cycle[1], "end": cycle[2]} if cycle else None}
    _, *sections = re.split(r"^关键词(搜索|综合)指数[ \t]*$", text, flags=re.M)
    for label, section in zip(sections[::2], sections[1::2]):
        metric = _METRIC[label]
        if average := re.search(_AVERAGE, section):
            value = Decimal(average[1].replace(",", "")) * _UNIT[average[2]]
            values.setdefault(f"{metric}_avg", float(value))
        for tag, suffix in (("同比", "yoy"), ("环比", "mom")):
            if change := re.search(rf"{tag}\s*({_PERCENT})", section):
                values.setdefault(f"{metric}_{suffix}", change[1])
    return values


def _rankings(text: str, *, growth: bool = False) -> list[dict]:
    sections = re.split(RANKING_HEADER, text, maxsplit=1)
    if len(sections) != 2:
        return []
    lines = [line.strip() for line in sections[1].splitlines() if line.strip()]
    rows, pos = [], 0
    while pos < len(lines):
        if lines[pos] == "1" and lines[pos:] == [str(n) for n in range(1, len(lines) - pos + 1)]:
            break
        rank = len(rows) + 1
        # 前三名的序号是图标。后续连续序号也能把行尾的分页数字排除掉。
        if rank > 3:
            if lines[pos] != str(rank) or pos + 1 == len(lines):
                break
            pos += 1
        keyword = lines[pos]
        pos += 1
        score = None
        if pos < len(lines) and re.fullmatch(_PERCENT if growth else _NUMBER, lines[pos]):
            score = lines[pos] if growth else float(lines[pos])
            pos += 1
        if not growth and score is None:
            break
        rows.append({"rank": rank, "keyword": keyword, "growth_rate" if growth else "relevance": score})
    return rows


def _related(texts: dict[str, str]) -> dict:
    search = texts["关联分析"]
    summary = re.search(r"的人也都在搜\s+([^\n，]+?)\s*[，,]\s*其中\s+([^\n]+?)\s+最近搜索飙升", search)
    return {
        "related_words": _rankings(search),
        "related_search_terms": [summary[1].strip()] if summary else [],
        "rising_search_term": summary[2].strip() if summary else None,
        "search_growth": _rankings(texts["关联分析/按涨幅"], growth=True),
        "content_related_words": _rankings(texts["关联分析/内容关联词"]),
        "content_growth": _rankings(texts.get("关联分析/内容关联词/按涨幅", ""), growth=True),
    }


def _crowd(text: str) -> dict:
    region = text.partition("分布占比\nTGI指数")[2].partition("年龄分布")[0]
    provinces = re.findall(rf"^(\d+)\s*\n([^\n]+)\s*\n({_PERCENT})\s*\n({_NUMBER})$", region, re.M)
    genders = re.findall(rf"^(男性|女性)\s*\n占比\s*\n({_PERCENT})\s*\nTGI\s*\n({_NUMBER})$", text, re.M)
    age = text.partition("年龄分布")[2].partition("性别分布")[0]
    age_share = re.search(r"^([^\n]+)\s*\n年龄段占比最高", age, re.M)
    age_tgi = re.search(r"^([^\n]+)\s*\n年龄段偏好度", age, re.M)
    return {
        "provinces": [{"rank": int(rank), "province": name.strip(), "share": share, "tgi": float(tgi)}
                      for rank, name, share, tgi in provinces],
        "gender": [{"gender": name, "share": share, "tgi": float(tgi)} for name, share, tgi in genders],
        "age": {"highest_share": age_share[1].strip() if age_share else None,
                "highest_tgi": age_tgi[1].strip() if age_tgi else None},
    }


def parse_douyin_index(sections: list[dict]) -> dict:
    texts = {section["tab"]: section["text"] for section in sections}
    overview = texts["总览"]
    if UNINDEXED in overview:
        return {"indexed": False, "trend": [], "related": {}}
    return {"indexed": True, "trend": [], **_overview(overview),
            "related": _related(texts), "crowd": _crowd(texts["人群分析"])}
