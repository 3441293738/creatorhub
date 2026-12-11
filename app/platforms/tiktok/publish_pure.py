from __future__ import annotations

from pathlib import Path
from typing import Iterable, Tuple


def build_caption(title: str, desc: str, topics: str, limit: int = 2200) -> str:
    """Build one caption while keeping topic order and removing duplicates."""
    parts = []
    title = (title or "").strip()
    desc = (desc or "").strip()
    if title:
        parts.append(title)
    if desc and desc != title:
        parts.append(desc)
    tags, seen = [], set()
    for raw in (topics or "").replace("，", ",").split(","):
        tag = raw.strip().lstrip("#").strip()
        key = tag.casefold()
        if tag and key not in seen:
            seen.add(key)
            tags.append(f"#{tag}")
    if tags:
        parts.append(" ".join(tags))
    return "\n".join(parts).strip()[:limit]


def _video_file(media_type: str, media_paths: Iterable[str]) -> Tuple[str, str]:
    if media_type != "video":
        return "", "TikTok 网页发布当前仅支持单个视频"
    files = [
        str(Path(path).resolve())
        for path in media_paths
        if path and Path(path).is_file()
    ]
    if not files:
        return "", "没有可用的本地视频文件(路径不存在)"
    return files[0], ""
