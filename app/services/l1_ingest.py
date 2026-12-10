"""Shared L1 normalization, DLP, two-level dedup and JSONL feed ingestion."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlmodel import select

from app.models import SignalItem, SignalPool
from app.services.vault_fs import utc_iso

FORMATS = {"short_text", "long_text", "image_set", "short_video", "long_video"}
DLP_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{3,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{4,}"),
    re.compile(r"ghp_[A-Za-z0-9]{4,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?:^|[\\/\s\"'])\.env(?:\b|$)"),
    re.compile(r"/Users/[^\s\"']*"),
    re.compile(r"(?<![\d.])(?:192\.168\.\d{1,3}|10\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3})\.\d{1,3}(?![\d.])"),
)


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip().lower()


def content_fingerprint(title: str, summary: str) -> str:
    return hashlib.sha256(normalize_text(title + "\n" + summary[:300]).encode("utf-8")).hexdigest()


def dedup_key(source_kind: str, canonical_or_id: str) -> str:
    return hashlib.sha256(f"{source_kind.lower()}|{canonical_or_id}".encode("utf-8")).hexdigest()


def dlp_hit(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in DLP_PATTERNS)


def ensure_pool(session, pool_key: str, *, region: str = "cn", source_kind: str = "baixiaosheng") -> SignalPool:
    pool = session.exec(select(SignalPool).where(SignalPool.pool_key == pool_key)).first()
    if pool is not None:
        return pool
    source_kind = source_kind if source_kind in {"baixiaosheng", "xbangdan", "x_radar", "hub_monitor", "hub_collection", "hub_share", "manual"} else "manual"
    names = {
        "baixiaosheng:ai-cn": "百晓生 · 中文 AI 热点",
        "baixiaosheng:global-en": "百晓生 · 全球英文热点",
    }
    pool = SignalPool(pool_key=pool_key, name=names.get(pool_key, pool_key), source_kind=source_kind, default_region=region)
    session.add(pool)
    session.flush()
    return pool


def _metrics(raw: dict) -> dict:
    metrics = dict(raw.get("metrics") or {})
    for key in ("published_at", "age_hours", "freshness_tier", "hot_until"):
        if raw.get(key) is not None:
            metrics[key] = raw[key]
    return metrics


def ingest_one(session, pool: SignalPool, raw: dict, *, ingested_by: str = "baixiaosheng") -> dict:
    canonical = str(raw.get("canonical_url") or raw.get("external_id") or "").strip()
    if not canonical or not str(raw.get("title") or "").strip():
        return {"action": "invalid", "reason": "title and canonical_url/external_id required"}
    text = "\n".join(str(raw.get(key) or "") for key in ("title", "summary", "raw_excerpt", "canonical_url"))
    if dlp_hit(text):
        return {"action": "rejected_dlp"}
    key = dedup_key(pool.source_kind, canonical)
    observed = str(raw.get("observed_at") or raw.get("published_at") or utc_iso())
    heat = float(raw.get("heat_score") or 0.0)
    metrics = _metrics(raw)
    existing = session.exec(select(SignalItem).where(SignalItem.dedup_key == key)).first()
    if existing is not None:
        existing.metrics_json = json.dumps(metrics, ensure_ascii=False)
        existing.heat_score = heat
        existing.updated_at = utc_iso()
        session.add(existing)
        return {"action": "updated", "signal_id": existing.id, "dedup_key": key}
    fingerprint = content_fingerprint(str(raw["title"]), str(raw.get("summary") or ""))
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    duplicate = session.exec(
        select(SignalItem).where(SignalItem.content_fingerprint == fingerprint, SignalItem.created_at >= since).limit(50)
    ).all()
    if duplicate:
        return {"action": "skipped_duplicate", "signal_id": duplicate[0].id, "dedup_key": key}
    region = str(raw.get("region") or pool.default_region or "cn").lower()
    if region not in {"cn", "en", "both"}:
        return {"action": "invalid", "reason": "invalid region"}
    formats = [item for item in (raw.get("suggested_formats") or ["short_text"]) if item in FORMATS] or ["short_text"]
    item = SignalItem(
        pool_id=pool.id, dedup_key=key, content_fingerprint=fingerprint, region=region,
        source_platform=str(raw.get("source_platform") or ""),
        source_ref_table=str(raw.get("source_ref_table") or ""), source_ref_id=raw.get("source_ref_id"),
        external_id=str(raw.get("external_id") or canonical), canonical_url=canonical,
        author_name=str(raw.get("author_name") or ""), author_handle=str(raw.get("author_handle") or ""),
        title=str(raw["title"]).strip(), summary=str(raw.get("summary") or ""), raw_excerpt=str(raw.get("raw_excerpt") or "")[:4000],
        angles_json=json.dumps(raw.get("angles") or [], ensure_ascii=False), tags_json=json.dumps(raw.get("tags") or [], ensure_ascii=False),
        metrics_json=json.dumps(metrics, ensure_ascii=False), heat_score=heat,
        suggested_pillar=str(raw.get("suggested_pillar") or "audit"), suggested_formats_json=json.dumps(formats),
        status="new", observed_at=observed, ingested_by=ingested_by,
    )
    session.add(item)
    session.flush()
    return {"action": "created", "signal_id": item.id, "dedup_key": key}


def ingest_batch(session, pool_key: str, items: list[dict], *, ingested_by: str = "baixiaosheng", source_kind: str = "baixiaosheng") -> dict:
    result = {"ok": True, "pool_id": None, "created": 0, "updated": 0, "skipped_duplicate": 0, "rejected_dlp": 0, "items": []}
    pool = ensure_pool(session, pool_key, source_kind=source_kind)
    result["pool_id"] = pool.id
    for index, raw in enumerate(items):
        outcome = ingest_one(session, pool, raw, ingested_by=ingested_by)
        action = outcome["action"]
        if action in {"created", "updated", "skipped_duplicate", "rejected_dlp"}:
            result[action] += 1
        result["items"].append({"index": index, **outcome})
    pool.last_ingested_at = utc_iso()
    session.add(pool)
    session.commit()
    return result


def sync_feed(session, feed_path: str, *, pool_key: str = "") -> dict:
    groups: dict[str, list[dict]] = {}
    with Path(feed_path).open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            raw = json.loads(line)
            key = str(raw.get("pool_key") or "baixiaosheng:ai-cn")
            if pool_key and key != pool_key:
                continue
            groups.setdefault(key, []).append(raw)
    result = {"ok": True, "feed_path": feed_path, "pools": [], "created": 0, "updated": 0, "skipped_duplicate": 0, "rejected_dlp": 0}
    for key, items in groups.items():
        outcome = ingest_batch(session, key, items)
        result["pools"].append(outcome)
        for counter in ("created", "updated", "skipped_duplicate", "rejected_dlp"):
            result[counter] += outcome[counter]
    return result


def signal_dict(item: SignalItem, pool_key: str = "") -> dict:
    return {
        "id": item.id, "pool_key": pool_key, "region": item.region, "title": item.title,
        "summary": item.summary, "heat_score": item.heat_score,
        "suggested_pillar": item.suggested_pillar, "suggested_formats": json.loads(item.suggested_formats_json or "[]"),
        "status": item.status, "promoted_asset_id": item.promoted_asset_id,
        "source_platform": item.source_platform, "canonical_url": item.canonical_url,
        "author_name": item.author_name, "author_handle": item.author_handle,
        "angles": json.loads(item.angles_json or "[]"), "tags": json.loads(item.tags_json or "[]"),
        "metrics": json.loads(item.metrics_json or "{}"), "observed_at": item.observed_at,
        "created_at": item.created_at, "updated_at": item.updated_at,
    }
