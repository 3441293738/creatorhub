"""Filesystem-backed L2 content vault with copy-and-verify guarantees."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

REGIONS = ("cn", "en")
FORMATS = ("short_text", "long_text", "image_set", "short_video", "long_video")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+){0,47}$")


def utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class VaultFS:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def ensure_tree(self) -> None:
        for region in REGIONS:
            for fmt in FORMATS:
                (self.root / region / fmt).mkdir(parents=True, exist_ok=True)
        (self.root / "_shared" / "ip-kit").mkdir(parents=True, exist_ok=True)
        meta_path = self.root / ".vault-meta.json"
        if not meta_path.exists():
            self._atomic_json(meta_path, {
                "schema_version": 1,
                "last_verified_at": None,
                "regions": list(REGIONS),
                "content_formats": list(FORMATS),
            })

    def safe_path(self, rel_path: str | Path) -> Path:
        raw = str(rel_path or "")
        if not raw or raw.startswith(("/", "\\")) or "\\" in raw:
            raise ValueError("vault path must be relative POSIX")
        pure = PurePosixPath(raw)
        if any(part in {"", ".", ".."} for part in pure.parts):
            raise ValueError("vault path traversal blocked")
        candidate = (self.root / Path(*pure.parts)).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("vault path escapes root")
        return candidate

    def rel_path(self, path: str | Path) -> str:
        candidate = Path(path).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("vault path escapes root")
        return candidate.relative_to(self.root).as_posix()

    def _atomic_json(self, path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def read_manifest(self, asset_rel_dir: str) -> dict:
        path = self.safe_path(f"{asset_rel_dir}/manifest.json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") != "1.0":
            raise ValueError("unsupported manifest schema")
        if payload.get("region") not in REGIONS or payload.get("content_format") not in FORMATS:
            raise ValueError("invalid manifest region or format")
        if not payload.get("asset_uid"):
            raise ValueError("manifest asset_uid missing")
        return payload

    def write_manifest(self, asset_rel_dir: str, payload: dict) -> Path:
        path = self.safe_path(f"{asset_rel_dir}/manifest.json")
        self._atomic_json(path, payload)
        return path

    def create_asset(
        self,
        *,
        region: str,
        content_format: str,
        pillar: str,
        title: str,
        slug: str,
        raw_markdown: str = "",
        tags: list[str] | None = None,
        status: str = "drafting",
        asset_uid: str | None = None,
        source: dict | None = None,
        media: list[dict] | None = None,
        variants: list[dict] | None = None,
        created_at: str | None = None,
    ) -> tuple[str, dict]:
        if region not in REGIONS or content_format not in FORMATS:
            raise ValueError("invalid region or content format")
        if pillar not in {"audit", "build_in_public", "product"}:
            raise ValueError("invalid pillar")
        if not SLUG_RE.fullmatch(slug or "") or len(slug) > 48:
            raise ValueError("invalid vault slug")
        self.ensure_tree()
        uid = asset_uid or str(uuid.uuid4())
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        rel_dir = f"{region}/{content_format}/{day}-{uid[:8]}-{slug}"
        final_dir = self.safe_path(rel_dir)
        if final_dir.exists():
            raise FileExistsError(rel_dir)
        parent = final_dir.parent
        parent.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix=".incoming-", dir=parent))
        try:
            for subdir in ("media", "variants", "receipts"):
                (temp_dir / subdir).mkdir()
            (temp_dir / "master.md").write_text(raw_markdown, encoding="utf-8")
            now = utc_iso()
            manifest = {
                "schema_version": "1.0",
                "asset_uid": uid,
                "region": region,
                "content_format": content_format,
                "pillar": pillar,
                "title": title,
                "slug": slug,
                "status": status,
                "tags": list(tags or []),
                "source": dict(source or {"origin_type": "api"}),
                "master_markdown": "master.md",
                "media": list(media or []),
                "variants": list(variants or []),
                "created_at": created_at or now,
                "updated_at": now,
            }
            self._atomic_json(temp_dir / "manifest.json", manifest)
            os.replace(temp_dir, final_dir)
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        return rel_dir, self.read_manifest(rel_dir)

    def copy_and_verify(self, source: str | Path, dest_rel_path: str) -> dict:
        src = Path(source)
        if not src.is_file() or src.is_symlink():
            raise ValueError("media source must be a regular file")
        source_sha = sha256_file(src)
        dest = self.safe_path(dest_rel_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp", dir=dest.parent)
        os.close(fd)
        try:
            shutil.copy2(src, temp_name)
            if sha256_file(Path(temp_name)) != source_sha:
                raise IOError("copy SHA-256 mismatch")
            os.replace(temp_name, dest)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
        return {
            "rel_path": self.rel_path(dest),
            "sha256": source_sha,
            "bytes": dest.stat().st_size,
            "mime_type": mimetypes.guess_type(dest.name)[0] or "application/octet-stream",
        }

    def add_media(self, asset_rel_dir: str, source: str | Path, *, role: str, sort_order: int = 0, filename: str = "") -> dict:
        src = Path(source)
        name = filename or src.name
        media = self.copy_and_verify(src, f"{asset_rel_dir}/media/{name}")
        return {
            "role": role,
            "sort_order": int(sort_order),
            "rel_path": media["rel_path"].removeprefix(f"{asset_rel_dir}/"),
            "sha256": media["sha256"],
            "bytes": media["bytes"],
            "mime_type": media["mime_type"],
        }

    def verify(self, *, reindex_missing: bool = False) -> dict:
        self.ensure_tree()
        missing_files: list[str] = []
        mismatches: list[dict] = []
        orphan_dirs: list[str] = []
        assets: list[dict] = []
        seen_dirs: set[str] = set()
        for region in REGIONS:
            for fmt in FORMATS:
                base = self.root / region / fmt
                for manifest_path in base.glob("*/manifest.json"):
                    rel_dir = self.rel_path(manifest_path.parent)
                    seen_dirs.add(rel_dir)
                    try:
                        manifest = self.read_manifest(rel_dir)
                    except Exception as exc:
                        mismatches.append({"asset": rel_dir, "error": str(exc)})
                        continue
                    for media in manifest.get("media", []):
                        rel_media = media.get("rel_path", "")
                        try:
                            path = self.safe_path(f"{rel_dir}/{rel_media}")
                        except ValueError:
                            mismatches.append({"asset": rel_dir, "media": rel_media, "error": "path traversal"})
                            continue
                        if not path.is_file():
                            missing_files.append(f"{rel_dir}/{rel_media}")
                            continue
                        actual = sha256_file(path)
                        if actual != media.get("sha256"):
                            mismatches.append({"asset": rel_dir, "media": rel_media, "expected": media.get("sha256"), "actual": actual})
                    if reindex_missing:
                        assets.append({"vault_rel_dir": rel_dir, "manifest": manifest})
                for child in base.iterdir():
                    if child.is_dir() and not child.name.startswith("."):
                        rel_dir = self.rel_path(child)
                        if rel_dir not in seen_dirs and not (child / "manifest.json").exists():
                            orphan_dirs.append(rel_dir)
        meta_path = self.root / ".vault-meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["last_verified_at"] = utc_iso()
        self._atomic_json(meta_path, meta)
        result = {
            "ok": not missing_files and not mismatches and not orphan_dirs,
            "total_assets": len(seen_dirs),
            "missing_files": missing_files,
            "hash_mismatches": mismatches,
            "orphan_dirs": sorted(set(orphan_dirs)),
        }
        if reindex_missing:
            result["assets"] = assets
        return result

    def reindex(self) -> list[dict]:
        return self.verify(reindex_missing=True).get("assets", [])
