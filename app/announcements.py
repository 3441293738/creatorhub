"""官方公告与使用注意事项数据加载、远程拉取（离线兜底）与已读状态持久化。"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.diagnostics import detect_app_version
from app.settings import get_setting, set_setting
from app.transcript.config import detect_system_proxy_url, resolve_httpx_proxy_kwargs

logger = logging.getLogger(__name__)

BUNDLED_ANNOUNCEMENTS_PATH = Path(__file__).resolve().parent / "announcements.json"
DEFAULT_REMOTE_ANNOUNCEMENTS_URL = "https://3441293738.github.io/creatorhub/announcements.json"
REMOTE_CACHE_TTL_SECONDS = 1800
REMOTE_CONNECT_TIMEOUT_SECONDS = 4.0
REMOTE_READ_TIMEOUT_SECONDS = 6.0
MAX_REMOTE_BYTES = 256 * 1024

SETTING_READ_STATE = "announcements_read_state"
SETTING_REMOTE_CACHE = "announcements_remote_cache"

_ALLOWED_CATEGORIES = {"notice", "update"}
_ALLOWED_SEVERITIES = {"info", "warning", "danger", "success"}
_ALLOWED_TONES = {"info", "warn", "danger", "success"}
_ALLOWED_TABS = {
    "overview", "media-hub", "accounts", "monitors",
    "collections", "comments", "danmaku", "hub", "publish",
    "autocomment", "queue", "share-download", "risk-control",
    "notifications", "settings", "tiktok-tools", "youtube-tools",
}
_ALLOWED_PLATFORMS = {
    "all", "douyin", "xhs", "rednote", "kuaishou", "shipinhao",
    "tiktok", "bilibili", "instagram", "twitter", "facebook", "youtube",
}
_ALLOWED_SECTIONS = {
    "accounts", "runtime", "proxies", "appearance", "downloads", "ai",
    "transcript", "engine", "douyin-cli", "channels", "diagnostics",
    "targets", "records", "rules", "tasks", "editor", "matrix", "published",
    "status", "webhooks",
}

_remote_lock: asyncio.Lock | None = None
_remote_state: dict[str, Any] = {
    "checked_at": 0.0,
    "fetched_at": 0.0,
    "payload": None,
    "error": "",
    "status": "idle",  # idle | synced | up_to_date | offline | disabled
}


def _get_lock() -> asyncio.Lock:
    global _remote_lock
    if _remote_lock is None:
        _remote_lock = asyncio.Lock()
    return _remote_lock


def is_remote_enabled() -> bool:
    raw = str(os.environ.get("CREATORHUB_ANNOUNCEMENTS_REMOTE", "1") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off", "disabled"}


def get_remote_announcements_url() -> str:
    raw = str(os.environ.get("CREATORHUB_ANNOUNCEMENTS_URL", "") or "").strip()
    candidate = raw or DEFAULT_REMOTE_ANNOUNCEMENTS_URL
    if _is_safe_fetch_url(candidate):
        return candidate
    return DEFAULT_REMOTE_ANNOUNCEMENTS_URL


def _normalize_host(host: str) -> str | None:
    """The host as httpx/IDNA will interpret it, or None if invalid.

    IDNA maps unicode dot separators (U+3002, U+FF0E, U+FF61) to ".",
    so https://127。0。0。1 connects to 127.0.0.1; classify the
    normalized form, not the spelling that appears in the URL.
    """
    try:
        host.encode("ascii")
        return host
    except UnicodeEncodeError:
        pass
    try:
        return host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return None


def _looks_like_ipv4(host: str) -> bool:
    """Whether a resolver would attempt to parse the host as IPv4.

    A numeric final label (decimal, or 0x-prefixed hex) marks the
    host as an IPv4 attempt; a hostname such as efface.de, whose
    labels merely look hex-ish, is not one.
    """
    last = host.rsplit(".", 1)[-1]
    return bool(re.fullmatch(r"0[xX][0-9a-fA-F]+|[0-9]+", last))


def _host_ip(host: str):
    """The IP a host literal denotes, including inet_aton spellings, else None."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    # 2130706433 / 0x7f000001 / 0177.0.0.1 all reach 127.0.0.1 through
    # inet_aton-style resolvers even though they are not dotted quads.
    if _looks_like_ipv4(host):
        try:
            return ipaddress.ip_address(socket.inet_aton(host))
        except OSError:
            return None
    return None


_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")


def _embedded_ipv4(ip) -> tuple:
    """IPv4 addresses an IPv6 literal denotes, if any.

    ipaddress reports the IPv4-compatible ::127.0.0.1 and the NAT64
    well-known prefix 64:ff9b::7f00:1 as global, but both denote
    the embedded IPv4 address, so it must be classified too.
    """
    if not isinstance(ip, ipaddress.IPv6Address):
        return ()
    embedded = []
    if ip.ipv4_mapped is not None:
        embedded.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        embedded.append(ip.sixtofour)
    if ip.teredo is not None:
        embedded.extend(ip.teredo)
    if ip in _NAT64_WELL_KNOWN or ip.packed[:12] == b"\x00" * 12:
        embedded.append(ipaddress.IPv4Address(ip.packed[12:]))
    return tuple(embedded)


def _is_safe_fetch_url(url: str, *, allow_loopback: bool = True) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.username or parts.password or parts.fragment:
        return False
    host = _normalize_host((parts.hostname or "").lower())
    if host is None:
        return False
    host = host.rstrip(".")
    if not host or parts.scheme not in {"http", "https"}:
        return False
    if "%" in host and ":" not in host:
        # Percent-encoded reg-names (%31%32%37.0.0.1) are decoded by
        # some resolvers/proxies and not others; refuse the ambiguity.
        # An IPv6 zone id ([fe80::1%25eth0]) is the only valid "%".
        return False
    ip = _host_ip(host)
    if ip is None and (":" in host or _looks_like_ipv4(host)):
        # A malformed IP literal, or a numeric host inet_aton cannot
        # parse (4294967297, 1.2.3.4.5): other resolvers may wrap or
        # reinterpret it, so do not treat it as an ordinary hostname.
        return False
    loopback = host == "localhost" or host.endswith(".localhost") or (
        ip is not None and ip.is_loopback)
    if loopback:
        # Only the explicitly configured first hop may point at this
        # machine (local development); a redirect never may, https or not.
        return allow_loopback
    if ip is not None and not ip.is_global:
        return False
    if ip is not None and any(
            not embedded.is_global for embedded in _embedded_ipv4(ip)):
        return False
    return parts.scheme == "https"


def _sanitize_external_link(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("label") or "").strip()[:60]
    url = str(raw.get("url") or "").strip()[:400]
    if not label or not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    return {"label": label, "url": url}


def _sanitize_action(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("label") or "").strip()[:40]
    tab = str(raw.get("tab") or "").strip().lower()
    if not label or tab not in _ALLOWED_TABS:
        return None
    action: dict[str, str] = {"label": label, "tab": tab}
    platform = str(raw.get("platform") or "").strip().lower()
    if platform in _ALLOWED_PLATFORMS:
        action["platform"] = platform
    section = str(raw.get("section") or "").strip().lower()
    if section in _ALLOWED_SECTIONS:
        action["section"] = section
    return action


def _sanitize_point(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:140]
    body = str(raw.get("body") or "").strip()[:1200]
    if not title and not body:
        return None
    tag = str(raw.get("tag") or "").strip()[:24]
    tone = str(raw.get("tone") or "info").strip().lower()
    if tone not in _ALLOWED_TONES:
        tone = "info"
    point: dict[str, Any] = {
        "tag": tag,
        "tone": tone,
        "title": title,
        "body": body,
    }
    action = _sanitize_action(raw.get("action"))
    if action:
        point["action"] = action
    return point


def normalize_announcements_payload(raw: Any) -> dict[str, Any] | None:
    """校验并规整公告载荷，拒绝结构异常或危险链接。"""
    if not isinstance(raw, dict):
        return None
    raw_items = raw.get("items")
    if not isinstance(raw_items, list):
        return None
    try:
        seq = max(0, int(raw.get("seq", 0)))
    except (TypeError, ValueError):
        seq = 0
    revision = str(raw.get("revision") or "").strip()[:64]
    updated_at = str(raw.get("updated_at") or "").strip()[:32]
    auto_popup = bool(raw.get("auto_popup", True))

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in raw_items[:50]:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or "").strip()[:80]
        title = str(entry.get("title") or "").strip()[:180]
        if not item_id or not title or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        category = str(entry.get("category") or "notice").strip().lower()
        if category not in _ALLOWED_CATEGORIES:
            category = "notice"
        severity = str(entry.get("severity") or ("warning" if category == "notice" else "info")).strip().lower()
        if severity not in _ALLOWED_SEVERITIES:
            severity = "info"
        points_raw = entry.get("points") if isinstance(entry.get("points"), list) else []
        points = [p for p in (_sanitize_point(x) for x in points_raw[:20]) if p]
        item: dict[str, Any] = {
            "id": item_id,
            "category": category,
            "severity": severity,
            "pinned": bool(entry.get("pinned", False)),
            "auto_popup": bool(entry.get("auto_popup", False)),
            "published_at": str(entry.get("published_at") or updated_at).strip()[:32],
            "version": str(entry.get("version") or "").strip()[:32],
            "badge": str(entry.get("badge") or "").strip()[:32],
            "title": title,
            "summary": str(entry.get("summary") or "").strip()[:500],
            "points": points,
        }
        action = _sanitize_action(entry.get("action"))
        if action:
            item["action"] = action
        link = _sanitize_external_link(entry.get("link"))
        if link:
            item["link"] = link
        items.append(item)

    if not items:
        return None
    if not revision:
        revision = f"seq-{seq}-{updated_at or 'local'}"
    return {
        "schema_version": 1,
        "seq": seq,
        "revision": revision,
        "updated_at": updated_at,
        "auto_popup": auto_popup,
        "items": items,
    }


def load_bundled_announcements() -> dict[str, Any]:
    """加载随版本内置的公告数据（保证完全离线可用）。"""
    try:
        raw = json.loads(BUNDLED_ANNOUNCEMENTS_PATH.read_text(encoding="utf-8"))
        normalized = normalize_announcements_payload(raw)
        if normalized:
            return normalized
    except Exception as exc:
        logger.warning("读取内置公告文件失败: %s", exc)
    return {
        "schema_version": 1,
        "seq": 1,
        "revision": "fallback",
        "updated_at": "",
        "auto_popup": False,
        "items": [],
    }


def _payload_rank(payload: dict[str, Any]) -> tuple[int, str]:
    try:
        seq = int(payload.get("seq", 0))
    except (TypeError, ValueError):
        seq = 0
    return (seq, str(payload.get("updated_at") or ""))


def _load_persisted_remote_cache() -> tuple[dict[str, Any] | None, float]:
    try:
        raw = get_setting(SETTING_REMOTE_CACHE, "")
        if not raw:
            return None, 0.0
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None, 0.0
        payload = normalize_announcements_payload(parsed.get("payload"))
        fetched_at = float(parsed.get("fetched_at") or 0.0)
        return payload, fetched_at
    except Exception:
        return None, 0.0


def _save_persisted_remote_cache(payload: dict[str, Any], fetched_at: float, url: str) -> None:
    try:
        set_setting(
            SETTING_REMOTE_CACHE,
            json.dumps(
                {"fetched_at": fetched_at, "url": url, "payload": payload},
                ensure_ascii=False,
            ),
        )
    except Exception as exc:
        logger.debug("写入公告远程缓存失败: %s", exc)


def get_read_state() -> dict[str, Any]:
    default = {
        "last_seen_seq": 0,
        "last_seen_revision": "",
        "read_ids": [],
        "updated_at": "",
    }
    try:
        raw = get_setting(SETTING_READ_STATE, "")
        if not raw:
            return default
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return default
        try:
            last_seen_seq = max(0, int(parsed.get("last_seen_seq", 0)))
        except (TypeError, ValueError):
            last_seen_seq = 0
        read_ids_raw = parsed.get("read_ids")
        read_ids = [
            str(x).strip()[:80]
            for x in (read_ids_raw if isinstance(read_ids_raw, list) else [])[:200]
            if str(x).strip()
        ]
        return {
            "last_seen_seq": last_seen_seq,
            "last_seen_revision": str(parsed.get("last_seen_revision") or "").strip()[:64],
            "read_ids": list(dict.fromkeys(read_ids)),
            "updated_at": str(parsed.get("updated_at") or "").strip()[:40],
        }
    except Exception:
        return default


def mark_announcements_read(
    *,
    seq: int | None = None,
    revision: str = "",
    read_ids: list[str] | None = None,
) -> dict[str, Any]:
    """记录用户已阅公告进度，跨端口和重启持久化。"""
    current = get_read_state()
    merged_ids = list(current["read_ids"])
    if read_ids:
        for item_id in read_ids[:200]:
            clean = str(item_id or "").strip()[:80]
            if clean and clean not in merged_ids:
                merged_ids.append(clean)
    merged_ids = merged_ids[-200:]
    next_seq = current["last_seen_seq"]
    if seq is not None:
        try:
            next_seq = max(next_seq, int(seq))
        except (TypeError, ValueError):
            pass
    next_revision = str(revision or "").strip()[:64] or current["last_seen_revision"]
    next_state = {
        "last_seen_seq": next_seq,
        "last_seen_revision": next_revision,
        "read_ids": merged_ids,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    try:
        set_setting(SETTING_READ_STATE, json.dumps(next_state, ensure_ascii=False))
    except Exception as exc:
        logger.warning("保存公告已读状态失败: %s", exc)
    return next_state


async def _download_remote_json(url: str) -> dict[str, Any]:
    """按「系统代理优先（如有）→ 直连回退」拉取远程公告 JSON，避免单路由阻塞。"""
    sys_proxy = detect_system_proxy_url()
    routes: list[tuple[str, str]] = [("system", "")] if sys_proxy else []
    routes.append(("direct", ""))
    last_exc: Exception | None = None

    headers = {
        "Accept": "application/json",
        # The payload is capped at 256 KiB; identity encoding keeps
        # that cap meaningful (see the content-encoding check below).
        "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
        "User-Agent": "CreatorHub-Announcements/1.0",
    }
    timeout = httpx.Timeout(
        timeout=REMOTE_READ_TIMEOUT_SECONDS,
        connect=REMOTE_CONNECT_TIMEOUT_SECONDS,
    )

    for mode, proxy_url in routes:
        kwargs = resolve_httpx_proxy_kwargs(proxy_mode=mode, proxy_url=proxy_url, target_url=url)
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, **kwargs) as client:
                current_url = url
                raw_bytes: bytes | None = None
                for hop in range(5):
                    if not _is_safe_fetch_url(current_url, allow_loopback=(hop == 0)):
                        raise ValueError("远程公告跳转地址不受支持")
                    async with client.stream("GET", current_url, headers=headers) as resp:
                        if resp.status_code in {301, 302, 303, 307, 308}:
                            loc = (resp.headers.get("location") or "").strip()
                            if not loc:
                                raise RuntimeError(f"HTTP {resp.status_code}")
                            current_url = str(resp.url.join(loc))
                            continue
                        if resp.status_code != 200:
                            raise RuntimeError(f"HTTP {resp.status_code}")
                        encoding = (
                            resp.headers.get("content-encoding") or "identity"
                        ).strip().lower()
                        if encoding != "identity":
                            # aiter_bytes decompresses a whole compressed
                            # chunk before yielding it, so one 64 KiB
                            # gzip chunk can materialize tens of MiB
                            # before the cap below ever runs. Refuse a
                            # compressed body instead of decoding it.
                            raise ValueError("远程公告响应编码不受支持")
                        # Stream with the cap enforced as bytes arrive:
                        # resp.content would download the whole body
                        # before the size check below could refuse it.
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in resp.aiter_raw(65536):
                            total += len(chunk)
                            if total > MAX_REMOTE_BYTES:
                                raise ValueError("远程公告文件体积超出上限")
                            chunks.append(chunk)
                        raw_bytes = b"".join(chunks)
                    break
                if raw_bytes is None:
                    raise RuntimeError("远程公告重定向次数过多")
                parsed = json.loads(raw_bytes.decode("utf-8-sig"))
                normalized = normalize_announcements_payload(parsed)
                if not normalized:
                    raise ValueError("远程公告格式校验未通过")
                return normalized
        except Exception as exc:
            last_exc = exc
            continue

    raise RuntimeError(str(last_exc or "无法连接远程公告源"))


async def refresh_remote_announcements(*, force: bool = False) -> dict[str, Any]:
    """尝试拉取远程公告并更新缓存；网络不可达时静默回退内置公告。"""
    if not is_remote_enabled():
        _remote_state["status"] = "disabled"
        _remote_state["error"] = ""
        return build_announcements_response()

    now = time.time()
    if not force and _remote_state["checked_at"] and (now - _remote_state["checked_at"]) < REMOTE_CACHE_TTL_SECONDS:
        return build_announcements_response()

    async with _get_lock():
        now = time.time()
        if not force and _remote_state["checked_at"] and (now - _remote_state["checked_at"]) < REMOTE_CACHE_TTL_SECONDS:
            return build_announcements_response()
        url = get_remote_announcements_url()
        _remote_state["checked_at"] = now
        try:
            payload = await _download_remote_json(url)
            _remote_state["payload"] = payload
            _remote_state["fetched_at"] = now
            _remote_state["error"] = ""
            bundled = load_bundled_announcements()
            _remote_state["status"] = "synced" if _payload_rank(payload) > _payload_rank(bundled) else "up_to_date"
            _save_persisted_remote_cache(payload, now, url)
        except Exception as exc:
            _remote_state["error"] = str(exc)[:180]
            _remote_state["status"] = "offline"
            logger.debug("拉取远程公告失败，回退内置公告: %s", exc)

    return build_announcements_response()


def _select_active_payload() -> tuple[dict[str, Any], str, float]:
    """选择最新版本公告：仅当远程版本严格高于内置版本时采用远程载荷。"""
    bundled = load_bundled_announcements()
    best = bundled
    source = "bundled"
    fetched_at = 0.0

    mem_payload = _remote_state.get("payload")
    if isinstance(mem_payload, dict) and _payload_rank(mem_payload) > _payload_rank(best):
        best = mem_payload
        source = "remote"
        fetched_at = float(_remote_state.get("fetched_at") or 0.0)
    else:
        cached_payload, cached_at = _load_persisted_remote_cache()
        if isinstance(cached_payload, dict) and _payload_rank(cached_payload) > _payload_rank(best):
            best = cached_payload
            source = "remote_cache"
            fetched_at = cached_at

    return best, source, fetched_at


def build_announcements_response() -> dict[str, Any]:
    """拼装供前端渲染的公告完整响应（含未读数与是否自动弹出）。"""
    payload, source, fetched_at = _select_active_payload()
    read_state = get_read_state()
    last_seen_seq = int(read_state.get("last_seen_seq") or 0)
    last_seen_revision = str(read_state.get("last_seen_revision") or "")
    read_id_set = set(read_state.get("read_ids") or [])

    current_seq = int(payload.get("seq") or 0)
    current_revision = str(payload.get("revision") or "")
    is_first_visit = last_seen_seq == 0 and not last_seen_revision
    is_new_revision = (
        is_first_visit
        or (current_seq > last_seen_seq)
        or (last_seen_seq == 0 and current_revision != last_seen_revision)
    )

    enriched_items: list[dict[str, Any]] = []
    unread_count = 0
    for item in payload.get("items") or []:
        item_id = item["id"]
        is_unread = (item_id not in read_id_set) or (is_new_revision and bool(item.get("auto_popup")))
        if is_unread:
            unread_count += 1
        enriched_items.append({**item, "unread": is_unread})

    should_auto_popup = bool(
        is_new_revision
        and payload.get("auto_popup", True)
        and enriched_items
    )

    return {
        "schema_version": 1,
        "seq": current_seq,
        "revision": current_revision,
        "updated_at": payload.get("updated_at") or "",
        "auto_popup": bool(payload.get("auto_popup", True)),
        "app_version": detect_app_version(),
        "source": source,
        "remote_enabled": is_remote_enabled(),
        "remote_status": _remote_state.get("status") or "idle",
        "remote_error": _remote_state.get("error") or "",
        "remote_checked_at": float(_remote_state.get("checked_at") or 0.0),
        "remote_fetched_at": fetched_at,
        "unread_count": unread_count,
        "should_auto_popup": should_auto_popup,
        "read_state": read_state,
        "items": enriched_items,
    }
