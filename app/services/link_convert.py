"""跨平台互通链接转化与短链展开服务（重点支持小红书 ↔ 海外小红书双向互转）。

设计要点：
- 小红书（``xiaohongshu.com`` / ``xhslink.com``）与海外小红书（``rednote.com`` / ``rednote.link``）
  共享 24 位十六进制 ``note_id`` / ``user_id`` 及 ``xsec_token`` / ``xsec_source``。
- 海外小红书标准路径必须带语言前缀（默认 ``/zh/``，如 ``/zh/discovery/item/{id}`` 与
  ``/zh/user/profile/{id}``），避免 EdgeOne CDN 将无前缀路径 302 跳转回国内小红书。
- 短链展开严格逐跳跟随（``allow_redirects=False``，最多 5 跳），一旦从 ``Location``
  拿到标准笔记/主页路径即立刻停止，避免下载整页 HTML 或误触风控验证；全程 ``trust_env=False``
  并校验内网地址，防止代理泄露与 SSRF。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
from typing import Any
import urllib.parse as up
from urllib.parse import urljoin, urlsplit

from app import runtime as app_runtime
from app.engine.share_downloader import (
    detect_platform,
    extract_share_urls,
    is_private_url,
    normalize_share_text,
    url_host_resolves_to_private,
)
from app.netfp import curl_proxies, impersonate_for_ua

_ID_RE = r"[0-9a-fA-F]{24}"
_BARE_ID_RE = re.compile(rf"^{_ID_RE}$")
_PROFILE_NOTE_PATH_RE = re.compile(rf"/user/profile/({_ID_RE})/({_ID_RE})(?:/|$)", re.IGNORECASE)
_NOTE_PATH_RE = re.compile(rf"/(?:explore|discovery/item|item|note)/({_ID_RE})(?:/|$)", re.IGNORECASE)
_USER_PATH_RE = re.compile(rf"/user/profile/({_ID_RE})(?:/|$)", re.IGNORECASE)
_XSEC_TOKEN_RE = re.compile(r"xsec_token=([A-Za-z0-9_\-=+%]+)")
_XSEC_SOURCE_RE = re.compile(r"xsec_source=([A-Za-z0-9_\-%]+)")
_HTML_XHS_FAMILY_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:xiaohongshu|rednote)\.com/(?:[a-z]{2}(?:-[a-z]{2,4})?/)?"
    rf"(?:explore|discovery/item|item|note|user/profile)/{_ID_RE}[^\s\"'<>\\]*",
    re.IGNORECASE,
)

XHS_FAMILY_PLATFORMS = frozenset({"xhs", "rednote"})
XHS_FAMILY_SHORT_HOSTS = ("xhslink.com", "rednote.link")

SHORT_LINK_HOSTS_BY_PLATFORM: dict[str, tuple[str, ...]] = {
    "douyin": ("v.douyin.com",),
    "xhs": ("xhslink.com",),
    "rednote": ("rednote.link", "xhslink.com"),
    "kuaishou": ("v.kuaishou.com",),
    "bilibili": ("b23.tv", "bili2233.cn"),
    "tiktok": ("vm.tiktok.com", "vt.tiktok.com"),
    "twitter": ("t.co",),
    "facebook": ("fb.watch", "fb.me"),
}

PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    "douyin": "抖音",
    "xhs": "小红书",
    "rednote": "海外小红书",
    "kuaishou": "快手",
    "shipinhao": "视频号",
    "wechat": "视频号",
    "tiktok": "TikTok",
    "bilibili": "哔哩哔哩",
    "instagram": "Instagram",
    "twitter": "X (Twitter)",
    "facebook": "Facebook",
    "youtube": "YouTube",
    "generic": "其他站点",
}


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    h = str(host or "").strip().lower().rstrip(".")
    return bool(h) and any(h == s or h.endswith("." + s) for s in suffixes)


def is_xhs_host(host: str | None) -> bool:
    return _host_matches(host or "", ("xiaohongshu.com", "xhslink.com"))


def is_rednote_host_or_short(host: str | None) -> bool:
    return _host_matches(host or "", ("rednote.com", "rednote.link"))


def is_xhs_family_host(host: str | None) -> bool:
    return is_xhs_host(host) or is_rednote_host_or_short(host)


def is_xhs_family_short_url(url: str | None) -> bool:
    raw = str(url or "").strip()
    if "://" not in raw:
        return False
    try:
        host = (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return False
    return _host_matches(host, XHS_FAMILY_SHORT_HOSTS)


def is_any_short_url(url: str | None, platform: str = "") -> bool:
    raw = str(url or "").strip()
    if "://" not in raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    path_low = (parsed.path or "").lower()
    pf = str(platform or detect_platform(host) or "").strip().lower()
    if _host_matches(host, SHORT_LINK_HOSTS_BY_PLATFORM.get(pf, ())):
        return True
    if _host_matches(host, XHS_FAMILY_SHORT_HOSTS):
        return True
    if pf == "kuaishou" and "/f/" in path_low:
        return True
    if pf == "tiktok" and re.match(r"^/t/[a-z0-9_-]+", path_low):
        return True
    if pf == "facebook" and re.match(r"^/share/[a-z0-9/_-]+", path_low):
        return True
    return False


def is_convertible_platform_pair(source_platform: str, target_platform: str) -> bool:
    src = str(source_platform or "").strip().lower()
    dst = str(target_platform or "").strip().lower()
    return src in XHS_FAMILY_PLATFORMS and dst in XHS_FAMILY_PLATFORMS


def _clean_token_val(raw: str) -> str:
    val = str(raw or "").strip()
    if not val or val.lower() == "undefined":
        return ""
    return val


def extract_xsec_params(text: str) -> tuple[str, str]:
    """从 URL 或查询串中提取并解码 ``(xsec_token, xsec_source)``。"""
    raw = str(text or "")
    tok = ""
    src = ""
    if "://" in raw:
        try:
            qs = up.parse_qs(urlsplit(raw).query, keep_blank_values=False)
            if qs.get("xsec_token"):
                tok = _clean_token_val(qs["xsec_token"][0])
            if qs.get("xsec_source"):
                src = _clean_token_val(qs["xsec_source"][0])
        except ValueError:
            pass
    if not tok:
        m_tok = _XSEC_TOKEN_RE.search(raw)
        if m_tok:
            tok = _clean_token_val(up.unquote(m_tok.group(1)))
    if not src:
        m_src = _XSEC_SOURCE_RE.search(raw)
        if m_src:
            src = _clean_token_val(up.unquote(m_src.group(1)))
    return tok, src


def build_xhs_note_url(note_id: str, xsec_token: str = "", xsec_source: str = "") -> str:
    """构造国内小红书标准笔记链接。"""
    nid = str(note_id or "").strip()
    if not nid:
        return ""
    base = f"https://www.xiaohongshu.com/explore/{nid}"
    tok = _clean_token_val(xsec_token)
    if not tok:
        return base
    params: dict[str, str] = {"xsec_token": tok}
    src = _clean_token_val(xsec_source)
    if src:
        params["xsec_source"] = src
    return f"{base}?{up.urlencode(params)}"


def build_xhs_profile_url(user_id: str, xsec_token: str = "", xsec_source: str = "") -> str:
    """构造国内小红书标准创作者主页链接。"""
    uid = str(user_id or "").strip()
    if not uid:
        return ""
    base = f"https://www.xiaohongshu.com/user/profile/{uid}"
    params: dict[str, str] = {}
    tok = _clean_token_val(xsec_token)
    src = _clean_token_val(xsec_source)
    if tok:
        params["xsec_token"] = tok
    if src:
        params["xsec_source"] = src
    return f"{base}?{up.urlencode(params)}" if params else base


def build_rednote_canonical_note_url(
    note_id: str,
    xsec_token: str = "",
    xsec_source: str = "",
    *,
    locale: str = "zh",
) -> str:
    """构造海外小红书标准笔记链接（带 ``/zh/`` 或 ``/en/`` 前缀，避免 CDN 跳回国内站）。"""
    nid = str(note_id or "").strip()
    if not nid:
        return ""
    loc = "en" if str(locale or "zh").strip().lower() == "en" else "zh"
    base = f"https://www.rednote.com/{loc}/discovery/item/{nid}"
    tok = _clean_token_val(xsec_token)
    if not tok:
        return base
    params: dict[str, str] = {"xsec_token": tok}
    src = _clean_token_val(xsec_source)
    if src:
        params["xsec_source"] = src
    return f"{base}?{up.urlencode(params)}"


def build_rednote_canonical_profile_url(
    user_id: str,
    xsec_token: str = "",
    xsec_source: str = "",
    *,
    locale: str = "zh",
) -> str:
    """构造海外小红书标准创作者主页链接（带 ``/zh/`` 或 ``/en/`` 前缀）。"""
    uid = str(user_id or "").strip()
    if not uid:
        return ""
    loc = "en" if str(locale or "zh").strip().lower() == "en" else "zh"
    base = f"https://www.rednote.com/{loc}/user/profile/{uid}"
    params: dict[str, str] = {}
    tok = _clean_token_val(xsec_token)
    src = _clean_token_val(xsec_source)
    if tok:
        params["xsec_token"] = tok
    if src:
        params["xsec_source"] = src
    return f"{base}?{up.urlencode(params)}" if params else base


@dataclass(frozen=True)
class ParsedXhsFamilyPath:
    kind: str  # "video" (单条笔记) | "user" (创作者主页)
    item_id: str
    xsec_token: str = ""
    xsec_source: str = ""
    owner_user_id: str = ""


def parse_xhs_family_url(url_or_path: str) -> ParsedXhsFamilyPath | None:
    """从任意小红书 / 海外小红书长链解析出对象类型、24 位 ID 及 ``xsec_token``。

    注意：先匹配 ``/user/profile/{uid}/{note_id}``（从博主主页点开笔记的网页链接），
    再匹配 ``/(explore|discovery/item|item|note)/{note_id}``，最后匹配 ``/user/profile/{uid}``。
    """
    raw = str(url_or_path or "").strip()
    if not raw:
        return None
    path = raw
    if "://" in raw:
        try:
            parsed = urlsplit(raw)
        except ValueError:
            return None
        if parsed.hostname and not is_xhs_family_host(parsed.hostname):
            return None
        path = parsed.path or ""
    tok, src = extract_xsec_params(raw)

    m_pnote = _PROFILE_NOTE_PATH_RE.search(path)
    if m_pnote:
        return ParsedXhsFamilyPath(
            kind="video",
            item_id=m_pnote.group(2),
            xsec_token=tok,
            xsec_source=src,
            owner_user_id=m_pnote.group(1),
        )
    m_note = _NOTE_PATH_RE.search(path)
    if m_note:
        return ParsedXhsFamilyPath(
            kind="video",
            item_id=m_note.group(1),
            xsec_token=tok,
            xsec_source=src,
        )
    m_user = _USER_PATH_RE.search(path)
    if m_user:
        return ParsedXhsFamilyPath(
            kind="user",
            item_id=m_user.group(1),
            xsec_token=tok,
            xsec_source=src,
        )
    return None


def convert_xhs_family_url_sync(
    url: str,
    target_platform: str,
    *,
    keep_xsec_token: bool = True,
    rednote_locale: str = "zh",
) -> str | None:
    """同步将小红书 / 海外小红书完整长链转为目标平台标准链接（不做网络请求）。"""
    parsed = parse_xhs_family_url(url)
    if parsed is None:
        return None
    tok = parsed.xsec_token if keep_xsec_token else ""
    src = parsed.xsec_source if keep_xsec_token else ""
    dst = str(target_platform or "").strip().lower()
    if dst == "rednote":
        if parsed.kind == "video":
            return build_rednote_canonical_note_url(
                parsed.item_id, tok, src, locale=rednote_locale
            )
        return build_rednote_canonical_profile_url(
            parsed.item_id, tok, src, locale=rednote_locale
        )
    if dst == "xhs":
        if parsed.kind == "video":
            return build_xhs_note_url(parsed.item_id, tok, src)
        return build_xhs_profile_url(parsed.item_id, tok, src)
    return None


async def _fetch_blocked_reason(url: str, proxy: str) -> str:
    """请求前 SSRF 校验：协议、私网字面地址，以及直连时的 DNS 解析结果。

    走代理时 DNS 在代理端解析，本地解析结果不代表实际连接目标，
    因此只做字面校验。
    """
    if urlsplit(url).scheme.lower() not in {"http", "https"}:
        return "不是有效的 HTTP(S) 链接"
    if is_private_url(url):
        return "拒绝访问内网地址"
    if not proxy and await asyncio.to_thread(url_host_resolves_to_private, url):
        return "拒绝访问内网地址"
    return ""


async def expand_xhs_family_short_url(
    url: str,
    *,
    proxy: str = "",
    user_agent: str = "",
    max_hops: int = 5,
    timeout: float = 10.0,
) -> tuple[str, bool, str]:
    """逐跳安全展开 ``xhslink.com`` / ``rednote.link`` 短链，拿到完整落地 URL 即停。

    返回 ``(final_url, expanded, error)``。
    """
    current = str(url or "").strip()
    if "://" not in current:
        return current, False, "不是有效的 HTTP(S) 链接"
    blocked = await _fetch_blocked_reason(current, proxy)
    if blocked:
        return current, False, blocked

    ua = str(user_agent or "").strip() or app_runtime.cfg.engine.user_agent
    expanded = False
    try:
        from curl_cffi.requests import AsyncSession

        async with AsyncSession(
            impersonate=impersonate_for_ua(ua),
            trust_env=False,
            proxies=curl_proxies(proxy),
            timeout=timeout,
            headers={"User-Agent": ua},
        ) as client:
            for _ in range(max(1, min(int(max_hops), 8))):
                resp = await client.get(current, allow_redirects=False)
                status = int(getattr(resp, "status_code", 0) or 0)
                location = str(resp.headers.get("location") or resp.headers.get("Location") or "").strip()
                if status in (301, 302, 303, 307, 308) and location:
                    next_url = urljoin(current, location)
                    if await _fetch_blocked_reason(next_url, proxy):
                        return current, expanded, "短链重定向指向了内网地址，已拦截"
                    expanded = True
                    current = next_url
                    if parse_xhs_family_url(current) is not None:
                        return current, True, ""
                    continue
                # 若短链返回 200（极少数 JS/meta 跳转页），仅扫描前 16KB 文本提取目标链接
                text_head = str(getattr(resp, "text", "") or "")[:16384]
                if text_head:
                    m = _HTML_XHS_FAMILY_URL_RE.search(text_head.replace("\\/", "/"))
                    if m:
                        candidate = normalize_share_text(m.group(0)).split()[0]
                        if parse_xhs_family_url(candidate) is not None:
                            return candidate, True, ""
                final_resp_url = str(getattr(resp, "url", "") or "").strip()
                if final_resp_url and final_resp_url != url:
                    return final_resp_url, True, ""
                break
    except Exception as exc:
        return current, expanded, f"短链展开失败（可能网络/代理超时或链接已失效）：{exc}"
    return current, expanded, ""


async def expand_generic_short_url(
    url: str,
    *,
    platform: str = "",
    proxy: str = "",
    user_agent: str = "",
    timeout: float = 10.0,
) -> tuple[str, bool, str]:
    """展开其他平台（抖音/快手/B站/TikTok/Twitter/Facebook）短链。

    与小红书短链一样逐跳跟随重定向并在请求前校验每一跳，避免
    ``allow_redirects=True`` 时先请求到内网地址、事后才发现。
    """
    current = str(url or "").strip()
    if "://" not in current:
        return current, False, "不是有效的 HTTP(S) 链接"
    blocked = await _fetch_blocked_reason(current, proxy)
    if blocked:
        return current, False, blocked
    original = current
    ua = str(user_agent or "").strip() or app_runtime.cfg.engine.user_agent
    try:
        from curl_cffi.requests import AsyncSession

        async with AsyncSession(
            impersonate=impersonate_for_ua(ua),
            trust_env=False,
            proxies=curl_proxies(proxy),
            timeout=timeout,
            headers={"User-Agent": ua},
        ) as client:
            for _ in range(10):
                resp = await client.get(current, allow_redirects=False)
                status = int(getattr(resp, "status_code", 0) or 0)
                location = str(resp.headers.get("location") or resp.headers.get("Location") or "").strip()
                if status in (301, 302, 303, 307, 308) and location:
                    next_url = urljoin(current, location)
                    if await _fetch_blocked_reason(next_url, proxy):
                        return original, False, "短链重定向指向了内网地址，已拦截"
                    current = next_url
                    continue
                final_url = str(getattr(resp, "url", "") or "").strip() or current
                if final_url != original:
                    return final_url, True, ""
                return current, False, ""
            return original, False, "短链重定向次数过多，已停止展开"
    except Exception as exc:
        return original, False, f"短链展开失败：{exc}"


def _source_kind_label(url: str, source_platform: str) -> tuple[str, str]:
    """返回 ``(source_kind, source_label)``，如 ``("short", "小红书短链")``。"""
    if is_xhs_family_short_url(url):
        host = (urlsplit(url).hostname or "").lower()
        if host.endswith("rednote.link"):
            return "short", "海外小红书短链"
        return "short", "小红书短链"
    if source_platform == "rednote":
        return "full", "海外小红书链接"
    if source_platform == "xhs":
        return "full", "小红书链接"
    if is_any_short_url(url, source_platform):
        return "short", f"{PLATFORM_DISPLAY_NAMES.get(source_platform, source_platform)}短链"
    return "full", f"{PLATFORM_DISPLAY_NAMES.get(source_platform, source_platform)}链接"


def _rednote_needs_locale_fix(url: str) -> bool:
    """检查 ``rednote.com`` 链接是否缺少 ``/zh/`` 或 ``/en/`` 语言前缀。"""
    try:
        parsed = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not _host_matches(host, ("rednote.com",)):
        return False
    path = parsed.path or ""
    if re.match(r"^/(?:zh|en)(?:/|$)", path, re.IGNORECASE):
        # /zh/explore/... 也推荐统一到 /zh/discovery/item/...
        return bool(re.match(r"^/(?:zh|en)/(?:explore|item|note)/", path, re.IGNORECASE))
    return True


async def convert_single_link(
    url: str,
    *,
    target_platform: str = "auto",
    keep_xsec_token: bool = True,
    rednote_locale: str = "zh",
    proxy: str = "",
    user_agent: str = "",
    index: int = 0,
) -> dict[str, Any]:
    """转化单条链接（支持小红书 ↔ 海外小红书双向互转与其他平台短链展开）。"""
    raw_url = str(url or "").strip()
    mode = str(target_platform or "auto").strip().lower()
    if mode not in {"auto", "rednote", "xhs", "expand"}:
        mode = "auto"
    locale = "en" if str(rednote_locale or "zh").strip().lower() == "en" else "zh"

    src_pf = detect_platform(raw_url)
    if src_pf == "wechat":
        src_pf = "shipinhao"
    source_kind, source_label = _source_kind_label(raw_url, src_pf)

    # 1) 小红书 / 海外小红书家族链接（含 xhslink.com / rednote.link 短链）
    if src_pf in XHS_FAMILY_PLATFORMS or is_xhs_family_short_url(raw_url):
        expanded_url = raw_url
        short_expanded = False
        expand_err = ""
        parsed = parse_xhs_family_url(raw_url)
        if parsed is None and is_xhs_family_short_url(raw_url):
            expanded_url, short_expanded, expand_err = await expand_xhs_family_short_url(
                raw_url, proxy=proxy, user_agent=user_agent
            )
            parsed = parse_xhs_family_url(expanded_url)
        if parsed is None:
            err_msg = (
                expand_err
                or (
                    f"检测到{source_label}，但未能解析出有效的笔记或创作者主页路径（可能链接已失效、需要登录或为非笔记/主页地址）"
                )
            )
            return {
                "ok": False,
                "index": index,
                "original_url": raw_url,
                "expanded_url": expanded_url,
                "short_expanded": short_expanded,
                "source_platform": src_pf,
                "source_platform_name": PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf),
                "source_kind": source_kind,
                "source_label": source_label,
                "target_platform": mode if mode in XHS_FAMILY_PLATFORMS else src_pf,
                "target_platform_name": PLATFORM_DISPLAY_NAMES.get(
                    mode if mode in XHS_FAMILY_PLATFORMS else src_pf, src_pf
                ),
                "target_kind": "unknown",
                "kind_label": "",
                "item_id": "",
                "has_xsec_token": False,
                "xsec_token": "",
                "xsec_source": "",
                "converted_url": "",
                "xhs_url": "",
                "rednote_url": "",
                "convertible_pair": True,
                "changed": False,
                "summary": "",
                "error": err_msg,
            }

        tok = parsed.xsec_token if keep_xsec_token else ""
        src_param = parsed.xsec_source if keep_xsec_token else ""
        if parsed.kind == "video":
            kind_label = "单条笔记"
            xhs_url = build_xhs_note_url(parsed.item_id, tok, src_param)
            rednote_url = build_rednote_canonical_note_url(
                parsed.item_id, tok, src_param, locale=locale
            )
        else:
            kind_label = "创作者主页"
            xhs_url = build_xhs_profile_url(parsed.item_id, tok, src_param)
            rednote_url = build_rednote_canonical_profile_url(
                parsed.item_id, tok, src_param, locale=locale
            )

        if mode == "rednote":
            dst_pf = "rednote"
        elif mode == "xhs":
            dst_pf = "xhs"
        elif mode == "expand":
            dst_pf = "rednote" if src_pf == "rednote" else "xhs"
        else:
            # auto：国内小红书 / xhslink 短链默认转为海外小红书；海外小红书默认转为国内小红书
            dst_pf = "xhs" if src_pf == "rednote" else "rednote"

        converted_url = rednote_url if dst_pf == "rednote" else xhs_url
        dst_name = PLATFORM_DISPLAY_NAMES.get(dst_pf, dst_pf)
        changed = converted_url != raw_url

        if short_expanded and dst_pf != src_pf:
            summary = f"已将{source_label}展开并转化为{dst_name}{kind_label}链接"
        elif short_expanded:
            summary = f"已将{source_label}展开为{dst_name}{kind_label}标准链接"
        elif dst_pf != src_pf:
            summary = f"已将{source_label}转化为{dst_name}{kind_label}链接"
        elif dst_pf == "rednote" and _rednote_needs_locale_fix(raw_url):
            summary = f"已规范为带 /{locale}/ 前缀的{dst_name}{kind_label}标准链接"
        else:
            summary = f"已整理为{dst_name}{kind_label}标准链接"

        return {
            "ok": True,
            "index": index,
            "original_url": raw_url,
            "expanded_url": expanded_url,
            "short_expanded": short_expanded,
            "source_platform": src_pf,
            "source_platform_name": PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf),
            "source_kind": source_kind,
            "source_label": source_label,
            "target_platform": dst_pf,
            "target_platform_name": dst_name,
            "target_kind": parsed.kind,
            "kind_label": kind_label,
            "item_id": parsed.item_id,
            "has_xsec_token": bool(tok),
            "xsec_token": tok,
            "xsec_source": src_param,
            "converted_url": converted_url,
            "xhs_url": xhs_url,
            "rednote_url": rednote_url,
            "convertible_pair": True,
            "changed": changed,
            "summary": summary,
            "error": "",
        }

    # 2) 非小红书/海外小红书链接：若指定转为小红书/海外小红书则提示不支持跨生态互转；auto/expand 下支持短链展开与文案清洗
    if mode in {"rednote", "xhs"}:
        dst_name = PLATFORM_DISPLAY_NAMES.get(mode, mode)
        src_name = PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf)
        return {
            "ok": False,
            "index": index,
            "original_url": raw_url,
            "expanded_url": raw_url,
            "short_expanded": False,
            "source_platform": src_pf,
            "source_platform_name": src_name,
            "source_kind": source_kind,
            "source_label": source_label,
            "target_platform": mode,
            "target_platform_name": dst_name,
            "target_kind": "unknown",
            "kind_label": "",
            "item_id": "",
            "has_xsec_token": False,
            "xsec_token": "",
            "xsec_source": "",
            "converted_url": "",
            "xhs_url": "",
            "rednote_url": "",
            "convertible_pair": False,
            "changed": False,
            "summary": "",
            "error": f"当前为{src_name}链接，仅小红书（xiaohongshu.com / xhslink.com）与海外小红书（rednote.com）之间支持双向互转",
        }

    expanded_url = raw_url
    short_expanded = False
    expand_err = ""
    if is_any_short_url(raw_url, src_pf):
        expanded_url, short_expanded, expand_err = await expand_generic_short_url(
            raw_url, platform=src_pf, proxy=proxy, user_agent=user_agent
        )
    if expand_err and not short_expanded:
        return {
            "ok": False,
            "index": index,
            "original_url": raw_url,
            "expanded_url": raw_url,
            "short_expanded": False,
            "source_platform": src_pf,
            "source_platform_name": PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf),
            "source_kind": source_kind,
            "source_label": source_label,
            "target_platform": src_pf,
            "target_platform_name": PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf),
            "target_kind": "unknown",
            "kind_label": "",
            "item_id": "",
            "has_xsec_token": False,
            "xsec_token": "",
            "xsec_source": "",
            "converted_url": "",
            "xhs_url": "",
            "rednote_url": "",
            "convertible_pair": False,
            "changed": False,
            "summary": "",
            "error": expand_err,
        }

    src_name = PLATFORM_DISPLAY_NAMES.get(src_pf, src_pf)
    summary = (
        f"已展开{src_name}短链为完整链接"
        if short_expanded
        else f"已清洗并提取{src_name}链接"
    )
    return {
        "ok": True,
        "index": index,
        "original_url": raw_url,
        "expanded_url": expanded_url,
        "short_expanded": short_expanded,
        "source_platform": src_pf,
        "source_platform_name": src_name,
        "source_kind": source_kind,
        "source_label": source_label,
        "target_platform": src_pf,
        "target_platform_name": src_name,
        "target_kind": "unknown",
        "kind_label": "",
        "item_id": "",
        "has_xsec_token": False,
        "xsec_token": "",
        "xsec_source": "",
        "converted_url": expanded_url,
        "xhs_url": "",
        "rednote_url": "",
        "convertible_pair": False,
        "changed": expanded_url != raw_url,
        "summary": summary,
        "error": "",
    }


def _convert_bare_id_item(
    raw_id: str,
    *,
    target_platform: str = "auto",
    rednote_locale: str = "zh",
    index: int = 0,
) -> dict[str, Any]:
    """当用户仅粘贴 24 位十六进制 ID 时，同时生成笔记与主页两套标准链接供挑选。"""
    mode = str(target_platform or "auto").strip().lower()
    dst_pf = "xhs" if mode == "xhs" else "rednote"
    locale = "en" if str(rednote_locale or "zh").strip().lower() == "en" else "zh"
    note_xhs = build_xhs_note_url(raw_id)
    profile_xhs = build_xhs_profile_url(raw_id)
    note_rn = build_rednote_canonical_note_url(raw_id, locale=locale)
    profile_rn = build_rednote_canonical_profile_url(raw_id, locale=locale)
    converted_url = note_rn if dst_pf == "rednote" else note_xhs
    return {
        "ok": True,
        "index": index,
        "original_url": raw_id,
        "expanded_url": raw_id,
        "short_expanded": False,
        "source_platform": "xhs",
        "source_platform_name": "小红书 / 海外小红书 ID",
        "source_kind": "bare_id",
        "source_label": "24 位 ID",
        "target_platform": dst_pf,
        "target_platform_name": PLATFORM_DISPLAY_NAMES.get(dst_pf, dst_pf),
        "target_kind": "ambiguous",
        "kind_label": "24 位 ID（笔记或主页）",
        "item_id": raw_id,
        "has_xsec_token": False,
        "xsec_token": "",
        "xsec_source": "",
        "converted_url": converted_url,
        "xhs_url": note_xhs,
        "rednote_url": note_rn,
        "profile_xhs_url": profile_xhs,
        "profile_rednote_url": profile_rn,
        "convertible_pair": True,
        "changed": True,
        "summary": "纯 24 位 ID 已生成笔记与主页两套链接（不含 xsec_token，若受限请优先使用原分享链接）",
        "error": "",
    }


async def convert_links_batch(
    raw_input: str,
    *,
    target_platform: str = "auto",
    keep_xsec_token: bool = True,
    rednote_locale: str = "zh",
    proxy_resolver=None,
    user_agent: str = "",
    limit: int = 30,
) -> dict[str, Any]:
    """批量清洗并转化一段文本中的全部链接（或逐行 24 位 ID）。"""
    text = str(raw_input or "").strip()
    if not text:
        return {
            "ok": False,
            "count": 0,
            "success_count": 0,
            "failed_count": 0,
            "target_platform": target_platform,
            "items": [],
            "error": "请粘贴至少一条链接、完整分享文案或 24 位 ID",
        }
    cap = max(1, min(int(limit or 30), 30))
    normalized = normalize_share_text(text)
    raw_extracted = extract_share_urls(normalized, limit=cap * 2)
    extracted = []
    seen_unquoted: set[str] = set()
    for link in raw_extracted:
        dedup_key = up.unquote(link.url).strip()
        if dedup_key in seen_unquoted:
            continue
        seen_unquoted.add(dedup_key)
        extracted.append(link)
        if len(extracted) >= cap:
            break

    items: list[dict[str, Any]] = []
    if extracted:
        for idx, link in enumerate(extracted):
            eff_proxy = ""
            if callable(proxy_resolver):
                try:
                    eff_proxy = str(proxy_resolver(link.platform) or "")
                except Exception:
                    eff_proxy = ""
            item = await convert_single_link(
                link.url,
                target_platform=target_platform,
                keep_xsec_token=keep_xsec_token,
                rednote_locale=rednote_locale,
                proxy=eff_proxy,
                user_agent=user_agent,
                index=idx,
            )
            items.append(item)
    else:
        bare_ids: list[str] = []
        seen_ids: set[str] = set()
        for token in re.split(r"[\s,，;；]+", normalized):
            tok = token.strip()
            if tok and _BARE_ID_RE.fullmatch(tok) and tok not in seen_ids:
                seen_ids.add(tok)
                bare_ids.append(tok)
                if len(bare_ids) >= cap:
                    break
        if not bare_ids:
            return {
                "ok": False,
                "count": 0,
                "success_count": 0,
                "failed_count": 0,
                "target_platform": target_platform,
                "items": [],
                "error": "未识别到有效链接或 24 位小红书 ID，请检查粘贴内容",
            }
        for idx, bid in enumerate(bare_ids):
            items.append(
                _convert_bare_id_item(
                    bid,
                    target_platform=target_platform,
                    rednote_locale=rednote_locale,
                    index=idx,
                )
            )

    ok_cnt = sum(1 for it in items if it.get("ok"))
    fail_cnt = len(items) - ok_cnt
    return {
        "ok": ok_cnt > 0,
        "count": len(items),
        "success_count": ok_cnt,
        "failed_count": fail_cnt,
        "target_platform": target_platform,
        "items": items,
        "error": "" if ok_cnt > 0 else (items[0].get("error") if items else "链接转化失败"),
    }


__all__ = [
    "PLATFORM_DISPLAY_NAMES",
    "ParsedXhsFamilyPath",
    "SHORT_LINK_HOSTS_BY_PLATFORM",
    "XHS_FAMILY_PLATFORMS",
    "XHS_FAMILY_SHORT_HOSTS",
    "build_rednote_canonical_note_url",
    "build_rednote_canonical_profile_url",
    "build_xhs_note_url",
    "build_xhs_profile_url",
    "convert_links_batch",
    "convert_single_link",
    "convert_xhs_family_url_sync",
    "expand_generic_short_url",
    "expand_xhs_family_short_url",
    "extract_xsec_params",
    "is_any_short_url",
    "is_convertible_platform_pair",
    "is_rednote_host_or_short",
    "is_xhs_family_host",
    "is_xhs_family_short_url",
    "is_xhs_host",
    "parse_xhs_family_url",
]
