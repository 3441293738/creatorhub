from __future__ import annotations

import io
from pathlib import Path
from typing import Iterable, List, Tuple

from ...media_tools import MediaToolError, video_cover_and_meta

VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".webm"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})


def build_ig_caption(title: str, desc: str, topics: str = "", limit: int = 2200) -> str:
    """合并标题、正文与去重 #话题，遵守 Instagram 2200 字符上限。"""
    parts: List[str] = []
    t = (title or "").strip()
    d = (desc or "").strip()
    if t:
        parts.append(t)
    if d and d != t:
        parts.append(d)
    tags: List[str] = []
    seen: set[str] = set()
    for raw in (topics or "").replace("，", ",").split(","):
        tag = raw.strip().lstrip("#").strip()
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            tags.append(f"#{tag}")
    if tags:
        parts.append(" ".join(tags))
    return "\n".join(parts).strip()[:limit]


def _fallback_jpeg_cover(width: int = 720, height: int = 1280) -> bytes:
    from PIL import Image

    im = Image.new("RGB", (max(64, int(width)), max(64, int(height))), (18, 18, 18))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _prepare_video_and_cover(path: Path) -> Tuple[bytes, bytes, float, int, int]:
    """读取视频字节、提取首帧 JPEG 封面及 `(duration_sec, width, height)`。"""
    video_bytes = path.read_bytes()
    try:
        cover_bytes, meta = video_cover_and_meta(path)
        vmeta = meta.get("video") or {}
        width = int(vmeta.get("width") or 720)
        height = int(vmeta.get("height") or 1280)
        duration_sec = max(0.5, float(vmeta.get("duration") or 5000) / 1000.0)
        return video_bytes, cover_bytes, duration_sec, width, height
    except MediaToolError:
        return video_bytes, _fallback_jpeg_cover(720, 1280), 5.0, 720, 1280


def _validate_files(media_type: str, files: Iterable[str]) -> Tuple[List[Path], str]:
    resolved: List[Path] = []
    for f in files or []:
        if not f:
            continue
        p = Path(f).expanduser()
        if p.is_file():
            resolved.append(p.resolve())
    if not resolved:
        return [], "没有可用的本地媒体文件（路径不存在）"
    if len(resolved) > 10:
        return [], "Instagram 单次发布最多支持 10 个媒体文件"
    for p in resolved:
        ext = p.suffix.lower()
        if ext not in VIDEO_EXTS and ext not in IMAGE_EXTS:
            return [], f"不支持的媒体文件格式: {p.name}"
    if media_type == "video" and len(resolved) == 1 and resolved[0].suffix.lower() not in VIDEO_EXTS:
        return [], f"视频发布需要视频文件(.mp4/.mov): {resolved[0].name}"
    return resolved, ""
