"""TikTok Web data normalization helpers."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    'extract_tiktok_author_stats': ('extract', 'extract_tiktok_author_stats'),
    'extract_tiktok_work_stats': ('extract', 'extract_tiktok_work_stats'),
    'flatten_tiktok_comments': ('extract', 'flatten_tiktok_comments'),
    'parse_tiktok_aweme': ('extract', 'parse_tiktok_aweme'),
    'parse_tiktok_app_context': ('extract', 'parse_tiktok_app_context'),
    'parse_tiktok_comment': ('extract', 'parse_tiktok_comment'),
    'parse_tiktok_user': ('extract', 'parse_tiktok_user'),
    'parse_tiktok_user_detail': ('extract', 'parse_tiktok_user_detail'),
    'tiktok_display_text': ('extract', 'tiktok_display_text'),
    'API_CONTRACTS': ('protocol', 'API_CONTRACTS'),
    'SIGNATURE_FIELDS': ('protocol', 'SIGNATURE_FIELDS'),
    'classify_tiktok_api': ('protocol', 'classify_tiktok_api'),
    'protocol_summary': ('protocol', 'protocol_summary'),
    'signed_request_evidence': ('protocol', 'signed_request_evidence'),
    'TikTokNativeClient': ('client', 'TikTokNativeClient'),
    'TikTokNativeResult': ('client', 'TikTokNativeResult'),
    'comment_pairs': ('protocol', 'comment_pairs'),
    'comment_reply_pairs': ('client', 'comment_reply_pairs'),
    'native_protocol_summary': ('client', 'native_protocol_summary'),
    'search_pairs': ('protocol', 'search_pairs'),
    'sign_tiktok_offline': ('offline_sign', 'sign'),
    'TIKTOK_STUDIO_CONTENT_URL': ('publish', 'MANAGE_URL'),
    'publish_tiktok': ('publish', 'publish_tiktok'),
}

__all__ = [
    'extract_tiktok_author_stats',
    'extract_tiktok_work_stats',
    'flatten_tiktok_comments',
    'parse_tiktok_aweme',
    'parse_tiktok_app_context',
    'parse_tiktok_comment',
    'parse_tiktok_user',
    'parse_tiktok_user_detail',
    'tiktok_display_text',
    'API_CONTRACTS',
    'SIGNATURE_FIELDS',
    'classify_tiktok_api',
    'protocol_summary',
    'signed_request_evidence',
    'TikTokNativeClient',
    'TikTokNativeResult',
    'comment_pairs',
    'comment_reply_pairs',
    'native_protocol_summary',
    'search_pairs',
    'sign_tiktok_offline',
    'publish_tiktok',
    'TIKTOK_STUDIO_CONTENT_URL',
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
