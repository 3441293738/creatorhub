"""平台能力包（导出按需加载）。"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    'parse_ks_feed': ('extract', 'parse_ks_feed'),
    'parse_ks_comment': ('extract', 'parse_ks_comment'),
    'flatten_ks_comments': ('extract', 'flatten_ks_comments'),
    'parse_self_user': ('extract', 'parse_self_user'),
    'safe_title': ('extract', 'safe_title'),
    'Aweme': ('extract', 'Aweme'),
    'MediaItem': ('extract', 'MediaItem'),
    'resolve_ks_user_id': ('resolve', 'resolve_ks_user_id'),
    'resolve_ks_photo_id': ('resolve', 'resolve_ks_photo_id'),
    'looks_like_photo': ('protocol', 'looks_like_photo'),
    'MANAGE_URL': ('publish', 'MANAGE_URL'),
    'publish_kuaishou': ('publish', 'publish_kuaishou'),
}

__all__ = [
    'parse_ks_feed',
    'parse_ks_comment',
    'flatten_ks_comments',
    'parse_self_user',
    'safe_title',
    'Aweme',
    'MediaItem',
    'resolve_ks_user_id',
    'resolve_ks_photo_id',
    'looks_like_photo',
    'MANAGE_URL',
    'publish_kuaishou',
]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(import_module(f"{__name__}.{module_name}"), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *_EXPORTS})
