from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Tuple

VIDEO_EXTS = frozenset({
    ".mp4", ".mov", ".m4v", ".webm", ".avi", ".mkv",
    ".flv", ".wmv", ".mpeg", ".mpg",
})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
MAX_YOUTUBE_TITLE_LEN = 100
MAX_YOUTUBE_DESC_LEN = 5000


def validate_youtube_publish_files(
    media_type: str,
    files: Sequence[str],
    *,
    thumbnail_path: str = "",
) -> Tuple[List[Path], Optional[Path], str]:
    """校验 YouTube 发布本地媒体文件：必须为 1 个视频文件，可选附带 1 张自定义封面图。"""
    video_paths: List[Path] = []
    thumb: Optional[Path] = None

    for raw in files or []:
        if not raw:
            continue
        p = Path(raw)
        if not p.is_file():
            return [], None, f"本地媒体文件不存在: {raw}"
        if p.stat().st_size <= 0:
            return [], None, f"本地媒体文件为空: {p.name}"
        ext = p.suffix.lower()
        if ext in VIDEO_EXTS:
            video_paths.append(p)
        elif ext in IMAGE_EXTS and thumb is None:
            thumb = p
        else:
            return [], None, f"YouTube 不支持该媒体格式: {p.suffix}"

    if thumbnail_path:
        tp = Path(thumbnail_path)
        if not tp.is_file():
            return [], None, f"自定义缩略图文件不存在: {thumbnail_path}"
        if tp.suffix.lower() not in IMAGE_EXTS:
            return [], None, f"缩略图仅支持 JPG/PNG/WEBP 格式: {tp.suffix}"
        thumb = tp

    if not video_paths:
        return [], None, "YouTube 发布必须上传 1 个本地视频文件（支持 MP4 / MOV / MKV / WEBM）"
    if len(video_paths) > 1:
        return [], None, "YouTube 单次发布仅支持 1 个视频文件"
    return video_paths, thumb, ""


def build_youtube_metadata(
    title: str,
    desc: str,
    topics: str = "",
    *,
    post_kind: str = "video",
) -> Tuple[str, str, List[str]]:
    """构造 YouTube 标题 (≤100字)、简介 (≤5000字) 与标签列表。"""
    raw_title = str(title or "").strip()
    raw_desc = str(desc or "").strip()

    tags: List[str] = []
    seen_low: set[str] = set()
    for chunk in str(topics or "").replace("，", ",").replace("#", " ").split():
        for piece in chunk.split(","):
            w = piece.strip().lstrip("#")
            if w and w.lower() not in seen_low:
                seen_low.add(w.lower())
                tags.append(w)

    if not raw_title and raw_desc:
        first_line = raw_desc.splitlines()[0].strip()
        raw_title = first_line[:MAX_YOUTUBE_TITLE_LEN]

    if post_kind == "shorts":
        if "#shorts" not in raw_title.lower() and "#shorts" not in raw_desc.lower():
            if "shorts" not in seen_low:
                tags.insert(0, "Shorts")
                seen_low.add("shorts")

    final_title = raw_title[:MAX_YOUTUBE_TITLE_LEN].strip()
    desc_parts: List[str] = []
    if raw_desc:
        desc_parts.append(raw_desc)
    hashtags = [f"#{t}" for t in tags if f"#{t.lower()}" not in raw_desc.lower()]
    if hashtags:
        desc_parts.append(" ".join(hashtags[:15]))
    final_desc = "\n\n".join(p for p in desc_parts if p).strip()[:MAX_YOUTUBE_DESC_LEN]
    return final_title, final_desc, tags
