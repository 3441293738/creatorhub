"""平台能力包（导出按需加载）。"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    'resolve_note': ('resolve', 'resolve_note'),
    'resolve_user': ('resolve', 'resolve_user'),
    'looks_like_note': ('resolve', 'looks_like_note'),
    'NoteRef': ('resolve', 'NoteRef'),
    'UserRef': ('resolve', 'UserRef'),
    'parse_note_brief': ('extract', 'parse_note_brief'),
    'parse_note_detail': ('extract', 'parse_note_detail'),
    'parse_comment': ('extract', 'parse_comment'),
    'flatten_comments': ('extract', 'flatten_comments'),
    'parse_self_user': ('extract', 'parse_self_user'),
    'XhsApiClient': ('client', 'XhsApiClient'),
    'XhsApiError': ('client', 'XhsApiError'),
    'cookie_str_from_state': ('client', 'cookie_str_from_state'),
    'extract_b1_from_state': ('client', 'extract_b1_from_state'),
    'has_a1': ('client', 'has_a1'),
    'has_creator_cookies': ('client', 'has_creator_cookies'),
    'publish_xhs': ('publish', 'publish_xhs'),
    'list_published': ('publish', 'list_published'),
    'creator_check': ('publish', 'creator_check'),
    'creator_check_with_state': ('publish', 'creator_check_with_state'),
    'creator_profile': ('publish', 'creator_profile'),
    'XhsWriteOutcome': ('browser_writes', 'XhsWriteOutcome'),
    'publish_xhs_browser': ('browser_writes', 'publish_xhs_browser'),
    'comment_xhs_browser': ('browser_writes', 'comment_xhs_browser'),
}

__all__ = [
    'resolve_note',
    'resolve_user',
    'looks_like_note',
    'NoteRef',
    'UserRef',
    'parse_note_brief',
    'parse_note_detail',
    'parse_comment',
    'flatten_comments',
    'parse_self_user',
    'XhsApiClient',
    'XhsApiError',
    'cookie_str_from_state',
    'extract_b1_from_state',
    'has_a1',
    'has_creator_cookies',
    'publish_xhs',
    'list_published',
    'creator_check',
    'creator_check_with_state',
    'creator_profile',
    'XhsWriteOutcome',
    'publish_xhs_browser',
    'comment_xhs_browser',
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
