"""平台能力包（导出按需加载）。"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    'DouyinClient': ('client', 'DouyinClient'),
    'cookie_from_state': ('protocol', 'cookie_from_state'),
    'parse_aweme': ('extract', 'parse_aweme'),
    'parse_comment': ('extract', 'parse_comment'),
    'parse_creator_comment': ('extract', 'parse_creator_comment'),
    'parse_danmaku': ('extract', 'parse_danmaku'),
    'danmaku_key': ('extract', 'danmaku_key'),
    'parse_self_user': ('extract', 'parse_self_user'),
    'safe_title': ('extract', 'safe_title'),
    'Aweme': ('extract', 'Aweme'),
    'MediaItem': ('extract', 'MediaItem'),
    'resolve_sec_uid': ('resolve', 'resolve_sec_uid'),
    'resolve_aweme_id': ('resolve', 'resolve_aweme_id'),
    'looks_like_video': ('resolve', 'looks_like_video'),
    'QRLoginSession': ('qrlogin', 'QRLoginSession'),
    'publish_douyin': ('publish', 'publish_douyin'),
    'DouyinOpenCliClient': ('open_cli', 'DouyinOpenCliClient'),
    'cleanup_account_cli_auth': ('open_cli', 'cleanup_account_cli_auth'),
    'find_douyin_open_cli': ('open_cli', 'find_douyin_open_cli'),
    'install_douyin_open_cli': ('open_cli', 'install_douyin_open_cli'),
    'is_account_cli_authorized': ('open_cli', 'is_account_cli_authorized'),
    'is_cli_meta_stale': ('open_cli', 'is_cli_meta_stale'),
    'list_authorized_account_ids': ('open_cli', 'list_authorized_account_ids'),
    'pick_authorized_cli_client': ('open_cli', 'pick_authorized_cli_client'),
    'read_account_cli_meta': ('open_cli', 'read_account_cli_meta'),
}

__all__ = [
    'DouyinClient',
    'cookie_from_state',
    'parse_aweme',
    'parse_comment',
    'parse_creator_comment',
    'parse_danmaku',
    'danmaku_key',
    'parse_self_user',
    'safe_title',
    'Aweme',
    'MediaItem',
    'resolve_sec_uid',
    'resolve_aweme_id',
    'looks_like_video',
    'QRLoginSession',
    'publish_douyin',
    'DouyinOpenCliClient',
    'find_douyin_open_cli',
    'cleanup_account_cli_auth',
    'read_account_cli_meta',
    'is_account_cli_authorized',
    'is_cli_meta_stale',
    'list_authorized_account_ids',
    'pick_authorized_cli_client',
    'install_douyin_open_cli',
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
