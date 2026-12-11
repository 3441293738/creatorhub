"""快手协议层原语：从分享文本/链接中提取 `user_id`、`photo_id` 与短链。

纯正则与字符串处理，不依赖网络或浏览器，可在轻量测试环境中直接断言。
"""
from __future__ import annotations

import re
from typing import Optional

_PROFILE_RE = re.compile(r"/profile/([0-9a-zA-Z_\-]+)")
_PHOTO_RE = re.compile(r"/(?:short-video|video|photo)/([0-9a-zA-Z_\-]+)")
_SHORT_RE = re.compile(r"https?://v\.kuaishou\.com/[\w\-]+")
_BARE_ID_RE = re.compile(r"^[0-9a-zA-Z_\-]{8,}$")


def extract_profile_id(text: str) -> Optional[str]:
    """从主页链接中提取 user_id。"""
    m = _PROFILE_RE.search(str(text or ""))
    return m.group(1) if m else None


def extract_photo_id(text: str) -> Optional[str]:
    """从作品链接中提取 photo_id。"""
    m = _PHOTO_RE.search(str(text or ""))
    return m.group(1) if m else None


def find_short_link(text: str) -> str:
    """返回文本中的第一条 `v.kuaishou.com` 短链，未找到返回空串。"""
    m = _SHORT_RE.search(str(text or ""))
    return m.group(0) if m else ""


def is_bare_ks_id(text: str) -> bool:
    """判断是否为不含路径分隔符的纯快手 ID（user_id / photo_id 形制一致）。"""
    raw = str(text or "").strip()
    return "/" not in raw and bool(_BARE_ID_RE.match(raw))


def looks_like_photo(text: str) -> bool:
    """判断输入更像「作品链接」还是「创作者主页」。"""
    raw = str(text or "")
    return bool(_PHOTO_RE.search(raw)) and not _PROFILE_RE.search(raw)
