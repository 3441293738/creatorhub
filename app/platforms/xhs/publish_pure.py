from __future__ import annotations


def _result_url(j: dict) -> str:
    d = j.get("data") or {}
    nid = d.get("id") or d.get("note_id") or ""
    return f"https://www.xiaohongshu.com/explore/{nid}" if nid else ""


def _api_privacy_type(visibility: str) -> int:
    """Creator's privacy_info.type: 0=public, 1=private."""
    values = {"public": 0, "private": 1}
    key = str(visibility or "").strip().lower()
    if key not in values:
        raise ValueError("API 发布可见性须为 public（公开）或 private（仅自己可见）")
    return values[key]
