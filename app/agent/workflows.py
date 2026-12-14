"""Immutable, preview-first plans & unified action execution across all CreatorHub capabilities."""
from __future__ import annotations

import asyncio
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import urlsplit
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, model_validator
from sqlalchemy import update
from sqlmodel import select
from starlette.requests import Request

from ..db import get_session
from ..models import AgentRun, AgentWorkflow, DouyinAccount
from ..services.media_library import resolve_refs
from ..services.publish_rules import VISIBILITIES, check_visibility
from ..services.task_rules import (
    MONITOR_ACCOUNT_REQUIRED, TargetIn, collection_keywords, collection_requires_account,
    has_publish_session, monitor_account, resolve_collection_account_id, validate_monitor_input,
)
from .media import (
    MAX_IMAGE_FILE_BYTES, MAX_VIDEO_FILE_BYTES, MEDIA_EXTENSIONS, VIDEO_EXTENSIONS,
    default_media_roots, validate_local_image, validate_local_media_file,
)
from .privacy import redact
from .tools import validate_transcript_source

AllPlatform = Literal[
    "",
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
]
StepKind = Literal[
    "create_collection",
    "create_monitor",
    "create_comment_watch",
    "create_danmaku_watch",
    "create_feed_task",
    "create_growth_watch",
    "create_share_download",
    "create_transcript",
    "create_publish",
    "create_matrix_publish",
]

_PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "douyin": ("douyin.com", "iesdouyin.com", "v.douyin.com"),
    "xhs": ("xiaohongshu.com", "xhslink.com"),
    "rednote": ("rednote.com",),
    "kuaishou": ("kuaishou.com", "v.kuaishou.com"),
    "shipinhao": ("weixin.qq.com", "channels.weixin.qq.com"),
    "tiktok": ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com"),
    "bilibili": ("bilibili.com", "b23.tv", "bili2233.cn"),
    "instagram": ("instagram.com", "instagr.am"),
    "twitter": ("x.com", "twitter.com", "t.co"),
    "facebook": ("facebook.com", "fb.watch", "fb.me", "fb.com"),
    "youtube": ("youtube.com", "youtu.be", "studio.youtube.com"),
}
_TASK_EDITABLE_FIELDS = {
    "create_collection": {"account_id", "keywords", "max_contents", "max_comments_per_content", "download_media"},
    "create_monitor": {"account_id", "target", "interval_seconds", "max_contents", "download_media"},
}
_COMMENT_WATCH_ACCOUNT_REQUIRED = frozenset({
    "xhs", "rednote", "tiktok", "instagram", "twitter", "facebook", "youtube",
})
_PUBLISH_EDITABLE_FIELDS = frozenset({
    "media_refs", "cover_ref",
    "account_id", "platform", "title", "desc", "topics", "location",
    "publish_action", "save_as_draft", "visibility", "scheduled_at", "stagger_minutes", "platform_overrides",
})
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class GrowthRuleStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(default="", max_length=60)
    metric: Literal["play_count", "like_count", "comment_count", "collect_count", "share_count"] = "like_count"
    condition_type: Literal["total", "delta", "rate_per_hour", "window_delta"] = "total"
    threshold: int | float = Field(default=1000, gt=0, le=1_000_000_000)
    window_minutes: int = Field(default=60, ge=15, le=10080)
    once_per_work: bool = True
    enabled: bool = True


class PlatformOverrideStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str | None = Field(default=None, max_length=2200)
    desc: str | None = Field(default=None, max_length=4000)
    topics: str | None = Field(default=None, max_length=300)
    visibility: Literal["public", "friends", "unlisted", "private"] | None = None
    location: str | None = Field(default=None, max_length=60)
    bili_options: dict[str, Any] = Field(default_factory=dict)
    ig_options: dict[str, Any] = Field(default_factory=dict)
    tw_options: dict[str, Any] = Field(default_factory=dict)
    fb_options: dict[str, Any] = Field(default_factory=dict)
    yt_options: dict[str, Any] = Field(default_factory=dict)
    channels_options: dict[str, Any] = Field(default_factory=dict)


def _validate_target_value(platform: str, target: str, *, allow_any_work_url: bool = False) -> str:
    target = target.strip()
    if not target:
        raise ValueError("缺少目标链接或账号/作品 ID")
    urls = _URL_IN_TEXT_RE.findall(target)
    if urls:
        domains = _PLATFORM_DOMAINS.get(platform, ())
        for raw_url in urls:
            parsed = urlsplit(raw_url)
            host = (parsed.hostname or "").lower()
            if (
                parsed.scheme not in {"http", "https"}
                or parsed.username
                or parsed.password
                or parsed.port not in {None, 80, 443}
                or (domains and not any(host == d or host.endswith("." + d) for d in domains))
            ):
                raise ValueError("监控目标链接域名与所选平台不匹配")
        return target
    if not allow_any_work_url and not re.fullmatch(r"[A-Za-z0-9_@.\-\u4e00-\u9fff]{1,200}", target):
        raise ValueError("请提供完整的平台链接或有效的账号 / 作品 ID")
    return target


class WorkflowStep(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: StepKind
    platform: AllPlatform = ""
    account_id: int | None = Field(default=None, gt=0)
    account_ids: list[int] = Field(default_factory=list, max_length=20)

    # 关键词采集 / 监控共用
    keywords: list[str] = Field(default_factory=list, max_length=10)
    include_keywords: list[str] = Field(default_factory=list, max_length=10)
    target: str = Field(default="", max_length=2000)
    monitor_kind: Literal["creator"] = "creator"
    watch_kind: Literal["auto", "video", "user"] = "auto"
    scope_kind: Literal["account", "creator", "work"] = "account"
    interval_seconds: int = Field(default=900, ge=60, le=86400)
    max_contents: int = Field(default=20, ge=1, le=100)
    download_media: bool = False
    search_sort: Literal["general", "latest", "most_liked"] = "general"
    publish_time: Literal["all", "day", "week", "half_year"] = "all"
    content_type: Literal["all", "video", "images"] = "all"
    min_likes: int = Field(default=0, ge=0, le=2_000_000_000)
    max_comments_per_content: int = Field(default=0, ge=0, le=50)
    recent_works: int = Field(default=10, ge=0, le=50)
    recent_days: int = Field(default=0, ge=0, le=365)
    alias: str = Field(default="", max_length=80)
    group_name: str = Field(default="", max_length=40)

    # 推荐流采集
    name: str = Field(default="", max_length=120)
    feed_channel: str = Field(default="", max_length=40)
    schedule_mode: Literal["manual", "interval"] = "manual"

    # 作品增长预警
    health_alert_enabled: bool = False
    rules: list[GrowthRuleStep] = Field(default_factory=list, max_length=5)

    # 分享链接下载
    share_text: str = Field(default="", max_length=4000)
    all_links: bool = False
    quality: Literal["highest", "1080p", "720p", "480p"] = "highest"
    save_thumbnail: bool = True
    save_metadata: bool = True
    save_subtitles: bool = False

    # 文案提取
    source_kind: Literal["", "monitor", "collection", "share", "own", "local"] = ""
    source_id: int | None = Field(default=None, gt=0)
    preset_id: str = Field(default="", max_length=64)
    custom_instruction: str = Field(default="", max_length=1000)

    # 单号发布 & 矩阵错峰群发
    media_type: Literal["images", "video"] = "images"
    media_paths: list[str] = Field(default_factory=list, max_length=20)
    cover_path: str = Field(default="", max_length=500)
    title: str = Field(default="", max_length=2200)
    desc: str = Field(default="", max_length=4000)
    topics: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=60)
    publish_action: Literal["publish", "draft"] = "publish"
    save_as_draft: bool = True
    visibility: Literal["public", "friends", "unlisted", "private"] = "public"
    allow_save: bool = True
    allow_comment: bool = True
    allow_duet: bool = True
    allow_stitch: bool = True
    bili_options: dict[str, Any] = Field(default_factory=dict)
    ig_options: dict[str, Any] = Field(default_factory=dict)
    tw_options: dict[str, Any] = Field(default_factory=dict)
    fb_options: dict[str, Any] = Field(default_factory=dict)
    yt_options: dict[str, Any] = Field(default_factory=dict)
    channels_options: dict[str, Any] = Field(default_factory=dict)
    scheduled_at: str | None = Field(default=None, max_length=64)
    stagger_minutes: int = Field(default=0, ge=0, le=1440)
    platform_overrides: dict[str, PlatformOverrideStep] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_step(self, info: ValidationInfo):
        # 只有增长预警默认看近两周；主页、评论、弹幕监控沿用各入口的 0。
        if self.kind == "create_growth_watch" and "recent_days" not in self.model_fields_set:
            self.recent_days = 14
        self.keywords = list(dict.fromkeys(v.strip() for v in self.keywords if v.strip()))
        self.include_keywords = list(dict.fromkeys(v.strip() for v in self.include_keywords if v.strip()))
        self.target = self.target.strip()
        self.share_text = self.share_text.strip()
        self.title = self.title.strip()
        self.desc = self.desc.strip()
        if self.topics.strip():
            raw_topics = re.split(r"[,，、;\s]+", self.topics.strip())
            clean_topics = list(dict.fromkeys(tok.lstrip("#").strip() for tok in raw_topics if tok.lstrip("#").strip()))
            self.topics = ",".join(clean_topics)[:300]
        else:
            self.topics = ""
        self.location = self.location.strip()
        self.alias = self.alias.strip()
        self.group_name = self.group_name.strip()
        self.name = self.name.strip()
        self.feed_channel = self.feed_channel.strip().lower()
        self.cover_path = self.cover_path.strip()
        if self.scheduled_at is not None:
            self.scheduled_at = self.scheduled_at.strip() or None

        if self.kind == "create_collection":
            if not self.platform:
                raise ValueError("关键词采集需要指定 platform")
            if collection_requires_account(self.platform) and self.account_id is None:
                raise ValueError("请选择采集账号")
            self.keywords = collection_keywords(self.keywords)
            if not 1 <= len(self.keywords) <= 10 or any(len(v) > 80 for v in self.keywords):
                raise ValueError("关键词采集需填写 1–10 个关键词，每项最多 80 字")
            if self.target:
                raise ValueError("关键词采集不接受监控目标")

        elif self.kind == "create_monitor":
            if not self.platform:
                raise ValueError("主页作品监控需要指定 platform")
            if self.platform in MONITOR_ACCOUNT_REQUIRED and self.account_id is None:
                raise ValueError("请选择监控账号")
            if not self.target or self.keywords:
                raise ValueError("主页作品监控需填写创作者主页链接或 ID，不接受关键词列表")
            self.target = _validate_target_value(self.platform, self.target)

        elif self.kind == "create_comment_watch":
            if not self.platform:
                raise ValueError("评论监控需要指定 platform")
            if self.platform in _COMMENT_WATCH_ACCOUNT_REQUIRED and self.account_id is None:
                raise ValueError("该平台评论监控需要绑定账号 account_id")
            self.target = _validate_target_value(self.platform, self.target, allow_any_work_url=True)

        elif self.kind == "create_danmaku_watch":
            if self.platform not in {"douyin", "bilibili"}:
                raise ValueError("弹幕监控当前仅支持抖音（douyin）与哔哩哔哩（bilibili）")
            self.target = _validate_target_value(self.platform, self.target, allow_any_work_url=True)

        elif self.kind == "create_feed_task":
            if not self.platform:
                raise ValueError("首页推荐流采集需要指定 platform")
            if self.platform != "shipinhao" and self.account_id is None:
                raise ValueError("该平台首页推荐流采集需要指定执行账号 account_id")
            if self.max_contents < 5:
                self.max_contents = 5

        elif self.kind == "create_growth_watch":
            if not self.platform:
                raise ValueError("作品增长监控需要指定 platform")
            if self.interval_seconds < 300:
                self.interval_seconds = 300
            if self.scope_kind == "account":
                if self.account_id is None:
                    raise ValueError("本账号增长监控需要指定 account_id")
            else:
                self.target = _validate_target_value(self.platform, self.target, allow_any_work_url=True)

        elif self.kind == "create_share_download":
            if not self.share_text or not _URL_IN_TEXT_RE.search(self.share_text):
                raise ValueError("链接下载需提供包含有效 http(s) 分享链接的 share_text")

        elif self.kind == "create_transcript":
            if not self.source_kind or self.source_id is None:
                raise ValueError("文案提取需同时提供 source_kind 与 source_id")

        elif self.kind == "create_publish":
            if self.account_id is None:
                raise ValueError("发布任务需要指定目标发布账号 account_id")
            if not (info.context or {}).get("stored"):
                self._validate_publish_media(info.context or {})

        elif self.kind == "create_matrix_publish":
            clean_ids = list(dict.fromkeys(int(aid) for aid in self.account_ids if isinstance(aid, int) and aid > 0))
            if not clean_ids:
                raise ValueError("矩阵群发需提供至少 1 个目标账号 account_ids")
            self.account_ids = clean_ids
            if not (info.context or {}).get("stored"):
                self._validate_publish_media(info.context or {})

        return self

    def _validate_publish_media(self, context):
        # Models can only propose files from configured roots, explicit attachments
        # or scoped library results. Edits can only add server-resolved references.
        scope = {
            "allowed_roots": default_media_roots(context["allowed_media_dirs"]) if "allowed_media_dirs" in context else (),
            "allowed_exact": context.get("extra_allowed_paths"),
        }
        clean_paths = [str(p).strip() for p in self.media_paths if str(p).strip()]
        carousel = (len(clean_paths) > 1 and (self.kind == "create_matrix_publish" or self.platform in ("", "instagram"))
                    and any(Path(p).suffix.lower() in VIDEO_EXTENSIONS for p in clean_paths))
        if carousel:
            if len(clean_paths) > 10:
                raise ValueError("Instagram 轮播最多支持 10 个文件")
            self.media_type = "images"
        normalized: list[str] = []
        for raw in clean_paths:
            kind = "video" if carousel and Path(raw).suffix.lower() in VIDEO_EXTENSIONS else self.media_type
            info = validate_local_media_file(raw, media_type=kind, **scope)
            normalized.append(info["path"])
        self.media_paths = normalized

        if self.cover_path:
            cov = validate_local_image(self.cover_path, **scope)
            self.cover_path = cov["path"]

        for opts in (self, *self.platform_overrides.values()):
            for raw in (opts.bili_options.get("cover"), opts.yt_options.get("thumbnail_path")):
                if raw and validate_local_image(str(raw), **scope)["path"] != self.cover_path:
                    raise ValueError("请统一使用确认卡的 cover_path 指定封面")

        has_copy = self.title or self.desc or (
            self.kind == "create_matrix_publish" and any(
                (ov.title or "").strip() or (ov.desc or "").strip() for ov in self.platform_overrides.values()
            )
        )
        if self.save_as_draft:
            if not self.media_paths and not (has_copy or self.cover_path):
                raise ValueError("暂存本地草稿请至少提供标题/正文或有效媒体文件")
            return

        if self.kind == "create_publish":
            if self.platform in {"twitter", "facebook"} and not self.media_paths:
                if not (self.title or self.desc):
                    raise ValueError("纯文本发布请至少填写正文内容或提供本地媒体文件")
                return
            if not self.media_paths:
                raise ValueError("发布任务缺少本地媒体文件路径 media_paths（如暂不传图可设置 save_as_draft=true 存为草稿）")
            if self.platform in {"tiktok", "youtube"} and self.media_type != "video":
                label = "TikTok" if self.platform == "tiktok" else "YouTube"
                raise ValueError(f"{label} 网页发布当前仅支持视频（media_type=video）")
            if self.media_type == "video" and not (
                len(self.media_paths) == 1 or (self.platform == "bilibili" and len(self.media_paths) == 2)
            ):
                raise ValueError("视频发布须提供 1 个本地视频文件")
            max_imgs = {"twitter": 4, "instagram": 10, "facebook": 20}.get(self.platform, 18)
            if self.media_type == "images" and len(self.media_paths) > max_imgs:
                raise ValueError(f"该平台单次图文发布最多支持 {max_imgs} 张图片")
        else:
            if not self.media_paths and not has_copy:
                raise ValueError("矩阵群发请提供本地媒体文件路径 media_paths 或文案内容")
            if self.media_type == "video" and len(self.media_paths) > 1:
                raise ValueError("矩阵视频群发请提供 1 个本地视频文件")

    def payload(self) -> dict[str, Any]:
        if self.kind == "create_collection":
            return {
                "platform": self.platform,
                "account_id": self.account_id,
                "keywords": self.keywords,
                "source_type": "keyword",
                "max_contents_per_keyword": self.max_contents,
                "search_sort": self.search_sort,
                "publish_time": self.publish_time,
                "content_type": self.content_type,
                "min_likes": self.min_likes,
                "max_comments_per_content": self.max_comments_per_content,
                "download_media": self.download_media,
            }
        if self.kind == "create_monitor":
            return {
                "platform": self.platform,
                "account_id": self.account_id,
                "url_or_secuid": self.target,
                "target_kind": "creator",
                "interval_seconds": self.interval_seconds,
                "initial_backfill_count": 0,
                "max_items_per_scan": self.max_contents,
                "download_enabled": self.download_media,
                "min_like_count": self.min_likes,
                "recent_days": self.recent_days,
                "alias": self.alias,
                "group_name": self.group_name,
            }
        if self.kind == "create_comment_watch":
            return {
                "platform": self.platform,
                "account_id": self.account_id,
                "url_or_id": self.target,
                "kind": self.watch_kind,
                "interval_seconds": self.interval_seconds,
                "recent_works": self.recent_works,
                "recent_days": self.recent_days,
                "alias": self.alias,
                "group_name": self.group_name,
            }
        if self.kind == "create_danmaku_watch":
            return {
                "platform": self.platform,
                "account_id": self.account_id,
                "url_or_id": self.target,
                "kind": self.watch_kind,
                "interval_seconds": self.interval_seconds,
                "recent_works": self.recent_works,
                "recent_days": self.recent_days,
                "include_keywords": self.include_keywords,
                "alias": self.alias,
                "group_name": self.group_name,
            }
        if self.kind == "create_feed_task":
            return {
                "platform": self.platform,
                "account_id": self.account_id,
                "name": self.name,
                "feed_channel": self.feed_channel,
                "schedule_mode": self.schedule_mode,
                "enabled": True,
                "interval_seconds": self.interval_seconds if self.schedule_mode == "interval" else None,
                "max_items_per_run": self.max_contents,
            }
        if self.kind == "create_growth_watch":
            return {
                "platform": self.platform,
                "scope_kind": self.scope_kind,
                "account_id": self.account_id,
                "url_or_id": self.target,
                "recent_works": self.recent_works,
                "recent_days": self.recent_days,
                "health_alert_enabled": self.health_alert_enabled,
                "interval_seconds": max(300, self.interval_seconds),
                "enabled": True,
                "alias": self.alias,
                "group_name": self.group_name,
                "rules": [r.model_dump() for r in self.rules],
                "scan_now": True,
            }
        if self.kind == "create_share_download":
            return {
                "share_text": self.share_text,
                "download": True,
                "all_links": self.all_links,
                "quality": self.quality,
                "account_id": self.account_id,
                "save_thumbnail": self.save_thumbnail,
                "save_metadata": self.save_metadata,
                "save_subtitles": self.save_subtitles,
            }
        if self.kind == "create_transcript":
            return {
                "source_kind": self.source_kind,
                "source_id": self.source_id,
                "preset_id": self.preset_id,
                "custom_instruction": self.custom_instruction,
            }
        if self.kind == "create_publish":
            return {
                "account_id": self.account_id,
                "media_type": self.media_type,
                "title": self.title,
                "desc": self.desc,
                "topics": self.topics,
                "location": self.location,
                "media_paths": self.media_paths,
                "cover_path": self.cover_path,
                "publish_action": self.publish_action,
                "save_as_draft": self.save_as_draft,
                "visibility": self.visibility,
                "allow_save": self.allow_save,
                "allow_comment": self.allow_comment,
                "allow_duet": self.allow_duet,
                "allow_stitch": self.allow_stitch,
                "bili_options": self.bili_options,
                "ig_options": self.ig_options,
                "tw_options": self.tw_options,
                "fb_options": self.fb_options,
                "yt_options": self.yt_options,
                "channels_options": self.channels_options,
                "scheduled_at": self.scheduled_at,
            }
        return {
            "account_ids": self.account_ids,
            "visibility": self.visibility,
            "media_type": self.media_type,
            "media_paths": self.media_paths,
            "cover_path": self.cover_path,
            "publish_action": self.publish_action,
            "save_as_draft": self.save_as_draft,
            "title": self.title,
            "desc": self.desc,
            "topics": self.topics,
            "location": self.location,
            "scheduled_at": self.scheduled_at,
            "stagger_minutes": self.stagger_minutes,
            "platform_overrides": {k: v.model_dump(exclude_none=True) for k, v in self.platform_overrides.items()},
        }


class WorkflowPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=1, max_length=100)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=5)
    notes: list[str] = Field(default_factory=list, max_length=10)
    unsupported: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def bounded_notes(self):
        if any(len(item) > 500 for item in self.notes + self.unsupported):
            raise ValueError("计划说明过长")
        canonical = [json.dumps(step.model_dump(), sort_keys=True) for step in self.steps]
        if len(set(canonical)) != len(canonical):
            raise ValueError("计划包含重复步骤")
        return self


def _check_publish_account(account: DouyinAccount | None, *, expected_platform: str = "", save_as_draft: bool = False):
    if not account:
        raise ValueError("所选发布账号不存在")
    if expected_platform and account.platform != expected_platform:
        raise ValueError("发布账号与所选平台不匹配")
    role = str(getattr(account, "account_role", "hybrid") or "hybrid").strip().lower()
    if role == "crawler":
        raise ValueError(f"账号 #{account.id} 角色为「仅采集号 (crawler)」，禁止发布；请改选创作主号或混合号")
    if not save_as_draft:
        if account.status != "active":
            raise ValueError(f"账号 #{account.id} 登录态已失效，请重新登录或改选存本地草稿")
        if not has_publish_session(account):
            raise ValueError(f"账号 #{account.id} 缺少发布授权，请到账号矩阵补充登录")





def validate_step_runtime(step: WorkflowStep, *, platform: str = "", account_id: int | None = None) -> None:
    """Validate step scope and live database account/role readiness."""
    carousel = step.media_type == "images" and len(step.media_paths) > 1 and any(
        Path(path).suffix.lower() in VIDEO_EXTENSIONS for path in step.media_paths)
    with get_session() as s:
        if step.kind == "create_matrix_publish":
            if account_id is not None and any(aid != account_id for aid in step.account_ids):
                raise ValueError("矩阵群发账号超出本次选择的账号范围")
            for aid in step.account_ids:
                acc = s.get(DouyinAccount, aid)
                if platform and (not acc or acc.platform != platform):
                    raise ValueError("矩阵群发账号超出本次选择的平台范围")
                _check_publish_account(acc, save_as_draft=step.save_as_draft)
                if carousel and acc.platform != "instagram":
                    raise ValueError("含视频的轮播仅支持 Instagram，请检查目标账号")
                override = step.platform_overrides.get(acc.platform)
                visibility = (override.visibility if override else None) or step.visibility
                check_visibility(acc.platform, visibility, override)
            return

        if platform and step.platform and step.platform != platform:
            raise ValueError("计划超出本次选择的平台范围")
        if account_id is not None and step.account_id is not None and step.account_id != account_id:
            raise ValueError("计划超出本次选择的账号范围")

        if step.kind in _TASK_EDITABLE_FIELDS:
            try:
                if step.kind == "create_collection":
                    resolve_collection_account_id(s, platform=step.platform, requested_id=step.account_id)
                else:
                    body = TargetIn(**step.payload())
                    validate_monitor_input(body)
                    monitor_account(s, body.platform, body.account_id)
            except HTTPException as exc:
                raise ValueError(str(exc.detail)) from None
            return

        if step.kind == "create_transcript":
            validate_transcript_source(
                s, step.source_kind, step.source_id,
                platform=platform or step.platform, account_id=account_id or step.account_id,
            )
            return
        if step.kind == "create_share_download":
            from ..engine.share_downloader import normalize_share_text, require_share_urls

            selected_platform = platform or step.platform
            step.account_id = account_id or step.account_id
            if step.account_id is not None:
                acc = s.get(DouyinAccount, step.account_id)
                if not acc or acc.status != "active" or (selected_platform and selected_platform != acc.platform):
                    raise ValueError("下载账号不存在、登录态失效或与平台不匹配")
                selected_platform = acc.platform
            links = require_share_urls(normalize_share_text(step.share_text), limit=10)
            expected = "wechat" if selected_platform == "shipinhao" else selected_platform
            if expected and any(link.platform != expected for link in (links if step.all_links else links[:1])):
                raise ValueError("下载链接超出所选平台或账号范围，请分平台创建任务")
            step.platform = selected_platform
            return

        if step.kind == "create_publish":
            acc = s.get(DouyinAccount, step.account_id) if step.account_id else None
            if not step.platform and acc is not None:
                step.platform = acc.platform
            if not step.platform:
                raise ValueError("单号发布需要指定 platform")
            if platform and step.platform != platform:
                raise ValueError("计划超出本次选择的平台范围")
            _check_publish_account(acc, expected_platform=step.platform, save_as_draft=step.save_as_draft)
            if carousel and acc.platform != "instagram":
                raise ValueError("含视频的轮播仅支持 Instagram，请检查目标账号")
            check_visibility(step.platform, step.visibility, step)
            return

        if step.account_id is not None:
            acc = s.get(DouyinAccount, step.account_id)
            if not acc or acc.platform != step.platform or acc.status != "active":
                raise ValueError("计划中的账号不存在、非活跃状态或与平台不匹配")
            role = str(getattr(acc, "account_role", "hybrid") or "hybrid").strip().lower()
            if step.kind == "create_feed_task" and role == "publish":
                raise ValueError(
                    f"账号 #{acc.id} 角色设为「发布主号 (publish)」，已禁止用于采集/监控以免连坐主号；请改选采集号或混合号"
                )


def validate_plan(arguments: dict, platform: str = "", account_id: int | None = None, *,
                  allowed_media_dirs=(), extra_allowed_paths: set[Path] | None = None) -> WorkflowPlan:
    plan = WorkflowPlan.model_validate(arguments, context={
        "allowed_media_dirs": allowed_media_dirs, "extra_allowed_paths": extra_allowed_paths,
    })
    for step in plan.steps:
        validate_step_runtime(step, platform=platform, account_id=account_id)
    return plan


def save_plan(run_id: str, plan: WorkflowPlan) -> dict:
    data = plan.model_dump()
    data["notes"], data["unsupported"] = redact(data["notes"]), redact(data["unsupported"])
    serialized = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    with get_session() as s:
        old = s.exec(select(AgentWorkflow).where(AgentWorkflow.run_id == run_id)).first()
        if old:
            return public_plan(old)
        row = AgentWorkflow(
            id=str(uuid.uuid4()),
            run_id=run_id,
            title=plan.title,
            plan_json=serialized,
            plan_hash=digest,
        )
        s.add(row)
        s.commit()
        s.refresh(row)
        return public_plan(row)


def _plan_effect(plan_dict: dict) -> str:
    kinds = {step.get("kind") for step in plan_dict.get("steps") or []}
    has_publish = bool(kinds & {"create_publish", "create_matrix_publish"})
    has_other = bool(kinds - {"create_publish", "create_matrix_publish"})
    if kinds and kinds <= _TASK_EDITABLE_FIELDS.keys():
        return "确认前可以调整任务参数。确认后才会创建任务。"
    if has_publish and has_other:
        return "确认后将按步骤创建采集/监控/发布任务并交由现有引擎与风控队列执行；发布内容可在下方核对微调。"
    if has_publish:
        return "确认后将提交至发布任务队列或草稿箱，并遵循账号角色隔离、媒体快照与风控节奏；可在确认前直接微调标题/文案和发送方式。"
    return "确认后创建对应采集、监控、下载或文案提取任务，交由现有引擎与风控队列执行。"


_REPLAYABLE = {"create_collection", "create_monitor", "create_publish", "create_matrix_publish"}
_REVIEW_NOTICE = "上次提交中断，结果尚未确认。请先到对应业务页核对，避免重复创建；缺少的任务请单独新建。"


def _needs_review(status: str, steps: list, results: list) -> bool:
    return (status == "interrupted" and len(results) < len(steps)
            and steps[len(results)]["kind"] not in _REPLAYABLE)


def public_plan(row: AgentWorkflow) -> dict:
    plan_dict = json.loads(row.plan_json)
    results = json.loads(row.results_json)
    steps = plan_dict.get("steps", [])
    review = _needs_review(row.status, steps, results)
    target_ids = {aid for step in steps if step["kind"] == "create_matrix_publish" for aid in step["account_ids"]}
    targets = {}
    if target_ids:
        with get_session() as session:
            for acc in session.exec(select(DouyinAccount).where(DouyinAccount.id.in_(target_ids))):
                targets[str(acc.id)] = {"platform": acc.platform, "name": redact(acc.alias or acc.nickname or "")}
    return {
        "id": row.id,
        "run_id": row.run_id,
        "plan": plan_dict,
        "plan_hash": row.plan_hash,
        "status": "needs_review" if review else row.status,
        "targets": targets,
        "visibility_options": VISIBILITIES,
        "results": results,
        "error": _REVIEW_NOTICE if review else row.error,
        "effect": _plan_effect(plan_dict),
    }


def _resolve_media_edits(step, merged, run):
    """Indices retain original files; signed references select new files. No path input."""
    refs = merged.pop("media_refs", None)
    cover_changed = "cover_ref" in merged
    cover = merged.pop("cover_ref", None)
    if refs is None and not cover_changed:
        return
    if refs is not None and (not isinstance(refs, list) or len(refs) > 20):
        raise HTTPException(422, "每步最多选择 20 个素材")
    new_refs = [ref for ref in (refs or []) if type(ref) is not int]
    if cover is not None:
        new_refs.append(cover)
    files = resolve_refs(new_refs, platform=run.platform, account_id=run.account_id)
    for file in files:
        is_video = file["media_type"] == "video"
        if file["size"] > (MAX_VIDEO_FILE_BYTES if is_video else MAX_IMAGE_FILE_BYTES):
            raise HTTPException(422, "所选视频超过 1 GB" if is_video else "所选图片超过 32 MB")
        if cover == file["ref"] and Path(file["path"]).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise HTTPException(422, "封面仅支持 JPG、PNG、WEBP")
    by_ref = {file["ref"]: file["path"] for file in files}
    if refs is not None:
        paths = []
        for ref in refs:
            if type(ref) is int:
                if not 0 <= ref < len(step.media_paths):
                    raise HTTPException(422, "原素材序号错误")
                path = step.media_paths[ref]
            else:
                path = by_ref[ref]
            if Path(path).suffix.lower() not in MEDIA_EXTENSIONS:
                raise HTTPException(422, "该文件格式不适用于 AI 发布，请更换素材")
            paths.append(path)
        if len(set(paths)) != len(paths):
            raise HTTPException(422, "请移除重复素材")
        if paths:
            video = len(paths) == 1 and Path(paths[0]).suffix.lower() in VIDEO_EXTENSIONS
            merged["media_type"] = "video" if video else "images"
        merged["media_paths"] = paths
    if cover_changed:
        merged["cover_path"] = by_ref[cover] if cover else ""
        # A legacy adapter cover must not silently reappear after removal.
        for opts in (merged, *merged["platform_overrides"].values()):
            opts.get("bili_options", {}).pop("cover", None)
            opts.get("yt_options", {}).pop("thumbnail_path", None)


def _prepare_pending_steps(plan: WorkflowPlan, step_overrides: dict[str, dict] | None,
                           *, completed: int, run: AgentRun, interrupted: bool, preview: bool = False) -> WorkflowPlan:
    step_overrides = step_overrides or {}
    if set(step_overrides) - {str(i) for i in range(completed, len(plan.steps))}:
        raise HTTPException(422, "已完成或不存在的步骤不能修改")
    updated_steps: list[WorkflowStep] = []
    for index, step in enumerate(plan.steps):
        patch = step_overrides.get(str(index), {})
        # Let a previously dispatched step reach its durable receipt first. The
        # executor still validates new submissions inside its creation callback.
        if index < completed or (interrupted and index == completed and not patch):
            updated_steps.append(step)
            continue
        if not isinstance(patch, dict):
            raise HTTPException(422, "步骤微调参数格式异常")
        if step.kind in _TASK_EDITABLE_FIELDS:
            if patch and interrupted and index == completed:
                raise HTTPException(409, "请先核对中断步骤的提交回执")
            if "account_id" in patch and run.account_id and patch["account_id"] != run.account_id:
                raise HTTPException(422, "超出本次选择的账号范围")
            allowed = _TASK_EDITABLE_FIELDS[step.kind]
        elif step.kind in {"create_publish", "create_matrix_publish"}:
            allowed = _PUBLISH_EDITABLE_FIELDS
        else:
            allowed = set()
        unknown = set(patch) - allowed
        if unknown:
            raise HTTPException(422, f"不允许修改的步骤字段：{', '.join(sorted(unknown))}")
        merged = {**step.model_dump(), **patch}
        if "platform_overrides" in patch:
            changes = patch["platform_overrides"]
            if step.kind != "create_matrix_publish" or not isinstance(changes, dict):
                raise HTTPException(422, "分平台文案仅适用于矩阵发布")
            with get_session() as session:
                platforms = set(session.exec(select(DouyinAccount.platform).where(DouyinAccount.id.in_(step.account_ids))))
            overrides = step.model_dump()["platform_overrides"]
            for pf, fields in changes.items():
                if pf not in platforms or not isinstance(fields, dict) or set(fields) - {"title", "desc", "topics", "visibility"}:
                    raise HTTPException(422, "分平台微调包含未选择的平台或不支持的字段")
                overrides[pf] = {**overrides.get(pf, {}), **fields}
            merged["platform_overrides"] = overrides
        if step.kind == "create_publish" and "account_id" in patch and "platform" not in patch:
            merged["platform"] = ""
        _resolve_media_edits(step, merged, run)
        try:
            approved = {Path(p) for p in [*merged["media_paths"], merged["cover_path"]] if p}
            validated = WorkflowStep.model_validate(merged, context={"extra_allowed_paths": approved, "stored": preview})
            if not preview or validated.kind in _TASK_EDITABLE_FIELDS:
                validate_step_runtime(validated, platform=run.platform, account_id=run.account_id)
            elif validated.kind == "create_publish":
                if run.account_id and validated.account_id != run.account_id:
                    raise ValueError("超出本次账号范围")
                with get_session() as session:
                    account = session.get(DouyinAccount, validated.account_id)
                    if account and any(pf and pf != account.platform for pf in (run.platform, validated.platform)):
                        raise ValueError("发布账号与选择的平台不匹配")
        except ValidationError as exc:
            error = exc.errors(include_input=False)[0]
            hint = {
                "max_contents": "作品数请填 1–100 的整数",
                "interval_seconds": "检查间隔请填 60–86400 秒的整数",
                "max_comments_per_content": "每条作品的评论数请填 0–50 的整数",
                "keywords": "一次最多采集 10 个关键词",
                "target": "主页链接或 ID 过长",
            }.get(next(iter(error["loc"]), ""), error["msg"].removeprefix("Value error, "))
            raise HTTPException(422, f"步骤 {index + 1}：{hint}") from None
        except ValueError as exc:
            raise HTTPException(422, f"步骤 {index + 1} 参数校验失败：{exc}") from None
        updated_steps.append(validated)
    try:
        return WorkflowPlan.model_validate(
            {**plan.model_dump(), "steps": [step.model_dump() for step in updated_steps]}, context={"stored": True},
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _check_pending_publish(plan, completed, interrupted, edits, publish_check):
    rows, warnings = [], []
    for index, step in enumerate(plan.steps):
        if index < completed or step.kind not in {"create_publish", "create_matrix_publish"}:
            continue
        if interrupted and index == completed and not (edits or {}).get(str(index)):
            warnings.append(f"步骤 {index + 1} 将先核对原提交回执，不重复创建已入库任务。")
            continue
        report = publish_check(step)
        rows.extend({**row, "step": index + 1} for row in report["rows"])
        warnings.extend(report["warnings"])
    return {"ok": all(row["status"] != "blocked" for row in rows), "rows": rows, "warnings": warnings}


def preflight_plan(plan_id, plan_hash, edits, publish_check):
    """Preview the server-owned pending steps. Never claim the plan or run a tool."""
    with get_session() as session:
        row = session.get(AgentWorkflow, plan_id)
        if row is None:
            raise HTTPException(404, "工作流草稿不存在")
        if row.plan_hash != plan_hash or row.status not in {"draft", "partial", "interrupted"}:
            raise HTTPException(409, "计划状态已变化，请重新打开对话")
        plan = WorkflowPlan.model_validate_json(row.plan_json, context={"stored": True})
        results = json.loads(row.results_json)
        if _needs_review(row.status, json.loads(row.plan_json)["steps"], results):
            raise HTTPException(409, _REVIEW_NOTICE)
        run = session.get(AgentRun, row.run_id)
        if run is None:
            raise HTTPException(409, "原对话记录不存在")
        interrupted = row.status == "interrupted"
        plan = _prepare_pending_steps(plan, edits, completed=len(results), run=run, interrupted=interrupted, preview=True)
    return _check_pending_publish(plan, len(results), interrupted, edits, publish_check)


async def apply_plan(
    plan_id: str,
    plan_hash: str,
    executors: dict,
    *,
    publish_check,
    step_overrides: dict[str, dict] | None = None,
) -> dict:
    with get_session() as s:
        row = s.get(AgentWorkflow, plan_id)
        if row is None:
            raise HTTPException(404, "工作流草稿不存在")
        if row.plan_hash != plan_hash:
            raise HTTPException(409, "计划版本已变化，请重新查看并确认")
        if row.status == "applied":
            return public_plan(row)
        results = json.loads(row.results_json)
        if _needs_review(row.status, json.loads(row.plan_json)["steps"], results):
            raise HTTPException(409, _REVIEW_NOTICE)
        # Reading committed steps must not reopen files that may since have moved.
        plan = WorkflowPlan.model_validate_json(row.plan_json, context={"stored": True})
        run = s.get(AgentRun, row.run_id)
        if run is None:
            raise HTTPException(409, "原对话记录不存在")
        plan = _prepare_pending_steps(
            plan, step_overrides, completed=len(results), run=run, interrupted=row.status == "interrupted",
        )
        # Check every pending publication before earlier workflow steps can write.
        report = _check_pending_publish(plan, len(results), row.status == "interrupted", step_overrides, publish_check)
        for item in report["rows"]:
            if item["status"] == "blocked":
                reason = next(i["message"] for i in item["issues"] if i["level"] == "blocked")
                raise HTTPException(422, f"步骤 {item['step']} 账号 #{item['account_id']}：{reason}")
        new_plan_json = json.dumps(plan.model_dump(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        new_hash = hashlib.sha256(new_plan_json.encode()).hexdigest()
        changed = s.execute(
            update(AgentWorkflow)
            .where(AgentWorkflow.id == plan_id, AgentWorkflow.plan_hash == plan_hash,
                   AgentWorkflow.status == row.status, AgentWorkflow.results_json == row.results_json,
                   AgentWorkflow.status.in_(["draft", "partial", "interrupted"]))
            .values(
                status="applying",
                error="",
                plan_json=new_plan_json,
                plan_hash=new_hash,
                updated_at=datetime.utcnow(),
            )
        ).rowcount
        if changed != 1:
            raise HTTPException(409, "该计划正在执行，请刷新查看结果")
        s.commit()

    try:
        for index, step in enumerate(plan.steps):
            if index < len(results):
                continue
            executor = executors.get(step.kind)
            if executor is None:
                raise HTTPException(501, f"当前服务未注册工作流执行器：{step.kind}")
            key = f"agent-{plan_id}-{index}"
            request = Request({"type": "http", "headers": [(b"idempotency-key", key.encode())]})
            payload = await asyncio.wait_for(executor(step.payload(), request), timeout=60)
            entry = {
                "step": index + 1,
                "kind": step.kind,
                "id": payload.get("id"),
                "platform": payload.get("platform") or step.platform,
                "status": payload.get("status", "created"),
                "replayed": bool(payload.get("replayed", False)),
            }
            if "created_count" in payload:
                entry["created_count"] = payload["created_count"]
                entry["skipped_count"] = payload.get("skipped_count", 0)
                entry["skipped"] = redact(payload.get("skipped", []))
            if payload.get("warnings"):
                entry["warnings"] = payload["warnings"]
            results.append(entry)
            with get_session() as s:
                row = s.get(AgentWorkflow, plan_id)
                row.results_json = json.dumps(results, ensure_ascii=False)
                row.updated_at = datetime.utcnow()
                s.add(row)
                s.commit()
    except BaseException as exc:
        with get_session() as s:
            row = s.get(AgentWorkflow, plan_id)
            rejected = isinstance(exc, HTTPException) and 400 <= exc.status_code < 500
            row.status = "partial" if rejected or isinstance(exc, ValueError) else "interrupted"
            if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
                row.error = redact(exc.detail)[:500]
            elif isinstance(exc, ValueError):
                row.error = redact(str(exc))[:500] or "账号或计划校验未通过，请检查账号状态和参数"
            else:
                row.error = "执行中断；已创建的任务保留，再次确认会复用原提交编号"
            row.updated_at = datetime.utcnow()
            s.add(row)
            s.commit()
            s.refresh(row)
            result = public_plan(row)
        if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            raise
        return result

    with get_session() as s:
        row = s.get(AgentWorkflow, plan_id)
        row.status = "applied"
        row.updated_at = datetime.utcnow()
        s.add(row)
        s.commit()
        s.refresh(row)
        return public_plan(row)


# ── MCP / Local-Agent Write Action Definitions (reuse WorkflowStep & executors) ──

ACTION_TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    "create_publish": (
        "创建单平台图文/视频发布任务或草稿（支持小红书/抖音等11平台本地图片与视频路径；默认 save_as_draft=true 写入本地草稿，显式设 save_as_draft=false 入队发布）。",
        {
            "type": "object",
            "required": ["platform", "account_id"],
            "properties": {
                "platform": {"type": "string", "description": "平台标识，如 xhs / douyin / bilibili / rednote / tiktok 等"},
                "account_id": {"type": "integer", "minimum": 1, "description": "可发布账号 ID（先查 list_accounts 确认 can_publish=true）"},
                "media_type": {"type": "string", "enum": ["images", "video"], "default": "images"},
                "media_paths": {"type": "array", "items": {"type": "string"}, "description": "本地图片或视频完整路径列表"},
                "cover_path": {"type": "string", "default": "", "description": "可选自定义封面本地图片路径"},
                "title": {"type": "string", "default": "", "description": "标题（小红书上限 20 字，抖音 30 字，视频号 16 字）"},
                "desc": {"type": "string", "default": "", "description": "正文内容"},
                "topics": {"type": "string", "default": "", "description": "话题标签，逗号分隔，不带 #"},
                "location": {"type": "string", "default": ""},
                "publish_action": {"type": "string", "enum": ["publish", "draft"], "default": "publish", "description": "publish=正式发布，draft=暂存平台草稿箱"},
                "save_as_draft": {"type": "boolean", "default": True, "description": "true=先存 CreatorHub 本地草稿箱；false=直接入队等待发布"},
                "visibility": {"type": "string", "enum": ["public", "friends", "unlisted", "private"], "default": "public"},
                "allow_save": {"type": "boolean", "default": True},
                "allow_comment": {"type": "boolean", "default": True},
                "allow_duet": {"type": "boolean", "default": True},
                "allow_stitch": {"type": "boolean", "default": True},
                "bili_options": {"type": "object", "default": {}, "description": "B站扩展参数（如 tid/copyright/source）"},
                "ig_options": {"type": "object", "default": {}, "description": "Instagram 扩展参数（如 post_kind=auto|post|reel|story）"},
                "tw_options": {"type": "object", "default": {}, "description": "Twitter 扩展参数（如 reply_permission/first_comment）"},
                "fb_options": {"type": "object", "default": {}, "description": "Facebook 扩展参数（如 target_type=profile|page|group|story）"},
                "yt_options": {"type": "object", "default": {}, "description": "YouTube 扩展参数（如 post_kind=video|shorts/tags/made_for_kids）"},
                "channels_options": {"type": "object", "default": {}, "description": "视频号扩展参数（如合集/原创声明）"},
                "scheduled_at": {"type": ["string", "null"], "default": None, "description": "可选预约发布时间 ISO 字符串"},
            },
        },
    ),
    "create_matrix_publish": (
        "创建跨平台多账号错峰矩阵群发任务或草稿（支持 stagger_minutes 错峰与 platform_overrides 分平台覆写文案）。",
        {
            "type": "object",
            "required": ["account_ids"],
            "properties": {
                "account_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1, "maxItems": 20},
                "media_type": {"type": "string", "enum": ["images", "video"], "default": "images"},
                "media_paths": {"type": "array", "items": {"type": "string"}},
                "cover_path": {"type": "string", "default": ""},
                "title": {"type": "string", "default": ""},
                "desc": {"type": "string", "default": ""},
                "topics": {"type": "string", "default": ""},
                "publish_action": {"type": "string", "enum": ["publish", "draft"], "default": "publish"},
                "save_as_draft": {"type": "boolean", "default": True},
                "visibility": {"type": "string", "enum": ["public", "friends", "unlisted", "private"], "default": "public"},
                "stagger_minutes": {"type": "integer", "minimum": 0, "maximum": 1440, "default": 15},
                "scheduled_at": {"type": ["string", "null"], "default": None},
                "platform_overrides": {"type": "object", "default": {}},
            },
        },
    ),
    "create_collection": (
        "创建关键词采集任务（支持 11 平台，自动避开 publish-only 主号，支持排序/时间/类型/点赞筛选及下载媒体）。",
        {
            "type": "object",
            "required": ["platform", "keywords"],
            "properties": {
                "platform": {"type": "string"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "keywords": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 10},
                "max_contents": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "search_sort": {"type": "string", "enum": ["general", "latest", "most_liked"], "default": "general"},
                "publish_time": {"type": "string", "enum": ["all", "day", "week", "half_year"], "default": "all"},
                "content_type": {"type": "string", "enum": ["all", "video", "images"], "default": "all"},
                "min_likes": {"type": "integer", "minimum": 0, "default": 0},
                "max_comments_per_content": {"type": "integer", "minimum": 0, "maximum": 50, "default": 0},
                "download_media": {"type": "boolean", "default": False},
            },
        },
    ),
    "create_monitor": (
        "创建创作者主页作品持续监控任务（支持 11 平台，支持筛选最低点赞与近期天数）。",
        {
            "type": "object",
            "required": ["platform", "target"],
            "properties": {
                "platform": {"type": "string"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "target": {"type": "string", "description": "创作者主页链接或 ID"},
                "interval_seconds": {"type": "integer", "minimum": 60, "maximum": 86400, "default": 900},
                "max_contents": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "download_media": {"type": "boolean", "default": False},
                "min_likes": {"type": "integer", "minimum": 0, "default": 0},
                "recent_days": {"type": "integer", "minimum": 0, "maximum": 365, "default": 0},
                "alias": {"type": "string", "default": ""},
                "group_name": {"type": "string", "default": ""},
            },
        },
    ),
    "create_comment_watch": (
        "创建作品或创作者评论监控任务（支持 11 平台）。",
        {
            "type": "object",
            "required": ["platform", "target"],
            "properties": {
                "platform": {"type": "string"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "target": {"type": "string", "description": "单条作品/笔记链接或创作者主页链接/ID"},
                "watch_kind": {"type": "string", "enum": ["auto", "video", "user"], "default": "auto"},
                "interval_seconds": {"type": "integer", "minimum": 60, "maximum": 86400, "default": 600},
                "recent_works": {"type": "integer", "minimum": 0, "maximum": 50, "default": 0},
                "recent_days": {"type": "integer", "minimum": 0, "maximum": 365, "default": 0},
                "alias": {"type": "string", "default": ""},
                "group_name": {"type": "string", "default": ""},
            },
        },
    ),
    "create_danmaku_watch": (
        "创建弹幕监控任务（支持抖音 douyin 与哔哩哔哩 bilibili）。",
        {
            "type": "object",
            "required": ["platform", "target"],
            "properties": {
                "platform": {"type": "string", "enum": ["douyin", "bilibili"]},
                "account_id": {"type": ["integer", "null"], "default": None},
                "target": {"type": "string"},
                "watch_kind": {"type": "string", "enum": ["auto", "video", "user"], "default": "auto"},
                "interval_seconds": {"type": "integer", "minimum": 60, "maximum": 86400, "default": 900},
                "include_keywords": {"type": "array", "items": {"type": "string"}, "default": []},
                "alias": {"type": "string", "default": ""},
                "group_name": {"type": "string", "default": ""},
            },
        },
    ),
    "create_feed_task": (
        "创建首页个性化推荐流采集任务（支持 11 平台，支持手动或按风控下限定时抓取）。",
        {
            "type": "object",
            "required": ["platform"],
            "properties": {
                "platform": {"type": "string"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "name": {"type": "string", "default": ""},
                "feed_channel": {"type": "string", "default": ""},
                "schedule_mode": {"type": "string", "enum": ["manual", "interval"], "default": "manual"},
                "interval_seconds": {"type": "integer", "minimum": 300, "maximum": 86400, "default": 3600},
                "max_contents": {"type": "integer", "minimum": 5, "maximum": 100, "default": 20},
            },
        },
    ),
    "create_growth_watch": (
        "创建作品播放量/点赞量增长监控与 0 播健康预警任务（支持本账号/创作者/单条作品）。",
        {
            "type": "object",
            "required": ["platform"],
            "properties": {
                "platform": {"type": "string"},
                "scope_kind": {"type": "string", "enum": ["account", "creator", "work"], "default": "account"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "target": {"type": "string", "default": ""},
                "interval_seconds": {"type": "integer", "minimum": 300, "maximum": 86400, "default": 1800},
                "recent_works": {"type": "integer", "minimum": 0, "maximum": 50, "default": 10},
                "recent_days": {"type": "integer", "minimum": 0, "maximum": 365, "default": 14},
                "health_alert_enabled": {"type": "boolean", "default": False},
                "rules": {"type": "array", "items": GrowthRuleStep.model_json_schema(), "default": []},
                "alias": {"type": "string", "default": ""},
                "group_name": {"type": "string", "default": ""},
            },
        },
    ),
    "create_share_download": (
        "创建多平台分享链接无水印下载任务（后台异步执行，支持单条或批量链接）。",
        {
            "type": "object",
            "required": ["share_text"],
            "properties": {
                "share_text": {"type": "string", "description": "包含平台分享链接的文本"},
                "all_links": {"type": "boolean", "default": False},
                "quality": {"type": "string", "enum": ["highest", "1080p", "720p", "480p"], "default": "highest"},
                "account_id": {"type": ["integer", "null"], "default": None},
                "save_thumbnail": {"type": "boolean", "default": True},
                "save_metadata": {"type": "boolean", "default": True},
                "save_subtitles": {"type": "boolean", "default": False},
            },
        },
    ),
    "create_transcript": (
        "为指定已入库素材触发视频/图文文案提取与 AI 爆款拆解任务（需提供 source_kind 与 source_id）。",
        {
            "type": "object",
            "required": ["source_kind", "source_id"],
            "properties": {
                "source_kind": {"type": "string", "enum": ["monitor", "collection", "share", "own", "local"]},
                "source_id": {"type": "integer", "minimum": 1},
                "preset_id": {"type": "string", "default": ""},
                "custom_instruction": {"type": "string", "default": ""},
            },
        },
    ),
}


def action_tool_definitions() -> list[dict]:
    return [
        {"name": name, "description": desc, "inputSchema": schema, "write": True}
        for name, (desc, schema) in ACTION_TOOL_SPECS.items()
    ]


async def execute_action_tool(name: str, arguments: dict, executors: dict, *, allowed_media_dirs=()) -> dict:
    """Validate and execute a single action tool (used by opt-in MCP write mode)."""
    if name not in ACTION_TOOL_SPECS:
        raise ValueError("未开放此写入工具")
    executor = executors.get(name)
    if executor is None:
        raise HTTPException(501, f"当前服务未注册执行器：{name}")
    merged = dict(arguments or {})
    merged["kind"] = name
    # MCP publish tools default conservatively to local draft unless caller explicitly opts into live queue.
    if name in {"create_publish", "create_matrix_publish"} and "save_as_draft" not in merged:
        merged["save_as_draft"] = True
    step = WorkflowStep.model_validate(merged, context={"allowed_media_dirs": allowed_media_dirs})
    validate_step_runtime(step)
    idem_key = f"mcp-{name}-{uuid.uuid4().hex}"
    request = Request({"type": "http", "headers": [(b"idempotency-key", idem_key.encode())]})
    payload = await asyncio.wait_for(executor(step.payload(), request), timeout=60)
    return {
        "ok": True,
        "action": name,
        "result": redact(payload),
    }


PLAN_TOOL = {
    "name": "propose_workflow",
    "description": (
        "生成待用户核对确认的执行计划草稿（不自动静默执行）。支持 10 类 CreatorHub 业务动作："
        "1) create_publish（单号图文/视频发布或存草稿，支持本地图片路径）；"
        "2) create_matrix_publish（多账号错峰矩阵群发）；"
        "3) create_collection（关键词采集，支持排序/时间/类型/最低点赞筛选）；"
        "4) create_monitor（创作者主页作品监控）；"
        "5) create_comment_watch（作品/账号评论监控）；"
        "6) create_danmaku_watch（抖音/B站弹幕监控）；"
        "7) create_feed_task（首页个性化推荐流采集）；"
        "8) create_growth_watch（作品播放/点赞增长与 0 播健康预警）；"
        "9) create_share_download（分享链接无水印下载）；"
        "10) create_transcript（已入库素材文案提取与 AI 拆解）。"
        "请先核对 list_accounts 中的真实账号 ID、account_role（发布用 can_publish=true，采集/监控避开 publish-only 主号），"
        "以及 user_attachments / list_local_images / search_media_hub 中的真实本地文件路径，切勿编造路径或账号 ID。"
        "每次只提交一个计划，最多五步；暂不支持的动作（如删数据、改代码、发私信、解除风控）填入 unsupported。"
    ),
    "inputSchema": WorkflowPlan.model_json_schema(),
}
