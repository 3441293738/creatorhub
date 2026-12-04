"""Normalize TikTok Web search, comment and user payloads."""

from __future__ import annotations

import re
import time
import unicodedata
from typing import Optional

from ..douyin.extract import Aweme, MediaItem
from .urls import video_url

_COUNT_UNIT_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)\s*([kmb]|万|亿)?$", re.I)
_COUNT_MULT = {
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
    "万": 10_000,
    "亿": 100_000_000,
}


def _first(data: dict, *keys, default=None):
    if not isinstance(data, dict):
        return default
    for key in keys:
        value = data.get(key)
        if value not in (None, "", [], {}):
            return value
    return default


def _int(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip().replace(",", "").replace("+", "")
    if not text:
        return 0
    matched = _COUNT_UNIT_RE.match(text)
    if matched:
        num = float(matched.group(1))
        unit = (matched.group(2) or "").lower()
        return int(round(num * _COUNT_MULT.get(unit, 1)))
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return 0


def _merged_stats(*containers) -> dict:
    """Merge stats dicts (e.g. statsV2 + stats + statistics), preferring earlier non-empty keys."""
    merged: dict = {}
    for src in containers:
        if not isinstance(src, dict):
            continue
        for key, value in src.items():
            if value in (None, "", [], {}):
                continue
            if key not in merged:
                merged[key] = value
    return merged


def tiktok_display_text(value) -> str:
    """Keep user-facing TikTok text only when it has visible characters."""
    text = str(value or "").strip()
    visible = "".join(
        char for char in text
        if not char.isspace() and not unicodedata.category(char).startswith("C")
    )
    return text if visible else ""


def _url(value) -> str:
    if isinstance(value, str):
        return value if value.startswith("http") else ""
    if isinstance(value, (list, tuple)):
        return next((str(item) for item in value if str(item).startswith("http")), "")
    if not isinstance(value, dict):
        return ""
    values = _first(value, "urlList", "url_list", default=[]) or []
    if isinstance(values, str):
        values = [values]
    return next((str(item) for item in values if str(item).startswith("http")), "")


def _item(raw: dict) -> dict:
    if not isinstance(raw, dict):
        return {}
    value = raw.get("item") or raw.get("aweme_info") or raw.get("itemStruct") or raw
    return value if isinstance(value, dict) else {}


def extract_tiktok_work_stats(raw: dict) -> dict:
    """Extract play/like/comment/collect/share counts from TikTok item stats/statsV2."""
    item = _item(raw)
    stats = _merged_stats(
        item.get("statsV2"),
        item.get("stats"),
        item.get("statistics"),
        raw.get("statsV2") if isinstance(raw, dict) else None,
        raw.get("stats") if isinstance(raw, dict) else None,
    )
    return {
        "play_count": _int(_first(stats, "playCount", "play_count", "viewCount", "view_count", "views", default=0)),
        "like_count": _int(_first(stats, "diggCount", "digg_count", "likeCount", "like_count", default=0)),
        "comment_count": _int(_first(stats, "commentCount", "comment_count", default=0)),
        "collect_count": _int(_first(stats, "collectCount", "collect_count", "favoriteCount", "favorite_count", default=0)),
        "share_count": _int(_first(stats, "shareCount", "share_count", default=0)),
    }


def extract_tiktok_author_stats(raw_items) -> dict:
    """Extract creator follower/following/heart/video totals embedded in TikTok item payloads."""
    if not isinstance(raw_items, (list, tuple)):
        return {}
    stat_keys = ("followerCount", "follower_count", "followingCount", "following_count", "heartCount", "heart", "videoCount")
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        item = _item(raw)
        stats = _merged_stats(
            item.get("authorStatsV2"),
            item.get("authorStats"),
            raw.get("authorStatsV2"),
            raw.get("authorStats"),
        )
        if not stats or not any(k in stats for k in stat_keys):
            continue
        return {
            "follower_count": _int(_first(stats, "followerCount", "follower_count", default=0)),
            "following_count": _int(_first(stats, "followingCount", "following_count", default=0)),
            "video_count": _int(_first(stats, "videoCount", "awemeCount", "video_count", default=0)),
            "total_favorited": _int(_first(stats, "heartCount", "heart", "diggCount", "totalFavorited", "total_favorited", default=0)),
            "has_stats": True,
        }
    return {}


def parse_tiktok_aweme(raw: dict, quality: str = "highest") -> Optional[Aweme]:
    item = _item(raw)
    aweme_id = str(_first(item, "id", "aweme_id", "itemId", default="") or "")
    if not aweme_id:
        return None
    author = item.get("author") or {}
    author_unique_id = str(_first(author, "uniqueId", "unique_id", default="") or "")
    wstats = extract_tiktok_work_stats(raw)
    video = item.get("video") or {}
    create_time = _int(_first(item, "createTime", "create_time", default=0))
    if create_time > 10_000_000_000:
        create_time //= 1000
    if not create_time and aweme_id.isdigit():
        # TikTok 64 位作品 ID 的高 32 位通常是 Unix 秒时间戳。主页 DOM
        # 卡片经常省略 createTime，用该稳定字段补全，避免首扫建立基线后
        # 下一轮把全部旧作品误判成新增。
        candidate = int(aweme_id) >> 32
        if 1_450_000_000 <= candidate <= int(time.time()) + 86400:
            create_time = candidate
    nickname = tiktok_display_text(
        _first(author, "nickname", "uniqueId", "unique_id", default=""))
    aweme = Aweme(
        aweme_id=aweme_id,
        desc=tiktok_display_text(
            _first(item, "desc", "description", default="")),
        create_time=create_time,
        author_name=nickname or (f"@{author_unique_id}" if author_unique_id else ""),
        media_type="video",
    )
    aweme.platform = "tiktok"
    aweme.author_unique_id = author_unique_id
    if author_unique_id:
        aweme.source_url = video_url(aweme_id, author_unique_id)
    aweme.like_count = wstats["like_count"]
    aweme.comment_count = wstats["comment_count"]
    duration = _int(_first(video, "duration", default=0))
    aweme.duration = duration // 1000 if duration > 10000 else duration
    aweme.cover = _url(_first(video, "originCover", "cover", "dynamicCover", default={}))
    aweme.avatar = _url(_first(author, "avatarThumb", "avatarLarger", "avatar_thumb", default={}))

    addresses = []
    bitrates = video.get("bitrateInfo") or video.get("bit_rate") or []
    for row in bitrates if isinstance(bitrates, list) else []:
        address = row.get("PlayAddr") or row.get("playAddr") or row.get("play_addr") or {}
        url = _url(address)
        if url:
            addresses.append((_int(_first(row, "Bitrate", "bitrate", "bit_rate", default=0)), url))
    direct = _url(_first(video, "playAddr", "play_addr", "downloadAddr", "download_addr", default={}))
    if addresses:
        addresses.sort(reverse=True)
        chosen = addresses[-1][1] if quality == "lowest" else addresses[0][1]
    else:
        chosen = direct
    if chosen:
        aweme.medias.append(MediaItem(url=chosen, kind="video", ext="mp4", index=0))
        aweme.quality_label = quality or "highest"
    # TikTok 搜索页有时只渲染作品卡片和规范链接，不把可下载地址放进
    # hydration。采集未勾选下载时，作品元数据仍然有价值；下载任务会在
    # 没有 medias 时单独标记为失败，而不是把整条搜索结果丢掉。
    return aweme


def parse_tiktok_comment(raw: dict, parent_id: str = "") -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    cid = str(_first(raw, "cid", "id", "comment_id", default="") or "")
    if not cid:
        return None
    user = raw.get("user") or raw.get("author") or {}
    reply_to = str(_first(raw, "reply_id", "replyId", "reply_to", default="") or "")
    if reply_to in {"0", cid}:
        reply_to = ""
    if not reply_to:
        reply_to = str(parent_id or "")
    return {
        "comment_id": cid,
        "text": str(_first(raw, "text", "content", default="") or "").strip(),
        "user_nickname": str(_first(user, "nickname", "uniqueId", "unique_id", default="") or ""),
        "user_sec_uid": str(_first(user, "secUid", "sec_uid", "uid", "id", default="") or ""),
        "ip_label": str(_first(raw, "ip_label", "ipLabel", default="") or ""),
        "like_count": _int(_first(raw, "digg_count", "diggCount", "like_count", default=0)),
        "create_time": _int(_first(raw, "create_time", "createTime", default=0)),
        "reply_to": reply_to,
    }


def flatten_tiktok_comments(comments: list, include_replies: bool = True) -> list:
    output: list[dict] = []
    for root in comments or []:
        if not isinstance(root, dict):
            continue
        output.append(root)
        if not include_replies:
            continue
        parent = str(_first(root, "cid", "id", "comment_id", default="") or "")
        replies = (
            root.get("reply_comment") or root.get("replyComments")
            or root.get("replies") or root.get("children") or []
        )
        for reply in replies if isinstance(replies, list) else []:
            if isinstance(reply, dict):
                value = dict(reply)
                value.setdefault("reply_id", parent)
                output.append(value)
    return output


def parse_tiktok_user(raw: dict) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    container = raw.get("user_info") or raw.get("userInfo") or raw
    user = container.get("user") if isinstance(container, dict) else None
    user = user or raw.get("user") or container
    if not isinstance(user, dict):
        return None
    stats = _merged_stats(
        container.get("statsV2") if isinstance(container, dict) else None,
        container.get("stats") if isinstance(container, dict) else None,
        user.get("statsV2"),
        user.get("stats"),
        raw.get("statsV2"),
        raw.get("stats"),
    )
    unique_id = str(_first(user, "uniqueId", "unique_id", "unique_id_str", default="") or "")
    uid = str(_first(user, "id", "uid", "userId", default="") or "")
    sec_uid = str(_first(user, "secUid", "sec_uid", default="") or "")
    if not (unique_id or uid or sec_uid):
        return None
    has_stats = any(
        k in stats
        for k in (
            "followerCount", "follower_count",
            "followingCount", "following_count",
            "videoCount", "awemeCount", "video_count",
            "heartCount", "heart",
        )
    )
    return {
        "uid": uid,
        "sec_uid": sec_uid,
        "unique_id": unique_id,
        "nickname": str(_first(user, "nickname", "nickName", default="") or ""),
        "avatar": _url(_first(user, "avatarThumb", "avatarLarger", "avatar_thumb", "avatarUri", default={})),
        "signature": str(_first(user, "signature", "bioDescription", default="") or ""),
        "follower_count": _int(_first(stats, "followerCount", "follower_count", default=0)),
        "following_count": _int(_first(stats, "followingCount", "following_count", default=0)),
        "video_count": _int(_first(stats, "videoCount", "awemeCount", "video_count", default=0)),
        "total_favorited": _int(_first(stats, "heartCount", "heart", "diggCount", "totalFavorited", "total_favorited", default=0)),
        "has_stats": has_stats,
    }


def parse_tiktok_user_detail(detail: dict) -> Optional[dict]:
    """Normalize ``__DEFAULT_SCOPE__['webapp.user-detail']`` from a TikTok profile page."""
    if not isinstance(detail, dict):
        return None
    info = detail.get("userInfo") or detail.get("user_info") or detail
    return parse_tiktok_user(info) if isinstance(info, dict) else None


def parse_tiktok_app_context(context: dict) -> Optional[dict]:
    """Normalize webapp.app-context from TikTok hydration data."""
    if not isinstance(context, dict):
        return None
    user = context.get("user") or context.get("userInfo") or {}
    stats = _merged_stats(
        context.get("statsV2"),
        context.get("stats"),
        context.get("userStats"),
        context.get("user_stats"),
        user.get("statsV2") if isinstance(user, dict) else None,
        user.get("stats") if isinstance(user, dict) else None,
    )
    return parse_tiktok_user({"user": user, "stats": stats})
