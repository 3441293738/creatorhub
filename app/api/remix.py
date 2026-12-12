"""视频二创工坊（Video Remix Studio）REST API 路由（/api/remix/*）。"""
from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import shutil
from typing import Any
from urllib.parse import quote
import uuid

from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field as PydanticField, ValidationError
from sqlalchemy import func
from sqlmodel import select

from app.agent.privacy import redact
from app.db import get_session
from app.models import ContentTranscript, RemixAsset, RemixGenTask, RemixJob, RemixProject
from app.progress_hub import progress_hub, run_in_io_pool, run_in_media_pool
from app.services import contents as contents_service
from app.services import share_downloads as share_downloads_service

from ..remix.compilers import RemixCompileError
from ..remix.config import (
    ALLOWED_MEDIA_EXTS,
    AUDIO_EXTS,
    BUILTIN_RECIPE_IDS,
    IMAGE_EXTS,
    VIDEO_EXTS,
    BrandKit,
    CustomVoiceItem,
    MediaGenChannelUpdate,
    RemixRecipe,
    RemixSettingsUpdate,
    all_brand_kits,
    all_recipes,
    find_recipe,
    get_remix_settings,
    list_available_voices,
    public_remix_settings,
    resolve_runtime_mediagen_channel,
    resolve_runtime_tts,
    save_remix_settings,
    validate_local_media_path,
)
from ..remix.pipeline import (
    ACTIVE_REMIX_JOB_STATUSES,
    cancel_remix_job,
    clear_remix_cache,
    create_project_from_source,
    enqueue_render_job,
    generate_matrix_variants,
    serialize_job,
    serialize_project,
    transcribe_remix_project_audio,
)
from ..remix.probe import MediaProbeError, extract_video_frame_jpg
from ..remix.schema import RemixSpec, VariantPolicySpec

router = APIRouter()

REMIX_UPLOAD_DIR = Path("./data/uploads/remix")
MAX_REMIX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB


def _validation_http_error(exc: ValidationError) -> HTTPException:
    details = exc.errors(include_url=False, include_context=False, include_input=False)
    return HTTPException(422, details)


def _write_chunk(handle, data: bytes) -> None:
    handle.write(data)


# ─────────────────── 二创引擎配置、语音试听、配方与品牌套件 ───────────────────

@router.get("/api/remix/settings")
async def get_remix_settings_endpoint(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return public_remix_settings()


@router.put("/api/remix/settings")
async def put_remix_settings_endpoint(body: dict = Body(...)):
    try:
        parsed = RemixSettingsUpdate.model_validate(body)
        saved = save_remix_settings(parsed)
        return public_remix_settings(saved)
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None



class TtsTestIn(BaseModel):
    settings: RemixSettingsUpdate | None = None
    text: str = "你好，CreatorHub 视频二创配音通道已就绪，现在可以一键生成多平台高清成片。"
    voice: str = ""
    speed: float | None = None


@router.post("/api/remix/test-tts")
async def test_remix_tts_endpoint(body: TtsTestIn | None = Body(default=None)):
    req = body or TtsTestIn()
    try:
        tts_rt = resolve_runtime_tts(draft=req.settings)
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        from ..remix.tts import test_tts_connection

        return await test_tts_connection(
            tts_rt,
            sample_text=(req.text or "").strip()[:160],
            voice_override=req.voice,
            speed_override=req.speed,
        )
    except ImportError:
        return {"ok": False, "error": "TTS 语音合成适配器尚未加载"}
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc) or exc.__class__.__name__)}


@router.get("/api/remix/recipes")
async def list_remix_recipes_endpoint():
    cfg = get_remix_settings()
    return {"items": [r.model_dump(mode="json") for r in all_recipes(cfg)]}


class RecipesUpdateIn(BaseModel):
    items: list[RemixRecipe] = PydanticField(default_factory=list)


@router.put("/api/remix/recipes")
async def put_remix_recipes_endpoint(body: RecipesUpdateIn):
    cfg = get_remix_settings()
    seen_ids: set[str] = set()
    custom_only: list[RemixRecipe] = []
    for item in body.items:
        if item.builtin:
            continue
        rid = item.id if item.id not in BUILTIN_RECIPE_IDS else f"{item.id}_custom"
        if rid in seen_ids:
            continue
        seen_ids.add(rid)
        custom_only.append(item.model_copy(update={"id": rid, "builtin": False}))
    if len(custom_only) > 30:
        raise HTTPException(400, "最多保存 30 条自定义场景配方")
    upd_payload = cfg.model_dump(mode="json")
    upd_payload["custom_recipes"] = [r.model_dump(mode="json") for r in custom_only]
    try:
        saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd_payload))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True, "items": [r.model_dump(mode="json") for r in all_recipes(saved)]}


@router.delete("/api/remix/recipes/{recipe_id}")
async def delete_remix_recipe_endpoint(recipe_id: str):
    if recipe_id in BUILTIN_RECIPE_IDS:
        raise HTTPException(400, "系统内置配方不可删除，您可以基于它复制新建自定义配方")
    cfg = get_remix_settings()
    remaining = [r for r in cfg.custom_recipes if r.id != recipe_id]
    upd_payload = cfg.model_dump(mode="json")
    upd_payload["custom_recipes"] = [r.model_dump(mode="json") for r in remaining]
    saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd_payload))
    return {"ok": True, "deleted": recipe_id, "items": [r.model_dump(mode="json") for r in all_recipes(saved)]}


@router.post("/api/remix/recipes/import")
async def import_remix_recipe_endpoint(body: dict = Body(...)):
    try:
        incoming = RemixRecipe.model_validate({**body, "builtin": False})
    except ValidationError as exc:
        raise _validation_http_error(exc) from None

    cfg = get_remix_settings()
    if incoming.id in BUILTIN_RECIPE_IDS:
        incoming = incoming.model_copy(update={"id": f"{incoming.id}_custom"})

    existing = [r for r in cfg.custom_recipes if r.id != incoming.id]
    if len(existing) >= 30:
        raise HTTPException(400, "最多保存 30 条自定义配方，请先清理旧配方")
    upd_payload = cfg.model_dump(mode="json")
    upd_payload["custom_recipes"] = [*(r.model_dump(mode="json") for r in existing), incoming.model_dump(mode="json")]
    saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd_payload))
    return {"ok": True, "recipe": incoming.model_dump(mode="json"), "items": [r.model_dump(mode="json") for r in all_recipes(saved)]}


@router.get("/api/remix/recipes/{recipe_id}/export")
async def export_remix_recipe_endpoint(recipe_id: str):
    cfg = get_remix_settings()
    matched = next((r for r in all_recipes(cfg) if r.id == recipe_id), None)
    if not matched:
        raise HTTPException(404, "配方不存在")
    payload = json.dumps(matched.model_dump(mode="json"), ensure_ascii=False, indent=2)
    safe_fn = quote(f"creatorhub_recipe_{matched.id}.json")
    return Response(
        content=payload.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=\"recipe_{matched.id}.json\"; filename*=UTF-8''{safe_fn}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/remix/brand-kits")
async def get_brand_kits_endpoint():
    cfg = get_remix_settings()
    return {"items": [k.model_dump(mode="json") for k in all_brand_kits(cfg)]}


class BrandKitsUpdateIn(BaseModel):
    items: list[BrandKit] = PydanticField(default_factory=list)


@router.put("/api/remix/brand-kits")
async def put_brand_kits_endpoint(body: BrandKitsUpdateIn):
    cfg = get_remix_settings()
    custom_only = [k.model_copy(update={"builtin": False}) for k in body.items if not k.builtin]
    upd_payload = cfg.model_dump(mode="json")
    upd_payload["brand_kits"] = [k.model_dump(mode="json") for k in custom_only]
    try:
        saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd_payload))
    except (ValidationError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": True, "items": [k.model_dump(mode="json") for k in all_brand_kits(saved)]}


# ─────────────────── 二创工程管理、源媒体流与单帧预览 ───────────────────

@router.get("/api/remix/projects")
async def list_remix_projects_endpoint(
    platform: str = "",
    output_mode: str = "",
    q: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    pf = (platform or "").strip().lower()
    if pf == "all":
        pf = ""
    om = (output_mode or "").strip().lower()
    q_low = (q or "").strip().lower()

    with get_session() as session:
        stmt = select(RemixProject)
        if pf:
            stmt = stmt.where(
                (RemixProject.target_platform == pf) | (RemixProject.platform == pf)
            )
        rows = list(session.exec(stmt.order_by(RemixProject.updated_at.desc(), RemixProject.id.desc())).all())

    filtered: list[RemixProject] = []
    for r in rows:
        if q_low and q_low not in f"{r.title} {r.recipe_id} {r.target_platform}".lower():
            continue
        if om:
            try:
                sp_mode = json.loads(r.spec_json or "{}").get("output_mode", "video")
            except Exception:
                sp_mode = "video"
            if sp_mode != om:
                continue
        filtered.append(r)

    total = len(filtered)
    pages = max(1, (total + page_size - 1) // page_size)
    eff_page = min(page, pages)
    sliced = filtered[(eff_page - 1) * page_size : eff_page * page_size]

    return {
        "items": [serialize_project(r, include_spec=False) for r in sliced],
        "total": total,
        "page": eff_page,
        "page_size": page_size,
        "pages": pages,
    }


class ProjectFromSourceIn(BaseModel):
    source_kind: str = "monitor"
    source_id: int | None = None
    local_paths: list[str] = PydanticField(default_factory=list)
    transcript_id: int | None = None
    recipe_id: str = "vertical_title_frame"
    brand_kit_id: str = "default"
    target_platform: str = "douyin"
    title: str = ""
    auto_direct: bool = False


@router.post("/api/remix/projects/from-source")
async def create_project_from_source_endpoint(body: ProjectFromSourceIn):
    try:
        proj = await create_project_from_source(
            source_kind=body.source_kind,
            source_id=body.source_id,
            local_paths=body.local_paths,
            transcript_id=body.transcript_id,
            recipe_id=body.recipe_id,
            brand_kit_id=body.brand_kit_id,
            target_platform=body.target_platform,
            title_override=body.title,
            auto_direct=body.auto_direct,
        )
        return {"ok": True, "project": proj}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception as exc:
        raise HTTPException(400, redact(str(exc) or exc.__class__.__name__)) from None


@router.post("/api/remix/projects/upload")
async def upload_and_create_remix_project_endpoint(
    files: list[UploadFile] = File(...),
    title: str = Form(""),
    target_platform: str = Form("douyin"),
    recipe_id: str = Form("vertical_title_frame"),
    brand_kit_id: str = Form("default"),
    auto_direct: bool = Form(False),
):
    if not files:
        raise HTTPException(400, "请选择要二创的本地视频或图片文件")
    if len(files) > 18:
        raise HTTPException(400, "单次最多上传 18 个文件")

    REMIX_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved_paths: list[Path] = []
    total_written = 0

    try:
        for uf in files:
            ext = Path(uf.filename or "").suffix.lower()
            if ext not in (VIDEO_EXTS | IMAGE_EXTS):
                raise HTTPException(400, f"不支持的媒体格式：{uf.filename or ext}")
            safe_name = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
            dest = REMIX_UPLOAD_DIR / safe_name
            with dest.open("wb") as out_fh:
                while chunk := await uf.read(1 << 20):
                    total_written += len(chunk)
                    if total_written > MAX_REMIX_UPLOAD_BYTES:
                        raise HTTPException(413, "上传媒体总大小超过 1 GB 上限")
                    await run_in_io_pool(_write_chunk, out_fh, chunk)
            if dest.stat().st_size == 0:
                dest.unlink(missing_ok=True)
                continue
            saved_paths.append(dest.resolve())
            if not title.strip() and uf.filename:
                title = Path(uf.filename).stem
    except HTTPException:
        for p in saved_paths:
            p.unlink(missing_ok=True)
        raise

    if not saved_paths:
        raise HTTPException(400, "上传的文件内容为空")

    proj = await create_project_from_source(
        source_kind="local",
        source_id=None,
        local_paths=[str(p) for p in saved_paths],
        recipe_id=recipe_id,
        brand_kit_id=brand_kit_id,
        target_platform=target_platform,
        title_override=title,
        auto_direct=auto_direct,
    )
    return {"ok": True, "project": proj}


@router.get("/api/remix/projects/{project_id:int}")
async def get_remix_project_endpoint(project_id: int):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        return serialize_project(proj, include_spec=True)


class ProjectUpdateIn(BaseModel):
    title: str | None = None
    target_platform: str | None = None
    recipe_id: str | None = None
    brand_kit_id: str | None = None
    spec: dict[str, Any] | None = None


@router.put("/api/remix/projects/{project_id:int}")
async def update_remix_project_endpoint(project_id: int, body: ProjectUpdateIn):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")

        cur_spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        if body.spec is not None:
            try:
                cur_spec = RemixSpec.model_validate(body.spec)
            except ValidationError as exc:
                raise _validation_http_error(exc) from None

        if body.title is not None and body.title.strip():
            proj.title = body.title.strip()[:160]
            cur_spec.project_title = proj.title
        else:
            proj.title = cur_spec.project_title

        if body.target_platform is not None and body.target_platform.strip():
            cur_spec.target_platform = body.target_platform.strip().lower()
        proj.target_platform = cur_spec.target_platform

        if body.recipe_id is not None and body.recipe_id.strip():
            cur_spec.recipe_id = body.recipe_id.strip()
        proj.recipe_id = cur_spec.recipe_id

        if body.brand_kit_id is not None and body.brand_kit_id.strip():
            cur_spec.brand_kit_id = body.brand_kit_id.strip()
        proj.brand_kit_id = cur_spec.brand_kit_id

        # 严格校验所有分镜中引用的本地路径均在允许目录白名单内
        cfg = get_remix_settings()
        for sc in cur_spec.scenes:
            if sc.visual.kind in {"video_clip", "image_slide"} and sc.visual.source_path.strip():
                try:
                    validate_local_media_path(
                        sc.visual.source_path,
                        allowed_exts=VIDEO_EXTS | IMAGE_EXTS,
                        label=f"分镜「{sc.label}」素材",
                        cfg=cfg,
                    )
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None

        proj.spec_json = json.dumps(cur_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = cur_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        return serialize_project(proj, include_spec=True)


@router.delete("/api/remix/projects/{project_id:int}")
async def delete_remix_project_endpoint(project_id: int, clean_files: bool = False):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        jobs = list(session.exec(select(RemixJob).where(RemixJob.project_id == project_id)).all())

    for j in jobs:
        if j.status in ACTIVE_REMIX_JOB_STATUSES and j.id:
            try:
                cancel_remix_job(j.id)
            except Exception:
                pass

    with get_session() as session:
        for j in session.exec(select(RemixJob).where(RemixJob.project_id == project_id)).all():
            session.delete(j)
        proj = session.get(RemixProject, project_id)
        if proj:
            session.delete(proj)
        session.commit()

    if clean_files:
        cfg = get_remix_settings()
        proj_dir = Path(cfg.output_dir).expanduser().resolve() / "projects" / str(project_id)
        if proj_dir.is_dir():
            shutil.rmtree(proj_dir, ignore_errors=True)

    return {"ok": True, "deleted": project_id}


def _resolve_project_primary_source(proj: RemixProject, scene_id: str = "") -> Path:
    spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
    candidate_raw = ""
    if scene_id:
        sc = next((s for s in spec.scenes if s.id == scene_id), None)
        if sc and sc.visual.source_path:
            candidate_raw = sc.visual.source_path
    if not candidate_raw:
        # 优先取第一段真实视频/图片（跳过 0 素材占位种子图），确保回写 AI 视频后左侧舞台直接播放真实画面
        for sc in spec.scenes:
            if sc.visual.source_path and "replicated_seeds" not in str(sc.visual.source_path).replace("\\", "/"):
                candidate_raw = sc.visual.source_path
                break
    if not candidate_raw:
        for sc in spec.scenes:
            if sc.visual.source_path:
                candidate_raw = sc.visual.source_path
                break
    if not candidate_raw:
        raise HTTPException(404, "该工程未绑定源媒体文件")
    try:
        return validate_local_media_path(candidate_raw, allowed_exts=ALLOWED_MEDIA_EXTS)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@router.api_route("/api/remix/projects/{project_id:int}/source-media", methods=["GET", "HEAD"])
async def serve_project_source_media_endpoint(project_id: int, scene_id: str = ""):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        src = _resolve_project_primary_source(proj, scene_id=scene_id)
    return FileResponse(
        src,
        filename=src.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-cache"},
    )


@router.api_route("/api/remix/projects/{project_id:int}/cover-preview", methods=["GET", "HEAD"])
async def serve_project_cover_preview_endpoint(project_id: int):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj or not proj.cover_preview_path:
            raise HTTPException(404, "工程缩略图不存在")
        raw_p = proj.cover_preview_path
    p = Path(raw_p)
    if not p.is_file():
        raise HTTPException(404, "工程缩略图文件不存在")
    return FileResponse(p, content_disposition_type="inline", headers={"Cache-Control": "no-cache"})


@router.get("/api/remix/projects/{project_id:int}/media-frame")
async def get_project_media_frame_endpoint(
    project_id: int,
    sec: float = Query(default=1.0, ge=0.0, le=14400.0),
    scene_id: str = "",
):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        src = _resolve_project_primary_source(proj, scene_id=scene_id)
    cfg = get_remix_settings()
    if src.suffix.lower() in IMAGE_EXTS:
        return FileResponse(
            src,
            content_disposition_type="inline",
            headers={"Cache-Control": "no-cache"},
        )
    try:
        jpg_path = await run_in_media_pool(
            extract_video_frame_jpg,
            src,
            sec=sec,
            max_side=720,
            cache_dir=Path(cfg.cache_dir).expanduser().resolve(),
        )
    except MediaProbeError as exc:
        raise HTTPException(400, str(exc)) from None
    return FileResponse(
        jpg_path,
        media_type="image/jpeg",
        content_disposition_type="inline",
        headers={"Cache-Control": "no-cache"},
    )


# ─────────────────── AI 导演编排、局部修片与视觉辅助 ───────────────────

class AiDirectIn(BaseModel):
    recipe_id: str = ""
    editing_style: str = ""
    local_fast: bool = False
    target_platform: str = ""
    target_language: str = ""
    instruction: str = ""
    channel_id: str = ""
    model: str = ""
    voice: str = ""


class ProjectTranscribeIn(BaseModel):
    force: bool = False
    language: str = ""
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/transcribe")
async def transcribe_remix_project_endpoint(
    project_id: int,
    body: ProjectTranscribeIn | None = Body(default=None),
):
    """在二创工坊内一键对源视频执行语音识别（ASR / 多模态音频直出），回填真实口播台词与精确分镜时间轴。"""
    req = body or ProjectTranscribeIn()
    try:
        return await transcribe_remix_project_audio(
            project_id,
            force=bool(req.force),
            language=(req.language or "").strip(),
            spec_override=req.spec,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception as exc:
        raise HTTPException(400, redact(str(exc) or exc.__class__.__name__)) from None


class ProjectVoiceIn(BaseModel):
    voice: str = PydanticField(default="", max_length=320)
    scene_ids: list[str] = PydanticField(default_factory=list)
    enable_tts: bool = False
    speed: float | None = PydanticField(default=None, ge=0.6, le=1.8)
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/voice")
async def apply_project_voice_endpoint(project_id: int, body: ProjectVoiceIn):
    """一键为当前工程全部分镜（或指定分镜）应用自定义复刻音色/预设音色，留空表示跟随全局默认音色。"""
    target_voice = (body.voice or "").strip()
    target_ids = {sid.strip() for sid in (body.scene_ids or []) if sid and sid.strip()}

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        try:
            cur_spec = (
                RemixSpec.model_validate(body.spec)
                if body.spec is not None
                else RemixSpec.model_validate_json(proj.spec_json or "{}")
            )
        except ValidationError as exc:
            raise _validation_http_error(exc) from None

        updated = 0
        for sc in cur_spec.scenes:
            if target_ids and sc.id not in target_ids:
                continue
            sc.narration.voice = target_voice
            if body.speed is not None:
                sc.narration.speed = round(float(body.speed), 2)
            if body.enable_tts:
                sc.audio_mode = "tts_replace"
                sc.original_volume = 0.0
            updated += 1

        proj.spec_json = json.dumps(cur_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = cur_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        return {
            "ok": True,
            "voice": target_voice,
            "updated_scenes": updated,
            "project": serialize_project(proj, include_spec=True),
        }


@router.post("/api/remix/projects/{project_id:int}/ai-direct")
async def ai_direct_project_endpoint(project_id: int, body: AiDirectIn | None = Body(default=None)):
    req = body or AiDirectIn()
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        base_spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        tr_rec = session.get(ContentTranscript, proj.transcript_id) if proj.transcript_id else None
        if tr_rec is None and proj.source_id:
            tr_rec = session.exec(
                select(ContentTranscript)
                .where(
                    ContentTranscript.source_kind == proj.source_kind,
                    ContentTranscript.source_id == proj.source_id,
                    ContentTranscript.status == "done",
                )
                .order_by(ContentTranscript.id.desc())
            ).first()

    try:
        from ..remix.director import (
            RemixDirectorError,
            build_smart_local_remix_spec,
            generate_spec_with_director,
        )
        from ..remix.probe import probe_video_info
    except ImportError:
        raise HTTPException(501, "AI 导演模块尚未就绪") from None

    segments = []
    structured: dict[str, Any] = {}
    raw_txt = ""
    raw_title = proj.title
    dur = 0.0
    if tr_rec is not None:
        raw_txt = tr_rec.polished_text or tr_rec.raw_transcript or ""
        raw_title = tr_rec.title or raw_title
        dur = float(tr_rec.duration_seconds or 0.0)
        try:
            segments = json.loads(tr_rec.segments_json or "[]")
            structured = json.loads(tr_rec.structured_json or "{}")
        except Exception:
            pass

    if dur <= 0.5:
        try:
            src_primary = _resolve_project_primary_source(proj)
            if src_primary.suffix.lower() in VIDEO_EXTS:
                p_info = await run_in_media_pool(probe_video_info, src_primary)
                dur = float(p_info.get("duration") or 0.0)
        except Exception:
            pass
    if dur <= 0.5:
        dur = sum(max(1.0, s.visual.end_sec - s.visual.start_sec) for s in base_spec.scenes) or 15.0

    task_key = f"remix-ai:{project_id}"
    eff_pf_prog = req.target_platform or base_spec.target_platform or proj.target_platform or "douyin"
    proj_title_prog = (proj.title or "视频二创")[:100]

    if req.local_fast:
        try:
            new_spec = await run_in_media_pool(
                build_smart_local_remix_spec,
                base_spec=base_spec,
                editing_style=req.editing_style or base_spec.editing_style or "highlight_cut",
                segments=segments,
                raw_title=raw_title,
                duration_seconds=dur,
                recipe_id=req.recipe_id or base_spec.recipe_id,
                target_platform=eff_pf_prog,
                voice_override=req.voice,
            )
            usage: dict[str, Any] = {"mode": "local_smart_cut", "fallback": False}
        except RemixDirectorError as exc:
            raise HTTPException(400, str(exc)) from None
    else:
        def _on_ai_prog(pct: float, label: str) -> None:
            progress_hub.upsert(
                task_key,
                category="remix",
                title=proj_title_prog,
                platform=eff_pf_prog,
                source_tab="remix-studio",
                status="running",
                phase="ai_direct",
                phase_label=label,
                determinate=True,
                percent=pct,
                extra={"project_id": project_id, "job_kind": "ai_direct"},
            )

        progress_hub.upsert(
            task_key,
            immediate=True,
            category="remix",
            title=proj_title_prog,
            platform=eff_pf_prog,
            source_tab="remix-studio",
            status="running",
            phase="ai_direct",
            phase_label="正在读取视频逐字稿与镜头时间轴…",
            determinate=True,
            percent=6.0,
            extra={"project_id": project_id, "job_kind": "ai_direct"},
        )

        try:
            new_spec, usage = await generate_spec_with_director(
                base_spec=base_spec,
                raw_title=raw_title,
                raw_transcript=raw_txt,
                segments=segments,
                structured=structured,
                recipe_id=req.recipe_id or base_spec.recipe_id,
                editing_style=req.editing_style or base_spec.editing_style,
                target_platform=req.target_platform or base_spec.target_platform,
                target_language=req.target_language,
                extra_instruction=req.instruction,
                channel_id_override=req.channel_id,
                model_override=req.model,
                voice_override=req.voice,
                duration_seconds=dur,
                allow_local_fallback=True,
                on_progress=_on_ai_prog,
            )
        except RemixDirectorError as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="remix",
                title=proj_title_prog,
                platform=eff_pf_prog,
                source_tab="remix-studio",
                status="failed",
                phase="failed",
                phase_label="AI 导演编排未完成",
                error=str(exc),
                extra={"project_id": project_id, "job_kind": "ai_direct"},
            )
            raise HTTPException(400, str(exc)) from None

    with get_session() as session:
        proj_row = session.get(RemixProject, project_id)
        if not proj_row:
            raise HTTPException(404, "二创工程不存在")
        proj_row.title = new_spec.project_title
        proj_row.recipe_id = new_spec.recipe_id
        proj_row.target_platform = new_spec.target_platform
        proj_row.spec_json = json.dumps(new_spec.model_dump(mode="json"), ensure_ascii=False)
        proj_row.spec_hash = new_spec.compute_spec_hash()
        proj_row.updated_at = datetime.utcnow()
        session.add(proj_row)
        session.commit()
        session.refresh(proj_row)
        progress_hub.upsert(
            task_key,
            immediate=True,
            category="remix",
            title=new_spec.project_title[:100],
            platform=new_spec.target_platform,
            source_tab="remix-studio",
            status="completed",
            phase="completed",
            phase_label=f"AI 导演编排完成（共 {len(new_spec.scenes)} 段分镜）",
            determinate=True,
            percent=100.0,
            extra={"project_id": project_id, "job_kind": "ai_direct"},
        )
        return {"ok": True, "project": serialize_project(proj_row, include_spec=True), "usage": usage}


class AiPatchIn(BaseModel):
    instruction: str = PydanticField(min_length=1, max_length=1200)
    spec: dict[str, Any] | None = None
    channel_id: str = ""
    model: str = ""


@router.post("/api/remix/projects/{project_id:int}/ai-patch")
async def ai_patch_project_endpoint(project_id: int, body: AiPatchIn):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(body.spec)
            if body.spec is not None
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )

    try:
        from ..remix.director import RemixDirectorError, generate_patch_with_director
    except ImportError:
        raise HTTPException(501, "AI 对话局部修片模块尚未就绪") from None

    patch_key = f"remix-patch:{project_id}"

    def _on_patch_prog(pct: float, label: str) -> None:
        progress_hub.upsert(
            patch_key,
            category="remix",
            title=cur_spec.project_title[:100],
            platform=cur_spec.target_platform,
            source_tab="remix-studio",
            status="running",
            phase="ai_patch",
            phase_label=label,
            determinate=True,
            percent=pct,
            extra={"project_id": project_id, "job_kind": "ai_patch"},
        )

    progress_hub.upsert(
        patch_key,
        immediate=True,
        category="remix",
        title=cur_spec.project_title[:100],
        platform=cur_spec.target_platform,
        source_tab="remix-studio",
        status="running",
        phase="ai_patch",
        phase_label="正在解析自然语言修片指令…",
        determinate=True,
        percent=10.0,
        extra={"project_id": project_id, "job_kind": "ai_patch"},
    )

    try:
        patch_obj, preview_spec, usage = await generate_patch_with_director(
            current_spec=cur_spec,
            instruction=body.instruction,
            channel_id_override=body.channel_id,
            model_override=body.model,
            on_progress=_on_patch_prog,
        )
        progress_hub.upsert(
            patch_key,
            immediate=True,
            category="remix",
            title=cur_spec.project_title[:100],
            platform=cur_spec.target_platform,
            source_tab="remix-studio",
            status="completed",
            phase="completed",
            phase_label="已生成 AI 修片草稿预览",
            determinate=True,
            percent=100.0,
            extra={"project_id": project_id, "job_kind": "ai_patch"},
        )
        return {
            "ok": True,
            "summary": patch_obj.summary,
            "ops": [op.model_dump(mode="json") for op in patch_obj.ops],
            "preview_spec": preview_spec.model_dump(mode="json"),
            "usage": usage,
        }
    except RemixDirectorError as exc:
        progress_hub.upsert(
            patch_key,
            immediate=True,
            category="remix",
            title=cur_spec.project_title[:100],
            platform=cur_spec.target_platform,
            source_tab="remix-studio",
            status="failed",
            phase="failed",
            phase_label="AI 修片请求未完成",
            error=str(exc),
            extra={"project_id": project_id, "job_kind": "ai_patch"},
        )
        raise HTTPException(400, str(exc)) from None


class VlmAssistIn(BaseModel):
    action: str = "pick_cover"  # pick_cover | detect_watermark | smart_reframe
    scene_id: str = ""


@router.post("/api/remix/projects/{project_id:int}/vlm-assist")
async def vlm_assist_project_endpoint(project_id: int, body: VlmAssistIn):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        src = _resolve_project_primary_source(proj, scene_id=body.scene_id)

    from ..remix.director import RemixDirectorError, run_vlm_visual_assist
    try:
        result = await run_vlm_visual_assist(src, action=body.action)
        return {"ok": True, **result}
    except RemixDirectorError as exc:
        raise HTTPException(400, str(exc)) from None


class SceneTtsPreviewIn(BaseModel):
    text: str = ""
    voice: str = ""
    speed: float = 1.0
    language: str = "zh"


def _apply_media_to_scene_obj(
    sc: Any,
    media_path: Path,
    *,
    vis_kind: str,
    clip_dur: float,
    has_audio: bool,
    start_override: float | None = None,
    end_override: float | None = None,
) -> None:
    """将验证后的视频或图片素材写入指定 RemixScene，并智能处理声画分离与静音槽位激活。"""
    old_src = (sc.visual.source_path or "").strip()
    old_is_real_video = bool(
        old_src
        and "replicated_seeds" not in old_src.replace("\\", "/")
        and Path(old_src).suffix.lower() in VIDEO_EXTS
    )
    if not sc.audio_source_path and old_is_real_video and sc.audio_mode == "original_keep":
        sc.audio_source_path = old_src

    cur_span = max(1.5, float(sc.visual.end_sec or 4.5) - float(sc.visual.start_sec or 0.0))
    sc.visual.kind = vis_kind  # type: ignore[assignment]
    sc.visual.source_path = str(media_path.resolve())

    if vis_kind == "image_slide":
        sc.visual.start_sec = 0.0
        sc.visual.end_sec = round(cur_span, 2)
        if sc.visual.ken_burns == "none":
            sc.visual.ken_burns = "zoom_in"
    else:
        if start_override is not None and end_override is not None:
            sc.visual.start_sec = round(start_override, 2)
            sc.visual.end_sec = round(max(start_override + 1.0, end_override), 2)
        else:
            sc.visual.start_sec = 0.0
            sc.visual.end_sec = round(min(clip_dur, cur_span) if clip_dur > 1.0 else cur_span, 2)
        # 若原本是无素材复刻的静音槽位，用户上传实拍有声视频后自动启用原声
        if sc.audio_mode == "mute" and has_audio:
            sc.audio_mode = "original_keep"
            sc.original_volume = 1.0
            sc.audio_source_path = ""


@router.post("/api/remix/projects/{project_id:int}/scenes/{scene_id}/broll")
async def upload_scene_broll_endpoint(
    project_id: int,
    scene_id: str,
    file: UploadFile = File(...),
    spec_json: str = Form(default=""),
):
    """为指定分镜上传本地视频或图片替换画面，并立即原子更新数据库蓝图（舞台与缩略图 0 延迟生效）。"""
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            await file.close()
            raise HTTPException(404, "二创工程不存在")

    ext = Path(file.filename or "").suffix.lower()
    if ext not in (IMAGE_EXTS | VIDEO_EXTS):
        await file.close()
        raise HTTPException(400, f"不支持的素材格式：{ext or '未知'}（请上传 mp4/mov/jpg/png/webp）")

    broll_dir = (REMIX_UPLOAD_DIR / "broll" / str(project_id)).resolve()
    broll_dir.mkdir(parents=True, exist_ok=True)
    dest = broll_dir / f"broll_{uuid.uuid4().hex[:10]}{ext}"

    total_bytes = 0
    max_broll_bytes = 300 * 1024 * 1024
    try:
        with dest.open("wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_broll_bytes:
                    raise HTTPException(413, "单个素材文件不超过 300 MB")
                await run_in_io_pool(_write_chunk, fh, chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(500, f"保存素材文件失败：{exc}") from None
    finally:
        await file.close()

    if total_bytes <= 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "上传的素材文件为空")

    vis_kind = "image_slide" if ext in IMAGE_EXTS else "video_clip"
    clip_dur = 0.0
    has_audio = False
    if vis_kind == "video_clip":
        try:
            from ..remix.probe import probe_video_info

            info = await run_in_media_pool(probe_video_info, dest)
            clip_dur = round(float(info.get("duration") or 0.0), 2)
            has_audio = bool(info.get("has_audio"))
        except Exception:
            clip_dur = 0.0

    # 原子落盘更新工程蓝图，消除前端缩略图与舞台流读取数据库时的延迟滞后
    updated_proj_dict = None
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if proj:
            raw_base = spec_json.strip() or proj.spec_json or "{}"
            try:
                cur_spec = RemixSpec.model_validate_json(raw_base)
            except Exception:
                cur_spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
            target_sc = next((s for s in cur_spec.scenes if s.id == scene_id), None)
            if target_sc is not None:
                _apply_media_to_scene_obj(
                    target_sc,
                    dest,
                    vis_kind=vis_kind,
                    clip_dur=clip_dur,
                    has_audio=has_audio,
                )
                proj.spec_json = json.dumps(cur_spec.model_dump(mode="json"), ensure_ascii=False)
                proj.spec_hash = cur_spec.compute_spec_hash()
                proj.updated_at = datetime.utcnow()
                session.add(proj)
                session.commit()
                session.refresh(proj)
                updated_proj_dict = serialize_project(proj, include_spec=True)

    return {
        "ok": True,
        "scene_id": scene_id,
        "visual_kind": vis_kind,
        "source_path": str(dest.resolve()),
        "duration_sec": clip_dur,
        "filename": (file.filename or dest.name)[:80],
        "project": updated_proj_dict,
    }


@router.post("/api/remix/projects/{project_id:int}/scenes/batch-broll")
async def batch_upload_scenes_broll_endpoint(
    project_id: int,
    files: list[UploadFile] = File(...),
    spec_json: str = Form(default=""),
):
    """一键多选本地视频/图片批量铺入当前工程的全部分镜（支持单长视频自动按分镜时长连续切片）。"""
    if not files:
        raise HTTPException(400, "请选择至少 1 个本地视频或图片文件")

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            for f in files:
                await f.close()
            raise HTTPException(404, "二创工程不存在")

    broll_dir = (REMIX_UPLOAD_DIR / "broll" / str(project_id)).resolve()
    broll_dir.mkdir(parents=True, exist_ok=True)
    saved_items: list[dict[str, Any]] = []
    total_bytes = 0

    for idx, up in enumerate(files[:24], 1):
        ext = Path(up.filename or "").suffix.lower()
        if ext not in (IMAGE_EXTS | VIDEO_EXTS):
            await up.close()
            raise HTTPException(400, f"不支持的素材格式：{up.filename or ext}")
        dest = broll_dir / f"batch_{idx:02d}_{uuid.uuid4().hex[:8]}{ext}"
        f_bytes = 0
        try:
            with dest.open("wb") as fh:
                while True:
                    chunk = await up.read(1024 * 1024)
                    if not chunk:
                        break
                    f_bytes += len(chunk)
                    total_bytes += len(chunk)
                    if total_bytes > MAX_REMIX_UPLOAD_BYTES:
                        raise HTTPException(413, "批量上传素材总大小超过 1 GB")
                    await run_in_io_pool(_write_chunk, fh, chunk)
        finally:
            await up.close()

        if f_bytes <= 0:
            dest.unlink(missing_ok=True)
            continue

        v_kind = "image_slide" if ext in IMAGE_EXTS else "video_clip"
        dur_s = 0.0
        has_aud = False
        if v_kind == "video_clip":
            try:
                from ..remix.probe import probe_video_info

                p_inf = await run_in_media_pool(probe_video_info, dest)
                dur_s = round(float(p_inf.get("duration") or 0.0), 2)
                has_aud = bool(p_inf.get("has_audio"))
            except Exception:
                dur_s = 0.0
        saved_items.append({"path": dest, "kind": v_kind, "duration": dur_s, "has_audio": has_aud})

    if not saved_items:
        raise HTTPException(400, "未读取到有效的视频或图片文件")

    cursors: dict[int, float] = {i: 0.0 for i in range(len(saved_items))}
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        raw_base = spec_json.strip() or proj.spec_json or "{}"
        try:
            cur_spec = RemixSpec.model_validate_json(raw_base)
        except Exception:
            cur_spec = RemixSpec.model_validate_json(proj.spec_json or "{}")

        filled = 0
        for s_idx, sc in enumerate(cur_spec.scenes):
            if not sc.enabled:
                continue
            slot = (s_idx) % len(saved_items)
            item = saved_items[slot]
            want_dur = max(1.8, float(sc.visual.end_sec or 4.5) - float(sc.visual.start_sec or 0.0))
            st_ov: float | None = None
            ed_ov: float | None = None
            if item["kind"] == "video_clip" and item["duration"] > 1.5:
                c_pos = cursors[slot]
                if c_pos + 1.2 >= item["duration"]:
                    c_pos = 0.0
                st_ov = c_pos
                ed_ov = min(item["duration"], st_ov + want_dur)
                cursors[slot] = ed_ov if ed_ov + 1.2 < item["duration"] else 0.0
                sc.visual.zoom_ratio = 1.15 if (s_idx % 2 == 1) else 1.0

            _apply_media_to_scene_obj(
                sc,
                item["path"],
                vis_kind=item["kind"],
                clip_dur=item["duration"],
                has_audio=item["has_audio"],
                start_override=st_ov,
                end_override=ed_ov,
            )
            filled += 1

        if len(saved_items) > 1:
            proj.source_kind = "multi"
        proj.spec_json = json.dumps(cur_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = cur_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        proj_out = serialize_project(proj, include_spec=True)

    return {"ok": True, "filled_scenes": filled, "files_count": len(saved_items), "project": proj_out}


class HubSceneMediaIn(BaseModel):
    source_kind: str
    source_id: int
    apply_all: bool = False
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/scenes/{scene_id}/from-hub")
async def replace_scene_from_hub_endpoint(project_id: int, scene_id: str, body: HubSceneMediaIn):
    """直接从汇总预览库选用已下载的视频或图集替换单段（或全部）分镜画面。"""
    from app.transcript.media_prep import resolve_source_context
    from ..remix.probe import probe_video_info

    cfg = get_remix_settings()
    try:
        ctx = await run_in_media_pool(
            resolve_source_context,
            body.source_kind,
            int(body.source_id),
            include_comments=False,
        )
    except Exception as exc:
        raise HTTPException(400, f"读取素材库作品失败：{exc}") from None

    valid_files = [
        validate_local_media_path(p, allowed_exts=VIDEO_EXTS | IMAGE_EXTS, cfg=cfg)
        for p in (ctx.local_files or [])
        if p.suffix.lower() in (VIDEO_EXTS | IMAGE_EXTS)
    ]
    if not valid_files:
        raise HTTPException(400, "该作品尚未下载本地视频或图片，请先下载或直接上传本地文件")

    chosen_file = valid_files[0]
    v_kind = "image_slide" if chosen_file.suffix.lower() in IMAGE_EXTS else "video_clip"
    dur_s = 0.0
    has_aud = False
    if v_kind == "video_clip":
        try:
            inf = await run_in_media_pool(probe_video_info, chosen_file)
            dur_s = round(float(inf.get("duration") or 0.0), 2)
            has_aud = bool(inf.get("has_audio"))
        except Exception:
            dur_s = 0.0

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(body.spec)
            if body.spec is not None
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )

        if body.apply_all:
            cursor = 0.0
            for idx, sc in enumerate(cur_spec.scenes):
                if not sc.enabled:
                    continue
                f_use = valid_files[idx % len(valid_files)]
                k_use = "image_slide" if f_use.suffix.lower() in IMAGE_EXTS else "video_clip"
                want_d = max(1.8, float(sc.visual.end_sec or 4.5) - float(sc.visual.start_sec or 0.0))
                st_o = cursor if (k_use == "video_clip" and dur_s > 1.5) else None
                ed_o = min(dur_s, cursor + want_d) if st_o is not None else None
                if ed_o is not None:
                    cursor = ed_o if ed_o + 1.2 < dur_s else 0.0
                _apply_media_to_scene_obj(
                    sc, f_use, vis_kind=k_use, clip_dur=dur_s, has_audio=has_aud,
                    start_override=st_o, end_override=ed_o,
                )
        else:
            target_sc = next((s for s in cur_spec.scenes if s.id == scene_id), None)
            if target_sc is None:
                raise HTTPException(404, "未找到对应分镜段落")
            _apply_media_to_scene_obj(target_sc, chosen_file, vis_kind=v_kind, clip_dur=dur_s, has_audio=has_aud)

        proj.spec_json = json.dumps(cur_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = cur_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        proj_out = serialize_project(proj, include_spec=True)

    return {"ok": True, "project": proj_out}


@router.post("/api/remix/projects/{project_id:int}/scenes/{scene_id}/preview-tts")
async def preview_scene_tts_endpoint(project_id: int, scene_id: str, body: SceneTtsPreviewIn | None = Body(default=None)):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")

    sc = next((s for s in spec.scenes if s.id == scene_id), None)
    req = body or SceneTtsPreviewIn()
    text = (req.text or (sc.narration.text if sc else "") or "").strip()
    if not text:
        raise HTTPException(400, "请先输入该分镜的配音台词")

    voice = req.voice or (sc.narration.voice if sc else "")
    speed = req.speed if body is not None else (sc.narration.speed if sc else 1.0)
    lang = req.language or (sc.narration.language if sc else "zh")

    from ..remix.tts import TtsSynthesisError, audio_file_to_data_uri, synthesize_scene_narration
    try:
        clip = await synthesize_scene_narration(
            text=text, voice=voice, speed=speed, language=lang, scene_id=scene_id
        )
        data_uri = await run_in_io_pool(audio_file_to_data_uri, clip.audio_path)
        return {
            "ok": True,
            "scene_id": scene_id,
            "duration_sec": round(clip.duration_sec, 2),
            "cached": clip.cached,
            "chars": clip.chars,
            "audio_data_uri": data_uri,
        }
    except TtsSynthesisError as exc:
        raise HTTPException(400, str(exc)) from None


# ─────────────────── 成片渲染、草稿导出、矩阵变体与任务控制 ───────────────────

class RenderRequestIn(BaseModel):
    job_kind: str = "render_video"  # render_video | render_preview | render_carousel | export_jianying
    jianying_dir: str = ""
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/render", status_code=202)
async def render_remix_project_endpoint(project_id: int, body: RenderRequestIn | None = Body(default=None)):
    req = body or RenderRequestIn()
    # 允许前端一键带当前最新编辑态 spec 直接触发渲染/预演，免去先 PUT 再 POST 两次往返
    if req.spec is not None:
        await update_remix_project_endpoint(project_id, ProjectUpdateIn(spec=req.spec))
    try:
        return enqueue_render_job(
            project_id,
            job_kind=req.job_kind,
            jianying_dir=req.jianying_dir,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class VariantsGenerateIn(BaseModel):
    account_ids: list[int]
    source_path: str = ""
    project_id: int | None = None
    headline: str = ""
    variant_policy: VariantPolicySpec | None = None
    wait: bool = True


@router.post("/api/remix/variants/generate")
async def generate_variants_endpoint(body: VariantsGenerateIn):
    try:
        job_data = await generate_matrix_variants(
            account_ids=body.account_ids,
            source_path=body.source_path,
            project_id=body.project_id,
            variant_policy=body.variant_policy,
            headline=body.headline,
            wait=body.wait,
        )
        return {
            "ok": True,
            "job_id": job_data["id"],
            "job": job_data,
            "account_media_map": job_data.get("account_media_map") or {},
            "account_cover_map": job_data.get("account_cover_map") or {},
        }
    except (ValueError, RemixCompileError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/api/remix/jobs")
async def list_remix_jobs_endpoint(
    project_id: int = Query(default=0, ge=0),
    job_kind: str = "",
    limit: int = Query(default=30, ge=1, le=100),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    with get_session() as session:
        filters = []
        if project_id > 0:
            filters.append(RemixJob.project_id == project_id)
        if job_kind.strip():
            filters.append(RemixJob.job_kind == job_kind.strip())
        total = int(session.exec(select(func.count(RemixJob.id)).where(*filters)).one() or 0)
        stmt = select(RemixJob).where(*filters).order_by(RemixJob.id.desc())
        if page is not None:
            safe_size = max(1, min(100, int(page_size or 20)))
            pages = max(1, (total + safe_size - 1) // safe_size)
            safe_page = min(max(1, int(page or 1)), pages)
            rows = list(session.exec(stmt.offset((safe_page - 1) * safe_size).limit(safe_size)).all())
            return {
                "items": [serialize_job(r) for r in rows],
                "page": safe_page,
                "page_size": safe_size,
                "total": total,
                "pages": pages,
                "has_prev": safe_page > 1,
                "has_next": safe_page < pages,
            }
        rows = list(session.exec(stmt.limit(limit)).all())
    return {"items": [serialize_job(r) for r in rows], "total": total}


@router.get("/api/remix/jobs/{job_id:int}")
async def get_remix_job_endpoint(job_id: int):
    with get_session() as session:
        job = session.get(RemixJob, job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        return serialize_job(job)


@router.post("/api/remix/jobs/{job_id:int}/cancel")
async def cancel_remix_job_endpoint(job_id: int):
    try:
        return {"ok": True, "job": cancel_remix_job(job_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@router.api_route("/api/remix/jobs/{job_id:int}/media", methods=["GET", "HEAD"])
async def serve_remix_job_media_endpoint(job_id: int, index: int = 0):
    with get_session() as session:
        job = session.get(RemixJob, job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        try:
            outputs = json.loads(job.output_paths_json or "[]")
        except Exception:
            outputs = []
    if not isinstance(outputs, list) or index < 0 or index >= len(outputs):
        raise HTTPException(404, "任务成品文件不存在")
    target = Path(str(outputs[index]))
    if not target.is_file():
        raise HTTPException(404, "本地成品文件已被移动或删除")
    return FileResponse(
        target,
        filename=target.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-cache"},
    )


@router.api_route("/api/remix/jobs/{job_id:int}/cover", methods=["GET", "HEAD"])
async def serve_remix_job_cover_endpoint(job_id: int):
    with get_session() as session:
        job = session.get(RemixJob, job_id)
        if not job or not job.cover_path:
            raise HTTPException(404, "该任务未生成封面")
        cov = Path(job.cover_path)
    if not cov.is_file():
        raise HTTPException(404, "封面文件不存在")
    return FileResponse(cov, media_type="image/jpeg", content_disposition_type="inline")


@router.post("/api/remix/jobs/{job_id:int}/reveal")
async def reveal_remix_job_output_endpoint(job_id: int, request: Request):
    share_downloads_service._require_local_action(request)
    with get_session() as session:
        job = session.get(RemixJob, job_id)
        if not job:
            raise HTTPException(404, "任务不存在")
        try:
            outputs = json.loads(job.output_paths_json or "[]")
        except Exception:
            outputs = []
    if not outputs:
        raise HTTPException(404, "该任务尚无成品路径")
    target = Path(str(outputs[0]))
    if not target.exists():
        raise HTTPException(404, "本地文件或草稿目录不存在")
    await asyncio.to_thread(contents_service._reveal_in_file_manager, target)
    return {"ok": True, "path": str(target)}


class CacheClearIn(BaseModel):
    scope: str = "all"  # all | cache | previews


@router.post("/api/remix/cache/clear")
async def clear_remix_cache_endpoint(body: CacheClearIn | None = Body(default=None)):
    req = body or CacheClearIn()
    return await run_in_io_pool(clear_remix_cache, req.scope)


@router.post("/api/remix/bgm/upload")
async def upload_remix_bgm_endpoint(file: UploadFile = File(...)):
    """一键上传本地背景音乐文件（免手动输入本地磁盘路径）。"""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in AUDIO_EXTS:
        await file.close()
        raise HTTPException(400, f"不支持的音频格式：{ext or '未知'}（请上传 mp3 / wav / m4a / aac / flac）")

    bgm_dir = (REMIX_UPLOAD_DIR / "bgm").resolve()
    bgm_dir.mkdir(parents=True, exist_ok=True)
    dest = bgm_dir / f"bgm_{uuid.uuid4().hex[:10]}{ext}"

    total_bytes = 0
    max_bgm_bytes = 80 * 1024 * 1024
    try:
        with dest.open("wb") as fh:
            while True:
                chunk = await file.read(512 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bgm_bytes:
                    raise HTTPException(413, "背景音乐文件大小请控制在 80 MB 以内")
                await run_in_io_pool(_write_chunk, fh, chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(500, f"保存配乐文件失败：{exc}") from None
    finally:
        await file.close()

    if total_bytes <= 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "上传的配乐文件为空")

    return {
        "ok": True,
        "bgm_path": str(dest.resolve()),
        "filename": (file.filename or dest.name)[:80],
    }


# ─────────────────── 爆款结构拆解与原创脚本复刻 ───────────────────

class ReplicatePlanIn(BaseModel):
    source_kind: str = ""
    source_id: int | None = None
    transcript_id: int | None = None
    raw_reference_text: str = PydanticField(default="", max_length=12000)
    my_topic: str = PydanticField(min_length=1, max_length=160)
    my_selling_points: str = PydanticField(default="", max_length=2000)
    target_platform: str = "douyin"
    target_language: str = "zh"
    structure_mode: str = PydanticField(default="follow_ref", max_length=32)
    beat_count: int = PydanticField(default=0, ge=0, le=20)
    target_duration_sec: float = PydanticField(default=0.0, ge=0.0, le=300.0)
    custom_instruction: str = PydanticField(default="", max_length=1000)
    local_fast: bool = False


@router.post("/api/remix/replicate/plan")
async def generate_replicate_plan_endpoint(body: ReplicatePlanIn):
    from ..remix.director import RemixDirectorError
    from ..remix.replicate import generate_replication_plan

    task_key = f"remix-rep:{uuid.uuid4().hex[:8]}"
    title_short = f"爆款复刻：{body.my_topic[:40]}"

    def _on_prog(pct: float, label: str) -> None:
        progress_hub.upsert(
            task_key,
            category="remix",
            title=title_short,
            platform=body.target_platform or "douyin",
            source_tab="remix-studio",
            status="running",
            phase="replicate_plan",
            phase_label=label,
            determinate=True,
            percent=pct,
            extra={"job_kind": "replicate_plan"},
        )

    try:
        plan, usage = await generate_replication_plan(
            source_kind=body.source_kind,
            source_id=body.source_id,
            transcript_id=body.transcript_id,
            raw_reference_text=body.raw_reference_text,
            my_topic=body.my_topic,
            my_selling_points=body.my_selling_points,
            target_platform=body.target_platform,
            target_language=body.target_language,
            structure_mode=body.structure_mode,
            beat_count=body.beat_count,
            target_duration_sec=body.target_duration_sec,
            custom_instruction=body.custom_instruction,
            local_fast=body.local_fast,
            on_progress=None if body.local_fast else _on_prog,
        )
        if not body.local_fast:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="remix",
                title=title_short,
                platform=plan.target_platform,
                source_tab="remix-studio",
                status="completed",
                phase="completed",
                phase_label=f"已生成 {len(plan.beats)} 段复刻分镜脚本",
                determinate=True,
                percent=100.0,
                extra={"job_kind": "replicate_plan"},
            )
        return {"ok": True, "plan": plan.model_dump(mode="json"), "usage": usage}
    except RemixDirectorError as exc:
        if not body.local_fast:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="remix",
                title=title_short,
                platform=body.target_platform or "douyin",
                source_tab="remix-studio",
                status="failed",
                phase="failed",
                phase_label="复刻脚本生成未完成",
                error=str(exc),
                extra={"job_kind": "replicate_plan"},
            )
        raise HTTPException(400, str(exc)) from None


@router.post("/api/remix/replicate/upload-assets")
async def upload_replicate_assets_endpoint(files: list[UploadFile] = File(...)):
    """批量上传用户自有实拍视频片段或商品图作为 100% 原创复刻素材池。"""
    if not files:
        raise HTTPException(400, "请选择至少 1 个本地视频或图片文件")
    if len(files) > 24:
        raise HTTPException(400, "单次最多上传 24 个自有素材文件")

    batch_dir = (REMIX_UPLOAD_DIR / "replicate" / uuid.uuid4().hex[:10]).resolve()
    batch_dir.mkdir(parents=True, exist_ok=True)
    saved_assets: list[dict[str, Any]] = []
    total_bytes = 0

    try:
        for idx, up in enumerate(files, 1):
            ext = Path(up.filename or "").suffix.lower()
            if ext not in (VIDEO_EXTS | IMAGE_EXTS):
                await up.close()
                raise HTTPException(400, f"不支持的媒体扩展名：{up.filename or ext}")
            dest = batch_dir / f"own_{idx:02d}_{uuid.uuid4().hex[:6]}{ext}"
            file_bytes = 0
            try:
                with dest.open("wb") as fh:
                    while True:
                        chunk = await up.read(1024 * 1024)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if total_bytes > MAX_REMIX_UPLOAD_BYTES:
                            raise HTTPException(413, "上传自有素材总大小超过 1 GB 上限")
                        await run_in_io_pool(_write_chunk, fh, chunk)
            finally:
                await up.close()

            if file_bytes <= 0:
                dest.unlink(missing_ok=True)
                continue

            v_kind = "image_slide" if ext in IMAGE_EXTS else "video_clip"
            dur_s = 0.0
            if v_kind == "video_clip":
                try:
                    from ..remix.probe import probe_video_info

                    p_inf = await run_in_media_pool(probe_video_info, dest)
                    dur_s = round(float(p_inf.get("duration") or 0.0), 1)
                except Exception:
                    dur_s = 0.0

            saved_assets.append({
                "source_path": str(dest.resolve()),
                "filename": (up.filename or dest.name)[:80],
                "visual_kind": v_kind,
                "duration_sec": dur_s,
            })
    except HTTPException:
        shutil.rmtree(batch_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(batch_dir, ignore_errors=True)
        raise HTTPException(500, f"保存自有素材失败：{exc}") from None

    if not saved_assets:
        shutil.rmtree(batch_dir, ignore_errors=True)
        raise HTTPException(400, "未读取到有效的自有素材文件")

    return {"ok": True, "assets": saved_assets}


class ReplicateCreateIn(BaseModel):
    plan: dict[str, Any]
    asset_paths: list[str] = PydanticField(default_factory=list, max_length=24)
    recipe_id: str = "ai_narration_remix"
    brand_kit_id: str = "default"
    audio_mode_pref: str = "auto"
    insert_quote_cards: bool = True
    clean_canvas: bool = False
    visual_theme: str = ""
    quality_preset: str = "high"


@router.post("/api/remix/replicate/create-project")
async def create_replicate_project_endpoint(body: ReplicateCreateIn):
    from ..remix.replicate import ReplicationPlan, create_replicated_project

    try:
        parsed_plan = ReplicationPlan.model_validate(body.plan)
        result = await create_replicated_project(
            plan=parsed_plan,
            asset_paths=body.asset_paths,
            recipe_id=body.recipe_id,
            brand_kit_id=body.brand_kit_id,
            audio_mode_pref=body.audio_mode_pref,
            insert_quote_cards=body.insert_quote_cards,
            clean_canvas=body.clean_canvas,
            visual_theme=body.visual_theme,
            quality_preset=body.quality_preset,
        )
        return {"ok": True, **result}
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ─────────────────── 通用视频创作工具箱接口（字幕读写 / 音色复刻 / 高光拆条 / 视觉解说 / 语义配画 / 钩子裂变） ───────────────────

@router.get("/api/remix/voices")
async def list_remix_voices_endpoint(response: Response):
    """查询全部可用配音音色（自定义复刻音色列表 + 当前引擎预设音色 + 默认音色），便于二创按工程/分镜自由选用。"""
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True, **list_available_voices()}


@router.post("/api/remix/voices/enroll")
async def enroll_custom_voice_endpoint(
    file: UploadFile = File(...),
    name: str = Form("自定义复刻音色"),
    prompt_text: str = Form(""),
    settings_json: str = Form(""),
):
    """上传 3~15 秒人声干声样本注册自定义音色，并自动同步写回二创配置列表。"""
    from ..remix.tts import TtsSynthesisError, enroll_custom_voice_sample

    raw = await file.read(25 * 1024 * 1024)
    await file.close()
    if not raw or len(raw) > 24 * 1024 * 1024:
        raise HTTPException(400, "人声样本音频大小须在 24 MB 以内")

    cfg = get_remix_settings()
    if len(cfg.custom_voices) >= 30:
        raise HTTPException(400, "最多保存 30 个自定义复刻音色，请先删除旧音色")

    draft_update: RemixSettingsUpdate | None = None
    if (settings_json or "").strip():
        try:
            raw_settings = json.loads(settings_json)
            if not isinstance(raw_settings, dict):
                raise ValueError("配置草稿必须为 JSON 对象")
            draft_update = RemixSettingsUpdate.model_validate(raw_settings)
        except ValidationError as exc:
            raise _validation_http_error(exc) from None
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(400, f"配音配置草稿无效：{exc}") from None
        if not draft_update.tts_enabled:
            raise HTTPException(
                400,
                "请先选择一个 AI 配音方案（如「复用『文案提取』密钥」或「硅基流动 CosyVoice2」），再上传复刻音色",
            )

    try:
        tts_rt = resolve_runtime_tts(cfg=cfg, draft=draft_update)
        enrolled = await enroll_custom_voice_sample(
            raw_audio=raw,
            filename=file.filename or "sample.wav",
            custom_name=name,
            prompt_text=prompt_text,
            tts_rt=tts_rt,
            output_dir=draft_update.output_dir if draft_update is not None else cfg.output_dir,
        )
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except (TtsSynthesisError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception as exc:
        raise HTTPException(400, redact(str(exc) or exc.__class__.__name__)) from None

    item = CustomVoiceItem(
        id=enrolled["id"],
        name=enrolled["name"],
        voice_uri=enrolled["voice_uri"],
        provider=enrolled["provider"],
        ref_audio_path=enrolled["ref_audio_path"],
        prompt_text=enrolled["prompt_text"],
        created_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
    )
    if draft_update is not None:
        upd = draft_update.model_dump(mode="json")
        # 保留服务端最新的列表资产，避免并发修改被旧表单覆盖
        upd["custom_recipes"] = [r.model_dump(mode="json") for r in cfg.custom_recipes]
        upd["brand_kits"] = [k.model_dump(mode="json") for k in cfg.brand_kits]
        upd["bgm_library"] = [b.model_dump(mode="json") for b in cfg.bgm_library]
        upd["broll_dirs"] = list(cfg.broll_dirs)
    else:
        upd = cfg.model_dump(mode="json")
    upd["custom_voices"] = [*(v.model_dump(mode="json") for v in cfg.custom_voices), item.model_dump(mode="json")]
    upd["tts_default_voice"] = item.voice_uri
    if item.provider == "siliconflow":
        cur_model = str(upd.get("tts_model") or "").strip().lower()
        if not any(k in cur_model for k in ("cosyvoice", "fish", "indextts")):
            upd["tts_model"] = "FunAudioLLM/CosyVoice2-0.5B"
    try:
        saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd))
    except ValidationError as exc:
        if item.ref_audio_path:
            Path(item.ref_audio_path).unlink(missing_ok=True)
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        if item.ref_audio_path:
            Path(item.ref_audio_path).unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from None

    return {
        "ok": True,
        "voice": item.model_dump(mode="json"),
        "duration_sec": enrolled.get("duration_sec", 0.0),
        "settings": public_remix_settings(saved),
    }


@router.delete("/api/remix/voices/{voice_id}")
async def delete_custom_voice_endpoint(voice_id: str):
    from ..remix.tts import delete_cloud_custom_voice

    cfg = get_remix_settings()
    target = next((v for v in cfg.custom_voices if v.id == voice_id), None)
    cloud_deleted = False
    if target and target.provider == "siliconflow" and target.voice_uri:
        cloud_deleted = await delete_cloud_custom_voice(target.voice_uri)
    if target and target.ref_audio_path:
        try:
            p = Path(target.ref_audio_path)
            if p.is_file() and ".voices" in str(p):
                p.unlink(missing_ok=True)
        except OSError:
            pass
    remaining = [v for v in cfg.custom_voices if v.id != voice_id]
    upd = cfg.model_dump(mode="json")
    upd["custom_voices"] = [v.model_dump(mode="json") for v in remaining]
    if target and cfg.tts_default_voice == target.voice_uri:
        cur_model = (cfg.tts_model or "FunAudioLLM/CosyVoice2-0.5B").strip()
        if target.provider == "local_sidecar":
            upd["tts_default_voice"] = "default"
        elif "cosyvoice" in cur_model.lower():
            upd["tts_default_voice"] = f"{cur_model}:alex"
        else:
            upd["tts_default_voice"] = "FunAudioLLM/CosyVoice2-0.5B:alex"
    saved = save_remix_settings(RemixSettingsUpdate.model_validate(upd))
    return {
        "ok": True,
        "deleted": voice_id,
        "cloud_deleted": cloud_deleted,
        "settings": public_remix_settings(saved),
    }


@router.get("/api/remix/projects/{project_id:int}/subtitles.srt")
async def export_project_srt_endpoint(project_id: int, bilingual: bool = Query(default=True)):
    """导出当前二创工程的标准 UTF-8 SRT 字幕文件。"""
    from ..remix.subtitle import export_spec_to_srt

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")

    srt_body = export_spec_to_srt(spec, include_bilingual=bilingual)
    if not srt_body.strip():
        raise HTTPException(400, "当前分镜尚未填写任何台词或字幕文本，无法导出 SRT")

    safe_title = quote(f"{(proj.title or 'subtitles')[:40]}.srt")
    return Response(
        content=srt_body.encode("utf-8"),
        media_type="application/x-subrip; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=\"project_{project_id}.srt\"; filename*=UTF-8''{safe_title}",
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/remix/projects/{project_id:int}/subtitles/import-srt")
async def import_project_srt_endpoint(
    project_id: int,
    file: UploadFile | None = File(default=None),
    srt_text: str = Form(""),
    sync_timecodes: bool = Form(False),
    spec_json: str = Form(""),
):
    """导入标准 .srt / .vtt 字幕文件并同步更新工程分镜台词或时间轴。"""
    from ..remix.probe import probe_video_info
    from ..remix.subtitle import apply_imported_subtitles_to_spec, parse_subtitle_file_text

    raw_str = (srt_text or "").strip()
    if file is not None:
        raw_bytes = await file.read(4 * 1024 * 1024)
        await file.close()
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                raw_str = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue

    entries = parse_subtitle_file_text(raw_str)
    if not entries:
        raise HTTPException(400, "未在上传内容中识别到有效的 SRT / VTT 时间轴字幕段落")

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate_json(spec_json)
            if spec_json.strip()
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )
        src_dur = 0.0
        if sync_timecodes:
            try:
                src_p = _resolve_project_primary_source(proj)
                if src_p.suffix.lower() in VIDEO_EXTS:
                    inf = await run_in_media_pool(probe_video_info, src_p)
                    src_dur = float(inf.get("duration") or 0.0)
            except Exception:
                src_dur = 0.0

        try:
            updated_spec = apply_imported_subtitles_to_spec(
                cur_spec,
                entries,
                sync_timecodes=sync_timecodes,
                source_duration_sec=src_dur,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

        proj.spec_json = json.dumps(updated_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = updated_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        proj_out = serialize_project(proj, include_spec=True)

    return {"ok": True, "entries_count": len(entries), "project": proj_out}


async def _load_project_segments_and_duration(proj: RemixProject, spec: RemixSpec) -> tuple[list[dict[str, Any]], float, str]:
    """提取工程关联的逐字稿时间轴分段与精确源视频时长。"""
    from ..remix.probe import probe_video_info

    segments: list[dict[str, Any]] = []
    raw_title = proj.title or spec.project_title
    dur = 0.0
    with get_session() as session:
        tr_rec = session.get(ContentTranscript, proj.transcript_id) if proj.transcript_id else None
        if tr_rec is None and proj.source_id:
            tr_rec = session.exec(
                select(ContentTranscript)
                .where(
                    ContentTranscript.source_kind == proj.source_kind,
                    ContentTranscript.source_id == proj.source_id,
                    ContentTranscript.status == "done",
                )
                .order_by(ContentTranscript.id.desc())
            ).first()
        if tr_rec is not None:
            raw_title = tr_rec.title or raw_title
            dur = float(tr_rec.duration_seconds or 0.0)
            try:
                segments = json.loads(tr_rec.segments_json or "[]")
            except Exception:
                segments = []

    if not segments and spec.scenes:
        segments = [
            {
                "start": s.visual.start_sec,
                "end": s.visual.end_sec,
                "text": s.narration.text or s.label,
            }
            for s in spec.scenes
            if (s.narration.text or "").strip()
        ]

    if dur <= 0.5:
        try:
            src_primary = _resolve_project_primary_source(proj)
            if src_primary.suffix.lower() in VIDEO_EXTS:
                p_info = await run_in_media_pool(probe_video_info, src_primary)
                dur = float(p_info.get("duration") or 0.0)
        except Exception:
            pass
    if dur <= 0.5:
        dur = max((float(s.visual.end_sec or 0.0) for s in spec.scenes), default=15.0)
    return segments, max(3.0, dur), raw_title


class HighlightAnalyzeIn(BaseModel):
    max_clips: int = PydanticField(default=5, ge=1, le=12)
    min_clip_sec: float = PydanticField(default=15.0, ge=8.0, le=90.0)
    max_clip_sec: float = PydanticField(default=60.0, ge=15.0, le=180.0)
    focus_instruction: str = ""


@router.post("/api/remix/projects/{project_id:int}/highlights/analyze")
async def analyze_project_highlights_endpoint(project_id: int, body: HighlightAnalyzeIn | None = Body(default=None)):
    """分析长视频时间轴并输出带评分的高光章节候选切片列表。"""
    from ..remix.toolkit import analyze_highlight_chapters

    req = body or HighlightAnalyzeIn()
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")

    segments, dur, raw_title = await _load_project_segments_and_duration(proj, spec)
    result = await analyze_highlight_chapters(
        raw_title=raw_title,
        segments=segments,
        total_duration=dur,
        max_clips=req.max_clips,
        min_clip_sec=req.min_clip_sec,
        max_clip_sec=req.max_clip_sec,
        focus_instruction=req.focus_instruction,
    )
    return {"ok": True, "source_duration_sec": round(dur, 1), **result}


class HighlightCreateProjectsIn(BaseModel):
    clips: list[dict[str, Any]] = PydanticField(min_length=1, max_length=12)
    smart_center_crop: bool = True


@router.post("/api/remix/projects/{project_id:int}/highlights/create-projects")
async def create_highlight_projects_endpoint(project_id: int, body: HighlightCreateProjectsIn):
    """将勾选的长视频高光章节批量创建为独立的短视频二创工程。"""
    from ..remix.toolkit import build_spec_for_highlight_clip

    with get_session() as session:
        parent = session.get(RemixProject, project_id)
        if not parent:
            raise HTTPException(404, "源二创工程不存在")
        parent_spec = RemixSpec.model_validate_json(parent.spec_json or "{}")

    segments, _, _ = await _load_project_segments_and_duration(parent, parent_spec)
    created_items: list[dict[str, Any]] = []

    for clip in body.clips[:12]:
        try:
            child_spec = await build_spec_for_highlight_clip(
                parent_spec=parent_spec,
                clip=clip,
                segments=segments,
                smart_center_crop=body.smart_center_crop,
            )
        except Exception as exc:
            raise HTTPException(400, f"生成切片工程失败：{exc}") from None

        with get_session() as session:
            new_proj = RemixProject(
                title=child_spec.project_title[:160],
                source_kind=parent.source_kind,
                source_id=parent.source_id,
                source_paths_json=parent.source_paths_json,
                transcript_id=parent.transcript_id,
                platform=parent.platform,
                target_platform=child_spec.target_platform,
                recipe_id=child_spec.recipe_id,
                brand_kit_id=child_spec.brand_kit_id,
                spec_json=json.dumps(child_spec.model_dump(mode="json"), ensure_ascii=False),
                spec_hash=child_spec.compute_spec_hash(),
                status="draft",
            )
            session.add(new_proj)
            session.commit()
            session.refresh(new_proj)
            created_items.append(serialize_project(new_proj, include_spec=False))

    return {"ok": True, "created_count": len(created_items), "projects": created_items}


class VisualNarrateIn(BaseModel):
    style_tone: str = "story_commentary"
    target_language: str = "zh"
    instruction: str = ""
    frame_count: int = PydanticField(default=9, ge=4, le=9)
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/visual-narrate")
async def visual_narrate_project_endpoint(project_id: int, body: VisualNarrateIn | None = Body(default=None)):
    """抽帧拼图识别视频画面内容，为无台词或纯实拍素材自动创作分镜与同步解说词。"""
    from ..remix.director import RemixDirectorError
    from ..remix.toolkit import generate_visual_storyboard_narration

    req = body or VisualNarrateIn()
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(req.spec)
            if req.spec is not None
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )

    try:
        updated_spec, meta = await generate_visual_storyboard_narration(
            base_spec=cur_spec,
            style_tone=req.style_tone,
            target_language=req.target_language,
            custom_instruction=req.instruction,
            frame_count=req.frame_count,
        )
    except (RemixDirectorError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        proj.spec_json = json.dumps(updated_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = updated_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        proj_out = serialize_project(proj, include_spec=True)

    return {"ok": True, "project": proj_out, "meta": meta}


class AutoMatchBrollIn(BaseModel):
    only_empty: bool = False
    prefer_video: bool = True
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/auto-match-broll")
async def auto_match_project_broll_endpoint(project_id: int, body: AutoMatchBrollIn | None = Body(default=None)):
    """按每镜台词语义从本地素材中心自动检索并填充画面片段。"""
    from ..remix.toolkit import auto_match_local_broll

    req = body or AutoMatchBrollIn()
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(req.spec)
            if req.spec is not None
            else RemixSpec.model_validate_json(proj.spec_json or "{}")
        )

    try:
        updated_spec, stats = await auto_match_local_broll(
            spec=cur_spec,
            only_empty=req.only_empty,
            prefer_video=req.prefer_video,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        proj.spec_json = json.dumps(updated_spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = updated_spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        proj_out = serialize_project(proj, include_spec=True)

    return {"ok": True, "project": proj_out, "stats": stats}


class FissionHooksIn(BaseModel):
    variant_count: int = PydanticField(default=3, ge=2, le=5)
    angle_hint: str = ""
    create_projects: bool = True
    spec: dict[str, Any] | None = None


@router.post("/api/remix/projects/{project_id:int}/fission-hooks")
async def fission_project_hooks_endpoint(project_id: int, body: FissionHooksIn | None = Body(default=None)):
    """固定核心主体分镜，裂变多组不同黄金前 3 秒钩子与标题框的独立二创工程。"""
    from ..remix.toolkit import generate_multi_hook_variants

    req = body or FissionHooksIn()
    with get_session() as session:
        parent = session.get(RemixProject, project_id)
        if not parent:
            raise HTTPException(404, "源二创工程不存在")
        cur_spec = (
            RemixSpec.model_validate(req.spec)
            if req.spec is not None
            else RemixSpec.model_validate_json(parent.spec_json or "{}")
        )

    try:
        variants = await generate_multi_hook_variants(
            base_spec=cur_spec,
            variant_count=req.variant_count,
            angle_hint=req.angle_hint,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

    created_projects: list[dict[str, Any]] = []
    if req.create_projects:
        for item in variants:
            v_spec: RemixSpec = item["spec"]
            with get_session() as session:
                new_proj = RemixProject(
                    title=v_spec.project_title[:160],
                    source_kind=parent.source_kind,
                    source_id=parent.source_id,
                    source_paths_json=parent.source_paths_json,
                    transcript_id=parent.transcript_id,
                    platform=parent.platform,
                    target_platform=v_spec.target_platform,
                    recipe_id=v_spec.recipe_id,
                    brand_kit_id=v_spec.brand_kit_id,
                    spec_json=json.dumps(v_spec.model_dump(mode="json"), ensure_ascii=False),
                    spec_hash=v_spec.compute_spec_hash(),
                    status="draft",
                )
                session.add(new_proj)
                session.commit()
                session.refresh(new_proj)
                created_projects.append(serialize_project(new_proj, include_spec=False))

    return {
        "ok": True,
        "variants": [
            {
                "index": v["index"],
                "style_tag": v["style_tag"],
                "title": v["title"],
                "header_title": v["header_title"],
                "opening_narration": v["opening_narration"],
            }
            for v in variants
        ],
        "created_projects": created_projects,
    }


# ─────────────────── AI 生图 / 生视频多渠道 API（即梦 / 可灵 / MiniMax H3 / 聚合中转）与节点画布 ───────────────────

class MediaGenTestChannelIn(BaseModel):
    channel_id: str = ""
    channel: MediaGenChannelUpdate | None = None


@router.post("/api/remix/mediagen/test-channel")
async def test_mediagen_channel_endpoint(body: MediaGenTestChannelIn):
    from ..remix.mediagen import test_mediagen_channel

    try:
        ch = resolve_runtime_mediagen_channel(
            body.channel_id,
            draft_channel=body.channel,
        )
    except ValidationError as exc:
        raise _validation_http_error(exc) from None
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return await test_mediagen_channel(ch)


class MediaGenOptimizePromptIn(BaseModel):
    shot_guide: str = ""
    narration_text: str = ""
    role: str = ""
    style_hint: str = ""
    provider_type: str = "minimax_h3"
    kind: str = "video"
    has_ref_image: bool = False
    aspect_ratio: str = "9:16"
    duration_sec: int = PydanticField(default=5, ge=2, le=30)


@router.post("/api/remix/mediagen/optimize-prompt")
async def optimize_mediagen_prompt_endpoint(body: MediaGenOptimizePromptIn):
    from ..remix.mediagen import optimize_mediagen_prompt

    eff_kind = "image" if body.kind == "image" else "video"
    res = await optimize_mediagen_prompt(
        shot_guide=body.shot_guide,
        narration_text=body.narration_text,
        role=body.role,
        style_hint=body.style_hint,
        provider_type=body.provider_type,
        kind=eff_kind,  # type: ignore[arg-type]
        has_ref_image=body.has_ref_image,
        aspect_ratio=body.aspect_ratio,
        duration_sec=body.duration_sec,
    )
    return {"ok": True, **res}


@router.post("/api/remix/mediagen/upload-ref")
async def upload_mediagen_ref_endpoint(
    file: UploadFile = File(...),
    role: str = Form("image_ref"),
):
    """上传角色参考图、首尾帧图或 H3 多模态参考视频/音频到本地受信任目录。"""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_MEDIA_EXTS:
        raise HTTPException(400, f"不支持的参考素材格式：{file.filename or ext}")
    ref_dir = REMIX_UPLOAD_DIR / "refs"
    ref_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"ref_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
    dest = ref_dir / safe_name
    total = 0
    try:
        with dest.open("wb") as out_fh:
            while chunk := await file.read(1 << 20):
                total += len(chunk)
                if total > 128 * 1024 * 1024:
                    raise HTTPException(413, "单个参考素材不能超过 128 MB")
                await run_in_io_pool(_write_chunk, out_fh, chunk)
        if total <= 0:
            dest.unlink(missing_ok=True)
            raise HTTPException(400, "上传的文件内容为空")
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    resolved = str(dest.resolve())
    inferred_role = role
    if ext in VIDEO_EXTS:
        inferred_role = "video_ref"
    elif ext in AUDIO_EXTS:
        inferred_role = "audio_ref"
    elif role not in {"first_frame", "last_frame", "image_ref", "subject_ref"}:
        inferred_role = "image_ref"

    return {
        "ok": True,
        "role": inferred_role,
        "path": resolved,
        "name": file.filename or safe_name,
        "preview_url": f"/api/remix/mediagen/ref-media?path={quote(resolved)}",
    }


@router.get("/api/remix/mediagen/ref-media")
async def get_mediagen_ref_media_endpoint(path: str = Query(..., min_length=1)):
    try:
        valid = validate_local_media_path(path, allowed_exts=ALLOWED_MEDIA_EXTS, label="参考素材")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return FileResponse(str(valid), headers={"Cache-Control": "private, max-age=3600"})


class ExtractTailIn(BaseModel):
    video_path: str = PydanticField(min_length=1, max_length=1024)


@router.post("/api/remix/mediagen/extract-tail")
async def extract_mediagen_tail_endpoint(body: ExtractTailIn):
    from ..remix.mediagen import MediaGenError, extract_tail_frame_for_video

    try:
        tail_p = await extract_tail_frame_for_video(body.video_path)
    except (ValueError, MediaGenError) as exc:
        raise HTTPException(400, str(exc)) from None
    resolved = str(tail_p.resolve())
    return {
        "ok": True,
        "path": resolved,
        "preview_url": f"/api/remix/mediagen/ref-media?path={quote(resolved)}",
    }


class MediaGenSubmitIn(BaseModel):
    project_id: int = 0
    scene_id: str = ""
    node_id: str = ""
    kind: str = "video"          # video | image
    channel_id: str = ""
    model: str = ""
    prompt: str = PydanticField(min_length=1, max_length=2500)
    negative_prompt: str = PydanticField(default="", max_length=800)
    aspect_ratio: str = "9:16"
    duration_sec: int = PydanticField(default=5, ge=2, le=30)
    resolution: str = ""
    generate_audio: bool = False
    ref_inputs: list[dict[str, Any]] = PydanticField(default_factory=list, max_length=12)
    force_regenerate: bool = False
    auto_apply_scene: bool = False


@router.post("/api/remix/mediagen/generate", status_code=202)
async def submit_mediagen_task_endpoint(body: MediaGenSubmitIn):
    from ..remix.mediagen import MediaGenError, enqueue_mediagen_task

    eff_kind = "image" if body.kind == "image" else "video"
    try:
        task = await enqueue_mediagen_task(
            project_id=body.project_id,
            scene_id=body.scene_id,
            node_id=body.node_id,
            kind=eff_kind,  # type: ignore[arg-type]
            channel_id=body.channel_id,
            model=body.model,
            prompt=body.prompt,
            negative_prompt=body.negative_prompt,
            aspect_ratio=body.aspect_ratio,
            duration_sec=body.duration_sec,
            resolution=body.resolution,
            generate_audio=body.generate_audio,
            ref_inputs=body.ref_inputs,
            force_regenerate=body.force_regenerate,
            auto_apply_scene=body.auto_apply_scene,
        )
        return {"ok": True, "task": task}
    except (ValueError, MediaGenError) as exc:
        raise HTTPException(400, str(exc)) from None


class BatchSceneGenIn(BaseModel):
    scene_ids: list[str] = PydanticField(default_factory=list, max_length=24)
    kind: str = "video"
    channel_id: str = ""
    model: str = ""
    duration_sec: int = PydanticField(default=5, ge=2, le=30)
    resolution: str = ""
    generate_audio: bool = False
    style_hint: str = ""
    optimize_prompts: bool = True
    ref_inputs: list[dict[str, Any]] = PydanticField(default_factory=list, max_length=12)
    auto_apply_scene: bool = True
    force_regenerate: bool = False


@router.post("/api/remix/projects/{project_id:int}/mediagen/batch", status_code=202)
async def batch_project_mediagen_endpoint(project_id: int, body: BatchSceneGenIn):
    """用户显式确认后，批量为选定分镜发起 AI 生视频/生图任务并自动回填分镜。"""
    from ..remix.mediagen import MediaGenError, enqueue_mediagen_task, optimize_mediagen_prompt

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")

    eff_kind = "image" if body.kind == "image" else "video"
    try:
        ch = resolve_runtime_mediagen_channel(body.channel_id, kind=eff_kind)  # type: ignore[arg-type]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

    selected_set = set(body.scene_ids or [])
    target_scenes = [
        sc for sc in spec.scenes
        if sc.enabled and (not selected_set or sc.id in selected_set)
    ][:16]
    if not target_scenes:
        raise HTTPException(400, "没有可生成的启用分镜")

    created_tasks: list[dict[str, Any]] = []
    for sc in target_scenes:
        span_sec = max(4, min(15, int(round(max(2.0, sc.visual.end_sec - sc.visual.start_sec)))))
        eff_dur = body.duration_sec or span_sec
        base_prompt = (sc.visual.gen_meta or {}).get("prompt") or sc.visual.shot_guide or sc.narration.text or sc.label
        if body.optimize_prompts:
            opt = await optimize_mediagen_prompt(
                shot_guide=sc.visual.shot_guide,
                narration_text=sc.narration.text,
                role=sc.label,
                style_hint=body.style_hint,
                provider_type=ch.provider_type,
                kind=eff_kind,  # type: ignore[arg-type]
                has_ref_image=bool(body.ref_inputs),
                aspect_ratio=spec.canvas.aspect,
                duration_sec=eff_dur,
            )
            prompt_txt = opt.get("prompt") or base_prompt
        else:
            prompt_txt = f"{base_prompt}。{body.style_hint}".strip("。") if body.style_hint else base_prompt

        try:
            task = await enqueue_mediagen_task(
                project_id=project_id,
                scene_id=sc.id,
                kind=eff_kind,  # type: ignore[arg-type]
                channel_id=ch.id,
                model=body.model,
                prompt=prompt_txt,
                aspect_ratio=spec.canvas.aspect,
                duration_sec=eff_dur,
                resolution=body.resolution,
                generate_audio=body.generate_audio,
                ref_inputs=body.ref_inputs,
                force_regenerate=body.force_regenerate,
                auto_apply_scene=body.auto_apply_scene,
            )
            created_tasks.append(task)
        except (ValueError, MediaGenError) as exc:
            raise HTTPException(400, str(exc)) from None

    return {"ok": True, "count": len(created_tasks), "tasks": created_tasks}


@router.get("/api/remix/mediagen/tasks")
async def list_mediagen_tasks_endpoint(
    project_id: int = Query(default=0, ge=0),
    scene_id: str = "",
    node_id: str = "",
    kind: str = "",
    limit: int = Query(default=60, ge=1, le=200),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    from ..remix.mediagen import serialize_gen_task

    with get_session() as session:
        filters = []
        if project_id > 0:
            filters.append(RemixGenTask.project_id == project_id)
        if scene_id.strip():
            filters.append(RemixGenTask.scene_id == scene_id.strip())
        if node_id.strip():
            filters.append(RemixGenTask.node_id == node_id.strip())
        if kind.strip() in {"video", "image"}:
            filters.append(RemixGenTask.kind == kind.strip())
        total = int(session.exec(select(func.count(RemixGenTask.id)).where(*filters)).one() or 0)
        stmt = select(RemixGenTask).where(*filters).order_by(RemixGenTask.id.desc())
        if page is not None:
            safe_size = max(1, min(100, int(page_size or 20)))
            pages = max(1, (total + safe_size - 1) // safe_size)
            safe_page = min(max(1, int(page or 1)), pages)
            rows = list(session.exec(stmt.offset((safe_page - 1) * safe_size).limit(safe_size)).all())
            return {
                "items": [serialize_gen_task(r) for r in rows],
                "page": safe_page,
                "page_size": safe_size,
                "total": total,
                "pages": pages,
                "has_prev": safe_page > 1,
                "has_next": safe_page < pages,
            }
        rows = list(session.exec(stmt.limit(limit)).all())
        items = [serialize_gen_task(r) for r in rows]
    return {"items": items, "total": total}


@router.get("/api/remix/mediagen/tasks/{task_id:int}")
async def get_mediagen_task_endpoint(task_id: int):
    from ..remix.mediagen import serialize_gen_task

    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if not row:
            raise HTTPException(404, "生成任务不存在")
        return serialize_gen_task(row)


@router.post("/api/remix/mediagen/tasks/{task_id:int}/cancel")
async def cancel_mediagen_task_endpoint(task_id: int):
    from ..remix.mediagen import cancel_mediagen_task

    try:
        return {"ok": True, "task": cancel_mediagen_task(task_id)}
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None


@router.post("/api/remix/mediagen/tasks/{task_id:int}/refresh")
async def refresh_mediagen_task_endpoint(task_id: int, auto_apply_scene: bool = Query(default=False)):
    from ..remix.mediagen import MediaGenError, refresh_mediagen_task

    try:
        task = await refresh_mediagen_task(task_id, auto_apply_scene=auto_apply_scene)
        return {"ok": True, "task": task}
    except (ValueError, MediaGenError) as exc:
        raise HTTPException(400, str(exc)) from None


class ApplyGenTaskIn(BaseModel):
    project_id: int
    scene_id: str = PydanticField(min_length=1, max_length=64)
    use_native_audio: bool | None = None


@router.post("/api/remix/mediagen/tasks/{task_id:int}/apply")
async def apply_mediagen_task_endpoint(task_id: int, body: ApplyGenTaskIn):
    from ..remix.mediagen import apply_gentask_to_scene

    try:
        proj = apply_gentask_to_scene(
            project_id=body.project_id,
            scene_id=body.scene_id,
            task_id=task_id,
            use_native_audio=body.use_native_audio,
        )
        return {"ok": True, "project": proj}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/api/remix/mediagen/tasks/{task_id:int}")
async def delete_mediagen_task_endpoint(task_id: int, clean_files: bool = Query(default=False)):
    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if not row:
            raise HTTPException(404, "生成任务不存在")
        paths = [row.output_path, row.thumb_path, row.tail_frame_path] if clean_files else []
        session.delete(row)
        session.commit()
    if clean_files:
        for p_str in paths:
            if not p_str:
                continue
            try:
                p = Path(p_str)
                if p.is_file() and "generated" in str(p).replace("\\", "/"):
                    p.unlink(missing_ok=True)
            except OSError:
                pass
    return {"ok": True, "deleted": task_id}


@router.get("/api/remix/mediagen/tasks/{task_id:int}/media")
async def stream_mediagen_task_media_endpoint(task_id: int):
    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if not row or not row.output_path:
            raise HTTPException(404, "生成文件不存在")
        p = Path(row.output_path)
    if not p.is_file():
        raise HTTPException(404, "本地生成文件已移除")
    return FileResponse(str(p), headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/remix/mediagen/tasks/{task_id:int}/thumb")
async def stream_mediagen_task_thumb_endpoint(task_id: int):
    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if not row:
            raise HTTPException(404, "生成任务不存在")
        target = row.thumb_path or (row.output_path if row.kind == "image" else "")
    if not target or not Path(target).is_file():
        raise HTTPException(404, "缩略图不存在")
    return FileResponse(str(target), headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/remix/mediagen/tasks/{task_id:int}/tail-frame")
async def stream_mediagen_task_tail_endpoint(task_id: int):
    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if not row or not row.tail_frame_path:
            raise HTTPException(404, "尾帧图不存在")
        target = row.tail_frame_path
    if not Path(target).is_file():
        raise HTTPException(404, "本地尾帧图不存在")
    return FileResponse(str(target), headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/remix/projects/{project_id:int}/canvas")
async def get_project_canvas_endpoint(project_id: int, rebuild: bool = Query(default=False)):
    from ..remix.mediagen import build_default_canvas_graph_from_spec, serialize_gen_task

    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        tasks = list(
            session.exec(
                select(RemixGenTask)
                .where(RemixGenTask.project_id == project_id)
                .order_by(RemixGenTask.id.desc())
                .limit(120)
            ).all()
        )
        serialized_tasks = [serialize_gen_task(t) for t in tasks]
        saved_graph = {}
        if not rebuild and getattr(proj, "canvas_graph_json", ""):
            try:
                parsed = json.loads(proj.canvas_graph_json or "{}")
                if isinstance(parsed, dict) and isinstance(parsed.get("nodes"), list) and parsed["nodes"]:
                    saved_graph = parsed
            except Exception:
                saved_graph = {}
        if not saved_graph:
            saved_graph = build_default_canvas_graph_from_spec(proj, spec, tasks)
            proj.canvas_graph_json = json.dumps(saved_graph, ensure_ascii=False)
            proj.updated_at = datetime.utcnow()
            session.add(proj)
            session.commit()
    return {
        "ok": True,
        "graph": saved_graph,
        "tasks": serialized_tasks,
    }


class SaveCanvasGraphIn(BaseModel):
    graph: dict[str, Any] = PydanticField(default_factory=dict)


@router.put("/api/remix/projects/{project_id:int}/canvas")
async def save_project_canvas_endpoint(project_id: int, body: SaveCanvasGraphIn):
    with get_session() as session:
        proj = session.get(RemixProject, project_id)
        if not proj:
            raise HTTPException(404, "二创工程不存在")
        proj.canvas_graph_json = json.dumps(body.graph or {}, ensure_ascii=False)
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
    return {"ok": True}


@router.post("/api/remix/projects/{project_id:int}/canvas/sync-to-spec")
async def sync_project_canvas_to_spec_endpoint(project_id: int, body: SaveCanvasGraphIn):
    from ..remix.mediagen import sync_canvas_graph_to_spec

    try:
        return sync_canvas_graph_to_spec(project_id=project_id, graph=body.graph)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ─────────────────── 持久化角色 / 产品 / 场景资产库（Asset Vault）API ───────────────────

@router.get("/api/remix/assets")
async def list_remix_assets_endpoint(
    kind: str = Query(default=""),
    q: str = Query(default=""),
    page: int | None = Query(default=None, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    from ..remix.mediagen import list_remix_assets

    all_items = list_remix_assets(kind=kind, q=q)
    total = len(all_items)
    if page is not None:
        safe_size = max(1, min(100, int(page_size or 20)))
        pages = max(1, (total + safe_size - 1) // safe_size)
        safe_page = min(max(1, int(page or 1)), pages)
        start = (safe_page - 1) * safe_size
        return {
            "ok": True,
            "items": all_items[start:start + safe_size],
            "page": safe_page,
            "page_size": safe_size,
            "total": total,
            "pages": pages,
            "has_prev": safe_page > 1,
            "has_next": safe_page < pages,
        }
    return {"ok": True, "items": all_items, "total": total}


@router.post("/api/remix/assets")
async def create_remix_asset_endpoint(
    name: str = Form(""),
    kind: str = Form("character"),
    prompt_dna: str = Form(""),
    voice_uri: str = Form(""),
    notes: str = Form(""),
    source_path: str = Form(""),
    task_id: int = Form(0),
    file: UploadFile | None = File(default=None),
):
    from ..remix.mediagen import create_remix_asset

    cfg = get_remix_settings()
    saved_upload = ""
    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in IMAGE_EXTS:
            raise HTTPException(400, f"资产参考图仅支持图片格式（{', '.join(sorted(IMAGE_EXTS))}）")
        assets_dir = Path(cfg.output_dir).expanduser().resolve() / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        dest = assets_dir / f"asset_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
        written = 0
        try:
            with dest.open("wb") as fp:
                while True:
                    chunk = await file.read(512 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > 25 * 1024 * 1024:
                        raise HTTPException(413, "单张资产图片不能超过 25 MB")
                    fp.write(chunk)
        finally:
            await file.close()
        saved_upload = str(dest)

    try:
        item = create_remix_asset(
            name=name,
            kind=kind,
            image_path=saved_upload or source_path,
            task_id=task_id if task_id > 0 else None,
            prompt_dna=prompt_dna,
            voice_uri=voice_uri,
            notes=notes,
            cfg=cfg,
        )
        return {"ok": True, "asset": item}
    except ValueError as exc:
        if saved_upload:
            Path(saved_upload).unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from None


@router.put("/api/remix/assets/{asset_id:int}")
async def update_remix_asset_endpoint(
    asset_id: int,
    name: str = Form(""),
    kind: str = Form(""),
    prompt_dna: str = Form(""),
    voice_uri: str = Form(""),
    notes: str = Form(""),
    task_id: int = Form(0),
    file: UploadFile | None = File(default=None),
):
    from ..remix.mediagen import update_remix_asset

    cfg = get_remix_settings()
    saved_upload: str | None = None
    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in IMAGE_EXTS:
            raise HTTPException(400, f"资产参考图仅支持图片格式（{', '.join(sorted(IMAGE_EXTS))}）")
        assets_dir = Path(cfg.output_dir).expanduser().resolve() / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        dest = assets_dir / f"asset_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
        written = 0
        try:
            with dest.open("wb") as fp:
                while True:
                    chunk = await file.read(512 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > 25 * 1024 * 1024:
                        raise HTTPException(413, "单张资产图片不能超过 25 MB")
                    fp.write(chunk)
        finally:
            await file.close()
        saved_upload = str(dest)

    try:
        item = update_remix_asset(
            asset_id,
            name=name if name else None,
            kind=kind if kind else None,
            image_path=saved_upload,
            task_id=task_id if task_id > 0 else None,
            prompt_dna=prompt_dna,
            voice_uri=voice_uri,
            notes=notes,
            cfg=cfg,
        )
        return {"ok": True, "asset": item}
    except ValueError as exc:
        if saved_upload:
            Path(saved_upload).unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from None


@router.delete("/api/remix/assets/{asset_id:int}")
async def delete_remix_asset_endpoint(asset_id: int):
    from ..remix.mediagen import delete_remix_asset

    ok = delete_remix_asset(asset_id)
    if not ok:
        raise HTTPException(404, "资产不存在")
    return {"ok": True, "deleted": asset_id}


@router.get("/api/remix/assets/{asset_id:int}/media")
async def stream_remix_asset_media_endpoint(asset_id: int):
    with get_session() as session:
        row = session.get(RemixAsset, asset_id)
        if not row or not row.image_path:
            raise HTTPException(404, "资产图片不存在")
        p = Path(row.image_path)
    if not p.is_file():
        raise HTTPException(404, "本地资产图片文件已移除")
    return FileResponse(str(p), headers={"Cache-Control": "private, max-age=3600"})


class GenerateAssetImageIn(BaseModel):
    name: str = ""
    kind: str = "character"
    prompt_dna: str = ""
    channel_id: str = ""
    model: str = ""
    aspect_ratio: str = "3:4"


@router.post("/api/remix/assets/generate-image", status_code=202)
async def generate_asset_image_endpoint(body: GenerateAssetImageIn):
    from ..remix.mediagen import MediaGenError, build_asset_portrait_prompt, enqueue_mediagen_task

    if not (body.prompt_dna or body.name).strip():
        raise HTTPException(400, "请先填写资产名称或外貌/场景特征描述")
    full_prompt = build_asset_portrait_prompt(
        name=body.name,
        kind=body.kind,
        prompt_dna=body.prompt_dna,
    )
    try:
        task = await enqueue_mediagen_task(
            project_id=0,
            scene_id="",
            node_id="asset_vault",
            kind="image",
            channel_id=body.channel_id,
            model=body.model,
            prompt=full_prompt,
            aspect_ratio=body.aspect_ratio or ("16:9" if body.kind == "scene" else "3:4"),
            auto_apply_scene=False,
        )
        return {"ok": True, "task": task}
    except (ValueError, MediaGenError) as exc:
        raise HTTPException(400, str(exc)) from None
