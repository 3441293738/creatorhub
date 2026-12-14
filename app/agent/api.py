"""Local UI API & MCP endpoints for read queries, local image attachments, and confirmed actions."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time
from typing import Literal
import uuid

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlmodel import select

from ..db import get_session
from ..models import AgentRun, AgentWorkflow
from ..progress_hub import run_in_io_pool
from .catalog import CatalogError, discover_models
from .config import (
    AgentSettings,
    ConnectionSettings,
    ModelCatalogRequest,
    SettingsUpdate,
    activate_channel,
    delete_channel,
    get_settings,
    list_channels,
    public_settings,
    resolve_api_key,
    save_channel,
    save_settings,
)
from .media import (
    IMAGE_EXTENSIONS,
    MAX_ATTACHMENTS,
    MAX_IMAGE_FILE_BYTES,
    MAX_VIDEO_FILE_BYTES,
    MEDIA_EXTENSIONS,
    VIDEO_EXTENSIONS,
    resolve_preview_token,
    resolve_user_attachments,
    validate_local_attachment,
)
from .providers import ModelError, ModelSession
from .runtime import RunInput, cancel_run, get_conversation, get_run, public_run, start_run
from .tools import READ_TOOLS, Platform, read_tool, tool_definitions
from .workflows import (
    ACTION_TOOL_SPECS,
    action_tool_definitions,
    apply_plan,
    preflight_plan,
    execute_action_tool,
)

AGENT_UPLOAD_DIR = Path("./data/uploads/agent")


def validation_error(exc: ValidationError) -> HTTPException:
    return HTTPException(422, exc.errors(include_input=False, include_context=False, include_url=False))


def _write_chunk(handle, data: bytes) -> None:
    handle.write(data)


class PlanPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    step_overrides: dict[str, dict] | None = None


class Approval(PlanPreview):
    confirmed: Literal[True]


class ResolvePathsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(default="", max_length=4000)
    paths: list[str] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)


class DraftTestRequest(ConnectionSettings):
    model: str = Field(min_length=1, max_length=160)
    output_token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    timeout_seconds: int = Field(default=60, ge=5, le=180)
    clear_api_key: bool = False
    channel_id: str | None = Field(default=None, max_length=64, pattern=r"^[a-zA-Z0-9_-]*$")


async def run_events(run_id, request):
    """Read-only SSE snapshots. Reconnection never starts/replays a model call."""
    previous, heartbeat = None, time.monotonic()
    while not await request.is_disconnected():
        record = await asyncio.to_thread(get_run, run_id)
        data = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        if data != previous:
            yield "event: snapshot\ndata: " + data + "\n\n"
            previous = data
            heartbeat = time.monotonic()
        elif time.monotonic() - heartbeat >= 10:
            yield ": keepalive\n\n"
            heartbeat = time.monotonic()
        if record["status"] not in {"queued", "running"}:
            yield "event: done\ndata: " + json.dumps({"id": run_id}) + "\n\n"
            return
        await asyncio.sleep(0.2)


def create_router(executors: dict, *, publish_check) -> APIRouter:
    router = APIRouter(prefix="/api/agent", tags=["AI 助手"])

    @router.get("/settings")
    def settings(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return public_settings()

    @router.put("/settings")
    def configure(body: dict = Body(...)):
        try:
            return save_settings(SettingsUpdate.model_validate(body))
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.get("/channels")
    def channels(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return list_channels()

    @router.post("/channels", status_code=201)
    def add_channel(body: dict = Body(...)):
        try:
            return save_channel(SettingsUpdate.model_validate(body), create=True)
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.put("/channels/{channel_id}")
    def edit_channel(channel_id: str, body: dict = Body(...)):
        try:
            return save_channel(SettingsUpdate.model_validate(body), channel_id)
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.post("/channels/{channel_id}/activate")
    def choose_channel(channel_id: str):
        try:
            return activate_channel(channel_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.delete("/channels/{channel_id}")
    def remove_channel(channel_id: str):
        try:
            return delete_channel(channel_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    async def check_model(cfg):
        if not cfg.base_url or not cfg.model:
            raise HTTPException(409, "请先填写模型地址与模型 ID")
        tick = time.monotonic()
        try:
            result = await ModelSession(cfg, "Reply with OK only.", "Connection test.").complete([])
            elapsed = round(time.monotonic() - tick, 1)
            ok = bool(result.text.strip())
            return {
                "ok": ok,
                "latency_ms": int((time.monotonic() - tick) * 1000),
                "detail": (
                    f"连接正常（耗时 {elapsed}s，模型 {cfg.model} 已响应）。"
                    if ok
                    else "上游连接成功但未返回文本，请检查协议类型或模型 ID 是否匹配。"
                ),
            }
        except ModelError as exc:
            return {"ok": False, "detail": str(exc)}

    @router.post("/test")
    async def test_model():
        return await check_model(get_settings())

    @router.post("/test-draft")
    async def test_draft_model(body: dict = Body(...)):
        try:
            req = DraftTestRequest.model_validate(body)
            old = get_settings(req.channel_id) if req.channel_id else AgentSettings()
            key = resolve_api_key(req, old)
            cfg = AgentSettings(
                provider=req.provider,
                base_url=req.base_url,
                api_key=key,
                api_path_mode=req.api_path_mode,
                model=req.model.strip(),
                output_token_parameter=req.output_token_parameter,
                timeout_seconds=req.timeout_seconds,
                max_output_tokens=256,
            )
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return await check_model(cfg)

    @router.post("/channels/{channel_id}/test")
    async def test_channel(channel_id: str):
        try:
            cfg = get_settings(channel_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        return await check_model(cfg)

    @router.post("/models")
    async def models(response: Response, body: dict = Body(...)):
        response.headers["Cache-Control"] = "no-store"
        try:
            request = ModelCatalogRequest.model_validate(body)
            old = get_settings(request.channel_id) if request.channel_id != "" else AgentSettings()
            key = resolve_api_key(request, old)
            connection = ConnectionSettings(provider=request.provider, base_url=request.base_url, api_key=key)
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        try:
            return await discover_models(connection)
        except CatalogError as exc:
            raise HTTPException(502, str(exc), headers={"Cache-Control": "no-store"}) from None

    # ── Local image attachment upload / path resolution / safe previews ──

    @router.post("/attachments/upload")
    async def upload_attachments(files: list[UploadFile] = File(...)):
        if not files:
            raise HTTPException(422, "请选择至少一个图片或视频文件")
        if len(files) > MAX_ATTACHMENTS:
            raise HTTPException(422, f"单次最多添加 {MAX_ATTACHMENTS} 个媒体文件")
        AGENT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        saved: list[dict] = []
        created: list[Path] = []
        try:
            for f in files:
                ext = Path(f.filename or "").suffix.lower() or ".jpg"
                if ext not in MEDIA_EXTENSIONS:
                    raise HTTPException(422, f"文件 {f.filename or ''} 不是支持的图片或视频格式")
                is_video = ext in VIDEO_EXTENSIONS
                max_bytes = MAX_VIDEO_FILE_BYTES if is_video else MAX_IMAGE_FILE_BYTES
                dest = AGENT_UPLOAD_DIR / f"{uuid.uuid4().hex}{ext}"
                written = 0
                with open(dest, "xb") as out:
                    created.append(dest)
                    while chunk := await f.read(1 << 20):
                        written += len(chunk)
                        if written > max_bytes:
                            raise HTTPException(422, f"文件 {f.filename or dest.name} 超过大小上限")
                        await run_in_io_pool(_write_chunk, out, chunk)
                meta = await asyncio.to_thread(validate_local_attachment, str(dest), include_preview_token=not is_video)
                meta["name"] = Path(f.filename or dest.name).name
                meta["source"] = "upload"
                saved.append(meta)
        except BaseException as exc:
            for path in created:
                path.unlink(missing_ok=True)
            if isinstance(exc, ValueError):
                raise HTTPException(422, str(exc)) from None
            raise
        return {"files": saved}

    @router.post("/attachments/resolve-paths")
    async def resolve_attachment_paths(body: ResolvePathsIn):
        try:
            files, skipped = await asyncio.to_thread(
                resolve_user_attachments,
                body.paths,
                prompt_text=body.text,
                include_preview_token=True,
            )
            return {"files": files, "skipped": skipped}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.get("/attachments/preview/{token}")
    async def preview_attachment_token(token: str):
        path = resolve_preview_token(token)
        if path is None:
            raise HTTPException(404, "图片预览已过期或文件不存在")
        return FileResponse(path, filename=path.name, content_disposition_type="inline")

    @router.get("/runs/{run_id}/attachments/{index:int}")
    async def preview_run_attachment(run_id: str, index: int):
        if index < 0:
            raise HTTPException(404, "图片附件不存在")
        with get_session() as s:
            row = s.get(AgentRun, run_id)
            if not row:
                raise HTTPException(404, "分析记录不存在")
            try:
                items = json.loads(getattr(row, "attachments_json", "[]") or "[]")
            except Exception:
                items = []
        if index >= len(items) or not isinstance(items[index], dict):
            raise HTTPException(404, "图片附件不存在")
        raw = str(items[index].get("path") or "").strip()
        p = Path(raw)
        if not raw or not p.is_file() or p.suffix.lower() not in IMAGE_EXTENSIONS:
            raise HTTPException(404, "本地图片已移动或不存在")
        return FileResponse(p, filename=p.name, content_disposition_type="inline")

    @router.get("/workflows/{plan_id}/media/{step_index:int}/{media_index:int}")
    async def preview_workflow_media(plan_id: str, step_index: int, media_index: int, cover: bool = False):
        if step_index < 0 or media_index < 0:
            raise HTTPException(404, "媒体预览不存在")
        with get_session() as s:
            row = s.get(AgentWorkflow, plan_id)
            if not row:
                raise HTTPException(404, "工作流草稿不存在")
            try:
                plan = json.loads(row.plan_json or "{}")
                steps = plan.get("steps") or []
                step = steps[step_index]
                media_paths = step.get("media_paths") or []
                raw = str((step.get("cover_path") if cover else media_paths[media_index]) or "").strip()
            except Exception:
                raise HTTPException(404, "媒体预览不存在") from None
        p = Path(raw)
        if not raw or not p.is_file() or p.suffix.lower() not in MEDIA_EXTENSIONS:
            raise HTTPException(404, "本地素材已移动或不存在")
        return FileResponse(p, filename=p.name, content_disposition_type="inline",
                            headers={"Cache-Control": "private, no-cache"})

    @router.delete("/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str):
        """Delete a local conversation's runs and workflow drafts (never touches active runs or business tasks)."""
        cid = conversation_id.strip()
        if not cid or len(cid) > 80:
            raise HTTPException(422, "无效的对话 ID")
        with get_session() as s:
            rows = s.exec(
                select(AgentRun).where((AgentRun.conversation_id == cid) | (AgentRun.id == cid))
            ).all()
            if not rows:
                raise HTTPException(404, "对话记录不存在")
            if any(r.status in {"queued", "running"} for r in rows):
                raise HTTPException(409, "该对话正在生成中，请先停止后再删除")
            run_ids = [r.id for r in rows]
            plans = s.exec(select(AgentWorkflow).where(AgentWorkflow.run_id.in_(run_ids))).all()
            if any(plan.status == "applying" for plan in plans):
                raise HTTPException(409, "该对话有正在提交的工作流，请等待提交结束")
            for plan in plans:
                s.delete(plan)
            for r in rows:
                s.delete(r)
            s.commit()
        return {"ok": True, "deleted_runs": len(run_ids)}

    @router.get("/context")
    def context(platform: Platform = "", account_id: int | None = Query(None, gt=0)):
        scope = {"platform": platform, "account_id": account_id}
        return {
            "accounts": read_tool("list_accounts", {"limit": 50}, **scope),
            "tasks": read_tool("list_tasks", {"limit": 50}, **scope),
            "metrics": read_tool("get_metrics", {}, **scope),
        }

    @router.get("/runs")
    def history(platform: Platform = "", limit: int = Query(20, ge=1, le=50)):
        with get_session() as s:
            query = select(AgentRun)
            if platform:
                query = query.where(AgentRun.platform == platform)
            rows = s.exec(query.order_by(AgentRun.created_at.desc()).limit(limit)).all()
            return [public_run(row, include_evidence=False) for row in rows]

    @router.post("/runs", status_code=202)
    async def create_run(body: RunInput):
        return start_run(body)

    @router.get("/runs/{run_id}")
    def run(run_id: str):
        return get_run(run_id)

    @router.get("/runs/{run_id}/conversation")
    def conversation(run_id: str):
        return get_conversation(run_id)

    @router.get("/runs/{run_id}/events")
    async def events(run_id: str, request: Request):
        await asyncio.to_thread(get_run, run_id)  # Report a missing ID before sending 200.
        return StreamingResponse(
            run_events(run_id, request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    @router.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        return await cancel_run(run_id)

    @router.post("/workflows/{plan_id}/preflight")
    def preflight(plan_id: str, body: PlanPreview):
        return preflight_plan(plan_id, body.plan_hash, body.step_overrides, publish_check)

    @router.post("/workflows/{plan_id}/apply")
    async def apply(plan_id: str, body: Approval):
        if not get_settings().enabled:
            raise HTTPException(409, "AI 助手已停用；请先启用后再确认草稿")
        return await apply_plan(plan_id, body.plan_hash, executors, step_overrides=body.step_overrides,
                                publish_check=publish_check)

    @router.get("/tools")
    def tools():
        cfg = get_settings()
        if not cfg.mcp_enabled:
            raise HTTPException(403, "MCP 查询服务尚未启用")
        result = tool_definitions()
        visual = next(tool for tool in result if tool["name"] == "inspect_local_image")
        visual["inputSchema"]["properties"]["analyze_visual"]["default"] = False
        visual["description"] = "校验本地图片并返回元信息，默认不发送图片。"
        if cfg.mcp_visual_enabled:
            visual["description"] += " 显式指定 analyze_visual=true 可发送给视觉模型，可能产生费用。"
            visual["external"] = True
        else:
            visual["inputSchema"]["properties"]["analyze_visual"]["const"] = False
        if cfg.mcp_write_enabled:
            result = [*result, *action_tool_definitions()]
        return result

    @router.post("/tools/{name}")
    async def call_tool(name: str, arguments: dict = Body(...)):
        cfg = get_settings()
        if not cfg.mcp_enabled:
            raise HTTPException(403, "MCP 查询服务尚未启用")
        try:
            if name in READ_TOOLS:
                if name == "inspect_local_image":
                    arguments = {"analyze_visual": False, **arguments}
                    if arguments["analyze_visual"] and not cfg.mcp_visual_enabled:
                        raise HTTPException(403, "MCP 视觉分析未授权；仅支持本地图片元信息查询")
                return await asyncio.to_thread(
                    read_tool,
                    name,
                    arguments,
                    allowed_media_dirs=cfg.local_media_dirs,
                )
            if name in ACTION_TOOL_SPECS:
                if not cfg.mcp_write_enabled:
                    raise HTTPException(403, "尚未开启「开放本机 MCP 写操作」；请先在 AI 助手高级设置中开启")
                return await execute_action_tool(name, arguments, executors, allowed_media_dirs=cfg.local_media_dirs)
            raise HTTPException(422, "未开放此工具")
        except HTTPException:
            raise
        except ValidationError as exc:
            raise validation_error(exc) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    return router
