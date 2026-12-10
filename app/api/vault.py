"""L2 content asset, media, variant and vault verification API."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlmodel import select

from app.config import _default_vault_root
from app.db import get_session
from app.models import ContentAsset, ContentMediaFile, ContentVariant, DispatchJob
from app.services.region_guard import assert_language, assert_platform_region
from app.services.vault_fs import VaultFS

router = APIRouter()
DEFAULT_VAULT_ROOT = _default_vault_root()


def _vault() -> VaultFS:
    return VaultFS(os.environ.get("WANGPO_VAULT_ROOT", DEFAULT_VAULT_ROOT))


def _hash(title: str, markdown: str) -> str:
    normalize = lambda value: re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip().lower()
    return hashlib.sha256((normalize(title) + "\n" + normalize(markdown)).encode("utf-8")).hexdigest()


def _dlp(text: str) -> list[dict]:
    rules = {
        "api_key": r"sk-[A-Za-z0-9_\-]{3,}",
        "bearer": r"Bearer\s+[A-Za-z0-9._\-]{4,}",
        "private_key": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        "dotenv": r"(?i)(?:^|[\\/\s\"'])\.env(?:\b|$)",
    }
    return [{"rule": name, "severity": "error"} for name, pattern in rules.items() if re.search(pattern, text or "")]


def _asset_dict(asset: ContentAsset, session, *, detailed: bool = False) -> dict:
    media_count = len(session.exec(select(ContentMediaFile).where(ContentMediaFile.asset_id == asset.id)).all())
    variants = session.exec(select(ContentVariant).where(ContentVariant.asset_id == asset.id)).all()
    jobs = session.exec(select(DispatchJob).where(DispatchJob.asset_id == asset.id)).all()
    result = {
        "id": asset.id,
        "asset_uid": asset.asset_uid,
        "region": asset.region,
        "content_format": asset.content_format,
        "pillar": asset.pillar,
        "title": asset.title,
        "slug": asset.slug,
        "summary": asset.summary,
        "vault_rel_dir": asset.vault_rel_dir,
        "status": asset.status,
        "media_count": media_count,
        "variant_summary": {item.platform: item.status for item in variants},
        "dispatch_summary": {state: sum(1 for item in jobs if item.state == state) for state in sorted({item.state for item in jobs})},
    }
    if detailed:
        result.update({
            "master_md_rel_path": asset.master_md_rel_path,
            "raw_markdown": asset.raw_markdown,
            "content_hash": asset.content_hash,
            "tags": json.loads(asset.tags_json or "[]"),
            "legacy_source_key": asset.legacy_source_key,
            "legacy_campaign_id": asset.legacy_campaign_id,
            "created_at": asset.created_at,
            "updated_at": asset.updated_at,
        })
    return result


def _variant_dict(variant: ContentVariant) -> dict:
    return {
        "id": variant.id,
        "asset_id": variant.asset_id,
        "region": variant.region,
        "platform": variant.platform,
        "target_format": variant.target_format,
        "title": variant.title,
        "body": variant.body,
        "topics": variant.topics,
        "first_comment_text": variant.first_comment_text,
        "cover_media_id": variant.cover_media_id,
        "media_file_ids": json.loads(variant.media_file_ids_json or "[]"),
        "platform_options": json.loads(variant.platform_options_json or "{}"),
        "gate_passed": variant.gate_passed,
        "dlp_passed": variant.dlp_passed,
        "status": variant.status,
        "legacy_variant_id": variant.legacy_variant_id,
    }


def _media_dict(media: ContentMediaFile) -> dict:
    return {
        "id": media.id, "asset_id": media.asset_id, "role": media.role,
        "sort_order": media.sort_order, "rel_path": media.rel_path,
        "sha256": media.sha256, "mime_type": media.mime_type,
        "file_size_bytes": media.file_size_bytes, "width": media.width,
        "height": media.height, "duration_sec": media.duration_sec,
        "aspect_ratio": media.aspect_ratio,
    }


def _get_asset(asset_id: int, session) -> ContentAsset:
    asset = session.get(ContentAsset, int(asset_id))
    if asset is None:
        raise HTTPException(404, "content asset not found")
    return asset


class AssetIn(BaseModel):
    region: str
    content_format: str
    pillar: str
    title: str
    slug: str
    raw_markdown: str = ""
    tags: list[str] = Field(default_factory=list)
    source_signal_id: Optional[int] = None
    remix_project_id: Optional[int] = None


class AssetUpdate(BaseModel):
    title: Optional[str] = None
    pillar: Optional[str] = None
    raw_markdown: Optional[str] = None
    tags: Optional[list[str]] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class VariantIn(BaseModel):
    platform: str
    target_format: str
    title: str = ""
    body: str = ""
    topics: str = ""
    first_comment_text: str = ""
    media_file_ids: list[int] = Field(default_factory=list)
    cover_media_id: Optional[int] = None
    platform_options: dict = Field(default_factory=dict)
    allow_bilingual_quote: bool = False


class VerifyIn(BaseModel):
    reindex_missing: bool = False


@router.get("/api/l2/assets")
def list_assets(region: str = "", content_format: str = "", pillar: str = "", status: str = "", q: str = "", page: int = 1, page_size: int = 20):
    with get_session() as session:
        query = select(ContentAsset)
        if region:
            query = query.where(ContentAsset.region == region)
        if content_format:
            query = query.where(ContentAsset.content_format == content_format)
        if pillar:
            query = query.where(ContentAsset.pillar == pillar)
        if status:
            query = query.where(ContentAsset.status == status)
        if q:
            query = query.where(ContentAsset.title.contains(q))
        rows = session.exec(query.order_by(ContentAsset.id.desc())).all()
        page = max(1, page)
        page_size = max(1, min(100, page_size))
        start = (page - 1) * page_size
        return {"items": [_asset_dict(item, session) for item in rows[start:start + page_size]], "total": len(rows), "page": page, "page_size": page_size}


@router.post("/api/l2/assets", status_code=201)
def create_asset(body: AssetIn):
    findings = _dlp(body.raw_markdown)
    if findings:
        raise HTTPException(422, {"code": "DLP_BLOCKED", "findings": findings})
    rel_dir, manifest = _vault().create_asset(
        region=body.region, content_format=body.content_format, pillar=body.pillar,
        title=body.title, slug=body.slug, raw_markdown=body.raw_markdown, tags=body.tags,
        source={"signal_id": body.source_signal_id, "remix_project_id": body.remix_project_id, "origin_type": "api"},
    )
    with get_session() as session:
        asset = ContentAsset(
            region=body.region, content_format=body.content_format, pillar=body.pillar,
            title=body.title, slug=body.slug, vault_rel_dir=rel_dir,
            raw_markdown=body.raw_markdown, content_hash=_hash(body.title, body.raw_markdown),
            tags_json=json.dumps(body.tags, ensure_ascii=False), source_signal_id=body.source_signal_id,
            remix_project_id=body.remix_project_id, asset_uid=manifest["asset_uid"],
        )
        session.add(asset)
        session.commit()
        session.refresh(asset)
        return {"ok": True, "asset": _asset_dict(asset, session, detailed=True), "manifest_path": str(_vault().safe_path(f"{rel_dir}/manifest.json"))}


@router.get("/api/l2/assets/{asset_id}")
def get_asset(asset_id: int):
    with get_session() as session:
        asset = _get_asset(asset_id, session)
        media = session.exec(select(ContentMediaFile).where(ContentMediaFile.asset_id == asset.id).order_by(ContentMediaFile.sort_order, ContentMediaFile.id)).all()
        variants = session.exec(select(ContentVariant).where(ContentVariant.asset_id == asset.id)).all()
        jobs = session.exec(select(DispatchJob).where(DispatchJob.asset_id == asset.id)).all()
        manifest = _vault().read_manifest(asset.vault_rel_dir)
        return {
            "asset": _asset_dict(asset, session, detailed=True), "manifest": manifest,
            "media_files": [_media_dict(item) for item in media],
            "variants": [_variant_dict(item) for item in variants],
            "dispatches": [{key: getattr(item, key) for key in ("id", "account_id", "region", "platform", "state", "scheduled_at", "remote_url")} for item in jobs],
        }


@router.put("/api/l2/assets/{asset_id}")
def update_asset(asset_id: int, body: AssetUpdate):
    with get_session() as session:
        asset = _get_asset(asset_id, session)
        values = body.model_dump(exclude_unset=True)
        if "raw_markdown" in values:
            findings = _dlp(values["raw_markdown"])
            if findings:
                raise HTTPException(422, {"code": "DLP_BLOCKED", "findings": findings})
            asset.raw_markdown = values["raw_markdown"]
            asset.content_hash = _hash(asset.title, asset.raw_markdown)
            _vault().safe_path(f"{asset.vault_rel_dir}/{asset.master_md_rel_path}").write_text(asset.raw_markdown, encoding="utf-8")
        for key in ("title", "pillar", "status", "notes"):
            if key in values:
                setattr(asset, key, values[key])
        if "tags" in values:
            asset.tags_json = json.dumps(values["tags"], ensure_ascii=False)
        manifest = _vault().read_manifest(asset.vault_rel_dir)
        manifest.update({"title": asset.title, "pillar": asset.pillar, "status": asset.status, "tags": json.loads(asset.tags_json), "updated_at": asset.updated_at})
        _vault().write_manifest(asset.vault_rel_dir, manifest)
        session.add(asset)
        session.commit()
        return {"ok": True, "asset": _asset_dict(asset, session, detailed=True), "dlp_findings": []}


@router.post("/api/l2/assets/{asset_id}/media", status_code=201)
async def add_media(asset_id: int, file: UploadFile = File(...), role: str = Form("attachment"), sort_order: int = Form(0)):
    import tempfile
    with get_session() as session:
        asset = _get_asset(asset_id, session)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".m4v", ".srt", ".md"}:
            raise HTTPException(422, "unsupported media type")
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp:
            temp.write(await file.read())
            temp_path = Path(temp.name)
        try:
            filename = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(file.filename or "media").name)
            entry = _vault().add_media(asset.vault_rel_dir, temp_path, role=role, sort_order=sort_order, filename=filename)
        finally:
            temp_path.unlink(missing_ok=True)
        media = ContentMediaFile(
            asset_id=asset.id, role=role, sort_order=sort_order,
            rel_path=f"{asset.vault_rel_dir}/{entry['rel_path']}", sha256=entry["sha256"],
            mime_type=entry["mime_type"], file_size_bytes=entry["bytes"],
        )
        session.add(media)
        manifest = _vault().read_manifest(asset.vault_rel_dir)
        manifest.setdefault("media", []).append(entry)
        _vault().write_manifest(asset.vault_rel_dir, manifest)
        session.commit()
        session.refresh(media)
        return {"ok": True, "media_file": _media_dict(media)}


@router.get("/api/l2/assets/{asset_id}/media/{media_id}")
def get_media(asset_id: int, media_id: int):
    with get_session() as session:
        _get_asset(asset_id, session)
        media = session.get(ContentMediaFile, int(media_id))
        if media is None or media.asset_id != asset_id:
            raise HTTPException(404, "media not found")
        return FileResponse(_vault().safe_path(media.rel_path), media_type=media.mime_type or None)


def _validate_media(session, asset: ContentAsset, media_ids: list[int], cover_id: int | None) -> None:
    rows = session.exec(select(ContentMediaFile).where(ContentMediaFile.asset_id == asset.id)).all()
    valid = {item.id for item in rows}
    if any(item not in valid for item in media_ids) or (cover_id is not None and cover_id not in valid):
        raise HTTPException(422, "media references must belong to the same asset")


@router.post("/api/l2/assets/{asset_id}/variants", status_code=201)
def create_variant(asset_id: int, body: VariantIn):
    with get_session() as session:
        asset = _get_asset(asset_id, session)
        _validate_media(session, asset, body.media_file_ids, body.cover_media_id)
        assert_platform_region(body.platform, asset.region)
        metrics = assert_language(asset.region, "\n".join((body.title, body.body, body.first_comment_text)), allow_bilingual_quote=body.allow_bilingual_quote)
        findings = _dlp("\n".join((body.title, body.body, body.first_comment_text)))
        if findings:
            raise HTTPException(422, {"code": "DLP_BLOCKED", "findings": findings})
        variant = ContentVariant(
            asset_id=asset.id, region=asset.region, platform=body.platform,
            target_format=body.target_format, title=body.title, body=body.body,
            topics=body.topics, first_comment_text=body.first_comment_text,
            cover_media_id=body.cover_media_id, media_file_ids_json=json.dumps(body.media_file_ids),
            platform_options_json=json.dumps(body.platform_options, ensure_ascii=False),
            gate_passed=True, dlp_passed=True, status="ready",
        )
        session.add(variant)
        session.flush()
        spec = {"variant": _variant_dict(variant), "language": metrics}
        spec_rel = f"variants/{body.platform}_{body.target_format}_{variant.id}.json"
        _vault().safe_path(f"{asset.vault_rel_dir}/{spec_rel}").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = _vault().read_manifest(asset.vault_rel_dir)
        manifest.setdefault("variants", []).append({
            "variant_key": f"{body.platform}_{body.target_format}_{variant.id}",
            "platform": body.platform, "region": asset.region,
            "target_format": body.target_format, "spec_file": spec_rel,
        })
        _vault().write_manifest(asset.vault_rel_dir, manifest)
        session.commit()
        return {"ok": True, "variant": _variant_dict(variant), "gate_report": {"ok": True, "language": metrics}, "dlp_findings": []}


@router.put("/api/l2/variants/{variant_id}")
def update_variant(variant_id: int, body: VariantIn):
    with get_session() as session:
        variant = session.get(ContentVariant, int(variant_id))
        if variant is None:
            raise HTTPException(404, "variant not found")
        asset = _get_asset(variant.asset_id, session)
        _validate_media(session, asset, body.media_file_ids, body.cover_media_id)
        assert_platform_region(body.platform, asset.region)
        metrics = assert_language(asset.region, "\n".join((body.title, body.body, body.first_comment_text)), allow_bilingual_quote=body.allow_bilingual_quote)
        for key in ("platform", "target_format", "title", "body", "topics", "first_comment_text", "cover_media_id"):
            setattr(variant, key, getattr(body, key))
        variant.media_file_ids_json = json.dumps(body.media_file_ids)
        variant.platform_options_json = json.dumps(body.platform_options, ensure_ascii=False)
        session.add(variant)
        session.commit()
        return {"ok": True, "variant": _variant_dict(variant), "gate_report": {"ok": True, "language": metrics}}


@router.post("/api/l2/vault/verify")
def verify_vault(body: VerifyIn | None = None):
    reindex = bool(body and body.reindex_missing)
    result = _vault().verify(reindex_missing=reindex)
    if reindex:
        with get_session() as session:
            indexed = 0
            for entry in result.get("assets", []):
                rel_dir = entry["vault_rel_dir"]
                if session.exec(select(ContentAsset).where(ContentAsset.vault_rel_dir == rel_dir)).first():
                    continue
                manifest = entry["manifest"]
                master = _vault().safe_path(f"{rel_dir}/{manifest.get('master_markdown', 'master.md')}").read_text(encoding="utf-8")
                asset = ContentAsset(
                    asset_uid=manifest["asset_uid"], region=manifest["region"], content_format=manifest["content_format"],
                    pillar=manifest["pillar"], title=manifest["title"], slug=manifest["slug"],
                    status=manifest.get("status", "drafting"), tags_json=json.dumps(manifest.get("tags", []), ensure_ascii=False),
                    vault_rel_dir=rel_dir, raw_markdown=master, content_hash=_hash(manifest["title"], master),
                )
                session.add(asset)
                session.flush()
                for media in manifest.get("media", []):
                    rel_media = media["rel_path"]
                    full_rel = f"{rel_dir}/{rel_media}"
                    session.add(ContentMediaFile(
                        asset_id=asset.id, role=media.get("role", "attachment"), sort_order=int(media.get("sort_order", 0)),
                        rel_path=full_rel, sha256=media["sha256"], mime_type=media.get("mime_type", ""),
                        file_size_bytes=int(media.get("bytes", 0)), width=int(media.get("width", 0)), height=int(media.get("height", 0)),
                    ))
                indexed += 1
            session.commit()
            result["indexed_assets"] = indexed
    return result
