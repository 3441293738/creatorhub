"""主页作品监控目标增删改查、启停切换与立即扫描接口。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, or_
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.engine.cadence import row_deadline
from app.models import ContentRecord, DouyinAccount, MonitorTarget
from app.progress_hub import progress_hub
from app.platforms.bilibili import resolve_bili_mid
from app.platforms.douyin import resolve_sec_uid
from app.platforms.facebook import looks_like_facebook_post, resolve_facebook_short_url, resolve_facebook_user_target
from app.platforms.instagram import looks_like_ig_work, resolve_ig_user_target
from app.platforms.kuaishou import resolve_ks_user_id
from app.platforms.rednote import resolve_rednote_user
from app.platforms.youtube import looks_like_youtube_video, resolve_youtube_channel_target
from app.platforms.tiktok import tiktok_display_text
from app.platforms.twitter import looks_like_twitter_tweet, resolve_twitter_short_url, resolve_twitter_user_target
from app.platforms.xhs import resolve_user as xhs_resolve_user
from app.scheduling import utc_iso
from app.services import collections as collections_service
from app.services import contents as contents_service
from app.services import metadata as metadata_service
from app.submissions import replay_if_exists, submit_once

router = APIRouter()


class TargetIn(BaseModel):
    url_or_secuid: str                       # 创作者主页链接 / 分享文案 / ID
    platform: str = "douyin"                # 平台标识
    target_kind: str = "creator"            # 仅支持 creator（创作者主页）
    account_id: int | None = None
    interval_seconds: int = 300
    initial_backfill_count: int | None = None
    download_dir: str = ""
    video_quality: str = ""
    download_enabled: bool = True
    media_filter: str = "all"
    download_keywords: list[str] | str = PydanticField(default_factory=list)
    max_scrolls: int = 0
    max_items_per_scan: int = 0
    record_media_filter: str = "all"
    min_like_count: int = 0
    min_comment_count: int = 0
    recent_days: int = 0
    include_keywords: list[str] = PydanticField(default_factory=list)
    exclude_keywords: list[str] = PydanticField(default_factory=list)
    alias: str = ""
    group_name: str = ""
    tags: list[str] = PydanticField(default_factory=list)


class TargetUpdate(BaseModel):
    download_dir: str | None = None
    interval_seconds: int | None = None
    initial_backfill_count: int | None = None
    video_quality: str | None = None
    download_enabled: bool | None = None
    media_filter: str | None = None
    download_keywords: list[str] | str | None = None
    max_scrolls: int | None = None
    max_items_per_scan: int | None = None
    record_media_filter: str | None = None
    min_like_count: int | None = None
    min_comment_count: int | None = None
    recent_days: int | None = None
    include_keywords: list[str] | None = None
    exclude_keywords: list[str] | None = None
    account_id: int | None = None
    alias: str | None = None
    group_name: str | None = None
    tags: list[str] | None = None


def _validate_monitor_strategy(*, max_scrolls: int | None,
                               max_items_per_scan: int | None,
                               record_media_filter: str | None,
                               min_like_count: int | None,
                               min_comment_count: int | None,
                               recent_days: int | None) -> None:
    if max_scrolls is not None and not 0 <= max_scrolls <= 100:
        raise HTTPException(400, "抓取深度须为 0~100；0 表示使用平台默认值")
    if max_items_per_scan is not None and not 0 <= max_items_per_scan <= 1000:
        raise HTTPException(400, "每轮作品上限须为 0~1000；0 表示使用平台默认值")
    if record_media_filter is not None and record_media_filter not in (
            "all", "video", "images"):
        raise HTTPException(400, "作品类型筛选须为 all、video 或 images")
    if min_like_count is not None and not 0 <= min_like_count <= 1_000_000_000:
        raise HTTPException(400, "最低点赞数须为 0~1000000000")
    if min_comment_count is not None and not 0 <= min_comment_count <= 1_000_000_000:
        raise HTTPException(400, "最低评论数须为 0~1000000000")
    if recent_days is not None and not 0 <= recent_days <= 3650:
        raise HTTPException(400, "发布时间范围须为 0~3650 天；0 表示不限")


def _ensure_creator_monitor_available(session, *, platform: str, sec_uid: str,
                                     account_id: int | None,
                                     exclude_id: int | None = None) -> None:
    """主页监控按执行账号去重；暂停的任务仍占用该账号的目标。"""
    query = select(MonitorTarget).where(
        MonitorTarget.platform == platform, MonitorTarget.sec_uid == sec_uid)
    if account_id:
        query = query.where(MonitorTarget.account_id == account_id)
    else:
        # 兼容历史数据中的 0：与 None 都表示匿名执行。
        query = query.where(or_(MonitorTarget.account_id.is_(None),
                                MonitorTarget.account_id == 0))
    if exclude_id is not None:
        query = query.where(MonitorTarget.id != exclude_id)
    if session.exec(query).first():
        detail = "该账号已存在此主页的监控" if account_id else "该主页的匿名监控已存在"
        raise HTTPException(409, detail)


@router.post("/api/monitors")
async def add_monitor(body: TargetIn, request: Request = None):
    with get_session() as session:
        replay = replay_if_exists(session, request=request, scope="monitor", body=body)
        if replay is not None:
            return replay
    platform = body.platform if body.platform in ("douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube") else "douyin"
    if str(body.target_kind or "creator").strip().lower() != "creator":
        raise HTTPException(400, "主页作品监控仅支持监控创作者主页；按关键词搜索请使用「关键词采集」")
    sec_uid = xsec_token = ""
    nickname = avatar = ""
    target_input = metadata_service._clean_platform_target_input(body.url_or_secuid, platform)

    eff_proxy = metadata_service._resolve_ephemeral_proxy(platform, body.account_id)
    if platform == "xhs":
        ref = await metadata_service._call_resolver(
            xhs_resolve_user, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
        )
        if not ref:
            raise HTTPException(400, "无法解析小红书 user_id,请粘贴完整分享文案、创作者主页链接 / xhslink 短链 / 24 位 user_id")
        sec_uid, xsec_token = ref.user_id, ref.xsec_token
    elif platform == "rednote":
        ref = await metadata_service._call_resolver(
            resolve_rednote_user, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
        )
        if not ref:
            raise HTTPException(400, "无法解析海外小红书 user_id,请粘贴 www.rednote.com/zh/user/profile/... 主页链接或 24 位 user_id")
        sec_uid, xsec_token = ref.user_id, ref.xsec_token
    elif platform == "kuaishou":
        sec_uid = await metadata_service._call_resolver(
            resolve_ks_user_id, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
        )
        if not sec_uid:
            raise HTTPException(400, "无法解析快手 user_id,请粘贴完整分享文案、创作者主页链接 / v.kuaishou.com 短链 / user_id")
    elif platform == "shipinhao":
        channels_res = await collections_service._resolve_channels_creator_target(target_input)
        sec_uid = channels_res.username
        nickname = channels_res.nickname
        avatar = channels_res.avatar
    elif platform == "tiktok":
        target_input, video_ref, profile_id = await metadata_service._resolve_tiktok_target(
            target_input, proxy=eff_proxy, account_id=body.account_id
        )
        sec_uid = profile_id or (video_ref.author_unique_id if video_ref else "")
        if not sec_uid:
            raise HTTPException(400, "无法解析 TikTok @username，请粘贴完整主页/作品链接、短链或 @username")
    elif platform == "bilibili":
        sec_uid = await metadata_service._call_resolver(
            resolve_bili_mid, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
        )
        if not sec_uid:
            raise HTTPException(400, "无法解析哔哩哔哩 UP 主 UID，请粘贴空间链接 space.bilibili.com/<mid>、b23.tv 短链或纯数字 UID")
    elif platform == "instagram":
        if looks_like_ig_work(target_input):
            raise HTTPException(400, "检测到 Instagram 单帖/Reels 链接；主页作品监控请填写创作者 @username 或主页链接（单条作品请用「链接下载」）")
        sec_uid = resolve_ig_user_target(target_input)
        if not sec_uid:
            raise HTTPException(400, "无法解析 Instagram 创作者，请粘贴 instagram.com/<username> 主页链接、@username 或数字 UID")
        if not sec_uid.isdigit():
            nickname = f"@{sec_uid}"
    elif platform == "twitter":
        expanded_tw = await metadata_service._call_resolver(
            resolve_twitter_short_url,
            target_input,
            user_agent=app_runtime.cfg.engine.user_agent,
            proxy=eff_proxy,
        )
        if looks_like_twitter_tweet(expanded_tw):
            raise HTTPException(400, "检测到 X (Twitter) 单条推文链接；主页作品监控请填写创作者 @username 或 x.com/<username> 主页链接（单条作品请用「链接下载」）")
        sec_uid = resolve_twitter_user_target(expanded_tw)
        if not sec_uid:
            raise HTTPException(400, "无法解析 X (Twitter) 创作者，请粘贴 x.com/<username> 主页链接、@username 或数字 UID")
        if not sec_uid.isdigit():
            nickname = f"@{sec_uid}"
    elif platform == "facebook":
        expanded_fb = await metadata_service._call_resolver(
            resolve_facebook_short_url,
            target_input,
            user_agent=app_runtime.cfg.engine.user_agent,
            proxy=eff_proxy,
        )
        if looks_like_facebook_post(expanded_fb):
            raise HTTPException(400, "检测到 Facebook 单条帖子链接；主页作品监控请填写个人主页、公共主页或群组链接（单条作品请用「链接下载」）")
        sec_uid = resolve_facebook_user_target(expanded_fb)
        if not sec_uid:
            raise HTTPException(400, "无法解析 Facebook 目标，请粘贴个人主页/公共主页/群组链接、用户名或数字 ID")
        if not sec_uid.isdigit() and not sec_uid.startswith("http"):
            nickname = sec_uid
    elif platform == "youtube":
        if looks_like_youtube_video(target_input):
            raise HTTPException(400, "检测到 YouTube 单条视频链接；主页作品监控请填写频道主页链接（/@handle 或 /channel/UC...）（单条视频请用「链接下载」）")
        sec_uid, _yt_ch_url = resolve_youtube_channel_target(target_input)
        if not sec_uid:
            raise HTTPException(400, "无法解析 YouTube 频道目标，请粘贴 youtube.com/@handle、/channel/UC... 链接或 @handle")
        if not sec_uid.startswith("http"):
            nickname = sec_uid
    elif platform == "douyin":
        sec_uid = await metadata_service._call_resolver(
            resolve_sec_uid, target_input, app_runtime.cfg.engine.user_agent, proxy=eff_proxy
        )
        if not sec_uid:
            raise HTTPException(400, "无法解析 sec_uid,请粘贴完整分享文案、主页链接 / v.douyin.com 短链 / sec_uid")

    dl = body.download_dir.strip()
    if not 1 <= body.interval_seconds <= 86400:
        raise HTTPException(400, "监控间隔须为 1~86400 秒")
    if body.media_filter not in ("all", "video", "images"):
        raise HTTPException(400, "媒体筛选须为 all、video 或 images")
    _validate_monitor_strategy(
        max_scrolls=body.max_scrolls,
        max_items_per_scan=body.max_items_per_scan,
        record_media_filter=body.record_media_filter,
        min_like_count=body.min_like_count,
        min_comment_count=body.min_comment_count,
        recent_days=body.recent_days)
    if dl:
        try:
            Path(dl).expanduser().mkdir(parents=True, exist_ok=True)
        except Exception as e:
            raise HTTPException(400, f"下载目录不可用: {e}")
    with get_session() as s:
        def create():
            if platform in {"douyin", "xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"}:
                platform_name = {
                    "douyin": "抖音",
                    "xhs": "小红书",
                    "rednote": "海外小红书",
                    "tiktok": "TikTok",
                    "instagram": "Instagram",
                    "twitter": "Twitter",
                    "facebook": "Facebook",
                    "youtube": "YouTube",
                }.get(platform, platform)
                if not body.account_id:
                    raise HTTPException(
                        400, f"{platform_name}主页作品监控必须选择已登录账号")
                monitor_acc = s.get(DouyinAccount, body.account_id)
                if (not monitor_acc or monitor_acc.platform != platform
                        or monitor_acc.status != "active"):
                    raise HTTPException(400, f"所选{platform_name}账号不存在或登录态已失效")
                if (platform in {"xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"}
                        and not (monitor_acc.storage_state
                                 or monitor_acc.creator_storage_state
                                 or monitor_acc.cookie)):
                    raise HTTPException(400, f"所选 {platform_name} 账号缺少登录会话，请重新登录")
            elif body.account_id:
                monitor_acc = s.get(DouyinAccount, body.account_id)
                if not monitor_acc or monitor_acc.platform != platform or monitor_acc.status != "active":
                    raise HTTPException(400, "所选账号不存在、登录态已失效或与监控平台不匹配")
            else:
                monitor_acc = None
            if (
                monitor_acc is not None
                and str(monitor_acc.account_role or "hybrid").strip().lower() == "publish"
                and not (
                    (monitor_acc.sec_uid and monitor_acc.sec_uid == sec_uid)
                    or (monitor_acc.uid and monitor_acc.uid == sec_uid)
                    or (monitor_acc.douyin_id and monitor_acc.douyin_id == sec_uid)
                )
            ):
                raise HTTPException(
                    400,
                    "该账号角色设为「发布主号 (publish)」，禁止绑定外部竞品主页监控以免高频巡检牵连主号；请改选「仅采集号 (crawler)」或「混合号 (hybrid)」",
                )
            _ensure_creator_monitor_available(
                s, platform=platform, sec_uid=sec_uid, account_id=body.account_id)
            q = body.video_quality.strip()
            if q and q not in metadata_service.QUALITY_CHOICES:
                raise HTTPException(400, f"画质取值无效: {q}")
            backfill_count = (app_runtime.cfg.engine.monitor_initial_backfill_count
                              if body.initial_backfill_count is None
                              else body.initial_backfill_count)
            if backfill_count < -1 or backfill_count > 1000:
                raise HTTPException(400, "首次回填数须为 -1(尽可能全量)或 0~1000")
            t = MonitorTarget(platform=platform, target_kind="creator", keyword="",
                              sec_uid=sec_uid, xsec_token=xsec_token,
                              nickname=nickname,
                              avatar=avatar,
                              alias=metadata_service._meta_text(body.alias, 60),
                              group_name=metadata_service._meta_text(body.group_name, 40),
                              tags=metadata_service._dump_meta_tags(metadata_service._meta_tags(body.tags)),
                              account_id=body.account_id or None,
                              interval_seconds=body.interval_seconds, download_dir=dl,
                              initial_backfill_count=backfill_count, video_quality=q,
                              download_enabled=body.download_enabled,
                              media_filter=body.media_filter,
                              download_keywords=metadata_service._dump_download_keywords(
                                  metadata_service._download_keywords(body.download_keywords)),
                              max_scrolls=body.max_scrolls,
                              max_items_per_scan=body.max_items_per_scan,
                              record_media_filter=body.record_media_filter,
                              min_like_count=body.min_like_count,
                              min_comment_count=body.min_comment_count,
                              recent_days=body.recent_days,
                              include_keywords=metadata_service._dump_meta_tags(
                                  metadata_service._meta_tags(body.include_keywords)),
                              exclude_keywords=metadata_service._dump_meta_tags(
                                  metadata_service._meta_tags(body.exclude_keywords)))
            s.add(t); s.flush()
            return _target_dict(t, monitor_acc)

        payload, _created = submit_once(s, request=request, scope="monitor", body=body, create=create)
        return payload


@router.put("/api/monitors/{tid}")
async def update_monitor(tid: int, body: TargetUpdate):
    with get_session() as s:
        t = s.get(MonitorTarget, tid)
        if not t:
            raise HTTPException(404)
        if (t.target_kind or "creator") != "creator":
            raise HTTPException(400, "历史关键词监控已下线，仅支持查看或删除；按关键词搜索请使用「关键词采集」")
        if body.download_dir is not None:
            dl = body.download_dir.strip()
            if dl:
                try:
                    Path(dl).expanduser().mkdir(parents=True, exist_ok=True)
                except Exception as e:
                    raise HTTPException(400, f"下载目录不可用: {e}")
            t.download_dir = dl
        if body.interval_seconds is not None:
            if not 1 <= body.interval_seconds <= 86400:
                raise HTTPException(400, "监控间隔须为 1~86400 秒")
            t.interval_seconds = body.interval_seconds
        if body.initial_backfill_count is not None:
            if body.initial_backfill_count < -1 or body.initial_backfill_count > 1000:
                raise HTTPException(400, "首次回填数须为 -1 或 0~1000")
            if (body.initial_backfill_count != t.initial_backfill_count
                    and t.last_scan_at is not None):
                has_contents = s.exec(
                    select(ContentRecord.id)
                    .where(ContentRecord.target_id == t.id)
                    .limit(1)
                ).first() is not None
                if has_contents:
                    raise HTTPException(400, "首次历史回填仅能在抓到作品前修改")
            t.initial_backfill_count = body.initial_backfill_count
        if body.video_quality is not None:
            q = body.video_quality.strip()
            if q and q not in metadata_service.QUALITY_CHOICES:
                raise HTTPException(400, f"画质取值无效: {q}")
            t.video_quality = q
        if body.download_enabled is not None:
            t.download_enabled = body.download_enabled
        if body.media_filter is not None:
            if body.media_filter not in ("all", "video", "images"):
                raise HTTPException(400, "媒体筛选须为 all、video 或 images")
            t.media_filter = body.media_filter
        if body.download_keywords is not None:
            t.download_keywords = metadata_service._dump_download_keywords(
                metadata_service._download_keywords(body.download_keywords))
        _validate_monitor_strategy(
            max_scrolls=body.max_scrolls,
            max_items_per_scan=body.max_items_per_scan,
            record_media_filter=body.record_media_filter,
            min_like_count=body.min_like_count,
            min_comment_count=body.min_comment_count,
            recent_days=body.recent_days)
        if body.max_scrolls is not None:
            t.max_scrolls = body.max_scrolls
        if body.max_items_per_scan is not None:
            t.max_items_per_scan = body.max_items_per_scan
        if body.record_media_filter is not None:
            t.record_media_filter = body.record_media_filter
        if body.min_like_count is not None:
            t.min_like_count = body.min_like_count
        if body.min_comment_count is not None:
            t.min_comment_count = body.min_comment_count
        if body.recent_days is not None:
            t.recent_days = body.recent_days
        if body.include_keywords is not None:
            t.include_keywords = metadata_service._dump_meta_tags(metadata_service._meta_tags(body.include_keywords))
        if body.exclude_keywords is not None:
            t.exclude_keywords = metadata_service._dump_meta_tags(metadata_service._meta_tags(body.exclude_keywords))
        if body.account_id is not None:
            acc = s.get(DouyinAccount, body.account_id)
            if not acc or acc.platform != t.platform or acc.status != "active":
                raise HTTPException(400, "账号不存在、登录态失效或与监控平台不匹配")
            if (t.platform in {"xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube"}
                    and not (acc.storage_state or acc.creator_storage_state or acc.cookie)):
                pname_t = {
                    "xhs": "小红书", "rednote": "海外小红书",
                    "instagram": "Instagram", "twitter": "Twitter",
                    "facebook": "Facebook", "youtube": "YouTube",
                }.get(t.platform, "TikTok")
                raise HTTPException(400, f"所选 {pname_t} 账号缺少登录会话，请重新登录")
            if (
                str(acc.account_role or "hybrid").strip().lower() == "publish"
                and not (
                    (acc.sec_uid and acc.sec_uid == t.sec_uid)
                    or (acc.uid and acc.uid == t.sec_uid)
                    or (acc.douyin_id and acc.douyin_id == t.sec_uid)
                )
            ):
                raise HTTPException(
                    400,
                    "该账号角色设为「发布主号 (publish)」，禁止绑定外部竞品主页监控以免高频巡检牵连主号；请改选「仅采集号 (crawler)」或「混合号 (hybrid)」",
                )
            _ensure_creator_monitor_available(
                s, platform=t.platform, sec_uid=t.sec_uid,
                account_id=body.account_id, exclude_id=t.id)
            t.account_id = body.account_id
        if body.alias is not None:
            t.alias = metadata_service._meta_text(body.alias, 60)
        if body.group_name is not None:
            t.group_name = metadata_service._meta_text(body.group_name, 40)
        if body.tags is not None:
            t.tags = metadata_service._dump_meta_tags(metadata_service._meta_tags(body.tags))
        s.add(t); s.commit(); s.refresh(t)
        acc_row = s.get(DouyinAccount, t.account_id) if t.account_id else None
        return _target_dict(t, acc_row)


_ACCOUNT_REQUIRED_MONITOR_PLATFORMS = frozenset({
    "douyin", "xhs", "rednote", "tiktok",
    "instagram", "twitter", "facebook", "youtube",
})


def _ensure_monitor_account_active(s, target: MonitorTarget, *, action: str) -> None:
    if target.account_id:
        acc = s.get(DouyinAccount, target.account_id)
        if not acc or acc.platform != target.platform or acc.status != "active":
            raise HTTPException(
                400,
                f"绑定账号不存在或登录态已失效，无法{action}；请先重新登录或在「编辑」中更换有效账号",
            )
    elif target.platform in _ACCOUNT_REQUIRED_MONITOR_PLATFORMS:
        raise HTTPException(
            400,
            f"该平台主页作品监控必须绑定有效账号，无法{action}；请先在「编辑」中绑定已登录账号",
        )


@router.get("/api/monitors")
async def list_monitors(platform: str | None = None):
    with get_session() as s:
        q = select(MonitorTarget)
        if platform:
            q = q.where(MonitorTarget.platform == platform)
        ts = s.exec(q).all()
        counts = dict(s.exec(select(ContentRecord.target_id, func.count(ContentRecord.id))
                             .where(ContentRecord.target_id.in_([t.id for t in ts]))
                             .group_by(ContentRecord.target_id)).all()) if ts else {}
        acc_ids = list({int(t.account_id) for t in ts if t.account_id})
        acc_map = (
            {
                int(a.id): a
                for a in s.exec(select(DouyinAccount).where(DouyinAccount.id.in_(acc_ids))).all()
                if a.id is not None
            }
            if acc_ids else {}
        )
        out = []
        for t in ts:
            d = _target_dict(t, acc_map.get(int(t.account_id)) if t.account_id else None)
            d["content_count"] = counts.get(t.id, 0)
            out.append(d)
        return out


@router.post("/api/monitors/{tid}/toggle")
async def toggle_monitor(tid: int):
    with get_session() as s:
        t = s.get(MonitorTarget, tid)
        if not t:
            raise HTTPException(404)
        if (t.target_kind or "creator") != "creator" and not t.enabled:
            raise HTTPException(400, "历史关键词监控已下线，无法重新启用；按关键词搜索请使用「关键词采集」")
        if not t.enabled:
            _ensure_monitor_account_active(s, t, action="启用监控")
        t.enabled = not t.enabled
        s.add(t); s.commit()
        return {"enabled": t.enabled}


@router.post("/api/monitors/{tid}/run-now")
async def run_now(tid: int, async_mode: bool = False):
    if not app_runtime.engine:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        target = s.get(MonitorTarget, tid)
        if not target:
            raise HTTPException(404, "监控目标不存在")
        if (target.target_kind or "creator") != "creator":
            raise HTTPException(400, "历史关键词监控已下线，无法继续抓取；按关键词搜索请使用「关键词采集」")
        _ensure_monitor_account_active(s, target, action="立即抓取")
        label = (
            target.alias
            or target.nickname
            or target.sec_uid
            or f"监控 #{tid}"
        )
        platform = str(target.platform or "")
        account_id = target.account_id
        backfill_count = int(target.initial_backfill_count or 0)
    if not async_mode:
        return await app_runtime.engine.scan_target(tid)

    task_key = f"monitor_scan:{tid}"
    if tid in getattr(app_runtime.engine, "_inflight", set()):
        return {"ok": True, "queued": True, "async": True, "already_running": True, "task_key": task_key}

    progress_hub.upsert(
        task_key,
        immediate=True,
        category="monitor_scan",
        title=f"抓取监控 · {label}"[:120],
        platform=platform,
        account_id=account_id,
        source_tab="monitors",
        status="running",
        phase="scanning",
        phase_label="正在读取监控作品…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"target_id": tid, "backfill_count": backfill_count},
    )

    async def _runner():
        try:
            res = await app_runtime.engine.scan_target(tid)
            if not isinstance(res, dict):
                res = {"ok": True}
            err = str(res.get("error") or "")
            if res.get("skipped"):
                skip_note = res.get("skipped") if isinstance(res.get("skipped"), str) else ""
                phase_label = str(res.get("reason") or skip_note or "本轮已跳过")
                st = "skipped"
            elif res.get("partial"):
                phase_label = f"部分完成：获取 {res.get('captured', res.get('new', 0))} 条，{res.get('failed', 0)} 条详情失败"
                st = "completed"
            elif err:
                phase_label = "抓取未成功"
                st = "failed"
            else:
                phase_label = f"完成 · 检查 {res.get('scanned', res.get('new', 0))} 条，新增 {res.get('new', 0)} 条"
                st = "completed"
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="monitor_scan",
                title=f"抓取监控 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="monitors",
                status=st,
                phase=st,
                phase_label=phase_label,
                error=err[:400],
                determinate=(st == "completed"),
                percent=100.0 if st == "completed" else None,
                cancelable=False,
                extra={"target_id": tid, "backfill_count": backfill_count, "result": res},
            )
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="monitor_scan",
                title=f"抓取监控 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="monitors",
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
                category="monitor_scan",
                title=f"抓取监控 · {label}"[:120],
                platform=platform,
                account_id=account_id,
                source_tab="monitors",
                status="failed",
                phase="failed",
                phase_label="抓取失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"target_id": tid},
            )

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


class TargetBatchDeleteIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)


async def _cleanup_deleted_monitor_downloads(target_ids: list[int]) -> None:
    """删除监控目标后，停止并清理仍停留在 pending/downloading 的下载任务，保留已下载作品。"""
    if not target_ids:
        return
    stuck_ids: list[int] = []
    with get_session() as s:
        rows = s.exec(
            select(ContentRecord)
            .where(ContentRecord.target_id.in_(target_ids))
            .where(ContentRecord.download_status.in_(("pending", "downloading")))
        ).all()
        for rec in rows:
            rec.download_status = "skipped"
            rec.next_retry_at = None
            s.add(rec)
            if rec.id is not None:
                stuck_ids.append(rec.id)
        if stuck_ids:
            s.commit()
    for tid in target_ids:
        progress_hub.remove(f"monitor_scan:{tid}")
    for rid in stuck_ids:
        if app_runtime.engine is not None and hasattr(app_runtime.engine, "cancel_content_download"):
            await app_runtime.engine.cancel_content_download(rid, clear_error=False)
        else:
            progress_hub.remove(f"download:content:{rid}")


@router.delete("/api/monitors/{tid}")
async def del_monitor(tid: int):
    existed = False
    with get_session() as s:
        t = s.get(MonitorTarget, tid)
        if t:
            s.delete(t); s.commit()
            existed = True
    if existed:
        await _cleanup_deleted_monitor_downloads([tid])
    return {"ok": True}


@router.post("/api/monitors/batch-delete")
async def batch_del_monitors(body: TargetBatchDeleteIn):
    target_ids = list(dict.fromkeys(int(i) for i in body.ids if int(i) > 0))
    deleted = 0
    deleted_ids: list[int] = []
    if target_ids:
        with get_session() as s:
            for tid in target_ids:
                t = s.get(MonitorTarget, tid)
                if t:
                    s.delete(t)
                    deleted += 1
                    deleted_ids.append(tid)
            s.commit()
    if deleted_ids:
        await _cleanup_deleted_monitor_downloads(deleted_ids)
    return {"ok": True, "deleted": deleted}


@router.get("/api/monitors/{tid}/contents")
async def target_contents(tid: int):
    with get_session() as s:
        rows = s.exec(select(ContentRecord)
                      .where(ContentRecord.target_id == tid)
                      .order_by(ContentRecord.create_time.desc())).all()
        return contents_service._content_records(s, rows)


def _target_dict(t: MonitorTarget, acc: DouyinAccount | None = None) -> dict:
    nickname = (tiktok_display_text(t.nickname)
                if t.platform == "tiktok" else t.nickname)
    if t.platform in {"tiktok", "instagram", "twitter"} and not nickname and t.sec_uid and not t.sec_uid.isdigit():
        nickname = f"@{t.sec_uid}"
    if t.account_id:
        account_status = (
            str(acc.status or "active")
            if (acc is not None and acc.platform == t.platform)
            else "missing"
        )
        account_nickname = str(acc.nickname or "") if acc is not None else ""
    else:
        account_status = ""
        account_nickname = ""
    return {
        "id": t.id, "platform": t.platform, "target_kind": t.target_kind,
        "keyword": t.keyword,
        "sec_uid": t.sec_uid, "nickname": nickname, "avatar": t.avatar,
        "alias": t.alias, "group_name": t.group_name,
        "tags": metadata_service._load_meta_tags(t.tags),
        "enabled": t.enabled, "interval_seconds": t.interval_seconds,
        "initial_backfill_count": t.initial_backfill_count,
        "download_dir": t.download_dir, "video_quality": t.video_quality,
        "download_enabled": t.download_enabled, "media_filter": t.media_filter,
        "download_keywords": metadata_service._load_download_keywords(
            getattr(t, "download_keywords", "[]")),
        "max_scrolls": t.max_scrolls,
        "max_items_per_scan": t.max_items_per_scan,
        "record_media_filter": t.record_media_filter,
        "min_like_count": t.min_like_count,
        "min_comment_count": t.min_comment_count,
        "recent_days": t.recent_days,
        "include_keywords": metadata_service._load_meta_tags(t.include_keywords),
        "exclude_keywords": metadata_service._load_meta_tags(t.exclude_keywords),
        "account_id": t.account_id,
        "account_status": account_status,
        "account_nickname": account_nickname,
        "last_scan_at": t.last_scan_at.isoformat() if t.last_scan_at else None,
        "next_auto_run_at": utc_iso(row_deadline(t, app_runtime.cfg, kind="monitor")),
        "last_error": t.last_error,
    }
