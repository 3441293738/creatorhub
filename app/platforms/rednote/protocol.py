"""小红书（Rednote）请求协议原语：Accept-Language 归一。"""
from __future__ import annotations


def _accept_language_for_locale(locale: str) -> str:
    loc = str(locale or "").strip()
    if not loc or loc.lower().startswith("zh-cn"):
        return "en-US,en;q=0.9,zh-CN;q=0.8"
    primary = loc.split("-", 1)[0]
    if primary and primary.lower() != loc.lower():
        return f"{loc},{primary};q=0.9,en;q=0.8"
    return f"{loc},en;q=0.9"
