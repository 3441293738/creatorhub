"""作品播放量/点赞量增长监控与预警 REST API。"""
from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timedelta
from io import StringIO
import json
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.engine.cadence import row_deadline
from app.engine.growth_eval import (
    BAD_WORK_STATUS_KEYWORDS,
    CONDITION_KEYS,
    CONDITION_SPECS,
    ENRICH_DETAIL_CAPS,
    METRIC_KEYS,
    METRIC_SPECS,
    PLATFORM_LABELS,
    PLATFORM_METRIC_CAPS,
    SCOPE_KINDS,
    SUPPORTED_PLATFORMS,
    describe_rule,
)
from app.engine.share_downloader import detect_platform
from app.monitor_notify import (
    dump_notify_payload,
    parse_notify_payload_json,
)
from app.progress_hub import progress_hub
from app.models import (
    AccountWork,
    DouyinAccount,
    NotificationChannel,
    WorkGrowthAlertLog,
    WorkGrowthAlertState,
    WorkGrowthRule,
    WorkGrowthWatch,
    WorkMetricSnapshot,
    WorkTrackedItem,
)
from app.platforms.bilibili import looks_like_bili_work, resolve_bili_mid, resolve_bili_work
from app.platforms.channels import (
    looks_like_photo as channels_looks_like_photo,
    parse_channels_url,
    resolve_channels_photo_id,
)
from app.platforms.douyin import resolve_aweme_id, resolve_sec_uid
from app.platforms.facebook import (
    looks_like_facebook_post,
    resolve_facebook_target,
    resolve_facebook_user_target,
)
from app.platforms.instagram import (
    looks_like_ig_work,
    resolve_ig_user_target,
    resolve_ig_work_ref,
)
from app.platforms.kuaishou import (
    looks_like_photo as ks_looks_like_photo,
    resolve_ks_photo_id,
    resolve_ks_user_id,
)
from app.platforms.rednote import (
    build_rednote_note_url,
    build_rednote_profile_url,
    looks_like_rednote_note,
    resolve_rednote_note,
    resolve_rednote_user,
)
from app.platforms.twitter import (
    looks_like_twitter_tweet,
    resolve_twitter_target,
    resolve_twitter_user_target,
)
from app.platforms.xhs import (
    looks_like_note as xhs_looks_like_note,
    resolve_note as xhs_resolve_note,
    resolve_user as xhs_resolve_user,
)
from app.platforms.youtube import (
    looks_like_youtube_video,
    resolve_youtube_channel_target,
    resolve_youtube_video_ref,
)
from app.scheduling import utc_iso
from app.services import collections as collections_service
from app.services import metadata as metadata_service
from app.services import thumb_cache

router = APIRouter()

MIN_INTERVAL_SECONDS = 300
MAX_INTERVAL_SECONDS = 86400
MAX_REPEAT_SECONDS = 604800


class GrowthRuleIn(BaseModel):
    id: int | None = None
    name: str = ""
    metric: str = "like_count"
    condition_type: str = "total"
    threshold: float = 1000.0
    window_minutes: int = 60
    once_per_work: bool = True
    enabled: bool = True


class GrowthWatchCreate(BaseModel):
    platform: str = "douyin"
    scope_kind: str = "account"                     # account | creator | work
    account_id: int | None = None
    url_or_id: str = ""
    recent_works: int = 10
    recent_days: int = 14
    enrich_detail_metrics: bool = False
    enrich_detail_limit: int = 10
    health_alert_enabled: bool = False
    zero_play_hours: float = 6.0
    interval_seconds: int = 1800
    enabled: bool = True
    notify_enabled: bool = True
    notify_channel_ids: list[int] = PydanticField(default_factory=list)
    notify_payload: dict[str, Any] | None = None
    repeat_interval_seconds: int = 3600
    alert_on_baseline: bool = False
    merge_notifications: bool = True
    alias: str = ""
    group_name: str = ""
    tags: list[str] = PydanticField(default_factory=list)
    rules: list[GrowthRuleIn] = PydanticField(default_factory=list)
    scan_now: bool = True


class GrowthWatchUpdate(BaseModel):
    account_id: int | None = None
    recent_works: int | None = None
    recent_days: int | None = None
    enrich_detail_metrics: bool | None = None
    enrich_detail_limit: int | None = None
    health_alert_enabled: bool | None = None
    zero_play_hours: float | None = None
    interval_seconds: int | None = None
    enabled: bool | None = None
    notify_enabled: bool | None = None
    notify_channel_ids: list[int] | None = None
    notify_payload: dict[str, Any] | None = None
    repeat_interval_seconds: int | None = None
    alert_on_baseline: bool | None = None
    merge_notifications: bool | None = None
    alias: str | None = None
    group_name: str | None = None
    tags: list[str] | None = None
    rules: list[GrowthRuleIn] | None = None


class AdoptAccountIn(BaseModel):
    account_id: int
    interval_seconds: int = 1800
    recent_works: int = 15
    recent_days: int = 14
    zero_play_hours: float = 6.0
    enrich_detail_metrics: bool = False
    scan_now: bool = True


class ParseLinkIn(BaseModel):
    text: str
    platform: str = ""
    preferred_platform: str = ""
    account_id: int | None = None


def _clean_channel_ids(raw_ids: list[int] | None) -> list[int]:
    out: list[int] = []
    for cid in (raw_ids or []):
        try:
            n = int(cid)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


def _parse_channel_ids_json(raw: str) -> list[int]:
    try:
        vals = json.loads(raw or "[]")
        return _clean_channel_ids(vals) if isinstance(vals, list) else []
    except Exception:
        return []


def _validate_rules(rules: list[GrowthRuleIn]) -> list[dict[str, Any]]:
    if len(rules) > 20:
        raise HTTPException(400, "单个监控任务最多配置 20 条预警规则")
    cleaned: list[dict[str, Any]] = []
    for idx, r in enumerate(rules, start=1):
        metric = str(r.metric or "").strip()
        if metric not in METRIC_KEYS:
            raise HTTPException(400, f"第 {idx} 条规则指标无效：{metric}")
        cond = str(r.condition_type or "").strip()
        if cond not in CONDITION_KEYS:
            raise HTTPException(400, f"第 {idx} 条规则条件类型无效：{cond}")
        try:
            th = float(r.threshold)
        except (TypeError, ValueError):
            raise HTTPException(400, f"第 {idx} 条规则目标值必须为数字")
        if th <= 0 or th > 10_000_000_000:
            raise HTTPException(400, f"第 {idx} 条规则目标值须大于 0 且不超过 100 亿")
        win_mins = int(r.window_minutes or 60)
        if cond == "window_delta" and not 15 <= win_mins <= 10080:
            raise HTTPException(400, f"第 {idx} 条规则滑动时间窗须为 15~10080 分钟（15 分钟 ~ 7 天）")
        cleaned.append({
            "id": r.id,
            "name": str(r.name or "").strip()[:80],
            "metric": metric,
            "condition_type": cond,
            "threshold": th,
            "window_minutes": max(15, min(10080, win_mins)) if cond == "window_delta" else 60,
            "once_per_work": bool(r.once_per_work) if cond == "total" else False,
            "enabled": bool(r.enabled),
        })
    return cleaned


def _validate_bounds(
    *,
    interval_seconds: int | None = None,
    recent_works: int | None = None,
    recent_days: int | None = None,
    repeat_interval_seconds: int | None = None,
    enrich_detail_limit: int | None = None,
    zero_play_hours: float | None = None,
) -> None:
    if interval_seconds is not None and not MIN_INTERVAL_SECONDS <= interval_seconds <= MAX_INTERVAL_SECONDS:
        raise HTTPException(400, f"监控频率须在 {MIN_INTERVAL_SECONDS // 60} 分钟 ~ 24 小时之间（{MIN_INTERVAL_SECONDS}~{MAX_INTERVAL_SECONDS} 秒）")
    if recent_works is not None and not 0 <= recent_works <= 100:
        raise HTTPException(400, "最新作品数量须为 0~100（0 表示按上限 100 条自动截取）")
    if recent_days is not None and not 0 <= recent_days <= 3650:
        raise HTTPException(400, "最近发布天数须为 0~3650 天（0 表示不限）")
    if repeat_interval_seconds is not None and not 0 <= repeat_interval_seconds <= MAX_REPEAT_SECONDS:
        raise HTTPException(400, "重复通知间隔须为 0~604800 秒（最长 7 天）")
    if enrich_detail_limit is not None and not 1 <= enrich_detail_limit <= 20:
        raise HTTPException(400, "单轮深度补全上限须为 1~20 条作品")
    if zero_play_hours is not None and not 0.5 <= float(zero_play_hours) <= 168.0:
        raise HTTPException(400, "持续 0 播预警阈值须为 0.5~168 小时")


def _detect_platform_hint(raw_text: str, fallback: str = "douyin") -> str:
    detected = detect_platform(raw_text or "")
    if detected in SUPPORTED_PLATFORMS:
        return detected
    low = (raw_text or "").lower()
    if "rednote.com" in low:
        return "rednote"
    if "xiaohongshu.com" in low or "xhslink.com" in low:
        return "xhs"
    if "douyin.com" in low or "iesdouyin.com" in low:
        return "douyin"
    if "kuaishou.com" in low or "chenzhongtech.com" in low:
        return "kuaishou"
    if "weixin.qq.com" in low or "channels.weixin.qq.com" in low:
        return "shipinhao"
    if "tiktok.com" in low:
        return "tiktok"
    if "bilibili.com" in low or "b23.tv" in low:
        return "bilibili"
    if "instagram.com" in low or "instagr.am" in low:
        return "instagram"
    if "twitter.com" in low or "x.com/" in low or "t.co/" in low:
        return "twitter"
    if "facebook.com" in low or "fb.watch" in low or "fb.com" in low:
        return "facebook"
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    return fallback if fallback in SUPPORTED_PLATFORMS else "douyin"


async def _resolve_target(
    *,
    platform: str,
    scope_kind: str,
    raw_input: str,
    account_id: int | None,
) -> dict[str, str]:
    """解析创作者主页或单作品链接，返回 ``{scope_kind, target_id_ref, target_url, xsec_token, object_nonce_id, author_unique_id, title, avatar}``。"""
    target_input = metadata_service._clean_platform_target_input(raw_input, platform)
    if not target_input:
        raise HTTPException(400, "请填写作品链接、创作者主页链接或目标 ID")

    eff_proxy = metadata_service._resolve_ephemeral_proxy(platform, account_id)
    ua = app_runtime.cfg.engine.user_agent
    kind = scope_kind  # "auto" | "work" | "creator"
    item_id = ""
    sec_uid = ""
    xsec_token = ""
    object_nonce_id = ""
    author_unique_id = ""
    title = ""
    avatar = ""
    canonical_url = target_input if target_input.startswith(("http://", "https://")) else ""

    if platform == "douyin":
        if kind == "auto":
            if "/user/" in target_input or target_input.startswith("MS4wLjAB"):
                kind = "creator"
            else:
                aid = await metadata_service._call_resolver(resolve_aweme_id, target_input, ua, proxy=eff_proxy) or ""
                if aid:
                    kind = "work"
                    item_id = aid
                else:
                    kind = "creator"
        if kind == "work":
            if not item_id:
                item_id = await metadata_service._call_resolver(resolve_aweme_id, target_input, ua, proxy=eff_proxy) or ""
            if not item_id:
                raise HTTPException(400, "无法解析抖音作品 ID，请粘贴完整作品分享文案、视频链接或 19 位 aweme_id")
            canonical_url = canonical_url or f"https://www.douyin.com/video/{item_id}"
            title = f"抖音作品 {item_id}"
        else:
            sec_uid = await metadata_service._call_resolver(resolve_sec_uid, target_input, ua, proxy=eff_proxy) or ""
            if not sec_uid:
                raise HTTPException(400, "无法解析抖音创作者 sec_uid，请粘贴主页链接、短链或 sec_uid")
            canonical_url = canonical_url or f"https://www.douyin.com/user/{sec_uid}"
            title = f"抖音创作者 {sec_uid[:12]}"

    elif platform == "xhs":
        from app.services.link_convert import build_xhs_note_url, build_xhs_profile_url

        xsec_source = ""
        if kind == "auto":
            nref = None
            if xhs_looks_like_note(target_input) or "://" in target_input:
                nref = await metadata_service._call_resolver(xhs_resolve_note, target_input, ua, proxy=eff_proxy)
            if nref:
                kind = "work"
                item_id, xsec_token, xsec_source = nref.note_id, nref.xsec_token, nref.xsec_source
            else:
                kind = "creator"
        if kind == "work":
            if not item_id:
                nref = await metadata_service._call_resolver(xhs_resolve_note, target_input, ua, proxy=eff_proxy)
                if not nref:
                    raise HTTPException(400, "无法解析小红书笔记链接，请粘贴完整笔记链接、xhslink 短链或 24 位 note_id")
                item_id, xsec_token, xsec_source = nref.note_id, nref.xsec_token, nref.xsec_source
            canonical_url = build_xhs_note_url(item_id, xsec_token, xsec_source) or f"https://www.xiaohongshu.com/explore/{item_id}"
            title = f"小红书笔记 {item_id}"
        else:
            uref = await metadata_service._call_resolver(xhs_resolve_user, target_input, ua, proxy=eff_proxy)
            if not uref:
                raise HTTPException(400, "无法解析小红书创作者主页，请粘贴主页链接、短链或 24 位 user_id")
            sec_uid, xsec_token = uref.user_id, uref.xsec_token
            canonical_url = build_xhs_profile_url(sec_uid, xsec_token, uref.xsec_source) or f"https://www.xiaohongshu.com/user/profile/{sec_uid}"
            title = f"小红书博主 {sec_uid[:12]}"

    elif platform == "rednote":
        xsec_source = ""
        if kind == "auto":
            nref = None
            if looks_like_rednote_note(target_input) or "://" in target_input:
                nref = await metadata_service._call_resolver(resolve_rednote_note, target_input, ua, proxy=eff_proxy)
            if nref:
                kind = "work"
                item_id, xsec_token, xsec_source = nref.note_id, nref.xsec_token, nref.xsec_source
            else:
                kind = "creator"
        if kind == "work":
            if not item_id:
                nref = await metadata_service._call_resolver(resolve_rednote_note, target_input, ua, proxy=eff_proxy)
                if not nref:
                    raise HTTPException(400, "无法解析海外小红书笔记，请粘贴 rednote.com / xiaohongshu.com 笔记链接、xhslink 短链或 24 位 note_id")
                item_id, xsec_token, xsec_source = nref.note_id, nref.xsec_token, nref.xsec_source
            canonical_url = build_rednote_note_url(item_id, xsec_token, xsec_source) or f"https://www.rednote.com/zh/discovery/item/{item_id}"
            title = f"Rednote 笔记 {item_id}"
        else:
            uref = await metadata_service._call_resolver(resolve_rednote_user, target_input, ua, proxy=eff_proxy)
            if not uref:
                raise HTTPException(400, "无法解析海外小红书创作者主页，请粘贴 rednote.com / xiaohongshu.com 主页链接、xhslink 短链或 24 位 user_id")
            sec_uid, xsec_token = uref.user_id, uref.xsec_token
            canonical_url = build_rednote_profile_url(sec_uid, xsec_token, uref.xsec_source) or f"https://www.rednote.com/zh/user/profile/{sec_uid}"
            title = f"Rednote 博主 {sec_uid[:12]}"

    elif platform == "kuaishou":
        if kind == "auto":
            if ks_looks_like_photo(target_input) or "://" in target_input:
                item_id = await metadata_service._call_resolver(resolve_ks_photo_id, target_input, ua, proxy=eff_proxy) or ""
            kind = "work" if item_id else "creator"
        if kind == "work":
            if not item_id:
                item_id = await metadata_service._call_resolver(resolve_ks_photo_id, target_input, ua, proxy=eff_proxy) or ""
            if not item_id:
                raise HTTPException(400, "无法解析快手作品链接，请粘贴作品分享文案、短链或 photo_id")
            canonical_url = canonical_url or f"https://www.kuaishou.com/short-video/{item_id}"
            title = f"快手作品 {item_id}"
        else:
            sec_uid = await metadata_service._call_resolver(resolve_ks_user_id, target_input, ua, proxy=eff_proxy) or ""
            if not sec_uid:
                raise HTTPException(400, "无法解析快手创作者主页，请粘贴主页链接、短链或 user_id")
            canonical_url = canonical_url or f"https://www.kuaishou.com/profile/{sec_uid}"
            title = f"快手博主 {sec_uid[:12]}"

    elif platform == "shipinhao":
        parsed_ref = parse_channels_url(target_input)
        if kind == "auto":
            if parsed_ref is not None and parsed_ref.kind == "creator":
                kind = "creator"
            elif parsed_ref is not None or channels_looks_like_photo(target_input):
                kind = "work"
            else:
                kind = "creator"
        if kind == "work":
            if parsed_ref is not None and parsed_ref.object_nonce_id:
                object_nonce_id = parsed_ref.object_nonce_id
            item_id = await metadata_service._call_resolver(resolve_channels_photo_id, target_input, ua, proxy=eff_proxy) or ""
            if not item_id and parsed_ref is not None:
                item_id = parsed_ref.object_id or parsed_ref.export_id or (f"sph:{parsed_ref.share_id}" if parsed_ref.share_id else "")
            if not item_id:
                raise HTTPException(400, "无法解析视频号作品，请粘贴 weixin.qq.com/sph/... 链接或作品 objectId")
            title = f"视频号作品 {item_id}"
        else:
            ch_res = await collections_service._resolve_channels_creator_target(target_input)
            sec_uid = ch_res.username
            title = ch_res.nickname or sec_uid
            avatar = ch_res.avatar or ""

    elif platform == "tiktok":
        expanded, video_ref, profile_id = await metadata_service._resolve_tiktok_target(
            target_input, proxy=eff_proxy, account_id=account_id
        )
        if kind == "auto":
            kind = "work" if video_ref else "creator"
        if kind == "work":
            if not video_ref:
                raise HTTPException(400, "无法解析 TikTok 作品链接，请粘贴完整视频链接或短链")
            item_id = video_ref.aweme_id
            author_unique_id = video_ref.author_unique_id or ""
            canonical_url = expanded or f"https://www.tiktok.com/@{author_unique_id}/video/{item_id}"
            title = f"@{author_unique_id} 视频 {item_id}" if author_unique_id else f"TikTok 视频 {item_id}"
        else:
            sec_uid = profile_id or (video_ref.author_unique_id if video_ref else "")
            if not sec_uid:
                raise HTTPException(400, "无法解析 TikTok 创作者 @username")
            canonical_url = f"https://www.tiktok.com/@{sec_uid.lstrip('@')}"
            title = f"@{sec_uid.lstrip('@')}"

    elif platform == "bilibili":
        if kind == "auto":
            if looks_like_bili_work(target_input):
                item_id = await metadata_service._call_resolver(resolve_bili_work, target_input, ua, proxy=eff_proxy) or ""
                kind = "work" if item_id else "creator"
            else:
                sec_uid = await metadata_service._call_resolver(resolve_bili_mid, target_input, ua, proxy=eff_proxy) or ""
                if sec_uid:
                    kind = "creator"
                else:
                    item_id = await metadata_service._call_resolver(resolve_bili_work, target_input, ua, proxy=eff_proxy) or ""
                    kind = "work" if item_id else "creator"
        if kind == "work":
            if not item_id:
                item_id = await metadata_service._call_resolver(resolve_bili_work, target_input, ua, proxy=eff_proxy) or ""
            if not item_id:
                raise HTTPException(400, "无法解析哔哩哔哩视频，请粘贴 BV/av 号、视频链接或 b23.tv 短链")
            canonical_url = f"https://www.bilibili.com/video/{item_id}"
            title = f"B站视频 {item_id}"
        else:
            if not sec_uid:
                sec_uid = await metadata_service._call_resolver(resolve_bili_mid, target_input, ua, proxy=eff_proxy) or ""
            if not sec_uid:
                raise HTTPException(400, "无法解析哔哩哔哩 UP 主 UID，请粘贴空间链接或数字 UID")
            canonical_url = f"https://space.bilibili.com/{sec_uid}"
            title = f"UP主 {sec_uid}"

    elif platform == "instagram":
        wref = resolve_ig_work_ref(target_input) if looks_like_ig_work(target_input) else None
        if kind == "auto":
            kind = "work" if wref else "creator"
        if kind == "work":
            wref = wref or resolve_ig_work_ref(target_input)
            if not wref or not wref.shortcode:
                raise HTTPException(400, "无法解析 Instagram 作品，请粘贴 /p/<code>/ 或 /reel/<code>/ 链接")
            item_id = wref.shortcode
            canonical_url = canonical_url or f"https://www.instagram.com/p/{item_id}/"
            title = f"IG {wref.kind} {item_id}"
        else:
            if looks_like_ig_work(target_input):
                raise HTTPException(400, "检测到单条 Instagram 作品链接，请切换为「指定作品链接」模式")
            sec_uid = resolve_ig_user_target(target_input)
            if not sec_uid:
                raise HTTPException(400, "无法解析 Instagram 创作者 @username")
            canonical_url = f"https://www.instagram.com/{sec_uid.lstrip('@')}/"
            title = f"@{sec_uid.lstrip('@')}"

    elif platform == "twitter":
        expanded_tw, tw_ref, tw_user = await metadata_service._call_resolver(
            resolve_twitter_target, target_input, user_agent=ua, proxy=eff_proxy
        )
        if kind == "auto":
            kind = "work" if tw_ref else "creator"
        if kind == "work":
            if tw_ref is None or not tw_ref.tweet_id:
                raise HTTPException(400, "无法解析 X (Twitter) 推文，请粘贴 x.com/<user>/status/<id> 链接")
            item_id = tw_ref.tweet_id
            author_unique_id = tw_ref.screen_name or ""
            canonical_url = expanded_tw or f"https://x.com/{author_unique_id or 'i'}/status/{item_id}"
            title = f"@{author_unique_id} 推文 {item_id}" if author_unique_id else f"推文 {item_id}"
        else:
            if looks_like_twitter_tweet(expanded_tw):
                raise HTTPException(400, "检测到单条推文链接，请切换为「指定作品链接」模式")
            sec_uid = tw_user or resolve_twitter_user_target(expanded_tw)
            if not sec_uid:
                raise HTTPException(400, "无法解析 X (Twitter) 创作者 @username")
            canonical_url = f"https://x.com/{sec_uid.lstrip('@')}"
            title = f"@{sec_uid.lstrip('@')}"

    elif platform == "facebook":
        expanded_fb, fb_ref, fb_user = await metadata_service._call_resolver(
            resolve_facebook_target, target_input, user_agent=ua, proxy=eff_proxy
        )
        if kind == "auto":
            kind = "work" if fb_ref else "creator"
        if kind == "work":
            if fb_ref is None or not (fb_ref.post_id or fb_ref.canonical_url):
                raise HTTPException(400, "无法解析 Facebook 帖子/Reels 链接")
            item_id = fb_ref.post_id or fb_ref.canonical_url
            canonical_url = fb_ref.canonical_url or expanded_fb
            title = f"FB {fb_ref.kind} {fb_ref.post_id}" if fb_ref.post_id else "FB 作品"
        else:
            if looks_like_facebook_post(expanded_fb):
                raise HTTPException(400, "检测到 Facebook 单条帖子链接，请切换为「指定作品链接」模式")
            sec_uid = fb_user or resolve_facebook_user_target(expanded_fb)
            if not sec_uid:
                raise HTTPException(400, "无法解析 Facebook 主页或公共主页链接")
            canonical_url = expanded_fb or sec_uid
            title = f"FB {sec_uid}" if not sec_uid.startswith("http") else sec_uid

    elif platform == "youtube":
        yt_ref = resolve_youtube_video_ref(target_input, allow_bare_id=False)
        yt_chan, yt_ch_url = resolve_youtube_channel_target(target_input)
        if yt_ref is None and not yt_chan:
            yt_ref = resolve_youtube_video_ref(target_input, allow_bare_id=True)
        if kind == "auto":
            kind = "work" if yt_ref else "creator"
        if kind == "work":
            yt_ref = yt_ref or resolve_youtube_video_ref(target_input, allow_bare_id=True)
            if yt_ref is None or not yt_ref.video_id:
                raise HTTPException(400, "无法解析 YouTube 视频链接或 11 位视频 ID")
            item_id = yt_ref.video_id
            canonical_url = yt_ref.canonical_url
            title = f"YT {yt_ref.kind} {yt_ref.video_id}"
        else:
            if looks_like_youtube_video(target_input):
                raise HTTPException(400, "检测到 YouTube 单条视频链接，请切换为「指定作品链接」模式")
            sec_uid = yt_chan
            if not sec_uid:
                raise HTTPException(400, "无法解析 YouTube 频道链接（/@handle 或 /channel/UC...）")
            canonical_url = yt_ch_url or (f"https://www.youtube.com/{sec_uid}" if sec_uid.startswith("@") else target_input)
            title = sec_uid

    return {
        "scope_kind": kind,
        "target_id_ref": item_id if kind == "work" else sec_uid,
        "target_url": canonical_url or target_input,
        "xsec_token": xsec_token,
        "object_nonce_id": object_nonce_id,
        "author_unique_id": author_unique_id,
        "title": title,
        "avatar": avatar,
    }


def _rule_dict(r: WorkGrowthRule) -> dict[str, Any]:
    win_mins = int(getattr(r, "window_minutes", 60) or 60)
    return {
        "id": r.id,
        "watch_id": r.watch_id,
        "name": r.name,
        "label": describe_rule(r.metric, r.condition_type, r.threshold, r.name, window_minutes=win_mins),
        "metric": r.metric,
        "condition_type": r.condition_type,
        "threshold": r.threshold,
        "window_minutes": win_mins,
        "once_per_work": bool(r.once_per_work),
        "enabled": bool(r.enabled),
    }


def _tracked_item_dict(item: WorkTrackedItem) -> dict[str, Any]:
    try:
        approx = json.loads(item.metrics_approx_json or "{}")
        if not isinstance(approx, dict):
            approx = {}
    except Exception:
        approx = {}
    return {
        "id": item.id,
        "watch_id": item.watch_id,
        "platform": item.platform,
        "item_id": item.item_id,
        "title": item.title or item.item_id,
        "author_name": item.author_name,
        "cover_url": thumb_cache.local_thumb_api_url(item.cover_url, platform=item.platform),
        "remote_cover_url": item.cover_url or "",
        "source_url": item.source_url,
        "media_type": item.media_type,
        "publish_time": item.publish_time,
        "play_count": item.play_count,
        "like_count": item.like_count,
        "comment_count": item.comment_count,
        "collect_count": item.collect_count,
        "share_count": item.share_count,
        "play_delta": item.play_delta,
        "like_delta": item.like_delta,
        "comment_delta": item.comment_delta,
        "collect_delta": item.collect_delta,
        "share_delta": item.share_delta,
        "play_rate_per_hour": item.play_rate_per_hour,
        "like_rate_per_hour": item.like_rate_per_hour,
        "comment_rate_per_hour": item.comment_rate_per_hour,
        "collect_rate_per_hour": item.collect_rate_per_hour,
        "share_rate_per_hour": item.share_rate_per_hour,
        "last_interval_seconds": item.last_interval_seconds,
        "last_gap_break": bool(item.last_gap_break),
        "approx_metrics": approx,
        "work_status": str(getattr(item, "work_status", "") or ""),
        "zero_play_alerted": bool(getattr(item, "zero_play_alerted", False)),
        "status_alerted": str(getattr(item, "status_alerted", "") or ""),
        "detail_enriched": bool(getattr(item, "detail_enriched", False)),
        "snapshot_count": item.snapshot_count,
        "first_captured_at": utc_iso(item.first_captured_at),
        "last_captured_at": utc_iso(item.last_captured_at),
        "active_in_scope": bool(item.active_in_scope),
    }


def _watch_dict(
    w: WorkGrowthWatch,
    *,
    rules: list[WorkGrowthRule],
    accounts_map: dict[int, DouyinAccount],
    channels_map: dict[int, NotificationChannel],
) -> dict[str, Any]:
    acc = accounts_map.get(w.account_id) if w.account_id else None
    ch_ids = _parse_channel_ids_json(w.notify_channel_ids_json)
    bound_channels = [
        {"id": cid, "name": (channels_map[cid].name or channels_map[cid].type), "type": channels_map[cid].type, "enabled": channels_map[cid].enabled}
        for cid in ch_ids
        if cid in channels_map
    ]
    return {
        "id": w.id,
        "platform": w.platform,
        "platform_label": PLATFORM_LABELS.get(w.platform, w.platform),
        "scope_kind": w.scope_kind,
        "account_id": w.account_id,
        "account_name": (acc.alias or acc.nickname or acc.douyin_id or f"账号#{acc.id}") if acc else "",
        "account_status": acc.status if acc else "",
        "target_url": w.target_url,
        "target_id_ref": w.target_id_ref,
        "author_unique_id": w.author_unique_id,
        "title": w.title,
        "display_title": w.alias or w.title or w.target_id_ref or f"任务 #{w.id}",
        "avatar": thumb_cache.local_thumb_api_url(w.avatar, platform=w.platform) if w.avatar else "",
        "alias": w.alias,
        "group_name": w.group_name,
        "tags": metadata_service._load_meta_tags(w.tags),
        "recent_works": w.recent_works,
        "recent_days": w.recent_days,
        "enrich_detail_metrics": bool(getattr(w, "enrich_detail_metrics", False)),
        "enrich_detail_limit": int(getattr(w, "enrich_detail_limit", 10) or 10),
        "health_alert_enabled": bool(getattr(w, "health_alert_enabled", False)),
        "zero_play_hours": float(getattr(w, "zero_play_hours", 6.0) or 6.0),
        "interval_seconds": w.interval_seconds,
        "enabled": bool(w.enabled),
        "notify_enabled": bool(w.notify_enabled),
        "notify_channel_ids": ch_ids,
        "bound_channels": bound_channels,
        "notify_payload": parse_notify_payload_json("growth", getattr(w, "notify_payload_json", "{}")),
        "repeat_interval_seconds": w.repeat_interval_seconds,
        "alert_on_baseline": bool(w.alert_on_baseline),
        "merge_notifications": bool(w.merge_notifications),
        "tracked_work_count": w.tracked_work_count,
        "snapshot_count": w.snapshot_count,
        "alert_count": w.alert_count,
        "last_scan_at": utc_iso(w.last_scan_at),
        "last_success_at": utc_iso(w.last_success_at),
        "next_auto_run_at": utc_iso(row_deadline(w, app_runtime.cfg, kind="growth_watch")),
        "last_error": w.last_error,
        "consecutive_failures": w.consecutive_failures,
        "created_at": utc_iso(w.created_at),
        "updated_at": utc_iso(w.updated_at),
        "rules": [_rule_dict(r) for r in rules],
        "capabilities": (PLATFORM_METRIC_CAPS.get(w.platform) or {}).get(w.scope_kind, {}),
    }


def _alert_log_dict(row: WorkGrowthAlertLog, watch_titles: dict[int, str] | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "watch_id": row.watch_id,
        "watch_title": (watch_titles or {}).get(row.watch_id, ""),
        "rule_id": row.rule_id,
        "platform": row.platform,
        "platform_label": PLATFORM_LABELS.get(row.platform, row.platform),
        "item_id": row.item_id,
        "work_title": row.work_title or row.item_id,
        "work_url": row.work_url,
        "rule_label": row.rule_label,
        "metric": row.metric,
        "condition_type": row.condition_type,
        "threshold": row.threshold,
        "current_value": row.current_value,
        "delta_value": row.delta_value,
        "rate_per_hour": row.rate_per_hour,
        "notify_sent": bool(row.notify_sent),
        "notify_detail": row.notify_detail,
        "created_at": utc_iso(row.created_at),
    }


@router.get("/api/growth-watches/capabilities")
async def get_growth_capabilities():
    return {
        "platforms": [
            {"key": pf, "label": PLATFORM_LABELS.get(pf, pf)}
            for pf in SUPPORTED_PLATFORMS
        ],
        "metrics": list(METRIC_SPECS),
        "conditions": list(CONDITION_SPECS),
        "capabilities": PLATFORM_METRIC_CAPS,
        "enrich_capabilities": {
            f"{pf}:{sc}": desc for (pf, sc), desc in ENRICH_DETAIL_CAPS.items()
        },
        "interval_bounds": {
            "min": MIN_INTERVAL_SECONDS,
            "max": MAX_INTERVAL_SECONDS,
            "default": 1800,
        },
    }


@router.post("/api/growth-watches/parse-link")
async def parse_growth_link(body: ParseLinkIn):
    from app.services.link_convert import is_convertible_platform_pair

    raw_text = str(body.text or "").strip()
    if not raw_text:
        raise HTTPException(400, "请输入作品链接或创作者主页链接")
    detected_hint = _detect_platform_hint(raw_text, fallback="douyin")
    pref_pf = str(body.preferred_platform or "").strip().lower()
    explicit_pf = str(body.platform or "").strip().lower()
    converted = False
    if explicit_pf and explicit_pf in SUPPORTED_PLATFORMS:
        platform = explicit_pf
        converted = is_convertible_platform_pair(detected_hint, platform) and detected_hint != platform
    elif pref_pf in {"xhs", "rednote"} and is_convertible_platform_pair(detected_hint, pref_pf):
        platform = pref_pf
        converted = detected_hint != platform
    else:
        platform = detected_hint
    resolved = await _resolve_target(
        platform=platform,
        scope_kind="auto",
        raw_input=raw_text,
        account_id=body.account_id,
    )
    return {
        "ok": True,
        "platform": platform,
        "platform_label": PLATFORM_LABELS.get(platform, platform),
        "converted": converted or (
            platform in {"xhs", "rednote"}
            and bool(resolved.get("target_url"))
            and resolved.get("target_url") != raw_text
        ),
        "source_platform": detected_hint,
        **resolved,
        "capabilities": (PLATFORM_METRIC_CAPS.get(platform) or {}).get(resolved["scope_kind"], {}),
    }


@router.get("/api/growth-watches")
async def list_growth_watches(
    platform: str | None = None,
    enabled: str | None = None,
    q: str = "",
    page: int | None = None,
    page_size: int = 20,
):
    pf = (platform or "").strip().lower()
    if pf in {"all", ""}:
        pf = ""
    query_text = (q or "").strip().lower()
    since_24h = datetime.utcnow() - timedelta(hours=24)

    with get_session() as s:
        stmt = select(WorkGrowthWatch).order_by(WorkGrowthWatch.id.desc())
        if pf:
            stmt = stmt.where(WorkGrowthWatch.platform == pf)
        watches = list(s.exec(stmt).all())

        watch_ids = [int(w.id) for w in watches if w.id is not None]
        rules_by_watch: dict[int, list[WorkGrowthRule]] = {}
        if watch_ids:
            for r in s.exec(
                select(WorkGrowthRule)
                .where(WorkGrowthRule.watch_id.in_(watch_ids))
                .order_by(WorkGrowthRule.id.asc())
            ).all():
                rules_by_watch.setdefault(r.watch_id, []).append(r)

        acc_ids = {int(w.account_id) for w in watches if w.account_id}
        accounts_map = (
            {
                int(a.id): a
                for a in s.exec(select(DouyinAccount).where(DouyinAccount.id.in_(acc_ids))).all()
                if a.id is not None
            }
            if acc_ids else {}
        )
        channels_map = {
            int(c.id): c
            for c in s.exec(select(NotificationChannel)).all()
            if c.id is not None
        }

        alert_q = select(func.count(WorkGrowthAlertLog.id)).where(WorkGrowthAlertLog.created_at >= since_24h)
        if pf:
            alert_q = alert_q.where(WorkGrowthAlertLog.platform == pf)
        alerts_24h = int(s.exec(alert_q).one() or 0)

        items = [
            _watch_dict(
                w,
                rules=rules_by_watch.get(int(w.id or 0), []),
                accounts_map=accounts_map,
                channels_map=channels_map,
            )
            for w in watches
        ]

    # KPI 基于当前平台范围（不含搜索过滤）
    kpi = {
        "total_watches": len(items),
        "active_watches": sum(1 for it in items if it["enabled"]),
        "paused_watches": sum(1 for it in items if not it["enabled"]),
        "error_watches": sum(1 for it in items if it["last_error"]),
        "tracked_works": sum(int(it["tracked_work_count"] or 0) for it in items),
        "total_snapshots": sum(int(it["snapshot_count"] or 0) for it in items),
        "alerts_24h": alerts_24h,
    }

    if enabled == "true":
        items = [it for it in items if it["enabled"]]
    elif enabled == "false":
        items = [it for it in items if not it["enabled"]]
    elif enabled == "error":
        items = [it for it in items if it["last_error"]]

    if query_text:
        items = [
            it for it in items
            if query_text in str(it["display_title"]).lower()
            or query_text in str(it["target_id_ref"]).lower()
            or query_text in str(it["account_name"]).lower()
            or query_text in str(it["platform_label"]).lower()
        ]

    total = len(items)
    if page is not None:
        safe_page = max(1, int(page or 1))
        safe_size = max(1, min(100, int(page_size or 20)))
        pages = max(1, (total + safe_size - 1) // safe_size)
        safe_page = min(safe_page, pages)
        start = (safe_page - 1) * safe_size
        return {
            "kpi": kpi,
            "items": items[start:start + safe_size],
            "page": safe_page,
            "page_size": safe_size,
            "total": total,
            "pages": pages,
            "has_prev": safe_page > 1,
            "has_next": safe_page < pages,
        }
    return {"kpi": kpi, "items": items, "total": total}


@router.get("/api/growth-watches/alerts")
async def list_growth_alerts(
    platform: str | None = None,
    watch_id: int | None = None,
    page: int = 1,
    page_size: int | None = None,
    limit: int = 100,
):
    pf = (platform or "").strip().lower()
    if pf in {"all", ""}:
        pf = ""
    with get_session() as s:
        filters = []
        if pf:
            filters.append(WorkGrowthAlertLog.platform == pf)
        if watch_id:
            filters.append(WorkGrowthAlertLog.watch_id == watch_id)
        total = int(
            s.exec(select(func.count(WorkGrowthAlertLog.id)).where(*filters)).one() or 0
        )
        stmt = (
            select(WorkGrowthAlertLog)
            .where(*filters)
            .order_by(WorkGrowthAlertLog.created_at.desc(), WorkGrowthAlertLog.id.desc())
        )
        if page_size is not None:
            safe_size = max(1, min(200, int(page_size or 20)))
            pages = max(1, (total + safe_size - 1) // safe_size)
            safe_page = min(max(1, int(page or 1)), pages)
            rows = list(s.exec(stmt.offset((safe_page - 1) * safe_size).limit(safe_size)).all())
        else:
            safe_size = max(1, min(int(limit or 100), 500))
            safe_page = 1
            pages = max(1, (total + safe_size - 1) // safe_size)
            rows = list(s.exec(stmt.limit(safe_size)).all())
        wids = {int(r.watch_id) for r in rows if r.watch_id}
        watch_titles = (
            {
                int(w.id): (w.alias or w.title or w.target_id_ref or f"任务 #{w.id}")
                for w in s.exec(select(WorkGrowthWatch).where(WorkGrowthWatch.id.in_(wids))).all()
                if w.id is not None
            }
            if wids else {}
        )
        return {
            "items": [_alert_log_dict(r, watch_titles) for r in rows],
            "page": safe_page,
            "page_size": safe_size,
            "total": total,
            "pages": pages,
            "has_prev": safe_page > 1,
            "has_next": safe_page < pages,
        }


@router.get("/api/growth-watches/export.xlsx")
def export_growth_overview_xlsx(platform: str | None = None):
    """导出全部或当前平台的增长监控汇总 Excel 报表。"""
    pf = (platform or "").strip().lower()
    if pf in {"all", ""}:
        pf = ""
    with get_session() as s:
        w_stmt = select(WorkGrowthWatch).order_by(WorkGrowthWatch.id.desc())
        i_stmt = select(WorkTrackedItem).order_by(WorkTrackedItem.last_captured_at.desc())
        a_stmt = select(WorkGrowthAlertLog).order_by(WorkGrowthAlertLog.created_at.desc()).limit(1000)
        if pf:
            w_stmt = w_stmt.where(WorkGrowthWatch.platform == pf)
            i_stmt = i_stmt.where(WorkTrackedItem.platform == pf)
            a_stmt = a_stmt.where(WorkGrowthAlertLog.platform == pf)
        watches = list(s.exec(w_stmt).all())
        items = list(s.exec(i_stmt).all())
        alerts = list(s.exec(a_stmt).all())

    from app.reporting import REPORT_MIME, build_growth_overview_report
    payload = build_growth_overview_report(watches=watches, items=items, alerts=alerts)
    pf_slug = pf or "all"
    filename = f"creatorhub_growth_overview_{pf_slug}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    return StreamingResponse(
        iter([payload]),
        media_type=REPORT_MIME,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload)),
        },
    )


@router.get("/api/growth-watches/health-summary")
async def get_growth_health_summary(platform: str | None = None):
    """自有账号「作品健康（0播/异常）与增长监控」统一收口视图。"""
    pf = (platform or "").strip().lower()
    if pf in {"all", ""}:
        pf = ""
    with get_session() as s:
        acc_stmt = select(DouyinAccount).order_by(DouyinAccount.pinned.desc(), DouyinAccount.id.asc())
        if pf:
            acc_stmt = acc_stmt.where(DouyinAccount.platform == pf)
        accounts = list(s.exec(acc_stmt).all())
        acc_ids = [int(a.id) for a in accounts if a.id is not None]

        # 已建立本账号增长监控的任务映射
        own_watches: dict[int, WorkGrowthWatch] = {}
        if acc_ids:
            for w in s.exec(
                select(WorkGrowthWatch).where(
                    WorkGrowthWatch.scope_kind == "account",
                    WorkGrowthWatch.account_id.in_(acc_ids),
                )
            ).all():
                if w.account_id is not None:
                    own_watches[int(w.account_id)] = w

        # 统计各账号在 AccountWork 中的作品与异常数
        works_by_acc: dict[int, list[AccountWork]] = {}
        if acc_ids:
            for aw in s.exec(select(AccountWork).where(AccountWork.account_id.in_(acc_ids))).all():
                works_by_acc.setdefault(int(aw.account_id), []).append(aw)

        # 统计各本账号增长监控在 WorkTrackedItem 中的异常数
        tracked_abnormal_by_watch: dict[int, tuple[int, int]] = {}
        w_ids = [int(w.id) for w in own_watches.values() if w.id is not None]
        if w_ids:
            for it in s.exec(select(WorkTrackedItem).where(WorkTrackedItem.watch_id.in_(w_ids))).all():
                z_cnt, s_cnt = tracked_abnormal_by_watch.get(int(it.watch_id), (0, 0))
                if getattr(it, "zero_play_alerted", False):
                    z_cnt += 1
                st_v = str(getattr(it, "work_status", "") or "")
                if getattr(it, "status_alerted", "") or (st_v and any(k in st_v for k in BAD_WORK_STATUS_KEYWORDS)):
                    s_cnt += 1
                tracked_abnormal_by_watch[int(it.watch_id)] = (z_cnt, s_cnt)

        rows: list[dict[str, Any]] = []
        adopted_count = 0
        health_enabled_count = 0
        total_zero_play = 0
        total_bad_status = 0

        for acc in accounts:
            if acc.id is None:
                continue
            aid = int(acc.id)
            w = own_watches.get(aid)
            aws = works_by_acc.get(aid, [])
            aw_zero = sum(1 for x in aws if x.zero_play_alerted)
            aw_bad = sum(
                1 for x in aws
                if x.status_alerted or (x.status and any(k in x.status for k in BAD_WORK_STATUS_KEYWORDS))
            )
            tr_zero, tr_bad = tracked_abnormal_by_watch.get(int(w.id), (0, 0)) if (w and w.id) else (0, 0)
            z_final = max(aw_zero, tr_zero)
            b_final = max(aw_bad, tr_bad)
            total_zero_play += z_final
            total_bad_status += b_final
            if w is not None:
                adopted_count += 1
                if getattr(w, "health_alert_enabled", False):
                    health_enabled_count += 1

            rows.append({
                "account_id": aid,
                "platform": acc.platform,
                "platform_label": PLATFORM_LABELS.get(acc.platform, acc.platform),
                "display_name": acc.alias or acc.nickname or acc.douyin_id or f"账号 #{aid}",
                "avatar": thumb_cache.local_thumb_api_url(acc.avatar, platform=acc.platform) if acc.avatar else "",
                "status": acc.status,
                "account_role": acc.account_role or "hybrid",
                "synced_works_count": len(aws),
                "zero_play_count": z_final,
                "bad_status_count": b_final,
                "watch_id": int(w.id) if (w and w.id is not None) else None,
                "watch_enabled": bool(w.enabled) if w is not None else False,
                "health_alert_enabled": bool(getattr(w, "health_alert_enabled", False)) if w is not None else False,
                "enrich_detail_metrics": bool(getattr(w, "enrich_detail_metrics", False)) if w is not None else False,
                "zero_play_hours": float(getattr(w, "zero_play_hours", 6.0) or 6.0) if w is not None else 6.0,
                "tracked_work_count": int(w.tracked_work_count or 0) if w is not None else 0,
                "last_success_at": utc_iso(w.last_success_at) if w is not None else None,
                "can_enrich": (acc.platform, "account") in ENRICH_DETAIL_CAPS,
            })

    legacy_health_on = bool(getattr(app_runtime.cfg.engine, "work_health_enabled", False))
    return {
        "legacy_work_health_enabled": legacy_health_on,
        "summary": {
            "total_accounts": len(rows),
            "adopted_accounts": adopted_count,
            "health_enabled_accounts": health_enabled_count,
            "zero_play_works": total_zero_play,
            "bad_status_works": total_bad_status,
        },
        "items": rows,
    }


@router.post("/api/growth-watches/adopt-account")
async def adopt_account_into_growth_monitor(body: AdoptAccountIn):
    """一键将已登录自有账号接入统一「作品增长 + 0播/异常健康监控」。"""
    _validate_bounds(
        interval_seconds=body.interval_seconds,
        recent_works=body.recent_works,
        recent_days=body.recent_days,
        zero_play_hours=body.zero_play_hours,
    )
    with get_session() as s:
        acc = s.get(DouyinAccount, body.account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        if acc.status == "invalid":
            raise HTTPException(400, "账号登录态已失效，请先重新登录")
        existing = s.exec(
            select(WorkGrowthWatch).where(
                WorkGrowthWatch.scope_kind == "account",
                WorkGrowthWatch.account_id == body.account_id,
            )
        ).first()
        now = datetime.utcnow()
        created = False
        if existing is not None:
            existing.enabled = True
            existing.health_alert_enabled = True
            existing.zero_play_hours = float(body.zero_play_hours)
            if body.enrich_detail_metrics and (acc.platform, "account") in ENRICH_DETAIL_CAPS:
                existing.enrich_detail_metrics = True
            existing.updated_at = now
            s.add(existing)
            s.commit()
            s.refresh(existing)
            watch_id = int(existing.id)
        else:
            created = True
            target_ref = str(acc.sec_uid or acc.douyin_id or acc.uid or f"acc:{acc.id}")
            title = acc.alias or acc.nickname or acc.douyin_id or f"{PLATFORM_LABELS.get(acc.platform, acc.platform)}账号 #{acc.id}"
            watch = WorkGrowthWatch(
                platform=acc.platform,
                scope_kind="account",
                account_id=acc.id,
                target_url="",
                target_id_ref=target_ref,
                title=title[:160],
                avatar=(acc.avatar or "")[:1000],
                recent_works=int(body.recent_works),
                recent_days=int(body.recent_days),
                enrich_detail_metrics=bool(body.enrich_detail_metrics and (acc.platform, "account") in ENRICH_DETAIL_CAPS),
                enrich_detail_limit=10,
                health_alert_enabled=True,
                zero_play_hours=float(body.zero_play_hours),
                interval_seconds=int(body.interval_seconds),
                enabled=True,
                notify_enabled=True,
                notify_channel_ids_json="[]",
                repeat_interval_seconds=3600,
                alert_on_baseline=False,
                merge_notifications=True,
                created_at=now,
                updated_at=now,
            )
            s.add(watch)
            s.commit()
            s.refresh(watch)
            watch_id = int(watch.id)

            # 自动附带 1 条温和的起量默认规则（可随时编辑调整）
            caps = (PLATFORM_METRIC_CAPS.get(acc.platform) or {}).get("account", {})
            default_metric = "play_count" if caps.get("play_count") == "supported" else "like_count"
            s.add(WorkGrowthRule(
                watch_id=watch_id,
                name="",
                metric=default_metric,
                condition_type="total",
                threshold=10000.0 if default_metric == "play_count" else 500.0,
                window_minutes=60,
                once_per_work=True,
                enabled=True,
                created_at=now,
            ))
            s.commit()

    if body.scan_now and app_runtime.engine is not None:
        try:
            asyncio.create_task(app_runtime.engine.scan_growth_watch(watch_id))
        except RuntimeError:
            pass
    return {"ok": True, "watch_id": watch_id, "created": created}


@router.post("/api/growth-watches")
async def create_growth_watch(body: GrowthWatchCreate):
    scope_kind = str(body.scope_kind or "account").strip().lower()
    if scope_kind not in SCOPE_KINDS:
        raise HTTPException(400, "监控范围类型须为 account（本账号）、creator（创作者主页）或 work（指定作品）")

    raw_platform = str(body.platform or "").strip().lower()
    if raw_platform not in SUPPORTED_PLATFORMS:
        if body.url_or_id:
            raw_platform = _detect_platform_hint(body.url_or_id, fallback="douyin")
        else:
            raise HTTPException(400, f"不支持的平台：{body.platform}")
    platform = raw_platform

    _validate_bounds(
        interval_seconds=body.interval_seconds,
        recent_works=body.recent_works,
        recent_days=body.recent_days,
        repeat_interval_seconds=body.repeat_interval_seconds,
        enrich_detail_limit=body.enrich_detail_limit,
        zero_play_hours=body.zero_play_hours,
    )
    cleaned_rules = _validate_rules(body.rules)
    channel_ids = _clean_channel_ids(body.notify_channel_ids)

    target_id_ref = ""
    target_url = ""
    xsec_token = ""
    object_nonce_id = ""
    author_unique_id = ""
    title = ""
    avatar = ""

    if scope_kind == "account":
        if not body.account_id:
            raise HTTPException(400, "「已登录本账号」模式必须选择一个已登录账号")
    else:
        resolved = await _resolve_target(
            platform=platform,
            scope_kind=scope_kind,
            raw_input=body.url_or_id,
            account_id=body.account_id,
        )
        target_id_ref = resolved["target_id_ref"]
        target_url = resolved["target_url"]
        xsec_token = resolved["xsec_token"]
        object_nonce_id = resolved["object_nonce_id"]
        author_unique_id = resolved["author_unique_id"]
        title = resolved["title"]
        avatar = resolved["avatar"]

    with get_session() as s:
        acc = s.get(DouyinAccount, body.account_id) if body.account_id else None
        if scope_kind == "account":
            if not acc or acc.platform != platform:
                raise HTTPException(400, "所选账号不存在或与平台不匹配")
            if acc.status == "invalid":
                raise HTTPException(400, "所选账号登录态已失效，请重新登录")
            target_id_ref = str(acc.sec_uid or acc.douyin_id or acc.uid or f"acc:{acc.id}")
            title = acc.alias or acc.nickname or acc.douyin_id or f"{PLATFORM_LABELS.get(platform, platform)}账号 #{acc.id}"
            avatar = acc.avatar or ""
        else:
            # 平台登录前置要求（与主页监控/评论监控一致，B站/YouTube/Twitter 单视频允许无账号尝试，但推荐绑定账号）
            need_account = platform in {"douyin", "xhs", "rednote", "kuaishou", "tiktok", "instagram", "facebook"}
            if need_account and not body.account_id:
                raise HTTPException(400, f"{PLATFORM_LABELS.get(platform, platform)} 增长监控请选择已登录账号")
            if body.account_id:
                if not acc or acc.platform != platform or acc.status != "active":
                    raise HTTPException(400, "所选账号不存在、平台不匹配或登录态已失效")
                # 发布主号保护：不允许用 publish 角色账号高频盯外部他人主页
                if (
                    scope_kind == "creator"
                    and str(acc.account_role or "hybrid").strip().lower() == "publish"
                    and target_id_ref not in {acc.sec_uid, acc.uid, acc.douyin_id}
                ):
                    raise HTTPException(
                        400,
                        "该账号角色为「发布主号 (publish)」，禁止绑定外部竞品主页增长监控以免牵连主号；请改选「采集号」或「混合号」",
                    )

        # 校验去重
        dup_q = select(WorkGrowthWatch).where(
            WorkGrowthWatch.platform == platform,
            WorkGrowthWatch.scope_kind == scope_kind,
            WorkGrowthWatch.target_id_ref == target_id_ref,
        )
        if body.account_id:
            dup_q = dup_q.where(WorkGrowthWatch.account_id == body.account_id)
        else:
            dup_q = dup_q.where(WorkGrowthWatch.account_id.is_(None))
        if s.exec(dup_q).first() is not None:
            raise HTTPException(409, "已存在相同的作品增长监控任务，请直接编辑原任务或修改预警规则")

        now = datetime.utcnow()
        watch = WorkGrowthWatch(
            platform=platform,
            scope_kind=scope_kind,
            account_id=body.account_id,
            target_url=target_url,
            target_id_ref=target_id_ref,
            xsec_token=xsec_token,
            object_nonce_id=object_nonce_id,
            author_unique_id=author_unique_id,
            title=title[:160],
            avatar=avatar[:1000],
            alias=str(body.alias or "").strip()[:80],
            group_name=metadata_service._meta_text(body.group_name, 40),
            tags=metadata_service._dump_meta_tags(body.tags),
            recent_works=0 if scope_kind == "work" else int(body.recent_works),
            recent_days=0 if scope_kind == "work" else int(body.recent_days),
            enrich_detail_metrics=bool(body.enrich_detail_metrics) if scope_kind != "work" else False,
            enrich_detail_limit=max(1, min(20, int(body.enrich_detail_limit or 10))),
            health_alert_enabled=bool(body.health_alert_enabled),
            zero_play_hours=float(body.zero_play_hours or 6.0),
            interval_seconds=int(body.interval_seconds),
            enabled=bool(body.enabled),
            notify_enabled=bool(body.notify_enabled),
            notify_channel_ids_json=json.dumps(channel_ids),
            notify_payload_json=dump_notify_payload("growth", body.notify_payload, strict=True),
            repeat_interval_seconds=int(body.repeat_interval_seconds),
            alert_on_baseline=bool(body.alert_on_baseline),
            merge_notifications=bool(body.merge_notifications),
            created_at=now,
            updated_at=now,
        )
        s.add(watch)
        s.commit()
        s.refresh(watch)

        saved_rules: list[WorkGrowthRule] = []
        for r in cleaned_rules:
            rule = WorkGrowthRule(
                watch_id=int(watch.id),
                name=r["name"],
                metric=r["metric"],
                condition_type=r["condition_type"],
                threshold=r["threshold"],
                window_minutes=r["window_minutes"],
                once_per_work=r["once_per_work"],
                enabled=r["enabled"],
                created_at=now,
            )
            s.add(rule)
            saved_rules.append(rule)
        if saved_rules:
            s.commit()
            for rule in saved_rules:
                s.refresh(rule)

        accounts_map = {int(acc.id): acc} if (acc is not None and acc.id is not None) else {}
        channels_map = {int(c.id): c for c in s.exec(select(NotificationChannel)).all() if c.id is not None}
        watch_id = int(watch.id)
        payload = _watch_dict(watch, rules=saved_rules, accounts_map=accounts_map, channels_map=channels_map)

    if body.scan_now and body.enabled and app_runtime.engine is not None:
        try:
            _enqueue_growth_watch_scan_bg(
                watch_id,
                label=str(payload.get("display_title") or payload.get("alias") or payload.get("title") or f"增长监控 #{watch_id}"),
                platform=str(payload.get("platform") or ""),
                account_id=payload.get("account_id"),
            )
        except RuntimeError:
            pass

    return {"ok": True, "item": payload}


@router.get("/api/growth-watches/{watch_id}")
async def get_growth_watch_detail(watch_id: int, include_inactive: bool = True):
    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")
        rules = list(
            s.exec(
                select(WorkGrowthRule)
                .where(WorkGrowthRule.watch_id == watch_id)
                .order_by(WorkGrowthRule.id.asc())
            ).all()
        )
        acc = s.get(DouyinAccount, w.account_id) if w.account_id else None
        accounts_map = {int(acc.id): acc} if (acc is not None and acc.id is not None) else {}
        channels_map = {int(c.id): c for c in s.exec(select(NotificationChannel)).all() if c.id is not None}

        item_stmt = select(WorkTrackedItem).where(WorkTrackedItem.watch_id == watch_id)
        if not include_inactive:
            item_stmt = item_stmt.where(WorkTrackedItem.active_in_scope == True)  # noqa: E712
        tracked_items = list(
            s.exec(
                item_stmt.order_by(
                    WorkTrackedItem.active_in_scope.desc(),
                    WorkTrackedItem.publish_time.desc(),
                    WorkTrackedItem.last_captured_at.desc(),
                )
            ).all()
        )
        recent_alerts = list(
            s.exec(
                select(WorkGrowthAlertLog)
                .where(WorkGrowthAlertLog.watch_id == watch_id)
                .order_by(WorkGrowthAlertLog.created_at.desc(), WorkGrowthAlertLog.id.desc())
                .limit(50)
            ).all()
        )
        watch_title = w.alias or w.title or w.target_id_ref or f"任务 #{w.id}"
        return {
            "watch": _watch_dict(w, rules=rules, accounts_map=accounts_map, channels_map=channels_map),
            "items": [_tracked_item_dict(it) for it in tracked_items],
            "alerts": [_alert_log_dict(al, {watch_id: watch_title}) for al in recent_alerts],
        }


@router.patch("/api/growth-watches/{watch_id}")
async def update_growth_watch(watch_id: int, body: GrowthWatchUpdate):
    _validate_bounds(
        interval_seconds=body.interval_seconds,
        recent_works=body.recent_works,
        recent_days=body.recent_days,
        repeat_interval_seconds=body.repeat_interval_seconds,
        enrich_detail_limit=body.enrich_detail_limit,
        zero_play_hours=body.zero_play_hours,
    )
    cleaned_rules = _validate_rules(body.rules) if body.rules is not None else None

    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")

        if body.account_id is not None:
            if body.account_id == 0:
                if w.scope_kind == "account":
                    raise HTTPException(400, "本账号监控必须绑定有效登录账号")
                w.account_id = None
            else:
                acc = s.get(DouyinAccount, body.account_id)
                if not acc or acc.platform != w.platform or acc.status != "active":
                    raise HTTPException(400, "所选账号不存在、平台不匹配或登录态已失效")
                if (
                    w.scope_kind == "creator"
                    and str(acc.account_role or "hybrid").strip().lower() == "publish"
                    and w.target_id_ref not in {acc.sec_uid, acc.uid, acc.douyin_id}
                ):
                    raise HTTPException(400, "发布主号禁止绑定外部创作者主页监控，请选择采集号或混合号")
                w.account_id = body.account_id

        if body.recent_works is not None and w.scope_kind != "work":
            w.recent_works = int(body.recent_works)
        if body.recent_days is not None and w.scope_kind != "work":
            w.recent_days = int(body.recent_days)
        if body.enrich_detail_metrics is not None and w.scope_kind != "work":
            w.enrich_detail_metrics = bool(body.enrich_detail_metrics)
        if body.enrich_detail_limit is not None:
            w.enrich_detail_limit = max(1, min(20, int(body.enrich_detail_limit)))
        if body.health_alert_enabled is not None:
            w.health_alert_enabled = bool(body.health_alert_enabled)
        if body.zero_play_hours is not None:
            w.zero_play_hours = float(body.zero_play_hours)
        if body.interval_seconds is not None:
            w.interval_seconds = int(body.interval_seconds)
        if body.enabled is not None:
            if body.enabled and w.account_id:
                bound_acc = s.get(DouyinAccount, w.account_id)
                if not bound_acc or bound_acc.platform != w.platform or bound_acc.status != "active":
                    raise HTTPException(400, "绑定账号不存在或登录态已失效，无法启用增长监控；请先重新登录或更换有效账号")
            w.enabled = bool(body.enabled)
        if body.notify_enabled is not None:
            w.notify_enabled = bool(body.notify_enabled)
        if body.notify_channel_ids is not None:
            w.notify_channel_ids_json = json.dumps(_clean_channel_ids(body.notify_channel_ids))
        if body.notify_payload is not None:
            w.notify_payload_json = dump_notify_payload("growth", body.notify_payload, strict=True)
        if body.repeat_interval_seconds is not None:
            w.repeat_interval_seconds = int(body.repeat_interval_seconds)
        if body.alert_on_baseline is not None:
            w.alert_on_baseline = bool(body.alert_on_baseline)
        if body.merge_notifications is not None:
            w.merge_notifications = bool(body.merge_notifications)
        if body.alias is not None:
            w.alias = str(body.alias).strip()[:80]
        if body.group_name is not None:
            w.group_name = metadata_service._meta_text(body.group_name, 40)
        if body.tags is not None:
            w.tags = metadata_service._dump_meta_tags(body.tags)

        now = datetime.utcnow()
        w.updated_at = now
        s.add(w)

        if cleaned_rules is not None:
            existing_rules = {
                int(r.id): r
                for r in s.exec(select(WorkGrowthRule).where(WorkGrowthRule.watch_id == watch_id)).all()
                if r.id is not None
            }
            kept_ids: set[int] = set()
            for item in cleaned_rules:
                rid = item.get("id")
                if rid and int(rid) in existing_rules:
                    rule = existing_rules[int(rid)]
                    changed_core = (
                        rule.metric != item["metric"]
                        or rule.condition_type != item["condition_type"]
                        or float(rule.threshold) != float(item["threshold"])
                        or int(getattr(rule, "window_minutes", 60) or 60) != int(item["window_minutes"])
                    )
                    rule.name = item["name"]
                    rule.metric = item["metric"]
                    rule.condition_type = item["condition_type"]
                    rule.threshold = item["threshold"]
                    rule.window_minutes = item["window_minutes"]
                    rule.once_per_work = item["once_per_work"]
                    rule.enabled = item["enabled"]
                    s.add(rule)
                    kept_ids.add(int(rid))
                    if changed_core:
                        # 规则目标值或指标改变后重置该规则的历史里程碑完成态，确保新阈值可生效
                        for st in s.exec(
                            select(WorkGrowthAlertState).where(
                                WorkGrowthAlertState.watch_id == watch_id,
                                WorkGrowthAlertState.rule_id == int(rid),
                            )
                        ).all():
                            st.completed_once = False
                            st.last_triggered_at = None
                            s.add(st)
                else:
                    new_rule = WorkGrowthRule(
                        watch_id=watch_id,
                        name=item["name"],
                        metric=item["metric"],
                        condition_type=item["condition_type"],
                        threshold=item["threshold"],
                        window_minutes=item["window_minutes"],
                        once_per_work=item["once_per_work"],
                        enabled=item["enabled"],
                        created_at=now,
                    )
                    s.add(new_rule)
            for old_id, old_rule in existing_rules.items():
                if old_id not in kept_ids:
                    for st in s.exec(
                        select(WorkGrowthAlertState).where(
                            WorkGrowthAlertState.watch_id == watch_id,
                            WorkGrowthAlertState.rule_id == old_id,
                        )
                    ).all():
                        s.delete(st)
                    s.delete(old_rule)

        s.commit()
        s.refresh(w)
        rules = list(
            s.exec(
                select(WorkGrowthRule)
                .where(WorkGrowthRule.watch_id == watch_id)
                .order_by(WorkGrowthRule.id.asc())
            ).all()
        )
        acc = s.get(DouyinAccount, w.account_id) if w.account_id else None
        accounts_map = {int(acc.id): acc} if (acc is not None and acc.id is not None) else {}
        channels_map = {int(c.id): c for c in s.exec(select(NotificationChannel)).all() if c.id is not None}
        return {"ok": True, "item": _watch_dict(w, rules=rules, accounts_map=accounts_map, channels_map=channels_map)}


def _enqueue_growth_watch_scan_bg(
    watch_id: int,
    *,
    label: str,
    platform: str,
    account_id: int | None,
) -> dict[str, Any]:
    task_key = f"growth_watch_scan:{watch_id}"
    if f"gw:{watch_id}" in getattr(app_runtime.engine, "_inflight", set()):
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="growth_scan",
        title=f"增长监控采集 · {label}"[:120],
        platform=platform,
        account_id=account_id,
        source_tab="growth-monitor",
        status="running",
        phase="scanning",
        phase_label="正在后台采集作品增长快照…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"watch_id": watch_id},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.scan_growth_watch(watch_id)
            if not isinstance(res, dict):
                res = {"ok": True, "saved": 0}
            err = str(res.get("error") or "")
            saved = int(res.get("saved") or 0)
            alerts = int(res.get("alerts_triggered") or 0)
            if res.get("skipped") and not saved:
                skip_note = res.get("skipped") if isinstance(res.get("skipped"), str) else ""
                phase_label = str(res.get("reason") or skip_note or "采集已延后")
                st = "skipped"
            elif (not res.get("ok") or err) and not saved:
                phase_label = "增长快照采集未成功"
                st = "failed"
            else:
                alert_note = f"，命中 {alerts} 条预警" if alerts else ""
                phase_label = f"完成 · 已记录 {saved} 条作品快照{alert_note}"
                st = "completed"
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="growth_scan",
                title=f"增长监控采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="growth-monitor",
                status=st,
                phase=st,
                phase_label=phase_label,
                error=err[:400],
                determinate=(st == "completed"),
                percent=100.0 if st == "completed" else None,
                cancelable=False,
                extra={"watch_id": watch_id, "result": res},
            )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="growth_scan",
                title=f"增长监控采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="growth-monitor",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
            )
            raise
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="growth_scan",
                title=f"增长监控采集 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="growth-monitor",
                status="failed",
                phase="failed",
                phase_label="增长快照采集失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"watch_id": watch_id},
            )

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


@router.delete("/api/growth-watches/{watch_id}")
async def delete_growth_watch(watch_id: int):
    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            progress_hub.remove(f"growth_watch_scan:{watch_id}")
            raise HTTPException(404, "增长监控任务不存在")
        for model in (WorkGrowthRule, WorkTrackedItem, WorkMetricSnapshot, WorkGrowthAlertState, WorkGrowthAlertLog):
            for row in s.exec(select(model).where(model.watch_id == watch_id)).all():
                s.delete(row)
        s.delete(w)
        s.commit()
    progress_hub.remove(f"growth_watch_scan:{watch_id}")
    return {"ok": True}


@router.post("/api/growth-watches/{watch_id}/scan")
async def trigger_growth_watch_scan(watch_id: int, async_mode: bool = False):
    if app_runtime.engine is None:
        raise HTTPException(503, "后台监控引擎未就绪")
    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if w is None:
            raise HTTPException(404, "增长监控任务不存在")
        if w.account_id:
            acc = s.get(DouyinAccount, w.account_id)
            if not acc or acc.platform != w.platform or acc.status != "active":
                raise HTTPException(400, "绑定账号不存在或登录态已失效，无法立即采集；请先重新登录或更换有效账号")
        label = str(w.alias or w.title or w.target_id_ref or f"增长监控 #{watch_id}")
        platform = str(w.platform or "")
        account_id = w.account_id
    if not async_mode:
        return await app_runtime.engine.scan_growth_watch(watch_id)
    return _enqueue_growth_watch_scan_bg(
        watch_id,
        label=label,
        platform=platform,
        account_id=account_id,
    )


@router.get("/api/growth-watches/{watch_id}/items/{item_id}/trend")
async def get_work_growth_trend(
    watch_id: int,
    item_id: str,
    days: int = 30,
    limit: int = 400,
):
    days = max(1, min(int(days or 30), 365))
    limit = max(10, min(int(limit or 400), 2000))
    cutoff = datetime.utcnow() - timedelta(days=days)

    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")
        tracked = s.exec(
            select(WorkTrackedItem).where(
                WorkTrackedItem.watch_id == watch_id,
                WorkTrackedItem.item_id == item_id,
            )
        ).first()
        if not tracked:
            raise HTTPException(404, "该监控任务下未找到此作品记录")

        # 先按倒序截取最新 limit 条再翻正序，保证始终保留最新点
        snaps = list(
            s.exec(
                select(WorkMetricSnapshot)
                .where(
                    WorkMetricSnapshot.watch_id == watch_id,
                    WorkMetricSnapshot.item_id == item_id,
                    WorkMetricSnapshot.captured_at >= cutoff,
                )
                .order_by(WorkMetricSnapshot.captured_at.desc(), WorkMetricSnapshot.id.desc())
                .limit(limit)
            ).all()
        )
        snaps.reverse()

        item_alerts = list(
            s.exec(
                select(WorkGrowthAlertLog)
                .where(
                    WorkGrowthAlertLog.watch_id == watch_id,
                    WorkGrowthAlertLog.item_id == item_id,
                    WorkGrowthAlertLog.created_at >= cutoff,
                )
                .order_by(WorkGrowthAlertLog.created_at.asc())
                .limit(100)
            ).all()
        )

        # 判断各指标在该作品历史快照中是否出现过真实有效值
        available_metrics = [
            mk for mk in METRIC_KEYS
            if any(getattr(sp, mk) is not None for sp in snaps)
        ]

        points = [
            {
                "id": sp.id,
                "captured_at": utc_iso(sp.captured_at),
                "play_count": sp.play_count,
                "like_count": sp.like_count,
                "comment_count": sp.comment_count,
                "collect_count": sp.collect_count,
                "share_count": sp.share_count,
                "play_delta": sp.play_delta,
                "like_delta": sp.like_delta,
                "comment_delta": sp.comment_delta,
                "collect_delta": sp.collect_delta,
                "share_delta": sp.share_delta,
                "play_rate_per_hour": sp.play_rate_per_hour,
                "like_rate_per_hour": sp.like_rate_per_hour,
                "comment_rate_per_hour": sp.comment_rate_per_hour,
                "collect_rate_per_hour": sp.collect_rate_per_hour,
                "share_rate_per_hour": sp.share_rate_per_hour,
                "interval_seconds": sp.interval_seconds,
                "is_baseline": bool(sp.is_baseline),
                "is_gap_break": bool(sp.is_gap_break),
                "is_approx": bool(sp.is_approx),
                "source": sp.source,
            }
            for sp in snaps
        ]

        return {
            "item": _tracked_item_dict(tracked),
            "available_metrics": available_metrics,
            "points": points,
            "alerts": [_alert_log_dict(al) for al in item_alerts],
        }


@router.get("/api/growth-watches/{watch_id}/compare")
async def compare_work_growth_trends(
    watch_id: int,
    item_ids: str = "",
    days: int = 30,
    limit_per_item: int = 240,
):
    """二期多作品同屏趋势对比接口（最多同时对比 5 条作品）。"""
    days = max(1, min(int(days or 30), 365))
    limit_per_item = max(10, min(int(limit_per_item or 240), 600))
    cutoff = datetime.utcnow() - timedelta(days=days)
    wanted = [x.strip() for x in str(item_ids or "").split(",") if x.strip()][:5]
    if not wanted:
        raise HTTPException(400, "请至少选择 1 条作品进行对比")

    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")
        tracked_rows = {
            row.item_id: row
            for row in s.exec(
                select(WorkTrackedItem).where(
                    WorkTrackedItem.watch_id == watch_id,
                    WorkTrackedItem.item_id.in_(wanted),
                )
            ).all()
        }
        series: list[dict[str, Any]] = []
        for iid in wanted:
            tr = tracked_rows.get(iid)
            if tr is None:
                continue
            snaps = list(
                s.exec(
                    select(WorkMetricSnapshot)
                    .where(
                        WorkMetricSnapshot.watch_id == watch_id,
                        WorkMetricSnapshot.item_id == iid,
                        WorkMetricSnapshot.captured_at >= cutoff,
                    )
                    .order_by(WorkMetricSnapshot.captured_at.desc(), WorkMetricSnapshot.id.desc())
                    .limit(limit_per_item)
                ).all()
            )
            snaps.reverse()
            series.append({
                "item": _tracked_item_dict(tr),
                "points": [
                    {
                        "id": sp.id,
                        "captured_at": utc_iso(sp.captured_at),
                        "play_count": sp.play_count,
                        "like_count": sp.like_count,
                        "comment_count": sp.comment_count,
                        "collect_count": sp.collect_count,
                        "share_count": sp.share_count,
                        "play_delta": sp.play_delta,
                        "like_delta": sp.like_delta,
                        "comment_delta": sp.comment_delta,
                        "collect_delta": sp.collect_delta,
                        "share_delta": sp.share_delta,
                        "play_rate_per_hour": sp.play_rate_per_hour,
                        "like_rate_per_hour": sp.like_rate_per_hour,
                        "comment_rate_per_hour": sp.comment_rate_per_hour,
                        "collect_rate_per_hour": sp.collect_rate_per_hour,
                        "share_rate_per_hour": sp.share_rate_per_hour,
                        "is_gap_break": bool(sp.is_gap_break),
                        "is_baseline": bool(sp.is_baseline),
                    }
                    for sp in snaps
                ],
            })
        return {"watch_id": watch_id, "days": days, "series": series}


@router.get("/api/growth-watches/{watch_id}/export.xlsx")
def export_growth_watch_xlsx(watch_id: int, days: int = 30):
    """导出单个增长监控任务的 4-Sheet 专业 Excel 分析报表。"""
    days = max(1, min(int(days or 30), 365))
    cutoff = datetime.utcnow() - timedelta(days=days)
    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")
        items = list(
            s.exec(
                select(WorkTrackedItem)
                .where(WorkTrackedItem.watch_id == watch_id)
                .order_by(WorkTrackedItem.active_in_scope.desc(), WorkTrackedItem.publish_time.desc())
            ).all()
        )
        snapshots = list(
            s.exec(
                select(WorkMetricSnapshot)
                .where(
                    WorkMetricSnapshot.watch_id == watch_id,
                    WorkMetricSnapshot.captured_at >= cutoff,
                )
                .order_by(WorkMetricSnapshot.captured_at.desc(), WorkMetricSnapshot.id.desc())
                .limit(10000)
            ).all()
        )
        alerts = list(
            s.exec(
                select(WorkGrowthAlertLog)
                .where(WorkGrowthAlertLog.watch_id == watch_id)
                .order_by(WorkGrowthAlertLog.created_at.desc(), WorkGrowthAlertLog.id.desc())
                .limit(1000)
            ).all()
        )

    from app.reporting import REPORT_MIME, build_growth_watch_report
    payload = build_growth_watch_report(
        watch=w,
        items=items,
        snapshots=snapshots,
        alerts=alerts,
    )
    filename = f"creatorhub_growth_watch_{watch_id}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    return StreamingResponse(
        iter([payload]),
        media_type=REPORT_MIME,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(payload)),
        },
    )


@router.get("/api/growth-watches/{watch_id}/items/{item_id}/trend.csv")
def export_work_trend_csv(watch_id: int, item_id: str, days: int = 90):
    """导出单条作品历史快照 CSV（带 UTF-8 BOM，Excel 直接打开不乱码）。"""
    days = max(1, min(int(days or 90), 365))
    cutoff = datetime.utcnow() - timedelta(days=days)
    with get_session() as s:
        w = s.get(WorkGrowthWatch, watch_id)
        if not w:
            raise HTTPException(404, "增长监控任务不存在")
        tracked = s.exec(
            select(WorkTrackedItem).where(
                WorkTrackedItem.watch_id == watch_id,
                WorkTrackedItem.item_id == item_id,
            )
        ).first()
        if not tracked:
            raise HTTPException(404, "未找到该作品记录")
        snaps = list(
            s.exec(
                select(WorkMetricSnapshot)
                .where(
                    WorkMetricSnapshot.watch_id == watch_id,
                    WorkMetricSnapshot.item_id == item_id,
                    WorkMetricSnapshot.captured_at >= cutoff,
                )
                .order_by(WorkMetricSnapshot.captured_at.asc(), WorkMetricSnapshot.id.asc())
                .limit(5000)
            ).all()
        )

    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "采集时间(东八区)", "作品ID", "作品标题",
        "播放量", "播放本次新增", "播放增速(/小时)",
        "点赞量", "点赞本次新增", "点赞增速(/小时)",
        "评论数", "评论新增", "收藏数", "收藏新增", "分享数", "分享新增",
        "采样间隔(秒)", "基线点", "停机断档", "平台近似值", "采集源",
    ])
    safe_title = str(tracked.title or tracked.item_id).replace("\r", " ").replace("\n", " ")
    if safe_title[:1] in ("=", "+", "-", "@"):
        safe_title = "'" + safe_title
    for sp in snaps:
        local_ts = (sp.captured_at + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S") if sp.captured_at else ""
        writer.writerow([
            local_ts,
            tracked.item_id,
            safe_title,
            "" if sp.play_count is None else sp.play_count,
            "" if sp.play_delta is None else sp.play_delta,
            "" if sp.play_rate_per_hour is None else sp.play_rate_per_hour,
            "" if sp.like_count is None else sp.like_count,
            "" if sp.like_delta is None else sp.like_delta,
            "" if sp.like_rate_per_hour is None else sp.like_rate_per_hour,
            "" if sp.comment_count is None else sp.comment_count,
            "" if sp.comment_delta is None else sp.comment_delta,
            "" if sp.collect_count is None else sp.collect_count,
            "" if sp.collect_delta is None else sp.collect_delta,
            "" if sp.share_count is None else sp.share_count,
            "" if sp.share_delta is None else sp.share_delta,
            sp.interval_seconds,
            "是" if sp.is_baseline else "",
            "是" if sp.is_gap_break else "",
            "是" if sp.is_approx else "",
            sp.source or "",
        ])
    raw_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    safe_id = "".join(ch for ch in item_id if ch.isalnum() or ch in ("-", "_"))[:40] or "work"
    filename = f"creatorhub_trend_{safe_id}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    return StreamingResponse(
        iter([raw_bytes]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(raw_bytes)),
        },
    )
