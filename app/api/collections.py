"""关键词采集任务创建、进度查询、媒体预览及报表导出接口。"""
from __future__ import annotations

from datetime import datetime
import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import func, or_, update
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.models import AccountRiskState, KeywordCollectionComment, KeywordCollectionContent, KeywordCollectionJob
from app.operations import record_account_operation
from app.progress_hub import progress_hub
from app.services import collections as collections_service
from app.services import contents as contents_service
from app.services import login_sessions as login_sessions_service
from app.services import metadata as metadata_service
from app.services import share_downloads as share_downloads_service
from app.services import thumb_cache
from app.services.task_rules import resolve_collection_account_id
from app.submissions import submit_once

router = APIRouter()


@router.post("/api/collections")
async def create_keyword_collection(body: collections_service.KeywordCollectionIn, request: Request = None):
    with get_session() as session:
        def create():
            platform, keywords, quality, download_dir, options = collections_service._validated_collection_input(body)
            account_id = resolve_collection_account_id(
                session,
                platform=platform,
                source_type=options["source_type"],
                requested_id=body.account_id,
            )
            job = KeywordCollectionJob(
                platform=platform, account_id=account_id,
                keywords=json.dumps(keywords, ensure_ascii=False),
                max_contents_per_keyword=body.max_contents_per_keyword,
                **options,
                max_comments_per_content=body.max_comments_per_content,
                include_replies=body.include_replies,
                download_media=body.download_media,
                video_quality=quality, download_dir=download_dir,
            )
            session.add(job); session.flush()
            return collections_service._collection_job_dict(job)
        payload, created = submit_once(session, request=request, scope="collection", body=body, create=create)
    if app_runtime.engine and created:
        app_runtime.engine.enqueue_collection_job(payload["id"])
        record_account_operation(
            platform=payload["platform"], account_id=payload["account_id"],
            task_type="collection", task_id=payload["id"], action="queued",
            status="pending", target="、".join(payload.get("keywords") or []), channel="queue")
    return payload


def _reset_comment_progress(session, job_id: int) -> None:
    # 仅清除本轮采集断点。保留历史评论，由写入端按评论 ID 去重。
    session.execute(
        update(KeywordCollectionContent)
        .where(KeywordCollectionContent.job_id == job_id, KeywordCollectionContent.comments_complete.is_(True))
        .values(comments_complete=False)
    )


@router.put("/api/collections/{job_id}")
async def update_keyword_collection(job_id: int, body: collections_service.KeywordCollectionIn):
    """修改已结束任务的配置；历史作品/评论保留，续跑时按任务去重。"""
    platform, keywords, quality, download_dir, options = collections_service._validated_collection_input(body)
    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            raise HTTPException(404, "采集任务不存在")
        if str(job.source_type or "keyword") != "keyword":
            raise HTTPException(400, "历史非关键词采集任务已下线，无法继续编辑或续跑；请新建关键词采集任务或前往「主页作品监控」")
        if platform != job.platform:
            raise HTTPException(400, "采集任务创建后不能变更平台")
        if job.status in {"pending", "running"}:
            raise HTTPException(409, "等待或执行中的任务请先取消，再编辑配置")
        account_id = resolve_collection_account_id(
            session,
            platform=platform,
            source_type=options["source_type"],
            requested_id=body.account_id,
        )

        if (job.max_comments_per_content != body.max_comments_per_content
                or job.include_replies != body.include_replies):
            _reset_comment_progress(session, job_id)
        job.account_id = account_id
        job.keywords = json.dumps(keywords, ensure_ascii=False)
        job.max_contents_per_keyword = body.max_contents_per_keyword
        for field, value in options.items():
            setattr(job, field, value)
        job.max_comments_per_content = body.max_comments_per_content
        job.include_replies = body.include_replies
        job.download_media = body.download_media
        job.video_quality = quality
        job.download_dir = download_dir
        job.current_keyword = ""
        job.current_step = "配置已更新，可点击续跑"
        job.processed_keyword_count = 0
        job.current_item_index = 0
        job.current_item_total = 0
        job.cancel_requested = False
        session.add(job); session.commit(); session.refresh(job)
        payload = collections_service._collection_job_dict(job)
    record_account_operation(
        platform=payload["platform"], account_id=payload["account_id"],
        task_type="collection", task_id=payload["id"], action="configured",
        status=payload["status"], target="、".join(payload.get("keywords") or []), channel="api")
    return payload


@router.get("/api/collections")
async def list_keyword_collections(platform: str | None = None, limit: int = 100):
    limit = max(1, min(limit, 300))
    with get_session() as session:
        stmt = select(KeywordCollectionJob)
        if platform in {"douyin", "xhs", "rednote", "kuaishou", "shipinhao", "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube"}:
            stmt = stmt.where(KeywordCollectionJob.platform == platform)
        rows = session.exec(
            stmt.order_by(KeywordCollectionJob.created_at.desc()).limit(limit)).all()
        account_ids = sorted({int(r.account_id) for r in rows if r.account_id})
        risk_states = (
            {
                st.account_id: st
                for st in session.exec(
                    select(AccountRiskState).where(
                        AccountRiskState.account_id.in_(account_ids)
                    )
                ).all()
            }
            if account_ids
            else {}
        )
        return [
            collections_service._collection_job_dict(
                row,
                risk_state=risk_states.get(row.account_id) if row.account_id else None,
                risk_state_loaded=True,
            )
            for row in rows
        ]


@router.get("/api/collections/{job_id}")
async def get_keyword_collection(job_id: int):
    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            raise HTTPException(404, "采集任务不存在")
        risk_state = session.get(AccountRiskState, job.account_id) if job.account_id else None
        return collections_service._collection_job_dict(
            job, risk_state=risk_state, risk_state_loaded=True
        )


@router.get("/api/collections/{job_id}/contents")
async def list_keyword_collection_contents(job_id: int, keyword: str = "",
                                           q: str = "", download_status: str = "",
                                           page: int = 1, page_size: int = 20):
    page = max(1, page)
    page_size = max(1, min(page_size, 100))
    with get_session() as session:
        if not session.get(KeywordCollectionJob, job_id):
            raise HTTPException(404, "采集任务不存在")
        filters = [KeywordCollectionContent.job_id == job_id]
        if keyword:
            filters.append(or_(
                KeywordCollectionContent.keyword == keyword,
                KeywordCollectionContent.matched_keywords.contains(
                    json.dumps(keyword, ensure_ascii=False), autoescape=True),
            ))
        if download_status:
            filters.append(KeywordCollectionContent.download_status == download_status)
        terms = contents_service._content_search_terms(q)
        if terms:
            clauses = []
            for term in terms:
                lowered = term.lower()
                clauses.append(func.lower(KeywordCollectionContent.desc).contains(lowered, autoescape=True))
                clauses.append(func.lower(KeywordCollectionContent.aweme_id).contains(lowered, autoescape=True))
                clauses.append(func.lower(KeywordCollectionContent.author_name).contains(lowered, autoescape=True))
                clauses.append(func.lower(KeywordCollectionContent.keyword).contains(lowered, autoescape=True))
                clauses.append(func.lower(KeywordCollectionContent.matched_keywords).contains(lowered, autoescape=True))
            filters.append(or_(*clauses))
        count_stmt = select(func.count(KeywordCollectionContent.id)).where(*filters)
        total = int(session.exec(count_stmt).one() or 0)
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = session.exec(
            select(KeywordCollectionContent).where(*filters)
            .order_by(KeywordCollectionContent.created_at.desc())
            .offset((page - 1) * page_size).limit(page_size)
        ).all()
        return {
            "items": [collections_service._collection_content_dict(row) for row in rows],
            "page": page, "page_size": page_size, "total": total,
            "pages": pages, "has_prev": page > 1, "has_next": page < pages,
        }


def _get_collection_content(session, job_id: int,
                            content_id: int) -> KeywordCollectionContent:
    row = session.get(KeywordCollectionContent, content_id)
    if not row or row.job_id != job_id:
        raise HTTPException(404, "采集作品不存在")
    return row


@router.api_route(
    "/api/collections/{job_id}/contents/{content_id}/cover",
    methods=["GET", "HEAD"],
)
async def keyword_collection_content_cover(job_id: int, content_id: int):
    """优先直接返回本地已下载的作品封面或图集首图；未下载作品则自动持久化缓存到本地磁盘后返回。"""
    with get_session() as session:
        row = _get_collection_content(session, job_id, content_id)
        local_path = row.local_path
        aweme_id = row.aweme_id
        raw_cover = row.cover_url
        platform = row.platform
    local_cover = thumb_cache.find_work_local_cover(local_path, aweme_id)
    if local_cover is not None:
        return thumb_cache.file_thumb_response(local_cover)
    if raw_cover:
        return await thumb_cache.serve_cached_thumb(raw_cover, platform=platform)
    raise HTTPException(404, "封面不存在")


@router.get("/api/collections/{job_id}/contents/{content_id}/media")
async def keyword_collection_content_media(job_id: int, content_id: int):
    """Return local-first media URLs for the collection result preview."""
    with get_session() as session:
        row = _get_collection_content(session, job_id, content_id)
        local_paths = collections_service._collection_local_media_paths(row)
        remote_medias = collections_service._collection_remote_medias(row)
        local_medias = [{
            "kind": "image" if path.suffix.lower() in collections_service._COLLECTION_IMAGE_EXTS else "video",
            "url": f"/api/collections/{job_id}/contents/{content_id}/local-media/{index}",
        } for index, path in enumerate(local_paths)]
        local_video = next(
            (item for item in local_medias if item["kind"] == "video"), None)
        playable_remote = [
            {
                **{k: v for k, v in item.items() if k != "encrypted"},
                "url": (
                    thumb_cache.local_thumb_api_url(str(item.get("url") or ""), platform=row.platform)
                    if item.get("kind") == "image"
                    else item.get("url", "")
                ),
            }
            for item in remote_medias
            if not item.get("encrypted")
        ]
        medias = local_medias if local_medias else playable_remote
        has_cover = bool(thumb_cache.find_work_local_cover(row.local_path, row.aweme_id) or row.cover_url)
        cover_api_url = f"/api/collections/{job_id}/contents/{content_id}/cover" if has_cover else ""
        return {
            "id": row.id, "platform": row.platform, "desc": row.desc,
            "media_type": row.media_type, "cover_url": cover_api_url,
            "local_path": row.local_path, "medias": medias,
            "local_url": local_video["url"] if local_video else "",
            "source_url": (f"https://www.xiaohongshu.com/explore/{row.aweme_id}"
                           if row.platform == "xhs"
                           else (row.source_url or f"https://www.rednote.com/zh/discovery/item/{row.aweme_id}")
                           if row.platform == "rednote"
                           else row.source_url
                           if row.platform == "tiktok"
                           else (row.source_url or "https://channels.weixin.qq.com/platform/post/list")
                           if row.platform == "shipinhao"
                           else f"https://www.kuaishou.com/short-video/{row.aweme_id}"
                           if row.platform == "kuaishou"
                           else (row.source_url or (
                               f"https://www.bilibili.com/opus/{row.aweme_id}"
                               if str(row.aweme_id or "").isdigit() and len(str(row.aweme_id or "")) >= 15
                               else f"https://www.bilibili.com/video/{row.aweme_id}"
                           ))
                           if row.platform == "bilibili"
                           else (row.source_url or f"https://www.instagram.com/p/{row.aweme_id}/")
                           if row.platform == "instagram"
                           else (row.source_url or f"https://x.com/i/web/status/{row.aweme_id}")
                           if row.platform == "twitter"
                           else (row.source_url or f"https://www.facebook.com/{row.aweme_id}")
                           if row.platform == "facebook"
                           else (row.source_url or f"https://www.youtube.com/watch?v={row.aweme_id}")
                           if row.platform == "youtube"
                           else f"https://www.douyin.com/video/{row.aweme_id}"),
        }


@router.api_route(
    "/api/collections/{job_id}/contents/{content_id}/local-media/{media_index}",
    methods=["GET", "HEAD"],
)
async def keyword_collection_local_media(job_id: int, content_id: int,
                                         media_index: int):
    """Stream a downloaded collection media file for inline browser preview."""
    with get_session() as session:
        row = _get_collection_content(session, job_id, content_id)
        paths = collections_service._collection_local_media_paths(row)
    if media_index < 0 or media_index >= len(paths):
        raise HTTPException(404, "本地媒体不存在")
    path = paths[media_index]
    return FileResponse(
        path,
        filename=path.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/api/collections/{job_id}/contents/{content_id}/reveal")
async def reveal_keyword_collection_content(job_id: int, content_id: int,
                                            request: Request):
    """Reveal a downloaded collection file (or its gallery directory)."""
    share_downloads_service._require_local_action(request)
    with get_session() as session:
        row = _get_collection_content(session, job_id, content_id)
        path = collections_service._collection_local_path(row)
    if not path:
        raise HTTPException(404, "本地文件不存在")
    try:
        await asyncio.to_thread(contents_service._reveal_in_file_manager, path)
    except OSError as exc:
        raise HTTPException(500, f"打开文件夹失败：{exc}") from exc
    return {"ok": True}


@router.post("/api/collections/{job_id}/contents/{content_id}/open")
async def open_keyword_collection_content(job_id: int, content_id: int,
                                          request: Request):
    """Open the downloaded media in the operating system's default application."""
    share_downloads_service._require_local_action(request, "open")
    with get_session() as session:
        row = _get_collection_content(session, job_id, content_id)
        media_paths = collections_service._collection_local_media_paths(row)
        path = media_paths[0] if media_paths else collections_service._collection_local_path(row)
    if not path:
        raise HTTPException(404, "本地文件不存在")
    try:
        await asyncio.to_thread(contents_service._open_local_path, path)
    except OSError as exc:
        raise HTTPException(500, f"打开文件失败：{exc}") from exc
    return {"ok": True}


class CollectionContentBatchDownloadIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)


@router.post("/api/collections/{job_id}/contents/{content_id}/download")
async def download_keyword_collection_content(job_id: int, content_id: int, async_mode: bool = False):
    """手动单条补下关键词采集作品的媒体文件。"""
    if not app_runtime.engine or not getattr(app_runtime.engine, "keyword_collector", None):
        raise HTTPException(503, "引擎未就绪")
    with get_session() as session:
        _get_collection_content(session, job_id, content_id)
    if async_mode:
        res = app_runtime.engine.keyword_collector.enqueue_batch_collection_downloads(job_id, [content_id])
        return {"ok": True, "async": True, "task_key": f"download:collection:{content_id}", **res}
    return await app_runtime.engine.keyword_collector.download_collection_content(job_id, content_id)


@router.post("/api/collections/{job_id}/contents/batch-download")
async def batch_download_keyword_collection_contents(job_id: int, body: CollectionContentBatchDownloadIn):
    """将关键词采集结果中的多条作品投入后台异步补下载队列。"""
    if not app_runtime.engine or not getattr(app_runtime.engine, "keyword_collector", None):
        raise HTTPException(503, "引擎未就绪")
    content_ids = list(dict.fromkeys(int(i) for i in body.ids if int(i) > 0))
    if not content_ids:
        raise HTTPException(400, "请先选择要下载的作品")
    if len(content_ids) > 200:
        raise HTTPException(400, "单次批量下载最多支持 200 条作品")
    with get_session() as session:
        if not session.get(KeywordCollectionJob, job_id):
            raise HTTPException(404, "采集任务不存在")
    return app_runtime.engine.keyword_collector.enqueue_batch_collection_downloads(job_id, content_ids)


@router.get("/api/collections/{job_id}/comments")
async def list_keyword_collection_comments(job_id: int, content_id: int | None = None,
                                           q: str = "", ip_label: str = "",
                                           user_sec_uid: str = "",
                                           reply_type: str = "",
                                           sort: str = "latest",
                                           dedupe_users: bool = False,
                                           paginate: bool = False, page: int = 1,
                                           page_size: int = 50, limit: int = 300):
    limit = max(1, min(limit, 1000))
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    with get_session() as session:
        job, statement = collections_service._collection_comment_query(
            session, job_id, content_id=content_id, q=q, ip_label=ip_label,
            user_sec_uid=user_sec_uid, dedupe_users=dedupe_users,
            reply_type=reply_type)
        ordering = collections_service._collection_comment_ordering(sort)
        if not paginate:
            rows = session.exec(statement.order_by(*ordering).limit(limit)).all()
            return collections_service._collection_comment_payloads(session, rows)
        total = int(session.exec(
            select(func.count()).select_from(statement.subquery())
        ).one())
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        rows = session.exec(
            statement.order_by(*ordering)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        content_summary = None
        if content_id is not None:
            content_row = session.get(KeywordCollectionContent, content_id)
            if content_row and content_row.job_id == job_id:
                content_summary = {
                    "id": content_row.id,
                    "aweme_id": content_row.aweme_id,
                    "platform": content_row.platform,
                    "keyword": "、".join(content_row.source_keywords),
                    "desc": content_row.desc or "",
                    "author_name": content_row.author_name or "",
                    "like_count": content_row.like_count,
                    "comment_count": content_row.comment_count,
                    "collected_comment_count": content_row.collected_comment_count,
                    "url": collections_service._collection_content_url(content_row),
                }
        return {
            "items": collections_service._collection_comment_payloads(session, rows),
            "total": total, "page": page, "page_size": page_size,
            "pages": pages, "has_prev": page > 1, "has_next": page < pages,
            "job_id": job_id, "content_id": content_id,
            "platform": job.platform, "content": content_summary,
        }


@router.post("/api/collections/{job_id}/cancel")
async def cancel_keyword_collection(job_id: int):
    should_abort_worker = False
    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            raise HTTPException(404, "采集任务不存在")
        if job.status in {"done", "partial", "failed", "canceled"}:
            return collections_service._collection_job_dict(job)
        already_requested = bool(job.cancel_requested)
        job.cancel_requested = True
        if job.status == "pending" or (app_runtime.engine is None and already_requested):
            job.status = "canceled"
            job.current_step = "已取消"
            job.finished_at = datetime.utcnow()
        else:
            job.current_step = "正在安全停止"
            should_abort_worker = True
        session.add(job); session.commit(); session.refresh(job)
        payload = collections_service._collection_job_dict(job)
    if should_abort_worker and app_runtime.engine is not None and hasattr(app_runtime.engine, "cancel_collection_job"):
        await app_runtime.engine.cancel_collection_job(job_id)
        with get_session() as session:
            refreshed = session.get(KeywordCollectionJob, job_id)
            if refreshed is not None:
                payload = collections_service._collection_job_dict(refreshed)
    elif payload.get("status") == "canceled":
        settled_cids: list[int] = []
        with get_session() as session:
            for crow in session.exec(
                select(KeywordCollectionContent)
                .where(KeywordCollectionContent.job_id == job_id)
                .where(KeywordCollectionContent.download_status.in_(("pending", "downloading")))
            ).all():
                crow.download_status = "skipped"
                session.add(crow)
                if crow.id is not None:
                    settled_cids.append(crow.id)
            if settled_cids:
                session.commit()
        for cid in settled_cids:
            progress_hub.remove(f"download:collection:{cid}")
        progress_hub.unregister_cancel(f"collection:{job_id}")
        progress_hub.update_if_exists(
            f"collection:{job_id}",
            status="canceled",
            phase="canceled",
            phase_label="已取消",
            error="",
            action_required=None,
            next_allowed_at=None,
            cancelable=False,
            immediate=True,
        )
    record_account_operation(
        platform=payload["platform"], account_id=payload["account_id"],
        task_type="collection", task_id=payload["id"], action="cancel_requested",
        status=payload["status"], target=payload.get("source_name") or
        "、".join(payload.get("keywords") or []), channel="api")
    return payload


class CollectionRetryIn(BaseModel):
    original_account_id: int
    account_id: int = PydanticField(ge=0)


@router.post("/api/collections/{job_id}/retry")
async def retry_keyword_collection(job_id: int, body: CollectionRetryIn | None = None):
    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            raise HTTPException(404, "采集任务不存在")
        if str(job.source_type or "keyword") != "keyword":
            raise HTTPException(400, "历史非关键词采集任务已下线，无法续跑；请新建关键词采集任务或前往「主页作品监控」")
        if job.status in {"pending", "running"}:
            raise HTTPException(409, "任务仍在等待或执行中")
        original_id = int(job.account_id or 0)
        if body and (job.status not in {"failed", "partial"} or body.original_account_id != original_id):
            raise HTTPException(409, "任务或绑定账号已变化，请刷新队列后重试")
        account_id = resolve_collection_account_id(
            session, platform=job.platform, requested_id=body.account_id if body else original_id)

    browser_synced = False
    if account_id and account_id == original_id and await login_sessions_service.has_active_open_browser(account_id):
        browser_synced = await login_sessions_service.close_open_browser_for_account(
            account_id, nudge=False)

    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            raise HTTPException(404, "采集任务不存在")
        if job.status in {"pending", "running"}:
            raise HTTPException(409, "任务仍在等待或执行中")
        if int(job.account_id or 0) != original_id or (body and job.status not in {"failed", "partial"}):
            raise HTTPException(409, "任务状态已变化，请刷新后重试")
        job.account_id = resolve_collection_account_id(session, platform=job.platform, requested_id=account_id)
        try:
            total_keywords = len(json.loads(job.keywords or "[]"))
        except (TypeError, ValueError, json.JSONDecodeError):
            total_keywords = 0
        saved_done = max(0, int(job.processed_keyword_count or 0))
        keep_progress = (
            job.status in {"partial", "failed", "canceled"}
            and 0 < saved_done < total_keywords
        )
        if job.status == "done":
            _reset_comment_progress(session, job_id)
        job.status = "pending"
        job.current_keyword = ""
        job.current_step = "等待继续"
        job.processed_keyword_count = saved_done if keep_progress else 0
        job.current_item_index = 0
        job.current_item_total = 0
        job.error_count = 0
        job.error = ""
        job.blocked_reason = ""
        job.blocked_signal = ""
        job.blocked_operation = ""
        job.blocked_at = None
        job.next_allowed_at = None
        job.cancel_requested = False
        job.started_at = None
        job.finished_at = None
        session.add(job); session.commit(); session.refresh(job)
        payload = collections_service._collection_job_dict(job)
    payload["browser_synced"] = browser_synced
    progress_hub.remove(f"collection:{job_id}")
    if app_runtime.engine:
        app_runtime.engine.enqueue_collection_job(job_id)
    record_account_operation(
        platform=payload["platform"], account_id=payload["account_id"],
        task_type="collection", task_id=payload["id"], action="requeued",
        status="pending", target=payload.get("source_name") or
        "、".join(payload.get("keywords") or []), channel="queue")
    return payload


class CollectionBatchDeleteIn(BaseModel):
    ids: list[int] = PydanticField(default_factory=list)


@router.delete("/api/collections/{job_id}")
async def delete_keyword_collection(job_id: int):
    removed_content_ids: list[int] = []
    with get_session() as session:
        job = session.get(KeywordCollectionJob, job_id)
        if not job:
            progress_hub.remove(f"collection:{job_id}")
            return {"ok": True, "deleted": 0}
        if job.status == "running":
            raise HTTPException(409, "请先取消正在执行的任务")
        for row in session.exec(
                select(KeywordCollectionComment)
                .where(KeywordCollectionComment.job_id == job_id)).all():
            session.delete(row)
        for row in session.exec(
                select(KeywordCollectionContent)
                .where(KeywordCollectionContent.job_id == job_id)).all():
            if row.id is not None:
                removed_content_ids.append(row.id)
            session.delete(row)
        session.delete(job); session.commit()
    progress_hub.remove(f"collection:{job_id}")
    for cid in removed_content_ids:
        progress_hub.remove(f"download:collection:{cid}")
    return {"ok": True, "deleted": 1}


@router.post("/api/collections/batch-delete")
async def batch_delete_keyword_collections(body: CollectionBatchDeleteIn):
    job_ids = list(dict.fromkeys(int(i) for i in body.ids if int(i) > 0))
    deleted = 0
    deleted_ids: list[int] = []
    deleted_content_ids: list[int] = []
    skipped_running: list[int] = []
    if job_ids:
        with get_session() as session:
            for job_id in job_ids:
                job = session.get(KeywordCollectionJob, job_id)
                if not job:
                    continue
                if job.status == "running":
                    skipped_running.append(job_id)
                    continue
                for row in session.exec(
                        select(KeywordCollectionComment)
                        .where(KeywordCollectionComment.job_id == job_id)).all():
                    session.delete(row)
                for row in session.exec(
                        select(KeywordCollectionContent)
                        .where(KeywordCollectionContent.job_id == job_id)).all():
                    if row.id is not None:
                        deleted_content_ids.append(row.id)
                    session.delete(row)
                session.delete(job)
                deleted += 1
                deleted_ids.append(job_id)
            session.commit()
    for job_id in deleted_ids:
        progress_hub.remove(f"collection:{job_id}")
    for cid in deleted_content_ids:
        progress_hub.remove(f"download:collection:{cid}")
    return {
        "ok": True,
        "deleted": deleted,
        "deleted_ids": deleted_ids,
        "skipped_running": skipped_running,
    }


@router.get("/api/collections/{job_id}/export.xlsx")
def export_keyword_collection(job_id: int, content_id: int | None = None,
                              q: str = "", ip_label: str = "",
                              user_sec_uid: str = "",
                              reply_type: str = "",
                              sort: str = "latest",
                              dedupe_users: bool = False):
    with get_session() as session:
        job, statement = collections_service._collection_comment_query(
            session, job_id, content_id=content_id, q=q, ip_label=ip_label,
            user_sec_uid=user_sec_uid, dedupe_users=dedupe_users,
            reply_type=reply_type)
        ordering = collections_service._collection_comment_ordering(sort)
        comments = session.exec(statement.order_by(
            KeywordCollectionComment.aweme_id, *ordering)).all()
        filters = [("评论范围", "当前作品" if content_id is not None else "全部作品")]
        if (q or "").strip():
            filters.append(("评论关键词", (q or "").strip()))
        if (ip_label or "").strip():
            filters.append(("地区", (ip_label or "").strip()))
        if (user_sec_uid or "").strip():
            filters.append(("用户标识", (user_sec_uid or "").strip()))
        if reply_type == "top":
            filters.append(("评论类型", "仅主评论"))
        elif reply_type == "reply":
            filters.append(("评论类型", "仅回复"))
        if dedupe_users:
            filters.append(("用户去重", "按用户标识保留最新评论"))
        all_filtered_statement = collections_service._collection_comment_query(
            session, job_id, content_id=content_id, q=q, ip_label=ip_label,
            user_sec_uid=user_sec_uid, dedupe_users=False,
            reply_type=reply_type)[1]
        lead_comments = session.exec(all_filtered_statement.order_by(*ordering)).all()
        has_filters = bool((q or "").strip() or (ip_label or "").strip()
                           or (user_sec_uid or "").strip()
                           or reply_type in {"top", "reply"}
                           or content_id is not None or dedupe_users)
        if has_filters:
            referenced_ids = {row.content_id for row in lead_comments}
            if referenced_ids:
                contents = session.exec(
                    select(KeywordCollectionContent)
                    .where(KeywordCollectionContent.job_id == job_id)
                    .where(KeywordCollectionContent.id.in_(referenced_ids))
                    .order_by(KeywordCollectionContent.keyword,
                              KeywordCollectionContent.create_time.desc())
                ).all()
            else:
                contents = []
        else:
            contents = session.exec(
                select(KeywordCollectionContent)
                .where(KeywordCollectionContent.job_id == job_id)
                .order_by(KeywordCollectionContent.keyword,
                          KeywordCollectionContent.create_time.desc())).all()
        from app.reporting import build_keyword_collection_report
        payload = build_keyword_collection_report(
            job, contents, comments, filters=filters,
            lead_comments=lead_comments)
    return metadata_service._report_download(payload, f"keyword-collection-{job_id}")
