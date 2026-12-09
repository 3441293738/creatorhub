"""作品上传、多平台定时/立即发布任务创建与队列管理接口。"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
import asyncio
import json
import shutil
import uuid as _uuid

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.models import DouyinAccount, PublishTask
from app.platforms.bilibili import VIDEO_MANAGE_URL as BILI_MANAGE_URL
from app.platforms.channels.options import normalize_channels_options, validate_channels_options
from app.platforms.facebook import validate_facebook_publish_files
from app.platforms.instagram.publish import IMAGE_EXTS as IG_IMAGE_EXTS, VIDEO_EXTS as IG_VIDEO_EXTS
from app.platforms.kuaishou import MANAGE_URL as KS_MANAGE_URL
from app.platforms.rednote import weighted_truncate
from app.platforms.twitter import validate_twitter_publish_files
from app.platforms.youtube import validate_youtube_publish_files
from app.services.task_rules import has_publish_session
from app.progress_hub import progress_hub, run_in_io_pool
from app.scheduling import utc_iso
from app.services import login_sessions as login_sessions_service
from app.services import metadata as metadata_service
from app.services import media_library
from app.services.publish_rules import VISIBILITIES, check_visibility, uses_default_visibility
from app.submissions import submit_once

router = APIRouter()


# ─────────── 发布(创作平台)+ 跨平台转发 ───────────
UPLOAD_DIR = media_library.UPLOAD_DIR


@router.get("/api/media-library")
@router.get("/api/agent/media-library", include_in_schema=False)
def browse_library(
    platform: str = "", account_id: int | None = Query(None, gt=0),
    source_kind: str = "", source_id: str = Query("", max_length=80),
    source_ids: str = Query("", max_length=2000),
    parent_id: int | None = Query(None, gt=0), q: str = Query("", max_length=100),
    media_type: Literal["", "images", "video"] = "",
    offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=48),
):
    if platform and platform not in VISIBILITIES:
        raise HTTPException(422, "未知素材平台")
    selected = []
    if source_ids:
        if source_kind not in {"collection", "monitor", "feed"} or source_id:
            raise HTTPException(422, "请选择同一类采集或监控记录")
        parts = source_ids.split(",")
        if len(parts) > 100 or any(not p.isascii() or not p.isdigit() or not 0 < int(p) < 2**63 for p in parts):
            raise HTTPException(422, "每次请选择 1–100 条有效作品")
        selected = list(dict.fromkeys(map(int, parts)))
    return media_library.list_library(
        platform=platform, account_id=account_id, source_kind=source_kind, source_id=source_id,
        source_ids=selected, parent_id=parent_id, q=q, media_type=media_type, offset=offset, limit=limit,
    )


@router.api_route("/api/media-library/file/{ref}", methods=["GET", "HEAD"])
def preview_library_file(ref: str):
    file = media_library.resolve_refs([ref])[0]
    return FileResponse(file["path"], filename=file["name"], content_disposition_type="inline",
                        headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})


def _write_chunk(handle, data: bytes) -> None:
    handle.write(data)


@router.post("/api/publish/upload")
async def publish_upload(files: list[UploadFile] = File(...)):
    """上传图集/视频文件(异步流式写盘，不阻塞事件循环),返回本地路径列表。"""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved = []
    for f in files:
        ext = Path(f.filename or "").suffix or ".bin"
        name = f"{_uuid.uuid4().hex}{ext}"
        dest = UPLOAD_DIR / name
        with open(dest, "wb") as out:
            while chunk := await f.read(1 << 20):
                await run_in_io_pool(_write_chunk, out, chunk)
        info = media_library.uploaded_media(dest, f.filename)
        saved.append({"path": str(dest), "name": f.filename, "ref": info["ref"] if info else "",
                      "url": info["url"] if info else "", "size": info["size"] if info else 0})
    return {"files": saved}


class PublishExtractCoverIn(BaseModel):
    video_path: str
    sec: float = PydanticField(default=0.0, ge=0.0, le=14400.0)


def _resolve_publish_video_path(raw_path: str) -> Path:
    from app.remix.config import VIDEO_EXTS, validate_local_media_path

    try:
        return validate_local_media_path(raw_path, allowed_exts=VIDEO_EXTS, label="视频素材")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _format_cover_frame_name(video_name: str, sec: float) -> str:
    stem = (Path(video_name).stem or "video").strip()[:48]
    total_tenths = max(0, int(round(float(sec or 0.0) * 10)))
    mins, rem_tenths = divmod(total_tenths, 600)
    secs, tenths = divmod(rem_tenths, 10)
    return f"{stem}-cover-{mins:02d}m{secs:02d}.{tenths}s.jpg"


@router.get("/api/publish/video-info")
async def get_publish_video_info(path: str = Query(..., min_length=1)):
    """探测待发布本地视频的时长、分辨率与帧率，供前端时间线选帧使用。"""
    from app.remix.probe import MediaProbeError, probe_video_info

    src = _resolve_publish_video_path(path)
    try:
        info = await run_in_io_pool(probe_video_info, src)
    except MediaProbeError as exc:
        raise HTTPException(400, str(exc)) from None
    return {
        "name": src.name,
        "duration": float(info.get("duration") or 0.0),
        "width": int(info.get("width") or 0),
        "height": int(info.get("height") or 0),
        "fps": float(info.get("fps") or 30.0),
        "video_codec": str(info.get("video_codec") or ""),
    }


@router.api_route("/api/publish/video-stream", methods=["GET", "HEAD"])
async def stream_publish_video(path: str = Query(..., min_length=1)):
    """按受信任媒体目录白名单内联流式读取待发布视频（自动支持 HTTP Range 拖拽预览）。"""
    src = _resolve_publish_video_path(path)
    return FileResponse(
        src,
        filename=src.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/api/publish/video-frame")
async def get_publish_video_frame(
    path: str = Query(..., min_length=1),
    sec: float = Query(default=0.0, ge=0.0, le=14400.0),
    max_side: int = Query(default=720, ge=160, le=1920),
):
    """使用内置 FFmpeg 抽取指定秒数的预览帧（兼容浏览器原生不支持的视频编码）。"""
    from app.remix.probe import MediaProbeError, extract_video_frame_jpg

    src = _resolve_publish_video_path(path)
    try:
        jpg_path = await run_in_io_pool(
            extract_video_frame_jpg,
            src,
            sec=sec,
            max_side=max_side,
            cache_dir=(UPLOAD_DIR / ".frame-cache").resolve(),
        )
    except MediaProbeError as exc:
        raise HTTPException(400, str(exc)) from None
    return FileResponse(
        jpg_path,
        media_type="image/jpeg",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post("/api/publish/extract-cover")
async def extract_publish_cover(body: PublishExtractCoverIn):
    """从待发布视频指定时间点截取高清 JPG 封面并落盘到 uploads 目录。"""
    from app.remix.probe import MediaProbeError, extract_video_frame_jpg

    src = _resolve_publish_video_path(body.video_path)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        cached_jpg = await run_in_io_pool(
            extract_video_frame_jpg,
            src,
            sec=body.sec,
            max_side=1920,
            cache_dir=(UPLOAD_DIR / ".frame-cache").resolve(),
        )
    except MediaProbeError as exc:
        raise HTTPException(400, str(exc)) from None
    dest = UPLOAD_DIR / f"{_uuid.uuid4().hex}.jpg"
    await run_in_io_pool(shutil.copyfile, cached_jpg, dest)
    frame_name = _format_cover_frame_name(src.name, body.sec)
    info = media_library.uploaded_media(dest, frame_name)
    return {
        "path": str(dest),
        "name": frame_name,
        "ref": info["ref"] if info else "",
        "url": info["url"] if info else "",
        "size": info["size"] if info else 0,
        "sec": round(float(body.sec or 0.0), 2),
    }


class PublishIn(BaseModel):
    account_id: int
    media_type: str = "images"            # images | video
    title: str = ""
    desc: str = ""
    topics: str = ""
    location: str = ""                    # 视频号:位置 POI(可选)
    media_paths: list[str] = []
    cover_path: str = ""                  # 可选自定义封面本地图片路径
    publish_action: str = "publish"       # publish(直接发布) | draft(暂存到平台草稿箱)
    save_as_draft: bool = False           # True=先存为 CreatorHub 本地草稿(不自动入队执行)
    visibility: str = "public"            # 抖音:public | friends | private
    allow_save: bool = True               # 抖音:是否允许他人保存
    allow_comment: bool = True             # TikTok / B站:允许评论
    allow_duet: bool = True                # TikTok:允许 Duet
    allow_stitch: bool = True              # TikTok:允许 Stitch
    bili_options: dict[str, Any] = PydanticField(default_factory=dict)  # B站投稿扩展参数
    ig_options: dict[str, Any] = PydanticField(default_factory=dict)    # Instagram 发布扩展参数(post_kind/share_to_feed 等)
    tw_options: dict[str, Any] = PydanticField(default_factory=dict)    # Twitter 发布扩展参数(reply_permission/first_comment/long_text 等)
    fb_options: dict[str, Any] = PydanticField(default_factory=dict)    # Facebook 发布扩展参数(target_type/page_id/group_url/privacy/first_comment 等)
    yt_options: dict[str, Any] = PydanticField(default_factory=dict)    # YouTube Studio 发布扩展参数(channel_name/post_kind/visibility/made_for_kids/tags/playlists/thumbnail_path/premiere/first_comment 等)
    channels_options: dict[str, Any] = PydanticField(default_factory=dict)  # 视频号发布扩展参数(合集/剧集/小程序/公众号链接/活动/原创/视频标注等)
    scheduled_at: str | None = None       # ISO 带偏移；无偏移按账号时区，空=尽快发


class PublishUpdate(BaseModel):
    account_id: int | None = None
    media_type: str | None = None
    media_paths: list[str] | None = None
    cover_path: str | None = None
    publish_action: str | None = None
    keep_draft: bool | None = None        # True=保存为/保持 CreatorHub 本地草稿；False/None=入队(pending)
    retry_failed: bool = False
    title: str | None = None
    desc: str | None = None
    topics: str | None = None
    location: str | None = None
    visibility: str | None = None
    allow_save: bool | None = None
    allow_comment: bool | None = None
    allow_duet: bool | None = None
    allow_stitch: bool | None = None
    bili_options: dict[str, Any] | None = None
    ig_options: dict[str, Any] | None = None
    tw_options: dict[str, Any] | None = None
    fb_options: dict[str, Any] | None = None
    yt_options: dict[str, Any] | None = None
    channels_options: dict[str, Any] | None = None
    scheduled_at: str | None = None


_COVER_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})


def _norm_publish_action(raw: str | None) -> str:
    val = str(raw or "publish").strip().lower()
    if val not in ("publish", "draft"):
        raise HTTPException(422, "publish_action 须为 publish（正式发布）或 draft（暂存到平台草稿箱）")
    return val


def _validate_cover_path(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_file():
        raise HTTPException(422, f"自定义封面文件不存在: {text}")
    try:
        if path.stat().st_size <= 0:
            raise HTTPException(422, f"自定义封面文件为空: {path.name}")
    except OSError as exc:
        raise HTTPException(400, f"无法读取自定义封面文件: {path.name}") from exc
    if path.suffix.lower() not in _COVER_EXTS:
        raise HTTPException(422, f"自定义封面仅支持 JPG / PNG / WEBP 图片格式: {path.suffix or path.name}")
    return str(path)


def _resolve_task_cover_path(
    platform: str,
    cover_path: str | None,
    bili_options: dict[str, Any] | None = None,
    yt_options: dict[str, Any] | None = None,
) -> str:
    candidate = str(cover_path or "").strip()
    if not candidate and platform == "youtube" and isinstance(yt_options, dict):
        candidate = str(yt_options.get("thumbnail_path") or "").strip()
    if not candidate and platform == "bilibili" and isinstance(bili_options, dict):
        candidate = str(bili_options.get("cover") or "").strip()
    return _validate_cover_path(candidate)


def _validate_publish_media_for_platform(
    platform: str,
    media_type: str,
    media_paths: list[str],
    *,
    title: str = "",
    desc: str = "",
    allow_empty_for_draft: bool = False,
) -> list[str]:
    clean_raw = [p for p in (media_paths or []) if str(p or "").strip()]
    if allow_empty_for_draft and not clean_raw:
        return []
    if platform in ("xhs", "rednote"):
        from app.platforms.xhs.media import validate_publish_files
        try:
            return validate_publish_files(media_type, clean_raw)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    paths = _validate_non_xhs_publish_files(platform, media_type, clean_raw)
    if platform == "twitter" and not paths and not (title.strip() or desc.strip()):
        raise HTTPException(400, "Twitter 纯文本发布请至少填写推文内容，或上传 1~4 张图片 / 1 个视频")
    if platform == "facebook" and not paths and not (title.strip() or desc.strip()):
        raise HTTPException(400, "Facebook 纯文本发布请至少填写正文内容，或上传 1~20 张图片 / 1 个视频")
    return paths


def _publish_dict(t: PublishTask) -> dict:
    result_url = t.result_url or ""
    if t.platform == "kuaishou" and t.status == "done":
        try:
            result_path = urlsplit(result_url).path.lower()
        except (TypeError, ValueError):
            result_path = ""
        # 旧任务把发布表单地址存成结果地址；列表输出时即时修正，历史记录
        # 无需重新发布即可打开真正的作品管理页。
        if not result_url or "/article/publish/" in result_path:
            result_url = KS_MANAGE_URL
    elif t.platform == "bilibili" and t.status == "done" and not result_url:
        result_url = BILI_MANAGE_URL
    try:
        bili_opts = json.loads(getattr(t, "bili_options_json", "{}") or "{}")
    except Exception:
        bili_opts = {}
    try:
        ig_opts = json.loads(getattr(t, "ig_options_json", "{}") or "{}")
    except Exception:
        ig_opts = {}
    try:
        tw_opts = json.loads(getattr(t, "tw_options_json", "{}") or "{}")
    except Exception:
        tw_opts = {}
    try:
        fb_opts = json.loads(getattr(t, "fb_options_json", "{}") or "{}")
    except Exception:
        fb_opts = {}
    try:
        yt_opts = json.loads(getattr(t, "yt_options_json", "{}") or "{}")
    except Exception:
        yt_opts = {}
    try:
        raw_channels_opts = json.loads(getattr(t, "channels_options_json", "{}") or "{}")
    except Exception:
        raw_channels_opts = {}
    channels_opts = (
        normalize_channels_options(raw_channels_opts)
        if t.platform == "shipinhao"
        else (raw_channels_opts if isinstance(raw_channels_opts, dict) else {})
    )
    cover_path = str(getattr(t, "cover_path", "") or "").strip()
    if not cover_path and t.platform == "youtube" and isinstance(yt_opts, dict):
        cover_path = str(yt_opts.get("thumbnail_path") or "").strip()
    elif not cover_path and t.platform == "bilibili" and isinstance(bili_opts, dict):
        cover_path = str(bili_opts.get("cover") or "").strip()
    publish_action = str(getattr(t, "publish_action", "publish") or "publish").strip().lower()
    if publish_action not in ("publish", "draft"):
        publish_action = "publish"
    has_cover = bool(cover_path and Path(cover_path).is_file())
    return {
        "id": t.id, "platform": t.platform, "account_id": t.account_id,
        "media_type": t.media_type, "title": t.title, "desc": t.desc,
        "topics": t.topics, "location": t.location,
        "cover_path": cover_path,
        "has_cover": has_cover,
        "cover_name": Path(cover_path).name if cover_path else "",
        "cover_url": f"/api/publish/{t.id}/cover" if (has_cover and t.id is not None) else "",
        "publish_action": publish_action,
        "status": t.status, "result_url": result_url,
        "visibility": t.visibility, "allow_save": t.allow_save,
        "visibility_options": VISIBILITIES.get(t.platform, ()),
        "allow_comment": t.allow_comment, "allow_duet": t.allow_duet,
        "allow_stitch": t.allow_stitch,
        "bili_options": bili_opts if isinstance(bili_opts, dict) else {},
        "ig_options": ig_opts if isinstance(ig_opts, dict) else {},
        "tw_options": tw_opts if isinstance(tw_opts, dict) else {},
        "fb_options": fb_opts if isinstance(fb_opts, dict) else {},
        "yt_options": yt_opts if isinstance(yt_opts, dict) else {},
        "channels_options": channels_opts if isinstance(channels_opts, dict) else {},
        "error": t.error, "live_stage": app_runtime.engine.get_publish_stage(t.id) if (app_runtime.engine and hasattr(app_runtime.engine, "get_publish_stage")) else "",
        "media_count": len(json.loads(t.media_json or "[]")),
        "source_platform": t.source_platform, "source_content_id": t.source_content_id,
        "scheduled_at": (utc_iso(t.scheduled_at) if t.scheduled_at_is_utc
                         else t.scheduled_at.isoformat() if t.scheduled_at else None),
        "schedule_needs_confirmation": bool(t.scheduled_at and not t.scheduled_at_is_utc),
        "next_allowed_at": utc_iso(t.next_allowed_at),
        "blocked_reason": t.blocked_reason,
        "blocked_signal": getattr(t, "blocked_signal", "") or "",
        "created_at": utc_iso(t.created_at),
    }


@router.get("/api/publish/{tid}/cover")
async def get_publish_cover(tid: int):
    """返回指定发布任务的自定义封面本地图片（仅限数据库记录路径）。"""
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if not t:
            raise HTTPException(404, "发布任务不存在")
        raw = str(getattr(t, "cover_path", "") or "").strip()
        if not raw and t.platform == "youtube":
            try:
                raw = str((json.loads(t.yt_options_json or "{}") or {}).get("thumbnail_path") or "").strip()
            except Exception:
                raw = ""
        elif not raw and t.platform == "bilibili":
            try:
                raw = str((json.loads(t.bili_options_json or "{}") or {}).get("cover") or "").strip()
            except Exception:
                raw = ""
    if not raw:
        raise HTTPException(404, "该任务未设置自定义封面")
    p = Path(raw).expanduser()
    if not p.is_file() or p.suffix.lower() not in _COVER_EXTS:
        raise HTTPException(404, "自定义封面文件不存在")
    return FileResponse(p, filename=p.name, content_disposition_type="inline")


@router.get("/api/publish")
async def list_publish(platform: str | None = None):
    with get_session() as s:
        q = select(PublishTask).where(PublishTask.archived == False)  # noqa: E712
        if platform:
            q = q.where(PublishTask.platform == platform)
        rows = s.exec(q.order_by(PublishTask.id.desc())).all()
        return [_publish_dict(t) for t in rows]


def _publish_title_cap(platform: str) -> int:
    return {"douyin": 30, "shipinhao": 16, "bilibili": 80, "instagram": 2200, "twitter": 4000, "facebook": 5000, "youtube": 100}.get(str(platform or "").lower(), 20)


def _validate_non_xhs_publish_files(platform: str, media_type: str,
                                    media_paths: list[str]) -> list[str]:
    paths: list[str] = []
    for raw in media_paths:
        path = Path(raw)
        if path.is_file():
            try:
                if path.stat().st_size <= 0:
                    raise HTTPException(422, f"媒体文件为空，无法发布: {path.name}")
            except OSError as exc:
                raise HTTPException(400, f"无法读取媒体文件: {path.name}") from exc
            paths.append(raw)
    if platform == "twitter":
        checked, tw_err = validate_twitter_publish_files(media_type, paths)
        if tw_err:
            raise HTTPException(422, tw_err)
        return [str(p) for p in checked]
    if platform == "facebook":
        checked, fb_err = validate_facebook_publish_files(media_type, paths)
        if fb_err:
            raise HTTPException(422, fb_err)
        return [str(p) for p in checked]
    if platform == "youtube":
        checked, yt_thumb, yt_err = validate_youtube_publish_files(media_type, paths)
        if yt_err:
            raise HTTPException(422, yt_err)
        out_paths = [str(p) for p in checked]
        if yt_thumb is not None:
            out_paths.append(str(yt_thumb))
        return out_paths
    if not paths:
        raise HTTPException(400, "没有可用的媒体文件,请先上传")
    if platform == "tiktok" and media_type != "video":
        raise HTTPException(422, "TikTok 网页发布当前仅支持视频")
    if platform == "instagram":
        if len(paths) > 10:
            raise HTTPException(422, "Instagram 单次发布最多支持 10 个媒体文件")
        return paths
    if media_type == "video" and not (
        len(paths) == 1 or (platform == "bilibili" and len(paths) == 2)
    ):
        label = "TikTok" if platform == "tiktok" else "视频发布"
        raise HTTPException(422, f"{label} 每个发布任务须选择一个视频")
    if media_type == "images" and len(paths) > 18:
        raise HTTPException(422, "单次图文发布最多支持 18 张图片")
    return paths


def prepare_publish(acc: DouyinAccount | None, body: PublishIn, *, now: datetime,
                    delay_minutes: int = 0, matrix: bool = False):
    """Pure preparation: both preflight and creation consume this same candidate."""
    pf = acc.platform if acc else ""
    draft = body.save_as_draft
    action = _norm_publish_action(body.publish_action)
    issues = []

    def issue(area, message, *, warn=False):
        issues.append({"area": area, "message": str(message), "level": "warn" if warn else "blocked"})

    if not acc or pf not in VISIBILITIES:
        issue("账号", "账号不存在或平台不支持")
    elif (acc.account_role or "").strip().lower() == "crawler":
        issue("账号", "仅采集账号不可发布，请更换账号")
    else:
        if acc.status != "active":
            issue("账号", "登录状态异常，请重新登录" if not draft else "入队前需重新登录", warn=draft)
        if not has_publish_session(acc):
            issue("账号", "请先完成创作者登录或授权")

    original = body.title.strip()
    title = weighted_truncate(original, 20) if pf == "rednote" else original[:_publish_title_cap(pf)]
    if title != original:
        issue("文案", f"标题将截短为「{title}」", warn=True)
    if pf == "twitter":
        from app.platforms.twitter.formatter import build_tweet_caption
        full = build_tweet_caption(title, body.desc, body.topics, limit=100000)
        if full != build_tweet_caption(title, body.desc, body.topics, long_text=bool(body.tw_options.get("long_text"))):
            issue("文案", "标题、正文与话题合并后超长，推文会被截短", warn=True)
    try:
        check_visibility(pf, body.visibility, body)
    except ValueError as exc:
        issue("可见范围", exc)

    channels_opts = {}
    if pf == "shipinhao":
        channels_opts, err = validate_channels_options(
            body.channels_options, media_type=body.media_type, allow_incomplete_for_draft=draft,
        )
        if err:
            issue("挂载", err)

    bili_opts, yt_opts, fb_opts = dict(body.bili_options), dict(body.yt_options), dict(body.fb_options)
    if pf == "facebook" and fb_opts.get("privacy") in ("only_me", "self"):
        fb_opts["privacy"] = "private"
    cover = ""
    try:
        cover = _resolve_task_cover_path(pf, body.cover_path, bili_opts, yt_opts)
        if cover and pf == "youtube":
            yt_opts["thumbnail_path"] = cover
        elif cover and pf == "bilibili":
            bili_opts["cover"] = cover
    except (HTTPException, OSError, ValueError) as exc:
        issue("封面", exc.detail if isinstance(exc, HTTPException) else exc)

    paths = [p.strip() for p in body.media_paths if p.strip()]
    limit = {"twitter": 4, "instagram": 10, "facebook": 20}.get(pf)
    if matrix and body.media_type == "images" and limit and len(paths) > limit:
        issue("素材", f"共 {len(paths)} 张，仅使用前 {limit} 张", warn=True)
        paths = paths[:limit]
    if body.media_type not in {"images", "video"}:
        issue("素材", "请指定图片或视频")
    elif not paths and draft:
        if not (title or body.desc.strip() or cover):
            issue("文案", "本地草稿至少需要标题、正文、封面或素材")
        elif pf not in {"twitter", "facebook"}:
            issue("素材", "可存本地草稿，入队前需补充素材", warn=True)
    elif not paths and pf not in {"twitter", "facebook"}:
        issue("素材", "请添加一个视频" if pf in {"tiktok", "youtube"} else "请添加素材，或改存本地草稿")
    elif pf in {"tiktok", "youtube"} and body.media_type != "video":
        issue("素材", "该平台仅支持单个视频，请切换素材类型")
    elif not paths and not (title or body.desc.strip()):
        issue("文案", "纯文本发布请填写标题或正文")
    else:
        try:
            for i, raw in enumerate(paths):
                file = Path(raw)
                if not file.is_file():
                    raise ValueError(f"第 {i + 1} 个文件不存在，请重新选择")
                ext = file.suffix.lower()
                allowed = media_library.IMAGE_EXTS if body.media_type == "images" else media_library.VIDEO_EXTS
                if pf == "instagram":
                    # 轮播可混排图片和视频；单项 Reels/图片仍按所选类型检查。
                    allowed = (IG_IMAGE_EXTS | IG_VIDEO_EXTS if len(paths) > 1 else
                               IG_IMAGE_EXTS if body.media_type == "images" else IG_VIDEO_EXTS)
                elif body.media_type == "video" and i == 1 and pf in {"bilibili", "youtube"}:
                    allowed = _COVER_EXTS
                if ext not in allowed and not (ext == ".gif" and pf in {"twitter", "facebook"}):
                    raise ValueError(f"第 {i + 1} 个文件与所选素材类型不匹配")
            paths = _validate_publish_media_for_platform(
                pf, body.media_type, paths, title=title, desc=body.desc, allow_empty_for_draft=draft,
            )
        except (HTTPException, OSError, ValueError) as exc:
            issue("素材", exc.detail if isinstance(exc, HTTPException) else exc)

    zone = (acc.timezone_id if acc else "") or "Asia/Shanghai"
    when = None
    try:
        base = metadata_service._parse_when(body.scheduled_at, zone)
        when = (base or now) + timedelta(minutes=delay_minutes) if delay_minutes else base
        if when and when <= now:
            issue("排期", "预约时间已过，请重新选择时间或清空预约", warn=draft)
    except (HTTPException, ValueError, OverflowError) as exc:
        issue("排期", exc.detail if isinstance(exc, HTTPException) else exc)

    blocked = any(it["level"] == "blocked" for it in issues)
    report = {
        "account_id": body.account_id, "platform": pf,
        "name": (acc.alias or acc.nickname or "") if acc else "",
        "status": "blocked" if blocked else "warn" if issues else "ok",
        "mode": "local" if draft else action, "issues": issues,
        "title": title, "visibility": body.visibility, "media_type": body.media_type,
        "platform_default_visibility": uses_default_visibility(pf, body),
        "media_count": len(paths), "has_cover": bool(cover),
        "scheduled_at": None if blocked else utc_iso(when),
        "timezone": zone, "delay_minutes": delay_minutes,
        "relative": not bool(body.scheduled_at),
    }
    if blocked:
        return report, None
    return report, PublishTask(
        platform=pf, account_id=body.account_id, media_type=body.media_type,
        title=title, desc=body.desc, topics=body.topics.strip(), location=body.location.strip()[:60],
        cover_path=cover, publish_action=action, status="draft" if draft else "pending",
        visibility=body.visibility, allow_save=body.allow_save, allow_comment=body.allow_comment,
        allow_duet=body.allow_duet, allow_stitch=body.allow_stitch,
        bili_options_json=json.dumps(bili_opts, ensure_ascii=False),
        ig_options_json=json.dumps(body.ig_options, ensure_ascii=False),
        tw_options_json=json.dumps(body.tw_options, ensure_ascii=False),
        fb_options_json=json.dumps(fb_opts, ensure_ascii=False),
        yt_options_json=json.dumps(yt_opts, ensure_ascii=False),
        channels_options_json=json.dumps(channels_opts, ensure_ascii=False),
        media_json=json.dumps(paths), scheduled_at=when, scheduled_at_is_utc=True,
    )


def preflight_report(rows, warnings=()):
    return {
        "rows": rows, "warnings": list(dict.fromkeys(warnings)), "visibility_options": VISIBILITIES,
        "ok": bool(rows) and all(r["status"] != "blocked" for r in rows),
    }


def block_reason(row):
    return "；".join(it["message"] for it in row["issues"] if it["level"] == "blocked")


@router.post("/api/publish/preflight")
def preflight_single(body: PublishIn):
    with get_session() as s:
        row, task = prepare_publish(s.get(DouyinAccount, body.account_id), body, now=datetime.utcnow())
        report = preflight_report([row])
        media_library.warn_reused_media(s, report, [task])
        return report


@router.post("/api/publish")
async def add_publish(body: PublishIn, request: Request = None):
    with get_session() as s:
        def create():
            row, task = prepare_publish(s.get(DouyinAccount, body.account_id), body, now=datetime.utcnow())
            if task is None:
                raise HTTPException(422, block_reason(row))
            s.add(task)
            s.flush()
            return _publish_dict(task)
        payload, _ = submit_once(s, request=request, scope="publish", body=body, create=create)
        return payload


_PUBLISH_JSON_FIELDS = {
    "media_paths": "media_json",
    "bili_options": "bili_options_json",
    "ig_options": "ig_options_json",
    "tw_options": "tw_options_json",
    "fb_options": "fb_options_json",
    "yt_options": "yt_options_json",
    "channels_options": "channels_options_json",
}


def _prepare_saved_publish(session, task: PublishTask, edit: PublishUpdate | None = None, *,
                           run_now: bool = False) -> PublishTask:
    """在原任务快照上合并编辑，复用新建预检；校验通过前不修改数据库记录。"""
    changes = edit.model_dump(exclude_none=True, include=set(PublishIn.model_fields)) if edit else {}
    fields = edit.model_fields_set if edit else set()
    account_id = changes.get("account_id", task.account_id)
    account = session.get(DouyinAccount, account_id) if account_id else None
    if not account or account.platform != task.platform:
        raise HTTPException(400, "发布账号不存在或与任务平台不匹配")
    if task.scheduled_at and not task.scheduled_at_is_utc and "scheduled_at" not in fields:
        raise HTTPException(422, "请先编辑并确认预约时区，或明确清空预约时间")

    values = {name: getattr(task, name) for name in PublishIn.model_fields
              if name in PublishTask.model_fields and name != "scheduled_at"}
    try:
        for name, column in _PUBLISH_JSON_FIELDS.items():
            if name not in changes:
                values[name] = json.loads(getattr(task, column) or ("[]" if name == "media_paths" else "{}"))
        values.update(changes)
        values["save_as_draft"] = bool(edit and edit.keep_draft)
        values["scheduled_at"] = None if run_now else utc_iso(task.scheduled_at)
        if "scheduled_at" in fields:
            values["scheduled_at"] = edit.scheduled_at
        if "cover_path" in fields:
            values["cover_path"] = edit.cover_path or ""
        body = PublishIn.model_validate(values)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "原任务的素材或发布参数不完整，请编辑后再试") from exc

    # 显式移除封面时，同时清理旧扩展字段，避免解析时又从扩展参数恢复封面。
    cover_keys = {"youtube": ("yt_options", "thumbnail_path"), "bilibili": ("bili_options", "cover")}
    if task.platform in cover_keys:
        option, key = cover_keys[task.platform]
        opts = getattr(body, option)
        if "cover_path" in fields:
            opts[key] = body.cover_path
        elif option in changes and key in opts:
            body.cover_path = str(opts[key] or "")
    row, candidate = prepare_publish(account, body, now=datetime.utcnow())
    if candidate is None:
        raise HTTPException(422, block_reason(row))
    return candidate


@router.put("/api/publish/{tid}")
async def update_publish(tid: int, body: PublishUpdate):
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if not t or t.archived:
            raise HTTPException(404)
        if body.retry_failed and t.status != "failed":
            raise HTTPException(409, "任务状态已变化，请刷新后再处理")
        if t.status not in ("draft", "pending", "failed", "canceled"):
            raise HTTPException(400, f"任务状态为 {t.status},不可编辑")
        candidate = _prepare_saved_publish(s, t, body)
        # 只写回本次实际编辑的字段，保留来源、旧文案和未展示的权限设置。
        for name in body.model_fields_set & PublishIn.model_fields.keys():
            if getattr(body, name) is None and name not in {"scheduled_at", "cover_path"}:
                continue
            column = _PUBLISH_JSON_FIELDS.get(name, name)
            setattr(t, column, getattr(candidate, column))
        if "scheduled_at" in body.model_fields_set:
            t.scheduled_at_is_utc = True
        if t.platform in {"youtube", "bilibili"}:
            option = "yt_options" if t.platform == "youtube" else "bili_options"
            if "cover_path" in body.model_fields_set or getattr(body, option) is not None:
                t.cover_path = candidate.cover_path
                column = _PUBLISH_JSON_FIELDS[option]
                setattr(t, column, getattr(candidate, column))
        if candidate.status == "draft" or t.status != "pending":
            t.status = candidate.status
            t.error = ""
        if t.status == "draft":
            t.blocked_reason = ""
            t.blocked_signal = ""
            t.next_allowed_at = None
        s.add(t); s.commit(); s.refresh(t)
        out = _publish_dict(t)
    progress_hub.remove(f"publish:{tid}")
    return out


@router.post("/api/publish/{tid}/enqueue")
async def enqueue_publish_draft(tid: int):
    """将本地草稿（或失败/取消任务）一键转为 pending 加入自动发布/推送队列。"""
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if not t or t.archived:
            raise HTTPException(404, "发布任务不存在")
        if t.status not in ("draft", "failed", "canceled"):
            raise HTTPException(400, f"任务状态为 {t.status}，无法重新入队")
        _prepare_saved_publish(s, t)
        t.status = "pending"
        t.error = ""
        t.blocked_reason = ""
        t.blocked_signal = ""
        t.next_allowed_at = None
        s.add(t); s.commit(); s.refresh(t)
        out = _publish_dict(t)
    progress_hub.remove(f"publish:{tid}")
    if app_runtime.engine and hasattr(app_runtime.engine, "nudge_publish_queue"):
        app_runtime.engine.nudge_publish_queue()
    return out


@router.post("/api/publish/{tid}/run-now")
async def run_publish(tid: int, close_open_browser: bool = False, async_mode: bool = False):
    if not app_runtime.engine:
        raise HTTPException(503, "引擎未就绪")
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if not t or t.archived:
            return {"ok": False, "error": "任务不存在"}
        if t.status in ("draft", "pending", "failed"):
            try:
                _prepare_saved_publish(s, t, run_now=True)
            except HTTPException as exc:
                return {"ok": False, "error": str(exc.detail)}
        if t.status == "draft":
            t.status = "pending"
            t.error = ""
            s.add(t); s.commit()
    if not async_mode:
        return await app_runtime.engine.publish_task(
            tid, close_open_browser=close_open_browser
        )
    if tid in getattr(app_runtime.engine, "_publishing", set()):
        return {"ok": True, "queued": True, "already_running": True, "task_id": tid}
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if not t:
            return {"ok": False, "error": "任务不存在"}
        if t.status not in ("pending", "failed"):
            return {"ok": False, "error": f"任务状态为 {t.status}"}
        account_id = t.account_id
        platform = t.platform
        title = t.title or (t.desc or "")[:40] or f"发布任务 #{tid}"
        acc = s.get(DouyinAccount, account_id) if account_id else None
        api_only = app_runtime.engine._publish_is_api_only(
            platform, acc, publish_action=getattr(t, "publish_action", "publish")
        )
    if not api_only and await login_sessions_service.has_active_open_browser(account_id):
        if not close_open_browser:
            app_runtime.engine._mark_publish_open_browser_blocked(tid, account_id, platform, log_once=False)
            return {
                "ok": False,
                "deferred": True,
                "blocked_by": "open_browser",
                "account_id": account_id,
                "error": "该账号手动浏览器窗口仍开着，请先关闭窗口后再发布",
            }
    pub_sem = (
        getattr(app_runtime.engine, "_api_publish_sem", app_runtime.engine._publish_sem)
        if api_only
        else app_runtime.engine._publish_sem
    )
    if pub_sem.locked():
        return {
            "ok": False,
            "deferred": True,
            "blocked_by": "publish_busy",
            "account_id": account_id,
            "error": "当前已有另一条发布任务正在执行，请等待完成后再试",
        }
    progress_hub.upsert(
        f"publish:{tid}",
        immediate=True,
        category="publish",
        title=title[:120],
        platform=platform,
        account_id=account_id,
        source_tab="publish",
        status="queued",
        phase="queued",
        phase_label="正在启动发布任务",
        determinate=False,
        extra={"task_id": tid},
    )
    bg = asyncio.create_task(
        app_runtime.engine.publish_task(tid, close_open_browser=close_open_browser)
    )
    app_runtime._background_tasks.add(bg)
    bg.add_done_callback(lambda completed: app_runtime._background_tasks.discard(completed))
    return {"ok": True, "queued": True, "async": True, "task_id": tid}


_VALID_PUBLISH_PLATFORMS = {
    "xhs", "rednote", "kuaishou", "douyin", "shipinhao",
    "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube",
}
_PROTECTED_PUBLISH_STATUSES = {"publishing", "uncertain"}
_PUBLISH_CLEAR_SCOPES = {
    "failed_canceled": ("failed", "canceled"),
    "done": ("done",),
    "finished": ("done", "failed", "canceled"),
    "draft": ("draft",),
    "all": ("draft", "pending", "failed", "done", "canceled"),
}


def _clean_publish_task_row(s, t: PublishTask) -> str:
    """安全清理单条发布任务：
    - publishing / uncertain 始终跳过保护；
    - done 归档隐藏（不物理删），确保当日/每小时发布风控限额准确；
    - 其余未完成状态物理删除。
    """
    if t.status in _PROTECTED_PUBLISH_STATUSES:
        return "skipped"
    if t.archived:
        return "already"
    if t.status == "done":
        t.archived = True
        s.add(t)
        return "archived"
    s.delete(t)
    return "removed"


class PublishBatchDeleteIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list, max_length=1000)


class PublishClearIn(BaseModel):
    platform: str = ""                 # 空字符串表示全平台（仅全局视图显式传入）
    scope: str = "finished"            # failed_canceled | done | finished | draft | all


@router.delete("/api/publish/{tid}")
async def del_publish(tid: int):
    outcome = "missing"
    with get_session() as s:
        t = s.get(PublishTask, tid)
        if t:
            if t.status in _PROTECTED_PUBLISH_STATUSES:
                raise HTTPException(409, "任务正在执行或结果待核对，请先确认平台结果")
            outcome = _clean_publish_task_row(s, t)
            s.commit()
    if outcome in {"archived", "removed", "missing"}:
        progress_hub.remove(f"publish:{tid}")
    return {"ok": True, "outcome": outcome}


@router.post("/api/publish/batch-delete")
async def batch_del_publish(body: PublishBatchDeleteIn):
    """批量清理选中的发布任务，自动跳过执行中与结果待确认任务。"""
    ids = list(dict.fromkeys(int(i) for i in (body.ids or []) if int(i) > 0))
    if not ids:
        raise HTTPException(422, "请先选择要清理的发布记录")
    archived = removed = 0
    cleaned_ids: list[int] = []
    skipped_ids: list[int] = []
    with get_session() as s:
        rows = s.exec(select(PublishTask).where(PublishTask.id.in_(ids))).all()
        for t in rows:
            tid = t.id
            outcome = _clean_publish_task_row(s, t)
            if outcome == "archived":
                archived += 1
                if tid is not None:
                    cleaned_ids.append(tid)
            elif outcome == "removed":
                removed += 1
                if tid is not None:
                    cleaned_ids.append(tid)
            elif outcome == "skipped" and tid is not None:
                skipped_ids.append(tid)
        s.commit()
    for tid in cleaned_ids:
        progress_hub.remove(f"publish:{tid}")
    return {
        "ok": True,
        "deleted": archived + removed,
        "archived": archived,
        "removed": removed,
        "skipped": len(skipped_ids),
        "skipped_ids": skipped_ids,
    }


@router.post("/api/publish/clear")
async def clear_publish_tasks(body: PublishClearIn):
    """按平台与状态范围一键清理发布记录；自动跳过 publishing / uncertain。"""
    platform = str(body.platform or "").strip().lower()
    if platform == "all":
        platform = ""
    if platform and platform not in _VALID_PUBLISH_PLATFORMS:
        raise HTTPException(422, "平台参数无效")
    statuses = _PUBLISH_CLEAR_SCOPES.get(str(body.scope or "").strip().lower())
    if not statuses:
        raise HTTPException(422, "清理范围无效，仅支持 failed_canceled / done / finished / draft / all")
    archived = removed = protected = 0
    cleaned_ids: list[int] = []
    with get_session() as s:
        base_q = select(PublishTask).where(PublishTask.archived == False)  # noqa: E712
        if platform:
            base_q = base_q.where(PublishTask.platform == platform)
        rows = s.exec(base_q.where(PublishTask.status.in_(statuses))).all()
        for t in rows:
            tid = t.id
            outcome = _clean_publish_task_row(s, t)
            if outcome == "archived":
                archived += 1
                if tid is not None:
                    cleaned_ids.append(tid)
            elif outcome == "removed":
                removed += 1
                if tid is not None:
                    cleaned_ids.append(tid)
        prot_q = select(func.count(PublishTask.id)).where(
            PublishTask.archived == False,  # noqa: E712
            PublishTask.status.in_(tuple(_PROTECTED_PUBLISH_STATUSES)),
        )
        if platform:
            prot_q = prot_q.where(PublishTask.platform == platform)
        protected = int(s.exec(prot_q).one() or 0)
        s.commit()
    for tid in cleaned_ids:
        progress_hub.remove(f"publish:{tid}")
    return {
        "ok": True,
        "platform": platform or "all",
        "scope": body.scope,
        "cleared": archived + removed,
        "archived": archived,
        "removed": removed,
        "skipped_protected": protected,
    }
