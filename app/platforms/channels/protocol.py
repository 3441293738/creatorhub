"""微信视频号本地桥接协议原语：错误脱敏、能力归一、回环地址校验与 Finder 目标选择。"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_TOKEN_REDACT_RE = re.compile(
    r'((?:h5AuthToken|pass_ticket|token|exportkey|session_key)["\']?\s*[:=]\s*["\']?)[^\s,;}"\'&]+',
    re.IGNORECASE,
)
_URL_REDACT_RE = re.compile(r"(?:https?|wss?)://[^\s]+", re.IGNORECASE)


class ChannelsProtocolTransportError(RuntimeError):
    """本地微信 Finder 原生 CDP 通道不可用或调用失败。"""


def sanitize_bridge_error(exc: Any) -> str:
    """脱敏桥接错误文本，避免把会话参数或控制口令 URL 写进任务日志。"""
    text = str(getattr(exc, "message", None) or exc or "")
    text = _URL_REDACT_RE.sub("[URL omitted]", text)
    text = _TOKEN_REDACT_RE.sub(r"\1[omitted]", text)
    return text


def normalize_capabilities(raw: Any) -> dict[str, bool]:
    """Normalize JS bridge capabilities from either list[str] or dict[str, Any]."""
    if isinstance(raw, dict):
        return {str(k).strip(): bool(v) for k, v in raw.items() if str(k).strip()}
    if isinstance(raw, (list, tuple, set)):
        return {str(item).strip(): True for item in raw if str(item).strip()}
    return {}


def validate_loopback_url(url: str, *, schemes: tuple[str, ...]) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ChannelsProtocolTransportError("未配置本地微信 Finder CDP 端点")
    parsed = urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in schemes or host not in _LOOPBACK_HOSTS:
        raise ChannelsProtocolTransportError("CDP 端点必须是本机回环地址 (127.0.0.1 / localhost / ::1)")
    if parsed.username or parsed.password:
        raise ChannelsProtocolTransportError("CDP 端点不允许携带 URL 用户名或密码")
    return raw


def is_finder_page_target(target: dict[str, Any]) -> bool:
    if not isinstance(target, dict) or target.get("type") != "page":
        return False
    try:
        u = urlsplit(str(target.get("url") or ""))
    except ValueError:
        return False
    path = (u.path or "/").rstrip("/") or "/"
    return (u.hostname or "").lower() == "channels.weixin.qq.com" and (
        (u.path or "").startswith("/web/pages/")
        or path in {"/platform/bridge", "/__creatorhub_bridge"}
    )


def choose_finder_target(targets: list[dict[str, Any]], target_id: str = "") -> dict[str, Any]:
    if not isinstance(targets, list):
        raise ChannelsProtocolTransportError("CDP 目标列表格式无效")
    normalized = [
        {**t, "id": str(t.get("id") or t.get("targetId") or "")}
        for t in targets
        if is_finder_page_target(t)
    ]
    chosen = None
    if target_id:
        chosen = next((t for t in normalized if t["id"] == target_id), None)
    elif len(normalized) == 1:
        chosen = normalized[0]
    elif len(normalized) > 1:
        # 优先选择具体 feed/profile 页，其次 home 页
        non_home = [
            t for t in normalized
            if not urlsplit(str(t.get("url") or "")).path.endswith("/home")
        ]
        chosen = non_home[0] if non_home else normalized[0]
    if not chosen:
        raise ChannelsProtocolTransportError(
            "未发现已打开的微信视频号原生页面(/web/pages/*)；请先在桌面微信中打开视频号页面"
        )
    return chosen
