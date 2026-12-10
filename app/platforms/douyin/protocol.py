"""抖音协议层原语：Cookie 提取、Web 公共参数与 UA 派生 Client Hints。

这些函数只处理 JSON、字符串与正则，不依赖 `curl_cffi`、浏览器或网络，
可在轻量测试环境中直接导入与断言。
"""
from __future__ import annotations

import json
import re
from typing import Dict

# douyin Web 公共 query 参数(对应 signing.DefaultRequestParams)
DEFAULT_PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "190600",
    "version_name": "19.6.0",
    "cookie_enabled": "true",
    "screen_width": "1536",
    "screen_height": "864",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "130.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "130.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "150",
}


def cookie_from_state(storage_state_json: str) -> str:
    """从 Patchright storage_state JSON 提取抖音 Cookie 串(name=value; ...)。
    只取抖音相关域,直连接口(签名 + 该 Cookie)即可请求。"""
    try:
        state = json.loads(storage_state_json or "{}")
    except Exception:
        return ""
    parts = []
    for c in state.get("cookies", []):
        dom = c.get("domain", "")
        if "douyin" in dom or "bytedance" in dom or "amemv" in dom or dom == "":
            name, val = c.get("name"), c.get("value")
            if name and val is not None:
                parts.append(f"{name}={val}")
    return "; ".join(parts)


def _ua_client_params(ua: str) -> Dict[str, str]:
    """Derive coherent OS, browser, Client-Hints, and pc_libra_divert params from UA."""
    s = str(ua or "")
    is_mac = "Macintosh" in s or "Mac OS" in s
    is_linux = not is_mac and ("Linux" in s and "Android" not in s)
    if is_mac:
        browser_platform = "MacIntel"
        os_name = "Mac OS"
        m_mac = re.search(r"Mac OS X (\d+[._]\d+(?:[._]\d+)?)", s)
        os_version = m_mac.group(1).replace(".", "_") if m_mac else "10_15_7"
        pc_libra_divert = "Mac"
        ch_platform = '"macOS"'
    elif is_linux:
        browser_platform = "Linux x86_64"
        os_name = "Linux"
        os_version = ""
        pc_libra_divert = "Windows"
        ch_platform = '"Linux"'
    else:
        browser_platform = "Win32"
        os_name = "Windows"
        os_version = "10"
        pc_libra_divert = "Windows"
        ch_platform = '"Windows"'

    is_edge = "Edg/" in s
    browser_name = "Edge" if is_edge else "Chrome"
    m_chr = re.search(r"Chrome/(\d+)", s)
    m_edg = re.search(r"Edg/(\d+)", s)
    browser_major = (
        int(m_edg.group(1))
        if (is_edge and m_edg)
        else (int(m_chr.group(1)) if m_chr else 130)
    )
    engine_major = int(m_chr.group(1)) if m_chr else browser_major
    brand = "Microsoft Edge" if is_edge else "Google Chrome"
    return {
        "browser_platform": browser_platform,
        "browser_name": browser_name,
        "browser_version": f"{browser_major}.0.0.0",
        "engine_version": f"{engine_major}.0.0.0",
        "os_name": os_name,
        "os_version": os_version,
        "pc_libra_divert": pc_libra_divert,
        "sec-ch-ua": (
            f'"Chromium";v="{engine_major}", "{brand}";v="{browser_major}", '
            '"Not_A Brand";v="99"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": ch_platform,
    }
