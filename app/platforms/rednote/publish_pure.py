from __future__ import annotations

from .domains import PUBLISH_URL

_VISIBILITY_LABEL_CANDIDATES: dict[str, tuple[str, ...]] = {
    "public": (
        "公开可见",
        "所有人可见",
        "公开",
        "公開可見",
        "所有人可見",
        "Public",
        "Everyone",
        "Visible to everyone",
    ),
    "private": (
        "仅自己可见",
        "私密",
        "僅自己可見",
        "仅自己",
        "Only me",
        "Private",
        "Only visible to me",
        "Self only",
    ),
    "friends": (
        "仅互关好友可见",
        "互关好友可见",
        "好友可见",
        "僅互關好友可見",
        "Friends",
        "Mutual followers",
        "Friends only",
        "Followers you follow back",
    ),
}
_ALL_VISIBILITY_LABELS: frozenset[str] = frozenset(
    lbl.lower() for group in _VISIBILITY_LABEL_CANDIDATES.values() for lbl in group
)
_VISIBILITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "public": ("公开", "所有人", "公開", "public", "everyone"),
    "private": ("自己", "私密", "only me", "private", "only visible to me", "self only"),
    "friends": ("好友", "互关", "互關", "friend", "mutual"),
}


def _publish_url(media_type: str) -> str:
    target = "video" if str(media_type or "").lower() == "video" else "image"
    return f"{PUBLISH_URL}&from=tab_switch&target={target}"


def _matches_visibility_group(text: str, vis_key: str) -> bool:
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return False
    low = cleaned.lower()
    desired_labels = _VISIBILITY_LABEL_CANDIDATES.get(
        vis_key, _VISIBILITY_LABEL_CANDIDATES["public"]
    )
    if any(low == lbl.lower() or low.startswith(lbl.lower() + " ") for lbl in desired_labels):
        return True
    return any(kw in low for kw in _VISIBILITY_KEYWORDS.get(vis_key, ()))


def _looks_like_any_visibility_label(text: str) -> bool:
    cleaned = " ".join(str(text or "").split()).strip()
    if not cleaned:
        return False
    first_line = str(text or "").splitlines()[0].strip().lower()
    if cleaned.lower() in _ALL_VISIBILITY_LABELS or first_line in _ALL_VISIBILITY_LABELS:
        return True
    return any(_matches_visibility_group(cleaned, k) for k in ("public", "private", "friends"))


def _rednote_api_privacy_type(visibility: str) -> int:
    vis_map = {"public": 0, "private": 1}
    key = str(visibility or "public").strip().lower()
    if key not in vis_map:
        raise ValueError("海外小红书 API 发布可见性须为 public（公开）或 private（仅自己可见）")
    return vis_map[key]
