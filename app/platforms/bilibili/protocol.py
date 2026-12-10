"""哔哩哔哩协议层原语：Cookie 解析、账号种子/设备指纹派生与 Client Hints 构造。

这些函数只处理字典、字符串与哈希计算，不依赖 `curl_cffi`、浏览器或网络，
可在轻量测试环境中直接导入与断言。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any, Dict, Mapping, Optional

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _domain_is_bili(domain: Any) -> bool:
    if not isinstance(domain, str):
        return False
    if domain == "":
        return True
    clean = domain.lstrip(".").lower()
    return clean == "bilibili.com" or clean.endswith(".bilibili.com")


def cookie_map_from_state(storage_state: str | Mapping[str, Any] | None) -> Dict[str, str]:
    """从 Playwright `storage_state` JSON 或原始 Cookie 字符串提取有效 `.bilibili.com` Cookie。"""
    if storage_state is None:
        return {}
    if isinstance(storage_state, str):
        raw = storage_state.strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, Mapping):
                storage_state = parsed
            else:
                return {}
        else:
            out: Dict[str, str] = {}
            for part in raw.split(";"):
                seg = part.strip()
                if not seg or "=" not in seg:
                    continue
                k, _, v = seg.partition("=")
                k = k.strip()
                if k:
                    out[k] = v.strip()
            return out

    if not isinstance(storage_state, Mapping):
        return {}
    cookies = storage_state.get("cookies")
    if not isinstance(cookies, list):
        return {str(k): str(v) for k, v in storage_state.items() if k and v is not None}

    now = time.time()
    result: Dict[str, str] = {}
    for ck in cookies:
        if not isinstance(ck, Mapping):
            continue
        if not _domain_is_bili(ck.get("domain", "")):
            continue
        name = str(ck.get("name") or "").strip()
        value = str(ck.get("value") or "")
        if not name:
            continue
        expires = ck.get("expires")
        if expires is not None and not isinstance(expires, bool):
            try:
                exp = float(expires)
                if math.isfinite(exp) and exp > 0 and exp <= now:
                    continue
            except (TypeError, ValueError, OverflowError):
                pass
        result[name] = value
    return result


def cookie_str_from_state(storage_state: str | Mapping[str, Any] | None) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookie_map_from_state(storage_state).items())


def has_bili_login_cookies(storage_state: str | Mapping[str, Any] | None) -> bool:
    cks = cookie_map_from_state(storage_state)
    return bool(cks.get("SESSDATA") and cks.get("bili_jct"))


def _derive_bili_account_seed(
    account_seed: str,
    cookies: Mapping[str, str],
    user_agent: str,
    proxy: Optional[str],
) -> str:
    explicit = str(account_seed or "").strip()
    if explicit:
        return explicit
    material = (
        cookies.get("DedeUserID")
        or cookies.get("SESSDATA")
        or cookies.get("bili_jct")
        or f"{user_agent}|{proxy or 'direct'}"
    )
    return hashlib.sha256(f"bili-acct-seed|{material}".encode("utf-8")).hexdigest()[:32]


def _derive_bili_infoc_id(seed: str, purpose: str) -> str:
    """按账号种子确定性派生符合 B 站 Web 端格式的 `buvid3` / `_uuid`（`<UUIDv4-upper><5digits>infoc`）。"""
    digest = hashlib.sha256(f"bili-{purpose}|{seed}".encode("utf-8")).digest()
    b = bytearray(digest[:16])
    b[6] = (b[6] & 0x0F) | 0x40
    b[8] = (b[8] & 0x3F) | 0x80
    hx = bytes(b).hex().upper()
    uuid_str = f"{hx[0:8]}-{hx[8:12]}-{hx[12:16]}-{hx[16:20]}-{hx[20:32]}"
    tail = int.from_bytes(digest[16:20], "big") % 100000
    return f"{uuid_str}{tail:05d}infoc"


def _bili_client_hints(user_agent: str) -> Dict[str, str]:
    ua = str(user_agent or DEFAULT_UA)
    m = re.search(r"Chrome/(\d+)", ua)
    major = int(m.group(1)) if m else 131
    if "Edg/" in ua:
        brands = f'"Chromium";v="{major}", "Microsoft Edge";v="{major}", "Not?A_Brand";v="99"'
    else:
        brands = f'"Chromium";v="{major}", "Google Chrome";v="{major}", "Not?A_Brand";v="99"'
    platform = (
        '"macOS"'
        if ("Mac OS" in ua or "Macintosh" in ua)
        else '"Linux"'
        if ("Linux" in ua and "Android" not in ua)
        else '"Windows"'
    )
    return {
        "sec-ch-ua": brands,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": platform,
    }
