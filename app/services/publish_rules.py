"""Local publishing capabilities shared by authoring, preflight and enqueue."""
from __future__ import annotations

VISIBILITIES = {
    "youtube": ("public", "unlisted", "private"),
    **dict.fromkeys(("xhs", "rednote", "bilibili"), ("public", "private")),
    **dict.fromkeys(("douyin", "kuaishou", "tiktok", "facebook"), ("public", "friends", "private")),
    **dict.fromkeys(("twitter", "instagram", "shipinhao"), ("public",)),
}


def uses_default_visibility(platform, options):
    if platform != "facebook":
        return len(VISIBILITIES.get(platform, ())) == 1
    fb = options.fb_options if options else {}
    return (str(fb.get("target_type") or "profile").strip().lower() != "profile"
            or bool(fb.get("page_id") or fb.get("group_url")))


def check_visibility(platform, visibility, options):
    if visibility not in VISIBILITIES.get(platform, ("public",)):
        raise ValueError(f"{platform} 不支持所选可见范围，请按平台单独选择")
    if not options:
        return
    # Adapter options must never silently override the user's visible choice.
    if platform == "youtube":
        nested = "private" if options.yt_options.get("publish_as_private") else options.yt_options.get("visibility")
    elif platform == "facebook":
        if uses_default_visibility(platform, options) and visibility != "public":
            raise ValueError("Facebook 仅个人动态支持单独设置可见范围，其他目标沿用平台设置")
        nested = options.fb_options.get("privacy")
        if nested in ("only_me", "self"):
            nested = "private"
    elif platform == "bilibili" and options.bili_options.get("is_only_self"):
        nested = "private"
    else:
        return
    if nested and nested != visibility:
        raise ValueError(f"{platform} 扩展参数与确认卡的可见范围冲突，请仅通过 visibility 设置")
