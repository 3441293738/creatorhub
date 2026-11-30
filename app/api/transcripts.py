"""全平台视频/图文内容文案提取与 AI 拆解 HTTP API 路由。"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any
from urllib.parse import quote
import uuid

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field as PydanticField, ValidationError
from sqlmodel import select

from app.agent.privacy import redact
from app.db import get_session
from app.models import ContentTranscript, TranscriptBatchJob
from app.progress_hub import run_in_io_pool
from app.transcript.analyzer import TranscriptAnalyzeError, test_llm_connection
from app.transcript.asr import TranscriptAsrError, test_asr_connection
from app.transcript.config import (
    TranscriptSettingsUpdate,
    get_transcript_settings,
    public_transcript_settings,
    resolve_runtime_asr,
    resolve_runtime_llm,
    save_transcript_settings,
)
from app.transcript.export import (
    REPORT_MIME,
    build_transcripts_workbook,
    render_transcript_markdown,
    render_transcript_srt,
    render_transcript_txt,
    write_sidecar_files,
)
from app.transcript.media_prep import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    MEDIA_EXTENSIONS,
    MediaPrepError,
    VIDEO_EXTENSIONS,
)
from app.transcript.pipeline import (
    ACTIVE_TRANSCRIPT_STATUSES,
    cancel_batch_job,
    cancel_transcript,
    enqueue_batch_extract,
    enqueue_extract,
    enqueue_local_upload_extract,
    enqueue_reanalyze,
    serialize_batch_job,
    serialize_transcript,
)

router = APIRouter()

TRANSCRIPT_UPLOAD_DIR = Path("./data/uploads/transcripts")
MAX_UPLOAD_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GB 上限


def _write_chunk(handle, data: bytes) -> None:
    handle.write(data)


def _validation_http_error(exc: ValidationError) -> HTTPException:
    details = exc.errors(include_url=False, include_context=False, include_input=False)
    return HTTPException(422, details)


# ─────────────────── 设置与 ASR 连通性测试 ───────────────────

@router.get("/api/transcripts/settings")
async def get_settings_endpoint(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return public_transcript_settings()


@router.put("/api/transcripts/settings")
async def put_settings_endpoint(body: dict = Body(...)):
    try:
        parsed = TranscriptSettingsUpdate.model_validate(body)
        saved = save_transcript_settings(parsed)
        return public_transcript_settings(saved)
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class AsrTestIn(BaseModel):
    settings: TranscriptSettingsUpdate | None = None


@router.post("/api/transcripts/test-asr")
async def test_asr_endpoint(body: AsrTestIn | None = Body(default=None)):
    draft = body.settings if body else None
    try:
        asr_cfg = resolve_runtime_asr(draft=draft)
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        if asr_cfg["mode"] == "subtitle_only" or (asr_cfg["mode"] == "openai_whisper" and not asr_cfg.get("base_url")):
            llm_route = resolve_runtime_llm(draft=draft)
            llm_res = await test_llm_connection(llm_route)
            if llm_res.get("ok"):
                return {
                    "ok": True,
                    "detail": f"当前为免额外语音 Key 模式（原生字幕 + 画面字幕视觉兜底）· {llm_res.get('detail', '')}",
                }
            return {"ok": False, "error": llm_res.get("error") or "AI 拆解渠道未就绪"}
        result = await test_asr_connection(asr_cfg)
        return result
    except (TranscriptAsrError, TranscriptAnalyzeError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc) or exc.__class__.__name__)}


@router.post("/api/transcripts/test-setup")
async def test_setup_endpoint(body: AsrTestIn | None = Body(default=None)):
    """一键全链路自检：同时验证语音提取模式与 AI 拆解模型连通性。"""
    draft = body.settings if body else None
    try:
        asr_cfg = resolve_runtime_asr(draft=draft)
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    asr_part: dict[str, Any]
    if asr_cfg["mode"] == "subtitle_only" or (asr_cfg["mode"] == "openai_whisper" and not asr_cfg.get("base_url")):
        asr_part = {
            "ok": True,
            "skipped": True,
            "detail": "免语音接口模式（优先直读原生字幕，无软字幕视频自动提取画面硬字幕/花字）",
        }
    elif asr_cfg["mode"] == "multimodal_audio":
        asr_part = {
            "ok": True,
            "skipped": True,
            "detail": "多模态音频直出模式（音频直接交由所选多模态模型识别）",
        }
    else:
        try:
            asr_part = await test_asr_connection(asr_cfg)
        except TranscriptAsrError as exc:
            asr_part = {"ok": False, "error": str(exc)}
        except Exception as exc:
            asr_part = {"ok": False, "error": redact(str(exc) or exc.__class__.__name__)}

    llm_part: dict[str, Any]
    llm_enabled = draft.llm_enabled if draft is not None else get_transcript_settings().llm_enabled
    if not llm_enabled:
        llm_part = {"ok": True, "skipped": True, "detail": "AI 拆解开关已关闭（仅输出逐字稿）"}
    else:
        try:
            llm_route = resolve_runtime_llm(draft=draft)
            llm_part = await test_llm_connection(llm_route)
        except (TranscriptAnalyzeError, ValueError) as exc:
            llm_part = {"ok": False, "error": str(exc)}
        except Exception as exc:
            llm_part = {"ok": False, "error": redact(str(exc) or exc.__class__.__name__)}

    both_ok = bool(asr_part.get("ok") and llm_part.get("ok"))
    summary_parts = [
        asr_part.get("detail") or f"语音层：{asr_part.get('error')}",
        llm_part.get("detail") or f"AI 拆解层：{llm_part.get('error')}",
    ]
    return {
        "ok": both_ok,
        "asr": asr_part,
        "llm": llm_part,
        "detail": " ｜ ".join(p for p in summary_parts if p),
        "error": "" if both_ok else "；".join(
            p for p in [asr_part.get("error"), llm_part.get("error")] if p
        ),
    }


# ─────────────────── 单条提取、本地上传提取与换模板重分析 ───────────────────

class ExtractRequestIn(BaseModel):
    source_kind: str
    source_id: int = PydanticField(gt=0)
    preset_id: str = ""
    custom_instruction: str = ""
    force_asr: bool = False
    include_comments: bool | None = None
    channel_id: str = ""
    model: str = ""


@router.post("/api/transcripts/extract")
async def extract_transcript_endpoint(body: ExtractRequestIn):
    try:
        return enqueue_extract(
            source_kind=body.source_kind,
            source_id=body.source_id,
            preset_id=body.preset_id,
            custom_instruction=body.custom_instruction,
            force_asr=body.force_asr,
            include_comments=body.include_comments,
            channel_id=body.channel_id,
            model_override=body.model,
        )
    except (ValueError, MediaPrepError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/transcripts/extract-upload")
async def extract_upload_endpoint(
    files: list[UploadFile] = File(...),
    title: str = Form(""),
    platform: str = Form("generic"),
    preset_id: str = Form(""),
    custom_instruction: str = Form(""),
    channel_id: str = Form(""),
    model: str = Form(""),
):
    if not files:
        raise HTTPException(400, "请选择要提取文案的本地视频、音频或图片文件")
    if len(files) > 18:
        raise HTTPException(400, "单次最多上传 18 个文件")

    TRANSCRIPT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved_paths: list[Path] = []
    total_written = 0
    exts: set[str] = set()

    try:
        for uf in files:
            ext = Path(uf.filename or "").suffix.lower()
            if ext not in MEDIA_EXTENSIONS:
                raise HTTPException(400, f"不支持的媒体格式：{uf.filename or ext}（支持常见视频/音频/图片）")
            exts.add(ext)
            safe_name = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
            dest = TRANSCRIPT_UPLOAD_DIR / safe_name
            with dest.open("wb") as out_fh:
                while chunk := await uf.read(1 << 20):
                    total_written += len(chunk)
                    if total_written > MAX_UPLOAD_TOTAL_BYTES:
                        raise HTTPException(413, "上传媒体总大小超过 1 GB 上限")
                    await run_in_io_pool(_write_chunk, out_fh, chunk)
            if dest.stat().st_size == 0:
                dest.unlink(missing_ok=True)
                continue
            saved_paths.append(dest)
            if not title.strip() and uf.filename:
                title = Path(uf.filename).stem
    except HTTPException:
        for p in saved_paths:
            p.unlink(missing_ok=True)
        raise

    if not saved_paths:
        raise HTTPException(400, "上传的文件内容为空")

    if exts & VIDEO_EXTENSIONS:
        media_type = "video"
    elif exts & AUDIO_EXTENSIONS:
        media_type = "audio"
    elif exts & IMAGE_EXTENSIONS:
        media_type = "images"
    else:
        media_type = "video"

    try:
        return enqueue_local_upload_extract(
            saved_paths,
            title=title,
            platform=platform,
            media_type=media_type,
            preset_id=preset_id,
            custom_instruction=custom_instruction,
            channel_id=channel_id,
            model_override=model,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class ReanalyzeRequestIn(BaseModel):
    preset_id: str = ""
    custom_instruction: str = ""
    include_comments: bool | None = None
    channel_id: str = ""
    model: str = ""


@router.post("/api/transcripts/{transcript_id:int}/reanalyze")
async def reanalyze_transcript_endpoint(transcript_id: int, body: ReanalyzeRequestIn):
    try:
        return enqueue_reanalyze(
            transcript_id,
            preset_id=body.preset_id,
            custom_instruction=body.custom_instruction,
            include_comments=body.include_comments,
            channel_id=body.channel_id,
            model_override=body.model,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@router.post("/api/transcripts/{transcript_id:int}/cancel")
async def cancel_transcript_endpoint(transcript_id: int):
    try:
        return {"ok": True, "transcript": cancel_transcript(transcript_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


# ─────────────────── 批量提取任务队列 ───────────────────

class BatchExtractIn(BaseModel):
    items: list[dict[str, Any]]
    name: str = ""
    preset_id: str = ""
    force_asr: bool = False
    include_comments: bool | None = None
    channel_id: str = ""
    model: str = ""


@router.post("/api/transcripts/batch")
async def create_batch_extract_endpoint(body: BatchExtractIn):
    try:
        return enqueue_batch_extract(
            body.items,
            name=body.name,
            preset_id=body.preset_id,
            force_asr=body.force_asr,
            include_comments=body.include_comments,
            channel_id=body.channel_id,
            model_override=body.model,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/api/transcripts/batches/{batch_id:int}")
async def get_batch_extract_endpoint(batch_id: int):
    with get_session() as session:
        job = session.get(TranscriptBatchJob, batch_id)
        if not job:
            raise HTTPException(404, "批量提取任务不存在")
        return serialize_batch_job(job)


@router.post("/api/transcripts/batches/{batch_id:int}/cancel")
async def cancel_batch_extract_endpoint(batch_id: int):
    try:
        return {"ok": True, "batch": cancel_batch_job(batch_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


# ─────────────────── 列表查询、详情读取、人工编辑与删除 ───────────────────

def _filter_transcripts_query(
    *,
    platform: str = "",
    source_kind: str = "",
    source_id: int = 0,
    status: str = "",
    preset_id: str = "",
    q: str = "",
    ids: list[int] | None = None,
) -> list[ContentTranscript]:
    pf = (platform or "").strip().lower()
    if pf == "all":
        pf = ""
    sk = (source_kind or "").strip().lower()
    if sk == "all":
        sk = ""
    st = (status or "").strip().lower()
    pr = (preset_id or "").strip()
    q_low = (q or "").strip().lower()

    with get_session() as session:
        stmt = select(ContentTranscript)
        if ids:
            stmt = stmt.where(ContentTranscript.id.in_(ids))
        if pf:
            stmt = stmt.where(ContentTranscript.platform == pf)
        if sk:
            stmt = stmt.where(ContentTranscript.source_kind == sk)
        if source_id > 0:
            stmt = stmt.where(ContentTranscript.source_id == source_id)
        if st:
            stmt = stmt.where(ContentTranscript.status == st)
        if pr:
            stmt = stmt.where(ContentTranscript.analysis_preset == pr)
        rows = list(session.exec(stmt.order_by(ContentTranscript.id.desc())).all())

    if q_low:
        rows = [
            r for r in rows
            if q_low in f"{r.title} {r.author_name} {r.item_key} {r.polished_text} {r.raw_transcript}".lower()
        ]
    return rows


@router.get("/api/transcripts")
async def list_transcripts_endpoint(
    platform: str = "",
    source_kind: str = "",
    source_id: int = Query(default=0, ge=0),
    status: str = "",
    preset_id: str = "",
    q: str = "",
    include_heavy: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
):
    rows = _filter_transcripts_query(
        platform=platform,
        source_kind=source_kind,
        source_id=source_id,
        status=status,
        preset_id=preset_id,
        q=q,
    )
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size)
    eff_page = min(page, pages)
    sliced = rows[(eff_page - 1) * page_size : eff_page * page_size]

    latest = serialize_transcript(rows[0], include_heavy=True) if (source_kind and source_id > 0 and rows) else None
    return {
        "items": [serialize_transcript(r, include_heavy=include_heavy) for r in sliced],
        "latest": latest,
        "total": total,
        "page": eff_page,
        "page_size": page_size,
        "pages": pages,
    }


@router.get("/api/transcripts/{transcript_id:int}")
async def get_transcript_endpoint(transcript_id: int):
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise HTTPException(404, "文案提取记录不存在")
        return serialize_transcript(rec, include_heavy=True)


class TranscriptEditIn(BaseModel):
    title: str | None = None
    polished_text: str | None = None
    raw_transcript: str | None = None


@router.put("/api/transcripts/{transcript_id:int}")
async def update_transcript_endpoint(transcript_id: int, body: TranscriptEditIn):
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise HTTPException(404, "文案提取记录不存在")
        if body.title is not None:
            rec.title = body.title.strip()[:2000]
        if body.polished_text is not None:
            rec.polished_text = body.polished_text
        if body.raw_transcript is not None:
            rec.raw_transcript = body.raw_transcript
        rec.updated_at = datetime.utcnow()
        session.add(rec)
        session.commit()
        session.refresh(rec)

    cfg = get_transcript_settings()
    if cfg.auto_sidecar_md or rec.sidecar_md_path:
        md_p, _ = await run_in_io_pool(
            write_sidecar_files,
            rec,
            auto_md=True,
            auto_srt=False,
            sidecar_dir=cfg.sidecar_dir,
        )
        if md_p and md_p != rec.sidecar_md_path:
            with get_session() as session:
                r2 = session.get(ContentTranscript, transcript_id)
                if r2:
                    r2.sidecar_md_path = md_p
                    session.add(r2)
                    session.commit()
                    session.refresh(r2)
                    rec = r2

    return serialize_transcript(rec, include_heavy=True)


@router.delete("/api/transcripts/{transcript_id:int}")
async def delete_transcript_endpoint(transcript_id: int):
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise HTTPException(404, "文案提取记录不存在")
        is_active = rec.status in ACTIVE_TRANSCRIPT_STATUSES
    if is_active:
        try:
            cancel_transcript(transcript_id)
        except Exception:
            pass
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if rec:
            session.delete(rec)
            session.commit()
    return {"ok": True, "deleted": transcript_id}


# ─────────────────── 单条多格式导出与批量 Excel 导出 ───────────────────

def _attachment_headers(filename: str) -> dict[str, str]:
    ascii_fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename)
    encoded = quote(filename)
    return {
        "Content-Disposition": f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}",
        "Cache-Control": "no-store",
    }


@router.get("/api/transcripts/{transcript_id:int}/export")
async def export_single_transcript_endpoint(
    transcript_id: int,
    format: str = Query(default="md", pattern=r"^(txt|md|srt|json)$"),
):
    with get_session() as session:
        rec = session.get(ContentTranscript, transcript_id)
        if not rec:
            raise HTTPException(404, "文案提取记录不存在")

    fmt = format.lower()
    base_stem = f"creatorhub_transcript_{rec.platform}_{rec.item_key or rec.id}"[:80]
    if fmt == "srt":
        content = render_transcript_srt(rec)
        return Response(
            content=content.encode("utf-8"),
            media_type="application/x-subrip; charset=utf-8",
            headers=_attachment_headers(f"{base_stem}.srt"),
        )
    if fmt == "txt":
        content = render_transcript_txt(rec)
        return Response(
            content=content.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers=_attachment_headers(f"{base_stem}.txt"),
        )
    if fmt == "json":
        payload = json.dumps(serialize_transcript(rec, include_heavy=True), ensure_ascii=False, indent=2)
        return Response(
            content=payload.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers=_attachment_headers(f"{base_stem}.json"),
        )

    content = render_transcript_markdown(rec)
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers=_attachment_headers(f"{base_stem}.transcript.md"),
    )


class ExportTranscriptsXlsxIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)
    platform: str = ""
    source_kind: str = ""
    status: str = "done"
    q: str = ""


@router.post("/api/transcripts/export.xlsx")
async def export_transcripts_xlsx_endpoint(body: ExportTranscriptsXlsxIn | None = Body(default=None)):
    req = body or ExportTranscriptsXlsxIn()
    clean_ids = [int(x) for x in (req.ids or []) if int(x) > 0]
    rows = _filter_transcripts_query(
        platform=req.platform,
        source_kind=req.source_kind,
        status="" if clean_ids else req.status,
        q=req.q,
        ids=clean_ids or None,
    )
    if not rows:
        raise HTTPException(400, "当前筛选范围内暂无可导出的文案提取记录")

    xlsx_bytes = await run_in_io_pool(build_transcripts_workbook, rows)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Response(
        content=xlsx_bytes,
        media_type=REPORT_MIME,
        headers=_attachment_headers(f"creatorhub_transcripts_{stamp}.xlsx"),
    )
