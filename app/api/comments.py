"""评论监控目标管理与已采集评论查询清理接口。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, or_
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.engine.cadence import row_deadline
from app.engine.comment_watches import preserve_comment_cursors
from app.models import (
    CommentRecord,
    CommentWatch,
    CommentWatchWorkCursor,
    DouyinAccount,
    NotificationChannel,
)
from app.monitor_notify import (
    bound_channel_summaries,
    dump_channel_ids,
    dump_notify_payload,
    load_channels_map,
    parse_channel_ids_json,
    parse_notify_payload_json,
)
from app.platforms.bilibili import looks_like_bili_work, resolve_bili_mid, resolve_bili_work
from app.platforms.channels import looks_like_photo as channels_looks_like_photo, parse_channels_url, resolve_channels_photo_id
from app.platforms.douyin import resolve_aweme_id, resolve_sec_uid
from app.platforms.facebook import looks_like_facebook_post, resolve_facebook_target, resolve_facebook_user_target
from app.platforms.instagram import looks_like_ig_work, resolve_ig_user_target, resolve_ig_work_ref
from app.platforms.kuaishou import looks_like_photo as ks_looks_like_photo, resolve_ks_photo_id, resolve_ks_user_id
from app.platforms.rednote import looks_like_rednote_note, resolve_rednote_note, resolve_rednote_user
from app.platforms.youtube import looks_like_youtube_video, resolve_youtube_channel_target, resolve_youtube_video_ref
from app.platforms.twitter import looks_like_twitter_tweet, resolve_twitter_target, resolve_twitter_user_target
from app.platforms.xhs import looks_like_note as xhs_looks_like_note, resolve_note as xhs_resolve_note, resolve_user as xhs_resolve_user
from app.progress_hub import progress_hub
from app.scheduling import utc_iso
from app.services import collections as collections_service
from app.services import contents as contents_service
from app.services import metadata as metadata_service
from app.services import watch_records as watch_records_service

router = APIRouter()
_log = logging.getLogger("creatorhub.comments")


# ─────────── 评论监控(独立实体)───────────
class WatchIn(BaseModel):
    url_or_id: str                       # 视频/笔记链接、主页链接、id
    platform: str = "douyin"            # douyin | xhs
    kind: str = "auto"                  # auto | video(单条视频/笔记) | user(账号/创作者)
    mode: str = "public"               # public | creator(仅抖音 user)
    account_id: int | None = None
    interval_seconds: int = 600
    recent_works: int = 0
    recent_days: int = 0
    max_scrolls: int = 0
    baseline_only: bool = False
    max_comment_age_minutes: int = 0
    comment_scope: str = "all"
    exclude_author_self: bool = False
    include_keywords: list[str] | str = PydanticField(default_factory=list)
    exclude_keywords: list[str] | str = PydanticField(default_factory=list)
    notify_enabled: bool = True
    notify_channel_ids: list[int] = PydanticField(default_factory=list)
    notify_payload: dict[str, Any] | None = None
    alias: str = ""
    group_name: str = ""
    tags: list[str] = PydanticField(default_factory=list)


class WatchBatchIn(BaseModel):
    url_or_ids: list[str] = PydanticField(default_factory=list)
    platform: str = "douyin"
    kind: str = "auto"
    mode: str = "public"
    account_id: int | None = None
    interval_seconds: int = 600
    recent_works: int = 0
    recent_days: int = 0
    max_scrolls: int = 0
    baseline_only: bool = False
    max_comment_age_minutes: int = 0
    comment_scope: str = "all"
    exclude_author_self: bool = False
    include_keywords: list[str] | str = PydanticField(default_factory=list)
    exclude_keywords: list[str] | str = PydanticField(default_factory=list)
    notify_enabled: bool = True
    notify_channel_ids: list[int] = PydanticField(default_factory=list)
    notify_payload: dict[str, Any] | None = None
    group_name: str = ""
    tags: list[str] = PydanticField(default_factory=list)


class WatchUpdate(BaseModel):
    enabled: bool | None = None
    interval_seconds: int | None = None
    mode: str | None = None
    account_id: int | None = None
    recent_works: int | None = None
    recent_days: int | None = None
    max_scrolls: int | None = None
    baseline_only: bool | None = None
    max_comment_age_minutes: int | None = None
    comment_scope: str | None = None
    exclude_author_self: bool | None = None
    include_keywords: list[str] | str | None = None
    exclude_keywords: list[str] | str | None = None
    notify_enabled: bool | None = None
    notify_channel_ids: list[int] | None = None
    notify_payload: dict[str, Any] | None = None
    alias: str | None = None
    group_name: str | None = None
    tags: list[str] | None = None


class WatchBatchUpdateIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)
    enabled: bool | None = None
    account_id: int | None = None
    clear_account: bool = False


_VALID_COMMENT_SCOPES = frozenset({"all", "top_only", "reply_only"})


def _validate_watch_filters(
    *,
    max_comment_age_minutes: int | None = None,
    comment_scope: str | None = None,
) -> None:
    if max_comment_age_minutes is not None and not 0 <= int(max_comment_age_minutes) <= 43200:
        raise HTTPException(400, "评论时效过滤须为 0~43200 分钟（30 天内），0 表示不限")
    if comment_scope is not None:
        scope = str(comment_scope or "").strip().lower()
        if scope not in _VALID_COMMENT_SCOPES:
            raise HTTPException(400, "评论层级筛选须为 all、top_only 或 reply_only")


_ACCOUNT_REQUIRED_WATCH_PLATFORMS = frozenset({
    "xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube",
})


def _ensure_watch_account_active(s, watch: CommentWatch, *, account_id: int | None = None, action: str) -> None:
    eff_aid = watch.account_id if account_id is None else account_id
    if eff_aid:
        acc = s.get(DouyinAccount, eff_aid)
        if not acc or acc.platform != watch.platform or acc.status != "active":
            raise HTTPException(
                400,
                f"绑定账号不存在或登录态已失效，无法{action}；请先重新登录或在「编辑」中更换有效账号",
            )
    elif watch.platform in _ACCOUNT_REQUIRED_WATCH_PLATFORMS:
        raise HTTPException(
            400,
            f"该平台评论监控必须绑定有效账号，无法{action}；请先在「编辑」中绑定已登录账号",
        )


def _watch_dict(
    w: CommentWatch,
    acc: DouyinAccount | None = None,
    channels_map: dict[int, NotificationChannel] | None = None,
) -> dict:
    if w.account_id:
        account_status = (
            str(acc.status or "active")
            if (acc is not None and acc.platform == w.platform)
            else "missing"
        )
        account_nickname = str(acc.nickname or "") if acc is not None else ""
    else:
        account_status = ""
        account_nickname = ""
    notify_channel_ids = parse_channel_ids_json(getattr(w, "notify_channel_ids_json", "[]"))
    notify_payload = parse_notify_payload_json("comment", getattr(w, "notify_payload_json", "{}"))
    raw_scope = str(getattr(w, "comment_scope", "all") or "all").strip().lower()
    scope = raw_scope if raw_scope in _VALID_COMMENT_SCOPES else "all"
    return {
        "id": w.id, "platform": w.platform,
        "kind": w.kind, "aweme_id": w.aweme_id, "sec_uid": w.sec_uid,
        "title": w.title, "avatar": w.avatar, "mode": w.mode,
        "alias": w.alias, "group_name": w.group_name,
        "tags": metadata_service._load_meta_tags(w.tags),
        "account_id": w.account_id,
        "account_status": account_status,
        "account_nickname": account_nickname,
        "interval_seconds": w.interval_seconds,
        "recent_works": w.recent_works, "recent_days": w.recent_days,
        "max_scrolls": w.max_scrolls,
        "baseline_only": bool(getattr(w, "baseline_only", False)),
        "max_comment_age_minutes": max(0, int(getattr(w, "max_comment_age_minutes", 0) or 0)),
        "comment_scope": scope,
        "exclude_author_self": bool(getattr(w, "exclude_author_self", False)),
        "include_keywords": metadata_service._load_download_keywords(getattr(w, "include_keywords", "[]")),
        "exclude_keywords": metadata_service._load_download_keywords(getattr(w, "exclude_keywords", "[]")),
        "notify_enabled": bool(getattr(w, "notify_enabled", True)),
        "notify_channel_ids": notify_channel_ids,
        "bound_channels": bound_channel_summaries(notify_channel_ids, channels_map or {}),
        "notify_payload": notify_payload,
        "enabled": w.enabled, "comment_count": w.comment_count,
        "last_scan_at": w.last_scan_at.isoformat() if w.last_scan_at else None,
        "next_auto_run_at": utc_iso(row_deadline(w, app_runtime.cfg, kind="comment_watch")),
        "last_error": w.last_error,
    }


@router.get("/api/comment-watches")
async def list_watches(platform: str | None = None):
    with get_session() as s:
        q = select(CommentWatch)
        if platform:
            q = q.where(CommentWatch.platform == platform)
        watches = s.exec(q).all()
        counts = dict(s.exec(select(CommentRecord.watch_id, func.count(CommentRecord.id))
                             .where(CommentRecord.watch_id.in_([w.id for w in watches]))
                             .group_by(CommentRecord.watch_id)).all()) if watches else {}
        acc_ids = list({int(w.account_id) for w in watches if w.account_id})
        acc_map = (
            {
                int(a.id): a
                for a in s.exec(select(DouyinAccount).where(DouyinAccount.id.in_(acc_ids))).all()
                if a.id is not None
            }
            if acc_ids else {}
        )
        all_ch_ids: set[int] = set()
        for w in watches:
            all_ch_ids.update(parse_channel_ids_json(getattr(w, "notify_channel_ids_json", "[]")))
        ch_map = load_channels_map(s, all_ch_ids)
        return [
            dict(
                _watch_dict(w, acc_map.get(int(w.account_id)) if w.account_id else None, ch_map),
                comment_count=counts.get(w.id, 0),
            )
            for w in watches
        ]


async def _prefetch_douyin_video_meta(aweme_id: str, account_id: int | None) -> tuple[str, str]:
    """新建抖音单条视频评论监控时，若已绑定有效账号且允许 API 读取，尽力即时解析标题与头像。"""
    if not aweme_id or not account_id or app_runtime.engine is None:
        return "", ""
    if app_runtime.cfg.engine.douyin_read_mode not in {"api", "hybrid"}:
        return "", ""
    try:
        from app.engine.comment_watches import format_douyin_video_watch_meta
        from app.platforms.douyin import DouyinClient, cookie_from_state as dy_cookie_from_state
        from app.platforms.douyin.web_session import context_key, validated_detail_context
        from app.risk import OperationKind, RiskCategory, classify_platform_error
        from app.services import account_profiles as account_profiles_service
        from app.services import login_sessions as login_sessions_service
        from app.settings import get_setting
        from app.transport_matrix import douyin_client_environment

        if await login_sessions_service.has_active_open_browser(account_id):
            return "", ""
        with get_session() as s:
            acc = s.get(DouyinAccount, account_id)
            if not acc or acc.platform != "douyin" or acc.status != "active":
                return "", ""
            if app_runtime.engine._proxy_bad(acc):
                return "", ""
            state = acc.storage_state or acc.creator_storage_state or ""
            cookie = dy_cookie_from_state(state) or acc.cookie or ""
            if not cookie:
                return "", ""
            proxy = acc.proxy or ""
            ua = account_profiles_service._direct_request_ua(acc)
            api_context = validated_detail_context(
                get_setting(context_key(account_id), ""), acc, state, ua
            )
            env = douyin_client_environment(acc)

        async def _read_detail():
            client = DouyinClient(
                cookie,
                ua,
                timeout=min(10, int(app_runtime.cfg.engine.request_timeout_seconds or 15)),
                proxy=proxy,
                storage_state=state,
                detail_context=api_context,
                **env,
            )
            async with client.session_scope():
                detail = await client.fetch_video_detail(aweme_id)
            if detail:
                return detail, ""
            err_code = str(client.last_error or "")
            cat, _ = classify_platform_error(err_code)
            if cat in {RiskCategory.RISK, RiskCategory.AUTH}:
                return {}, err_code
            return {}, "empty"

        detail, err = await account_profiles_service._run_account_read(
            account_id,
            OperationKind.READ_LIGHT,
            f"cw-meta:{account_id}:{aweme_id}",
            _read_detail,
            empty_result={},
            interactive_read=True,
        )
        if not err and isinstance(detail, dict) and detail:
            display_title, avatar_url, _ = format_douyin_video_watch_meta(detail)
            return display_title, avatar_url
    except Exception:
        return "", ""
    return "", ""


async def _create_comment_watch_one(body: WatchIn) -> dict:
    platform = body.platform if body.platform in ("douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube") else "douyin"
    aweme_id = sec_uid = xsec_token = ""
    title = ""
    avatar = ""
    target_input = metadata_service._clean_platform_target_input(body.url_or_id, platform)

    if not 1 <= body.interval_seconds <= 86400:
        raise HTTPException(400, "监控间隔须为 1~86400 秒")
    if not 0 <= body.recent_works <= 50:
        raise HTTPException(400, "近期作品数须为 0~50，0 表示跟随全局设置")
    if not 0 <= body.recent_days <= 365:
        raise HTTPException(400, "近期天数须为 0~365，0 表示跟随全局设置")
    if not 0 <= body.max_scrolls <= 50:
        raise HTTPException(400, "抓取深度须为 0~50，0 表示跟随全局设置")
    _validate_watch_filters(
        max_comment_age_minutes=body.max_comment_age_minutes,
        comment_scope=body.comment_scope,
    )
    eff_proxy = metadata_service._resolve_ephemeral_proxy(platform, body.account_id)
    if platform == "xhs":
        kind = body.kind
        if kind == "auto":
            note_ref = None
            if xhs_looks_like_note(target_input) or "://" in target_input:
                note_ref = await metadata_service._call_resolver(
                    xhs_resolve_note, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
            if note_ref:
                kind = "video"
                aweme_id, xsec_token = note_ref.note_id, note_ref.xsec_token
            else:
                kind = "user"
        if kind == "video":
            if not aweme_id:
                ref = await metadata_service._call_resolver(
                    xhs_resolve_note, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
                if not ref:
                    raise HTTPException(400, "无法解析小红书笔记,请粘贴完整分享文案、explore 笔记链接 / xhslink 短链 / 24 位 note_id")
                aweme_id, xsec_token = ref.note_id, ref.xsec_token
            title = "笔记 " + aweme_id
        else:
            ref = await metadata_service._call_resolver(
                xhs_resolve_user, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            )
            if not ref:
                raise HTTPException(400, "无法解析小红书创作者,请粘贴完整分享文案、主页链接 / xhslink 短链 / 24 位 user_id")
            sec_uid, xsec_token = ref.user_id, ref.xsec_token
        mode = "public"
    elif platform == "rednote":
        kind = body.kind
        if kind == "auto":
            note_ref = None
            if looks_like_rednote_note(target_input) or "://" in target_input:
                note_ref = await metadata_service._call_resolver(
                    resolve_rednote_note, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
            if note_ref:
                kind = "video"
                aweme_id, xsec_token = note_ref.note_id, note_ref.xsec_token
            else:
                kind = "user"
        if kind == "video":
            if not aweme_id:
                ref = await metadata_service._call_resolver(
                    resolve_rednote_note, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
                if not ref:
                    raise HTTPException(400, "无法解析海外小红书笔记，请粘贴 rednote.com / xiaohongshu.com 笔记链接、xhslink 短链或 24 位 note_id")
                aweme_id, xsec_token = ref.note_id, ref.xsec_token
            title = "笔记 " + aweme_id
        else:
            ref = await metadata_service._call_resolver(
                resolve_rednote_user, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            )
            if not ref:
                raise HTTPException(400, "无法解析海外小红书创作者，请粘贴 rednote.com / xiaohongshu.com 主页链接、xhslink 短链或 24 位 user_id")
            sec_uid, xsec_token = ref.user_id, ref.xsec_token
        mode = "public"
    elif platform == "kuaishou":
        kind = body.kind
        if kind == "auto":
            if ks_looks_like_photo(target_input) or "://" in target_input:
                aweme_id = await metadata_service._call_resolver(
                    resolve_ks_photo_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                ) or ""
            kind = "video" if aweme_id else "user"
        if kind == "video":
            if not aweme_id:
                aweme_id = await metadata_service._call_resolver(
                    resolve_ks_photo_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
            if not aweme_id:
                raise HTTPException(400, "无法解析快手作品 id,请粘贴完整分享文案、作品链接 / v.kuaishou.com 短链 / photo_id")
            title = "作品 " + aweme_id
        else:
            sec_uid = await metadata_service._call_resolver(
                resolve_ks_user_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            )
            if not sec_uid:
                raise HTTPException(400, "无法解析快手 user_id,请粘贴完整分享文案、主页链接 / 短链 / user_id")
        mode = "public"
    elif platform == "shipinhao":
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        parsed_ref = parse_channels_url(target_input)
        if kind == "auto":
            if parsed_ref is not None and parsed_ref.kind == "creator":
                kind = "user"
            elif parsed_ref is not None or channels_looks_like_photo(target_input):
                kind = "video"
            else:
                kind = "user"
        if kind == "video":
            if parsed_ref is not None and parsed_ref.object_nonce_id:
                xsec_token = parsed_ref.object_nonce_id
            aweme_id = await metadata_service._call_resolver(
                resolve_channels_photo_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            ) or ""
            if not aweme_id and parsed_ref is not None:
                aweme_id = (
                    parsed_ref.object_id
                    or parsed_ref.export_id
                    or (f"sph:{parsed_ref.share_id}" if parsed_ref.share_id else "")
                )
            if not aweme_id:
                raise HTTPException(
                    400,
                    "无法解析视频号作品，请粘贴 weixin.qq.com/sph/... 分享链、"
                    "channels.weixin.qq.com/web/pages/feed 链接或十进制 objectId",
                )
            title = "视频号作品 " + aweme_id
        else:
            channels_res = await collections_service._resolve_channels_creator_target(target_input)
            sec_uid = channels_res.username
            if channels_res.nickname and not title:
                title = channels_res.nickname
        mode = "public"
    elif platform == "tiktok":
        target_input, video_ref, profile_id = await metadata_service._resolve_tiktok_target(
            target_input, proxy=eff_proxy, account_id=body.account_id
        )
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        if kind == "auto":
            kind = "video" if video_ref else "user"
        if kind == "video":
            if not video_ref:
                raise HTTPException(400, "无法解析 TikTok 作品，请粘贴包含作者 @username 的完整作品链接或短链")
            aweme_id = video_ref.aweme_id
            sec_uid = video_ref.author_unique_id
            title = f"@{sec_uid} 视频 {aweme_id}"
        else:
            sec_uid = profile_id or (video_ref.author_unique_id if video_ref else "")
            if not sec_uid:
                raise HTTPException(400, "无法解析 TikTok @username，请粘贴完整主页/作品链接、短链或 @username")
        mode = "public"
    elif platform == "bilibili":
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        if kind == "auto":
            if looks_like_bili_work(target_input):
                aweme_id = await metadata_service._call_resolver(
                    resolve_bili_work, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                ) or ""
                kind = "video" if aweme_id else "user"
            else:
                sec_uid = await metadata_service._call_resolver(
                    resolve_bili_mid, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                ) or ""
                if sec_uid:
                    kind = "user"
                else:
                    aweme_id = await metadata_service._call_resolver(
                        resolve_bili_work, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                    ) or ""
                    kind = "video" if aweme_id else "user"
        if kind == "video":
            if not aweme_id:
                aweme_id = await metadata_service._call_resolver(
                    resolve_bili_work, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                ) or ""
            if not aweme_id:
                raise HTTPException(400, "无法解析哔哩哔哩稿件，请粘贴 BV/av 号、视频/动态链接或 b23.tv 短链")
            title = "B站稿件 " + aweme_id
        else:
            if not sec_uid:
                sec_uid = await metadata_service._call_resolver(
                    resolve_bili_mid, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                ) or ""
            if not sec_uid:
                raise HTTPException(400, "无法解析哔哩哔哩 UP 主 UID，请粘贴空间链接、b23.tv 短链或纯数字 UID")
            title = "UP主 " + sec_uid
        mode = "public"
    elif platform == "instagram":
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        work_ref = resolve_ig_work_ref(target_input) if looks_like_ig_work(target_input) else None
        if kind == "auto":
            kind = "video" if work_ref else "user"
        if kind == "video":
            if work_ref is None:
                work_ref = resolve_ig_work_ref(target_input)
            if work_ref is None or not work_ref.shortcode:
                raise HTTPException(400, "无法解析 Instagram 帖子/Reels，请粘贴包含 /p/<code>/ 或 /reel/<code>/ 的链接或数字 media_id")
            aweme_id = work_ref.shortcode
            title = f"IG {work_ref.kind} {aweme_id}"
        else:
            if looks_like_ig_work(target_input):
                raise HTTPException(400, "检测到 Instagram 帖子/Reels 链接；创作者评论监控请粘贴 @username 或主页链接")
            sec_uid = resolve_ig_user_target(target_input)
            if not sec_uid:
                raise HTTPException(400, "无法解析 Instagram 创作者 @username，请粘贴主页链接、@username 或数字 UID")
            title = f"@{sec_uid}" if not sec_uid.isdigit() else f"IG 用户 {sec_uid}"
        mode = "public"
    elif platform == "twitter":
        expanded_tw, tw_ref, tw_user = await metadata_service._call_resolver(
            resolve_twitter_target,
            target_input,
            user_agent=app_runtime.cfg.engine.user_agent,
            proxy=eff_proxy,
        )
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        if kind == "auto":
            kind = "video" if tw_ref else "user"
        if kind == "video":
            if tw_ref is None or not tw_ref.tweet_id:
                raise HTTPException(400, "无法解析 X (Twitter) 推文，请粘贴 x.com/<user>/status/<id> 链接、t.co 短链或推文数字 ID")
            aweme_id = tw_ref.tweet_id
            sec_uid = tw_ref.screen_name
            title = f"@{sec_uid} 推文 {aweme_id}" if sec_uid else f"推文 {aweme_id}"
        else:
            if looks_like_twitter_tweet(expanded_tw):
                raise HTTPException(400, "检测到 X (Twitter) 推文链接；创作者评论监控请粘贴 @username 或 x.com/<username> 主页链接")
            sec_uid = tw_user or resolve_twitter_user_target(expanded_tw)
            if not sec_uid:
                raise HTTPException(400, "无法解析 X (Twitter) 创作者 @username，请粘贴 x.com/<username> 主页链接、@username 或数字 UID")
            title = f"@{sec_uid}" if not sec_uid.isdigit() else f"X 用户 {sec_uid}"
        mode = "public"
    elif platform == "facebook":
        expanded_fb, fb_ref, fb_user = await metadata_service._call_resolver(
            resolve_facebook_target,
            target_input,
            user_agent=app_runtime.cfg.engine.user_agent,
            proxy=eff_proxy,
        )
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        if kind == "auto":
            kind = "video" if fb_ref else "user"
        if kind == "video":
            if fb_ref is None or not (fb_ref.post_id or fb_ref.canonical_url):
                raise HTTPException(400, "无法解析 Facebook 帖子，请粘贴帖子/Reel/Watch 链接、fb.watch 短链或帖子 ID")
            aweme_id = fb_ref.post_id or fb_ref.canonical_url
            sec_uid = fb_ref.canonical_url or fb_ref.owner or ""
            title = f"FB {fb_ref.kind} {fb_ref.post_id}" if fb_ref.post_id else f"FB 帖子"
        else:
            if looks_like_facebook_post(expanded_fb):
                raise HTTPException(400, "检测到 Facebook 帖子链接；创作者/主页评论监控请粘贴个人主页、公共主页或群组链接")
            sec_uid = fb_user or resolve_facebook_user_target(expanded_fb)
            if not sec_uid:
                raise HTTPException(400, "无法解析 Facebook 主页/公共主页/群组目标，请粘贴完整链接、用户名或数字 ID")
            title = f"FB {sec_uid}" if not sec_uid.startswith("http") else sec_uid
        mode = "public"
    elif platform == "youtube":
        yt_ref = resolve_youtube_video_ref(target_input, allow_bare_id=False)
        yt_chan, _yt_ch_url = resolve_youtube_channel_target(target_input)
        if yt_ref is None and not yt_chan:
            yt_ref = resolve_youtube_video_ref(target_input, allow_bare_id=True)
        kind = body.kind if body.kind in {"auto", "video", "user"} else "auto"
        if kind == "auto":
            kind = "video" if yt_ref else "user"
        if kind == "video":
            if yt_ref is None:
                yt_ref = resolve_youtube_video_ref(target_input, allow_bare_id=True)
            if yt_ref is None or not yt_ref.video_id:
                raise HTTPException(400, "无法解析 YouTube 视频，请粘贴 youtube.com/watch?v=...、youtu.be/...、/shorts/... 链接或 11 位视频 ID")
            aweme_id = yt_ref.video_id
            sec_uid = yt_ref.canonical_url
            title = f"YT {yt_ref.kind} {yt_ref.video_id}"
        else:
            if looks_like_youtube_video(target_input):
                raise HTTPException(400, "检测到 YouTube 视频链接；频道评论监控请粘贴频道主页链接（/@handle 或 /channel/UC...）")
            sec_uid = yt_chan
            if not sec_uid:
                raise HTTPException(400, "无法解析 YouTube 频道目标，请粘贴 youtube.com/@handle、/channel/UC... 链接或 @handle")
            title = f"YT {sec_uid}" if not sec_uid.startswith("http") else sec_uid
        mode = "public"
    else:
        kind = body.kind
        if kind == "auto":
            aweme_id = await metadata_service._call_resolver(
                resolve_aweme_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            ) or ""
            kind = "video" if aweme_id else "user"
        if kind == "video":
            if not aweme_id:
                aweme_id = await metadata_service._call_resolver(
                    resolve_aweme_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
                )
            if not aweme_id:
                raise HTTPException(400, "无法解析视频 id,请粘贴完整分享文案、作品链接 / 短链 / 数字 id")
            title = "视频 " + aweme_id
        else:
            sec_uid = await metadata_service._call_resolver(
                resolve_sec_uid, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
            )
            if not sec_uid:
                raise HTTPException(400, "无法解析 sec_uid,请粘贴完整分享文案、主页链接 / 短链 / sec_uid")
        mode = body.mode if body.mode in ("public", "creator") else "public"
        if mode == "creator":
            if kind != "user":
                raise HTTPException(400, "创作中心模式只能用于「账号」类型")
            with get_session() as s:
                acc = s.get(DouyinAccount, body.account_id) if body.account_id else None
                has_creator = bool(acc and acc.creator_storage_state)
            if not has_creator:
                raise HTTPException(400, "创作中心模式需要选择一个已“创作者登录”的账号")

    with get_session() as s:
        if body.account_id:
            watch_acc = s.get(DouyinAccount, body.account_id)
            if not watch_acc or watch_acc.platform != platform or watch_acc.status != "active":
                raise HTTPException(400, "所选账号不存在、登录态已失效或与评论监控平台不匹配")
            if (
                mode == "public"
                and str(watch_acc.account_role or "hybrid").strip().lower() == "publish"
            ):
                raise HTTPException(
                    400,
                    "该账号角色设为「发布主号 (publish)」，禁止绑定公开作品评论轮询采集；请使用「创作中心模式」或改选「仅采集号 (crawler)」/「混合号 (hybrid)」",
                )
        if platform in {"xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"}:
            pname = {
                "xhs": "小红书", "rednote": "海外小红书",
                "instagram": "Instagram", "twitter": "Twitter",
                "facebook": "Facebook", "youtube": "YouTube",
            }.get(platform, "TikTok")
            account = s.get(DouyinAccount, body.account_id) if body.account_id else None
            if not account or account.platform != platform or account.status != "active":
                raise HTTPException(400, f"{pname} 评论监控必须选择一个登录有效的 {pname} 账号")
            if not (account.storage_state or account.creator_storage_state or account.cookie):
                raise HTTPException(400, f"所选 {pname} 账号缺少登录会话，请重新登录")
        if kind == "video":
            dup = s.exec(select(CommentWatch).where(CommentWatch.platform == platform)
                         .where(CommentWatch.aweme_id == aweme_id)).first()
        else:
            dup = s.exec(select(CommentWatch).where(CommentWatch.platform == platform)
                         .where(CommentWatch.sec_uid == sec_uid)
                         .where(CommentWatch.mode == mode)).first()
        if dup:
            raise HTTPException(409, "已存在相同的评论监控")

    if platform == "douyin" and kind == "video" and body.account_id:
        prefetched_title, prefetched_avatar = await _prefetch_douyin_video_meta(
            aweme_id, body.account_id
        )
        if prefetched_title:
            title = prefetched_title
        if prefetched_avatar:
            avatar = prefetched_avatar

    with get_session() as s:
        if kind == "video":
            dup = s.exec(select(CommentWatch).where(CommentWatch.platform == platform)
                         .where(CommentWatch.aweme_id == aweme_id)).first()
        else:
            dup = s.exec(select(CommentWatch).where(CommentWatch.platform == platform)
                         .where(CommentWatch.sec_uid == sec_uid)
                         .where(CommentWatch.mode == mode)).first()
        if dup:
            raise HTTPException(409, "已存在相同的评论监控")
        w = CommentWatch(platform=platform, kind=kind, aweme_id=aweme_id, sec_uid=sec_uid,
                          xsec_token=xsec_token, mode=mode, account_id=body.account_id,
                          interval_seconds=body.interval_seconds, title=title, avatar=avatar,
                          recent_works=body.recent_works,
                          recent_days=body.recent_days,
                          max_scrolls=body.max_scrolls,
                          baseline_only=bool(body.baseline_only),
                          max_comment_age_minutes=max(0, int(body.max_comment_age_minutes or 0)),
                          comment_scope=str(body.comment_scope or "all").strip().lower(),
                          exclude_author_self=bool(body.exclude_author_self),
                          include_keywords=metadata_service._dump_download_keywords(
                              metadata_service._download_keywords(body.include_keywords)),
                          exclude_keywords=metadata_service._dump_download_keywords(
                              metadata_service._download_keywords(body.exclude_keywords)),
                          notify_enabled=bool(body.notify_enabled),
                          notify_channel_ids_json=dump_channel_ids(body.notify_channel_ids),
                          notify_payload_json=dump_notify_payload("comment", body.notify_payload, strict=True),
                          alias=metadata_service._meta_text(body.alias, 60),
                          group_name=metadata_service._meta_text(body.group_name, 40),
                          tags=metadata_service._dump_meta_tags(metadata_service._meta_tags(body.tags)))
        s.add(w); s.commit(); s.refresh(w)
        acc_row = s.get(DouyinAccount, w.account_id) if w.account_id else None
        ch_map = load_channels_map(s, parse_channel_ids_json(w.notify_channel_ids_json))
        return _watch_dict(w, acc_row, ch_map)


@router.post("/api/comment-watches")
async def add_watch(body: WatchIn):
    return await _create_comment_watch_one(body)


@router.post("/api/comment-watches/batch")
async def batch_add_watches(body: WatchBatchIn):
    raw_items = list(dict.fromkeys(str(x or "").strip() for x in body.url_or_ids if str(x or "").strip()))
    if not raw_items:
        raise HTTPException(400, "请至少输入一条作品或创作者主页链接 / ID")
    if len(raw_items) > 100:
        raise HTTPException(400, "单次批量导入最多支持 100 条目标")
    if not 1 <= body.interval_seconds <= 86400:
        raise HTTPException(400, "监控间隔须为 1~86400 秒")
    if not 0 <= body.recent_works <= 50:
        raise HTTPException(400, "近期作品数须为 0~50，0 表示跟随全局设置")
    if not 0 <= body.recent_days <= 365:
        raise HTTPException(400, "近期天数须为 0~365，0 表示跟随全局设置")
    if not 0 <= body.max_scrolls <= 50:
        raise HTTPException(400, "抓取深度须为 0~50，0 表示跟随全局设置")
    _validate_watch_filters(
        max_comment_age_minutes=body.max_comment_age_minutes,
        comment_scope=body.comment_scope,
    )
    dump_notify_payload("comment", body.notify_payload, strict=True)
    platform = body.platform if body.platform in ("douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube") else "douyin"
    with get_session() as s:
        if body.account_id:
            acc = s.get(DouyinAccount, body.account_id)
            if not acc or acc.platform != platform or acc.status != "active":
                raise HTTPException(400, "所选账号不存在、登录态已失效或与评论监控平台不匹配")
            if body.mode == "creator" and platform == "douyin" and not acc.creator_storage_state:
                raise HTTPException(400, "创作中心模式需要选择一个已“创作者登录”的账号")
            if (
                (body.mode != "creator" or platform != "douyin")
                and str(acc.account_role or "hybrid").strip().lower() == "publish"
            ):
                raise HTTPException(
                    400,
                    "该账号角色设为「发布主号 (publish)」，禁止绑定公开作品评论轮询采集；请使用「创作中心模式」或改选「仅采集号 (crawler)」/「混合号 (hybrid)」",
                )
        elif platform in _ACCOUNT_REQUIRED_WATCH_PLATFORMS:
            raise HTTPException(400, "当前平台评论监控必须选择一个登录有效的账号")

    created_items: list[dict] = []
    errors: list[dict[str, str]] = []
    skipped_duplicate = 0
    failed = 0
    for raw in raw_items:
        item_body = WatchIn(
            url_or_id=raw,
            platform=platform,
            kind=body.kind,
            mode=body.mode,
            account_id=body.account_id,
            interval_seconds=body.interval_seconds,
            recent_works=body.recent_works,
            recent_days=body.recent_days,
            max_scrolls=body.max_scrolls,
            baseline_only=body.baseline_only,
            max_comment_age_minutes=body.max_comment_age_minutes,
            comment_scope=body.comment_scope,
            exclude_author_self=body.exclude_author_self,
            include_keywords=body.include_keywords,
            exclude_keywords=body.exclude_keywords,
            notify_enabled=body.notify_enabled,
            notify_channel_ids=body.notify_channel_ids,
            notify_payload=body.notify_payload,
            alias="",
            group_name=body.group_name,
            tags=body.tags,
        )
        try:
            created_items.append(await _create_comment_watch_one(item_body))
        except HTTPException as exc:
            if exc.status_code == 409:
                skipped_duplicate += 1
            else:
                failed += 1
                errors.append({"input": raw[:120], "error": str(exc.detail)})
        except Exception as exc:
            failed += 1
            errors.append({"input": raw[:120], "error": str(exc)[:160]})
    return {
        "ok": True,
        "total": len(raw_items),
        "created": len(created_items),
        "skipped_duplicate": skipped_duplicate,
        "failed": failed,
        "items": created_items,
        "errors": errors[:30],
    }


@router.post("/api/comment-watches/batch-update")
async def batch_update_watches(body: WatchBatchUpdateIn):
    watch_ids = list(dict.fromkeys(int(i) for i in body.ids if int(i) > 0))
    if not watch_ids:
        raise HTTPException(400, "请先选择要修改的评论监控")
    if len(watch_ids) > 500:
        raise HTTPException(400, "单次最多批量修改 500 条监控")
    if body.enabled is None and body.account_id is None and not body.clear_account:
        raise HTTPException(400, "未指定要批量修改的配置项")
    if body.account_id is not None and body.clear_account:
        raise HTTPException(400, "不能同时指定新账号与解绑账号")

    updated = 0
    skipped = 0
    errors: list[dict[str, Any]] = []
    with get_session() as s:
        target_acc = s.get(DouyinAccount, body.account_id) if body.account_id is not None else None
        if body.account_id is not None and (not target_acc or target_acc.status != "active"):
            raise HTTPException(400, "目标账号不存在或登录态已失效，请重新登录后再批量换号")
        for wid in watch_ids:
            w = s.get(CommentWatch, wid)
            if not w:
                skipped += 1
                continue
            label = w.alias or w.title or w.aweme_id or (w.sec_uid[:12] if w.sec_uid else f"#{wid}")
            eff_aid = w.account_id
            if body.clear_account:
                if w.mode == "creator":
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "创作中心模式必须绑定创作者账号"})
                    continue
                if w.platform in _ACCOUNT_REQUIRED_WATCH_PLATFORMS:
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "该平台评论监控必须绑定有效账号"})
                    continue
                eff_aid = None
            elif body.account_id is not None:
                if target_acc is None or target_acc.platform != w.platform:
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "账号与监控所属平台不匹配"})
                    continue
                if w.platform in _ACCOUNT_REQUIRED_WATCH_PLATFORMS and not (
                    target_acc.storage_state or target_acc.creator_storage_state or target_acc.cookie
                ):
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "所选账号缺少登录会话，请重新登录"})
                    continue
                if w.mode == "public" and str(target_acc.account_role or "hybrid").strip().lower() == "publish":
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "发布主号不可用于公开评论轮询，请选采集号或混合号"})
                    continue
                if w.mode == "creator" and not target_acc.creator_storage_state:
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": "创作中心模式需要已完成创作者登录的抖音账号"})
                    continue
                eff_aid = body.account_id

            if body.enabled is True:
                try:
                    _ensure_watch_account_active(s, w, account_id=eff_aid, action="启用评论监控")
                except HTTPException as exc:
                    skipped += 1
                    errors.append({"id": wid, "name": label, "error": str(exc.detail)})
                    continue

            if body.clear_account or body.account_id is not None:
                w.account_id = eff_aid
            if body.enabled is not None:
                w.enabled = bool(body.enabled)
            s.add(w)
            updated += 1
        s.commit()
    return {"ok": True, "updated": updated, "skipped": skipped, "errors": errors[:20]}


@router.put("/api/comment-watches/{wid}")
async def update_watch(wid: int, body: WatchUpdate):
    with get_session() as s:
        w = s.get(CommentWatch, wid)
        if not w:
            raise HTTPException(404)
        if body.interval_seconds is not None and not 1 <= body.interval_seconds <= 86400:
            raise HTTPException(400, "监控间隔须为 1~86400 秒")
        if body.enabled is not None:
            w.enabled = body.enabled
        if body.interval_seconds is not None:
            w.interval_seconds = body.interval_seconds
        if body.recent_works is not None:
            if not 0 <= body.recent_works <= 50:
                raise HTTPException(400, "近期作品数须为 0~50")
            w.recent_works = body.recent_works
        if body.recent_days is not None:
            if not 0 <= body.recent_days <= 365:
                raise HTTPException(400, "近期天数须为 0~365")
            w.recent_days = body.recent_days
        if body.max_scrolls is not None:
            if not 0 <= body.max_scrolls <= 50:
                raise HTTPException(400, "抓取深度须为 0~50")
            w.max_scrolls = body.max_scrolls
        _validate_watch_filters(
            max_comment_age_minutes=body.max_comment_age_minutes,
            comment_scope=body.comment_scope,
        )
        if body.baseline_only is not None:
            w.baseline_only = bool(body.baseline_only)
        if body.max_comment_age_minutes is not None:
            w.max_comment_age_minutes = max(0, int(body.max_comment_age_minutes))
        if body.comment_scope is not None:
            w.comment_scope = str(body.comment_scope or "all").strip().lower()
        if body.exclude_author_self is not None:
            w.exclude_author_self = bool(body.exclude_author_self)
        if body.include_keywords is not None:
            w.include_keywords = metadata_service._dump_download_keywords(
                metadata_service._download_keywords(body.include_keywords))
        if body.exclude_keywords is not None:
            w.exclude_keywords = metadata_service._dump_download_keywords(
                metadata_service._download_keywords(body.exclude_keywords))
        if body.notify_enabled is not None:
            w.notify_enabled = bool(body.notify_enabled)
        if body.notify_channel_ids is not None:
            w.notify_channel_ids_json = dump_channel_ids(body.notify_channel_ids)
        if body.notify_payload is not None:
            w.notify_payload_json = dump_notify_payload("comment", body.notify_payload, strict=True)
        if body.mode is not None and body.mode not in ("public", "creator"):
            raise HTTPException(400, "评论来源须为 public 或 creator")
        new_mode = body.mode if body.mode is not None else w.mode
        new_account_id = body.account_id if body.account_id is not None else w.account_id
        if body.account_id is not None:
            acc = s.get(DouyinAccount, body.account_id)
            if not acc or acc.platform != w.platform or acc.status != "active":
                raise HTTPException(400, "账号不存在、登录态失效或与评论监控平台不匹配")
            if (w.platform in {"xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"}
                    and not (acc.storage_state or acc.creator_storage_state or acc.cookie)):
                pname_w = {
                    "xhs": "小红书", "rednote": "海外小红书",
                    "instagram": "Instagram", "twitter": "Twitter",
                    "facebook": "Facebook", "youtube": "YouTube",
                }.get(w.platform, "TikTok")
                raise HTTPException(400, f"所选 {pname_w} 账号缺少登录会话，请重新登录")
            if (
                new_mode == "public"
                and str(acc.account_role or "hybrid").strip().lower() == "publish"
            ):
                raise HTTPException(
                    400,
                    "该账号角色设为「发布主号 (publish)」，禁止绑定公开作品评论轮询采集；请使用「创作中心模式」或改选「仅采集号 (crawler)」/「混合号 (hybrid)」",
                )
            w.account_id = body.account_id
        if new_mode == "creator":
            if w.platform != "douyin" or w.kind != "user":
                raise HTTPException(400, "创作中心模式仅支持抖音账号类型评论监控")
            acc = s.get(DouyinAccount, new_account_id) if new_account_id else None
            if not acc or not acc.creator_storage_state:
                raise HTTPException(400, "创作中心模式需要绑定已完成创作者登录的抖音账号")
        if body.enabled is True:
            _ensure_watch_account_active(s, w, account_id=new_account_id, action="启用评论监控")
        if body.mode is not None:
            w.mode = new_mode
        if body.alias is not None:
            w.alias = metadata_service._meta_text(body.alias, 60)
        if body.group_name is not None:
            w.group_name = metadata_service._meta_text(body.group_name, 40)
        if body.tags is not None:
            w.tags = metadata_service._dump_meta_tags(metadata_service._meta_tags(body.tags))
        s.add(w); s.commit(); s.refresh(w)
        acc_row = s.get(DouyinAccount, w.account_id) if w.account_id else None
        ch_map = load_channels_map(s, parse_channel_ids_json(w.notify_channel_ids_json))
        return _watch_dict(w, acc_row, ch_map)


class WatchBatchDeleteIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)
    with_comments: bool = False


@router.delete("/api/comment-watches/{wid}")
async def del_watch(wid: int, with_comments: bool = False):
    with get_session() as s:
        w = s.get(CommentWatch, wid)
        if not w:
            progress_hub.remove(f"comment_watch_scan:{wid}")
            return {"ok": True}
        if with_comments:
            for c in s.exec(select(CommentRecord).where(CommentRecord.watch_id == wid)).all():
                s.delete(c)
        for cur in s.exec(select(CommentWatchWorkCursor).where(CommentWatchWorkCursor.watch_id == wid)).all():
            s.delete(cur)
        s.delete(w); s.commit()
    progress_hub.remove(f"comment_watch_scan:{wid}")
    return {"ok": True}


@router.post("/api/comment-watches/batch-delete")
async def batch_del_watches(body: WatchBatchDeleteIn):
    watch_ids = list(dict.fromkeys(int(i) for i in body.ids if int(i) > 0))
    deleted = 0
    if watch_ids:
        with get_session() as s:
            for wid in watch_ids:
                w = s.get(CommentWatch, wid)
                if not w:
                    progress_hub.remove(f"comment_watch_scan:{wid}")
                    continue
                if body.with_comments:
                    for c in s.exec(select(CommentRecord).where(CommentRecord.watch_id == wid)).all():
                        s.delete(c)
                for cur in s.exec(select(CommentWatchWorkCursor).where(CommentWatchWorkCursor.watch_id == wid)).all():
                    s.delete(cur)
                s.delete(w)
                deleted += 1
            s.commit()
        for wid in watch_ids:
            progress_hub.remove(f"comment_watch_scan:{wid}")
    return {"ok": True, "deleted": deleted}


@router.post("/api/comment-watches/{wid}/scan-now")
async def scan_watch_now(wid: int, async_mode: bool = False):
    if not app_runtime.engine:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        w = s.get(CommentWatch, wid)
        if not w:
            raise HTTPException(404, "评论监控不存在")
        _ensure_watch_account_active(s, w, action="立即抓取")
        label = (
            w.alias
            or w.title
            or w.aweme_id
            or (w.sec_uid[:12] if w.sec_uid else "")
            or f"评论监控 #{wid}"
        )
        platform = str(w.platform or "")
        account_id = w.account_id
        acc = s.get(DouyinAccount, account_id) if account_id else None
        is_adspower = str(getattr(acc, "browser_backend", "") or "").strip().lower() == "adspower"

    if not async_mode:
        result = await app_runtime.engine.scan_comment_watch(wid, interactive_read=True)
        if isinstance(result, dict):
            if result.get("skipped") and not result.get("new_comments"):
                raise HTTPException(400, str(result.get("reason") or result.get("error") or "本轮抓取已跳过"))
            if not result.get("ok") and not result.get("new_comments"):
                raise HTTPException(400, str(result.get("error") or "评论抓取失败"))
        return result

    task_key = f"comment_watch_scan:{wid}"
    if f"cw:{wid}" in getattr(app_runtime.engine, "_inflight", set()):
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }

    init_phase_label = (
        "正在拉起/复用 AdsPower 指纹浏览器拉取评论区…"
        if is_adspower
        else "正在后台拉取评论区…"
    )
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="comment_watch_scan",
        title=f"抓取评论 · {label}"[:120],
        platform=platform,
        account_id=account_id,
        source_tab="comments",
        status="running",
        phase="scanning",
        phase_label=init_phase_label,
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"watch_id": wid, "is_adspower": is_adspower},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.scan_comment_watch(wid, interactive_read=True)
            if not isinstance(res, dict):
                res = {"ok": True, "new_comments": 0}
            err = str(res.get("error") or "")
            added = int(res.get("new_comments") or 0)
            hint = str(res.get("hint") or "").strip()
            if res.get("skipped") and not added:
                skip_note = res.get("skipped") if isinstance(res.get("skipped"), str) else ""
                phase_label = str(res.get("reason") or err or skip_note or "本轮抓取已跳过")
                st = "skipped"
                if skip_note != "正在抓取中":
                    _log.warning(
                        "手动评论抓取被跳过 watch=%s (%s, account=%s, signal=%s): %s",
                        wid,
                        platform,
                        account_id or "-",
                        str(res.get("signal") or "-"),
                        phase_label,
                    )
            elif (not res.get("ok") or err) and not added:
                phase_label = "评论抓取未成功"
                st = "failed"
                _log.warning(
                    "手动评论抓取失败 watch=%s (%s, account=%s): %s",
                    wid,
                    platform,
                    account_id or "-",
                    err or phase_label,
                )
            else:
                suffix = f"（{hint}）" if (not added and hint) else ""
                phase_label = f"完成 · 新增 {added} 条评论{suffix}"
                st = "completed"
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="comment_watch_scan",
                title=f"抓取评论 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="comments",
                status=st,
                phase=st,
                phase_label=phase_label,
                error=err[:400],
                determinate=(st == "completed"),
                percent=100.0 if st == "completed" else None,
                cancelable=False,
                extra={"watch_id": wid, "is_adspower": is_adspower, "result": res},
            )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="comment_watch_scan",
                title=f"抓取评论 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="comments",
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
                category="comment_watch_scan",
                title=f"抓取评论 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="comments",
                status="failed",
                phase="failed",
                phase_label="评论抓取失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"watch_id": wid, "is_adspower": is_adspower},
            )

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {
        "ok": True,
        "queued": True,
        "async": True,
        "is_adspower": is_adspower,
        "task_key": task_key,
    }


@router.get("/api/comments")
async def list_comments(limit: int = 100, watch_id: int | None = None,
                        aweme_id: str | None = None, platform: str | None = None,
                        group_name: str = "", tag: str = "", q: str = "",
                        ip_label: str = "",
                        reply_type: str = "", min_like_count: int = 0,
                        sort: str = "latest", page: int = 1,
                        page_size: int = 10, paginate: bool = False,
                        captured_from: datetime | None = None,
                        captured_before: datetime | None = None):
    """Return captured comments with optional SQL filters and pagination."""
    limit = max(1, min(limit, 1000))
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    start, end = contents_service._content_capture_bounds(captured_from, captured_before)
    with get_session() as s:
        selected_source = watch_records_service._selected_watch_source(s, CommentWatch, watch_id, platform)
        stmt = watch_records_service._watch_record_filter(select(CommentRecord), CommentRecord, watch_id)
        stmt = metadata_service._report_window(stmt, CommentRecord, start, end)
        if platform is not None:
            stmt = stmt.where(CommentRecord.platform == platform)
        if aweme_id is not None:
            stmt = stmt.where(CommentRecord.aweme_id == aweme_id)
        text_query = q.strip()
        region_query = ip_label.strip()[:64]
        if text_query:
            stmt = stmt.where(or_(CommentRecord.text.contains(text_query),
                                  CommentRecord.user_nickname.contains(text_query),
                                  CommentRecord.user_sec_uid.contains(text_query),
                                  CommentRecord.ip_label.contains(text_query),
                                  CommentRecord.aweme_id.contains(text_query)))
        if region_query:
            stmt = stmt.where(CommentRecord.ip_label.contains(region_query))
        if reply_type == "top":
            stmt = stmt.where(CommentRecord.reply_to == "")
        elif reply_type == "reply":
            stmt = stmt.where(CommentRecord.reply_to != "")
        if min_like_count > 0:
            stmt = stmt.where(CommentRecord.like_count >= min_like_count)
        group_name, tag = metadata_service._meta_text(group_name, 40), metadata_service._meta_text(tag, 24)
        if group_name or tag:
            watch_query = select(CommentWatch)
            if platform:
                watch_query = watch_query.where(CommentWatch.platform == platform)
            watches = s.exec(watch_query).all()
            eligible_ids = [w.id for w in watches if w.id is not None
                            and metadata_service._meta_matches(w, group_name, tag)]
            if not eligible_ids:
                if not paginate:
                    return []
                return {"items": [], "total": 0, "page": page,
                        "page_size": page_size, "pages": 1,
                        "has_prev": page > 1, "has_next": False, "watch_source": selected_source}
            stmt = stmt.where(CommentRecord.watch_id.in_(eligible_ids))
        ordering = watch_records_service._watch_record_ordering(CommentRecord, sort)
        if not paginate:
            rows = s.exec(stmt.order_by(*ordering).limit(limit)).all()
            return watch_records_service._watch_records(s, rows, CommentWatch)

        total = int(s.exec(select(func.count()).select_from(stmt.subquery())).one())
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = s.exec(stmt.order_by(*ordering)
                      .offset((page - 1) * page_size)
                      .limit(page_size)).all()
        return {
            "items": watch_records_service._watch_records(s, rows, CommentWatch), "watch_source": selected_source,
            "total": total, "page": page, "page_size": page_size,
            "pages": pages, "has_prev": page > 1, "has_next": page < pages,
        }


def _refresh_watch_comment_counts(session, watch_ids: set[int]) -> None:
    for wid in watch_ids:
        if not wid:
            continue
        w = session.get(CommentWatch, wid)
        if not w:
            continue
        w.comment_count = int(
            session.exec(
                select(func.count(CommentRecord.id)).where(CommentRecord.watch_id == wid)
            ).one()
            or 0
        )
        session.add(w)


@router.delete("/api/comments/{cmid}")
async def del_comment(cmid: int):
    with get_session() as s:
        c = s.get(CommentRecord, cmid)
        if c:
            preserve_comment_cursors(s, [c])
            wid = int(c.watch_id or 0)
            s.delete(c)
            s.flush()
            if wid:
                _refresh_watch_comment_counts(s, {wid})
            s.commit()
    return {"ok": True}


@router.post("/api/comments/batch-delete")
async def batch_del_comments(body: contents_service.IdsIn):
    deleted = 0
    with get_session() as s:
        rows: list[CommentRecord] = []
        for cid in body.ids:
            c = s.get(CommentRecord, cid)
            if c:
                rows.append(c)
        if rows:
            preserve_comment_cursors(s, rows)
            affected_watches = {int(c.watch_id or 0) for c in rows if c.watch_id}
            for c in rows:
                s.delete(c)
                deleted += 1
            s.flush()
            _refresh_watch_comment_counts(s, affected_watches)
            s.commit()
    return {"ok": True, "deleted": deleted}


@router.delete("/api/comments")
async def clear_comments(watch_id: int | None = None, platform: str | None = None):
    with get_session() as s:
        q = select(CommentRecord)
        if watch_id is not None:
            q = q.where(CommentRecord.watch_id == watch_id)
        if platform:
            q = q.where(CommentRecord.platform == platform)
        rows = s.exec(q).all()
        if rows:
            preserve_comment_cursors(s, rows)
            affected_watches = {int(c.watch_id or 0) for c in rows if c.watch_id}
            for c in rows:
                s.delete(c)
            s.flush()
            _refresh_watch_comment_counts(s, affected_watches)
            s.commit()
        return {"ok": True, "deleted": len(rows)}
