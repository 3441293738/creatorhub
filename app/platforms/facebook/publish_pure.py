from __future__ import annotations

from pathlib import Path
from typing import List, Sequence, Tuple

VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
MAX_FACEBOOK_IMAGES = 20


def validate_facebook_publish_files(
    media_type: str, files: Sequence[str]
) -> Tuple[List[Path], str]:
    """校验 Facebook 发布本地媒体文件：支持 0 文件（纯文本）、1~20 张图片或 1 个视频。"""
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
            return [], "Facebook 视频发布单次仅支持 1 个视频文件"
        if paths[0].suffix.lower() not in VIDEO_EXTS and paths[0].suffix.lower() != ".gif":
            return [], f"不支持的视频格式: {paths[0].suffix}"
        return paths, ""

    if len(paths) > MAX_FACEBOOK_IMAGES:
        return [], f"Facebook 图文发布单次最多支持 {MAX_FACEBOOK_IMAGES} 张图片"
    for p in paths:
        if p.suffix.lower() not in IMAGE_EXTS:
            return [], f"不支持的图片格式: {p.suffix}"
    return paths, ""


def build_facebook_caption(title: str, desc: str, topics: str = "") -> str:
    """将标题、正文与话题标签拼接为 Facebook 帖子文案。"""
    parts: List[str] = []
    t = str(title or "").strip()
    d = str(desc or "").strip()
    if t and d:
        parts.append(f"{t}\n\n{d}" if t not in d else d)
    elif t or d:
        parts.append(t or d)

    tags: List[str] = []
    for tok in str(topics or "").replace("，", ",").replace("#", " ").split():
        for piece in tok.split(","):
            w = piece.strip().lstrip("#")
            if w and f"#{w}" not in " ".join(parts):
                tags.append(f"#{w}")
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(p for p in parts if p).strip()
