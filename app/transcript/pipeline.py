"""文案提取与 AI 拆解核心任务编排流水线（单条提取、换模板重分析、批量队列、SHA-256 复用与重启恢复）。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
from pathlib import Path
import re
import tempfile
import threading
from typing import Any

from sqlmodel import select

from app import runtime as app_runtime
from app.agent.privacy import redact
from app.db import get_session
from app.models import ContentTranscript, TranscriptBatchJob
from app.progress_hub import progress_hub, run_in_io_pool, run_in_media_pool
from app.scheduling import utc_iso

from .analyzer import TranscriptAnalyzeError, analyze_transcript
from .asr import (
    TranscriptAsrError,
    extract_visual_text_vlm,
    transcribe_audio_chunks,
    transcribe_audio_multimodal,
)
from .config import (
    find_analysis_preset,
    get_transcript_settings,
    resolve_runtime_asr,
    resolve_runtime_llm,
    resolve_runtime_vision,
)
from .export import write_sidecar_files
from .media_prep import (
    MediaPrepError,
    compress_images_to_data_uris,
    compute_media_sha256,
    expand_coarse_segments,
    extract_and_slice_audio,
    extract_embedded_soft_subtitle,
    probe_media_streams,
    read_subtitle_file,
    resolve_source_context,
    sample_video_keyframes_data_uris,
    segments_to_plain_text,
)

log = logging.getLogger("creatorhub.transcript")

ACTIVE_TRANSCRIPT_STATUSES = frozenset({"queued", "preparing", "transcribing", "analyzing"})
_cancel_events: dict[int, threading.Event] = {}
_batch_cancel_events: dict[int, threading.Event] = {}
_job_sem_lock = threading.Lock()
_job_sem: asyncio.Semaphore | None = None
_job_sem_cap: int = 0


def _get_job_semaphore(cap: int) -> asyncio.Semaphore:
    global _job_sem, _job_sem_cap
    cap = max(1, min(4, int(cap or 2)))
    with _job_sem_lock:
        if _job_sem is None or _job_sem_cap != cap:
            _job_sem = asyncio.Semaphore(cap)
            _job_sem_cap = cap
        return _job_sem


def _safe_json_loads(raw: str, default: Any) -> Any:
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(default)) else default
    except Exception:
        return default


def serialize_transcript(rec: ContentTranscript, *, include_heavy: bool = True) -> dict[str, Any]:
    """将 ContentTranscript 序列化为前端/API 安全字典（不含任何凭据）。"""
    preset = find_analysis_preset(rec.analysis_preset)
    usage_obj = _safe_json_loads(rec.usage_json, {})
    data: dict[str, Any] = {
        "id": rec.id,
        "source_kind": rec.source_kind,
        "source_id": rec.source_id,
        "platform": rec.platform,
        "item_key": rec.item_key,
        "media_sha256": rec.media_sha256,
        "title": rec.title,
        "author_name": rec.author_name,
        "local_media_path": rec.local_media_path,
        "media_paths": _safe_json_loads(rec.media_paths_json, []),
        "media_type": rec.media_type,
        "duration_seconds": round(float(rec.duration_seconds or 0.0), 2),
        "language": rec.language,
        "extract_source": rec.extract_source,
        "asr_provider": rec.asr_provider,
        "asr_model": rec.asr_model,
        "llm_provider": rec.llm_provider,
        "llm_model": rec.llm_model,
        "analysis_preset": rec.analysis_preset,
        "analysis_preset_name": preset.name,
        "sidecar_md_path": rec.sidecar_md_path,
        "sidecar_srt_path": rec.sidecar_srt_path,
        "status": rec.status,
        "error": rec.error,
        "usage": usage_obj,
        "diagnostics": usage_obj.get("diagnostics") if isinstance(usage_obj.get("diagnostics"), dict) else None,
        "created_at": utc_iso(rec.created_at),
        "updated_at": utc_iso(rec.updated_at),
        "finished_at": utc_iso(rec.finished_at),
    }
    if include_heavy:
        raw_segs = _safe_json_loads(rec.segments_json, [])
        data["raw_transcript"] = rec.raw_transcript
        data["segments"] = expand_coarse_segments(raw_segs, total_duration=float(rec.duration_seconds or 0.0))
        data["visual_ocr_text"] = rec.visual_ocr_text
        data["polished_text"] = rec.polished_text
        data["structured"] = _safe_json_loads(rec.structured_json, {})
    else:
        structured = _safe_json_loads(rec.structured_json, {})
        data["summary"] = str(structured.get("summary") or "")[:240]
        data["polished_preview"] = (rec.polished_text or rec.raw_transcript or "")[:200]
    return data


def serialize_batch_job(job: TranscriptBatchJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "name": job.name,
        "platform": job.platform,
        "source_kind": job.source_kind,
        "items": _safe_json_loads(job.item_refs_json, []),
        "preset_id": job.preset_id,
        "total_count": int(job.total_count or 0),
        "done_count": int(job.done_count or 0),
        "failed_count": int(job.failed_count or 0),
        "skipped_count": int(job.skipped_count or 0),
        "status": job.status,
        "cancel_requested": bool(job.cancel_requested),
        "error": job.error or "",
        "created_at": utc_iso(job.created_at),
        "started_at": utc_iso(job.started_at),
        "finished_at": utc_iso(job.finished_at),
    }


def recover_interrupted_transcripts() -> int:
    """服务启动时将上次未完成的转写/分析任务安全标记为中断，不自动重放计费调用。"""
    now = datetime.utcnow()
    recovered = 0
    with get_session() as session:
        rows = session.exec(
            select(ContentTranscript).where(ContentTranscript.status.in_(tuple(ACTIVE_TRANSCRIPT_STATUSES)))
        ).all()
        for row in rows:
            row.status = "failed"
            row.error = "服务重启，上次文案提取任务已安全中断，可点击重新提取"
            row.updated_at = now
            row.finished_at = now
            session.add(row)
            recovered += 1

        batches = session.exec(
            select(TranscriptBatchJob).where(TranscriptBatchJob.status.in_(("queued", "running")))
        ).all()
        for b in batches:
            b.status = "failed"
            b.error = "服务重启，批量文案提取任务已安全中断"
            b.finished_at = now
            session.add(b)
            recovered += 1

        if recovered:
            session.commit()
    return recovered


def _emit_transcript_sse(rec: ContentTranscript) -> None:
    progress_hub.emit_event(
        "transcript_updated",
        {
            "id": rec.id,
            "source_kind": rec.source_kind,
            "source_id": rec.source_id,
            "platform": rec.platform,
            "status": rec.status,
            "analysis_preset": rec.analysis_preset,
            "error": rec.error,
        },
    )


def _update_progress(
    rec_id: int,
    *,
    title: str,
    platform: str,
    source_kind: str,
    source_id: int,
    status: str,
    phase: str,
    phase_label: str,
    percent: float | None = None,
    detail: str = "",
    error: str = "",
    immediate: bool = False,
) -> None:
    progress_hub.upsert(
        f"transcript:{rec_id}",
        immediate=immediate,
        category="transcript",
        title=(title or f"文案提取 #{rec_id}")[:120],
        platform=platform,
        source_tab="media-hub",
        status=status,
        phase=phase,
        phase_label=phase_label,
        detail=detail,
        error=error,
        determinate=percent is not None,
        percent=percent,
        cancelable=status in {"queued", "running"},
        extra={
            "transcript_id": rec_id,
            "source_kind": source_kind,
            "source_id": source_id,
        },
    )


def cancel_transcript(transcript_id: int) -> dict[str, Any]:
    ev = _cancel_events.get(transcript_id)
    if ev is not None:
        ev.set()
    task = app_runtime._transcript_tasks.get(f"transcript:{transcript_id}")
    if task is not None and not task.done():
        task.cancel()
    now = datetime.utcnow()
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise ValueError("文案提取记录不存在")
        if rec.status in ACTIVE_TRANSCRIPT_STATUSES:
            rec.status = "canceled"
            rec.error = "已手动取消"
            rec.updated_at = now
            rec.finished_at = now
            session.add(rec)
            session.commit()
            session.refresh(rec)
            _update_progress(
                rec.id,
                title=rec.title or f"文案提取 #{rec.id}",
                platform=rec.platform,
                source_kind=rec.source_kind,
                source_id=rec.source_id,
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                immediate=True,
            )
            _emit_transcript_sse(rec)
        return serialize_transcript(rec)


def cancel_batch_job(batch_id: int) -> dict[str, Any]:
    ev = _batch_cancel_events.get(batch_id)
    if ev is not None:
        ev.set()
    now = datetime.utcnow()
    with get_session() as session:
        job = session.get(TranscriptBatchJob, batch_id)
        if not job:
            raise ValueError("批量提取任务不存在")
        job.cancel_requested = True
        if job.status in {"queued", "running"}:
            job.status = "canceled"
            job.finished_at = now
            session.add(job)
            session.commit()
            session.refresh(job)
        progress_hub.upsert(
            f"transcript_batch:{batch_id}",
            status="canceled",
            phase="canceled",
            phase_label="批量提取已取消",
            cancelable=False,
            immediate=True,
        )
        return serialize_batch_job(job)


def _find_cached_asr_by_sha256(media_sha256: str, exclude_id: int) -> ContentTranscript | None:
    if not media_sha256:
        return None
    with get_session() as session:
        rows = session.exec(
            select(ContentTranscript)
            .where(
                ContentTranscript.media_sha256 == media_sha256,
                ContentTranscript.id != exclude_id,
                ContentTranscript.status == "done",
            )
            .order_by(ContentTranscript.id.desc())
            .limit(5)
        ).all()
        for r in rows:
            if (r.raw_transcript or "").strip() or (r.visual_ocr_text or "").strip():
                return r
    return None


async def _execute_transcript_job(
    transcript_id: int,
    *,
    preset_id: str,
    custom_instruction: str = "",
    force_asr: bool = False,
    include_comments: bool | None = None,
    channel_id: str = "",
    model_override: str = "",
    reanalyze_only: bool = False,
    cancel_event: threading.Event,
) -> ContentTranscript:
    cfg = get_transcript_settings()
    sem = _get_job_semaphore(cfg.max_concurrent_jobs)
    use_comments = cfg.include_comments if include_comments is None else bool(include_comments)

    async with sem:
        if cancel_event.is_set():
            cancel_transcript(transcript_id)
            with get_session() as s:
                return s.get(ContentTranscript, transcript_id)

        with get_session() as session:
            rec = session.get(ContentTranscript, transcript_id)
            if not rec:
                raise MediaPrepError("文案记录已被删除")
            source_kind = rec.source_kind
            source_id = rec.source_id
            rec.status = "analyzing" if reanalyze_only else "preparing"
            rec.error = ""
            rec.analysis_preset = preset_id or cfg.default_preset_id
            rec.updated_at = datetime.utcnow()
            session.add(rec)
            session.commit()
            session.refresh(rec)
            _emit_transcript_sse(rec)

        display_title = (rec.title or f"{rec.platform} 作品 #{source_id}").splitlines()[0][:80]
        _update_progress(
            transcript_id,
            title=display_title,
            platform=rec.platform,
            source_kind=source_kind,
            source_id=source_id,
            status="running",
            phase="analyzing" if reanalyze_only else "preparing",
            phase_label="正在准备复用已有转写文本…" if reanalyze_only else "正在解析媒体与探测原生字幕…",
            percent=65.0 if reanalyze_only else 10.0,
            immediate=True,
        )

        try:
            ctx = await run_in_media_pool(
                resolve_source_context,
                source_kind,
                source_id,
                include_comments=use_comments,
                comment_limit=15,
            )

            raw_transcript = rec.raw_transcript if reanalyze_only else ""
            segments: list[dict[str, Any]] = _safe_json_loads(rec.segments_json, []) if reanalyze_only else []
            visual_ocr_text = rec.visual_ocr_text if reanalyze_only else ""
            extract_source = rec.extract_source if reanalyze_only else ""
            asr_provider = rec.asr_provider if reanalyze_only else ""
            asr_model = rec.asr_model if reanalyze_only else ""
            language = rec.language if reanalyze_only else ""
            duration_seconds = float(rec.duration_seconds or ctx.duration_seconds or 0.0)
            media_sha256 = rec.media_sha256
            usage_acc: dict[str, Any] = {}
            prev_usage_init = _safe_json_loads(rec.usage_json, {}) if reanalyze_only else {}
            prev_diag = prev_usage_init.get("diagnostics") if isinstance(prev_usage_init.get("diagnostics"), dict) else {}
            diag: dict[str, Any] = (
                {
                    **prev_diag,
                    "reanalyze_only": True,
                    "force_asr": bool(force_asr),
                    "llm_skipped_reason": "",
                    "warnings": [
                        w for w in (prev_diag.get("warnings") or [])
                        if isinstance(w, str) and "AI 精校字数" not in w
                    ],
                }
                if reanalyze_only and prev_diag
                else {
                    "reanalyze_only": bool(reanalyze_only),
                    "force_asr": bool(force_asr),
                    "asr_mode": cfg.asr_mode,
                    "asr_configured": False,
                    "asr_skipped_reason": "",
                    "asr_error": "",
                    "asr_chunks": 0,
                    "vision_frames": 0,
                    "vision_model": "",
                    "vision_error": "",
                    "llm_skipped_reason": "",
                    "reused_sha256": False,
                    "warnings": [],
                }
            )

            if not reanalyze_only:
                if ctx.local_files:
                    media_sha256 = await run_in_media_pool(compute_media_sha256, ctx.local_files)

                # 1) SHA-256 指纹去重短路：同视频绝不重复调用付费 ASR
                asr_cfg_pre = resolve_runtime_asr()
                asr_ready_now = (
                    asr_cfg_pre["mode"] == "multimodal_audio"
                    or (asr_cfg_pre["mode"] == "openai_whisper" and bool(asr_cfg_pre.get("base_url")))
                )
                diag["asr_mode"] = str(asr_cfg_pre.get("mode") or cfg.asr_mode)
                diag["asr_configured"] = bool(asr_ready_now)
                cached = None if force_asr else _find_cached_asr_by_sha256(media_sha256, transcript_id)
                # 若历史缓存仅有视觉抽帧/标题而当前已配置有效 ASR，则不复用残缺视觉缓存，改跑真正语音转写
                if (
                    cached is not None
                    and ctx.media_type == "video"
                    and asr_ready_now
                    and not (cached.raw_transcript or "").strip()
                ):
                    cached = None
                if cached is not None:
                    raw_transcript = cached.raw_transcript
                    segments = _safe_json_loads(cached.segments_json, [])
                    visual_ocr_text = cached.visual_ocr_text
                    extract_source = cached.extract_source
                    asr_provider = cached.asr_provider
                    asr_model = cached.asr_model
                    language = cached.language
                    duration_seconds = float(cached.duration_seconds or duration_seconds)
                    usage_acc["reused_sha256"] = True
                    diag["reused_sha256"] = True
                else:
                    # 2) L0 原生字幕优先短路（0 成本，瞬间完成）
                    native_segs: list[dict[str, Any]] = []
                    if not force_asr and ctx.media_type in {"video", "audio"}:
                        for sub_path in ctx.subtitle_files:
                            native_segs = await run_in_media_pool(read_subtitle_file, sub_path)
                            if native_segs:
                                break
                        if not native_segs and ctx.local_files:
                            native_segs = await run_in_media_pool(
                                extract_embedded_soft_subtitle, ctx.local_files[0]
                            )

                    if native_segs:
                        segments = native_segs
                        raw_transcript = segments_to_plain_text(native_segs)
                        extract_source = "subtitle_native"
                        if duration_seconds <= 0 and native_segs:
                            duration_seconds = float(native_segs[-1].get("end") or 0.0)
                    else:
                        # 2B) 抖音官方 CLI 视频文案快速通道（免抽音/免 ASR，拿不到自动回退本地转写）
                        app_cfg = app_runtime.cfg
                        app_eng = getattr(app_cfg, "engine", None) if app_cfg is not None else None
                        if (
                            not force_asr
                            and ctx.platform == "douyin"
                            and ctx.media_type == "video"
                            and str(ctx.item_key or "").strip().isdigit()
                            and app_eng is not None
                            and bool(getattr(app_eng, "douyin_open_cli_enabled", False))
                            and bool(getattr(app_eng, "douyin_open_cli_use_for_transcript", True))
                        ):
                            from app.platforms.douyin.open_cli import (
                                DouyinOpenCliClient,
                                find_douyin_open_cli,
                                list_authorized_account_ids,
                            )
                            cli_path = str(getattr(app_eng, "douyin_open_cli_path", "") or "")
                            data_dir = Path(getattr(app_cfg, "db_path", "./data/creatorhub.db")).expanduser().resolve().parent
                            auth_ids = list_authorized_account_ids(data_dir)
                            if auth_ids and find_douyin_open_cli(cli_path):
                                _update_progress(
                                    transcript_id,
                                    title=display_title,
                                    platform=ctx.platform,
                                    source_kind=source_kind,
                                    source_id=source_id,
                                    status="running",
                                    phase="transcribing",
                                    phase_label="正在尝试通过抖音官方 CLI 直取视频高质量文案…",
                                    percent=20.0,
                                )
                                cli_client = DouyinOpenCliClient(
                                    binary_path=cli_path,
                                    data_dir=data_dir,
                                    account_id=auth_ids[0],
                                    timeout_seconds=float(
                                        getattr(app_eng, "douyin_open_cli_timeout_seconds", 120) or 120
                                    ),
                                )
                                cli_text, cli_err = await cli_client.fetch_video_text(str(ctx.item_key).strip())
                                if cli_text:
                                    raw_transcript = cli_text
                                    extract_source = "douyin_open_cli"
                                    asr_provider = "douyin-open-cli"
                                    asr_model = "high_quality_text"
                                    if duration_seconds <= 0 and ctx.local_files:
                                        try:
                                            probe_info = await run_in_media_pool(
                                                probe_media_streams, ctx.local_files[0]
                                            )
                                            if float(probe_info.get("duration") or 0.0) > 0:
                                                duration_seconds = float(probe_info["duration"])
                                        except Exception:
                                            pass
                                elif cli_err:
                                    log.info(
                                        "抖音官方 CLI 文案直取未命中(%s)，自动回退本地转写: item=%s",
                                        cli_err[:120], ctx.item_key,
                                    )

                    if raw_transcript:
                        pass
                    elif ctx.media_type == "images" and ctx.local_files:
                        # 3A) 图文/图集：压缩图片 -> 多模态视觉提取画面文字
                        with get_session() as s:
                            r_row = s.get(ContentTranscript, transcript_id)
                            if r_row:
                                r_row.status = "transcribing"
                                r_row.updated_at = datetime.utcnow()
                                s.add(r_row)
                                s.commit()
                                _emit_transcript_sse(r_row)

                        _update_progress(
                            transcript_id,
                            title=display_title,
                            platform=ctx.platform,
                            source_kind=source_kind,
                            source_id=source_id,
                            status="running",
                            phase="transcribing",
                            phase_label=f"正在压缩并识别图集画面文字（共 {min(9, len(ctx.local_files))} 张）…",
                            percent=35.0,
                        )
                        vision_route = resolve_runtime_vision(cfg)
                        if vision_route:
                            uris = await run_in_media_pool(
                                compress_images_to_data_uris, ctx.local_files, max_images=9
                            )
                            if uris:
                                try:
                                    v_text, v_usage = await extract_visual_text_vlm(
                                        uris,
                                        platform=ctx.platform,
                                        title=ctx.title,
                                        media_type="images",
                                        route=vision_route,
                                    )
                                    visual_ocr_text = v_text
                                    extract_source = "ocr_vlm"
                                    asr_provider = str(vision_route.get("source_label") or "")
                                    asr_model = str(vision_route.get("model") or "")
                                    usage_acc["vision"] = v_usage
                                except TranscriptAsrError as v_exc:
                                    if not ctx.title.strip():
                                        raise
                                    log.warning("图集视觉提取降级为原描述文本: %s", v_exc)
                                    extract_source = "metadata_only"
                        elif ctx.title.strip():
                            extract_source = "metadata_only"
                        else:
                            raise MediaPrepError(
                                "图集画面文字识别需要配置视觉大模型：请前往「设置 → 文案提取」或「AI 助手」配置支持图片输入的模型渠道"
                            )

                    elif ctx.media_type in {"video", "audio"} and ctx.local_files:
                        # 3B) 视频/音频：FFmpeg 无黑框抽音静音切片 + ASR 转写 + 无声/花字关键帧视觉兜底
                        with get_session() as s:
                            r_row = s.get(ContentTranscript, transcript_id)
                            if r_row:
                                r_row.status = "transcribing"
                                r_row.updated_at = datetime.utcnow()
                                s.add(r_row)
                                s.commit()
                                _emit_transcript_sse(r_row)

                        asr_cfg = resolve_runtime_asr()
                        asr_has_endpoint = (
                            asr_cfg["mode"] == "multimodal_audio"
                            or (asr_cfg["mode"] == "openai_whisper" and bool(asr_cfg.get("base_url")))
                        )
                        if asr_cfg["mode"] != "subtitle_only" and asr_has_endpoint:
                            _update_progress(
                                transcript_id,
                                title=display_title,
                                platform=ctx.platform,
                                source_kind=source_kind,
                                source_id=source_id,
                                status="running",
                                phase="preparing",
                                phase_label="正在使用 FFmpeg 抽取 16kHz 音频与静音检测…",
                                percent=22.0,
                            )
                            with tempfile.TemporaryDirectory(prefix="ch-asr-") as tmp_dir:
                                chunks, probed_dur, has_audio = await run_in_media_pool(
                                    extract_and_slice_audio,
                                    ctx.local_files[0],
                                    work_dir=Path(tmp_dir),
                                    cancel_event=cancel_event,
                                )
                                if probed_dur > 0:
                                    duration_seconds = probed_dur

                                if has_audio and chunks:
                                    def _on_chunk(done_c: int, total_c: int) -> None:
                                        pct = 25.0 + (40.0 * done_c / max(1, total_c))
                                        _update_progress(
                                            transcript_id,
                                            title=display_title,
                                            platform=ctx.platform,
                                            source_kind=source_kind,
                                            source_id=source_id,
                                            status="running",
                                            phase="transcribing",
                                            phase_label=f"正在语音转写（分片 {done_c}/{total_c}）…",
                                            percent=round(pct, 1),
                                        )

                                    _update_progress(
                                        transcript_id,
                                        title=display_title,
                                        platform=ctx.platform,
                                        source_kind=source_kind,
                                        source_id=source_id,
                                        status="running",
                                        phase="transcribing",
                                        phase_label=f"正在调用语音转写服务（共 {len(chunks)} 个音频片）…",
                                        percent=28.0,
                                    )

                                    diag["asr_chunks"] = len(chunks)
                                    try:
                                        if asr_cfg["mode"] == "multimodal_audio":
                                            mm_route = resolve_runtime_llm(
                                                cfg=cfg, channel_id_override=channel_id, model_override=model_override
                                            )
                                            if not mm_route:
                                                raise TranscriptAsrError("多模态音频直出需先配置可用的 AI 模型渠道")
                                            asr_res = await transcribe_audio_multimodal(
                                                chunks,
                                                title=ctx.title,
                                                route=mm_route,
                                                on_chunk_progress=_on_chunk,
                                                cancel_event=cancel_event,
                                            )
                                            extract_source = "multimodal_llm"
                                            asr_provider = str(mm_route.get("source_label") or "")
                                            asr_model = str(mm_route.get("model") or "")
                                            if asr_res.get("usage"):
                                                usage_acc["asr_multimodal"] = asr_res["usage"]
                                        else:
                                            asr_res = await transcribe_audio_chunks(
                                                chunks,
                                                asr_cfg,
                                                on_chunk_progress=_on_chunk,
                                                cancel_event=cancel_event,
                                            )
                                            extract_source = "asr_api"
                                            asr_provider = str(asr_cfg.get("provider_label") or "openai_whisper")
                                            asr_model = str(asr_cfg.get("model") or "")

                                        raw_transcript = str(asr_res.get("text") or "").strip()
                                        segments = list(asr_res.get("segments") or [])
                                        language = str(asr_res.get("language") or "")
                                    except TranscriptAsrError as asr_exc:
                                        diag["asr_error"] = str(asr_exc)[:240]
                                        if ctx.media_type == "video" and resolve_runtime_vision(cfg) and not force_asr:
                                            log.warning("ASR 转写未成功，自动切换画面关键帧视觉识别兜底: %s", asr_exc)
                                            diag["warnings"].append(f"语音转写失败，已降级为关键帧画面识别：{str(asr_exc)[:120]}")
                                        else:
                                            raise
                                elif not has_audio:
                                    diag["asr_skipped_reason"] = "视频不含音轨或音轨为空"
                        else:
                            if asr_cfg["mode"] == "subtitle_only":
                                diag["asr_skipped_reason"] = "当前为「仅用现有 AI 渠道（免语音 Key）」模式，已跳过音频转写"
                            else:
                                diag["asr_skipped_reason"] = "未配置语音转写 (ASR) 接口地址，已跳过音频转写"
                            try:
                                probe_info = await run_in_media_pool(probe_media_streams, ctx.local_files[0])
                                if float(probe_info.get("duration") or 0.0) > 0:
                                    duration_seconds = float(probe_info["duration"])
                            except Exception:
                                pass

                        # 若视频无音轨，或口播转写极少（纯 BGM + 屏幕花字视频），自动采样关键帧做视觉提取
                        compact_len = len(re.sub(r"\s+", "", raw_transcript))
                        if ctx.media_type == "video" and compact_len < 18:
                            vision_route = resolve_runtime_vision(cfg)
                            if vision_route:
                                diag["vision_model"] = str(vision_route.get("model") or "")
                                _update_progress(
                                    transcript_id,
                                    title=display_title,
                                    platform=ctx.platform,
                                    source_kind=source_kind,
                                    source_id=source_id,
                                    status="running",
                                    phase="transcribing",
                                    phase_label="未启用语音转写或口播极少，正在抽取 8 帧关键帧识别画面文字…",
                                    percent=58.0,
                                )
                                frame_uris = await run_in_media_pool(
                                    sample_video_keyframes_data_uris,
                                    ctx.local_files[0],
                                    duration_seconds=duration_seconds,
                                    max_frames=8,
                                )
                                diag["vision_frames"] = len(frame_uris)
                                if frame_uris:
                                    try:
                                        v_text, v_usage = await extract_visual_text_vlm(
                                            frame_uris,
                                            platform=ctx.platform,
                                            title=ctx.title,
                                            media_type="video",
                                            route=vision_route,
                                        )
                                        visual_ocr_text = v_text
                                        usage_acc["vision"] = v_usage
                                        if not raw_transcript:
                                            extract_source = "ocr_vlm"
                                            asr_provider = str(vision_route.get("source_label") or "")
                                            asr_model = str(vision_route.get("model") or "")
                                            diag["warnings"].append(
                                                f"当前未做语音转写，仅抽取了 {len(frame_uris)} 帧视频画面识别硬字幕（并非完整口播原文稿）；"
                                                "如需 100% 完整口播原稿，请在「接口配置」中启用硅基流动 / 本地离线 / Groq 语音转写。"
                                            )
                                    except TranscriptAsrError as v_exc:
                                        diag["vision_error"] = str(v_exc)[:240]
                                        log.warning("关键帧视觉花字识别失败: %s", v_exc)

                        if not raw_transcript and not visual_ocr_text:
                            if diag.get("vision_error"):
                                raise MediaPrepError(
                                    f"该视频未启用语音转写且关键帧视觉提取失败（{diag['vision_error']}）；"
                                    "请点击「接口配置」启用硅基流动 / 本地离线 / Groq 语音转写以提取完整口播原文稿"
                                )
                            if diag.get("asr_error"):
                                raise MediaPrepError(f"语音转写失败且未能提取画面文字：{diag['asr_error']}")
                            if asr_cfg["mode"] == "subtitle_only" or not asr_has_endpoint:
                                raise MediaPrepError(
                                    "该视频未包含原生软字幕且未提取到有效画面文字；请点击「接口配置」开启硅基流动 / 本地离线 / Groq 语音转写以提取口播原文稿"
                                )
                            if not ctx.title.strip():
                                raise MediaPrepError("未能从该媒体中识别到有效人声或画面文字")
                        if not extract_source:
                            extract_source = "metadata_only"

                    else:
                        # 3C) 无本地媒体文件：纯文本动态或已有作品正文可做拆解，否则提示先下载
                        if ctx.media_type == "text" or (ctx.source_kind == "own" and ctx.title.strip()):
                            raw_transcript = ctx.title.strip()
                            extract_source = "metadata_only"
                        else:
                            raise MediaPrepError("该作品媒体尚未下载到本地，请先下载视频/图集文件后再提取文案")

            if cancel_event.is_set():
                cancel_transcript(transcript_id)
                with get_session() as s:
                    return s.get(ContentTranscript, transcript_id)

            # ── 第 3 层：AI 文案精校、爆款拆解与二创改写 ──
            with get_session() as session:
                rec = session.get(ContentTranscript, transcript_id)
                if not rec:
                    raise MediaPrepError("文案记录不存在")
                if not reanalyze_only:
                    rec.title = ctx.title or rec.title
                    rec.author_name = ctx.author_name or rec.author_name
                    rec.platform = ctx.platform or rec.platform
                    rec.item_key = ctx.item_key or rec.item_key
                    rec.media_type = ctx.media_type or rec.media_type
                    rec.duration_seconds = duration_seconds
                    rec.language = language
                    rec.media_sha256 = media_sha256
                    if ctx.local_files:
                        rec.local_media_path = str(ctx.local_files[0])
                        rec.media_paths_json = json.dumps([str(p) for p in ctx.local_files], ensure_ascii=False)
                    rec.extract_source = extract_source
                    rec.asr_provider = asr_provider
                    rec.asr_model = asr_model
                    rec.raw_transcript = raw_transcript
                    rec.segments_json = json.dumps(segments, ensure_ascii=False)
                    rec.visual_ocr_text = visual_ocr_text
                rec.status = "analyzing"
                rec.updated_at = datetime.utcnow()
                session.add(rec)
                session.commit()
                _emit_transcript_sse(rec)

            eff_preset_obj = find_analysis_preset(preset_id or cfg.default_preset_id, cfg)
            is_raw_verbatim = eff_preset_obj.output_kind == "raw_verbatim"

            llm_route = (
                None
                if is_raw_verbatim
                else resolve_runtime_llm(
                    cfg=cfg,
                    channel_id_override=channel_id,
                    model_override=model_override,
                    preset_id=eff_preset_obj.id,
                    extra_instruction=custom_instruction,
                )
            )

            polished_text = ""
            structured: dict[str, Any] = {}
            llm_provider_name = ""
            llm_model_name = ""

            if llm_route is not None:
                preset_obj = llm_route["preset"]
                _update_progress(
                    transcript_id,
                    title=display_title,
                    platform=ctx.platform,
                    source_kind=source_kind,
                    source_id=source_id,
                    status="running",
                    phase="analyzing",
                    phase_label=f"正在执行 AI 解析（{preset_obj.name} · {llm_route['model']}）…",
                    percent=76.0,
                )
                ai_res = await analyze_transcript(
                    platform=ctx.platform,
                    author_name=ctx.author_name,
                    title=ctx.title or rec.title,
                    media_type=ctx.media_type,
                    duration_seconds=duration_seconds,
                    raw_transcript=raw_transcript,
                    segments=segments,
                    visual_ocr_text=visual_ocr_text,
                    comments=ctx.comments,
                    llm_route=llm_route,
                )
                polished_text = ai_res["polished_text"]
                structured = ai_res["structured"]
                llm_provider_name = str(llm_route.get("source_label") or ai_res["provider"])
                llm_model_name = ai_res["model"]
                usage_acc["llm"] = ai_res["usage"]
            else:
                if reanalyze_only and not is_raw_verbatim:
                    raise TranscriptAnalyzeError(
                        "尚未配置可用的 AI 解析模型：请先在右下角「AI 助手」或「设置 → 文案提取」中配置模型渠道"
                    )
                diag["llm_skipped_reason"] = (
                    "已选择「纯原文逐字稿（不改写）」预设，直接输出原始提取文本"
                    if is_raw_verbatim
                    else "已关闭 AI 精校开关或未配置拆解渠道，直接输出原始提取文本"
                )
                polished_text = (raw_transcript or visual_ocr_text or ctx.title or "").strip()
                structured = {
                    "preset_kind": eff_preset_obj.id,
                    "summary": (
                        "当前使用「纯原文逐字稿（不改写）」模式，已完整保留原始提取文本，未做任何 AI 删改。"
                        if is_raw_verbatim
                        else "当前未启用 AI 解析渠道，已直接输出原始转写/画面提取文本。"
                    ),
                    "keywords": [],
                    "hook": "",
                    "pain_points": [],
                    "sections": [],
                    "comment_insights": "",
                    "storyboard": [],
                    "rewrite": {"title": "", "body": "", "topics": []},
                }

            raw_len = len(re.sub(r"\s+", "", raw_transcript or ""))
            ocr_len = len(re.sub(r"\s+", "", visual_ocr_text or ""))
            pol_len = len(re.sub(r"\s+", "", polished_text or ""))
            diag["extract_source"] = extract_source
            diag["raw_chars"] = raw_len
            diag["ocr_chars"] = ocr_len
            diag["polished_chars"] = pol_len
            if (
                eff_preset_obj.output_kind != "cross_platform_rewrite"
                and not is_raw_verbatim
                and raw_len >= 120
                and 0 < pol_len < int(raw_len * 0.65)
            ):
                diag["warnings"].append(
                    f"AI 精校字数（{pol_len} 字）明显少于原始逐字稿（{raw_len} 字），可切换「逐字稿」标签查看 100% 原话，或换用「纯原文逐字稿（不改写）」预设。"
                )
            usage_acc["diagnostics"] = diag

            now = datetime.utcnow()
            with get_session() as session:
                rec = session.get(ContentTranscript, transcript_id)
                if not rec:
                    raise MediaPrepError("文案记录不存在")
                rec.llm_provider = llm_provider_name
                rec.llm_model = llm_model_name
                rec.analysis_preset = preset_id or cfg.default_preset_id
                rec.polished_text = polished_text
                rec.structured_json = json.dumps(structured, ensure_ascii=False)
                prev_usage = _safe_json_loads(rec.usage_json, {})
                prev_usage.update(usage_acc)
                rec.usage_json = json.dumps(prev_usage, ensure_ascii=False)
                rec.status = "done"
                rec.error = ""
                rec.updated_at = now
                rec.finished_at = now
                session.add(rec)
                session.commit()
                session.refresh(rec)

            # Sidecar 自动落盘 (.transcript.md / .srt)
            if cfg.auto_sidecar_md or cfg.auto_sidecar_srt:
                md_p, srt_p = await run_in_io_pool(
                    write_sidecar_files,
                    rec,
                    auto_md=cfg.auto_sidecar_md,
                    auto_srt=cfg.auto_sidecar_srt,
                    sidecar_dir=cfg.sidecar_dir,
                )
                if md_p or srt_p:
                    with get_session() as session:
                        r2 = session.get(ContentTranscript, transcript_id)
                        if r2:
                            if md_p:
                                r2.sidecar_md_path = md_p
                            if srt_p:
                                r2.sidecar_srt_path = srt_p
                            session.add(r2)
                            session.commit()
                            session.refresh(r2)
                            rec = r2

            _update_progress(
                transcript_id,
                title=display_title,
                platform=rec.platform,
                source_kind=source_kind,
                source_id=source_id,
                status="completed",
                phase="completed",
                phase_label="文案提取与 AI 解析完成",
                percent=100.0,
                immediate=True,
            )
            _emit_transcript_sse(rec)
            return rec

        except asyncio.CancelledError:
            cancel_transcript(transcript_id)
            raise
        except Exception as exc:
            safe_err = redact(str(exc) or exc.__class__.__name__)[:500]
            now = datetime.utcnow()
            with get_session() as session:
                rec_err = session.get(ContentTranscript, transcript_id)
                if rec_err and rec_err.status != "canceled":
                    rec_err.status = "failed"
                    rec_err.error = safe_err
                    try:
                        prev_u = _safe_json_loads(rec_err.usage_json, {})
                        if "diag" in locals():
                            diag["last_error"] = safe_err
                            prev_u["diagnostics"] = diag
                            rec_err.usage_json = json.dumps(prev_u, ensure_ascii=False)
                    except Exception:
                        pass
                    rec_err.updated_at = now
                    rec_err.finished_at = now
                    session.add(rec_err)
                    session.commit()
                    session.refresh(rec_err)
                    _update_progress(
                        transcript_id,
                        title=display_title,
                        platform=rec_err.platform,
                        source_kind=source_kind,
                        source_id=source_id,
                        status="failed",
                        phase="failed",
                        phase_label="提取失败",
                        error=safe_err,
                        immediate=True,
                    )
                    _emit_transcript_sse(rec_err)
                    return rec_err
            raise
        finally:
            _cancel_events.pop(transcript_id, None)
            progress_hub.unregister_cancel(f"transcript:{transcript_id}")


def enqueue_extract(
    *,
    source_kind: str,
    source_id: int,
    preset_id: str = "",
    custom_instruction: str = "",
    force_asr: bool = False,
    include_comments: bool | None = None,
    channel_id: str = "",
    model_override: str = "",
) -> dict[str, Any]:
    """创建或复用指定源记录的文案提取任务并异步入队执行。"""
    kind = str(source_kind or "").strip().lower()
    if kind not in {"monitor", "collection", "share", "own", "local"}:
        raise ValueError("不支持的内容来源类型")
    cfg = get_transcript_settings()
    eff_preset = (preset_id or "").strip() or cfg.default_preset_id

    # 先做轻量上下文校验，确保记录存在
    ctx = resolve_source_context(kind, source_id, include_comments=False)

    with get_session() as session:
        existing = session.exec(
            select(ContentTranscript)
            .where(ContentTranscript.source_kind == kind, ContentTranscript.source_id == source_id)
            .order_by(ContentTranscript.id.desc())
        ).first()

        if existing and existing.status in ACTIVE_TRANSCRIPT_STATUSES:
            return {"queued": True, "already_running": True, "transcript": serialize_transcript(existing)}

        now = datetime.utcnow()
        asr_cfg_now = resolve_runtime_asr()
        asr_ready_now = (
            asr_cfg_now["mode"] == "multimodal_audio"
            or (asr_cfg_now["mode"] == "openai_whisper" and bool(asr_cfg_now.get("base_url")))
        )
        if existing and kind != "local":
            rec = existing
            # 若已有转写结果且未要求强制重跑 ASR，直接转入换模板重分析快速通道；
            # 但若为视频且此前仅有视觉抽帧/标题而现在已配好有效 ASR，则重新提取完整口播原文
            has_usable_raw = bool((rec.raw_transcript or "").strip()) or (
                bool((rec.visual_ocr_text or "").strip())
                and not (ctx.media_type == "video" and asr_ready_now)
            )
            reanalyze_fast = has_usable_raw and not force_asr
            rec.analysis_preset = eff_preset
            rec.status = "queued"
            rec.error = ""
            rec.updated_at = now
            rec.finished_at = None
            session.add(rec)
            session.commit()
            session.refresh(rec)
        else:
            reanalyze_fast = False
            if existing and kind == "local":
                rec = existing
                rec.analysis_preset = eff_preset
                rec.status = "queued"
                rec.error = ""
                rec.updated_at = now
                rec.finished_at = None
            else:
                rec = ContentTranscript(
                    source_kind=kind,
                    source_id=source_id,
                    platform=ctx.platform,
                    item_key=ctx.item_key,
                    title=ctx.title,
                    author_name=ctx.author_name,
                    local_media_path=str(ctx.local_files[0]) if ctx.local_files else "",
                    media_paths_json=json.dumps([str(p) for p in ctx.local_files], ensure_ascii=False),
                    media_type=ctx.media_type,
                    duration_seconds=ctx.duration_seconds,
                    analysis_preset=eff_preset,
                    status="queued",
                )
            session.add(rec)
            session.commit()
            session.refresh(rec)

        rec_id = int(rec.id)
        payload = serialize_transcript(rec)

    cancel_ev = threading.Event()
    _cancel_events[rec_id] = cancel_ev
    task_key = f"transcript:{rec_id}"
    _update_progress(
        rec_id,
        title=(ctx.title or f"{ctx.platform} 作品 #{source_id}").splitlines()[0][:80],
        platform=ctx.platform,
        source_kind=kind,
        source_id=source_id,
        status="queued",
        phase="queued",
        phase_label="已加入文案提取队列",
        percent=2.0,
        immediate=True,
    )
    progress_hub.register_cancel(task_key, lambda: cancel_transcript(rec_id))

    async def _runner():
        try:
            await _execute_transcript_job(
                rec_id,
                preset_id=eff_preset,
                custom_instruction=custom_instruction,
                force_asr=force_asr,
                include_comments=include_comments,
                channel_id=channel_id,
                model_override=model_override,
                reanalyze_only=reanalyze_fast,
                cancel_event=cancel_ev,
            )
        except Exception as exc:
            log.debug("文案提取任务 #%s 结束异常: %s", rec_id, exc)
        finally:
            app_runtime._transcript_tasks.pop(task_key, None)

    bg_task = asyncio.create_task(_runner())
    app_runtime._transcript_tasks[task_key] = bg_task
    return {"queued": True, "already_running": False, "reused_transcript": reanalyze_fast, "transcript": payload}


def enqueue_reanalyze(
    transcript_id: int,
    *,
    preset_id: str = "",
    custom_instruction: str = "",
    include_comments: bool | None = None,
    channel_id: str = "",
    model_override: str = "",
) -> dict[str, Any]:
    """在已有转写/视觉文本基础上仅重跑第 3 层 AI 解析（0 语音转写成本）。"""
    cfg = get_transcript_settings()
    eff_preset = (preset_id or "").strip() or cfg.default_preset_id

    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise ValueError("文案提取记录不存在")
        if rec.status in ACTIVE_TRANSCRIPT_STATUSES:
            return {"queued": True, "already_running": True, "transcript": serialize_transcript(rec)}
        has_raw = bool(
            (rec.raw_transcript or "").strip()
            or (rec.visual_ocr_text or "").strip()
            or (rec.title or "").strip()
        )
        reanalyze_only = has_raw
        rec.analysis_preset = eff_preset
        rec.status = "queued"
        rec.error = ""
        rec.updated_at = datetime.utcnow()
        rec.finished_at = None
        session.add(rec)
        session.commit()
        session.refresh(rec)
        payload = serialize_transcript(rec)
        title_str = (rec.title or f"文案重分析 #{rec.id}").splitlines()[0][:80]
        pf = rec.platform
        sk = rec.source_kind
        sid = rec.source_id

    cancel_ev = threading.Event()
    _cancel_events[transcript_id] = cancel_ev
    task_key = f"transcript:{transcript_id}"
    _update_progress(
        transcript_id,
        title=title_str,
        platform=pf,
        source_kind=sk,
        source_id=sid,
        status="queued",
        phase="queued",
        phase_label="准备换模板重新 AI 解析…",
        percent=50.0,
        immediate=True,
    )
    progress_hub.register_cancel(task_key, lambda: cancel_transcript(transcript_id))

    async def _runner():
        try:
            await _execute_transcript_job(
                transcript_id,
                preset_id=eff_preset,
                custom_instruction=custom_instruction,
                force_asr=False,
                include_comments=include_comments,
                channel_id=channel_id,
                model_override=model_override,
                reanalyze_only=reanalyze_only,
                cancel_event=cancel_ev,
            )
        except Exception as exc:
            log.debug("文案重分析 #%s 异常: %s", transcript_id, exc)
        finally:
            app_runtime._transcript_tasks.pop(task_key, None)

    app_runtime._transcript_tasks[task_key] = asyncio.create_task(_runner())
    return {"queued": True, "already_running": False, "transcript": payload}


def create_local_upload_record(
    saved_paths: list[Path],
    *,
    title: str = "",
    platform: str = "generic",
    media_type: str = "video",
    preset_id: str = "",
) -> dict[str, Any]:
    """创建一条 source_kind='local' 记录并落库（不立即入队，便于多视频统一走批量队列）。"""
    if not saved_paths:
        raise ValueError("请至少上传一个媒体文件")
    cfg = get_transcript_settings()
    eff_preset = (preset_id or "").strip() or cfg.default_preset_id
    eff_title = (title or "").strip() or saved_paths[0].stem

    with get_session() as session:
        rec = ContentTranscript(
            source_kind="local",
            source_id=0,
            platform=(platform or "generic").strip().lower() or "generic",
            item_key=saved_paths[0].stem[:64],
            title=eff_title,
            author_name="本地上传",
            local_media_path=str(saved_paths[0].resolve()),
            media_paths_json=json.dumps([str(p.resolve()) for p in saved_paths], ensure_ascii=False),
            media_type=media_type,
            analysis_preset=eff_preset,
            status="queued",
        )
        session.add(rec)
        session.commit()
        session.refresh(rec)
        rec.source_id = int(rec.id)
        session.add(rec)
        session.commit()
        session.refresh(rec)
        return serialize_transcript(rec, include_heavy=False)


def enqueue_local_upload_extract(
    saved_paths: list[Path],
    *,
    title: str = "",
    platform: str = "generic",
    media_type: str = "video",
    preset_id: str = "",
    custom_instruction: str = "",
    channel_id: str = "",
    model_override: str = "",
) -> dict[str, Any]:
    """针对用户直接上传的本地视频/音频/图集创建 source_kind='local' 记录并异步提取。"""
    cfg = get_transcript_settings()
    eff_preset = (preset_id or "").strip() or cfg.default_preset_id
    created = create_local_upload_record(
        saved_paths,
        title=title,
        platform=platform,
        media_type=media_type,
        preset_id=eff_preset,
    )
    return enqueue_extract(
        source_kind="local",
        source_id=int(created["id"]),
        preset_id=eff_preset,
        custom_instruction=custom_instruction,
        force_asr=False,
        include_comments=False,
        channel_id=channel_id,
        model_override=model_override,
    )


def enqueue_batch_extract(
    items: list[dict[str, Any]],
    *,
    name: str = "",
    preset_id: str = "",
    force_asr: bool = False,
    include_comments: bool | None = None,
    channel_id: str = "",
    model_override: str = "",
) -> dict[str, Any]:
    """创建批量文案提取队列任务（有界并发、实时总进度与随时取消）。"""
    cleaned_refs: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for raw in items:
        sk = str(raw.get("source_kind") or "").strip().lower()
        sid = int(raw.get("source_id") or raw.get("id") or 0)
        if sk in {"monitor", "collection", "share", "own", "local"} and sid > 0 and (sk, sid) not in seen:
            seen.add((sk, sid))
            cleaned_refs.append({"source_kind": sk, "source_id": sid})

    if not cleaned_refs:
        raise ValueError("请至少选择一条要提取文案的作品记录")
    if len(cleaned_refs) > 200:
        raise ValueError("单次批量提取最多支持 200 条记录")

    cfg = get_transcript_settings()
    eff_preset = (preset_id or "").strip() or cfg.default_preset_id
    preset_obj = find_analysis_preset(eff_preset, cfg)
    kinds = {r["source_kind"] for r in cleaned_refs}
    batch_sk = next(iter(kinds)) if len(kinds) == 1 else "mixed"

    with get_session() as session:
        job = TranscriptBatchJob(
            name=(name or "").strip() or f"批量文案提取（{len(cleaned_refs)} 条 · {preset_obj.name}）",
            platform="",
            source_kind=batch_sk,
            item_refs_json=json.dumps(cleaned_refs, ensure_ascii=False),
            preset_id=eff_preset,
            total_count=len(cleaned_refs),
            status="queued",
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        batch_id = int(job.id)
        job_dict = serialize_batch_job(job)

    batch_cancel = threading.Event()
    _batch_cancel_events[batch_id] = batch_cancel
    batch_key = f"transcript_batch:{batch_id}"

    progress_hub.upsert(
        batch_key,
        immediate=True,
        category="transcript_batch",
        title=job_dict["name"],
        source_tab="media-hub",
        status="running",
        phase="running",
        phase_label=f"排队准备批量提取（0/{len(cleaned_refs)}）",
        determinate=True,
        percent=0.0,
        current=0,
        total=len(cleaned_refs),
        unit="items",
        cancelable=True,
        extra={"batch_id": batch_id},
    )
    progress_hub.register_cancel(batch_key, lambda: cancel_batch_job(batch_id))

    async def _batch_runner() -> None:
        now_start = datetime.utcnow()
        with get_session() as s:
            jb = s.get(TranscriptBatchJob, batch_id)
            if jb:
                jb.status = "running"
                jb.started_at = now_start
                s.add(jb)
                s.commit()

        done_cnt = 0
        fail_cnt = 0
        skip_cnt = 0
        fail_reasons: list[str] = []
        total = len(cleaned_refs)
        asr_cfg_batch = resolve_runtime_asr()
        asr_ready_batch = (
            asr_cfg_batch["mode"] == "multimodal_audio"
            or (asr_cfg_batch["mode"] == "openai_whisper" and bool(asr_cfg_batch.get("base_url")))
        )

        try:
            for idx, ref in enumerate(cleaned_refs):
                if batch_cancel.is_set():
                    break
                sk = ref["source_kind"]
                sid = ref["source_id"]

                progress_hub.upsert(
                    batch_key,
                    status="running",
                    phase="running",
                    phase_label=f"正在处理第 {idx + 1}/{total} 条（成功 {done_cnt} · 失败 {fail_cnt}）",
                    current=done_cnt + fail_cnt + skip_cnt,
                    total=total,
                    unit="items",
                )

                # 先准备或复用 ContentTranscript 记录
                try:
                    ctx = await run_in_media_pool(resolve_source_context, sk, sid, include_comments=False)
                except Exception as ctx_exc:
                    fail_cnt += 1
                    if len(fail_reasons) < 5:
                        fail_reasons.append(f"{sk}:{sid} {str(ctx_exc)[:80]}")
                    continue

                with get_session() as s:
                    existing = s.exec(
                        select(ContentTranscript)
                        .where(ContentTranscript.source_kind == sk, ContentTranscript.source_id == sid)
                        .order_by(ContentTranscript.id.desc())
                    ).first()
                    has_real_content = bool(
                        existing
                        and (
                            (existing.raw_transcript or "").strip()
                            or (existing.visual_ocr_text or "").strip()
                            or (existing.polished_text or "").strip()
                        )
                    )
                    # 若是视频且历史仅通过视觉抽帧/标题兜底，现在已配置有效 ASR，则不跳过而是升级为完整语音转写
                    needs_asr_upgrade = bool(
                        existing
                        and ctx.media_type == "video"
                        and asr_ready_batch
                        and not (existing.raw_transcript or "").strip()
                    )
                    if (
                        existing
                        and existing.status == "done"
                        and existing.analysis_preset == eff_preset
                        and has_real_content
                        and not needs_asr_upgrade
                        and not force_asr
                    ):
                        skip_cnt += 1
                        jb = s.get(TranscriptBatchJob, batch_id)
                        if jb:
                            jb.skipped_count = skip_cnt
                            s.add(jb)
                            s.commit()
                        continue

                    if existing:
                        t_rec = existing
                        re_fast = bool(
                            ((t_rec.raw_transcript or "").strip() or (
                                (t_rec.visual_ocr_text or "").strip() and not needs_asr_upgrade
                            ))
                            and not force_asr
                        )
                        t_rec.analysis_preset = eff_preset
                        t_rec.status = "queued"
                        t_rec.error = ""
                        t_rec.updated_at = datetime.utcnow()
                        s.add(t_rec)
                        s.commit()
                        s.refresh(t_rec)
                    else:
                        re_fast = False
                        t_rec = ContentTranscript(
                            source_kind=sk,
                            source_id=sid,
                            platform=ctx.platform,
                            item_key=ctx.item_key,
                            title=ctx.title,
                            author_name=ctx.author_name,
                            local_media_path=str(ctx.local_files[0]) if ctx.local_files else "",
                            media_paths_json=json.dumps([str(p) for p in ctx.local_files], ensure_ascii=False),
                            media_type=ctx.media_type,
                            duration_seconds=ctx.duration_seconds,
                            analysis_preset=eff_preset,
                            status="queued",
                        )
                        s.add(t_rec)
                        s.commit()
                        s.refresh(t_rec)
                    tid = int(t_rec.id)

                item_cancel = threading.Event()
                _cancel_events[tid] = item_cancel
                try:
                    res_rec = await _execute_transcript_job(
                        tid,
                        preset_id=eff_preset,
                        force_asr=force_asr,
                        include_comments=include_comments,
                        channel_id=channel_id,
                        model_override=model_override,
                        reanalyze_only=re_fast,
                        cancel_event=item_cancel,
                    )
                    if res_rec and res_rec.status == "done":
                        done_cnt += 1
                    else:
                        fail_cnt += 1
                        if len(fail_reasons) < 5:
                            err_txt = (res_rec.error if res_rec else "") or "未知错误"
                            item_lbl = (ctx.title or f"{sk}:{sid}").splitlines()[0][:24]
                            fail_reasons.append(f"《{item_lbl}》{err_txt[:90]}")
                except Exception as item_exc:
                    fail_cnt += 1
                    if len(fail_reasons) < 5:
                        item_lbl = (ctx.title or f"{sk}:{sid}").splitlines()[0][:24]
                        fail_reasons.append(f"《{item_lbl}》{str(item_exc)[:90]}")

                with get_session() as s:
                    jb = s.get(TranscriptBatchJob, batch_id)
                    if jb:
                        jb.done_count = done_cnt
                        jb.failed_count = fail_cnt
                        jb.skipped_count = skip_cnt
                        s.add(jb)
                        s.commit()

            fin_now = datetime.utcnow()
            final_status = (
                "canceled"
                if batch_cancel.is_set()
                else ("failed" if (fail_cnt > 0 and done_cnt == 0 and skip_cnt == 0) else ("partial" if fail_cnt > 0 else "done"))
            )
            fail_summary = "；".join(fail_reasons)[:480]
            with get_session() as s:
                jb = s.get(TranscriptBatchJob, batch_id)
                if jb:
                    jb.done_count = done_cnt
                    jb.failed_count = fail_cnt
                    jb.skipped_count = skip_cnt
                    jb.status = final_status
                    jb.error = fail_summary
                    jb.finished_at = fin_now
                    s.add(jb)
                    s.commit()

            hub_status = (
                "canceled"
                if final_status == "canceled"
                else ("failed" if final_status == "failed" else "completed")
            )
            progress_hub.upsert(
                batch_key,
                immediate=True,
                status=hub_status,
                phase=hub_status,
                phase_label=f"批量提取结束：成功 {done_cnt} · 跳过已提取 {skip_cnt}" + (f" · 失败 {fail_cnt}" if fail_cnt else ""),
                detail=fail_summary if fail_summary else "",
                error=fail_summary if final_status == "failed" else "",
                current=total,
                total=total,
                percent=100.0 if hub_status == "completed" else None,
                cancelable=False,
            )
        finally:
            _batch_cancel_events.pop(batch_id, None)
            progress_hub.unregister_cancel(batch_key)
            app_runtime._transcript_tasks.pop(batch_key, None)

    app_runtime._transcript_tasks[batch_key] = asyncio.create_task(_batch_runner())
    return {"queued": True, "batch": job_dict}
