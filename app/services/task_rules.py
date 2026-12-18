"""普通表单与 AI 确认卡共用的采集、监控规则。预检只读，不解析远程主页。"""
from __future__ import annotations

import re

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field as PydanticField

from app.models import DouyinAccount
from app.platforms.xhs import has_creator_cookies

MONITOR_ACCOUNT_REQUIRED = frozenset({
    "douyin", "xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube",
})
TASK_PLATFORMS = MONITOR_ACCOUNT_REQUIRED | {"shipinhao", "kuaishou", "bilibili"}
QUALITY_CHOICES = {"highest", "1080", "720", "540", "lowest"}


def collection_keywords(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        for line in re.split(r"[,，、;；\r\n]+", str(raw or "")):
            value = line.strip()
            key = value.casefold()
            if value and key not in seen:
                seen.add(key)
                out.append(value)
    return out


def collection_requires_account(platform: str, source_type: str = "keyword") -> bool:
    """视频号关键词采集走本机微信通道，无需网页创作者助手登录态。"""
    return platform != "shipinhao"


def has_collection_session(account: DouyinAccount) -> bool:
    """首页登录与创作者登录在小红书两端可能是独立会话。"""
    if account.platform == "xhs":
        from app.services.account_profiles import _xhs_has_read_login_state
        return not account.xhs_read_expired and _xhs_has_read_login_state(account.storage_state)
    if account.platform == "rednote":
        from app.platforms.rednote import has_web_session
        return has_web_session(account.storage_state)
    return bool(account.storage_state)


def has_publish_session(account: DouyinAccount) -> bool:
    if account.platform == "xhs":
        return not account.xhs_creator_expired and bool(
            account.creator_storage_state
            or has_creator_cookies(account.storage_state)
            or has_collection_session(account)
        )
    if account.platform == "rednote":
        return bool(account.creator_storage_state or account.storage_state)
    return bool(account.creator_storage_state or account.storage_state or account.cookie)


def login_attention(account: DouyinAccount, *, purpose: str = "") -> dict | None:
    """按本地会话和使用场景给出下一步。账号矩阵检查角色，单个任务只检查所需能力。"""
    role = (account.account_role or "hybrid").strip().lower()
    read = purpose == "read" or (not purpose and role != "publish")
    publish = purpose == "publish" or (not purpose and role != "crawler")
    creator_scope = "creator" if account.platform in {"xhs", "douyin"} else "read"
    if account.status != "active":
        return {"scope": creator_scope if publish and not read else "read" if read else "auto",
                "label": "登录待验证" if account.status == "verify" else "登录失效",
                "action": "重新登录",
                "hint": "请重新扫码或完成平台安全验证以恢复该账号登录态"}
    if read and collection_requires_account(account.platform) and not has_collection_session(account):
        return {"scope": "read", "label": "缺少采集登录", "action": "补采集登录",
                "hint": "当前缺少主站读取登录态，请先补登以恢复采集与监控"}
    if publish and not has_publish_session(account):
        if account.platform == "xhs":
            return {
                "scope": creator_scope,
                "label": "缺创作者登录",
                "action": "补创作者登录",
                "hint": "主站已登录（可正常采集）；需发笔记请同步创作者中心会话，仅采集可将角色改为采集小号",
            }
        return {"scope": creator_scope, "label": "缺少发布授权", "action": "补发布授权",
                "hint": "当前缺少创作者发布会话，请补充登录后再执行发布任务"}
    if purpose == "monitor" and not has_monitor_session(account):
        return {"scope": "auto", "label": "缺少监控登录", "action": "重新登录",
                "hint": "当前缺少有效监控会话，请重新登录后再试"}
    return None


def resolve_collection_account_id(
    session, *, platform: str, source_type: str = "keyword", requested_id: int | None
) -> int:
    acc_id = int(requested_id or 0)
    account = session.get(DouyinAccount, acc_id) if acc_id else None
    required = collection_requires_account(platform, source_type)
    if not required and not acc_id:
        return 0
    if not account or account.platform != platform or account.status != "active":
        raise HTTPException(400, "所选账号不存在、登录态失效或与平台不匹配")
    if str(account.account_role or "hybrid").strip().lower() == "publish":
        raise HTTPException(400, "发布主号不可用于关键词采集，请选择采集号或混合号")
    if required and not has_collection_session(account):
        raise HTTPException(400, "采集账号缺少读取会话，请重新登录")
    return account.id if required or account.storage_state else 0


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
    notify_enabled: bool = True
    notify_channel_ids: list[int] = PydanticField(default_factory=list)
    notify_payload: dict[str, Any] | None = None
    alias: str = ""
    group_name: str = ""
    tags: list[str] = PydanticField(default_factory=list)


def validate_monitor_strategy(*, max_scrolls: int | None,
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


def validate_monitor_input(body: TargetIn) -> None:
    if body.platform not in TASK_PLATFORMS:
        raise HTTPException(400, "请选择支持的监控平台")
    if str(body.target_kind or "creator").strip().lower() != "creator":
        raise HTTPException(400, "主页监控只支持创作者主页，按关键词搜索请使用关键词采集")
    if not body.url_or_secuid.strip():
        raise HTTPException(400, "请填写创作者主页链接或 ID")
    if body.initial_backfill_count is not None and not -1 <= body.initial_backfill_count <= 1000:
        raise HTTPException(400, "首次回填数须为 -1(尽可能全量)或 0~1000")
    quality = body.video_quality.strip()
    if quality and quality not in QUALITY_CHOICES:
        raise HTTPException(400, "请选择有效的视频画质")
    if not 1 <= body.interval_seconds <= 86400:
        raise HTTPException(400, "监控间隔须为 1~86400 秒")
    if body.media_filter not in ("all", "video", "images"):
        raise HTTPException(400, "媒体筛选须为 all、video 或 images")
    validate_monitor_strategy(
        max_scrolls=body.max_scrolls,
        max_items_per_scan=body.max_items_per_scan,
        record_media_filter=body.record_media_filter,
        min_like_count=body.min_like_count,
        min_comment_count=body.min_comment_count,
        recent_days=body.recent_days)


def has_monitor_session(account: DouyinAccount) -> bool:
    if account.platform == "xhs":
        return has_collection_session(account)
    return (account.platform not in MONITOR_ACCOUNT_REQUIRED or account.platform == "douyin"
            or bool(account.storage_state or account.creator_storage_state or account.cookie))


def monitor_account(session, platform: str, account_id: int | None, *,
                    sec_uid: str | None = None, allow_own: bool = False):
    """普通入口解析主页后再判断发布主号是否为本人，AI 入口只接受采集或混合号。"""
    if not account_id:
        if platform in MONITOR_ACCOUNT_REQUIRED:
            raise HTTPException(400, "请选择已登录的监控账号")
        return None
    acc = session.get(DouyinAccount, account_id)
    if not acc or acc.platform != platform or acc.status != "active":
        raise HTTPException(400, "所选账号不存在、登录态已失效或与监控平台不匹配")
    if not has_monitor_session(acc):
        raise HTTPException(400, "监控账号缺少登录会话，请重新登录")
    if str(acc.account_role or "hybrid").strip().lower() == "publish":
        own = sec_uid and sec_uid in (acc.sec_uid, acc.uid, acc.douyin_id)
        if not allow_own or (sec_uid is not None and not own):
            raise HTTPException(400, "请选择采集号或混合号执行主页监控")
    return acc
