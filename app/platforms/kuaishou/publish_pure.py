from __future__ import annotations

import re


def _published_work_url(payload) -> str:
    """从发布成功回包中提取公开作品地址；字段缺失时由调用方回退管理页。"""
    if isinstance(payload, dict):
        for key in (
            "photoId", "photo_id", "photoIdStr", "photoID",
            "workId", "work_id",
        ):
            value = str(payload.get(key) or "").strip()
            if (not value.isdigit()
                    and re.fullmatch(r"[0-9A-Za-z_-]{8,}", value)):
                return f"https://www.kuaishou.com/short-video/{value}"
        for value in payload.values():
            found = _published_work_url(value)
            if found:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _published_work_url(value)
            if found:
                return found
    return ""


def _is_kuaishou_draft_path(path: str) -> bool:
    path_l = str(path or "").lower()
    if not path_l.startswith("/rest/cp/works/"):
        return False
    return "draft" in path_l and any(
        k in path_l
        for k in ("save", "submit", "create", "add", "update", "draft")
    )


def _is_kuaishou_submit_path(path: str) -> bool:
    """Match both Kuaishou atlas (``/publish/submit``) and video (``/v2/video/pc/submit``) POSTs."""
    path_l = str(path or "").lower()
    if not path_l.startswith("/rest/cp/works/"):
        return False
    if any(word in path_l for word in ("config", "snapshot", "tips", "/upload/", "/pre")):
        return False
    return "/publish" in path_l or "/submit" in path_l
