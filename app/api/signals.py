"""L1 signal ingestion, Hub promotion and one-click L2 asset creation."""
from __future__ import annotations

import json
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import select

from app.api.vault import DEFAULT_VAULT_ROOT, _hash
from app.db import get_session
from app.models import ContentAsset, ContentRecord, ContentTranscript, ContentVariant, KeywordCollectionContent, ShareDownloadRecord, SignalItem, SignalPool
from app.services.l1_ingest import ingest_batch, signal_dict, sync_feed
from app.services.region_guard import assert_platform_region
from app.services.vault_fs import FORMATS, VaultFS, utc_iso

router = APIRouter()
DEFAULT_FEED = "/Users/zone/.local/share/personal-digest/wangpo-l1-feed.jsonl"


class IngestIn(BaseModel):
    pool_key: str
    ingested_by: str = "bot:baixiaosheng"
    items: list[dict] = Field(default_factory=list)


class FromHubIn(BaseModel):
    source_table: str
    source_ids: list[int] = Field(default_factory=list)
    region: str = "cn"
    pool_key: str = "hub:competitor"


class SignalPatchIn(BaseModel):
    status: str | None = None
    region: str | None = None
    suggested_pillar: str | None = None
    tags: list[str] | None = None


class PromoteIn(BaseModel):
    region: str
    content_format: str
    pillar: str
    title: str
    slug: str
    target_platforms: list[str] = Field(default_factory=list)
    cross_region_adapt: bool = False


class SyncFeedIn(BaseModel):
    feed_path: str = DEFAULT_FEED
    pool_key: str = ""


@router.get("/api/l1/signals")
def list_signals(region: str = "all", pool_key: str = "", status: str = "", q: str = "", page: int = 1, page_size: int = 20):
    with get_session() as session:
        query = select(SignalItem)
        if region != "all":
            query = query.where(SignalItem.region == region)
        if pool_key:
            query = query.join(SignalPool).where(SignalPool.pool_key == pool_key)
        if status:
            query = query.where(SignalItem.status == status)
        if q:
            query = query.where(SignalItem.title.contains(q))
        rows = session.exec(query.order_by(SignalItem.heat_score.desc(), SignalItem.id.desc())).all()
        page = max(1, page)
        page_size = max(1, min(100, page_size))
        start = (page - 1) * page_size
        pool_names = {pool.id: pool.pool_key for pool in session.exec(select(SignalPool)).all()}
        return {
            "items": [signal_dict(item, pool_names.get(item.pool_id, "")) for item in rows[start:start + page_size]],
            "total": len(rows), "pages": (len(rows) + page_size - 1) // page_size,
        }


@router.post("/api/l1/signals/ingest")
def ingest_signals(body: IngestIn):
    with get_session() as session:
        return ingest_batch(session, body.pool_key, body.items, ingested_by=body.ingested_by)


@router.post("/api/l1/signals/from-hub")
def ingest_from_hub(body: FromHubIn):
    models = {
        "contentrecord": ContentRecord,
        "keywordcollectioncontent": KeywordCollectionContent,
        "sharedownloadrecord": ShareDownloadRecord,
    }
    if body.source_table not in models:
        raise HTTPException(422, "unsupported source_table")
    model = models[body.source_table]
    with get_session() as session:
        rows = [session.get(model, int(item)) for item in body.source_ids]
        items = []
        for row in rows:
            if row is None:
                continue
            if body.source_table == "sharedownloadrecord":
                external = row.item_id or str(row.id)
                title = row.title or external
                summary = row.title
                canonical = row.source_url or external
                source_platform = row.platform
                author = row.author
            else:
                external = row.aweme_id or str(row.id)
                title = row.desc or external
                summary = row.desc
                canonical = f"hub:{body.source_table}:{row.id}"
                source_platform = row.platform
                author = ""
            items.append({
                "source_platform": source_platform, "external_id": external,
                "canonical_url": canonical, "region": body.region,
                "title": title, "summary": summary, "author_name": author,
                "source_ref_table": body.source_table, "source_ref_id": row.id,
                "suggested_formats": ["short_text", "long_text"],
            })
        result = ingest_batch(session, body.pool_key, items, ingested_by="hub-user", source_kind="hub_collection")
        return {"ok": True, "created": result["created"], "updated": result["updated"], "skipped_duplicate": result["skipped_duplicate"], "rejected_dlp": result["rejected_dlp"], "signal_ids": [item["signal_id"] for item in result["items"] if item.get("signal_id")]}


@router.patch("/api/l1/signals/{signal_id}")
def patch_signal(signal_id: int, body: SignalPatchIn):
    with get_session() as session:
        item = session.get(SignalItem, int(signal_id))
        if item is None:
            raise HTTPException(404, "signal not found")
        values = body.model_dump(exclude_unset=True)
        if "status" in values:
            if values["status"] not in {"new", "triaged", "promoted", "dismissed", "archived"}:
                raise HTTPException(422, "invalid status")
            item.status = values["status"]
        if "region" in values:
            if values["region"] not in {"cn", "en", "both"}:
                raise HTTPException(422, "invalid region")
            item.region = values["region"]
        if "suggested_pillar" in values:
            if values["suggested_pillar"] not in {"audit", "build_in_public", "product"}:
                raise HTTPException(422, "invalid pillar")
            item.suggested_pillar = values["suggested_pillar"]
        if "tags" in values:
            item.tags_json = json.dumps(values["tags"], ensure_ascii=False)
        item.updated_at = utc_iso()
        session.add(item)
        session.commit()
        return {"ok": True, "signal": signal_dict(item)}


def _target_format(platform: str, content_format: str) -> str:
    if platform == "twitter":
        return "x_article" if content_format == "long_text" else "x_post"
    if platform == "wechat_mp":
        return "wechat_mp_article" if content_format == "long_text" else "wechat_mp_images"
    if platform == "xhs":
        return "xhs_video" if content_format in {"short_video", "long_video"} else "xhs_cards"
    if platform == "douyin":
        return "douyin_video" if content_format in {"short_video", "long_video"} else "douyin_images"
    if platform == "shipinhao":
        return "shipinhao_video"
    if platform == "tiktok":
        return "tiktok_video"
    if platform == "youtube":
        return "youtube_shorts" if content_format == "short_video" else "youtube_video"
    if platform == "facebook":
        if content_format in {"short_video", "long_video"}:
            return "fb_video"
        return "fb_images" if content_format == "image_set" else "fb_post"
    raise HTTPException(422, f"unsupported platform {platform}")


@router.post("/api/l1/signals/{signal_id}/promote", status_code=201)
def promote_signal(signal_id: int, body: PromoteIn):
    if body.region not in {"cn", "en"} or body.content_format not in FORMATS:
        raise HTTPException(422, "invalid region or content format")
    with get_session() as session:
        item = session.get(SignalItem, int(signal_id))
        if item is None:
            raise HTTPException(404, "signal not found")
        if item.promoted_asset_id:
            asset = session.get(ContentAsset, item.promoted_asset_id)
            variants = session.exec(select(ContentVariant).where(ContentVariant.asset_id == item.promoted_asset_id)).all()
            return {"ok": True, "asset_id": item.promoted_asset_id, "asset_uid": asset.asset_uid if asset else "", "vault_rel_dir": asset.vault_rel_dir if asset else "", "variant_ids": [row.id for row in variants]}
        if item.region in {"cn", "en"} and item.region != body.region and not body.cross_region_adapt:
            raise HTTPException(422, "cross_region_adapt=true is required for region adaptation")
        raw = f"# {body.title}\n\n{item.summary}\n\n## 切入角度\n" + "\n".join(f"- {angle}" for angle in json.loads(item.angles_json or "[]"))
        rel_dir, manifest = VaultFS(os.environ.get("WANGPO_VAULT_ROOT", DEFAULT_VAULT_ROOT)).create_asset(
            region=body.region, content_format=body.content_format, pillar=body.pillar,
            title=body.title, slug=body.slug, raw_markdown=raw,
            tags=json.loads(item.tags_json or "[]"), status="drafting",
            source={"origin_type": "signal", "signal_id": item.id},
        )
        asset = ContentAsset(
            asset_uid=manifest["asset_uid"], region=body.region, content_format=body.content_format,
            pillar=body.pillar, title=body.title, slug=body.slug, summary=item.summary,
            vault_rel_dir=rel_dir, raw_markdown=raw, content_hash=_hash(body.title, raw),
            tags_json=item.tags_json, source_signal_id=item.id, status="drafting",
        )
        session.add(asset)
        session.flush()
        variant_ids = []
        manifest_variants = []
        for platform in body.target_platforms:
            assert_platform_region(platform, body.region)
            target_format = _target_format(platform, body.content_format)
            variant = ContentVariant(
                asset_id=asset.id, region=body.region, platform=platform,
                target_format=target_format, title=body.title[:20] if platform == "wechat_mp" else body.title,
                body=raw, status="draft",
            )
            session.add(variant)
            session.flush()
            variant_ids.append(variant.id)
            spec_rel = f"variants/{platform}_{target_format}_{variant.id}.json"
            VaultFS(os.environ.get("WANGPO_VAULT_ROOT", DEFAULT_VAULT_ROOT)).safe_path(f"{rel_dir}/{spec_rel}").write_text(json.dumps({"title": variant.title, "body": raw}, ensure_ascii=False, indent=2), encoding="utf-8")
            manifest_variants.append({"variant_key": f"{platform}_{target_format}_{variant.id}", "platform": platform, "region": body.region, "target_format": target_format, "spec_file": spec_rel})
        manifest["variants"] = manifest_variants
        VaultFS(os.environ.get("WANGPO_VAULT_ROOT", DEFAULT_VAULT_ROOT)).write_manifest(rel_dir, manifest)
        item.status = "promoted"
        item.promoted_asset_id = asset.id
        item.updated_at = utc_iso()
        session.add(item)
        session.commit()
        return {"ok": True, "asset_id": asset.id, "asset_uid": asset.asset_uid, "vault_rel_dir": rel_dir, "variant_ids": variant_ids}


@router.post("/api/l1/signals/sync-feed")
def sync_l1_feed(body: SyncFeedIn | None = None):
    payload = body or SyncFeedIn()
    if not payload.feed_path.endswith(".jsonl"):
        raise HTTPException(422, "feed must be a .jsonl file")
    try:
        with get_session() as session:
            return sync_feed(session, payload.feed_path, pool_key=payload.pool_key)
    except OSError as exc:
        raise HTTPException(404, "feed file not found") from exc
