"""十一平台「首页个性化推荐流」能力规格、规范化解析与多平台采集分发器。"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from typing import Any, Optional

from app.browser import (
    fetch_bili_home_feed,
    fetch_douyin_home_feed,
    fetch_facebook_home_feed,
    fetch_ig_home_feed,
    fetch_ks_home_feed,
    fetch_rednote_home_feed,
    fetch_twitter_home_feed,
    fetch_xhs_home_feed,
    fetch_youtube_home_feed,
)
from app.browser.tiktok_fetcher import fetch_tiktok_home_feed
from app.models import DouyinAccount, FeedCollectionTask
from app.platforms.bilibili import BilibiliClient, parse_bili_aweme
from app.platforms.channels import ChannelsProtocolClient, parse_channels_feed
from app.platforms.douyin import DouyinClient, cookie_from_state as douyin_cookie_from_state, parse_aweme
from app.platforms.facebook import parse_facebook_aweme
from app.platforms.instagram import parse_ig_aweme
from app.platforms.kuaishou import parse_ks_feed
from app.platforms.rednote import (
    RednoteApiClient,
    build_rednote_note_url,
    cookie_str_from_state as rednote_cookie_str_from_state,
    has_a1 as rednote_has_a1,
    parse_rednote_brief,
)
from app.platforms.tiktok import parse_tiktok_aweme
from app.platforms.twitter import parse_twitter_aweme
from app.platforms.xhs import XhsApiClient, cookie_str_from_state, has_a1, parse_note_brief
from app.platforms.youtube import YouTubeClient, parse_youtube_aweme
from app.risk import RiskCategory, classify_platform_error
from app.transport_matrix import douyin_client_environment

log = logging.getLogger("creatorhub.feed")

FEED_PLATFORMS: tuple[str, ...] = (
    "douyin",
    "xhs",
    "rednote",
    "kuaishou",
    "shipinhao",
    "tiktok",
    "bilibili",
    "instagram",
    "twitter",
    "facebook",
    "youtube",
)

# 平台级风控与采集能力硬性规格（所有前后端校验统一以此处为唯一事实源）
FEED_PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "douyin": {
        "platform": "douyin",
        "label": "抖音",
        "tier": 1,
        "risk_level": "medium",
        "risk_label": "中风险",
        "transport": "hybrid",
        "transport_label": "签名 API 优先 / 隔离浏览器回退（遇验证即停）",
        "min_interval_seconds": 2700,
        "default_interval_seconds": 7200,
        "default_schedule_mode": "manual",
        "default_max_items": 20,
        "max_items_cap": 40,
        "manual_cooldown_seconds": 120,
        "daily_run_cap": 16,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "首页推荐"}],
        "verify_url": "https://www.douyin.com/?recommend=1",
        "note": "基于 Web 登录态 /aweme/v1/web/tab/feed/；遇滑块验证码将立即冷却并自动暂停，不反复弹窗。",
    },
    "xhs": {
        "platform": "xhs",
        "label": "小红书",
        "tier": 2,
        "risk_level": "high",
        "risk_label": "高风险",
        "transport": "browser_first",
        "transport_label": "可见置底隔离浏览器优先（不逐条点详情）",
        "min_interval_seconds": 5400,
        "default_interval_seconds": 10800,
        "default_schedule_mode": "manual",
        "default_max_items": 15,
        "max_items_cap": 30,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 8,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "发现页推荐"}],
        "verify_url": "https://www.xiaohongshu.com/explore",
        "note": "仅采列表卡片元数据以降低风控，保留 xsec_token 供尽早按需下载；严禁发布主号执行。",
    },
    "rednote": {
        "platform": "rednote",
        "label": "海外小红书",
        "tier": 2,
        "risk_level": "high",
        "risk_label": "高风险",
        "transport": "browser_first",
        "transport_label": "隔离浏览器优先（严守 rednote.com 四域名）",
        "min_interval_seconds": 5400,
        "default_interval_seconds": 10800,
        "default_schedule_mode": "manual",
        "default_max_items": 15,
        "max_items_cap": 30,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 8,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "发现页推荐"}],
        "verify_url": "https://www.rednote.com/zh/explore",
        "note": "仅采列表元数据，建议绑定独立海外住宅出口并尽早勾选下载。",
    },
    "kuaishou": {
        "platform": "kuaishou",
        "label": "快手",
        "tier": 2,
        "risk_level": "medium",
        "risk_label": "中高风险",
        "transport": "browser_only",
        "transport_label": "账号隔离浏览器拦截（new-reco）",
        "min_interval_seconds": 3600,
        "default_interval_seconds": 7200,
        "default_schedule_mode": "manual",
        "default_max_items": 20,
        "max_items_cap": 35,
        "manual_cooldown_seconds": 180,
        "daily_run_cap": 12,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "推荐流"}],
        "verify_url": "https://www.kuaishou.com/new-reco",
        "note": "通过隔离浏览器打开快手推荐页并拟人翻页；多账号定时自动错峰串行。",
    },
    "shipinhao": {
        "platform": "shipinhao",
        "label": "视频号",
        "tier": 4,
        "risk_level": "high",
        "risk_label": "微信本机通道",
        "transport": "local_wechat",
        "transport_label": "本机桌面微信原生通道（FinderPcFlow / FinderGetRecommend + 旁路捕获）",
        "min_interval_seconds": 7200,
        "default_interval_seconds": 14400,
        "default_schedule_mode": "manual",
        "default_max_items": 20,
        "max_items_cap": 30,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 6,
        "requires_account": False,
        "channels": [
            {"value": "recommend", "label": "首页推荐流"},
            {"value": "follow", "label": "关注流"},
            {"value": "friend", "label": "朋友点赞流"},
        ],
        "verify_url": "",
        "note": "通过本机桌面微信 WeixinJSBridge 原生通道拉取当前登录微信号的视频号推荐流 / 关注流 / 朋友流，无需独立扫码；并自动支持按需 WxIsaac64 视频解密下载。",
    },
    "tiktok": {
        "platform": "tiktok",
        "label": "TikTok",
        "tier": 2,
        "risk_level": "high",
        "risk_label": "高风险",
        "transport": "browser_only",
        "transport_label": "隔离浏览器拦截（/foryou）",
        "min_interval_seconds": 3600,
        "default_interval_seconds": 7200,
        "default_schedule_mode": "manual",
        "default_max_items": 20,
        "max_items_cap": 35,
        "manual_cooldown_seconds": 180,
        "daily_run_cap": 12,
        "requires_account": True,
        "channels": [{"value": "for_you", "label": "For You 推荐"}],
        "verify_url": "https://www.tiktok.com/foryou",
        "note": "强依赖干净海外住宅 IP；遇到 /about 地区受限或验证页自动熔断暂停。",
    },
    "bilibili": {
        "platform": "bilibili",
        "label": "哔哩哔哩",
        "tier": 1,
        "risk_level": "low",
        "risk_label": "低风险",
        "transport": "hybrid",
        "transport_label": "WBI 签名 API 优先 / 隔离浏览器回退",
        "min_interval_seconds": 1800,
        "default_interval_seconds": 3600,
        "default_schedule_mode": "interval",
        "default_max_items": 20,
        "max_items_cap": 50,
        "manual_cooldown_seconds": 60,
        "daily_run_cap": 24,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "首页推荐"}],
        "verify_url": "https://www.bilibili.com/",
        "note": "基于登录态 SESSDATA + WBI 签名稳定拉取首页个性化推荐，支持按 bvid 随时高清无损补下载。",
    },
    "instagram": {
        "platform": "instagram",
        "label": "Instagram",
        "tier": 3,
        "risk_level": "critical",
        "risk_label": "极高风控",
        "transport": "browser_only",
        "transport_label": "仅隔离浏览器低频拦截（禁裸 HTTP）",
        "min_interval_seconds": 7200,
        "default_interval_seconds": 14400,
        "default_schedule_mode": "manual",
        "default_max_items": 15,
        "max_items_cap": 25,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 6,
        "requires_account": True,
        "channels": [
            {"value": "home", "label": "首页 Feed"},
            {"value": "explore", "label": "Explore 发现"},
            {"value": "reels", "label": "Reels 推荐"},
        ],
        "verify_url": "https://www.instagram.com/",
        "note": "Meta 风控严苛，强烈建议使用手动低频 + 独立海外住宅代理，命中 challenge/checkpoint 立刻自动暂停。",
    },
    "twitter": {
        "platform": "twitter",
        "label": "Twitter / X",
        "tier": 3,
        "risk_level": "critical",
        "risk_label": "极高风控",
        "transport": "browser_only",
        "transport_label": "仅隔离浏览器低频拦截（HomeTimeline）",
        "min_interval_seconds": 7200,
        "default_interval_seconds": 14400,
        "default_schedule_mode": "manual",
        "default_max_items": 15,
        "max_items_cap": 25,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 6,
        "requires_account": True,
        "channels": [{"value": "for_you", "label": "For You 为你推荐"}],
        "verify_url": "https://x.com/home",
        "note": "全程隔离浏览器拦截 For You，禁用裸 HTTP 规避封号；建议手动触发并控制日次数。",
    },
    "facebook": {
        "platform": "facebook",
        "label": "Facebook",
        "tier": 3,
        "risk_level": "critical",
        "risk_label": "极高风控",
        "transport": "browser_only",
        "transport_label": "仅隔离浏览器低频拦截（过滤广告）",
        "min_interval_seconds": 7200,
        "default_interval_seconds": 14400,
        "default_schedule_mode": "manual",
        "default_max_items": 15,
        "max_items_cap": 25,
        "manual_cooldown_seconds": 300,
        "daily_run_cap": 6,
        "requires_account": True,
        "channels": [
            {"value": "home", "label": "首页信息流"},
            {"value": "watch", "label": "Watch 视频推荐"},
            {"value": "reels", "label": "Reels 推荐"},
        ],
        "verify_url": "https://www.facebook.com/",
        "note": "仅隔离浏览器低频拦截，自动过滤赞助广告卡片；强烈建议使用手动触发与专用海外住宅代理。",
    },
    "youtube": {
        "platform": "youtube",
        "label": "YouTube",
        "tier": 1,
        "risk_level": "low",
        "risk_label": "低风险",
        "transport": "hybrid",
        "transport_label": "Innertube 协议优先 / 隔离浏览器回退",
        "min_interval_seconds": 1800,
        "default_interval_seconds": 3600,
        "default_schedule_mode": "interval",
        "default_max_items": 20,
        "max_items_cap": 50,
        "manual_cooldown_seconds": 60,
        "daily_run_cap": 24,
        "requires_account": True,
        "channels": [{"value": "recommend", "label": "首页推荐"}],
        "verify_url": "https://www.youtube.com/",
        "note": "基于登录态 Cookie + SAPISIDHASH 拉取 FEwhat_to_watch 个性化推荐流，随时可按 videoId 无损下载。",
    },
}


def get_feed_platform_spec(platform: str) -> dict[str, Any]:
    pf = str(platform or "").strip().lower()
    if pf not in FEED_PLATFORM_SPECS:
        raise ValueError(f"不支持的推荐流平台: {platform}")
    return FEED_PLATFORM_SPECS[pf]


def default_channel_for_platform(platform: str) -> str:
    spec = get_feed_platform_spec(platform)
    channels = spec.get("channels") or []
    return str(channels[0]["value"]) if channels else "recommend"


@dataclass
class NormalizedFeedItem:
    platform: str
    item_id: str
    source_url: str = ""
    desc: str = ""
    media_type: str = "video"
    cover_url: str = ""
    author_id: str = ""
    author_name: str = ""
    author_avatar: str = ""
    author_unique_id: str = ""
    publish_time: int = 0
    duration: int = 0
    like_count: Optional[int] = None
    comment_count: Optional[int] = None
    collect_count: Optional[int] = None
    share_count: Optional[int] = None
    play_count: Optional[int] = None
    media_json: str = "[]"
    xsec_token: str = ""
    xsec_source: str = ""
    object_nonce_id: str = ""


@dataclass
class FeedFetchResult:
    items: list[NormalizedFeedItem] = field(default_factory=list)
    source: str = ""
    error: str = ""
    hint: str = ""
    verification_url: str = ""


def _opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool) or val == "":
        return None
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val).strip().replace(",", "").replace("+", "")
    if not s:
        return None
    try:
        if s.endswith("亿"):
            return max(0, int(float(s[:-1]) * 100_000_000))
        if s.endswith("万"):
            return max(0, int(float(s[:-1]) * 10_000))
        if s.lower().endswith("w"):
            return max(0, int(float(s[:-1]) * 10_000))
        if s.lower().endswith("k"):
            return max(0, int(float(s[:-1]) * 1_000))
        if s.lower().endswith("m"):
            return max(0, int(float(s[:-1]) * 1_000_000))
        return max(0, int(float(s)))
    except (ValueError, TypeError):
        return None


def _medias_to_json(medias: Any) -> str:
    rows = []
    for m in (medias or []):
        url = str(getattr(m, "url", "") or "").strip()
        if not url:
            continue
        entry: dict[str, Any] = {
            "url": url,
            "kind": str(getattr(m, "kind", "video") or "video"),
            "ext": str(getattr(m, "ext", "mp4") or "mp4"),
            "index": int(getattr(m, "index", 0) or 0),
        }
        decode_key = str(getattr(m, "decode_key", "") or "").strip()
        audio_url = str(getattr(m, "audio_url", "") or "").strip()
        backup_urls = list(getattr(m, "backup_urls", []) or [])
        if decode_key:
            entry["decode_key"] = decode_key
        if audio_url:
            entry["audio_url"] = audio_url
        if backup_urls:
            entry["backup_urls"] = backup_urls[:3]
        rows.append(entry)
    return json.dumps(rows, ensure_ascii=False)


def _uses_external_or_forced_browser(engine, account: DouyinAccount | None) -> bool:
    if account is None:
        return False
    backend = str(getattr(account, "browser_backend", "") or "").strip().lower()
    if backend == "adspower":
        return True
    resolver = getattr(engine.browser, "effective_browser_backend", None)
    if callable(resolver):
        try:
            if resolver(account) == "adspower":
                return True
        except Exception:
            pass
    return False


def _canonical_url(platform: str, item_id: str, source_url: str = "", author_unique_id: str = "") -> str:
    if source_url and source_url.startswith("http"):
        return source_url
    iid = str(item_id or "").strip()
    if not iid:
        return ""
    if platform == "douyin":
        return f"https://www.douyin.com/video/{iid}"
    if platform == "xhs":
        return f"https://www.xiaohongshu.com/explore/{iid}"
    if platform == "rednote":
        return build_rednote_note_url(iid)
    if platform == "kuaishou":
        return f"https://www.kuaishou.com/short-video/{iid}"
    if platform == "bilibili":
        return f"https://www.bilibili.com/video/{iid}" if iid.upper().startswith("BV") else f"https://www.bilibili.com/opus/{iid}"
    if platform == "tiktok":
        handle = str(author_unique_id or "").strip().lstrip("@")
        return f"https://www.tiktok.com/@{handle}/video/{iid}" if handle else f"https://www.tiktok.com/video/{iid}"
    if platform == "instagram":
        return f"https://www.instagram.com/p/{iid}/"
    if platform == "twitter":
        return f"https://x.com/i/web/status/{iid}"
    if platform == "facebook":
        return f"https://www.facebook.com/{iid}"
    if platform == "youtube":
        return f"https://www.youtube.com/watch?v={iid}"
    if platform == "shipinhao":
        return f"https://channels.weixin.qq.com/web/pages/feed?oid={iid}"
    return ""


def _parse_douyin_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        aw = parse_aweme(raw, quality=quality or "highest")
        aid = str(raw.get("aweme_id") or (aw.aweme_id if aw else "") or "").strip()
        if not aid:
            continue
        author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
        stats = raw.get("statistics") if isinstance(raw.get("statistics"), dict) else {}
        out.append(NormalizedFeedItem(
            platform="douyin",
            item_id=aid,
            source_url=_canonical_url("douyin", aid),
            desc=(aw.desc if aw else str(raw.get("desc") or "").strip()),
            media_type=(aw.media_type if aw else ("images" if raw.get("images") else "video")),
            cover_url=(aw.cover if aw and aw.cover else ""),
            author_id=str(author.get("sec_uid") or author.get("uid") or ""),
            author_name=str(author.get("nickname") or (aw.author_name if aw else "") or ""),
            author_avatar=(aw.avatar if aw else ""),
            publish_time=int(raw.get("create_time") or (aw.create_time if aw else 0) or 0),
            duration=int(aw.duration if aw else 0),
            like_count=_opt_int(stats.get("digg_count")),
            comment_count=_opt_int(stats.get("comment_count")),
            collect_count=_opt_int(stats.get("collect_count")),
            share_count=_opt_int(stats.get("share_count")),
            play_count=(_opt_int(stats.get("play_count")) if (_opt_int(stats.get("play_count")) or 0) > 0 else None),
            media_json=_medias_to_json(aw.medias if aw else []),
        ))
    return out


def _parse_xhs_family_items(platform: str, raw_items: list[dict]) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    parser = parse_rednote_brief if platform == "rednote" else parse_note_brief
    for raw in raw_items:
        brief = parser(raw)
        if not brief:
            continue
        nid = str(brief.get("note_id") or "").strip()
        if not nid:
            continue
        card = raw.get("note_card") or raw.get("noteCard") or raw
        interact = (card.get("interact_info") or card.get("interactInfo") or {}) if isinstance(card, dict) else {}
        xsec = str(brief.get("xsec_token") or "")
        xsrc = str(brief.get("xsec_source") or "pc_feed")
        base_url = _canonical_url(platform, nid)
        if xsec and base_url and "xsec_token=" not in base_url:
            sep = "&" if "?" in base_url else "?"
            base_url = f"{base_url}{sep}xsec_token={xsec}&xsec_source={xsrc}"
        mtype = "video" if str(brief.get("type") or "").lower() == "video" else "images"
        out.append(NormalizedFeedItem(
            platform=platform,
            item_id=nid,
            source_url=base_url,
            desc=str(brief.get("title") or "").strip(),
            media_type=mtype,
            cover_url=str(brief.get("cover") or ""),
            author_id=str(brief.get("author_id") or ""),
            author_name=str(brief.get("author_name") or ""),
            author_avatar=str(brief.get("avatar") or ""),
            publish_time=int(brief.get("create_time") or 0),
            like_count=_opt_int(interact.get("liked_count") or interact.get("likedCount")),
            comment_count=_opt_int(interact.get("comment_count") or interact.get("commentCount")),
            collect_count=_opt_int(interact.get("collected_count") or interact.get("collectedCount")),
            share_count=_opt_int(interact.get("share_count") or interact.get("shareCount")),
            xsec_token=xsec,
            xsec_source=xsrc,
            media_json="[]",
        ))
    return out


def _parse_ks_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        aw = parse_ks_feed(raw, quality=quality or "highest")
        if not aw:
            continue
        photo = raw.get("photo") if isinstance(raw.get("photo"), dict) else raw
        author = raw.get("author") if isinstance(raw.get("author"), dict) else (photo.get("author") or {})
        out.append(NormalizedFeedItem(
            platform="kuaishou",
            item_id=aw.aweme_id,
            source_url=_canonical_url("kuaishou", aw.aweme_id, aw.source_url),
            desc=aw.desc,
            media_type=aw.media_type,
            cover_url=aw.cover or "",
            author_id=str(author.get("id") or author.get("userId") or author.get("eid") or ""),
            author_name=aw.author_name,
            author_avatar=aw.avatar,
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=_opt_int(photo.get("realLikeCount") if "realLikeCount" in photo else photo.get("likeCount")),
            comment_count=_opt_int(photo.get("commentCount")),
            play_count=_opt_int(photo.get("viewCount")),
            media_json=_medias_to_json(aw.medias),
        ))
    return out


def parse_channels_raw_feed_items(raw_items: list[dict], quality: str = "highest") -> list[NormalizedFeedItem]:
    """将本机微信视频号原始 ChannelsObject 列表解析为统一推荐流条目（供主动拉取与被动捕获共用）。"""
    out: list[NormalizedFeedItem] = []
    seen: set[str] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        aw = parse_channels_feed(raw, quality=quality or "highest")
        if not aw or not aw.aweme_id or aw.aweme_id in seen:
            continue
        seen.add(aw.aweme_id)
        contact = raw.get("contact") if isinstance(raw.get("contact"), dict) else {}
        raw_like = _opt_int(raw.get("likeCount") if "likeCount" in raw else raw.get("like_count"))
        raw_comment = _opt_int(raw.get("commentCount") if "commentCount" in raw else raw.get("comment_count"))
        aw_like = _opt_int(aw.like_count) if aw.like_count is not None else None
        aw_comment = _opt_int(aw.comment_count) if aw.comment_count is not None else None
        out.append(NormalizedFeedItem(
            platform="shipinhao",
            item_id=aw.aweme_id,
            source_url=_canonical_url("shipinhao", aw.aweme_id, aw.source_url),
            desc=aw.desc,
            media_type=aw.media_type,
            cover_url=aw.cover or "",
            author_id=str(raw.get("username") or contact.get("username") or aw.author_unique_id or ""),
            author_name=aw.author_name or str(raw.get("nickname") or contact.get("nickname") or ""),
            author_avatar=aw.avatar or str(contact.get("headUrl") or contact.get("head_url") or ""),
            author_unique_id=aw.author_unique_id or str(raw.get("username") or ""),
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=(aw_like if (aw_like and (not raw_like or aw_like > raw_like)) else (raw_like if raw_like is not None else aw_like)),
            comment_count=(aw_comment if (aw_comment and (not raw_comment or aw_comment > raw_comment)) else (raw_comment if raw_comment is not None else aw_comment)),
            collect_count=_opt_int(raw.get("favCount") or raw.get("fav_count") or raw.get("collectCount") or raw.get("collect_count")),
            share_count=_opt_int(raw.get("forwardCount") or raw.get("forward_count") or raw.get("shareCount") or raw.get("share_count")),
            play_count=_opt_int(raw.get("readCount") or raw.get("read_count") or raw.get("playCount") or raw.get("play_count")),
            media_json=_medias_to_json(aw.medias),
            object_nonce_id=aw.object_nonce_id or str(raw.get("objectNonceId") or raw.get("object_nonce_id") or ""),
        ))
    return out


def _parse_tiktok_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        aw = parse_tiktok_aweme(raw, quality=quality or "highest")
        if not aw:
            continue
        author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
        stats = raw.get("stats") or raw.get("statsV2") or {}
        if not isinstance(stats, dict):
            stats = {}
        out.append(NormalizedFeedItem(
            platform="tiktok",
            item_id=aw.aweme_id,
            source_url=_canonical_url("tiktok", aw.aweme_id, aw.source_url, aw.author_unique_id),
            desc=aw.desc,
            media_type=aw.media_type,
            cover_url=aw.cover or "",
            author_id=str(author.get("secUid") or author.get("id") or aw.author_unique_id or ""),
            author_name=aw.author_name or str(author.get("nickname") or ""),
            author_avatar=aw.avatar,
            author_unique_id=aw.author_unique_id or str(author.get("uniqueId") or ""),
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=_opt_int(stats.get("diggCount")),
            comment_count=_opt_int(stats.get("commentCount")),
            collect_count=_opt_int(stats.get("collectCount")),
            share_count=_opt_int(stats.get("shareCount")),
            play_count=_opt_int(stats.get("playCount")),
            media_json=_medias_to_json(aw.medias),
        ))
    return out


def _parse_bili_items(raw_items: list[dict]) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        aw = parse_bili_aweme(raw)
        bvid = str(raw.get("bvid") or (aw.aweme_id if aw else "") or "").strip()
        if not bvid:
            continue
        owner = raw.get("owner") if isinstance(raw.get("owner"), dict) else {}
        stat = raw.get("stat") if isinstance(raw.get("stat"), dict) else {}
        cover = str(raw.get("pic") or (aw.cover if aw else "") or "")
        if cover.startswith("//"):
            cover = "https:" + cover
        avatar = str(owner.get("face") or (aw.avatar if aw else "") or "")
        if avatar.startswith("//"):
            avatar = "https:" + avatar
        out.append(NormalizedFeedItem(
            platform="bilibili",
            item_id=bvid,
            source_url=_canonical_url("bilibili", bvid, aw.source_url if aw else ""),
            desc=str(raw.get("title") or (aw.desc if aw else "") or "").strip(),
            media_type="video",
            cover_url=cover,
            author_id=str(owner.get("mid") or ""),
            author_name=str(owner.get("name") or (aw.author_name if aw else "") or ""),
            author_avatar=avatar,
            publish_time=int(raw.get("pubdate") or (aw.create_time if aw else 0) or 0),
            duration=int(raw.get("duration") or (aw.duration if aw else 0) or 0),
            like_count=_opt_int(stat.get("like")),
            comment_count=_opt_int(stat.get("reply") or stat.get("danmaku")),
            collect_count=_opt_int(stat.get("favorite")),
            share_count=_opt_int(stat.get("share")),
            play_count=_opt_int(stat.get("view")),
            media_json=_medias_to_json(aw.medias if aw else []),
        ))
    return out


def _parse_ig_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    _ = quality
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        aw = parse_ig_aweme(raw)
        if not aw:
            continue
        user = raw.get("user") or raw.get("owner") or {}
        if not isinstance(user, dict):
            user = {}
        out.append(NormalizedFeedItem(
            platform="instagram",
            item_id=aw.aweme_id,
            source_url=_canonical_url("instagram", aw.aweme_id, aw.source_url),
            desc=aw.desc,
            media_type=aw.media_type,
            cover_url=aw.cover or "",
            author_id=str(user.get("pk") or user.get("id") or user.get("username") or ""),
            author_name=aw.author_name or str(user.get("full_name") or user.get("username") or ""),
            author_avatar=aw.avatar or str(user.get("profile_pic_url") or ""),
            author_unique_id=str(user.get("username") or ""),
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=_opt_int(raw.get("like_count") if "like_count" in raw else aw.like_count),
            comment_count=_opt_int(raw.get("comment_count") if "comment_count" in raw else aw.comment_count),
            play_count=_opt_int(raw.get("play_count") or raw.get("ig_play_count") or raw.get("video_play_count") or raw.get("fb_play_count") or raw.get("view_count")),
            media_json=_medias_to_json(aw.medias),
        ))
    return out


def _parse_twitter_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        aw = parse_twitter_aweme(raw, quality=quality or "highest")
        if not aw:
            continue
        legacy = raw.get("legacy") if isinstance(raw.get("legacy"), dict) else raw
        views_obj = raw.get("views") if isinstance(raw.get("views"), dict) else {}
        out.append(NormalizedFeedItem(
            platform="twitter",
            item_id=aw.aweme_id,
            source_url=_canonical_url("twitter", aw.aweme_id, aw.source_url),
            desc=aw.desc,
            media_type=aw.media_type if aw.medias else "text",
            cover_url=aw.cover or "",
            author_id=str(aw.author_unique_id or ""),
            author_name=aw.author_name,
            author_avatar=aw.avatar,
            author_unique_id=aw.author_unique_id,
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=_opt_int(legacy.get("favorite_count") if isinstance(legacy, dict) else aw.like_count),
            comment_count=_opt_int(legacy.get("reply_count") if isinstance(legacy, dict) else aw.comment_count),
            collect_count=_opt_int(legacy.get("bookmark_count") if isinstance(legacy, dict) else None),
            share_count=_opt_int(legacy.get("retweet_count") if isinstance(legacy, dict) else None),
            play_count=_opt_int(views_obj.get("count")),
            media_json=_medias_to_json(aw.medias),
        ))
    return out


def _parse_facebook_items(raw_items: list[dict], quality: str) -> list[NormalizedFeedItem]:
    _ = quality
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        aw = parse_facebook_aweme(raw)
        if not aw:
            continue
        out.append(NormalizedFeedItem(
            platform="facebook",
            item_id=aw.aweme_id,
            source_url=_canonical_url("facebook", aw.aweme_id, aw.source_url),
            desc=aw.desc,
            media_type=aw.media_type if aw.medias else "text",
            cover_url=aw.cover or "",
            author_id=str(raw.get("author_id") or aw.author_unique_id or ""),
            author_name=aw.author_name,
            author_avatar=aw.avatar,
            author_unique_id=aw.author_unique_id,
            publish_time=int(aw.create_time or 0),
            duration=int(aw.duration or 0),
            like_count=_opt_int(raw.get("like_count") if "like_count" in raw else aw.like_count),
            comment_count=_opt_int(raw.get("comment_count") if "comment_count" in raw else aw.comment_count),
            share_count=_opt_int(raw.get("share_count")),
            play_count=_opt_int(raw.get("play_count") or raw.get("view_count")),
            media_json=_medias_to_json(aw.medias),
        ))
    return out


def _parse_youtube_items(raw_items: list[dict]) -> list[NormalizedFeedItem]:
    out: list[NormalizedFeedItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        aw = parse_youtube_aweme(raw)
        vid = str(raw.get("video_id") or (aw.aweme_id if aw else "") or "").strip()
        if not vid:
            continue
        enriched = bool(raw.get("_stats_enriched"))
        like_val = _opt_int(raw.get("like_count"))
        cmt_val = _opt_int(raw.get("comment_count"))
        if not enriched:
            if like_val == 0:
                like_val = None
            if cmt_val == 0:
                cmt_val = None
        out.append(NormalizedFeedItem(
            platform="youtube",
            item_id=vid,
            source_url=_canonical_url("youtube", vid, str(raw.get("url") or (aw.source_url if aw else ""))),
            desc=str(raw.get("title") or (aw.desc if aw else "") or "").strip(),
            media_type="video",
            cover_url=str(raw.get("cover_url") or raw.get("cover") or raw.get("thumbnail") or (aw.cover if aw else "") or ""),
            author_id=str(raw.get("channel_id") or raw.get("author_id") or ""),
            author_name=str(raw.get("author_name") or raw.get("channel_name") or (aw.author_name if aw else "") or ""),
            author_avatar=str(raw.get("author_avatar") or raw.get("avatar") or (aw.avatar if aw else "") or ""),
            author_unique_id=str(raw.get("channel_handle") or ""),
            publish_time=int(raw.get("publish_time") or raw.get("create_time") or (aw.create_time if aw else 0) or 0),
            duration=int(raw.get("duration") or (aw.duration if aw else 0) or 0),
            like_count=like_val,
            comment_count=cmt_val,
            play_count=_opt_int(raw.get("view_count") or raw.get("play_count")),
            media_json="[]",
        ))
    return out


async def fetch_feed_items(
    engine,
    task: FeedCollectionTask,
    account: DouyinAccount | None,
) -> FeedFetchResult:
    """按平台风控通道策略执行一次首页个性化推荐流采集。"""
    platform = str(task.platform or "").strip().lower()
    spec = get_feed_platform_spec(platform)
    limit = max(5, min(int(spec["max_items_cap"]), int(task.max_items_per_run or spec["default_max_items"])))
    quality = str(task.video_quality or "highest").strip() or "highest"
    channel = str(task.feed_channel or default_channel_for_platform(platform)).strip().lower()

    if platform == "shipinhao":
        proto_client = ChannelsProtocolClient.from_config(engine.cfg)
        if proto_client is None:
            return FeedFetchResult(
                items=[],
                source="local_wechat",
                error="channels_not_ready:请先在「设置 → 视频号微信通道」开启内置本地代理并连接电脑微信",
            )
        async with proto_client:
            raw_items, err = await proto_client.fetch_recommend_feeds(
                channel=channel,
                max_results=limit,
                max_pages=2,
            )
        parsed = parse_channels_raw_feed_items(raw_items, quality=quality)
        if err and err.startswith("channels_passive_only:"):
            return FeedFetchResult(
                items=parsed,
                source="local_wechat_passive",
                error="",
                hint=err.split(":", 1)[1],
            )
        return FeedFetchResult(items=parsed, source="local_wechat_active", error=err)

    if account is None:
        return FeedFetchResult(items=[], source="none", error="缺少绑定的平台登录账号")

    identity = engine.browser.identity_for(account)
    force_browser = _uses_external_or_forced_browser(engine, account)
    direct_ua = engine._direct_request_ua(identity)

    # ── 1. 抖音（hybrid 优先，遇风控/验证/登录失效直接熔断不弹窗）──
    if platform == "douyin":
        mode = "browser" if force_browser else str(getattr(engine.cfg.engine, "douyin_read_mode", "hybrid") or "hybrid").lower()
        if mode in {"api", "hybrid"}:
            env = douyin_client_environment(identity)
            cookie = douyin_cookie_from_state(account.storage_state or "") or (account.cookie or "")
            if cookie:
                client = DouyinClient(
                    cookie,
                    direct_ua,
                    timeout=float(engine.cfg.engine.request_timeout_seconds),
                    proxy=identity.proxy,
                    storage_state=account.storage_state or "",
                    **env,
                )
                async with client.session_scope():
                    raw_items, err = await client.fetch_home_feed(max_results=limit, max_pages=3)
                if raw_items:
                    return FeedFetchResult(items=_parse_douyin_items(raw_items, quality), source="douyin_api", error="")
                if err:
                    cat, _ = classify_platform_error(err)
                    if mode == "api" or err == "verification_required" or cat in {
                        RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK
                    }:
                        return FeedFetchResult(items=[], source="douyin_api", error=f"抖音推荐流 API 拦截: {err}")
        raw_items, err = await fetch_douyin_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
            block_media=engine.cfg.engine.block_media_resources,
        )
        return FeedFetchResult(items=_parse_douyin_items(raw_items, quality), source="douyin_browser", error=err)

    # ── 2. 小红书（默认可见置底隔离浏览器；仅显式 xhs_read_mode=api 且非 AdsPower 时走签名直连）──
    if platform == "xhs":
        use_browser = force_browser or engine._xhs_browser_reads_enabled(account) or str(
            getattr(engine.cfg.engine, "xhs_read_mode", "browser") or "browser"
        ).lower() != "api"
        if not use_browser and has_a1(account.storage_state or ""):
            cstr = cookie_str_from_state(account.storage_state or "") or (account.cookie or "")
            client = XhsApiClient(
                cstr,
                user_agent=direct_ua,
                timeout=float(engine.cfg.engine.request_timeout_seconds),
                proxy=identity.proxy,
                storage_state=account.storage_state or "",
            )
            try:
                async with client.session_scope():
                    data = await client.homefeed(num=min(30, limit))
                raw_items = data.get("items") or []
                return FeedFetchResult(
                    items=_parse_xhs_family_items("xhs", raw_items)[:limit],
                    source="xhs_api",
                    error="" if raw_items else "小红书推荐流返回空列表",
                )
            except Exception as exc:
                return FeedFetchResult(
                    items=[],
                    source="xhs_api",
                    error=f"小红书推荐流 API 异常: {exc}",
                    verification_url=str(getattr(exc, "verification_url", "") or ""),
                )
        raw_items, err = await fetch_xhs_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
        )
        return FeedFetchResult(items=_parse_xhs_family_items("xhs", raw_items)[:limit], source="xhs_browser", error=err)

    # ── 3. 海外小红书（严格四域名隔离，浏览器优先）──
    if platform == "rednote":
        rmode = "browser" if force_browser else str(getattr(engine.cfg.engine, "rednote_read_mode", "hybrid") or "hybrid").lower()
        if rmode == "api" and rednote_has_a1(account.storage_state or ""):
            cstr = rednote_cookie_str_from_state(account.storage_state or "") or (account.cookie or "")
            client = RednoteApiClient(
                cstr,
                user_agent=direct_ua,
                timeout=float(engine.cfg.engine.request_timeout_seconds),
                proxy=identity.proxy,
                storage_state=account.storage_state or "",
            )
            try:
                async with client.session_scope():
                    data = await client.homefeed(num=min(30, limit))
                raw_items = data.get("items") or []
                return FeedFetchResult(
                    items=_parse_xhs_family_items("rednote", raw_items)[:limit],
                    source="rednote_api",
                    error="" if raw_items else "海外小红书推荐流返回空列表",
                )
            except Exception as exc:
                return FeedFetchResult(
                    items=[],
                    source="rednote_api",
                    error=f"海外小红书推荐流 API 异常: {exc}",
                    verification_url=str(getattr(exc, "verification_url", "") or ""),
                )
        raw_items, err = await fetch_rednote_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
        )
        return FeedFetchResult(items=_parse_xhs_family_items("rednote", raw_items)[:limit], source="rednote_browser", error=err)

    # ── 4. 快手（固定隔离浏览器）──
    if platform == "kuaishou":
        raw_items, err = await fetch_ks_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
            block_media=engine.cfg.engine.block_media_resources,
        )
        return FeedFetchResult(items=_parse_ks_items(raw_items, quality)[:limit], source="kuaishou_browser", error=err)

    # ── 5. TikTok（隔离浏览器优先）──
    if platform == "tiktok":
        raw_items, err = await fetch_tiktok_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
            block_media=False,
        )
        return FeedFetchResult(items=_parse_tiktok_items(raw_items, quality)[:limit], source="tiktok_browser", error=err)

    # ── 6. 哔哩哔哩（WBI API 优先，兼容失败回退隔离浏览器）──
    if platform == "bilibili":
        bmode = "browser" if force_browser else str(getattr(engine.cfg.engine, "bilibili_read_mode", "hybrid") or "hybrid").lower()
        if bmode in {"api", "hybrid"}:
            client = BilibiliClient(
                storage_state=account.storage_state or "",
                user_agent=direct_ua,
                proxy=identity.proxy,
                timeout=float(engine.cfg.engine.request_timeout_seconds),
                account_seed=identity.fp_seed or str(account.id or "bili"),
            )
            async with client.session_scope():
                raw_items, err = await client.fetch_home_recommend(max_results=limit, max_pages=3)
            if raw_items:
                return FeedFetchResult(items=_parse_bili_items(raw_items)[:limit], source="bilibili_api", error="")
            if err:
                cat, _ = classify_platform_error(err)
                if bmode == "api" or cat in {RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
                    return FeedFetchResult(items=[], source="bilibili_api", error=err)
        raw_items, err = await fetch_bili_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
            block_media=engine.cfg.engine.block_media_resources,
        )
        return FeedFetchResult(items=_parse_bili_items(raw_items)[:limit], source="bilibili_browser", error=err)

    # ── 7. Instagram（强制仅隔离浏览器低频拦截）──
    if platform == "instagram":
        raw_items, err = await fetch_ig_home_feed(
            engine.browser,
            identity,
            feed_channel=channel,
            max_results=limit,
            max_scrolls=3,
        )
        return FeedFetchResult(items=_parse_ig_items(raw_items, quality)[:limit], source="instagram_browser", error=err)

    # ── 8. Twitter / X（强制仅隔离浏览器拦截 For You）──
    if platform == "twitter":
        raw_items, err = await fetch_twitter_home_feed(
            engine.browser,
            identity,
            max_results=limit,
            max_scrolls=3,
        )
        return FeedFetchResult(items=_parse_twitter_items(raw_items, quality)[:limit], source="twitter_browser", error=err)

    # ── 9. Facebook（强制仅隔离浏览器低频拦截）──
    if platform == "facebook":
        raw_items, err = await fetch_facebook_home_feed(
            engine.browser,
            identity,
            feed_channel=channel,
            max_results=limit,
            max_scrolls=3,
        )
        return FeedFetchResult(items=_parse_facebook_items(raw_items, quality)[:limit], source="facebook_browser", error=err)

    # ── 10. YouTube（Innertube 协议优先，兼容失败回退隔离浏览器）──
    if platform == "youtube":
        ymode = "browser" if force_browser else str(getattr(engine.cfg.engine, "youtube_read_mode", "hybrid") or "hybrid").lower()
        if ymode in {"api", "hybrid"}:
            client = YouTubeClient(
                storage_state=account.storage_state or "",
                user_agent=direct_ua,
                proxy=identity.proxy,
                timeout=float(engine.cfg.engine.request_timeout_seconds),
            )
            async with client.session_scope():
                raw_items, err = await client.fetch_home_feed(max_items=limit, max_pages=3)
            if raw_items:
                return FeedFetchResult(items=_parse_youtube_items(raw_items)[:limit], source="youtube_api", error="")
            if err:
                cat, _ = classify_platform_error(err)
                if ymode == "api" or cat in {RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
                    return FeedFetchResult(items=[], source="youtube_api", error=err)
        raw_items, err = await fetch_youtube_home_feed(
            engine.browser,
            identity,
            max_items=limit,
            max_scrolls=3,
        )
        if raw_items:
            try:
                enrich_client = YouTubeClient(
                    storage_state=account.storage_state or "",
                    user_agent=direct_ua,
                    proxy=identity.proxy,
                    timeout=float(engine.cfg.engine.request_timeout_seconds),
                )
                async with enrich_client.session_scope():
                    await enrich_client.enrich_home_feed_items(raw_items, max_enrich=limit)
            except Exception:
                pass
        return FeedFetchResult(items=_parse_youtube_items(raw_items)[:limit], source="youtube_browser", error=err)

    return FeedFetchResult(items=[], source="none", error=f"暂不支持平台: {platform}")
