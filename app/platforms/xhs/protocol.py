"""小红书直连协议原语：Cookie 解析、X-S 公共参数构造与 UA/Client Hints 对齐。

纯字典/字符串/哈希计算，不依赖 curl_cffi 或浏览器，可在轻量测试环境直接断言。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any


_DEFAULT_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
)
_STANDARD_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_CUSTOM_B64 = "ZmserbBoHQtNP+wOcza/LpngG8yJq42KWYj0DSfdikx3VT16IlUAFM97hECvuRX5"
_CUSTOM_B64_TRANS = str.maketrans(_STANDARD_B64, _CUSTOM_B64)
_CUSTOM_B64_DEC = str.maketrans(_CUSTOM_B64, _STANDARD_B64)


def _grease_brand_for_major(major: int) -> str:
    """Return a realistic Chrome GREASE brand token aligned with the Chrome major."""
    table = (
        '"Not;A=Brand";v="99"',
        '"Not:A-Brand";v="24"',
        '"Not-A.Brand";v="99"',
        '"Not.A/Brand";v="8"',
        '"Not(A:Brand";v="99"',
    )
    return table[int(major) % len(table)]


def _parse_cookie_pairs(cookie_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(cookie_str or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                out[k] = v.strip()
    return out


def _apply_set_cookie_to_map(cookie_map: dict[str, str], line: str) -> bool:
    """Update in-session cookie map from one Set-Cookie header line."""
    head = str(line or "").split(";", 1)[0].strip()
    if "=" not in head:
        return False
    name, val = head.split("=", 1)
    name = name.strip()
    val = val.strip()
    if not name:
        return False
    lower = str(line or "").lower()
    if "max-age=0" in lower or not val:
        return cookie_map.pop(name, None) is not None
    if cookie_map.get(name) != val:
        cookie_map[name] = val
        return True
    return False


def _crc32_js_bytes(raw: bytes) -> int:
    crc = 0xFFFFFFFF
    for value in raw:
        t = (crc & 0xFF) ^ value
        for _ in range(8):
            t = ((t >> 1) ^ 0xEDB88320) if (t & 1) else (t >> 1)
        crc = (t ^ (crc >> 8)) & 0xFFFFFFFF
    u = (0xFFFFFFFF ^ crc ^ 0xEDB88320) & 0xFFFFFFFF
    return u - 0x100000000 if (u & 0x80000000) else u


def _x2_for_ua(user_agent: str) -> str:
    ua = str(user_agent or "")
    if "Mac OS" in ua or "Macintosh" in ua:
        return "Mac OS"
    if "Linux" in ua and "Android" not in ua:
        return "Linux"
    return "Windows"


def _crc32_js_int(text: str) -> int:
    crc = 0xFFFFFFFF
    for ch in text:
        t = (crc & 0xFF) ^ (ord(ch) & 0xFF)
        for _ in range(8):
            t = ((t >> 1) ^ 0xEDB88320) if (t & 1) else (t >> 1)
        crc = (t ^ (crc >> 8)) & 0xFFFFFFFF
    u = (0xFFFFFFFF ^ crc ^ 0xEDB88320) & 0xFFFFFFFF
    return u - 0x100000000 if (u & 0x80000000) else u


def _build_xs_common_with_b1(
    cookie_str: str,
    b1: str,
    *,
    x2: str = "Windows",
    base_xs_common: str = "",
    xs: str = "",
    xt: str | int = "",
    sign_count: int | None = None,
    dsl_pair: str = "",
) -> str:
    a1 = _parse_cookie_pairs(cookie_str).get("a1", "")
    struct_obj: dict[str, Any] = {}
    if base_xs_common:
        try:
            std = base_xs_common.translate(_CUSTOM_B64_DEC)
            std += "=" * ((4 - len(std) % 4) % 4)
            decoded = json.loads(base64.b64decode(std.encode("ascii")).decode("utf-8"))
            if isinstance(decoded, dict):
                struct_obj = decoded
        except Exception:
            struct_obj = {}
    if not struct_obj:
        struct_obj = {
            "s0": 5,
            "s1": "",
            "x0": "1",
            "x1": "4.3.5",
            "x2": x2,
            "x3": "xhs-pc-web",
            "x4": "4.86.0",
            "x5": a1,
            "x6": "",
            "x7": "",
            "x8": b1,
            "x9": _crc32_js_int(b1),
            "x10": 0,
            "x11": "normal",
        }
    struct_obj["x2"] = x2
    if a1:
        struct_obj["x5"] = a1
    if b1:
        struct_obj["x8"] = b1
    if struct_obj.get("x6") not in ("", None) and xt not in ("", None):
        struct_obj["x6"] = int(xt) if str(xt).isdigit() else xt
    if struct_obj.get("x7") and xs:
        struct_obj["x7"] = xs
    eff_b1 = str(struct_obj.get("x8") or "")
    if struct_obj.get("x6") not in ("", None) and struct_obj.get("x7"):
        md5_hex = hashlib.md5(
            f"{struct_obj['x6']}{struct_obj['x7']}{eff_b1}".encode("utf-8")
        ).hexdigest()
        struct_obj["x9"] = _crc32_js_bytes(bytes.fromhex(md5_hex))
    else:
        struct_obj["x9"] = _crc32_js_int(eff_b1)
    if sign_count is not None and not isinstance(sign_count, bool):
        struct_obj["x10"] = int(sign_count)
    if dsl_pair:
        struct_obj["x12"] = str(dsl_pair)
    raw_json = json.dumps(struct_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.b64encode(raw_json).decode("ascii").translate(_CUSTOM_B64_TRANS)


def _coherent_direct_headers(user_agent: str, impersonate: str) -> dict[str, str]:
    """Keep UA, Client Hints and curl_cffi's TLS target on one major."""
    target = re.search(r"chrome(\d+)", str(impersonate or ""), re.IGNORECASE)
    major = int(target.group(1)) if target else 146
    ua = str(user_agent or "").strip() or _DEFAULT_CHROME_UA
    if major and ua:
        ua = re.sub(
            r"Chrome/\d+(?:\.\d+){0,3}",
            f"Chrome/{major}.0.0.0", ua)
        ua = re.sub(
            r"Edg/\d+(?:\.\d+){0,3}",
            f"Edg/{major}.0.0.0", ua)
    platform = (
        '"macOS"' if ("Mac OS" in ua or "Macintosh" in ua)
        else '"Linux"' if "Linux" in ua and "Android" not in ua
        else '"Windows"')
    brand = "Microsoft Edge" if "Edg/" in ua else "Google Chrome"
    grease = _grease_brand_for_major(major)
    return {
        "user-agent": ua,
        "sec-ch-ua": (
            f'"Chromium";v="{major}", "{brand}";v="{major}", {grease}'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": platform,
    }
