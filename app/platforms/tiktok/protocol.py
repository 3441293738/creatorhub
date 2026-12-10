"""TikTok Web API contracts and signature diagnostics.

TikTok changes its Web signer independently of CreatorHub.  The stable
integration boundary is therefore the authenticated browser page: the page
creates dynamic anti-bot parameters, while CreatorHub observes the signed
request and parses the JSON response.  This module intentionally records only
field presence/length/location; it never persists token or signature values.
CreatorHub also carries a pure-Python signer for read-only native API calls;
the authenticated page remains the compatibility fallback.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from typing import Mapping
from urllib.parse import parse_qsl, urlsplit

from .offline_sign import PAGE


SIGNATURE_FIELDS = ("msToken", "X-Bogus", "X-Gnarly", "X-Dynosaur")

API_CONTRACTS = (
    {
        "name": "video_search",
        "paths": ("/api/search/item/full/", "/api/search/general/preview/",
                  "/api/search/general/full/"),
        "method": "GET",
        "trigger": "打开 /search/video?q= 并滚动",
    },
    {
        "name": "user_search",
        "paths": ("/api/search/user/full/",),
        "method": "GET",
        "trigger": "打开 /search/user?q= 并滚动",
    },
    {
        "name": "profile_works",
        "paths": ("/api/post/item_list/", "/api/user/list/"),
        "method": "GET",
        "trigger": "打开 /@<unique_id> 并滚动",
    },
    {
        "name": "comment_list",
        "paths": ("/api/comment/list/",),
        "method": "GET",
        "trigger": "打开作品详情页",
    },
    {
        "name": "comment_reply_list",
        "paths": ("/api/comment/list/reply/",),
        "method": "GET",
        "trigger": "展开 View more replies",
    },
    {
        "name": "comment_publish",
        "paths": ("/api/comment/publish/", "/api/comment/create/"),
        "method": "POST",
        "trigger": "页面评论输入框提交",
    },
)


def classify_tiktok_api(url: str) -> str:
    path = urlsplit(str(url or "")).path.lower()
    for contract in API_CONTRACTS:
        if any(anchor.lower() in path for anchor in contract["paths"]):
            return str(contract["name"])
    return ""


def signed_request_evidence(url: str, headers: dict | None = None) -> dict:
    """Return non-secret evidence for one TikTok request."""
    raw_url = str(url or "")
    split = urlsplit(raw_url)
    query = {str(key).lower(): str(value) for key, value in parse_qsl(
        split.query, keep_blank_values=True)}
    normalized_headers = {
        str(key).lower(): str(value)
        for key, value in (headers or {}).items()
    }
    fields = {}
    for field in SIGNATURE_FIELDS:
        key = field.lower()
        value = query.get(key)
        location = "query"
        if value is None:
            value = normalized_headers.get(key)
            location = "header"
        fields[field] = {
            "present": value is not None,
            "location": location if value is not None else "",
            "length": len(value or ""),
        }
    return {
        "endpoint": classify_tiktok_api(raw_url),
        "path": split.path,
        "fields": fields,
        "signed": any(item["present"] for item in fields.values()),
    }


def protocol_summary() -> dict:
    return {
        "mode": "auto",
        "signer": "offline_python + page_runtime_fallback",
        "offline_algorithm": True,
        "signature_fields": list(SIGNATURE_FIELDS),
        "contracts": [dict(item) for item in API_CONTRACTS],
        "algorithm": {
            "input": "URL 查询、Cookie、UA、浏览器指纹、时间与页面 SDK 状态",
            "execution": "纯 Python 生成 X-Dynosaur/X-Gnarly；页面 SDK 保留兜底",
            "output": list(SIGNATURE_FIELDS),
            "replay_rule": "每次请求重新生成并使用本账号 msToken/UA/代理；签名 URL 禁止二次编码",
        },
    }


DEFAULT_TIKTOK_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_CN_DOMESTIC_TIMEZONES = frozenset({
    "Asia/Shanghai",
    "Asia/Chongqing",
    "Asia/Harbin",
    "Asia/Urumqi",
    "PRC",
})

_TZ_TO_GEO: dict[str, tuple[str, str, str]] = {
    "Asia/Singapore": ("SG", "en-SG", "en"),
    "Asia/Tokyo": ("JP", "ja-JP", "ja"),
    "Asia/Seoul": ("KR", "ko-KR", "ko"),
    "Europe/London": ("GB", "en-GB", "en"),
    "Asia/Hong_Kong": ("HK", "zh-Hant-HK", "zh-Hant"),
    "Asia/Taipei": ("TW", "zh-Hant-TW", "zh-Hant"),
    "Asia/Bangkok": ("TH", "th-TH", "th"),
    "Asia/Jakarta": ("ID", "id-ID", "id"),
    "Asia/Ho_Chi_Minh": ("VN", "vi-VN", "vi"),
    "Asia/Saigon": ("VN", "vi-VN", "vi"),
    "Asia/Kuala_Lumpur": ("MY", "ms-MY", "ms"),
    "Asia/Manila": ("PH", "en-PH", "en"),
    "Europe/Paris": ("FR", "fr-FR", "fr"),
    "Europe/Berlin": ("DE", "de-DE", "de"),
    "Europe/Madrid": ("ES", "es-ES", "es"),
    "Europe/Rome": ("IT", "it-IT", "it"),
    "Australia/Sydney": ("AU", "en-AU", "en"),
    "Australia/Melbourne": ("AU", "en-AU", "en"),
    "America/Toronto": ("CA", "en-CA", "en"),
    "America/Vancouver": ("CA", "en-CA", "en"),
    "America/Sao_Paulo": ("BR", "pt-BR", "pt"),
    "America/Mexico_City": ("MX", "es-MX", "es"),
    "America/Bogota": ("CO", "es-CO", "es"),
    "America/Lima": ("PE", "es-PE", "es"),
    "America/Argentina/Buenos_Aires": ("AR", "es-AR", "es"),
    "America/Santiago": ("CL", "es-CL", "es"),
    "Europe/Amsterdam": ("NL", "nl-NL", "nl"),
    "Europe/Zurich": ("CH", "de-CH", "de"),
    "Europe/Stockholm": ("SE", "sv-SE", "sv"),
    "Europe/Warsaw": ("PL", "pl-PL", "pl"),
    "Asia/Dubai": ("AE", "ar-AE", "ar"),
    "Pacific/Auckland": ("NZ", "en-NZ", "en"),
}

_REGION_DEFAULTS: dict[str, tuple[str, str, str]] = {
    "US": ("America/New_York", "en-US", "en"),
    "SG": ("Asia/Singapore", "en-SG", "en"),
    "JP": ("Asia/Tokyo", "ja-JP", "ja"),
    "KR": ("Asia/Seoul", "ko-KR", "ko"),
    "GB": ("Europe/London", "en-GB", "en"),
    "HK": ("Asia/Hong_Kong", "zh-Hant-HK", "zh-Hant"),
    "TW": ("Asia/Taipei", "zh-Hant-TW", "zh-Hant"),
    "TH": ("Asia/Bangkok", "th-TH", "th"),
    "ID": ("Asia/Jakarta", "id-ID", "id"),
    "VN": ("Asia/Ho_Chi_Minh", "vi-VN", "vi"),
    "MY": ("Asia/Kuala_Lumpur", "ms-MY", "ms"),
    "PH": ("Asia/Manila", "en-PH", "en"),
    "FR": ("Europe/Paris", "fr-FR", "fr"),
    "DE": ("Europe/Berlin", "de-DE", "de"),
    "ES": ("Europe/Madrid", "es-ES", "es"),
    "IT": ("Europe/Rome", "it-IT", "it"),
    "AU": ("Australia/Sydney", "en-AU", "en"),
    "CA": ("America/Toronto", "en-CA", "en"),
    "BR": ("America/Sao_Paulo", "pt-BR", "pt"),
    "MX": ("America/Mexico_City", "es-MX", "es"),
}


def _normalize_tiktok_geo(
    locale: str = "en-US",
    timezone: str = "America/New_York",
    region: str = "US",
) -> tuple[str, str, str, str]:
    """Align ``(locale, timezone, region, app_language)`` coherently for overseas TikTok Web."""
    loc = str(locale or "").strip().replace("_", "-") or "en-US"
    tz = str(timezone or "").strip() or "America/New_York"
    reg = str(region or "").strip().upper()

    is_cn_tz = tz in _CN_DOMESTIC_TIMEZONES
    is_cn_loc = loc.lower().startswith("zh-cn") or loc.lower() == "zh"

    if reg in {"", "US", "CN"}:
        if tz in _TZ_TO_GEO:
            reg = _TZ_TO_GEO[tz][0]
        elif not is_cn_tz and not tz.startswith(("America/", "US/", "Pacific/Honolulu")):
            parts = loc.split("-")
            if len(parts) >= 2 and len(parts[-1]) == 2 and parts[-1].isalpha():
                cand_reg = parts[-1].upper()
                if cand_reg != "CN":
                    reg = cand_reg
        if reg in {"", "CN"}:
            reg = "US"

    def_tz, def_loc, def_lang = _REGION_DEFAULTS.get(
        reg, ("America/New_York", "en-US", "en")
    )
    if is_cn_tz:
        tz = def_tz
    if is_cn_loc:
        loc = def_loc

    loc_low = loc.lower()
    if loc_low.startswith(("zh-tw", "zh-hk", "zh-hant")):
        app_lang = "zh-Hant"
    elif loc_low.startswith("zh"):
        app_lang = "zh-Hans"
    else:
        app_lang = loc.split("-", 1)[0].lower() or def_lang
    return loc, tz, reg, app_lang


def _cookie_map(storage_state: str | Mapping | None) -> dict[str, str]:
    if isinstance(storage_state, str):
        try:
            storage_state = json.loads(storage_state or "{}")
        except (TypeError, ValueError):
            storage_state = {}
    if not isinstance(storage_state, Mapping):
        return {}
    now = time.time()
    best: dict[str, tuple[tuple[int, int, float, int], str]] = {}
    for idx, cookie in enumerate(storage_state.get("cookies", []) or []):
        if not isinstance(cookie, Mapping):
            continue
        domain = str(cookie.get("domain") or "").lstrip(".").lower()
        if domain and not (domain == "tiktok.com" or domain.endswith(".tiktok.com")):
            continue
        name = str(cookie.get("name") or "").strip()
        value = str(cookie.get("value") or "")
        if not name:
            continue
        raw_exp = cookie.get("expires")
        exp_rank = float("inf")
        if raw_exp is not None:
            try:
                exp = float(raw_exp)
                if exp > 0:
                    if exp <= now:
                        continue
                    exp_rank = exp
            except (TypeError, ValueError):
                pass
        # Prefer exact host www.tiktok.com over wildcard .tiktok.com, non-empty values,
        # longer expiry, and later entries in the jar to avoid stale msToken duplicates.
        priority = (
            1 if domain == "www.tiktok.com" else 0,
            1 if value else 0,
            exp_rank,
            idx,
        )
        prev = best.get(name)
        if prev is None or priority >= prev[0]:
            best[name] = (priority, value)
    return {name: val for name, (_prio, val) in best.items()}


def _app_version(user_agent: str) -> str:
    matched = re.search(r"Mozilla/([\d.]+) \(([^;)]+)", user_agent or "")
    if not matched:
        return "5.0 (Windows)"
    return f"{matched.group(1)} ({matched.group(2).split()[0]})"


def _os_name(user_agent: str) -> str:
    value = user_agent or ""
    low = value.lower()
    if "mac os" in low or "macintosh" in low:
        return "mac"
    if "linux" in low and "android" not in low:
        return "linux"
    return "windows"


def _browser_platform(os_val: str) -> str:
    if os_val == "mac":
        return "MacIntel"
    if os_val == "linux":
        return "Linux x86_64"
    return "Win32"


def _sec_ch_platform(os_val: str) -> str:
    if os_val == "mac":
        return '"macOS"'
    if os_val == "linux":
        return '"Linux"'
    return '"Windows"'


def _page_from_referer(referer: str) -> str:
    try:
        parsed = urlsplit(str(referer or "").strip())
        host = (parsed.hostname or "").strip()
        if host:
            path = parsed.path or "/"
            return f"{host}{path}"
    except Exception:
        pass
    return PAGE


def _device_id(seed: str) -> str:
    source = random.Random(f"tiktok-device:{seed}")
    return str(source.randint(1, 9)) + "".join(
        str(source.randint(0, 9)) for _ in range(18)
    )


def _derive_tiktok_account_seed(
    account_seed: str,
    device_seed: str,
    cookies: Mapping[str, str],
    user_agent: str,
    proxy: str | None,
) -> str:
    explicit = str(account_seed or "").strip()
    if explicit:
        return explicit
    if device_seed and str(device_seed).strip() not in {"", "creatorhub"}:
        return str(device_seed).strip()
    material = (
        cookies.get("sessionid")
        or cookies.get("sessionid_ss")
        or cookies.get("ttwid")
        or cookies.get("msToken")
        or f"{user_agent}|{proxy or 'direct'}"
    )
    return hashlib.sha256(f"tiktok-acct-seed|{material}".encode("utf-8")).hexdigest()[:32]


def search_pairs(
    keyword: str, *, count: int, offset: int = 0, user_agent: str,
    locale: str = "en-US", timezone: str = "America/New_York",
    viewport: tuple[int, int] = (1920, 1080), region: str = "US",
    device_seed: str = "creatorhub",
) -> list[tuple[str, str]]:
    norm_locale, norm_tz, norm_region, language = _normalize_tiktok_geo(
        locale, timezone, region
    )
    os_val = _os_name(user_agent)
    width, height = viewport
    values = {
        "aid": "1988",
        "app_language": language,
        "app_name": "tiktok_web",
        "browser_language": norm_locale,
        "browser_name": "Mozilla",
        "browser_online": "true",
        "browser_platform": _browser_platform(os_val),
        "browser_version": _app_version(user_agent),
        "channel": "tiktok_web",
        "cookie_enabled": "true",
        "device_id": _device_id(device_seed),
        "device_platform": "web_pc",
        "focus_state": "true",
        "from_page": "search",
        "history_len": "4",
        "is_fullscreen": "false",
        "is_page_visible": "true",
        "language": language,
        "os": os_val,
        "priority_region": norm_region,
        "referer": "",
        "region": norm_region,
        "root_referer": "https://www.tiktok.com/",
        "screen_height": str(height or 1080),
        "screen_width": str(width or 1920),
        "tz_name": norm_tz,
        "webcast_language": language,
        "keyword": str(keyword or "").strip(),
        "offset": str(max(0, int(offset))),
        "count": str(max(1, min(30, int(count)))),
        "search_source": "normal_search",
    }
    if not values["keyword"]:
        raise ValueError("TikTok 搜索关键词不能为空")
    return list(values.items())


def comment_pairs(
    aweme_id: str, *, cursor: str | int = "0", count: int = 20,
    user_agent: str, locale: str = "en-US",
    timezone: str = "America/New_York",
    viewport: tuple[int, int] = (1920, 1080), region: str = "US",
    device_seed: str = "creatorhub",
) -> list[tuple[str, str]]:
    _, _, norm_region, _ = _normalize_tiktok_geo(locale, timezone, region)
    pairs = search_pairs(
        "x", count=1, user_agent=user_agent, locale=locale,
        timezone=timezone, viewport=viewport, region=norm_region,
        device_seed=device_seed,
    )
    output = [
        (key, "video" if key == "from_page" else value)
        for key, value in pairs
        if key not in {"keyword", "offset", "search_source"}
    ]
    output.extend((
        ("aweme_id", str(aweme_id)),
        ("cursor", str(cursor or "0")),
        ("count", str(max(1, min(50, int(count))))),
        ("current_region", norm_region),
    ))
    return output


def comment_reply_pairs(
    item_id: str, comment_id: str, *, cursor: str | int = "0",
    count: int = 20, user_agent: str, locale: str = "en-US",
    timezone: str = "America/New_York",
    viewport: tuple[int, int] = (1920, 1080), region: str = "US",
    device_seed: str = "creatorhub",
) -> list[tuple[str, str]]:
    pairs = comment_pairs(
        item_id, cursor=cursor, count=count, user_agent=user_agent,
        locale=locale, timezone=timezone, viewport=viewport,
        region=region, device_seed=device_seed,
    )
    tail = dict(pairs)
    output = [
        (key, value) for key, value in pairs
        if key not in {"aweme_id", "cursor", "count", "current_region"}
    ]
    output.extend((
        ("item_id", str(item_id)),
        ("comment_id", str(comment_id)),
        ("cursor", tail["cursor"]),
        ("count", tail["count"]),
        ("current_region", tail["current_region"]),
    ))
    return output


def profile_works_pairs(
    sec_uid: str, *, cursor: str | int = "0", count: int = 30,
    user_agent: str, locale: str = "en-US",
    timezone: str = "America/New_York",
    viewport: tuple[int, int] = (1920, 1080), region: str = "US",
    device_seed: str = "creatorhub",
) -> list[tuple[str, str]]:
    _, _, norm_region, _ = _normalize_tiktok_geo(locale, timezone, region)
    pairs = search_pairs(
        "x", count=1, user_agent=user_agent, locale=locale,
        timezone=timezone, viewport=viewport, region=norm_region,
        device_seed=device_seed,
    )
    output = [
        (key, "user" if key == "from_page" else value)
        for key, value in pairs
        if key not in {"keyword", "offset", "search_source"}
    ]
    output.extend((
        ("secUid", str(sec_uid)),
        ("cursor", str(cursor or "0")),
        ("count", str(max(1, min(35, int(count))))),
        ("coverFormat", "2"),
    ))
    return output


def _is_tiktok_region_blocked_url(url: str) -> bool:
    """Detect TikTok geo-block redirect (e.g. ``https://www.tiktok.com/about?lang=en``)."""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if host and not (host == "tiktok.com" or host.endswith(".tiktok.com")):
        return False
    path = (parsed.path or "").rstrip("/").lower()
    return path == "/about"
