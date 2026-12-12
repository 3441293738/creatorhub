"""视频二创异步任务编排器（独立转码并发隔离、磁盘空间守卫、实时 SSE 进度推送、即时子进程取消与重启中断恢复）。"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import functools
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import Any, Callable

from sqlmodel import select

from app import runtime as app_runtime
from app.agent.privacy import redact
from app.db import get_session
from app.models import ContentTranscript, RemixJob, RemixProject
from app.progress_hub import progress_hub, run_in_media_pool
from app.scheduling import utc_iso
from app.transcript.media_prep import (
    compute_media_sha256,
    expand_coarse_segments,
    extract_and_slice_audio,
    resolve_source_context,
)

from .compilers import (
    CarouselCompiler,
    CompileContext,
    CompileResult,
    FFmpegVideoCompiler,
    JianyingDraftCompiler,
    MatrixVariantCompiler,
    RemixCanceledError,
    RemixCompileError,
)
from .compilers.base import SynthesizedVoiceClip
from .config import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    _group_transcript_segments_into_scenes,
    build_initial_spec,
    find_recipe,
    get_remix_settings,
    validate_local_media_path,
)
from .probe import extract_video_frame_jpg, probe_video_info
from .schema import RemixSpec, VariantPolicySpec

log = logging.getLogger("creatorhub.remix")

ACTIVE_REMIX_JOB_STATUSES = frozenset({"queued", "preparing", "synthesizing", "rendering"})

_remix_pool_lock = threading.Lock()
_remix_executor: ThreadPoolExecutor | None = None
_sem_lock = threading.Lock()
_render_sem: asyncio.Semaphore | None = None
_render_sem_cap: int = 0
_active_contexts: dict[int, CompileContext] = {}
_cancel_events: dict[int, threading.Event] = {}


def _get_remix_executor() -> ThreadPoolExecutor:
    global _remix_executor
    with _remix_pool_lock:
        if _remix_executor is None:
            _remix_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ch-remix")
        return _remix_executor


async def run_in_remix_pool(func: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs) if kwargs else functools.partial(func, *args)
    return await loop.run_in_executor(_get_remix_executor(), call)


def _get_render_semaphore(cap: int) -> asyncio.Semaphore:
    global _render_sem, _render_sem_cap
    cap = max(1, min(2, int(cap or 1)))
    with _sem_lock:
        if _render_sem is None or _render_sem_cap != cap:
            _render_sem = asyncio.Semaphore(cap)
            _render_sem_cap = cap
        return _render_sem


def _safe_json_loads(raw: str, default: Any) -> Any:
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(default)) else default
    except Exception:
        return default


def _check_disk_space(target_dir: Path, min_free_mb: int) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    free_mb = usage.free // (1024 * 1024)
    if free_mb < max(128, int(min_free_mb or 512)):
        raise RemixCompileError(
            f"目标磁盘剩余空间不足（当前仅剩 {free_mb} MB，安全阈值 {min_free_mb} MB），请先清理缓存或磁盘空间"
        )


def serialize_project(proj: RemixProject, *, include_spec: bool = True) -> dict[str, Any]:
    spec_obj: dict[str, Any] = _safe_json_loads(proj.spec_json, {})
    scenes_raw = spec_obj.get("scenes") if isinstance(spec_obj.get("scenes"), list) else []
    has_output = bool(proj.last_output_path and Path(proj.last_output_path).exists())

    latest_job_dict: dict[str, Any] | None = None
    src_dur = 0.0
    has_transcript = False
    transcript_source = ""
    transcript_segments_count = 0
    with get_session() as session:
        latest_job = session.exec(
            select(RemixJob)
            .where(RemixJob.project_id == (proj.id or 0))
            .order_by(RemixJob.id.desc())
            .limit(1)
        ).first()
        if latest_job:
            latest_job_dict = serialize_job(latest_job)
        if include_spec:
            tr_row: ContentTranscript | None = None
            if proj.transcript_id:
                tr_row = session.get(ContentTranscript, proj.transcript_id)
            elif proj.source_id:
                tr_row = session.exec(
                    select(ContentTranscript)
                    .where(
                        ContentTranscript.source_kind == proj.source_kind,
                        ContentTranscript.source_id == proj.source_id,
                        ContentTranscript.status == "done",
                    )
                    .order_by(ContentTranscript.id.desc())
                ).first()
            if tr_row and tr_row.status == "done":
                if tr_row.duration_seconds:
                    src_dur = float(tr_row.duration_seconds)
                tr_segs = _safe_json_loads(tr_row.segments_json, [])
                tr_segs_valid = [
                    s for s in tr_segs
                    if isinstance(s, dict) and str(s.get("text") or "").strip()
                ]
                tr_txt = (tr_row.raw_transcript or tr_row.polished_text or "").strip()
                transcript_segments_count = len(tr_segs_valid)
                transcript_source = str(tr_row.extract_source or "")
                has_transcript = bool(tr_segs_valid or tr_txt)

    title_norms = {
        re.sub(r"\s+", "", t).lower()
        for t in (
            proj.title or "",
            str(spec_obj.get("project_title") or ""),
            str((spec_obj.get("header_bar") or {}).get("title") or ""),
        )
        if t.strip()
    }
    meaningful_scene_texts = [
        str((s.get("narration") or {}).get("text") or "").strip()
        for s in scenes_raw
        if isinstance(s, dict)
        and s.get("enabled", True) is not False
        and str((s.get("narration") or {}).get("text") or "").strip()
        and re.sub(r"\s+", "", str((s.get("narration") or {}).get("text") or "")).lower() not in title_norms
    ]
    has_scene_dialogue = len(meaningful_scene_texts) >= 2 or sum(len(t) for t in meaningful_scene_texts) >= 18

    if include_spec and src_dur <= 0.1 and scenes_raw:
        # 从分镜最大结束秒或首源视频探测真实原片时长（供前端展示浓缩比与钩子前置位移）
        max_end = max((float((s.get("visual") or {}).get("end_sec") or 0.0) for s in scenes_raw if isinstance(s, dict)), default=0.0)
        first_src = next(
            (
                str(s.get("audio_source_path") or (s.get("visual") or {}).get("source_path") or "")
                for s in scenes_raw
                if isinstance(s, dict) and (s.get("audio_source_path") or (s.get("visual") or {}).get("source_path"))
            ),
            "",
        )
        if first_src and Path(first_src).is_file() and Path(first_src).suffix.lower() in VIDEO_EXTS:
            try:
                src_dur = float(probe_video_info(Path(first_src)).get("duration") or max_end)
            except Exception:
                src_dur = max_end
        else:
            src_dur = max_end

    data: dict[str, Any] = {
        "id": proj.id,
        "title": proj.title,
        "source_kind": proj.source_kind,
        "source_id": proj.source_id,
        "transcript_id": proj.transcript_id,
        "has_transcript": has_transcript,
        "transcript_source": transcript_source,
        "transcript_segments_count": transcript_segments_count,
        "has_scene_dialogue": has_scene_dialogue,
        "platform": proj.platform,
        "target_platform": proj.target_platform,
        "recipe_id": proj.recipe_id,
        "brand_kit_id": proj.brand_kit_id,
        "spec_hash": proj.spec_hash,
        "scenes_count": len(scenes_raw),
        "source_duration_sec": round(src_dur, 2) if src_dur > 0 else 0.0,
        "output_mode": str(spec_obj.get("output_mode") or "video"),
        "aspect": str((spec_obj.get("canvas") or {}).get("aspect") or "9:16"),
        "cover_preview_url": f"/api/remix/projects/{proj.id}/cover-preview" if proj.cover_preview_path else "",
        "source_frame_url": f"/api/remix/projects/{proj.id}/media-frame?sec=0.8",
        "source_media_url": f"/api/remix/projects/{proj.id}/source-media",
        "last_output_path": proj.last_output_path if has_output else "",
        "last_output_kind": proj.last_output_kind if has_output else "",
        "latest_job": latest_job_dict,
        "created_at": utc_iso(proj.created_at),
        "updated_at": utc_iso(proj.updated_at),
    }
    if include_spec:
        try:
            validated = RemixSpec.model_validate(spec_obj)
            data["spec"] = validated.model_dump(mode="json")
        except Exception:
            data["spec"] = spec_obj
        cg_raw = _safe_json_loads(getattr(proj, "canvas_graph_json", "{}") or "{}", {})
        data["canvas_graph"] = cg_raw if isinstance(cg_raw, dict) else {}
    return data


def serialize_job(job: RemixJob) -> dict[str, Any]:
    outputs = _safe_json_loads(job.output_paths_json, [])
    usage = _safe_json_loads(job.usage_json, {})
    has_cover = bool(job.cover_path and Path(job.cover_path).is_file())
    media_urls: list[str] = []
    if job.status == "completed" and job.job_kind in {"render_video", "render_preview", "render_carousel", "render_variants"}:
        for idx, p_str in enumerate(outputs):
            if p_str and Path(p_str).is_file():
                media_urls.append(f"/api/remix/jobs/{job.id}/media?index={idx}&t={int((job.finished_at or job.updated_at).timestamp())}")

    return {
        "id": job.id,
        "project_id": job.project_id,
        "job_kind": job.job_kind,
        "status": job.status,
        "progress_pct": round(float(job.progress_pct or 0.0), 1),
        "stage_label": job.stage_label or "",
        "output_paths": outputs,
        "media_urls": media_urls,
        "cover_path": job.cover_path if has_cover else "",
        "cover_url": f"/api/remix/jobs/{job.id}/cover" if has_cover else "",
        "duration_seconds": round(float(job.duration_seconds or 0.0), 2),
        "file_size_bytes": int(job.file_size_bytes or 0),
        "encoder_used": job.encoder_used or "",
        "usage": usage,
        "account_media_map": usage.get("account_media_map") or {},
        "account_cover_map": usage.get("account_cover_map") or {},
        "error": job.error or "",
        "created_at": utc_iso(job.created_at),
        "started_at": utc_iso(job.started_at),
        "finished_at": utc_iso(job.finished_at),
        "updated_at": utc_iso(job.updated_at),
    }


def recover_interrupted_remix_jobs() -> int:
    """服务启动时将上次未完成的二创渲染/导出任务安全标为中断，绝不自动重放付费 TTS/LLM 请求。"""
    now = datetime.utcnow()
    recovered = 0
    with get_session() as session:
        rows = session.exec(
            select(RemixJob).where(RemixJob.status.in_(tuple(ACTIVE_REMIX_JOB_STATUSES)))
        ).all()
        for row in rows:
            row.status = "failed"
            row.error = "服务重启，上次视频二创任务已安全中断，可点击一键重试"
            row.stage_label = "服务重启已中断"
            row.updated_at = now
            row.finished_at = now
            session.add(row)
            recovered += 1
        if recovered:
            session.commit()
    try:
        from .mediagen import recover_interrupted_mediagen_tasks
        recovered += recover_interrupted_mediagen_tasks()
    except Exception:
        pass
    return recovered


def _emit_remix_sse(job: RemixJob) -> None:
    progress_hub.emit_event("remix_updated", serialize_job(job))


def _push_job_progress(
    job_id: int,
    *,
    project_id: int,
    job_kind: str,
    title: str,
    platform: str,
    status: str,
    phase_label: str,
    percent: float | None = None,
    error: str = "",
    immediate: bool = False,
) -> None:
    hub_status = (
        "running"
        if status in {"preparing", "synthesizing", "rendering"}
        else status
    )
    cat = "remix_variant" if job_kind == "render_variants" else "remix"
    tab = "publish" if job_kind == "render_variants" else "remix-studio"
    progress_hub.upsert(
        f"remix:{job_id}",
        immediate=immediate,
        category=cat,
        title=(title or f"视频二创 #{job_id}")[:120],
        platform=platform,
        source_tab=tab,
        status=hub_status,
        phase=status,
        phase_label=phase_label,
        error=error,
        determinate=percent is not None,
        percent=percent,
        cancelable=hub_status in {"queued", "running"},
        extra={
            "job_id": job_id,
            "project_id": project_id,
            "job_kind": job_kind,
        },
    )


# ─────────────────── 二创工程创建与管理 ───────────────────

async def create_project_from_source(
    *,
    source_kind: str,
    source_id: int | None = None,
    local_paths: list[str] | None = None,
    transcript_id: int | None = None,
    recipe_id: str = "vertical_title_frame",
    brand_kit_id: str = "default",
    target_platform: str = "douyin",
    title_override: str = "",
    auto_direct: bool = False,
) -> dict[str, Any]:
    """从汇总预览库作品或本地媒体文件一键创建 RemixProject 工程。"""
    cfg = get_remix_settings()
    sk = (source_kind or "monitor").strip().lower()
    media_files: list[Path] = []
    src_platform = target_platform or "douyin"
    raw_title = title_override.strip()
    media_type = "video"
    duration_sec = 0.0

    if local_paths:
        for p_raw in local_paths[:18]:
            media_files.append(
                validate_local_media_path(p_raw, allowed_exts=VIDEO_EXTS | IMAGE_EXTS, cfg=cfg)
            )
        if media_files and all(f.suffix.lower() in IMAGE_EXTS for f in media_files):
            media_type = "images"
        sk = sk if sk in {"monitor", "collection", "own", "share", "local", "multi"} else "local"
    elif source_id and source_id > 0:
        ctx = await run_in_media_pool(
            resolve_source_context,
            sk,
            int(source_id),
            include_comments=False,
        )
        if not ctx.local_files:
            raise ValueError("该作品尚未下载本地视频或图集文件，请先下载到本地后再进入视频二创")
        media_files = [
            validate_local_media_path(p, allowed_exts=VIDEO_EXTS | IMAGE_EXTS, cfg=cfg)
            for p in ctx.local_files
            if p.suffix.lower() in (VIDEO_EXTS | IMAGE_EXTS)
        ]
        if not media_files:
            raise ValueError("该作品没有可用于视频二创的本地视频或图片文件")
        src_platform = ctx.platform or src_platform
        raw_title = raw_title or ctx.title or f"{src_platform} 二创素材 #{source_id}"
        media_type = "images" if ctx.media_type == "images" else "video"
        duration_sec = float(ctx.duration_seconds or 0.0)
    else:
        raise ValueError("请指定有效的来源作品或上传本地视频/图集文件")

    if media_type == "video" and media_files and duration_sec <= 0.5:
        try:
            p_info = await run_in_media_pool(probe_video_info, media_files[0])
            duration_sec = float(p_info.get("duration") or 10.0)
        except Exception:
            duration_sec = 10.0

    # 查找关联的 ContentTranscript 获取逐字稿时间轴与结构化拆解
    tr_rec: ContentTranscript | None = None
    with get_session() as session:
        if transcript_id and transcript_id > 0:
            tr_rec = session.get(ContentTranscript, int(transcript_id))
        elif source_id and source_id > 0:
            tr_rec = session.exec(
                select(ContentTranscript)
                .where(
                    ContentTranscript.source_kind == sk,
                    ContentTranscript.source_id == int(source_id),
                    ContentTranscript.status == "done",
                )
                .order_by(ContentTranscript.id.desc())
            ).first()
            if tr_rec is None and sk == "local":
                cand = session.get(ContentTranscript, int(source_id))
                if cand and cand.status == "done":
                    tr_rec = cand

    # 若本地上传视频之前已在「文案提取」或其它工程完成过转写，按文件 SHA-256 零成本自动复用逐字稿
    if tr_rec is None and media_type == "video" and media_files:
        try:
            sha_key = await run_in_media_pool(compute_media_sha256, [media_files[0]])
        except Exception:
            sha_key = ""
        if sha_key:
            with get_session() as session:
                cached_rows = session.exec(
                    select(ContentTranscript)
                    .where(
                        ContentTranscript.media_sha256 == sha_key,
                        ContentTranscript.status == "done",
                    )
                    .order_by(ContentTranscript.id.desc())
                    .limit(6)
                ).all()
                for cand in cached_rows:
                    if (cand.raw_transcript or "").strip() or len(_safe_json_loads(cand.segments_json, [])) > 0:
                        tr_rec = cand
                        break

    segments: list[dict[str, Any]] = []
    structured: dict[str, Any] = {}
    eff_tr_id: int | None = None
    if tr_rec is not None:
        eff_tr_id = tr_rec.id
        raw_segs = _safe_json_loads(tr_rec.segments_json, [])
        segments = expand_coarse_segments(raw_segs, total_duration=duration_sec)
        structured = _safe_json_loads(tr_rec.structured_json, {})
        if not raw_title and tr_rec.title:
            raw_title = tr_rec.title

    eff_target_pf = (target_platform or src_platform or "douyin").strip().lower()
    proj_title = (title_override.strip() or (raw_title.splitlines()[0] if raw_title else "") or "视频二创工程")[:120]

    spec = build_initial_spec(
        project_title=proj_title,
        target_platform=eff_target_pf,
        source_kind=sk,
        source_id=source_id,
        media_files=media_files,
        media_type=media_type,
        duration_seconds=duration_sec,
        raw_title=raw_title,
        segments=segments,
        structured=structured,
        recipe_id=recipe_id,
        brand_kit_id=brand_kit_id,
        cfg=cfg,
    )

    cover_preview_str = ""
    try:
        cache_root = Path(cfg.cache_dir).expanduser().resolve()
        thumb_p = await run_in_media_pool(
            extract_video_frame_jpg,
            media_files[0],
            sec=min(1.2, max(0.0, duration_sec * 0.15)),
            max_side=640,
            cache_dir=cache_root,
        )
        cover_preview_str = str(thumb_p)
    except Exception:
        cover_preview_str = ""

    # 若勾选了 auto_direct 且存在 AI 导演模块与共享渠道，尝试智能精编分镜（失败无感保留零配置初始蓝图）
    if auto_direct:
        try:
            from .director import generate_spec_with_director

            directed_spec, _ = await generate_spec_with_director(
                base_spec=spec,
                raw_title=raw_title,
                raw_transcript=tr_rec.polished_text or tr_rec.raw_transcript if tr_rec else "",
                segments=segments,
                structured=structured,
                recipe_id=recipe_id,
                target_platform=eff_target_pf,
                duration_seconds=duration_sec,
                cfg=cfg,
            )
            spec = directed_spec
        except Exception as exc:
            log.info("创建工程时 AI 自动编排跳过，使用本地规则分镜蓝图: %s", redact(str(exc)))

    now = datetime.utcnow()
    spec_json_str = json.dumps(spec.model_dump(mode="json"), ensure_ascii=False)
    spec_hash = spec.compute_spec_hash()

    with get_session() as session:
        proj = RemixProject(
            title=spec.project_title,
            source_kind=sk,
            source_id=source_id,
            transcript_id=eff_tr_id,
            platform=src_platform,
            target_platform=spec.target_platform,
            recipe_id=spec.recipe_id,
            brand_kit_id=spec.brand_kit_id,
            spec_json=spec_json_str,
            spec_hash=spec_hash,
            cover_preview_path=cover_preview_str,
            created_at=now,
            updated_at=now,
        )
        session.add(proj)
        session.commit()
        session.refresh(proj)
        return serialize_project(proj, include_spec=True)


async def transcribe_remix_project_audio(
    project_id: int,
    *,
    force: bool = False,
    language: str = "",
    spec_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在视频二创工坊内直接对工程源视频执行语音识别（ASR / 多模态音频直出），回填精确分镜与时间戳。"""
    from app.transcript.asr import (
        TranscriptAsrError,
        transcribe_audio_chunks,
        transcribe_audio_multimodal,
    )
    from app.transcript.config import (
        get_transcript_settings,
        resolve_runtime_asr,
        resolve_runtime_llm,
    )

    cfg = get_remix_settings()
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise ValueError("二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(spec_override)
            if spec_override is not None
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )
        proj_title = (proj.title or cur_spec.project_title or "视频二创")[:100]
        proj_platform = cur_spec.target_platform or proj.target_platform or "douyin"
        proj_source_kind = proj.source_kind or "local"
        proj_source_id = proj.source_id

    # 定位主视频源文件路径
    primary_raw = ""
    for sc in cur_spec.scenes:
        cand = (sc.audio_source_path or sc.visual.source_path or "").strip()
        if cand and "replicated_seeds" not in cand.replace("\\", "/"):
            if Path(cand).suffix.lower() in VIDEO_EXTS:
                primary_raw = cand
                break
    if not primary_raw:
        raise ValueError("当前工程未绑定可识别语音的本地视频文件（图文工程无需语音识别）")
    src_path = validate_local_media_path(primary_raw, allowed_exts=VIDEO_EXTS, cfg=cfg)

    task_key = f"remix-asr:{project_id}"

    def _emit_asr_prog(pct: float, label: str, *, status: str = "running", error: str = "", immediate: bool = False) -> None:
        progress_hub.upsert(
            task_key,
            immediate=immediate,
            category="remix",
            title=proj_title,
            platform=proj_platform,
            source_tab="remix-studio",
            status=status,
            phase="asr_transcribe" if status == "running" else status,
            phase_label=label,
            error=error,
            determinate=True,
            percent=round(max(0.0, min(100.0, pct)), 1),
            extra={"project_id": project_id, "job_kind": "asr_transcribe"},
        )

    _emit_asr_prog(8.0, "正在校验音频与本地转写缓存…", immediate=True)

    media_sha256 = ""
    try:
        media_sha256 = await run_in_media_pool(compute_media_sha256, [src_path])
    except Exception:
        media_sha256 = ""

    duration_sec = 0.0
    try:
        p_info = await run_in_media_pool(probe_video_info, src_path)
        duration_sec = float(p_info.get("duration") or 0.0)
    except Exception:
        duration_sec = 0.0

    reused_tr: ContentTranscript | None = None
    if not force and media_sha256:
        with get_session() as session:
            cands = session.exec(
                select(ContentTranscript)
                .where(
                    ContentTranscript.media_sha256 == media_sha256,
                    ContentTranscript.status == "done",
                )
                .order_by(ContentTranscript.id.desc())
                .limit(6)
            ).all()
            for cand in cands:
                segs_c = _safe_json_loads(cand.segments_json, [])
                if (cand.raw_transcript or "").strip() and segs_c:
                    reused_tr = cand
                    break

    raw_transcript = ""
    segments: list[dict[str, Any]] = []
    detected_lang = ""
    extract_source = ""
    asr_provider = ""
    asr_model = ""
    tr_id: int | None = None
    reused = False

    if reused_tr is not None:
        reused = True
        tr_id = reused_tr.id
        raw_transcript = (reused_tr.raw_transcript or reused_tr.polished_text or "").strip()
        segments = expand_coarse_segments(
            _safe_json_loads(reused_tr.segments_json, []),
            total_duration=duration_sec or float(reused_tr.duration_seconds or 0.0),
        )
        detected_lang = reused_tr.language or ""
        extract_source = reused_tr.extract_source or "asr_api"
        asr_provider = reused_tr.asr_provider or ""
        asr_model = reused_tr.asr_model or ""
        if duration_sec <= 0.5 and reused_tr.duration_seconds:
            duration_sec = float(reused_tr.duration_seconds)
        _emit_asr_prog(78.0, "命中本地转写缓存，正在同步精确分镜与字幕时间轴…")
    else:
        tr_cfg = get_transcript_settings()
        asr_cfg = resolve_runtime_asr()
        if (language or "").strip():
            asr_cfg = {**asr_cfg, "language": language.strip()}
        asr_mode = str(asr_cfg.get("mode") or "openai_whisper")
        asr_has_endpoint = asr_mode == "multimodal_audio" or (
            asr_mode == "openai_whisper" and bool(asr_cfg.get("base_url"))
        )
        if asr_mode == "subtitle_only" or not asr_has_endpoint:
            msg = (
                "尚未配置语音转写（ASR）服务，无法识别视频人声。"
                "请前往【设置 → 文案提取】填写硅基流动 SenseVoice（推荐，国内直连）、本地离线 Whisper 或 Groq 语音接口；"
                "若只持有阿里云百炼 Key，可将语音模式切为「多模态大模型原生音频直出」并选用 qwen-omni-turbo / qwen3-omni-flash。"
            )
            _emit_asr_prog(0.0, "尚未配置语音转写服务", status="failed", error=msg, immediate=True)
            raise ValueError(msg)

        _emit_asr_prog(18.0, "正在使用 FFmpeg 抽取 16kHz 音频并按停顿切片…")
        try:
            with tempfile.TemporaryDirectory(prefix="ch-remix-asr-") as tmp_dir:
                chunks, probed_dur, has_audio = await run_in_media_pool(
                    extract_and_slice_audio,
                    src_path,
                    work_dir=Path(tmp_dir),
                )
                if probed_dur > 0:
                    duration_sec = probed_dur
                if not has_audio or not chunks:
                    raise ValueError("该视频不含有效音轨或全程静音，无法提取语音字幕")

                def _on_chunk(done_c: int, total_c: int) -> None:
                    pct = 26.0 + (54.0 * done_c / max(1, total_c))
                    _emit_asr_prog(pct, f"正在语音识别字幕（分片 {done_c}/{total_c}）…")

                _emit_asr_prog(26.0, f"正在调用语音识别模型（共 {len(chunks)} 片）…")
                if asr_mode == "multimodal_audio":
                    mm_route = resolve_runtime_llm(cfg=tr_cfg)
                    if not mm_route:
                        raise ValueError("多模态音频直出需先在【设置 → 文案提取】选择可用的 AI 模型渠道")
                    asr_res = await transcribe_audio_multimodal(
                        chunks,
                        title=proj_title,
                        route=mm_route,
                        on_chunk_progress=_on_chunk,
                    )
                    extract_source = "multimodal_llm"
                    asr_provider = str(mm_route.get("source_label") or "")
                    asr_model = str(mm_route.get("model") or "")
                else:
                    asr_res = await transcribe_audio_chunks(
                        chunks,
                        asr_cfg,
                        on_chunk_progress=_on_chunk,
                    )
                    extract_source = "asr_api"
                    asr_provider = str(asr_cfg.get("provider_label") or "openai_whisper")
                    asr_model = str(asr_cfg.get("model") or "")

                raw_transcript = str(asr_res.get("text") or "").strip()
                segments = expand_coarse_segments(
                    list(asr_res.get("segments") or []),
                    total_duration=duration_sec,
                )
                detected_lang = str(asr_res.get("language") or "")
        except (TranscriptAsrError, ValueError) as exc:
            _emit_asr_prog(0.0, "语音识别未完成", status="failed", error=str(exc), immediate=True)
            raise ValueError(str(exc)) from None
        except Exception as exc:
            err_clean = redact(str(exc) or exc.__class__.__name__)
            _emit_asr_prog(0.0, "语音识别失败", status="failed", error=err_clean, immediate=True)
            raise ValueError(f"语音识别失败：{err_clean}") from None

        if not raw_transcript and not segments:
            msg = "未从视频音频中识别到清晰人声，请确认视频包含说话声或改用「入 SRT」导入字幕"
            _emit_asr_prog(0.0, "未识别到有效人声", status="failed", error=msg, immediate=True)
            raise ValueError(msg)

        now = datetime.utcnow()
        with get_session() as session:
            tr_row = ContentTranscript(
                source_kind=proj_source_kind,
                source_id=int(proj_source_id or 0),
                platform=proj_platform,
                media_sha256=media_sha256,
                title=proj_title,
                local_media_path=str(src_path),
                media_paths_json=json.dumps([str(src_path)], ensure_ascii=False),
                media_type="video",
                duration_seconds=round(duration_sec, 2),
                language=detected_lang,
                extract_source=extract_source,
                asr_provider=asr_provider,
                asr_model=asr_model,
                analysis_preset="raw_verbatim",
                raw_transcript=raw_transcript,
                segments_json=json.dumps(segments, ensure_ascii=False),
                polished_text=raw_transcript,
                status="done",
                created_at=now,
                updated_at=now,
                finished_at=now,
            )
            session.add(tr_row)
            session.commit()
            session.refresh(tr_row)
            tr_id = tr_row.id

    _emit_asr_prog(88.0, "正在按语音停顿切分精确分镜并挂载原声字幕时间轴…")

    # 保留用户当前的声音模式、自定义音色、滤镜与画布排版，仅用真实逐字稿与精确 cues 重建分镜
    eff_recipe = find_recipe(cur_spec.recipe_id, cfg=cfg)
    existing_audio_mode = cur_spec.scenes[0].audio_mode if cur_spec.scenes else eff_recipe.audio_mode
    existing_voices = {
        (s.narration.voice or "").strip()
        for s in cur_spec.scenes
        if (s.narration.voice or "").strip()
    }
    keep_voice = next(iter(existing_voices)) if len(existing_voices) == 1 else ""
    existing_color = cur_spec.scenes[0].visual.color_preset if cur_spec.scenes else eff_recipe.color_preset
    existing_speed = cur_spec.scenes[0].narration.speed if cur_spec.scenes else cfg.tts_speed

    rebuilt_scenes = _group_transcript_segments_into_scenes(
        segments,
        source_path=str(src_path),
        source_kind=proj_source_kind,
        source_id=proj_source_id,
        total_duration=max(2.0, duration_sec or 12.0),
        recipe=eff_recipe,
    )
    if not rebuilt_scenes:
        raise ValueError("未能从转写结果构建有效分镜时间轴")

    for sc in rebuilt_scenes:
        sc.audio_mode = existing_audio_mode  # type: ignore[assignment]
        sc.original_volume = 0.0 if existing_audio_mode in {"tts_replace", "mute"} else 1.0
        sc.visual.color_preset = existing_color  # type: ignore[assignment]
        sc.narration.voice = keep_voice
        sc.narration.speed = existing_speed
        if detected_lang:
            sc.narration.language = detected_lang[:16]

    cur_spec.scenes = rebuilt_scenes
    cur_spec.subtitles.enabled = True
    validated = RemixSpec.model_validate(cur_spec.model_dump(mode="json"))

    with get_session() as session:
        proj_row = session.get(RemixProject, project_id)
        if not proj_row:
            raise ValueError("二创工程不存在")
        proj_row.transcript_id = tr_id
        proj_row.spec_json = json.dumps(validated.model_dump(mode="json"), ensure_ascii=False)
        proj_row.spec_hash = validated.compute_spec_hash()
        proj_row.updated_at = datetime.utcnow()
        session.add(proj_row)
        session.commit()
        session.refresh(proj_row)
        proj_out = serialize_project(proj_row, include_spec=True)

    _emit_asr_prog(
        100.0,
        f"原声字幕识别完成（共 {len(rebuilt_scenes)} 段分镜 · {len(segments)} 句时间戳）",
        status="completed",
        immediate=True,
    )
    return {
        "ok": True,
        "reused": reused,
        "transcript_id": tr_id,
        "segments_count": len(segments),
        "scenes_count": len(rebuilt_scenes),
        "chars": len(raw_transcript),
        "asr_model": asr_model,
        "extract_source": extract_source,
        "project": proj_out,
    }


# ─────────────────── 渲染 / 导出 / 变体任务入队与执行 ───────────────────

def cancel_remix_job(job_id: int) -> dict[str, Any]:
    ev = _cancel_events.get(job_id)
    if ev is not None:
        ev.set()
    ctx = _active_contexts.get(job_id)
    if ctx is not None:
        ctx.kill_active_procs()
    task = app_runtime._remix_tasks.get(f"remix:{job_id}")
    if task is not None and not task.done():
        task.cancel()

    now = datetime.utcnow()
    with get_session() as session:
        job = session.get(RemixJob, job_id)
        if not job:
            raise ValueError("二创任务不存在")
        proj = session.get(RemixProject, job.project_id) if job.project_id else None
        if job.status in ACTIVE_REMIX_JOB_STATUSES:
            job.status = "canceled"
            job.stage_label = "已手动取消"
            job.error = "用户已取消任务"
            job.finished_at = now
            job.updated_at = now
            session.add(job)
            session.commit()
            session.refresh(job)
            _push_job_progress(
                job.id,
                project_id=job.project_id,
                job_kind=job.job_kind,
                title=proj.title if proj else f"视频二创 #{job.id}",
                platform=proj.target_platform if proj else "",
                status="canceled",
                phase_label="已取消",
                immediate=True,
            )
            _emit_remix_sse(job)
        return serialize_job(job)


async def _synthesize_tts_for_spec(
    spec: RemixSpec,
    *,
    is_preview: bool,
    cancel_event: threading.Event,
    on_scene_progress: Callable[[int, int, str], None],
) -> tuple[dict[str, SynthesizedVoiceClip], dict[str, Any]]:
    """当分镜启用了 tts_replace 时调用多渠道 TTS 适配器合成语音（命中 SHA-256 缓存秒返回）。"""
    scenes_needing_tts = [
        sc for sc in spec.scenes
        if sc.enabled and sc.audio_mode == "tts_replace" and (sc.narration.text or "").strip()
    ]
    if is_preview:
        scenes_needing_tts = scenes_needing_tts[:2]
    if not scenes_needing_tts:
        return {}, {}

    try:
        from .tts import synthesize_scene_narration
    except ImportError as exc:
        raise RemixCompileError("当前环境未加载 TTS 语音合成模块，请先切换为「保留原声」或完成配置") from exc

    clips: dict[str, SynthesizedVoiceClip] = {}
    total_chars = 0
    cache_hits = 0

    for idx, sc in enumerate(scenes_needing_tts, 1):
        if cancel_event.is_set():
            raise RemixCanceledError("配音合成已取消")
        on_scene_progress(idx, len(scenes_needing_tts), sc.label)
        clip = await synthesize_scene_narration(
            text=sc.narration.text.strip(),
            voice=sc.narration.voice,
            speed=sc.narration.speed,
            language=sc.narration.language,
            scene_id=sc.id,
        )
        clips[sc.id] = clip
        total_chars += clip.chars
        if clip.cached:
            cache_hits += 1

    return clips, {
        "tts_scenes": len(scenes_needing_tts),
        "tts_chars": total_chars,
        "tts_cache_hits": cache_hits,
    }


def enqueue_render_job(
    project_id: int,
    *,
    job_kind: str = "render_video",
    jianying_dir: str = "",
) -> dict[str, Any]:
    allowed_kinds = {"render_video", "render_preview", "render_carousel", "export_jianying"}
    if job_kind not in allowed_kinds:
        raise ValueError(f"不支持的渲染任务类型: {job_kind}")

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise ValueError(f"二创工程 #{project_id} 不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        # 若该工程已有相同类型任务正在排队/执行，直接返回避免重复扣费或并发写盘冲突
        running = session.exec(
            select(RemixJob).where(
                RemixJob.project_id == project_id,
                RemixJob.job_kind == job_kind,
                RemixJob.status.in_(tuple(ACTIVE_REMIX_JOB_STATUSES)),
            )
        ).first()
        if running:
            return {"job": serialize_job(running), "already_running": True}

        now = datetime.utcnow()
        job = RemixJob(
            project_id=project_id,
            job_kind=job_kind,
            status="queued",
            progress_pct=0.0,
            stage_label="已加入二创队列…",
            spec_snapshot_json=json.dumps(spec.model_dump(mode="json"), ensure_ascii=False),
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = int(job.id or 0)
        proj_title = proj.title
        target_pf = proj.target_platform

    cancel_ev = threading.Event()
    _cancel_events[job_id] = cancel_ev
    progress_hub.register_cancel(f"remix:{job_id}", lambda: cancel_remix_job(job_id))
    _push_job_progress(
        job_id,
        project_id=project_id,
        job_kind=job_kind,
        title=proj_title,
        platform=target_pf,
        status="queued",
        phase_label="排队等待转码通道…",
        percent=1.0,
        immediate=True,
    )

    task = asyncio.create_task(
        _execute_render_job(job_id, jianying_dir=jianying_dir, cancel_event=cancel_ev),
        name=f"remix-job-{job_id}",
    )
    app_runtime._remix_tasks[f"remix:{job_id}"] = task
    task.add_done_callback(lambda _: app_runtime._remix_tasks.pop(f"remix:{job_id}", None))
    return {"job": serialize_job(job), "already_running": False}


async def _execute_render_job(
    job_id: int,
    *,
    jianying_dir: str = "",
    cancel_event: threading.Event,
) -> RemixJob | None:
    cfg = get_remix_settings()
    sem = _get_render_semaphore(cfg.max_concurrent_renders)

    async with sem:
        if cancel_event.is_set():
            cancel_remix_job(job_id)
            return None

        with get_session() as session:
            job = session.get(RemixJob, job_id)
            if not job:
                return None
            proj = session.get(RemixProject, job.project_id)
            spec = RemixSpec.model_validate_json(job.spec_snapshot_json or "{}")
            project_id = job.project_id
            job_kind = job.job_kind
            proj_title = (proj.title if proj else spec.project_title) or f"二创工程 #{project_id}"
            target_pf = (proj.target_platform if proj else spec.target_platform) or "douyin"

            now = datetime.utcnow()
            job.status = "preparing"
            job.started_at = now
            job.updated_at = now
            job.progress_pct = 3.0
            job.stage_label = "正在检查磁盘空间与环境…"
            session.add(job)
            session.commit()
            session.refresh(job)
            _emit_remix_sse(job)

        _push_job_progress(
            job_id,
            project_id=project_id,
            job_kind=job_kind,
            title=proj_title,
            platform=target_pf,
            status="preparing",
            phase_label="正在准备媒体轨道…",
            percent=3.0,
            immediate=True,
        )

        output_root = Path(cfg.output_dir).expanduser().resolve()
        cache_root = Path(cfg.cache_dir).expanduser().resolve()
        project_dir = output_root / "projects" / str(project_id)

        try:
            await run_in_remix_pool(_check_disk_space, output_root, cfg.min_free_disk_mb)

            is_preview = job_kind == "render_preview"
            tts_clips: dict[str, SynthesizedVoiceClip] = {}
            usage_info: dict[str, Any] = {}

            if job_kind in {"render_video", "render_preview", "export_jianying"}:
                def _on_tts_prog(cur_idx: int, total_cnt: int, sc_lbl: str) -> None:
                    pct = 4.0 + 18.0 * (cur_idx / max(1, total_cnt))
                    lbl = f"正在合成第 {cur_idx}/{total_cnt} 段配音（{sc_lbl}）…"
                    with get_session() as s:
                        j_row = s.get(RemixJob, job_id)
                        if j_row and j_row.status in ACTIVE_REMIX_JOB_STATUSES:
                            j_row.status = "synthesizing"
                            j_row.progress_pct = round(pct, 1)
                            j_row.stage_label = lbl
                            j_row.updated_at = datetime.utcnow()
                            s.add(j_row)
                            s.commit()
                    _push_job_progress(
                        job_id,
                        project_id=project_id,
                        job_kind=job_kind,
                        title=proj_title,
                        platform=target_pf,
                        status="synthesizing",
                        phase_label=lbl,
                        percent=round(pct, 1),
                    )

                tts_clips, tts_usage = await _synthesize_tts_for_spec(
                    spec,
                    is_preview=is_preview,
                    cancel_event=cancel_event,
                    on_scene_progress=_on_tts_prog,
                )
                usage_info.update(tts_usage)

            last_db_sync = 0.0

            def _on_compile_prog(pct: float, stage_txt: str) -> None:
                nonlocal last_db_sync
                _push_job_progress(
                    job_id,
                    project_id=project_id,
                    job_kind=job_kind,
                    title=proj_title,
                    platform=target_pf,
                    status="rendering",
                    phase_label=stage_txt,
                    percent=pct,
                )
                now_m = time.monotonic()
                if now_m - last_db_sync >= 1.0:
                    last_db_sync = now_m
                    try:
                        with get_session() as s:
                            jr = s.get(RemixJob, job_id)
                            if jr and jr.status in ACTIVE_REMIX_JOB_STATUSES:
                                jr.status = "rendering"
                                jr.progress_pct = round(float(pct), 1)
                                jr.stage_label = stage_txt
                                jr.updated_at = datetime.utcnow()
                                s.add(jr)
                                s.commit()
                                s.refresh(jr)
                                _emit_remix_sse(jr)
                    except Exception:
                        pass

            with get_session() as s:
                j_row = s.get(RemixJob, job_id)
                if j_row and j_row.status in ACTIVE_REMIX_JOB_STATUSES:
                    j_row.status = "rendering"
                    j_row.stage_label = "正在执行画面合成与编码…"
                    j_row.updated_at = datetime.utcnow()
                    s.add(j_row)
                    s.commit()
                    s.refresh(j_row)
                    _emit_remix_sse(j_row)

            compile_ctx = CompileContext(
                project_id=project_id,
                job_id=job_id,
                job_kind=job_kind,
                spec=spec,
                settings=cfg,
                project_dir=project_dir,
                cache_dir=cache_root,
                tts_clips=tts_clips,
                jianying_target_dir=jianying_dir,
                cancel_event=cancel_event,
                on_progress=_on_compile_prog,
            )
            _active_contexts[job_id] = compile_ctx

            if job_kind == "export_jianying":
                compiler = JianyingDraftCompiler()
            elif job_kind == "render_carousel":
                compiler = CarouselCompiler()
            else:
                compiler = FFmpegVideoCompiler()

            res: CompileResult = await run_in_remix_pool(compiler.compile, compile_ctx)

            if res.extra:
                usage_info.update(res.extra)

            now = datetime.utcnow()
            with get_session() as session:
                job_done = session.get(RemixJob, job_id)
                proj_row = session.get(RemixProject, project_id)
                if job_done:
                    job_done.status = "completed"
                    job_done.progress_pct = 100.0
                    job_done.stage_label = "二创成片已完成"
                    job_done.output_paths_json = json.dumps(res.output_paths, ensure_ascii=False)
                    job_done.cover_path = res.cover_path
                    job_done.duration_seconds = res.duration_seconds
                    job_done.file_size_bytes = res.file_size_bytes
                    job_done.encoder_used = res.encoder_used
                    job_done.usage_json = json.dumps(usage_info, ensure_ascii=False)
                    job_done.error = ""
                    job_done.finished_at = now
                    job_done.updated_at = now
                    session.add(job_done)

                if proj_row and job_kind != "render_preview" and res.output_paths:
                    proj_row.last_output_path = res.output_paths[0]
                    proj_row.last_output_kind = (
                        "jianying_draft"
                        if job_kind == "export_jianying"
                        else ("carousel" if job_kind == "render_carousel" else "video")
                    )
                    if res.cover_path:
                        proj_row.cover_preview_path = res.cover_path
                    proj_row.updated_at = now
                    session.add(proj_row)

                session.commit()
                if job_done:
                    session.refresh(job_done)

            _push_job_progress(
                job_id,
                project_id=project_id,
                job_kind=job_kind,
                title=proj_title,
                platform=target_pf,
                status="completed",
                phase_label="二创任务已完成",
                percent=100.0,
                immediate=True,
            )
            if job_done:
                _emit_remix_sse(job_done)
            return job_done

        except (asyncio.CancelledError, RemixCanceledError):
            cancel_remix_job(job_id)
            return None
        except Exception as exc:
            safe_err = redact(str(exc) or exc.__class__.__name__)[:500]
            log.warning("二创任务 #%s 失败: %s", job_id, safe_err)
            now = datetime.utcnow()
            with get_session() as session:
                job_err = session.get(RemixJob, job_id)
                if job_err and job_err.status != "canceled":
                    job_err.status = "failed"
                    job_err.error = safe_err
                    job_err.stage_label = "渲染失败"
                    job_err.finished_at = now
                    job_err.updated_at = now
                    session.add(job_err)
                    session.commit()
                    session.refresh(job_err)
                    _emit_remix_sse(job_err)
            _push_job_progress(
                job_id,
                project_id=project_id,
                job_kind=job_kind,
                title=proj_title,
                platform=target_pf,
                status="failed",
                phase_label="二创渲染未完成",
                error=safe_err,
                immediate=True,
            )
            return None
        finally:
            _active_contexts.pop(job_id, None)
            _cancel_events.pop(job_id, None)
            progress_hub.unregister_cancel(f"remix:{job_id}")


async def generate_matrix_variants(
    *,
    account_ids: list[int],
    source_path: str = "",
    project_id: int | None = None,
    variant_policy: VariantPolicySpec | None = None,
    headline: str = "",
    wait: bool = True,
) -> dict[str, Any]:
    """为矩阵多账号群发生成每账号独立防重且适配平台画幅的专属视频。"""
    clean_aids: list[int] = []
    seen: set[int] = set()
    for x in account_ids or []:
        aid = int(x)
        if aid > 0 and aid not in seen:
            seen.add(aid)
            clean_aids.append(aid)
    if not clean_aids:
        raise ValueError("请至少选择 1 个目标发布账号")

    cfg = get_remix_settings()
    eff_source_str = (source_path or "").strip()
    eff_proj_id = int(project_id or 0)
    spec = RemixSpec(project_title=headline or "矩阵多号派生")

    if eff_proj_id > 0:
        with get_session() as session:
            proj = session.get(RemixProject, eff_proj_id)
            if not proj:
                raise ValueError(f"二创工程 #{eff_proj_id} 不存在")
            spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
            if not eff_source_str:
                if proj.last_output_path and Path(proj.last_output_path).is_file():
                    eff_source_str = proj.last_output_path
                elif spec.scenes and spec.scenes[0].visual.source_path:
                    eff_source_str = spec.scenes[0].visual.source_path

    src_file = validate_local_media_path(eff_source_str, allowed_exts=VIDEO_EXTS, label="群发源视频", cfg=cfg)
    policy = variant_policy or VariantPolicySpec(enabled=True)

    now = datetime.utcnow()
    with get_session() as session:
        job = RemixJob(
            project_id=eff_proj_id,
            job_kind="render_variants",
            status="queued",
            progress_pct=0.0,
            stage_label=f"准备为 {len(clean_aids)} 个账号派生专属成片…",
            spec_snapshot_json=json.dumps(spec.model_dump(mode="json"), ensure_ascii=False),
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = int(job.id or 0)

    cancel_ev = threading.Event()
    _cancel_events[job_id] = cancel_ev
    progress_hub.register_cancel(f"remix:{job_id}", lambda: cancel_remix_job(job_id))

    async def _run() -> RemixJob:
        sem = _get_render_semaphore(cfg.max_concurrent_renders)
        async with sem:
            output_root = Path(cfg.output_dir).expanduser().resolve()
            cache_root = Path(cfg.cache_dir).expanduser().resolve()
            await run_in_remix_pool(_check_disk_space, output_root, cfg.min_free_disk_mb)

            with get_session() as s:
                j_row = s.get(RemixJob, job_id)
                if j_row:
                    j_row.status = "rendering"
                    j_row.started_at = datetime.utcnow()
                    j_row.updated_at = datetime.utcnow()
                    s.add(j_row)
                    s.commit()

            def _on_prog(pct: float, lbl: str) -> None:
                _push_job_progress(
                    job_id,
                    project_id=eff_proj_id,
                    job_kind="render_variants",
                    title=headline or f"多号派生 ({len(clean_aids)} 号)",
                    platform="all",
                    status="rendering",
                    phase_label=lbl,
                    percent=pct,
                )

            compile_ctx = CompileContext(
                project_id=eff_proj_id,
                job_id=job_id,
                job_kind="render_variants",
                spec=spec,
                settings=cfg,
                project_dir=output_root / "variants" / f"batch_{job_id}",
                cache_dir=cache_root,
                cancel_event=cancel_ev,
                on_progress=_on_prog,
            )
            _active_contexts[job_id] = compile_ctx
            try:
                compiler = MatrixVariantCompiler(
                    source_video_path=src_file,
                    account_ids=clean_aids,
                    policy=policy,
                    headline=headline,
                )
                res = await run_in_remix_pool(compiler.compile, compile_ctx)
                fin_now = datetime.utcnow()
                with get_session() as s:
                    j_done = s.get(RemixJob, job_id)
                    if j_done:
                        j_done.status = "completed"
                        j_done.progress_pct = 100.0
                        j_done.stage_label = f"已完成 {len(res.output_paths)} 个账号专属视频派生"
                        j_done.output_paths_json = json.dumps(res.output_paths, ensure_ascii=False)
                        j_done.duration_seconds = res.duration_seconds
                        j_done.file_size_bytes = res.file_size_bytes
                        j_done.encoder_used = res.encoder_used
                        j_done.usage_json = json.dumps(res.extra, ensure_ascii=False)
                        j_done.finished_at = fin_now
                        j_done.updated_at = fin_now
                        s.add(j_done)
                        s.commit()
                        s.refresh(j_done)
                        _emit_remix_sse(j_done)
                        _push_job_progress(
                            job_id,
                            project_id=eff_proj_id,
                            job_kind="render_variants",
                            title=headline or f"多号派生 ({len(clean_aids)} 号)",
                            platform="all",
                            status="completed",
                            phase_label=j_done.stage_label,
                            percent=100.0,
                            immediate=True,
                        )
                        return j_done
                raise RemixCompileError("变体任务记录丢失")
            except Exception as exc:
                safe_err = redact(str(exc) or exc.__class__.__name__)[:500]
                with get_session() as s:
                    j_err = s.get(RemixJob, job_id)
                    if j_err and j_err.status != "canceled":
                        j_err.status = "failed"
                        j_err.error = safe_err
                        j_err.finished_at = datetime.utcnow()
                        j_err.updated_at = datetime.utcnow()
                        s.add(j_err)
                        s.commit()
                        s.refresh(j_err)
                        _emit_remix_sse(j_err)
                _push_job_progress(
                    job_id,
                    project_id=eff_proj_id,
                    job_kind="render_variants",
                    title=headline or f"多号派生 ({len(clean_aids)} 号)",
                    platform="all",
                    status="failed",
                    phase_label="多号变体派生失败",
                    error=safe_err,
                    immediate=True,
                )
                raise
            finally:
                _active_contexts.pop(job_id, None)
                _cancel_events.pop(job_id, None)
                progress_hub.unregister_cancel(f"remix:{job_id}")

    task = asyncio.create_task(_run(), name=f"remix-variants-{job_id}")
    app_runtime._remix_tasks[f"remix:{job_id}"] = task
    task.add_done_callback(lambda _: app_runtime._remix_tasks.pop(f"remix:{job_id}", None))

    if wait:
        finished_job = await task
        return serialize_job(finished_job)

    with get_session() as s:
        j_cur = s.get(RemixJob, job_id)
        return serialize_job(j_cur)


def clear_remix_cache(scope: str = "all") -> dict[str, Any]:
    """一键安全清理二创缓存目录（.cache）与临时预演文件（preview_480p.mp4），返回释放字节数。"""
    cfg = get_remix_settings()
    cache_root = Path(cfg.cache_dir).expanduser().resolve()
    out_root = Path(cfg.output_dir).expanduser().resolve()
    freed = 0
    removed_count = 0

    if scope in {"all", "cache"} and cache_root.is_dir():
        for sub in ("clips", "overlays", "frames", "tts"):
            if scope == "clips_only" and sub != "clips":
                continue
            target = cache_root / sub
            if not target.is_dir():
                continue
            for fp in list(target.rglob("*")):
                if fp.is_file():
                    try:
                        sz = fp.stat().st_size
                        fp.unlink()
                        freed += sz
                        removed_count += 1
                    except OSError:
                        continue

    if scope in {"all", "previews"} and (out_root / "projects").is_dir():
        for fp in list((out_root / "projects").glob("*/preview_*.mp4")):
            if fp.is_file():
                try:
                    sz = fp.stat().st_size
                    fp.unlink()
                    freed += sz
                    removed_count += 1
                except OSError:
                    continue

    return {
        "ok": True,
        "freed_bytes": freed,
        "removed_files": removed_count,
    }
