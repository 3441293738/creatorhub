from __future__ import annotations

from pathlib import Path
from typing import List, Sequence, Tuple

VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".webm"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})


def validate_twitter_publish_files(
    media_type: str, files: Sequence[str]
) -> Tuple[List[Path], str]:
    """校验 Twitter 发布本地文件：允许 0 文件（纯文本）、1~4 张图片或 1 个视频。"""
    paths: List[Path] = []
    for raw in files or []:
        if not raw:
            continue
        p = Path(raw)
        if not p.is_file():
            return [], f"本地媒体文件不存在: {raw}"
        if p.stat().st_size <= 0:
            return [], f"本地媒体文件为空: {p.name}"
        paths.append(p)

    if not paths:
        return [], ""

    mtype = (media_type or "").strip().lower()
    has_video = any(p.suffix.lower() in VIDEO_EXTS for p in paths)
    if mtype == "video" or has_video:
        if len(paths) > 1:
            return [], "X (Twitter) 视频发布单次仅支持 1 个视频文件"
        if paths[0].suffix.lower() not in VIDEO_EXTS and paths[0].suffix.lower() != ".gif":
            return [], f"不支持的视频格式: {paths[0].suffix}"
        return paths, ""

    if len(paths) > 4:
        return [], "X (Twitter) 图文发布单次最多支持 4 张图片"
    for p in paths:
        if p.suffix.lower() not in IMAGE_EXTS:
            return [], f"不支持的图片格式: {p.suffix}"
    return paths, ""
