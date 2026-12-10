#!/usr/bin/env python3
"""Idempotent Copy-and-Verify migration from wangpo.db into the unified hub DB."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import init_db
from app.services.vault_fs import VaultFS, sha256_file, utc_iso

X_ACTIVE = "state != 'CANCELLED'"
PLATFORM_FORMAT = {
    "douyin": "douyin_video", "shipinhao": "shipinhao_video", "xhs": "xhs_cards",
}
IMAGE_FORMAT = {"xhs": "xhs_cards", "wechat_mp": "wechat_mp_images"}
VIDEO_FORMAT = {"xhs": "xhs_video", "douyin": "douyin_video", "shipinhao": "shipinhao_video"}
JOB_STATE = {
    "done": "SUCCEEDED", "pending": "SCHEDULED", "uncertain": "UNCERTAIN",
    "failed": "FAILED", "canceled": "CANCELLED", "cancelled": "CANCELLED",
    "draft": "DRAFT", "publishing": "SUBMITTING",
}

TABLE_DEFAULTS = {
    "content_asset": {
        "summary": "", "master_md_rel_path": "master.md", "raw_markdown": "", "tags_json": "[]",
        "source_signal_id": None, "remix_project_id": None, "legacy_campaign_id": None,
        "status": "drafting", "dlp_status": "unchecked", "quality_score": 0.0, "notes": "",
    },
    "content_media_file": {
        "sort_order": 0, "mime_type": "", "file_size_bytes": 0, "width": 0, "height": 0,
        "duration_sec": 0.0, "aspect_ratio": "", "source_origin_path": "",
    },
    "content_variant": {
        "title": "", "body": "", "topics": "", "first_comment_text": "", "cover_media_id": None,
        "media_file_ids_json": "[]", "platform_options_json": "{}", "quality_report_json": "{}",
        "gate_passed": False, "dlp_passed": False, "status": "draft", "legacy_variant_id": None,
    },
    "dispatch_job": {
        "x_oauth_slot": "", "publish_task_id": None, "publish_action": "publish", "state": "SCHEDULED",
        "lease_owner": None, "lease_expires_at": None, "retry_count": 0, "next_retry_at": None,
        "remote_post_id": None, "remote_url": "", "followup_reply_id": None,
        "followup_comment_task_id": None, "budget_ledger_id": None, "last_error": None,
        "legacy_target_id": None, "published_at": None,
    },
    "wp_api_spend_ledger": {
        "cost_usd": 0.0, "status": "succeeded", "account_id": None, "dispatch_job_id": None,
    },
    "work_metrics_snapshot": {
        "asset_id": None, "variant_id": None, "dispatch_job_id": None, "content_format": "",
        "pillar": "uncategorized", "reach_metric_kind": "impressions", "impressions": 0,
        "likes": 0, "comments": 0, "shares": 0, "saves": 0, "clicks": 0, "follower_count": 0,
    },
}


def _json(value, default):
    try:
        return json.loads(value or json.dumps(default, ensure_ascii=False))
    except (TypeError, json.JSONDecodeError):
        return default


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text or ""))).strip().lower()


def _hash(title: str, markdown: str) -> str:
    return hashlib.sha256((_norm(title) + "\n" + _norm(markdown)).encode("utf-8")).hexdigest()


def _slug(value: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:48].strip("-")
    return slug or fallback


def _iso(value) -> str:
    if not value:
        return utc_iso()
    text = str(value).strip().replace(" ", "T")
    if text.endswith("Z"):
        return text
    return text.split(".")[0] + "Z"


def _remote_id(url: str) -> str:
    for pattern in (r"/status/(\d+)", r"/video/(\d+)", r"/explore/([A-Za-z0-9]+)", r"[?&]v=([A-Za-z0-9_-]+)"):
        match = re.search(pattern, url or "")
        if match:
            return match.group(1)
    return ""


class Merger:
    def __init__(self, conn, vault: VaultFS, ip_kit_dir: str):
        self.conn = conn
        self.vault = vault
        self.ip_kit_dir = Path(ip_kit_dir)
        self.new_rows: dict[str, int] = {}
        self.warnings: list[str] = []
        self.accounts = {
            int(row["id"]): dict(row) for row in self.conn.execute(
                "SELECT id, platform, region, oauth_slot, douyin_id, status FROM douyinaccount"
            ).fetchall()
        }

    def _insert(self, table: str, **values) -> int:
        values = {**TABLE_DEFAULTS.get(table, {}), **values}
        if table in {"content_asset", "content_variant", "dispatch_job"}:
            values.setdefault("created_at", utc_iso())
            values.setdefault("updated_at", utc_iso())
        elif table in {"content_media_file", "wp_api_spend_ledger"}:
            values.setdefault("created_at", utc_iso())
        keys = list(values)
        sql = f"INSERT INTO {table}({', '.join(keys)}) VALUES ({', '.join(':' + key for key in keys)})"
        cur = self.conn.execute(sql, values)
        self.new_rows[table] = self.new_rows.get(table, 0) + 1
        return int(cur.lastrowid)

    def _asset_by_key(self, key: str):
        return self.conn.execute("SELECT * FROM content_asset WHERE legacy_source_key = ?", (key,)).fetchone()

    def _create_asset(self, *, key: str, region: str, fmt: str, pillar: str, title: str,
                      slug: str, raw: str, status: str, legacy_campaign_id=None,
                      explicit_id=None, archived: bool = False) -> sqlite3.Row:
        existing = self._asset_by_key(key)
        if existing:
            return existing
        uid = str(uuid.uuid4())
        if archived:
            rel_dir = f"{region}/{fmt}/legacy-cancelled-{legacy_campaign_id or explicit_id or uid[:8]}-{slug}"
            manifest = None
        else:
            rel_dir, manifest = self.vault.create_asset(
                region=region, content_format=fmt, pillar=pillar, title=title,
                slug=slug, raw_markdown=raw, status=status, asset_uid=uid,
                source={"origin_type": "legacy_migration", "legacy_keys": [key]},
                created_at=utc_iso(),
            )
        values = dict(
            asset_uid=uid, region=region, content_format=fmt, pillar=pillar,
            title=title, slug=slug, vault_rel_dir=rel_dir, raw_markdown=raw,
            content_hash=_hash(title, raw), legacy_source_key=key,
            legacy_campaign_id=legacy_campaign_id, status=status,
            dlp_status="passed" if not archived else "unchecked",
            created_at=utc_iso(), updated_at=utc_iso(),
        )
        if explicit_id is not None:
            values["id"] = int(explicit_id)
        else:
            highest = int(self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM content_asset").fetchone()[0])
            values["id"] = max(1000, highest + 1)
        asset_id = self._insert("content_asset", **values)
        return self.conn.execute("SELECT * FROM content_asset WHERE id = ?", (asset_id,)).fetchone()

    def _register_variant_manifest(self, asset, variant_id: int, platform: str, target_format: str, payload: dict) -> None:
        manifest = self.vault.read_manifest(asset["vault_rel_dir"])
        spec_rel = f"variants/{platform}_{target_format}_{variant_id}.json"
        spec_path = self.vault.safe_path(f"{asset['vault_rel_dir']}/{spec_rel}")
        spec_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        entries = list(manifest.get("variants", []))
        if not any(entry.get("spec_file") == spec_rel for entry in entries):
            entries.append({
                "variant_key": f"{platform}_{target_format}_{variant_id}",
                "platform": platform, "region": asset["region"],
                "target_format": target_format, "spec_file": spec_rel,
            })
            self.vault.write_manifest(asset["vault_rel_dir"], {**manifest, "variants": entries})

    def _variant(self, row, asset, *, archived: bool = False, synthetic_legacy_id: bool = False) -> sqlite3.Row:
        legacy_variant_id = int(row["variant_id"])
        if synthetic_legacy_id:
            legacy_variant_id = -legacy_variant_id
        existing = self.conn.execute("SELECT * FROM content_variant WHERE legacy_variant_id = ?", (legacy_variant_id,)).fetchone()
        if existing:
            if not archived and existing["status"] == "archived":
                self.conn.execute(
                    "UPDATE content_variant SET status = ?, gate_passed = 1, dlp_passed = 1 WHERE id = ?",
                    ("published" if row["state"] == "SUCCEEDED" else "scheduled", existing["id"]),
                )
                return self.conn.execute("SELECT * FROM content_variant WHERE id = ?", (existing["id"],)).fetchone()
            return existing
        payload = _json(row["payload_json"], {})
        state = str(row["state"])
        status = "archived" if archived else ("published" if state == "SUCCEEDED" else "scheduled")
        variant_id = self._insert(
            "content_variant", id=legacy_variant_id, asset_id=asset["id"], region=asset["region"],
            platform="twitter", target_format=row["format"],
            title=str(payload.get("title") or row["title"]),
            body=str(payload.get("text") or payload.get("markdown") or row["raw_markdown"]),
            first_comment_text=str(payload.get("followup_text") or ""),
            platform_options_json=row["payload_json"], quality_report_json=row["quality_report_json"],
            gate_passed=not archived, dlp_passed=not archived, status=status,
            legacy_variant_id=legacy_variant_id,
            created_at=_iso(row["campaign_created_at"]), updated_at=_iso(row["updated_at"]),
        )
        if not archived:
            self._register_variant_manifest(asset, variant_id, "twitter", row["format"], payload)
        return self.conn.execute("SELECT * FROM content_variant WHERE id = ?", (variant_id,)).fetchone()

    def _job_for_target(self, row, asset, variant) -> None:
        if self.conn.execute("SELECT 1 FROM dispatch_job WHERE legacy_target_id = ?", (int(row["id"]),)).fetchone():
            return
        account_id = 5 if row["account_id"] == "x-en" else 4
        account = self.accounts.get(account_id, {"oauth_slot": "x-en" if account_id == 5 else "default", "douyin_id": ""})
        remote_id = row["remote_post_id"]
        remote_url = f"https://x.com/{account.get('douyin_id') or account_id}/status/{remote_id}" if remote_id else ""
        try:
            self._insert(
                "dispatch_job", id=int(row["id"]), asset_id=asset["id"], variant_id=variant["id"],
            account_id=account_id, region=asset["region"], platform="twitter",
            execution_channel="x_oauth_api", x_oauth_slot=account["oauth_slot"],
            publish_action="publish", content_hash=row["content_hash"], time_slot=row["time_slot"],
            idempotency_key=row["idempotency_key"], scheduled_at=row["scheduled_at"], state=row["state"],
            lease_owner=row["lease_owner"], lease_expires_at=row["lease_expires_at"],
            retry_count=int(row["retry_count"] or 0), next_retry_at=row["next_retry_at"],
            remote_post_id=remote_id, remote_url=remote_url, followup_reply_id=row["followup_reply_id"],
            last_error=row["last_error"], legacy_target_id=int(row["id"]),
            created_at=_iso(row["created_at"]), updated_at=_iso(row["updated_at"]),
                published_at=_iso(row["updated_at"]) if row["state"] == "SUCCEEDED" else None,
            )
        except sqlite3.IntegrityError as exc:
            raise RuntimeError(
                f"target {row['id']} account={account_id} asset_region={asset['region']} "
                f"account_region={account.get('region')} variant_region={variant['region']}"
            ) from exc

    def _copy_media(self, asset, candidates: list[str]) -> None:
        if not candidates:
            return
        media_ids = []
        manifest = self.vault.read_manifest(asset["vault_rel_dir"])
        manifest_media = list(manifest.get("media", []))
        seen_sources = set()
        for index, raw_path in enumerate(dict.fromkeys(str(path) for path in candidates if path)):
            if raw_path in seen_sources:
                continue
            seen_sources.add(raw_path)
            source = Path(raw_path)
            if not source.is_file():
                self.warnings.append(f"missing media: {source.name}")
                continue
            filename = re.sub(r"[^A-Za-z0-9._-]+", "-", source.name)
            copied = self.vault.copy_and_verify(source, f"{asset['vault_rel_dir']}/media/{filename}")
            existing = self.conn.execute(
                "SELECT id FROM content_media_file WHERE asset_id = ? AND rel_path = ?",
                (asset["id"], copied["rel_path"]),
            ).fetchone()
            if existing:
                media_id = int(existing["id"])
            else:
                role = "cover" if index == 0 else "slide"
                media_id = self._insert(
                    "content_media_file", asset_id=asset["id"], role=role, sort_order=index,
                    rel_path=copied["rel_path"], sha256=copied["sha256"], mime_type=copied["mime_type"],
                    file_size_bytes=copied["bytes"], source_origin_path="legacy_migration",
                )
                manifest_media.append({
                    "role": role, "sort_order": index, "rel_path": f"media/{filename}",
                    "sha256": copied["sha256"], "mime_type": copied["mime_type"], "bytes": copied["bytes"],
                })
            media_ids.append(media_id)
        if media_ids:
            self.vault.write_manifest(asset["vault_rel_dir"], {**manifest, "media": manifest_media})
            self.conn.execute(
                "UPDATE content_variant SET cover_media_id = COALESCE(cover_media_id, ?), media_file_ids_json = ? WHERE asset_id = ?",
                (media_ids[0], json.dumps(media_ids), asset["id"]),
            )

    def migrate_x(self) -> None:
        rows = self.conn.execute(
            "SELECT t.*, v.campaign_id, v.channel, v.format, v.payload_json, v.quality_report_json, "
            "c.title, c.topic_source, c.pillar, c.raw_markdown, c.assets_json, c.content_hash AS campaign_hash, "
            "c.created_at AS campaign_created_at FROM legacy_wangpo.delivery_targets t "
            "JOIN legacy_wangpo.variants v ON v.id = t.variant_id JOIN legacy_wangpo.campaigns c ON c.id = v.campaign_id "
            "ORDER BY t.id"
        ).fetchall()
        campaigns: dict[int, list] = {}
        for row in rows:
            campaigns.setdefault(int(row["campaign_id"]), []).append(row)
        for campaign_id, items in campaigns.items():
            first = items[0]
            active = [row for row in items if row["state"] != "CANCELLED"]
            reference = active[0] if active else first
            region = "en" if reference["account_id"] == "x-en" else "cn"
            has_article = any(row["format"] == "x_article" for row in items)
            fmt = "long_text" if active and any(row["format"] == "x_article" for row in active) else "short_text"
            status = "published" if any(row["state"] == "SUCCEEDED" for row in items) else ("archived" if not active else "dispatched")
            key = f"wangpo:campaign:{campaign_id}" if active else f"wangpo:campaign:{campaign_id}:archive"
            asset = self._create_asset(
                key=key, region=region, fmt=fmt, pillar=first["pillar"], title=first["title"],
                slug=_slug(first["title"], f"campaign-{campaign_id}"), raw=first["raw_markdown"],
                status=status, legacy_campaign_id=campaign_id, explicit_id=campaign_id, archived=not active,
            )
            for row in items:
                row_region = "en" if row["account_id"] == "x-en" else "cn"
                row_asset = asset
                if row["state"] == "CANCELLED" and row_region != region:
                    row_asset = self._create_asset(
                        key=f"wangpo:campaign:{campaign_id}:archive:{row_region}", region=row_region,
                        fmt="long_text" if row["format"] == "x_article" else "short_text",
                        pillar=first["pillar"], title=first["title"],
                        slug=_slug(first["title"], f"campaign-{campaign_id}-{row_region}"), raw=first["raw_markdown"],
                        status="archived", legacy_campaign_id=campaign_id, archived=True,
                    )
                variant = self._variant(
                    row, row_asset, archived=row["state"] == "CANCELLED",
                    synthetic_legacy_id=row["state"] == "CANCELLED" and row_region != region,
                )
                self._job_for_target(row, row_asset, variant)
            if active:
                candidates = []
                assets = _json(first["assets_json"], {})
                candidates.extend(str(assets.get(key) or "") for key in ("cover_image", "cover_image_path"))
                for row in items:
                    payload = _json(row["payload_json"], {})
                    candidates.append(str(payload.get("cover_image_path") or ""))
                    candidates.extend(str(path) for path in payload.get("image_paths", []) if isinstance(path, str))
                self._copy_media(asset, [path for path in candidates if path])
                if fmt == "short_text" and has_article and len(first["raw_markdown"]) > 1000:
                    self._create_asset(
                        key=f"wangpo:campaign:{campaign_id}:long_text", region=region, fmt="long_text",
                        pillar=first["pillar"], title=first["title"], slug=_slug(first["title"], f"campaign-{campaign_id}-long"),
                        raw=first["raw_markdown"], status=status, legacy_campaign_id=campaign_id,
                    )

    def _hub_asset(self, tasks, fmt: str, key: str, slug: str) -> sqlite3.Row:
        representative = max(tasks, key=lambda row: int(row["id"]))
        raw = representative["desc"] or representative["title"]
        return self._create_asset(
            key=key, region="cn", fmt=fmt, pillar="build_in_public", title=representative["title"],
            slug=slug, raw=raw, status="published" if any(row["status"] == "done" for row in tasks) else "dispatched",
        )

    def _hub_variant(self, asset, tasks, platform: str, target_format: str) -> sqlite3.Row:
        existing = self.conn.execute(
            "SELECT * FROM content_variant WHERE asset_id = ? AND platform = ? AND legacy_variant_id IS NULL",
            (asset["id"], platform),
        ).fetchone()
        if existing:
            return existing
        representative = max(tasks, key=lambda row: int(row["id"]))
        status = "published" if any(row["status"] == "done" for row in tasks) else "scheduled"
        variant_id = self._insert(
            "content_variant", asset_id=asset["id"], region="cn", platform=platform,
            target_format=target_format, title=representative["title"], body=representative["desc"],
            gate_passed=True, dlp_passed=True, status=status,
        )
        self._register_variant_manifest(asset, variant_id, platform, target_format, {
            "title": representative["title"], "body": representative["desc"],
        })
        return self.conn.execute("SELECT * FROM content_variant WHERE id = ?", (variant_id,)).fetchone()

    def _job_for_hub_task(self, task, asset, variant) -> None:
        existing = self.conn.execute("SELECT id FROM dispatch_job WHERE publish_task_id = ?", (int(task["id"]),)).fetchone()
        if existing:
            job_id = int(existing["id"])
        else:
            account = self.accounts[int(task["account_id"])]
            created = _iso(task["created_at"])
            scheduled = _iso(task["scheduled_at"]) if task["scheduled_at"] else created
            time_slot = f"hub-task-{task['id']}"
            key = hashlib.sha256(f"hub-task-{task['id']}".encode()).hexdigest()
            state = JOB_STATE.get(str(task["status"]), "FAILED")
            job_id = self._insert(
                "dispatch_job", asset_id=asset["id"], variant_id=variant["id"], account_id=account["id"],
                region=asset["region"], platform=task["platform"], execution_channel="hub_browser_publish",
                publish_task_id=int(task["id"]), publish_action=task["publish_action"] or "publish",
                content_hash=asset["content_hash"], time_slot=time_slot, idempotency_key=key,
                scheduled_at=scheduled, state=state, remote_post_id=_remote_id(task["result_url"]) or None,
                remote_url=task["result_url"] or "", last_error=task["error"] or None,
                created_at=created, updated_at=_iso(task["done_at"] or task["created_at"]),
                published_at=_iso(task["done_at"]) if task["status"] == "done" else None,
            )
        self.conn.execute(
            "UPDATE publishtask SET asset_id = ?, variant_id = ?, dispatch_job_id = ?, region = ? WHERE id = ?",
            (asset["id"], variant["id"], job_id, asset["region"], int(task["id"])),
        )

    def migrate_hub_tasks(self) -> None:
        tasks = self.conn.execute("SELECT * FROM publishtask ORDER BY id").fetchall()
        image_groups: dict[str, list] = {}
        video_groups: dict[str, list] = {}
        for task in tasks:
            paths = _json(task["media_json"], [])
            if task["media_type"] == "images":
                image_groups.setdefault(json.dumps(paths), []).append(task)
            else:
                first = Path(paths[0]) if paths else None
                if first and first.is_file():
                    key = sha256_file(first)
                else:
                    key = hashlib.sha256(json.dumps(paths).encode()).hexdigest()
                    self.warnings.append(f"missing video source for task {task['id']}")
                video_groups.setdefault(key, []).append(task)
        for paths_key, group in image_groups.items():
            paths = _json(paths_key, [])
            joined_sha = hashlib.sha256("|".join(sha256_file(Path(path)) for path in paths if Path(path).is_file()).encode()).hexdigest()
            asset = self._hub_asset(group, "image_set", f"hub:image_set:{joined_sha}", f"image-set-{joined_sha[:12]}")
            self._copy_media(asset, paths)
            variants = {platform: self._hub_variant(asset, [row for row in group if row["platform"] == platform], platform, fmt)
                        for platform, fmt in IMAGE_FORMAT.items() if any(row["platform"] == platform for row in group)}
            for task in group:
                self._job_for_hub_task(task, asset, variants[task["platform"]])
        for media_sha, group in video_groups.items():
            asset = self._hub_asset(group, "short_video", f"hub:media_sha:{media_sha}", f"short-video-{media_sha[:12]}")
            source_paths = [path for task in group for path in _json(task["media_json"], [])]
            self._copy_media(asset, source_paths[:1])
            covers = [task["cover_path"] for task in group if task["cover_path"]]
            if covers:
                self._copy_media(asset, covers[:1])
            variants = {platform: self._hub_variant(asset, [row for row in group if row["platform"] == platform], platform, fmt)
                        for platform, fmt in VIDEO_FORMAT.items() if any(row["platform"] == platform for row in group)}
            for task in group:
                self._job_for_hub_task(task, asset, variants[task["platform"]])

    def migrate_metrics(self) -> None:
        for row in self.conn.execute("SELECT * FROM legacy_wangpo.post_metrics_snapshots ORDER BY id").fetchall():
            if self.conn.execute("SELECT 1 FROM work_metrics_snapshot WHERE id = ?", (int(row["id"]),)).fetchone():
                continue
            job = self.conn.execute("SELECT * FROM dispatch_job WHERE remote_post_id = ? ORDER BY id LIMIT 1", (row["post_id"],)).fetchone()
            account_id = int(job["account_id"]) if job else 4
            asset = self.conn.execute("SELECT * FROM content_asset WHERE id = ?", (job["asset_id"],)).fetchone() if job else None
            captured = _iso(row["captured_at"])
            self._insert(
                "work_metrics_snapshot", id=int(row["id"]), account_id=account_id, platform="twitter",
                region=job["region"] if job else "cn", remote_post_id=row["post_id"],
                asset_id=job["asset_id"] if job else None, variant_id=job["variant_id"] if job else None,
                dispatch_job_id=job["id"] if job else None,
                content_format=asset["content_format"] if asset else "", pillar=asset["pillar"] if asset else "uncategorized",
                impressions=int(row["impressions"] or 0), likes=int(row["likes"] or 0), comments=int(row["replies"] or 0),
                shares=int(row["reposts"] or 0), saves=int(row["bookmarks"] or 0), clicks=int(row["clicks"] or 0),
                follower_count=int(row["follower_count"] or 0), captured_at=captured, bucket_date=captured[:10],
            )

    def migrate_support(self) -> None:
        for row in self.conn.execute("SELECT * FROM legacy_wangpo.api_spend_ledger ORDER BY id").fetchall():
            if not self.conn.execute("SELECT 1 FROM wp_api_spend_ledger WHERE id = ?", (int(row["id"]),)).fetchone():
                self._insert("wp_api_spend_ledger", id=int(row["id"]), provider=row["provider"], action=row["action"],
                             cost_usd=float(row["cost_usd"]), status=row["status"], created_at=_iso(row["created_at"]))
        for row in self.conn.execute("SELECT * FROM legacy_wangpo.system_flags").fetchall():
            if row["key"] == "last_mention_id":
                for slot in ("default", "x-en"):
                    self.conn.execute("INSERT OR REPLACE INTO wp_system_flag(key, value) VALUES (?, ?)", (f"last_mention_id:{slot}", row["value"]))
            else:
                self.conn.execute("INSERT OR REPLACE INTO wp_system_flag(key, value) VALUES (?, ?)", (row["key"], row["value"]))
        for row in self.conn.execute("SELECT * FROM legacy_wangpo.reply_guard").fetchall():
            account_id = 5 if row["account_id"] == "x-en" else 4
            self.conn.execute(
                "INSERT OR IGNORE INTO wp_reply_guard(account_id, platform, post_id, user_id, reply_count, updated_at) VALUES (?, 'twitter', ?, ?, ?, ?)",
                (account_id, row["post_id"], row["user_id"], int(row["reply_count"]), _iso(row["updated_at"])),
            )
        for row in self.conn.execute("SELECT * FROM legacy_wangpo.schema_meta").fetchall():
            self.conn.execute("INSERT OR REPLACE INTO wp_schema_meta(key, value) VALUES (?, ?)", (row["key"], row["value"]))
        self.conn.execute("INSERT OR REPLACE INTO wp_schema_meta(key, value) VALUES ('merge_version', 'phase1-single-db-v1')")
        self.conn.execute("INSERT OR REPLACE INTO wp_schema_meta(key, value) VALUES ('last_migration_at', ?)", (utc_iso(),))

    def copy_ip_kit(self) -> None:
        names = [
            "CHARACTER-BIBLE.md", "01-avatar-master-1024.png", "02-x-banner-1500x500.png",
            "03-expr-explain.png", "04-expr-roast.png", "05-expr-build.png", "06-expr-coffee.png",
            "10-youtube-banner-2560x1440.png",
        ]
        for name in names:
            source = self.ip_kit_dir / name
            if source.is_file():
                self.vault.copy_and_verify(source, f"_shared/ip-kit/{name}")
            else:
                self.warnings.append(f"missing ip-kit file: {name}")

    def counts(self) -> dict:
        assets = [dict(row) for row in self.conn.execute(
            "SELECT region, content_format, COUNT(*) AS n FROM content_asset GROUP BY region, content_format ORDER BY region, content_format"
        ).fetchall()]
        jobs = [dict(row) for row in self.conn.execute(
            "SELECT region, state, COUNT(*) AS n FROM dispatch_job GROUP BY region, state ORDER BY region, state"
        ).fetchall()]
        return {"content_asset_by_region_format": assets, "dispatch_job_by_region_state": jobs}


def migrate(hub_db: str, legacy_db: str, vault_root: str, ip_kit_dir: str, mode: str = "dry-run") -> dict:
    if mode not in {"dry-run", "apply"}:
        raise ValueError("mode must be dry-run or apply")
    legacy = sqlite3.connect(f"file:{legacy_db}?mode=ro", uri=True)
    legacy.row_factory = sqlite3.Row
    try:
        plan = {
            "legacy_targets": legacy.execute("SELECT COUNT(*) FROM delivery_targets").fetchone()[0],
            "legacy_active_targets": legacy.execute(f"SELECT COUNT(*) FROM delivery_targets WHERE {X_ACTIVE}").fetchone()[0],
            "legacy_cancelled_targets": legacy.execute("SELECT COUNT(*) FROM delivery_targets WHERE state = 'CANCELLED'").fetchone()[0],
            "legacy_metrics": legacy.execute("SELECT COUNT(*) FROM post_metrics_snapshots").fetchone()[0],
            "legacy_ledger": legacy.execute("SELECT COUNT(*) FROM api_spend_ledger").fetchone()[0],
        }
    finally:
        legacy.close()
    if mode == "dry-run":
        return {"mode": mode, "plan": plan, "new_rows": {}}

    init_db(hub_db)
    conn = sqlite3.connect(hub_db, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("ATTACH DATABASE ? AS legacy_wangpo", (legacy_db,))
    merger = Merger(conn, VaultFS(vault_root), ip_kit_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        merger.migrate_x()
        merger.migrate_hub_tasks()
        merger.migrate_metrics()
        merger.migrate_support()
        merger.copy_ip_kit()
        checks = {
            "legacy_x": (int(conn.execute("SELECT COUNT(*) FROM dispatch_job WHERE legacy_target_id IS NOT NULL").fetchone()[0]), plan["legacy_targets"]),
            "metrics": (int(conn.execute("SELECT COUNT(*) FROM work_metrics_snapshot WHERE id <= (SELECT COALESCE(MAX(id), 0) FROM work_metrics_snapshot)").fetchone()[0]), plan["legacy_metrics"]),
            "ledger": (int(conn.execute("SELECT COUNT(*) FROM wp_api_spend_ledger").fetchone()[0]), plan["legacy_ledger"]),
            "hub_tasks": (int(conn.execute("SELECT COUNT(*) FROM dispatch_job WHERE publish_task_id IS NOT NULL").fetchone()[0]), int(conn.execute("SELECT COUNT(*) FROM publishtask").fetchone()[0])),
        }
        failed = {name: values for name, values in checks.items() if values[0] != values[1]}
        if failed:
            raise RuntimeError(f"migration count verification failed: {failed}")
        conn.commit()
        summary = merger.counts()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"mode": mode, "plan": plan, "new_rows": merger.new_rows, "warnings": merger.warnings, **summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-db", required=True)
    parser.add_argument("--legacy-wangpo-db", required=True)
    parser.add_argument("--vault-root", required=True)
    parser.add_argument("--ip-kit-dir", default="/Users/zone/Documents/CGK混打/wangpo-ip-kit")
    parser.add_argument("--mode", choices=("dry-run", "apply"), default="dry-run")
    args = parser.parse_args()
    print(json.dumps(migrate(args.hub_db, args.legacy_wangpo_db, args.vault_root, args.ip_kit_dir, args.mode), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
