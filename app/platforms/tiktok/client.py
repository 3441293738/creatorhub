"""Direct TikTok Web reads using CreatorHub's offline signer.

The signed query is passed to curl_cffi with ``quote=False`` and no ``params``
mapping. Any re-encoding after :func:`offline_sign.sign` invalidates X-Gnarly.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping
from urllib.parse import quote, urlsplit

from curl_cffi.requests import AsyncSession

from ...browser.manager import normalize_proxy
from ...netfp import curl_proxy_url, impersonate_for_ua
from .extract import (
    flatten_tiktok_comments,
    parse_tiktok_app_context,
    parse_tiktok_user_detail,
)
from .offline_sign import (
    BOGUS_VALUE,
    CALL_SEQUENCE_START,
    PAGE,
    SCM_VERSION,
    SDK_VERSION,
    pick_ms_token,
    sign,
)

_log = logging.getLogger("creatorhub.tiktok.api")

BASE = "https://www.tiktok.com"
SEARCH_ITEM_PATH = "/api/search/item/full/"
USER_POST_LIST_PATH = "/api/post/item_list/"
COMMENT_LIST_PATH = "/api/comment/list/"
COMMENT_REPLY_PATH = "/api/comment/list/reply/"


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


_HYDRATION_SCRIPT_RE = re.compile(
    r'<script[^>]+id=["\'](?:__UNIVERSAL_DATA_FOR_REHYDRATION__|SIGI_STATE)["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)


def _extract_user_detail_profile(html_text: str, unique_id: str = "") -> dict | None:
    """Extract normalized ``webapp.user-detail`` profile + stats from TikTok profile SSR HTML."""
    clean_uid = str(unique_id or "").strip().lstrip("@").lower()
    fallback: dict | None = None
    for match in _HYDRATION_SCRIPT_RE.finditer(str(html_text or "")):
        raw_json = (match.group(1) or "").strip()
        if not raw_json:
            continue
        try:
            payload = json.loads(raw_json)
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        scope = payload.get("__DEFAULT_SCOPE__")
        if not isinstance(scope, dict):
            continue
        detail = scope.get("webapp.user-detail")
        parsed = parse_tiktok_user_detail(detail or {})
        if not parsed:
            continue
        cand_uid = str(parsed.get("unique_id") or "").strip().lstrip("@").lower()
        if not clean_uid or not cand_uid or cand_uid == clean_uid:
            return parsed
        if fallback is None:
            fallback = parsed
    return fallback


def _extract_profile_hydration(html_text: str, unique_id: str = "") -> tuple[str, list[dict]]:
    """Extract creator ``secUid`` and any pre-hydrated video items from TikTok profile SSR HTML."""
    clean_uid = str(unique_id or "").strip().lstrip("@").lower()
    sec_uid = ""
    fallback_sec_uid = ""
    items: list[dict] = []
    seen_ids: set[str] = set()
    for match in _HYDRATION_SCRIPT_RE.finditer(str(html_text or "")):
        raw_json = (match.group(1) or "").strip()
        if not raw_json:
            continue
        try:
            payload = json.loads(raw_json)
        except Exception:
            continue
        if isinstance(payload, dict):
            scope = payload.get("__DEFAULT_SCOPE__")
            if isinstance(scope, dict):
                detail = scope.get("webapp.user-detail")
                if isinstance(detail, dict):
                    user = ((detail.get("userInfo") or {}).get("user") or {})
                    if isinstance(user, dict) and user.get("secUid"):
                        cand_uid = str(user.get("uniqueId") or "").strip().lower()
                        if not clean_uid or not cand_uid or cand_uid == clean_uid:
                            sec_uid = str(user["secUid"])
                        elif not fallback_sec_uid:
                            fallback_sec_uid = str(user["secUid"])
        if not sec_uid:
            stack = [payload]
            while stack:
                cur = stack.pop()
                if isinstance(cur, list):
                    stack.extend(cur)
                elif isinstance(cur, dict):
                    su = cur.get("secUid")
                    if isinstance(su, str) and su:
                        cand_uid = str(cur.get("uniqueId") or "").strip().lower()
                        if clean_uid and cand_uid == clean_uid:
                            sec_uid = su
                            break
                        if not fallback_sec_uid:
                            fallback_sec_uid = su
                    for child in cur.values():
                        if isinstance(child, (dict, list)):
                            stack.append(child)
        for row in _rows(payload):
            item = row.get("item") or row.get("aweme_info") or row.get("itemStruct") or row
            iid = str((item or {}).get("id") or (item or {}).get("aweme_id") or (item or {}).get("itemId") or "") if isinstance(item, dict) else ""
            if iid and iid not in seen_ids:
                seen_ids.add(iid)
                items.append(row)
    return (sec_uid or fallback_sec_uid), items


def _rows(payload) -> list[dict]:
    output: dict[str, dict] = {}
    stack = [payload]
    while stack:
        value = stack.pop()
        if isinstance(value, list):
            stack.extend(value)
            continue
        if not isinstance(value, dict):
            continue
        item = value.get("item") or value.get("aweme_info") \
            or value.get("itemStruct") or value
        if isinstance(item, dict):
            item_id = str(item.get("id") or item.get("aweme_id") or item.get("itemId") or "")
            author = item.get("author")
            if item_id and isinstance(author, dict):
                output.setdefault(item_id, value)
        stack.extend(child for child in value.values() if isinstance(child, (dict, list)))
    return list(output.values())


@dataclass
class TikTokNativeResult:
    items: list[dict] = field(default_factory=list)
    error: str = ""
    category: str = "success"
    http_status: int = 0
    body_length: int = 0
    tt_orcas_res: str = ""
    endpoint: str = SEARCH_ITEM_PATH
    signature_lengths: dict[str, int] = field(default_factory=dict)

    @property
    def compatible(self) -> bool:
        return self.category in {"success", "empty_valid"}


class TikTokNativeClient:
    def __init__(
        self, *, storage_state: str | Mapping | None, user_agent: str,
        proxy: str = "", locale: str = "en-US",
        timezone: str = "America/New_York", viewport: tuple[int, int] = (1920, 1080),
        region: str = "US", device_seed: str = "creatorhub", timeout: float = 30.0,
        account_seed: str = "",
    ):
        self.cookies = _cookie_map(storage_state)
        self._initial_cookies = dict(self.cookies)
        self._captured_set_cookies: list[tuple[str, str]] = []
        self._session: AsyncSession | None = None
        clean_ua = str(user_agent or "").replace("HeadlessChrome/", "Chrome/").strip()
        self.user_agent = clean_ua or DEFAULT_TIKTOK_UA
        self.proxy = curl_proxy_url(proxy) or None
        norm_locale, norm_tz, norm_region, norm_lang = _normalize_tiktok_geo(
            locale, timezone, region
        )
        self.locale = norm_locale
        self.timezone = norm_tz
        self.viewport = viewport
        self.region = norm_region
        self.app_language = norm_lang
        self.account_seed = _derive_tiktok_account_seed(
            account_seed, device_seed, self.cookies, self.user_agent, self.proxy
        )
        self.device_seed = (
            str(device_seed).strip()
            if (device_seed and str(device_seed).strip() not in {"", "creatorhub"})
            else self.account_seed
        )
        self.timeout = float(timeout)
        self.impersonate = impersonate_for_ua(self.user_agent)
        self._call_sequence: int = CALL_SEQUENCE_START

    @asynccontextmanager
    async def session_scope(self):
        """Reuse one curl_cffi AsyncSession (and HTTP/2 / SOCKS5 connection) across calls."""
        if self._session is not None:
            yield self
            return
        session = AsyncSession(
            impersonate=self.impersonate,
            trust_env=False,
        )
        self._session = session
        try:
            yield self
        finally:
            self._session = None
            try:
                await session.close()
            except Exception:
                pass

    @asynccontextmanager
    async def _ensure_session(self):
        if self._session is not None:
            yield self._session
            return
        async with self.session_scope():
            assert self._session is not None
            yield self._session

    def _sync_response_cookies(self, url: str, response: Any) -> None:
        """Capture Set-Cookie and x-ms-token updates so subsequent pages stay session-consistent."""
        try:
            from ...services.session_keepalive import extract_set_cookie_lines
            for line in extract_set_cookie_lines(response):
                self._captured_set_cookies.append((url, line))
        except Exception:
            pass
        try:
            resp_cookies = getattr(response, "cookies", None)
            if resp_cookies is not None:
                for ck_name, ck_val in resp_cookies.items():
                    name = str(ck_name or "").strip()
                    val = str(ck_val or "")
                    if name and val:
                        self.cookies[name] = val
        except Exception:
            pass
        try:
            headers = getattr(response, "headers", None) or {}
            for key, val in headers.items():
                if str(key).lower() == "x-ms-token":
                    tok = str(val or "").strip()
                    if tok:
                        self.cookies["msToken"] = tok
                    break
        except Exception:
            pass

    def export_refreshed_state(
        self,
        base_state: str | Mapping[str, Any] | None,
    ) -> tuple[dict | None, bool]:
        """Merge captured TikTok Set-Cookie / msToken refreshes into storage_state."""
        from ...services.session_keepalive import merge_set_cookies_into_state

        changed_kv = {
            k: v for k, v in self.cookies.items()
            if k and v and self._initial_cookies.get(k) != v
        }
        if not self._captured_set_cookies and not changed_kv:
            return None, False
        return merge_set_cookies_into_state(
            base_state,
            self._captured_set_cookies,
            platform="tiktok",
            url=f"{BASE}/",
            cookie_updates=changed_kv,
            default_ttl_seconds=180 * 86400,
            mirror_domains=(".tiktok.com", "www.tiktok.com"),
        )

    def _headers(self, *, referer: str = "") -> dict[str, str]:
        m = re.search(r"Chrome/(\d+)", self.user_agent)
        major = int(m.group(1)) if m else 131
        if "Edg/" in self.user_agent:
            brands = f'"Chromium";v="{major}", "Microsoft Edge";v="{major}", "Not?A_Brand";v="99"'
        else:
            brands = f'"Chromium";v="{major}", "Google Chrome";v="{major}", "Not?A_Brand";v="99"'
        platform = _sec_ch_platform(_os_name(self.user_agent))
        base_lang = self.locale.split("-", 1)[0].lower() or "en"
        accept_lang = (
            f"{self.locale},{base_lang};q=0.9,en;q=0.8"
            if base_lang != "en"
            else f"{self.locale},en;q=0.9"
        )
        out = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": accept_lang,
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "User-Agent": self.user_agent,
            "sec-ch-ua": brands,
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": platform,
        }
        if referer:
            out["Referer"] = referer
        return out

    def _html_headers(self, *, referer: str = "") -> dict[str, str]:
        base = self._headers(referer=referer)
        out = {
            **base,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin" if referer else "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        }
        if not referer:
            out.pop("Referer", None)
        return out

    async def _get_json(
        self, path: str, pairs: Iterable[tuple[str, str]], *, referer: str,
    ) -> tuple[TikTokNativeResult, object | None]:
        seq = self._call_sequence
        self._call_sequence = (self._call_sequence % 65535) + 1
        query, added = sign(
            pairs,
            self.user_agent,
            ms_token=pick_ms_token(self.cookies),
            sequence=seq,
            account_seed=self.account_seed,
            page=_page_from_referer(referer),
        )
        url = f"{BASE}{path}?{query}"
        headers = self._headers(referer=referer)
        result = TikTokNativeResult(signature_lengths={
            key: len(value) for key, value in added.items()
        }, endpoint=path)
        try:
            async with self._ensure_session() as session:
                response = await session.get(
                    url, quote=False, headers=headers, cookies=self.cookies,
                    proxy=self.proxy, timeout=self.timeout,
                    allow_redirects=False,
                )
        except Exception as exc:
            result.category = "network_failure"
            result.error = f"TikTok 离线接口网络失败: {exc}"
            _log.warning("TikTok 离线接口网络异常 path=%s err=%s", path, exc)
            return result, None
        self._sync_response_cookies(url, response)
        raw = bytes(response.content or b"")
        result.http_status = int(response.status_code or 0)
        result.body_length = len(raw)
        result.tt_orcas_res = str((response.headers or {}).get("tt_orcas_res") or "")
        location = str((response.headers or {}).get("location") or "").lower()
        if result.http_status in {301, 302, 303, 307, 308} and "login" in location:
            result.category = "auth_failure"
            result.error = "logged_out:TikTok 离线接口登录态已失效，请重新登录"
            return result, None
        if result.http_status == 401:
            result.category = "auth_failure"
            result.error = "logged_out:TikTok 离线接口鉴权失败(HTTP 401)"
            return result, None
        if result.http_status == 403:
            result.category = "waf_blocked"
            result.error = "TikTok 离线接口被风控拦截: HTTP 403"
            _log.warning("TikTok 离线接口返回 HTTP 403 path=%s body_len=%d", path, len(raw))
            return result, None
        if result.http_status == 429:
            result.category = "rate_limited"
            result.error = "TikTok 离线接口触发限流: HTTP 429"
            _log.warning("TikTok 离线接口返回 HTTP 429 path=%s", path)
            return result, None
        if result.http_status != 200:
            result.category = "http_failure"
            result.error = f"TikTok 离线接口失败: HTTP {result.http_status}"
            _log.warning("TikTok 离线接口非 200 path=%s status=%d", path, result.http_status)
            return result, None
        if not raw:
            result.category = "signature_rejection" if result.tt_orcas_res else "empty_invalid"
            result.error = ("TikTok 离线签名/环境被拒绝" if result.tt_orcas_res
                            else "TikTok 离线接口返回空响应")
            _log.warning(
                "TikTok 离线接口空响应 path=%s tt_orcas_res=%s",
                path, result.tt_orcas_res or "-",
            )
            return result, None
        try:
            payload = response.json()
        except Exception:
            text = raw[:2000].decode("utf-8", "ignore").lower()
            if any(word in text for word in ("captcha", "verify to continue", "security verification")):
                result.category = "verification_required"
                result.error = "TikTok 离线接口要求安全验证"
            else:
                result.category = "invalid_json"
                result.error = "TikTok 离线接口返回非 JSON 数据"
            return result, None
        status_code = payload.get("status_code", payload.get("statusCode")) if isinstance(payload, dict) else None
        if status_code not in (None, 0, "0"):
            result.category = "api_rejection"
            result.error = f"TikTok 离线接口业务拒绝: {status_code}"
            return result, payload
        return result, payload

    async def self_profile(self) -> tuple[dict | None, TikTokNativeResult]:
        """Read authenticated TikTok profile from home SSR ``webapp.app-context``
        and best-effort enrich follower/video/heart totals from ``/@<unique_id>``."""
        home_url = f"{BASE}/"
        html_headers = self._html_headers(referer="")
        async with self._ensure_session() as session:
            try:
                resp = await session.get(
                    home_url,
                    headers=html_headers,
                    cookies=self.cookies,
                    proxy=self.proxy,
                    timeout=self.timeout,
                    allow_redirects=True,
                )
            except Exception as exc:
                _log.warning("TikTok 离线首页请求异常 err=%s", exc)
                return None, TikTokNativeResult(
                    category="network_failure",
                    error=f"TikTok 离线首页请求失败: {exc}",
                    endpoint="/",
                )
            final_url = str(getattr(resp, "url", "") or "")
            self._sync_response_cookies(final_url or home_url, resp)
            status = int(getattr(resp, "status_code", 0) or 0)
            html_text = resp.text or ""
            low_url = final_url.lower()
            if "/login" in low_url or "login?" in low_url or status == 401:
                return None, TikTokNativeResult(
                    category="auth_failure",
                    error="logged_out:TikTok 离线首页登录态已失效，请重新登录",
                    http_status=status,
                    body_length=len(html_text),
                    endpoint="/",
                )
            if _is_tiktok_region_blocked_url(final_url):
                return None, TikTokNativeResult(
                    category="region_blocked",
                    error="region_blocked:TikTok 当前出口地区不支持访问(已跳转 /about)，请更换支持地区的代理节点",
                    http_status=status,
                    body_length=len(html_text),
                    endpoint="/",
                )
            if status == 403:
                _log.warning("TikTok 离线首页返回 HTTP 403 body_len=%d", len(html_text))
                return None, TikTokNativeResult(
                    category="waf_blocked",
                    error="TikTok 离线首页被风控拦截: HTTP 403",
                    http_status=status,
                    body_length=len(html_text),
                    endpoint="/",
                )
            if status == 429:
                _log.warning("TikTok 离线首页返回 HTTP 429")
                return None, TikTokNativeResult(
                    category="rate_limited",
                    error="TikTok 离线首页触发限流: HTTP 429",
                    http_status=status,
                    body_length=len(html_text),
                    endpoint="/",
                )
            if status != 200:
                _log.warning("TikTok 离线首页返回 HTTP %d", status)
                return None, TikTokNativeResult(
                    category="http_failure",
                    error=f"TikTok 离线首页请求失败: HTTP {status}",
                    http_status=status,
                    body_length=len(html_text),
                    endpoint="/",
                )
            low_head = html_text[:4000].lower()
            if any(tok in low_head for tok in ("verify to continue", "security verification", "tt-captcha")):
                return None, TikTokNativeResult(
                    category="verification_required",
                    error="TikTok 离线首页要求安全验证",
                    http_status=200,
                    body_length=len(html_text),
                    endpoint="/",
                )
            profile: dict | None = None
            for match in _HYDRATION_SCRIPT_RE.finditer(html_text):
                raw_json = (match.group(1) or "").strip()
                if not raw_json:
                    continue
                try:
                    payload = json.loads(raw_json)
                except Exception:
                    continue
                if not isinstance(payload, dict):
                    continue
                scope = payload.get("__DEFAULT_SCOPE__")
                app_ctx = scope.get("webapp.app-context") if isinstance(scope, dict) else None
                parsed = parse_tiktok_app_context(app_ctx or {})
                if parsed:
                    profile = parsed
                    break
            if not profile:
                return None, TikTokNativeResult(
                    category="empty_invalid",
                    error="TikTok 离线首页未解析到登录账号资料",
                    http_status=200,
                    body_length=len(html_text),
                    endpoint="/",
                )
            if not profile.get("has_stats") and profile.get("unique_id"):
                clean_uid = str(profile["unique_id"]).strip().lstrip("@")
                detail_url = f"{BASE}/@{quote(clean_uid, safe='._-')}"
                try:
                    d_resp = await session.get(
                        detail_url,
                        headers=self._html_headers(referer=home_url),
                        cookies=self.cookies,
                        proxy=self.proxy,
                        timeout=self.timeout,
                        allow_redirects=True,
                    )
                    d_final = str(getattr(d_resp, "url", "") or "")
                    self._sync_response_cookies(d_final or detail_url, d_resp)
                    if int(getattr(d_resp, "status_code", 0) or 0) == 200:
                        detail = _extract_user_detail_profile(d_resp.text or "", clean_uid)
                        if detail:
                            for field in ("uid", "sec_uid", "unique_id", "nickname", "avatar", "signature"):
                                if not profile.get(field) and detail.get(field):
                                    profile[field] = detail[field]
                            if detail.get("has_stats"):
                                profile["follower_count"] = int(detail.get("follower_count") or 0)
                                profile["following_count"] = int(detail.get("following_count") or 0)
                                profile["video_count"] = int(detail.get("video_count") or 0)
                                profile["total_favorited"] = int(detail.get("total_favorited") or 0)
                                profile["has_stats"] = True
                except Exception as exc:
                    _log.debug("TikTok 离线个人页粉丝数据补齐失败 uid=%s err=%s", clean_uid, exc)
            return profile, TikTokNativeResult(
                category="success",
                http_status=200,
                body_length=len(html_text),
                endpoint="/",
            )

    async def search(self, keyword: str, *, count: int = 20, offset: int = 0) -> TikTokNativeResult:
        pairs = search_pairs(
            keyword, count=count, offset=offset, user_agent=self.user_agent,
            locale=self.locale, timezone=self.timezone, viewport=self.viewport,
            region=self.region, device_seed=self.device_seed,
        )
        # curl_cffi headers are byte strings. A raw CJK keyword reaches its
        # latin-1 encoder and fails before the request is sent, which made auto
        # mode incorrectly open the browser. Browsers encode it in the URL.
        referer = f"{BASE}/search/video?q={quote(str(keyword), safe='')}"
        result, payload = await self._get_json(
            SEARCH_ITEM_PATH, pairs, referer=referer)
        if payload is None or not result.compatible:
            return result
        result.items = _rows(payload)[:max(1, int(count))]
        if not result.items:
            result.category = "empty_valid"
        return result

    async def profile_works(
        self,
        unique_id: str,
        *,
        sec_uid: str = "",
        max_results: int = 100,
        max_pages: int = 12,
        known_ids: set[str] | None = None,
        stop_before: int = 0,
        min_pages: int = 2,
    ) -> TikTokNativeResult:
        """Fetch creator profile works via optional direct ``sec_uid`` or SSR discovery + signed ``/api/post/item_list/``."""
        clean_uid = str(unique_id or "").strip().lstrip("@")
        known_sec_uid = str(sec_uid or "").strip()
        if not clean_uid and not known_sec_uid:
            return TikTokNativeResult(
                category="empty_invalid",
                error="missing_uid:TikTok 缺少创作者 unique_id",
                endpoint=USER_POST_LIST_PATH,
            )
        known = set(known_ids or ())
        referer = f"{BASE}/@{quote(clean_uid, safe='._-')}" if clean_uid else f"{BASE}/"

        async with self._ensure_session() as session:
            resolved_sec_uid = known_sec_uid
            hydrated_items: list[dict] = []
            html_len = 0
            if not resolved_sec_uid:
                html_headers = self._html_headers(referer=f"{BASE}/")
                try:
                    resp = await session.get(
                        referer,
                        headers=html_headers,
                        cookies=self.cookies,
                        proxy=self.proxy,
                        timeout=self.timeout,
                        allow_redirects=True,
                    )
                except Exception as exc:
                    _log.warning("TikTok 离线主页请求异常 uid=%s err=%s", clean_uid, exc)
                    return TikTokNativeResult(
                        category="network_failure",
                        error=f"TikTok 离线主页请求失败: {exc}",
                        endpoint=USER_POST_LIST_PATH,
                    )
                final_url = str(getattr(resp, "url", "") or "")
                self._sync_response_cookies(final_url or referer, resp)
                html_text = resp.text or ""
                html_len = len(html_text)
                status = int(getattr(resp, "status_code", 0) or 0)
                if "/login" in final_url.lower() or status == 401:
                    return TikTokNativeResult(
                        category="auth_failure",
                        error="logged_out:TikTok 离线主页登录态已失效，请重新登录",
                        http_status=status,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                if _is_tiktok_region_blocked_url(final_url):
                    return TikTokNativeResult(
                        category="region_blocked",
                        error="region_blocked:TikTok 当前出口地区不支持访问(已跳转 /about)，请更换支持地区的代理节点",
                        http_status=status,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                if status == 403:
                    _log.warning("TikTok 离线主页返回 HTTP 403 uid=%s body_len=%d", clean_uid, html_len)
                    return TikTokNativeResult(
                        category="waf_blocked",
                        error="TikTok 离线主页被风控拦截: HTTP 403",
                        http_status=status,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                if status == 429:
                    _log.warning("TikTok 离线主页返回 HTTP 429 uid=%s", clean_uid)
                    return TikTokNativeResult(
                        category="rate_limited",
                        error="TikTok 离线主页触发限流: HTTP 429",
                        http_status=status,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                if status != 200:
                    _log.warning("TikTok 离线主页返回 HTTP %d uid=%s", status, clean_uid)
                    return TikTokNativeResult(
                        category="http_failure",
                        error=f"TikTok 离线主页请求失败: HTTP {status}",
                        http_status=status,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                low_head = html_text[:4000].lower()
                if any(tok in low_head for tok in ("verify to continue", "security verification", "tt-captcha")):
                    return TikTokNativeResult(
                        category="verification_required",
                        error="TikTok 离线主页要求安全验证",
                        http_status=200,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                resolved_sec_uid, hydrated_items = _extract_profile_hydration(html_text, clean_uid)

            collected: dict[str, dict] = {}

            def _item_id_and_ts(raw: dict) -> tuple[str, int]:
                item = raw.get("item") or raw.get("aweme_info") or raw.get("itemStruct") or raw
                if not isinstance(item, dict):
                    return "", 0
                iid = str(item.get("id") or item.get("aweme_id") or item.get("itemId") or "")
                try:
                    ts = int(item.get("createTime") or item.get("create_time") or 0)
                except (TypeError, ValueError):
                    ts = 0
                if ts > 10_000_000_000:
                    ts //= 1000
                return iid, ts

            for raw in hydrated_items:
                iid, _ = _item_id_and_ts(raw)
                if iid:
                    collected.setdefault(iid, raw)
            if not resolved_sec_uid:
                if collected:
                    out = list(collected.values())
                    return TikTokNativeResult(
                        items=(out[:max_results] if max_results else out),
                        category="success",
                        http_status=200,
                        body_length=html_len,
                        endpoint=USER_POST_LIST_PATH,
                    )
                return TikTokNativeResult(
                    category="empty_invalid",
                    error="TikTok 离线主页未解析到创作者 secUid",
                    http_status=200,
                    body_length=html_len,
                    endpoint=USER_POST_LIST_PATH,
                )

            from app.pacing import PagePacer
            pages_limit = max(1, min(100, int(max_pages or 1)))
            min_rounds = max(1, min(int(min_pages or 1), pages_limit))
            cursor = "0"
            total_bytes = 0
            final = TikTokNativeResult(endpoint=USER_POST_LIST_PATH)
            pacer = PagePacer(0.65)

            for page_idx in range(pages_limit):
                if max_results and len(collected) >= max_results:
                    break
                await pacer.step()
                pairs = profile_works_pairs(
                    resolved_sec_uid,
                    cursor=cursor,
                    count=30,
                    user_agent=self.user_agent,
                    locale=self.locale,
                    timezone=self.timezone,
                    viewport=self.viewport,
                    region=self.region,
                    device_seed=self.device_seed,
                )
                page, payload = await self._get_json(
                    USER_POST_LIST_PATH, pairs, referer=referer
                )
                total_bytes += page.body_length
                final = page
                if payload is None or not page.compatible:
                    if collected and page.category not in {"auth_failure", "verification_required"}:
                        out = list(collected.values())
                        page.items = out[:max_results] if max_results else out
                        page.body_length = total_bytes or html_len
                        return page
                    return page
                rows = _rows(payload)
                batch_ids: list[str] = []
                batch_times: list[int] = []
                for raw in rows:
                    iid, ts = _item_id_and_ts(raw)
                    if iid:
                        batch_ids.append(iid)
                        collected.setdefault(iid, raw)
                    if ts:
                        batch_times.append(ts)
                if page_idx + 1 >= min_rounds and batch_ids:
                    if known and all(iid in known for iid in batch_ids):
                        break
                    if stop_before and batch_times and all(ts < stop_before for ts in batch_times):
                        break
                has_more = bool(payload.get("hasMore")) if isinstance(payload, dict) else False
                next_cursor = str((payload.get("cursor") if isinstance(payload, dict) else "") or "")
                if not has_more or not next_cursor or next_cursor == cursor or not rows:
                    break
                cursor = next_cursor

            out = list(collected.values())
            final.items = out[:max_results] if max_results else out
            final.body_length = total_bytes or html_len
            if final.items:
                final.category = "success"
                final.error = ""
            elif final.compatible:
                final.category = "empty_valid"
            return final

    async def comments(
        self, aweme_id: str, *, count: int = 20,
        include_replies: bool = False, author_unique_id: str = "",
        target_url: str = "",
    ) -> TikTokNativeResult:
        limit = max(1, int(count))
        referer = str(target_url or "").strip() or (
            f"{BASE}/@{author_unique_id or 'user'}/video/{aweme_id}")
        collected: dict[str, dict] = {}
        cursor = "0"
        total_bytes = 0
        from app.pacing import PagePacer, jittered_sleep
        final = TikTokNativeResult(endpoint=COMMENT_LIST_PATH)
        pacer = PagePacer(0.65)
        async with self._ensure_session():
            for _ in range(max(1, min(20, (limit + 19) // 20 + 1))):
                await pacer.step()
                pairs = comment_pairs(
                    aweme_id, cursor=cursor, count=min(20, limit),
                    user_agent=self.user_agent, locale=self.locale,
                    timezone=self.timezone, viewport=self.viewport,
                    region=self.region, device_seed=self.device_seed,
                )
                page, payload = await self._get_json(
                    COMMENT_LIST_PATH, pairs, referer=referer)
                total_bytes += page.body_length
                final = page
                if payload is None or not page.compatible:
                    break
                roots = payload.get("comments") if isinstance(payload, dict) else []
                roots = roots if isinstance(roots, list) else []
                for raw in flatten_tiktok_comments(
                        roots, include_replies=include_replies):
                    cid = str(raw.get("cid") or raw.get("id") or raw.get("comment_id") or "")
                    if cid:
                        collected.setdefault(cid, raw)
                    if len(collected) >= limit:
                        break
                if include_replies and len(collected) < limit:
                    for root in roots:
                        parent_id = str(root.get("cid") or root.get("id") or "")
                        inline = root.get("reply_comment") or []
                        reply_total = int(root.get("reply_comment_total") or 0)
                        if not parent_id or reply_total <= len(inline):
                            continue
                        reply_cursor = "0"
                        for _reply_page in range(max(1, min(20, (reply_total + 19) // 20))):
                            await jittered_sleep(0.45, ratio=0.4, min_delay=0.15)
                            reply_pairs = comment_reply_pairs(
                                aweme_id, parent_id, cursor=reply_cursor,
                                count=min(20, limit - len(collected)),
                                user_agent=self.user_agent, locale=self.locale,
                                timezone=self.timezone, viewport=self.viewport,
                                region=self.region, device_seed=self.device_seed,
                            )
                            reply_result, reply_payload = await self._get_json(
                                COMMENT_REPLY_PATH, reply_pairs, referer=referer)
                            total_bytes += reply_result.body_length
                            if reply_payload is None or not reply_result.compatible:
                                final = reply_result
                                break
                            replies = reply_payload.get("comments") if isinstance(reply_payload, dict) else []
                            replies = replies if isinstance(replies, list) else []
                            for raw in replies:
                                value = dict(raw)
                                value.setdefault("reply_id", parent_id)
                                cid = str(value.get("cid") or value.get("id") or "")
                                if cid:
                                    collected.setdefault(cid, value)
                                if len(collected) >= limit:
                                    break
                            if len(collected) >= limit or not reply_payload.get("has_more"):
                                break
                            reply_cursor = str(reply_payload.get("cursor") or "")
                            if not reply_cursor:
                                break
                        if len(collected) >= limit:
                            break
                if len(collected) >= limit or not payload.get("has_more"):
                    break
                cursor = str(payload.get("cursor") or "")
                if not cursor:
                    break
        final.items = list(collected.values())[:limit]
        final.body_length = total_bytes
        if final.items:
            final.category = "success"
            final.error = ""
        elif final.compatible:
            final.category = "empty_valid"
        return final
def native_protocol_summary() -> dict:
    return {
        "mode": "native_api",
        "signer": "offline_python",
        "offline_algorithm": True,
        "sdk_version": SDK_VERSION,
        "scm_version": SCM_VERSION,
        "x_bogus": BOGUS_VALUE,
        "raw_query_required": True,
    }


__all__ = [
    "TikTokNativeClient", "TikTokNativeResult", "native_protocol_summary",
    "comment_pairs", "comment_reply_pairs", "search_pairs",
]
