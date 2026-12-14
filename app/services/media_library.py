"""Read-only local media browser. Only an explicit user selection enters a plan."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import String, cast, literal, or_, select, union_all

from ..db import get_session
from ..models import (
    AgentRun, ContentRecord, ContentTranscript, DouyinAccount, FeedDiscovery, FeedWork,
    KeywordCollectionContent, KeywordCollectionJob, MonitorTarget, PublishTask,
    RemixJob, RemixProject, ShareDownloadRecord,
)
from ..transcript.media_prep import resolve_record_local_files
from .contents import _content_local_media_paths

IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif", ".avif"})
VIDEO_EXTS = frozenset({
    ".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv", ".flv", ".wmv", ".mpeg", ".mpg",
    ".3gp", ".ts", ".mts", ".m2ts", ".vob", ".ogv", ".mxf",
})
UPLOAD_DIR = Path("./data/uploads")
SOURCES = ("monitor", "collection", "feed", "share", "publish", "attachment", "local", "remix")
_KEY = secrets.token_bytes(32)


def _records(kind, *, platform="", account_id=None, source_id="", source_ids=(), parent_id=None, q=""):
    """One projection per source. Filter before sorting so older hits are reachable."""
    model, paths, title, extra = {
        "monitor": (ContentRecord, ContentRecord.local_path, ContentRecord.desc, [ContentRecord.aweme_id]),
        "collection": (KeywordCollectionContent, KeywordCollectionContent.local_path, KeywordCollectionContent.desc,
                       [KeywordCollectionContent.keyword, KeywordCollectionContent.matched_keywords,
                        KeywordCollectionContent.author_name, KeywordCollectionContent.aweme_id]),
        "feed": (FeedWork, FeedWork.local_path, FeedWork.desc, [FeedWork.author_name, FeedWork.item_id]),
        "share": (ShareDownloadRecord, ShareDownloadRecord.files_json, ShareDownloadRecord.title, [ShareDownloadRecord.author]),
        "local": (ContentTranscript, ContentTranscript.media_paths_json, ContentTranscript.title, [ContentTranscript.local_media_path]),
        "remix": (RemixJob, RemixJob.output_paths_json, RemixProject.title, []),
        "publish": (PublishTask, PublishTask.media_json, PublishTask.title, [PublishTask.desc]),
        "attachment": (AgentRun, AgentRun.attachments_json, literal(""), []),
    }[kind]
    pf = RemixProject.target_platform if kind == "remix" else model.platform
    ts = FeedWork.first_seen_at if kind == "feed" else model.created_at
    key = FeedWork.item_id if kind == "feed" else getattr(model, "aweme_id", literal(""))
    stmt = select(
        literal(kind).label("kind"), cast(model.id, String).label("sid"), pf.label("platform"),
        ts.label("created"), title.label("title"), paths.label("paths"), key.label("item_key"),
        getattr(model, "media_type", literal("")).label("media_type"),
        getattr(model, "local_media_path", literal("")).label("fallback"),
        getattr(model, "like_count", literal(0)).label("likes"),
    ).select_from(model)
    if kind == "remix":
        stmt = stmt.join(RemixProject, RemixProject.id == RemixJob.project_id).where(
            RemixJob.status == "completed", RemixJob.job_kind.in_(("render_video", "render_carousel")))
    if kind == "local":
        stmt = stmt.where(ContentTranscript.source_kind == "local",
                          or_(paths.notin_(("", "[]")), ContentTranscript.local_media_path != ""))
    else:
        stmt = stmt.where(paths.notin_(("", "[]")))
    if kind == "publish":
        stmt = stmt.where(PublishTask.archived.is_(False))
    if kind in {"monitor", "collection", "feed"}:
        stmt = stmt.where(model.download_status == "done")
    if source_id:
        stmt = stmt.where(model.id == source_id)
    if source_ids:
        stmt = stmt.where(model.id.in_(source_ids))
    if platform:
        stmt = stmt.where(pf == platform)
    if q:
        matches = [col.contains(q, autoescape=True) for col in (title, paths, *extra)]
        if kind == "monitor":
            matches.append(ContentRecord.target_id.in_(select(MonitorTarget.id).where(or_(
                MonitorTarget.alias.contains(q, autoescape=True), MonitorTarget.nickname.contains(q, autoescape=True),
            ))))
        stmt = stmt.where(or_(*matches))
    if parent_id:
        if kind == "monitor":
            stmt = stmt.where(ContentRecord.target_id == parent_id)
        elif kind == "collection":
            stmt = stmt.where(KeywordCollectionContent.job_id == parent_id)
        else:
            return None
    if account_id:
        if kind == "monitor":
            stmt = stmt.where(ContentRecord.target_id.in_(select(MonitorTarget.id).where(MonitorTarget.account_id == account_id)))
        elif kind == "collection":
            stmt = stmt.where(KeywordCollectionContent.job_id.in_(select(KeywordCollectionJob.id).where(KeywordCollectionJob.account_id == account_id)))
        elif kind == "feed":
            stmt = stmt.where(FeedWork.id.in_(select(FeedDiscovery.work_id).where(FeedDiscovery.account_id == account_id)))
        elif kind in {"local", "remix"}:
            return None
        else:
            stmt = stmt.where(model.account_id == account_id)
    return stmt


def _files(row):
    if row.kind in {"publish", "attachment"}:
        try:
            entries = json.loads(row.paths)
        except (ValueError, TypeError):
            return []
        if not isinstance(entries, list):
            return []
        return [(e.get("path"), e.get("name")) if isinstance(e, dict) else (e, "") for e in entries]
    record = SimpleNamespace(
        aweme_id=row.item_key, media_type=row.media_type, local_path=row.paths,
        files_json=row.paths, local_media_path=row.fallback, media_paths_json=row.paths,
        output_paths_json=row.paths,
    )
    try:
        # Use the same numeric gallery ordering as the source view (2 before 10).
        paths = (_content_local_media_paths(record) if row.kind in {"monitor", "collection", "feed"}
                 else resolve_record_local_files(row.kind, record))
        return [(path, "") for path in paths]
    except (OSError, RuntimeError, ValueError, TypeError):
        return []


def _file_info(kind, sid, index, path, name=""):
    """A signed selection is bound to its source, file identity, size and mtime."""
    if not path or not isinstance(path, (str, Path)):
        return None
    try:
        file = Path(path).expanduser().resolve(strict=True)
        ext = file.suffix.lower()
        if ext not in IMAGE_EXTS | VIDEO_EXTS or not file.is_file() or ".cover." in file.name.lower():
            return None
        stat = file.stat()
        if stat.st_size <= 0:
            return None
    except (ValueError, RuntimeError, OSError):
        return None
    key = f"{kind}:{sid}:{index}"
    stamp = f"{key}:{file}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ino}".encode()
    ref = f"{key}:{hmac.new(_KEY, stamp, hashlib.sha256).hexdigest()}"
    return {
        "ref": ref, "path": str(file), "name": str(name or file.name),
        "url": f"/api/media-library/file/{ref}", "size": stat.st_size,
        "media_type": "images" if ext in IMAGE_EXTS else "video",
    }


def uploaded_media(path, name):
    return _file_info("upload", Path(path).name, 0, path, name)


def _entries(row):
    seen = set()
    for index, (path, name) in enumerate(_files(row)):
        file = _file_info(row.kind, row.sid, index, path, name)
        if file and file["path"] not in seen:
            seen.add(file["path"])
            yield file


def _path_key(path):
    # Compare stored paths only. Never open or hash historical files during preflight.
    return os.path.normcase(os.path.abspath(path))


def _task_paths(task):
    try:
        values = json.loads(task.media_json)
    except (ValueError, TypeError):
        return set()
    if not isinstance(values, list):
        return set()
    # Some older Bilibili/YouTube records also contain a thumbnail after the video.
    if task.media_type == "video":
        values = values[:1]
    paths = (v.get("path") if isinstance(v, dict) else v for v in values)
    return {_path_key(p) for p in paths if isinstance(p, str) and p and "\x00" not in p}


def _media_uses(session, keys, *, account_ids=None, platform=""):
    """One query for the current page/batch. Keep the last use per account and state."""
    if not keys:
        return {}
    query = select(
        PublishTask.account_id, PublishTask.platform, PublishTask.media_json, PublishTask.media_type,
        PublishTask.status, PublishTask.done_at, PublishTask.created_at, DouyinAccount.alias, DouyinAccount.nickname,
    ).outerjoin(DouyinAccount, DouyinAccount.id == PublishTask.account_id).where(
        PublishTask.archived.is_(False), PublishTask.account_id.is_not(None),
        PublishTask.publish_action == "publish",
        PublishTask.status.in_(("done", "pending", "publishing", "uncertain")),
    )
    if platform:
        query = query.where(PublishTask.platform == platform)
    if account_ids is not None:
        query = query.where(PublishTask.account_id.in_(account_ids))
    matches = {}
    for task in session.execute(query.execution_options(yield_per=256)):
        shared = keys & _task_paths(task)
        if not shared:
            continue
        state = "queued" if task.status in {"pending", "publishing"} else task.status
        when = (task.done_at or task.created_at).isoformat() + "Z"
        for key in shared:
            by_account = matches.setdefault(key, {})
            identity = (task.platform, task.account_id, state)
            if identity not in by_account or by_account[identity]["at"] < when:
                by_account[identity] = {
                    "platform": task.platform, "account_id": task.account_id, "status": state, "at": when,
                    "name": task.alias or task.nickname or f"账号 #{task.account_id}",
                }
    return matches


def warn_reused_media(session, report, tasks):
    """Only warn for the same account's actual outgoing files, never block reuse."""
    outgoing = {(t.platform, t.account_id): _task_paths(t) for t in tasks
                if t and t.status == "pending" and t.publish_action == "publish"}
    keys = {key for paths in outgoing.values() for key in paths}
    uses = _media_uses(session, keys, account_ids={aid for _, aid in outgoing})
    if not uses:
        return
    for row in report["rows"]:
        account = row["platform"], row["account_id"]
        paths = outgoing.get(account, ())
        counts = []
        for state, label in (("done", "已发布"), ("queued", "在队列中"), ("uncertain", "需核对上次发布结果")):
            count = sum((*account, state) in uses.get(key, {}) for key in paths)
            if count:
                counts.append(f"{count} 项{label}")
        if counts:
            row["issues"].append({"area": "素材", "level": "warn",
                                  "message": "同一账号：" + "，".join(counts) + "，请确认是否重复发布。"})
            if row["status"] == "ok":
                row["status"] = "warn"


def list_library(*, platform, account_id, source_kind, source_id, parent_id, media_type, q, offset, limit,
                 source_ids=()):
    if source_kind and source_kind not in SOURCES:
        raise HTTPException(422, "未知素材来源")
    if (source_id or parent_id) and not source_kind:
        raise HTTPException(422, "请指定素材来源")
    statements = []
    for kind in ([source_kind] if source_kind else SOURCES):
        stmt = _records(kind, platform=platform, account_id=account_id, source_id=source_id,
                        source_ids=source_ids, parent_id=parent_id, q=q.strip())
        if stmt is not None:
            statements.append(stmt)
    items = []
    if not statements:
        return {"items": [], "count": 0, "next_offset": None}
    rows = union_all(*statements).subquery()
    query = select(rows).order_by(rows.c.created.desc(), rows.c.kind, rows.c.sid.desc()).offset(offset)
    next_offset = None
    with get_session() as session:
        for index, row in enumerate(session.execute(query), start=offset):
            files = [f for f in _entries(row) if not media_type or f["media_type"] == media_type]
            if not files:
                continue
            if len(items) >= limit:
                next_offset = index
                break
            first = files[0]
            items.append({
                "source_kind": row.kind, "source_id": row.sid if row.kind == "attachment" else int(row.sid),
                "platform": row.platform,
                "title": (row.title or first["name"])[:160], "media_type": first["media_type"],
                "files": files, "local_files": [f["path"] for f in files], "primary_path": first["path"],
                "cover_url": first["url"] if first["media_type"] == "images" else "",
                "like_count": row.likes or 0, "created_at": row.created,
            })
        files = [file for item in items for file in item["files"]]
        uses = _media_uses(session, {_path_key(f["path"]) for f in files},
                           account_ids=[account_id] if account_id else None, platform=platform)
        for file in files:
            history = uses.get(_path_key(file["path"]))
            if history:
                file["uses"] = sorted(history.values(), key=lambda entry: entry["at"], reverse=True)
    return {"items": items, "count": len(items), "next_offset": next_offset}


def resolve_refs(refs, *, platform="", account_id=None):
    """Re-read the authorized records, never a client-supplied filesystem path."""
    resolved, cache = [], {}
    with get_session() as session:
        for ref in refs:
            parts = ref.split(":") if isinstance(ref, str) else []
            if len(parts) != 4 or len(ref) > 220:
                raise HTTPException(422, "素材引用无效")
            kind, sid = parts[:2]
            source = (kind, sid)
            if source not in cache:
                files = []
                if kind == "upload" and re.fullmatch(r"[0-9a-f]{32}\.[a-zA-Z0-9]{2,6}", sid):
                    info = uploaded_media(UPLOAD_DIR / sid, sid)
                    if info:
                        files.append(info)
                elif kind in SOURCES:
                    stmt = _records(kind, platform=platform, account_id=account_id, source_id=sid)
                    if stmt is not None and sid:
                        row = session.execute(stmt).first()
                        if row:
                            files = list(_entries(row))
                cache[source] = {f["ref"]: f for f in files}
            file = cache[source].get(ref)
            if not file:
                raise HTTPException(422, "素材已变化、超出当前范围或预览已过期，请重新选择")
            resolved.append(file)
    return resolved


def verify_selection(paths, refs, cover, cover_ref):
    """Keep source-less legacy presets valid; verify every library selection on enqueue."""
    if refs and len(refs) != len(paths):
        raise HTTPException(422, "素材数量已改变，请重新选择")
    checks = [(path, ref) for path, ref in zip(paths, refs) if ref]
    if cover_ref:
        checks.append((cover, cover_ref))
    if not checks:
        return
    current = resolve_refs([ref for _, ref in checks])
    for (path, _), file in zip(checks, current):
        if Path(path).expanduser().resolve() != Path(file["path"]):
            raise HTTPException(422, "所选素材与原文件不一致，请重新选择")
