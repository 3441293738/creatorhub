"""11 平台作品实时指标采集与归一化适配层（支持本账号 / 创作者主页 / 单作品链接）。

核心约束：
- 不同平台以实际接口返回为准：未返回的字段严格保持 ``None``，绝不用 ``0`` 充数；
- 采集失败返回 ``([], "", error)``，由上层记录失败状态，绝不落库脏点或误触发预警。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Tuple
import asyncio
import logging
import tempfile

from app.browser import (
    fetch_account_works,
    fetch_bili_videos,
    fetch_channels_works,
    fetch_creator_published,
    fetch_douyin_account_works_api,
    fetch_facebook_post_detail,
    fetch_ig_posts,
    fetch_ks_video_detail,
    fetch_ks_videos,
    fetch_rednote_note_detail,
    fetch_rednote_notes,
    fetch_twitter_tweet_detail,
    fetch_videos,
    fetch_xhs_note_detail,
    fetch_xhs_notes,
)
from app.browser.douyin_detail import fetch_douyin_video_detail
from app.browser.hub_works import _norm_tiktok_work
from app.browser.tiktok_fetcher import fetch_tiktok_profile_works
from app.browser.youtube_fetcher import fetch_youtube_channel_videos, fetch_youtube_video_detail
from app.engine.growth_eval import (
    GrowthSample,
    METRIC_KEYS,
    filter_samples_by_scope,
    parse_optional_metric,
)
from app.engine.share_downloader import ShareDownloader
from app.models import DouyinAccount, WorkGrowthWatch
from app.platforms.bilibili import BilibiliClient, parse_bili_creator_work
from app.platforms.channels import ChannelsProtocolClient
from app.platforms.douyin import DouyinClient, cookie_from_state as dy_cookie_from_state
from app.platforms.douyin.extract import pick_douyin_cover
from app.platforms.douyin.open_cli import (
    DouyinOpenCliClient,
    find_douyin_open_cli,
    read_account_cli_meta,
)
from app.platforms.facebook import FacebookClient, parse_facebook_creator_work
from app.platforms.instagram import InstagramClient, parse_ig_creator_work
from app.platforms.rednote import (
    RednoteApiClient,
    cookie_str_from_state as rednote_cookie_str_from_state,
    has_a1 as rednote_has_a1,
)
from app.platforms.tiktok import TikTokNativeClient, extract_tiktok_work_stats, parse_tiktok_aweme
from app.platforms.twitter import TwitterClient, parse_twitter_creator_work
from app.platforms.youtube import YouTubeClient, parse_youtube_creator_work
from app.risk import RiskCategory, classify_platform_error
from app.transport_matrix import douyin_client_environment, resolve_transport

log = logging.getLogger("creatorhub.growth")


def _first_non_null(mapping: dict | None, *keys: str) -> Any:
    if not isinstance(mapping, dict):
        return None
    for k in keys:
        v = mapping.get(k)
        if v is not None and v != "":
            return v
    return None


def _build_sample(
    *,
    item_id: str,
    title: str = "",
    author_name: str = "",
    cover_url: str = "",
    source_url: str = "",
    media_type: str = "video",
    publish_time: int = 0,
    raw_metrics: dict[str, Any] | None = None,
    work_status: str = "",
    detail_enriched: bool = False,
    source: str = "",
) -> Optional[GrowthSample]:
    iid = str(item_id or "").strip()
    if not iid:
        return None
    metrics_raw = raw_metrics or {}
    parsed: dict[str, Optional[int]] = {}
    approx: dict[str, bool] = {}
    for mk in METRIC_KEYS:
        val, is_approx = parse_optional_metric(metrics_raw.get(mk))
        parsed[mk] = val
        if val is not None and is_approx:
            approx[mk] = True
    ts = int(publish_time or 0)
    if ts > 10_000_000_000:
        ts //= 1000
    return GrowthSample(
        item_id=iid,
        title=str(title or "").strip()[:300],
        author_name=str(author_name or "").strip()[:120],
        cover_url=str(cover_url or "").strip()[:1000],
        source_url=str(source_url or "").strip()[:1000],
        media_type=str(media_type or "video")[:20],
        publish_time=max(0, ts),
        play_count=parsed["play_count"],
        like_count=parsed["like_count"],
        comment_count=parsed["comment_count"],
        collect_count=parsed["collect_count"],
        share_count=parsed["share_count"],
        work_status=str(work_status or "").strip()[:120],
        detail_enriched=bool(detail_enriched),
        approx_metrics=approx,
        source=source,
    )


def _sample_from_account_work_dict(
    platform: str,
    work: dict,
    *,
    source: str = "",
    play_reliable: bool = True,
    like_reliable: bool = True,
) -> Optional[GrowthSample]:
    """将 ``AccountWork`` 归一化字典转为严格区分 None/0 的 ``GrowthSample``。"""
    if not isinstance(work, dict):
        return None
    iid = str(work.get("item_id") or "").strip()
    if not iid:
        return None
    raw_play = work.get("play_count")
    if not play_reliable:
        raw_play = None
    elif platform in {"xhs", "rednote"} and (raw_play is None or raw_play == 0):
        # 小红书网页端无播放量，避免把 0 误记为真实 0 播
        raw_play = None
    elif platform in {"instagram", "facebook"} and work.get("media_type") == "images" and not raw_play:
        raw_play = None

    raw_like = work.get("like_count") if like_reliable else None
    raw_comment = work.get("comment_count")
    raw_collect = work.get("collect_count")
    raw_share = work.get("share_count")
    if platform in {"kuaishou", "instagram", "facebook", "youtube"} and not raw_collect:
        raw_collect = None
    if platform in {"instagram", "youtube"} and not raw_share:
        raw_share = None
    if platform == "youtube" and not like_reliable:
        raw_comment = None

    return _build_sample(
        item_id=iid,
        title=str(work.get("desc") or work.get("title") or ""),
        author_name=str(work.get("author_name") or ""),
        cover_url=str(work.get("cover_url") or ""),
        source_url=str(work.get("source_url") or ""),
        media_type=str(work.get("media_type") or "video"),
        publish_time=int(work.get("create_time") or 0),
        raw_metrics={
            "play_count": raw_play,
            "like_count": raw_like,
            "comment_count": raw_comment,
            "collect_count": raw_collect,
            "share_count": raw_share,
        },
        work_status=str(work.get("status") or ""),
        source=source,
    )


def _sample_from_douyin_raw(raw: dict, *, source: str = "", allow_play: bool = False) -> Optional[GrowthSample]:
    if not isinstance(raw, dict):
        return None
    aid = str(raw.get("aweme_id") or "").strip()
    if not aid:
        return None
    stats = raw.get("statistics") if isinstance(raw.get("statistics"), dict) else {}
    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    play_raw = stats.get("play_count")
    like_raw = stats.get("digg_count")
    # 抖音公开 Web 接口通常把 play_count 置 0；仅在明确返回 >0 或 allow_play 时才记录 play_count
    play_val = play_raw if (allow_play or (isinstance(play_raw, (int, float)) and play_raw > 0)) else None
    return _build_sample(
        item_id=aid,
        title=str(raw.get("desc") or ""),
        author_name=str(author.get("nickname") or ""),
        cover_url=pick_douyin_cover(raw.get("video")) or "",
        source_url=f"https://www.douyin.com/video/{aid}",
        media_type="images" if raw.get("images") else "video",
        publish_time=int(raw.get("create_time") or 0),
        raw_metrics={
            "play_count": play_val,
            "like_count": like_raw,
            "comment_count": stats.get("comment_count"),
            "collect_count": stats.get("collect_count"),
            "share_count": stats.get("share_count"),
        },
        source=source,
    )


def _sample_from_xhs_raw(raw: dict, *, platform: str = "xhs", source: str = "") -> Optional[GrowthSample]:
    if not isinstance(raw, dict):
        return None
    card = raw.get("note_card") if isinstance(raw.get("note_card"), dict) else raw
    nid = str(_first_non_null(raw, "note_id", "id") or _first_non_null(card, "note_id", "id") or "").strip()
    if not nid:
        return None
    inter = card.get("interact_info") if isinstance(card.get("interact_info"), dict) else {}
    user = card.get("user") if isinstance(card.get("user"), dict) else {}
    cover = card.get("cover") if isinstance(card.get("cover"), dict) else {}
    cov = str(_first_non_null(cover, "url_default", "url_pre", "url") or "")
    if not cov and isinstance(cover.get("info_list"), list) and cover["info_list"]:
        cov = str((cover["info_list"][0] or {}).get("url") or "")
    ts = int(parse_optional_metric(_first_non_null(card, "time", "create_time"))[0] or 0)
    domain = "www.rednote.com" if platform == "rednote" else "www.xiaohongshu.com"
    xsec = str(_first_non_null(raw, "xsec_token", "xsecToken") or _first_non_null(card, "xsec_token", "xsecToken") or "")
    url = f"https://{domain}/explore/{nid}" + (f"?xsec_token={xsec}&xsec_source=pc_feed" if xsec else "")
    play_raw = _first_non_null(card, "view_count", "play_count") or _first_non_null(inter, "view_count")
    if play_raw in (0, "0") and platform == "xhs":
        play_raw = None
    return _build_sample(
        item_id=nid,
        title=str(_first_non_null(card, "display_title", "title", "desc") or ""),
        author_name=str(_first_non_null(user, "nickname", "nick_name") or ""),
        cover_url=cov,
        source_url=url,
        media_type="video" if card.get("type") == "video" else "images",
        publish_time=ts,
        raw_metrics={
            "play_count": play_raw,
            "like_count": _first_non_null(inter, "liked_count", "likedCount") or _first_non_null(card, "likes", "liked_count"),
            "comment_count": _first_non_null(inter, "comment_count", "commentCount") or _first_non_null(card, "comments_count"),
            "collect_count": _first_non_null(inter, "collected_count", "collectedCount") or _first_non_null(card, "collected_count"),
            "share_count": _first_non_null(inter, "share_count", "shareCount") or _first_non_null(card, "shared_count"),
        },
        source=source,
    )


def _sample_from_ks_raw(feed: dict, *, source: str = "") -> Optional[GrowthSample]:
    if not isinstance(feed, dict):
        return None
    photo = feed.get("photo") if isinstance(feed.get("photo"), dict) else feed
    author = feed.get("author") if isinstance(feed.get("author"), dict) else (photo.get("author") if isinstance(photo.get("author"), dict) else {})
    pid = str(_first_non_null(photo, "id", "photoId") or feed.get("id") or "").strip()
    if not pid:
        return None
    ts = int(parse_optional_metric(_first_non_null(photo, "timestamp", "createTime"))[0] or 0)
    return _build_sample(
        item_id=pid,
        title=str(_first_non_null(photo, "caption", "name") or ""),
        author_name=str(_first_non_null(author, "name", "userName") or ""),
        cover_url=str(_first_non_null(photo, "coverUrl", "cover_url", "webpCoverUrl") or ""),
        source_url=f"https://www.kuaishou.com/short-video/{pid}",
        media_type="images" if (photo.get("atlas") or photo.get("imgUrls")) else "video",
        publish_time=ts,
        raw_metrics={
            "play_count": _first_non_null(photo, "viewCount", "playCount"),
            "like_count": _first_non_null(photo, "realLikeCount", "likeCount"),
            "comment_count": _first_non_null(photo, "commentCount"),
            "collect_count": None,
            "share_count": _first_non_null(photo, "shareCount"),
        },
        source=source,
    )


def _sample_from_channels_raw(obj: dict, *, source: str = "", is_own_creator: bool = False) -> Optional[GrowthSample]:
    if not isinstance(obj, dict):
        return None
    oid = str(_first_non_null(obj, "objectId", "id", "exportId") or "").strip()
    if not oid or oid == "0":
        return None
    od = _first_non_null(obj, "objectDesc", "desc")
    od = od if isinstance(od, dict) else {}
    media = od.get("media") or obj.get("media") or []
    m0 = media[0] if isinstance(media, list) and media and isinstance(media[0], dict) else {}
    direct_ci = obj.get("countInfo") if isinstance(obj.get("countInfo"), dict) else {}
    mono = obj.get("monotonicData") if isinstance(obj.get("monotonicData"), dict) else {}
    mono_ci = mono.get("countInfo") if isinstance(mono.get("countInfo"), dict) else {}
    ext = obj.get("objectExtend") if isinstance(obj.get("objectExtend"), dict) else {}
    ext_mono = ext.get("monotonicData") if isinstance(ext.get("monotonicData"), dict) else {}
    ext_ci = ext_mono.get("countInfo") if isinstance(ext_mono.get("countInfo"), dict) else {}

    play_raw = _first_non_null(obj, "readCount", "playCount", "viewCount")
    if play_raw is None and not is_own_creator:
        play_raw = _first_non_null(direct_ci, "readCount", "playCount") or _first_non_null(mono_ci, "readCount")
    like_raw = (
        _first_non_null(obj, "likeCount", "like_count")
        or _first_non_null(direct_ci, "likeCount")
        or _first_non_null(mono_ci, "likeCount")
        or _first_non_null(ext_ci, "likeCount")
    )
    comment_raw = (
        _first_non_null(obj, "commentCount", "comment_count")
        or _first_non_null(direct_ci, "commentCount")
        or _first_non_null(mono_ci, "commentCount")
        or _first_non_null(ext_ci, "commentCount")
    )
    collect_raw = (
        _first_non_null(obj, "favCount", "collectCount")
        or _first_non_null(direct_ci, "favCount")
        or _first_non_null(mono_ci, "favCount")
    )
    share_raw = (
        _first_non_null(obj, "forwardCount", "shareCount")
        or _first_non_null(direct_ci, "forwardCount")
        or _first_non_null(mono_ci, "forwardCount")
    )
    ts = int(parse_optional_metric(_first_non_null(obj, "createtime", "createTime"))[0] or 0)
    desc = str(_first_non_null(od, "description", "shortTitle") or _first_non_null(obj, "title", "description") or "")
    author_nick = str(_first_non_null(obj, "nickname") or _first_non_null(obj.get("contact") if isinstance(obj.get("contact"), dict) else {}, "nickname") or "")
    return _build_sample(
        item_id=oid,
        title=desc,
        author_name=author_nick,
        cover_url=str(_first_non_null(m0, "coverUrl", "thumbUrl") or obj.get("coverUrl") or ""),
        source_url=str(_first_non_null(obj, "source_url", "share_url") or ""),
        media_type="images" if od.get("mediaType") == 2 else "video",
        publish_time=ts,
        raw_metrics={
            "play_count": play_raw,
            "like_count": like_raw,
            "comment_count": comment_raw,
            "collect_count": collect_raw,
            "share_count": share_raw,
        },
        work_status=str(_first_non_null(obj, "statusText", "auditStatus", "state_desc") or ""),
        source=source,
    )


def _sample_from_tiktok_raw(raw: dict, *, source: str = "") -> Optional[GrowthSample]:
    if not isinstance(raw, dict):
        return None
    aw = parse_tiktok_aweme(raw)
    if aw is None:
        return None
    wstats = extract_tiktok_work_stats(raw)
    stats_node = raw.get("stats") or raw.get("statsV2") or raw.get("statistics") or {}
    return _build_sample(
        item_id=aw.aweme_id,
        title=aw.desc,
        author_name=aw.author_name or aw.author_unique_id,
        cover_url=aw.cover or "",
        source_url=aw.source_url,
        media_type=aw.media_type,
        publish_time=aw.create_time,
        raw_metrics={
            "play_count": _first_non_null(stats_node, "playCount", "play_count", "viewCount") if isinstance(stats_node, dict) else wstats.get("play_count"),
            "like_count": _first_non_null(stats_node, "diggCount", "digg_count", "likeCount") if isinstance(stats_node, dict) else wstats.get("like_count"),
            "comment_count": _first_non_null(stats_node, "commentCount", "comment_count") if isinstance(stats_node, dict) else wstats.get("comment_count"),
            "collect_count": _first_non_null(stats_node, "collectCount", "collect_count") if isinstance(stats_node, dict) else wstats.get("collect_count"),
            "share_count": _first_non_null(stats_node, "shareCount", "share_count") if isinstance(stats_node, dict) else wstats.get("share_count"),
        },
        source=source,
    )


def _sample_from_bili_raw(raw: dict, *, source: str = "", from_space_list: bool = False) -> Optional[GrowthSample]:
    if not isinstance(raw, dict):
        return None
    if "Archive" in raw or "state_desc" in raw:
        w = parse_bili_creator_work(raw)
        if w:
            return _sample_from_account_work_dict("bilibili", w, source=source, play_reliable=True, like_reliable=True)
    bvid = str(_first_non_null(raw, "bvid", "item_id", "aweme_id") or "").strip()
    if not bvid:
        return None
    stat = raw.get("stat") if isinstance(raw.get("stat"), dict) else {}
    owner = raw.get("owner") if isinstance(raw.get("owner"), dict) else {}
    play_raw = _first_non_null(stat, "view") if stat else _first_non_null(raw, "play", "view", "play_count")
    like_raw = _first_non_null(stat, "like") if stat else _first_non_null(raw, "like", "like_count")
    if from_space_list and like_raw is None:
        like_raw = None
    comment_raw = _first_non_null(stat, "reply") if stat else _first_non_null(raw, "comment", "comment_count")
    collect_raw = _first_non_null(stat, "favorite", "fav") if stat else _first_non_null(raw, "favorites", "collect_count")
    share_raw = _first_non_null(stat, "share") if stat else _first_non_null(raw, "share_count")
    ts = int(parse_optional_metric(_first_non_null(raw, "pubdate", "created", "create_time"))[0] or 0)
    pic = str(_first_non_null(raw, "pic", "cover", "cover_url") or "")
    if pic.startswith("//"):
        pic = "https:" + pic
    return _build_sample(
        item_id=bvid,
        title=str(_first_non_null(raw, "title", "desc") or ""),
        author_name=str(_first_non_null(owner, "name") or _first_non_null(raw, "author") or ""),
        cover_url=pic,
        source_url=f"https://www.bilibili.com/video/{bvid}",
        media_type="video",
        publish_time=ts,
        raw_metrics={
            "play_count": play_raw,
            "like_count": like_raw,
            "comment_count": comment_raw,
            "collect_count": collect_raw,
            "share_count": share_raw,
        },
        work_status=str(_first_non_null(raw, "statusText", "auditStatus", "state_desc") or ""),
        source=source,
    )


async def _inspect_via_share_downloader(
    url: str,
    *,
    platform: str,
    account_id: int | None,
    proxy: str,
    user_agent: str,
    timeout: int,
) -> Tuple[Optional[GrowthSample], str]:
    """用 yt-dlp 元数据检查器兜底单条作品指标（适合 TikTok / 快手 / YouTube 等单链接）。"""
    cookie_file = ""
    eff_proxy = proxy
    eff_ua = user_agent
    if account_id is not None:
        try:
            from app.services import share_downloads as share_downloads_service
            cookie_file, acc_proxy, acc_ua = share_downloads_service._write_account_cookie_file(account_id)
            eff_proxy = acc_proxy or eff_proxy
            eff_ua = acc_ua or eff_ua
        except Exception:
            cookie_file = ""
    try:
        sd = ShareDownloader(
            Path(tempfile.gettempdir()) / "creatorhub_growth_inspect",
            user_agent=eff_ua,
            timeout=float(max(15, int(timeout or 30))),
        )
        raw_res = await sd.inspect(
            url,
            cookie_file=cookie_file,
            proxy=eff_proxy,
        )
        meta = raw_res.get("metadata") if isinstance(raw_res, dict) and isinstance(raw_res.get("metadata"), dict) else raw_res
        if isinstance(meta, dict) and not meta.get("id") and isinstance(meta.get("entries"), list) and meta["entries"]:
            first_entry = meta["entries"][0]
            if isinstance(first_entry, dict):
                meta = first_entry
        if not isinstance(meta, dict) or not meta:
            return None, "empty_metadata"
        iid = str(meta.get("id") or "").strip()
        if not iid:
            return None, "missing_item_id"
        sample = _build_sample(
            item_id=iid,
            title=str(meta.get("title") or meta.get("description") or ""),
            author_name=str(meta.get("uploader") or meta.get("channel") or ""),
            cover_url=str(meta.get("thumbnail") or ""),
            source_url=str(meta.get("webpage_url") or url),
            media_type="video",
            publish_time=int(meta.get("timestamp") or 0),
            raw_metrics={
                "play_count": meta.get("view_count"),
                "like_count": meta.get("like_count"),
                "comment_count": meta.get("comment_count"),
                "collect_count": None,
                "share_count": meta.get("repost_count"),
            },
            source="share_inspect",
        )
        return sample, ("" if sample else "empty_sample")
    except Exception as exc:
        return None, str(exc)[:220]
    finally:
        if cookie_file:
            try:
                Path(cookie_file).unlink(missing_ok=True)
            except Exception:
                pass


async def _enrich_growth_samples(
    engine,
    watch: WorkGrowthWatch,
    account: Optional[DouyinAccount],
    samples: list[GrowthSample],
) -> list[GrowthSample]:
    """二期深度补全：仅对范围内的最近 N 条作品补充列表接口缺失的完整指标。

    - YouTube (account / creator)：逐条查视频详情补全精确点赞量与评论数；
    - B 站 (creator)：逐条查稿件详情补全精确点赞、收藏与转发数；
    - 小红书 (account)：通过创作平台「笔记管理」补全本账号观看数与审核状态。
    任何单条补全失败均静默保留原列表指标，不影响主采集结果。
    """
    if not samples or not getattr(watch, "enrich_detail_metrics", False):
        return samples

    platform = str(watch.platform or "").strip().lower()
    scope_kind = str(watch.scope_kind or "").strip().lower()
    cap = max(1, min(20, int(getattr(watch, "enrich_detail_limit", 10) or 10)))
    timeout = max(10, int(getattr(engine.cfg.engine, "request_timeout_seconds", 20) or 20))
    block_media = bool(getattr(engine.cfg.engine, "block_media_resources", False))
    state = (account.storage_state or account.creator_storage_state or "") if account else ""
    raw_cookie = (account.cookie or "") if account else ""
    proxy = (account.proxy or "") if account else ""
    identity = (
        engine.browser.identity_for(account)
        if (account is not None and engine.browser is not None and callable(getattr(engine.browser, "identity_for", None)))
        else None
    )
    ua = engine._direct_request_ua(identity if identity is not None else account)

    # 先按范围筛选，只对最终入库的最新作品执行深度补全，节省请求配额
    scoped = filter_samples_by_scope(
        samples,
        scope_kind=scope_kind,
        recent_works=int(watch.recent_works or 0),
        recent_days=int(watch.recent_days or 0),
    )
    targets = scoped[:cap]
    if not targets:
        return samples

    if platform == "youtube" and scope_kind in {"account", "creator"}:
        ycli = YouTubeClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        try:
            async with ycli.session_scope():
                for idx, sample in enumerate(targets):
                    if sample.like_count is not None and sample.comment_count is not None:
                        continue
                    if idx > 0:
                        await asyncio.sleep(0.55)
                    try:
                        _, detail, err = await ycli.fetch_video_detail(sample.source_url or sample.item_id)
                    except Exception:
                        detail, err = None, "detail_error"
                    if isinstance(detail, dict) and not err:
                        lc, lc_approx = parse_optional_metric(detail.get("like_count"))
                        cc, cc_approx = parse_optional_metric(detail.get("comment_count"))
                        vc, vc_approx = parse_optional_metric(
                            detail.get("play_count") if detail.get("play_count") is not None else detail.get("view_count")
                        )
                        if vc is not None:
                            sample.play_count = vc
                            if vc_approx:
                                sample.approx_metrics["play_count"] = True
                            else:
                                sample.approx_metrics.pop("play_count", None)
                        if lc is not None:
                            sample.like_count = lc
                            if lc_approx:
                                sample.approx_metrics["like_count"] = True
                        if cc is not None:
                            sample.comment_count = cc
                            if cc_approx:
                                sample.approx_metrics["comment_count"] = True
                        if not sample.publish_time and detail.get("create_time"):
                            sample.publish_time = int(detail["create_time"])
                        sample.detail_enriched = True
        except Exception as exc:
            log.debug("YouTube 深度补全局部异常(watch=%s): %s", watch.id, exc)
        return scoped

    if platform == "bilibili" and scope_kind == "creator":
        bcli = BilibiliClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        try:
            async with bcli.session_scope():
                for idx, sample in enumerate(targets):
                    if sample.like_count is not None and sample.collect_count is not None and sample.share_count is not None:
                        continue
                    if idx > 0:
                        await asyncio.sleep(0.45)
                    try:
                        detail, err = await bcli.fetch_video_detail(sample.item_id)
                    except Exception:
                        detail, err = None, "detail_error"
                    if isinstance(detail, dict) and not err:
                        enriched = _sample_from_bili_raw(detail, source=sample.source or "api", from_space_list=False)
                        if enriched:
                            for mk in METRIC_KEYS:
                                val = getattr(enriched, mk)
                                if val is not None:
                                    setattr(sample, mk, val)
                                    if enriched.approx_metrics.get(mk):
                                        sample.approx_metrics[mk] = True
                                    else:
                                        sample.approx_metrics.pop(mk, None)
                            sample.detail_enriched = True
        except Exception as exc:
            log.debug("B 站深度补全局部异常(watch=%s): %s", watch.id, exc)
        return scoped

    if platform == "xhs" and scope_kind == "account" and engine.browser is not None and identity is not None:
        try:
            creator_notes, err = await fetch_creator_published(
                engine.browser, identity, settle_ms=2400, block_media=block_media
            )
            if creator_notes and not err:
                by_id: dict[str, dict] = {}
                for note in creator_notes:
                    if not isinstance(note, dict):
                        continue
                    nid = str(_first_non_null(note, "noteId", "note_id", "id") or "").strip()
                    if nid:
                        by_id[nid] = note
                for sample in scoped:
                    cn = by_id.get(sample.item_id)
                    if not cn:
                        continue
                    # 提取创作者中心提供的阅读/观看数与审核状态
                    view_raw = _first_non_null(
                        cn, "viewCount", "view_count", "readCount", "read_count",
                        "views", "playCount", "play_count", "impression",
                    )
                    if view_raw is None and isinstance(cn.get("stat"), dict):
                        view_raw = _first_non_null(cn["stat"], "viewCount", "view_count", "readCount", "views")
                    vc, vc_approx = parse_optional_metric(view_raw)
                    if vc is not None:
                        sample.play_count = vc
                        if vc_approx:
                            sample.approx_metrics["play_count"] = True
                        else:
                            sample.approx_metrics.pop("play_count", None)
                        sample.detail_enriched = True
                    # 补齐互动指标（若创作者中心有更新）
                    for mk, keys in (
                        ("like_count", ("likes", "likeCount", "liked_count")),
                        ("comment_count", ("comments_count", "commentCount", "comment_count")),
                        ("collect_count", ("collected_count", "collectCount", "collect_count")),
                        ("share_count", ("shared_count", "shareCount", "share_count")),
                    ):
                        raw_v = _first_non_null(cn, *keys)
                        val, is_approx = parse_optional_metric(raw_v)
                        if val is not None and (getattr(sample, mk) is None or val > int(getattr(sample, mk) or 0)):
                            setattr(sample, mk, val)
                            if is_approx:
                                sample.approx_metrics[mk] = True
                    st_txt = str(
                        _first_non_null(
                            cn, "status_desc", "statusDesc", "permission_msg",
                            "auditStatusDesc", "tab_name",
                        )
                        or ""
                    ).strip()
                    if st_txt:
                        sample.work_status = st_txt[:120]
                        sample.detail_enriched = True
        except Exception as exc:
            log.debug("小红书创作中心深度补全异常(watch=%s): %s", watch.id, exc)
        return scoped

    return samples


async def fetch_growth_samples(
    engine,
    watch: WorkGrowthWatch,
    account: Optional[DouyinAccount],
) -> Tuple[list[GrowthSample], str, str]:
    """根据监控任务配置采集全平台实时作品指标（含二期深度补全）。"""
    samples, source, error = await _fetch_growth_samples_core(engine, watch, account)
    if samples and getattr(watch, "enrich_detail_metrics", False):
        samples = await _enrich_growth_samples(engine, watch, account, samples)
    return samples, source, error


async def _fetch_growth_samples_core(
    engine,
    watch: WorkGrowthWatch,
    account: Optional[DouyinAccount],
) -> Tuple[list[GrowthSample], str, str]:
    """根据监控任务配置采集全平台实时作品指标。

    返回 ``(samples, source, error)``。
    """
    platform = str(watch.platform or "douyin").strip().lower()
    scope_kind = str(watch.scope_kind or "account").strip().lower()
    timeout = max(10, int(getattr(engine.cfg.engine, "request_timeout_seconds", 20) or 20))
    block_media = bool(getattr(engine.cfg.engine, "block_media_resources", False))

    state = (account.storage_state or account.creator_storage_state or "") if account else ""
    raw_cookie = (account.cookie or "") if account else ""
    proxy = (account.proxy or "") if account else ""
    identity = (
        engine.browser.identity_for(account)
        if (account is not None and engine.browser is not None and callable(getattr(engine.browser, "identity_for", None)))
        else None
    )
    ua = engine._direct_request_ua(identity if identity is not None else account)
    dy_env = douyin_client_environment(identity if identity is not None else account)
    limit_items = min(100, max(10, int(watch.recent_works or 20)))
    max_pages = max(2, min(8, (limit_items // 15) + 2))

    # ══════════════════════════════════════════════════════════════
    # 1. 本账号自有作品模式 (scope_kind == "account")
    # ══════════════════════════════════════════════════════════════
    if scope_kind == "account":
        if account is None:
            return [], "", "本账号监控必须选择已登录账号"
        uid = (
            account.douyin_id if platform == "tiktok"
            else (account.douyin_id or account.sec_uid or account.uid) if platform == "twitter"
            else (account.sec_uid or account.uid or account.douyin_id) if platform in {"instagram", "facebook", "youtube"}
            else account.sec_uid
        ) or ""

        works: list[dict] = []
        source = "browser"
        err = ""
        play_reliable = True
        like_reliable = True

        if platform == "douyin":
            eng = engine.cfg.engine
            cli_path = str(getattr(eng, "douyin_open_cli_path", "") or "")
            data_dir = Path(engine.cfg.db_path).expanduser().resolve().parent
            if (
                bool(getattr(eng, "douyin_open_cli_enabled", False))
                and bool(getattr(eng, "douyin_open_cli_use_for_account_works", True))
                and find_douyin_open_cli(cli_path)
                and account.id is not None
                and read_account_cli_meta(data_dir, account.id).get("logged_in")
            ):
                cli_client = DouyinOpenCliClient(
                    binary_path=cli_path,
                    data_dir=data_dir,
                    account_id=account.id,
                    timeout_seconds=float(getattr(eng, "douyin_open_cli_timeout_seconds", 120) or 120),
                )
                cli_items, cli_err = await cli_client.fetch_own_videos(max_pages=min(6, max_pages), count=30)
                if not cli_err and cli_items:
                    works = cli_items
                    source = "open_cli"
                    play_reliable = any((w.get("play_count") or 0) > 0 for w in works)
            if not works:
                transport = resolve_transport(engine.cfg, "douyin", "account_works", account)
                mode = transport["effective_mode"]
                if mode in {"api", "hybrid"}:
                    cookie = dy_cookie_from_state(state) or raw_cookie
                    api_items, api_err = await fetch_douyin_account_works_api(
                        cookie, ua, uid, timeout=timeout, proxy=proxy, environment=dy_env
                    )
                    if api_items:
                        works = api_items
                        source = "api"
                    elif mode == "api" or (api_err and classify_platform_error(api_err)[0] in {RiskCategory.AUTH, RiskCategory.RISK}):
                        err = api_err or "empty"
                if not works and not err and engine.browser is not None and identity is not None:
                    works, err = await fetch_account_works(
                        engine.browser, identity, platform, uid, max_scrolls=max_pages, block_media=block_media
                    )
                    source = "browser"
                play_reliable = any((w.get("play_count") or 0) > 0 for w in works)

        elif platform == "bilibili" and (state or raw_cookie):
            bcli = BilibiliClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with bcli.session_scope():
                works, err = await bcli.fetch_all_creator_archives(max_pages=max_pages)
            source = "api"
            if not works and not err.startswith("logged_out") and engine.browser is not None and identity is not None:
                works, err = await fetch_account_works(
                    engine.browser, identity, platform, uid, max_scrolls=max_pages, block_media=block_media
                )
                source = "browser"

        elif platform == "tiktok" and state and (uid or account.sec_uid):
            tcli = TikTokNativeClient(
                storage_state=state,
                user_agent=ua,
                proxy=proxy,
                locale=account.locale or "en-US",
                timezone=account.timezone_id or "America/New_York",
                viewport=(account.viewport_w or 1280, account.viewport_h or 800),
                region=(getattr(account, "exit_country", "") or getattr(account, "fp_country", "") or "US"),
                device_seed=(account.fp_seed or str(account.id or "creatorhub")),
                timeout=timeout,
            )
            async with tcli.session_scope():
                tk_res = await tcli.profile_works(
                    uid, sec_uid=account.sec_uid or "", max_results=limit_items, max_pages=max_pages
                )
            works = [w for w in (_norm_tiktok_work(it) for it in (tk_res.items or [])) if w]
            source = "api"
            err = "" if works or tk_res.category == "empty_valid" else (tk_res.error or "")
            if not works and tk_res.category not in {"empty_valid", "auth_failure", "verification_required"} and engine.browser is not None and identity is not None:
                works, err = await fetch_account_works(
                    engine.browser, identity, platform, uid, max_scrolls=max_pages, block_media=block_media
                )
                source = "browser"

        elif platform == "instagram" and (state or raw_cookie):
            icli = InstagramClient(
                state or raw_cookie, ua, proxy=proxy, timeout=timeout,
                account_seed=account.fp_seed or account.profile_dir or "",
                timezone_id=account.timezone_id or "Asia/Shanghai",
            )
            async with icli.session_scope():
                target_u = uid or icli.self_uid
                if not target_u:
                    prof, perr = await icli.fetch_self_profile()
                    if not perr and prof:
                        target_u = str(prof.get("uid") or prof.get("unique_id") or "")
                works, err = await icli.fetch_all_creator_works(target_u, max_pages=max_pages) if target_u else ([], "missing_uid")
            source = "api"

        elif platform == "twitter" and (state or raw_cookie):
            tcli = TwitterClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with tcli.session_scope():
                target_u = uid
                if not target_u:
                    prof, perr = await tcli.fetch_self_profile()
                    if not perr and prof:
                        target_u = str(prof.get("unique_id") or prof.get("uid") or "")
                raw_tweets, _tw_user, err = (
                    await tcli.fetch_user_tweets(target_u, max_pages=max_pages)
                    if target_u else ([], {}, "missing_uid")
                )
            works = [w for w in (parse_twitter_creator_work(it) for it in (raw_tweets or [])) if w]
            source = "api"

        elif platform == "facebook" and (state or raw_cookie):
            fcli = FacebookClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with fcli.session_scope():
                target_u = uid
                if not target_u:
                    prof, perr = await fcli.fetch_self_profile()
                    if not perr and prof:
                        target_u = str(prof.get("unique_id") or prof.get("sec_uid") or prof.get("uid") or "")
                works, err = await fcli.fetch_all_creator_works(target_u, max_pages=max_pages, max_items=limit_items) if target_u else ([], "missing_uid")
            source = "api"

        elif platform == "youtube" and (state or raw_cookie):
            ycli = YouTubeClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with ycli.session_scope():
                target_u = uid
                if not target_u:
                    prof, perr = await ycli.fetch_self_profile()
                    if not perr and prof:
                        target_u = str(prof.get("unique_id") or prof.get("sec_uid") or prof.get("uid") or "")
                works, err = await ycli.fetch_all_creator_works(target_u, max_pages=max_pages, max_items=limit_items) if target_u else ([], "missing_uid")
            source = "api"
            like_reliable = any((w.get("like_count") or 0) > 0 for w in works)

        else:
            if engine.browser is None or identity is None:
                return [], "", "浏览器未就绪，无法同步该平台本账号作品"
            works, err = await fetch_account_works(
                engine.browser, identity, platform, uid, max_scrolls=max_pages, block_media=block_media
            )
            source = "browser"
            if platform in {"xhs", "rednote"}:
                play_reliable = any((w.get("play_count") or 0) > 0 for w in works)

        if err and not works:
            return [], source, err
        samples = [
            s for s in (
                _sample_from_account_work_dict(
                    platform, w, source=source, play_reliable=play_reliable, like_reliable=like_reliable
                )
                for w in works
            )
            if s is not None
        ]
        return samples, source, ("" if samples else (err or "empty"))

    # ══════════════════════════════════════════════════════════════
    # 2. 创作者主页模式 (scope_kind == "creator")
    # ══════════════════════════════════════════════════════════════
    if scope_kind == "creator":
        target_ref = str(watch.target_id_ref or "").strip()
        if not target_ref:
            return [], "", "缺少创作者主页目标标识"

        if platform == "douyin":
            transport = resolve_transport(engine.cfg, "douyin", "public_monitor", account)
            mode = transport["effective_mode"]
            raw_items: list[dict] = []
            err = ""
            source = "api"
            if mode in {"api", "hybrid"}:
                cookie = dy_cookie_from_state(state) or raw_cookie
                if cookie:
                    cli = DouyinClient(cookie, ua, timeout=timeout, proxy=proxy, **dy_env)
                    async with cli.session_scope():
                        raw_items, _, err = await cli.fetch_creator_videos(target_ref, max_pages=max_pages)
                else:
                    err = "api_missing_cookie"
            if not raw_items and mode != "api" and engine.browser is not None and identity is not None:
                raw_items, _, err = await fetch_videos(
                    engine.browser, identity, target_ref, set(), max_scrolls=max_pages, block_media=block_media
                )
                source = "browser"
            if err and not raw_items:
                return [], source, err
            samples = [s for s in (_sample_from_douyin_raw(it, source=source) for it in raw_items) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "xhs":
            raw_items = []
            err = ""
            source = "api"
            use_browser = engine._xhs_browser_reads_enabled(account)
            if not use_browser and account is not None:
                try:
                    cli = engine._xhs_client(identity, state, proxy)
                    if cli is not None:
                        res = await cli.notes_by_creator(target_ref, page_size=min(30, limit_items), xsec_token=watch.xsec_token or "")
                        raw_items = list((res or {}).get("notes") or [])
                except Exception as exc:
                    err = str(exc)
            if not raw_items and engine.browser is not None and identity is not None:
                raw_items, _, err = await fetch_xhs_notes(
                    engine.browser, identity, target_ref, set(),
                    xsec_token=watch.xsec_token or "", max_scrolls=max_pages, block_media=block_media
                )
                source = "browser"
            if err and not raw_items:
                return [], source, err
            samples = [s for s in (_sample_from_xhs_raw(it, platform="xhs", source=source) for it in raw_items) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "rednote":
            raw_items = []
            err = ""
            source = "api"
            cookie_s = rednote_cookie_str_from_state(state) or raw_cookie
            if cookie_s and rednote_has_a1(cookie_s):
                cli = RednoteApiClient(cookie_s, ua, proxy=proxy, timeout=timeout)
                try:
                    async with cli.session_scope():
                        res = await cli.notes_by_creator(target_ref, page_size=min(30, limit_items), xsec_token=watch.xsec_token or "")
                        raw_items = list((res or {}).get("notes") or [])
                except Exception as exc:
                    err = str(exc)
            if not raw_items and engine.browser is not None and identity is not None:
                raw_items, _, err = await fetch_rednote_notes(
                    engine.browser, identity, target_ref, set(),
                    xsec_token=watch.xsec_token or "", max_scrolls=max_pages
                )
                source = "browser"
            if err and not raw_items:
                return [], source, err
            samples = [s for s in (_sample_from_xhs_raw(it, platform="rednote", source=source) for it in raw_items) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "kuaishou":
            if engine.browser is None or identity is None:
                return [], "", "快手主页采集需要可用浏览器上下文与登录账号"
            raw_items, _, err = await fetch_ks_videos(
                engine.browser, identity, target_ref, set(), max_scrolls=max_pages, block_media=block_media
            )
            if err and not raw_items:
                return [], "browser", err
            samples = [s for s in (_sample_from_ks_raw(it, source="browser") for it in raw_items) if s]
            return samples, "browser", ("" if samples else (err or "empty"))

        if platform == "shipinhao":
            proto_cli = ChannelsProtocolClient.from_config(engine.cfg)
            if proto_cli is None:
                return [], "protocol", "监控他人视频号主页需先在「设置 → 视频号微信通道」连接本机微信"
            try:
                raw_items, _, err = await proto_cli.fetch_user_feeds(target_ref, max_results=limit_items, max_pages=max_pages)
            finally:
                await proto_cli.close()
            if err and not raw_items:
                return [], "protocol", err
            samples = [s for s in (_sample_from_channels_raw(it, source="protocol", is_own_creator=False) for it in raw_items) if s]
            return samples, "protocol", ("" if samples else (err or "empty"))

        if platform == "tiktok":
            raw_items = []
            err = ""
            source = "api"
            if state:
                tcli = TikTokNativeClient(
                    storage_state=state, user_agent=ua, proxy=proxy,
                    locale=(account.locale if account else "en-US") or "en-US",
                    timezone=(account.timezone_id if account else "America/New_York") or "America/New_York",
                    viewport=((account.viewport_w or 1280, account.viewport_h or 800) if account else (1280, 800)),
                    region=(getattr(account, "exit_country", "") or getattr(account, "fp_country", "") or "US") if account else "US",
                    device_seed=((account.fp_seed or str(account.id or "creatorhub")) if account else "creatorhub"),
                    timeout=timeout,
                )
                async with tcli.session_scope():
                    tk_res = await tcli.profile_works(target_ref, max_results=limit_items, max_pages=max_pages)
                raw_items = list(tk_res.items or [])
                err = "" if raw_items or tk_res.category == "empty_valid" else (tk_res.error or "")
            if not raw_items and engine.browser is not None and identity is not None:
                raw_items, err = await fetch_tiktok_profile_works(
                    engine.browser, identity, target_ref, known_ids=set(), max_scrolls=max_pages, block_media=block_media
                )
                source = "browser"
            if err and not raw_items:
                return [], source, err
            samples = [s for s in (_sample_from_tiktok_raw(it, source=source) for it in raw_items) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "bilibili":
            raw_items = []
            err = ""
            source = "api"
            bcli = BilibiliClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with bcli.session_scope():
                raw_items, _, err = await bcli.fetch_user_videos(target_ref, pn=1, ps=min(50, limit_items))
            if not raw_items and engine.browser is not None and identity is not None:
                raw_items, _, err = await fetch_bili_videos(
                    engine.browser, identity, target_ref, set(), max_scrolls=max_pages
                )
                source = "browser"
            if err and not raw_items:
                return [], source, err
            samples = [s for s in (_sample_from_bili_raw(it, source=source, from_space_list=True) for it in raw_items) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "instagram":
            works = []
            err = ""
            source = "api"
            if state or raw_cookie:
                icli = InstagramClient(
                    state or raw_cookie, ua, proxy=proxy, timeout=timeout,
                    account_seed=(account.fp_seed or account.profile_dir or "") if account else "",
                    timezone_id=(account.timezone_id or "Asia/Shanghai") if account else "Asia/Shanghai",
                )
                async with icli.session_scope():
                    works, err = await icli.fetch_all_creator_works(target_ref, max_pages=max_pages)
            if not works and engine.browser is not None and identity is not None:
                raw_posts, _, err = await fetch_ig_posts(engine.browser, identity, target_ref, set(), max_scrolls=max_pages)
                works = [w for w in (parse_ig_creator_work(it) for it in (raw_posts or [])) if w]
                source = "browser"
            if err and not works:
                return [], source, err
            samples = [s for s in (_sample_from_account_work_dict("instagram", w, source=source) for w in works) if s]
            return samples, source, ("" if samples else (err or "empty"))

        if platform == "twitter":
            tcli = TwitterClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with tcli.session_scope():
                raw_tweets, _tw_user, err = await tcli.fetch_user_tweets(target_ref, max_pages=max_pages)
            if err and not raw_tweets:
                return [], "api", err
            works = [w for w in (parse_twitter_creator_work(it) for it in (raw_tweets or [])) if w]
            samples = [s for s in (_sample_from_account_work_dict("twitter", w, source="api") for w in works) if s]
            return samples, "api", ("" if samples else (err or "empty"))

        if platform == "facebook":
            fcli = FacebookClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with fcli.session_scope():
                works, err = await fcli.fetch_all_creator_works(target_ref, max_pages=max_pages, max_items=limit_items)
            if err and not works:
                return [], "api", err
            samples = [s for s in (_sample_from_account_work_dict("facebook", w, source="api") for w in works) if s]
            return samples, "api", ("" if samples else (err or "empty"))

        if platform == "youtube":
            works = []
            err = ""
            source = "api"
            ycli = YouTubeClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
            async with ycli.session_scope():
                works, err = await ycli.fetch_all_creator_works(target_ref, max_pages=max_pages, max_items=limit_items)
            if not works and engine.browser is not None and identity is not None:
                raw_yt, _, err = await fetch_youtube_channel_videos(
                    engine.browser, identity, target_ref,
                    max_scrolls=max_pages, limit=limit_items, block_media=block_media,
                )
                works = [w for w in (parse_youtube_creator_work(it) for it in (raw_yt or [])) if w]
                source = "browser"
            if err and not works:
                return [], source, err
            like_ok = any((w.get("like_count") or 0) > 0 for w in works)
            samples = [
                s for s in (
                    _sample_from_account_work_dict("youtube", w, source=source, play_reliable=True, like_reliable=like_ok)
                    for w in works
                )
                if s
            ]
            return samples, source, ("" if samples else (err or "empty"))

        return [], "", f"暂不支持平台 {platform}"

    # ══════════════════════════════════════════════════════════════
    # 3. 指定单作品链接模式 (scope_kind == "work")
    # ══════════════════════════════════════════════════════════════
    item_id = str(watch.target_id_ref or "").strip()
    target_url = str(watch.target_url or "").strip()
    if not item_id and not target_url:
        return [], "", "缺少目标作品 ID 或链接"

    if platform == "douyin":
        # 如果该账号启用了抖音官方 CLI，先查自有作品是否命中（可拿到真实播放量）
        if account is not None and account.id is not None:
            eng = engine.cfg.engine
            cli_path = str(getattr(eng, "douyin_open_cli_path", "") or "")
            data_dir = Path(engine.cfg.db_path).expanduser().resolve().parent
            if (
                bool(getattr(eng, "douyin_open_cli_enabled", False))
                and find_douyin_open_cli(cli_path)
                and read_account_cli_meta(data_dir, account.id).get("logged_in")
            ):
                try:
                    cli_client = DouyinOpenCliClient(
                        binary_path=cli_path, data_dir=data_dir, account_id=account.id,
                        timeout_seconds=float(getattr(eng, "douyin_open_cli_timeout_seconds", 120) or 120),
                    )
                    cli_items, cli_err = await cli_client.fetch_own_videos(max_pages=4, count=30)
                    if not cli_err and cli_items:
                        matched = next((w for w in cli_items if str(w.get("item_id") or "") == item_id), None)
                        if matched:
                            s = _sample_from_account_work_dict("douyin", matched, source="open_cli", play_reliable=True)
                            if s:
                                return [s], "open_cli", ""
                except Exception:
                    pass

        transport = resolve_transport(engine.cfg, "douyin", "share_download", account)
        mode = transport["effective_mode"]
        raw = None
        err = ""
        source = "api"
        if mode in {"api", "hybrid"}:
            cookie = dy_cookie_from_state(state) or raw_cookie
            if cookie:
                cli = DouyinClient(cookie, ua, timeout=timeout, proxy=proxy, storage_state=state, **dy_env)
                async with cli.session_scope():
                    raw = await cli.fetch_video_detail(item_id)
                err = cli.last_error or ("" if raw else "empty_response")
            else:
                err = "api_missing_cookie"
        if not raw and mode != "api" and engine.browser is not None and identity is not None:
            raw, err = await fetch_douyin_video_detail(engine.browser, identity, item_id, source_url=target_url)
            source = "browser"
        if not raw:
            return [], source, err or "无法获取抖音作品详情"
        sample = _sample_from_douyin_raw(raw, source=source)
        return ([sample], source, "") if sample else ([], source, "解析抖音作品详情失败")

    if platform == "bilibili":
        bcli = BilibiliClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        async with bcli.session_scope():
            detail, err = await bcli.fetch_video_detail(item_id or target_url)
        if not detail:
            return [], "api", err or "无法获取 B 站视频详情"
        sample = _sample_from_bili_raw(detail, source="api", from_space_list=False)
        return ([sample], "api", "") if sample else ([], "api", "解析 B 站视频详情失败")

    if platform == "youtube":
        raw_detail = None
        err = ""
        source = "api"
        ycli = YouTubeClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        async with ycli.session_scope():
            aw, raw_detail, err = await ycli.fetch_video_detail(target_url or item_id)
        if not raw_detail and engine.browser is not None and identity is not None:
            raw_detail, err = await fetch_youtube_video_detail(
                engine.browser, identity,
                target_url or f"https://www.youtube.com/watch?v={item_id}",
                block_media=block_media,
            )
            source = "browser"
        if isinstance(raw_detail, dict):
            s = _build_sample(
                item_id=str(raw_detail.get("id") or item_id),
                title=str(raw_detail.get("title") or raw_detail.get("desc") or ""),
                author_name=str(raw_detail.get("author") or raw_detail.get("author_name") or ""),
                cover_url=str(raw_detail.get("cover") or raw_detail.get("thumbnail") or ""),
                source_url=str(raw_detail.get("source_url") or target_url or f"https://www.youtube.com/watch?v={item_id}"),
                media_type="video",
                publish_time=int(raw_detail.get("create_time") or 0),
                raw_metrics={
                    "play_count": raw_detail.get("play_count") if raw_detail.get("play_count") is not None else raw_detail.get("view_count"),
                    "like_count": raw_detail.get("like_count"),
                    "comment_count": (
                        None
                        if (
                            (raw_detail.get("is_live") or raw_detail.get("has_comment_section") is False)
                            and not (raw_detail.get("comment_count") or 0)
                        )
                        else raw_detail.get("comment_count")
                    ),
                    "collect_count": None,
                    "share_count": None,
                },
                source=source,
            )
            if s:
                return [s], source, ""
        sample, s_err = await _inspect_via_share_downloader(
            target_url or f"https://www.youtube.com/watch?v={item_id}",
            platform="youtube", account_id=(account.id if account else None),
            proxy=proxy, user_agent=ua, timeout=timeout,
        )
        return ([sample], "share_inspect", "") if sample else ([], source, err or s_err or "无法获取 YouTube 视频详情")

    if platform == "twitter":
        raw_node = None
        err = ""
        source = "api"
        tcli = TwitterClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        async with tcli.session_scope():
            raw_node, err = await tcli.fetch_tweet_detail(target_url or item_id)
            if not raw_node:
                _syn_aw, raw_node, err2 = await tcli.fetch_tweet_syndication(target_url or item_id)
                err = err2 or err
        if not raw_node and engine.browser is not None and identity is not None:
            raw_node, err = await fetch_twitter_tweet_detail(engine.browser, identity, target_url or item_id)
            source = "browser"
        if not raw_node:
            return [], source, err or "无法获取推文详情"
        work = parse_twitter_creator_work(raw_node)
        sample = _sample_from_account_work_dict("twitter", work, source=source) if work else None
        return ([sample], source, "") if sample else ([], source, "解析推文数据失败")

    if platform == "instagram":
        icli = InstagramClient(
            state or raw_cookie, ua, proxy=proxy, timeout=timeout,
            account_seed=(account.fp_seed or account.profile_dir or "") if account else "",
            timezone_id=(account.timezone_id or "Asia/Shanghai") if account else "Asia/Shanghai",
        )
        async with icli.session_scope():
            aw, raw_item, err = await icli.fetch_media_info(target_url or item_id)
        if not raw_item:
            return [], "api", err or "无法获取 Instagram 作品详情"
        work = parse_ig_creator_work(raw_item)
        sample = _sample_from_account_work_dict("instagram", work, source="api") if work else None
        return ([sample], "api", "") if sample else ([], "api", "解析 Instagram 作品详情失败")

    if platform == "facebook":
        fcli = FacebookClient(state or raw_cookie, ua, proxy=proxy, timeout=timeout)
        aw = None
        raw_fb = None
        err = ""
        source = "api"
        async with fcli.session_scope():
            aw, err = await fcli.fetch_post_detail(target_url or item_id)
        if aw is None and engine.browser is not None and identity is not None:
            raw_fb, err = await fetch_facebook_post_detail(engine.browser, identity, target_url or item_id)
            source = "browser"
            if isinstance(raw_fb, dict):
                fb_work = parse_facebook_creator_work(raw_fb)
                if fb_work:
                    s = _sample_from_account_work_dict("facebook", fb_work, source=source)
                    if s:
                        return [s], source, ""
        if aw is not None:
            s = _build_sample(
                item_id=aw.aweme_id or item_id,
                title=aw.desc,
                author_name=aw.author_name,
                cover_url=aw.cover or "",
                source_url=aw.source_url or target_url,
                media_type=aw.media_type,
                publish_time=aw.create_time,
                raw_metrics={
                    "play_count": None,
                    "like_count": aw.like_count,
                    "comment_count": aw.comment_count,
                    "collect_count": None,
                    "share_count": None,
                },
                source=source,
            )
            if s:
                return [s], source, ""
        return [], source, err or "无法获取 Facebook 帖子详情"

    if platform == "xhs":
        raw = None
        err = ""
        source = "api"
        use_browser = engine._xhs_browser_reads_enabled(account)
        if not use_browser and account is not None:
            try:
                cli = engine._xhs_client(identity, state, proxy)
                if cli is not None:
                    raw = await cli.note_detail_raw(item_id, xsec_token=watch.xsec_token or "")
            except Exception as exc:
                err = str(exc)
        if not raw and engine.browser is not None and identity is not None:
            raw, err = await fetch_xhs_note_detail(
                engine.browser, identity, item_id, xsec_token=watch.xsec_token or "", block_media=block_media
            )
            source = "browser"
        if not raw:
            return [], source, err or "无法获取小红书笔记详情"
        sample = _sample_from_xhs_raw(raw, platform="xhs", source=source)
        return ([sample], source, "") if sample else ([], source, "解析小红书笔记详情失败")

    if platform == "rednote":
        raw = None
        err = ""
        source = "api"
        cookie_s = rednote_cookie_str_from_state(state) or raw_cookie
        if cookie_s and rednote_has_a1(cookie_s):
            cli = RednoteApiClient(cookie_s, ua, proxy=proxy, timeout=timeout)
            try:
                async with cli.session_scope():
                    raw = await cli.note_detail_raw(item_id, xsec_token=watch.xsec_token or "")
            except Exception as exc:
                err = str(exc)
        if not raw and engine.browser is not None and identity is not None:
            raw, err = await fetch_rednote_note_detail(
                engine.browser, identity, item_id, xsec_token=watch.xsec_token or "", block_media=block_media
            )
            source = "browser"
        if not raw:
            return [], source, err or "无法获取海外小红书笔记详情"
        sample = _sample_from_xhs_raw(raw, platform="rednote", source=source)
        return ([sample], source, "") if sample else ([], source, "解析海外小红书笔记详情失败")

    if platform == "shipinhao":
        # 优先本机微信视频号通道读取单作品详情；如未连接且绑定了本账号，从视频号助手本账号作品匹配
        proto_cli = ChannelsProtocolClient.from_config(engine.cfg)
        if proto_cli is not None:
            try:
                obj, err = await proto_cli.fetch_feed_detail(
                    object_id=item_id,
                    object_nonce_id=watch.object_nonce_id or "",
                    share_url=target_url,
                    proxy=proxy,
                )
            finally:
                await proto_cli.close()
            if obj:
                s = _sample_from_channels_raw(obj, source="protocol", is_own_creator=False)
                if s:
                    return [s], "protocol", ""
        if account is not None and engine.browser is not None and identity is not None:
            works, err = await fetch_account_works(
                engine.browser, identity, "shipinhao", "", max_scrolls=4, block_media=block_media
            )
            matched = next((w for w in works if str(w.get("item_id") or "") == item_id), None)
            if matched:
                s = _sample_from_account_work_dict("shipinhao", matched, source="browser", play_reliable=True)
                if s:
                    return [s], "browser", ""
            return [], "browser", err or "未在本账号作品中找到该视频号作品；监控他人作品请先连接本机微信通道"
        return [], "protocol", "监控视频号单作品请先连接本机微信视频号通道或选择已登录本账号"

    if platform == "tiktok":
        # 若已知作者名，先通过原生 profile_works 精准命中目标视频（含完整 5 项指标）
        if watch.author_unique_id and state:
            try:
                tcli = TikTokNativeClient(
                    storage_state=state, user_agent=ua, proxy=proxy,
                    locale=(account.locale if account else "en-US") or "en-US",
                    timezone=(account.timezone_id if account else "America/New_York") or "America/New_York",
                    viewport=((account.viewport_w or 1280, account.viewport_h or 800) if account else (1280, 800)),
                    region=(getattr(account, "exit_country", "") or getattr(account, "fp_country", "") or "US") if account else "US",
                    device_seed=((account.fp_seed or str(account.id or "creatorhub")) if account else "creatorhub"),
                    timeout=timeout,
                )
                async with tcli.session_scope():
                    tk_res = await tcli.profile_works(watch.author_unique_id, max_results=60, max_pages=4)
                for raw_it in (tk_res.items or []):
                    cand = _sample_from_tiktok_raw(raw_it, source="api")
                    if cand and cand.item_id == item_id:
                        return [cand], "api", ""
            except Exception:
                pass
        url_for_inspect = target_url or (
            f"https://www.tiktok.com/@{watch.author_unique_id.lstrip('@')}/video/{item_id}"
            if watch.author_unique_id else f"https://www.tiktok.com/video/{item_id}"
        )
        sample, err = await _inspect_via_share_downloader(
            url_for_inspect, platform="tiktok",
            account_id=(account.id if account else None),
            proxy=proxy, user_agent=ua, timeout=timeout,
        )
        if sample:
            if item_id:
                sample.item_id = item_id
            return [sample], "share_inspect", ""
        return [], "share_inspect", err or "无法获取 TikTok 单作品数据"

    if platform == "kuaishou":
        url_for_inspect = target_url or f"https://www.kuaishou.com/short-video/{item_id}"
        ks_err = ""
        if engine.browser is not None and identity is not None:
            raw_ks, ks_err = await fetch_ks_video_detail(
                engine.browser,
                identity,
                item_id,
                source_url=url_for_inspect,
                block_media=block_media,
            )
            if isinstance(raw_ks, dict):
                sample = _sample_from_ks_raw(raw_ks, source="browser")
                if sample:
                    if item_id:
                        sample.item_id = item_id
                    return [sample], "browser", ""
        sample, err = await _inspect_via_share_downloader(
            url_for_inspect, platform="kuaishou",
            account_id=(account.id if account else None),
            proxy=proxy, user_agent=ua, timeout=timeout,
        )
        if sample:
            if item_id:
                sample.item_id = item_id
            return [sample], "share_inspect", ""
        return [], "browser" if ks_err else "share_inspect", ks_err or err or "无法获取快手单作品数据"

    return [], "", f"暂不支持平台 {platform} 的单作品采集"
