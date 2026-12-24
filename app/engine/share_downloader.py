r"""通用分享链接解析与媒体下载。

输入可以是完整分享文案，不要求调用方先清洗 URL。解析层负责兼容：

* 中文、Emoji、全角标点和零宽字符；
* ``&amp;`` 等 HTML 实体；
* ``https:\/\/``、``\uXXXX`` 等转义；
* ``https%3A%2F%2F...`` 等一至多层 URL 编码；
* 一段文本中的多个链接。

下载层使用 yt-dlp 的站点提取器，输出媒体、封面、字幕和 info.json。站点规则
持续变化，因此这里不复制各平台网页规则，只维护稳定的输入清洗与统一返回结构。
"""
from __future__ import annotations

import argparse
import asyncio
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import threading
import unicodedata
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import parse_qsl, quote, unquote, urlsplit, urlunsplit

from app.progress_hub import run_in_media_pool


class ShareLinkError(ValueError):
    """分享文本中没有可用链接。"""


class ShareDownloadError(RuntimeError):
    """链接识别或媒体下载失败。"""


class ShareDownloadFallback(ShareDownloadError):
    """Native metadata was inconclusive; a generic extractor may still work.

    Never use this for authentication/verification denials or media-write errors.
    """


@dataclass(frozen=True)
class ShareURL:
    url: str
    platform: str
    host: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


# 域名只用于友好展示和账号选择提示；不在此做白名单限制，未知站点交给通用提取器。
_PLATFORM_DOMAINS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("douyin", ("douyin.com", "iesdouyin.com")),
    ("xhs", ("xiaohongshu.com", "xhslink.com")),
    ("rednote", ("rednote.com", "rednote.link")),
    ("kuaishou", ("kuaishou.com", "kwai.com", "gifshow.com")),
    ("bilibili", ("bilibili.com", "b23.tv")),
    ("weibo", ("weibo.com", "weibo.cn")),
    ("wechat", ("weixin.qq.com", "qq.com", "yuanbao.tencent.com")),
    ("youtube", ("youtube.com", "youtu.be")),
    ("tiktok", ("tiktok.com",)),
    ("instagram", ("instagram.com", "instagr.am")),
    ("facebook", ("facebook.com", "fb.watch", "fb.me", "fb.com")),
    ("twitter", ("twitter.com", "x.com", "t.co", "vxtwitter.com", "fxtwitter.com")),
    ("vimeo", ("vimeo.com",)),
    ("acfun", ("acfun.cn",)),
    ("ixigua", ("ixigua.com",)),
    ("toutiao", ("toutiao.com",)),
)

_INVISIBLE_RE = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f"
    "\u200b\u200c\u200d\u2060\ufeff]"
)
_UNICODE_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_HEX_ESCAPE_RE = re.compile(r"\\x([0-9a-fA-F]{2})")
_SCHEME_SPACES_RE = re.compile(
    r"(?i)\b(https?|hxxps?)\s*[:：]\s*[\\/／]\s*[\\/／]\s*"
)
_CJK_SHARE_SEPARATOR_RE = re.compile(r"[，。！？；、…《》【】「」『』〔〕〈〉]")

# 第一条处理带 scheme/www 的常规链接；第二条兼容分享文本中被省略 scheme 的域名。
# Unicode 路径允许保留，结尾包裹符号由 _strip_url_edges 再处理。
_SCHEME_URL_RE = re.compile(
    r"(?i)(?:(?:https?|hxxps?)://|(?<![:/\w])//|www\.)"
    r"[^\s<>{}\[\]\"'`|\\]+"
)
_BARE_URL_RE = re.compile(
    r"(?i)(?<![@%\w])"
    r"(?:[a-z0-9\u0080-\uffff](?:[a-z0-9\u0080-\uffff-]{0,62})\.)+"
    r"(?:[a-z\u0080-\uffff]{2,63})"
    r"(?::\d{1,5})?"
    r"(?:/[^\s<>{}\[\]\"'`|\\]*)?"
)
_TRAILING_PUNCTUATION = (
    " \t\r\n"
    ".,!?;:"
    "，。！？；：、"
    "…·"
    "\"'`"
    "》】」』〕〉>}]"
)
_LEADING_PUNCTUATION = " \t\r\n<([{《【「『〔〈\"'`"


def _decode_backslash_escapes(value: str) -> str:
    value = value.replace("\\/", "/")
    value = _UNICODE_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), value)
    value = _HEX_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), value)
    # 把 \uD83D\uDE00 这一类代理项对还原为正常 Unicode 字符。
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        try:
            value = value.encode("utf-16", "surrogatepass").decode("utf-16")
        except UnicodeError:
            pass
    return value


def normalize_share_text(value: str | bytes) -> str:
    """把剪贴板/二维码/OCR 得到的分享内容规范成可解析文本。"""
    if isinstance(value, bytes):
        for encoding in ("utf-8-sig", "gb18030", "utf-16"):
            try:
                value = value.decode(encoding)
                break
            except UnicodeError:
                continue
        else:
            value = value.decode("utf-8", errors="replace")
    if not isinstance(value, str):
        raise TypeError("分享内容必须是字符串或字节串")

    text = _decode_backslash_escapes(value)
    for _ in range(3):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    # 先把分享 App 常用的中文包裹标点变成空格，避免 NFKC 把「，；」
    # 变成 URL 本身允许的 `,;` 后，和紧随其后的中文提示语粘成路径。
    text = _CJK_SHARE_SEPARATOR_RE.sub(" ", text)
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE_RE.sub("", text)

    # OCR/富文本可能把 scheme 两侧插入空格或替换成 hxxp。
    def _scheme(match: re.Match[str]) -> str:
        scheme = match.group(1).lower().replace("hxxp", "http")
        return f"{scheme}://"

    return _SCHEME_SPACES_RE.sub(_scheme, text).strip()


def _decoded_variants(text: str) -> list[str]:
    """产生原文和最多三层 URL 解码文本，兼容嵌套编码的分享参数。"""
    variants = [text]
    current = text
    for _ in range(3):
        try:
            decoded = unquote(current)
        except Exception:
            break
        decoded = normalize_share_text(decoded)
        if decoded == current or decoded in variants:
            break
        variants.append(decoded)
        current = decoded
    return variants


def _strip_url_edges(value: str) -> str:
    value = value.strip(_LEADING_PUNCTUATION).rstrip(_TRAILING_PUNCTUATION)

    # 只移除没有配对的右括号；URL 路径内成对括号仍保留。
    pairs = (("(", ")"), ("（", "）"))
    for left, right in pairs:
        while value.endswith(right) and value.count(right) > value.count(left):
            value = value[:-1]
    return value.rstrip(_TRAILING_PUNCTUATION)


def _canonical_url(value: str) -> str | None:
    value = _strip_url_edges(value)
    value = value.replace("\\/", "/")
    if value.lower().startswith("hxxps://"):
        value = "https://" + value[8:]
    elif value.lower().startswith("hxxp://"):
        value = "http://" + value[7:]
    elif value.lower().startswith("www."):
        value = "https://" + value
    elif value.startswith("//"):
        value = "https:" + value
    elif not re.match(r"(?i)^https?://", value):
        value = "https://" + value

    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    if parts.username or parts.password:
        return None
    try:
        host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        port = parts.port
    except (UnicodeError, ValueError):
        return None
    if not host or any(ch.isspace() for ch in host):
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            return None

    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc += f":{port}"
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="=&%:@!$'()*+,;/?-._~")
    fragment = quote(parts.fragment, safe="=&%:@!$'()*+,;/?-._~")
    return urlunsplit((parts.scheme.lower(), netloc, path, query, fragment))


def detect_platform(url_or_host: str) -> str:
    """按域名返回平台标识；未知站点返回 ``generic``。"""
    candidate = url_or_host
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        host = (urlsplit(candidate).hostname or "").lower().rstrip(".")
    except ValueError:
        return "generic"
    for platform, suffixes in _PLATFORM_DOMAINS:
        if any(host == suffix or host.endswith("." + suffix) for suffix in suffixes):
            return platform
    return "generic"


def _embedded_urls(url: str, max_depth: int = 2) -> list[str]:
    """提取跳转/落地页 query 中嵌套的真实分享 URL。"""
    found: list[str] = []
    pending = [url]
    seen = {url}
    for _ in range(max_depth):
        next_pending: list[str] = []
        for current in pending:
            try:
                values = [value for _, value in parse_qsl(
                    urlsplit(current).query, keep_blank_values=False
                )]
            except ValueError:
                continue
            for value in values:
                normalized = normalize_share_text(value)
                match = _SCHEME_URL_RE.search(normalized)
                if not match:
                    continue
                nested = _canonical_url(match.group(0))
                if not nested or nested in seen:
                    continue
                seen.add(nested)
                found.append(nested)
                next_pending.append(nested)
        pending = next_pending
        if not pending:
            break
    return found


def extract_share_urls(value: str | bytes, limit: int = 10) -> list[ShareURL]:
    """从任意分享文案提取并去重 HTTP(S) 链接。"""
    if limit < 1:
        return []
    text = normalize_share_text(value)
    found: list[ShareURL] = []
    seen: set[str] = set()
    seen_unquoted: set[str] = set()

    for variant in _decoded_variants(text):
        matches: list[tuple[int, str]] = [
            (m.start(), m.group(0)) for m in _SCHEME_URL_RE.finditer(variant)
        ]
        # 仅在未被上一条正则覆盖的位置补充无 scheme 链接。
        scheme_ranges = [
            (m.start(), m.end()) for m in _SCHEME_URL_RE.finditer(variant)
        ]
        # 整段还带着 %2F/%25 时，裸域名正则可能把编码串中间的
        # `douyin.com` 误当成一条新链接；继续使用下一层解码文本即可。
        has_encoded_url_separators = bool(
            re.search(r"(?i)%(?:25|2f|3a)", variant)
        )
        if not has_encoded_url_separators:
            for match in _BARE_URL_RE.finditer(variant):
                if any(start <= match.start() < end for start, end in scheme_ranges):
                    continue
                matches.append((match.start(), match.group(0)))

        for _, raw in sorted(matches, key=lambda item: item[0]):
            url = _canonical_url(raw)
            if not url:
                continue
            host = (urlsplit(url).hostname or "").lower()
            primary = ShareURL(url=url, platform=detect_platform(host), host=host)
            nested_items = []
            for nested_url in _embedded_urls(url):
                nested_host = (urlsplit(nested_url).hostname or "").lower()
                nested_items.append(ShareURL(
                    url=nested_url,
                    platform=detect_platform(nested_host),
                    host=nested_host,
                ))
            # 通用跳转页中的已知平台链接更可能是用户真正要下载的作品。
            ordered = (
                nested_items + [primary]
                if primary.platform == "generic"
                and any(item.platform != "generic" for item in nested_items)
                else [primary] + nested_items
            )
            for item in ordered:
                unq = unquote(item.url)
                if item.url in seen or unq in seen_unquoted:
                    continue
                seen.add(item.url)
                seen_unquoted.add(unq)
                found.append(item)
                if len(found) >= limit:
                    return found

    return found


def require_share_urls(value: str | bytes, limit: int = 10) -> list[ShareURL]:
    links = extract_share_urls(value, limit=limit)
    if not links:
        raise ShareLinkError("分享内容中没有识别到 http(s) 链接")
    return links


def clean_platform_share_target(
    value: str | bytes,
    platform: str,
    *,
    limit: int = 20,
) -> tuple[str, list[ShareURL]]:
    """清洗单目标输入，并优先返回分享文案中属于指定平台的链接。

    监控、采集等单目标表单既允许直接填写平台 ID，也允许粘贴整段分享
    文案。没有链接时保留规范化后的原输入，让上层继续按 ID/关键词解析；
    有多个链接时只选择与当前平台匹配的第一条，同时把全部识别结果返回给
    上层，以便生成“平台不匹配”这类更明确的错误提示。
    """
    normalized = normalize_share_text(value)
    links = extract_share_urls(normalized, limit=max(1, min(int(limit), 20)))
    match_platform = "wechat" if platform == "shipinhao" else platform
    selected = next((item for item in links if item.platform == match_platform), None)
    return (selected.url if selected else normalized.strip()), links


def _parse_numeric_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """解析 inet_aton 风格的数字 IPv4 拼写，如 ``2130706433``/``0x7f000001``/
    ``0177.0.0.1``/``127.1``；curl 与浏览器都会把它们当 IP 而非域名，
    ``ipaddress`` 却只认点分四段。非数字主机名返回 None。"""
    parts = host.split(".")
    if len(parts) > 4:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                if len(part) == 2 or not re.fullmatch(r"0[xX][0-9a-fA-F]+", part):
                    return None
                numbers.append(int(part, 16))
            elif len(part) > 1 and part.startswith("0"):
                if not part.isdigit():
                    return None
                numbers.append(int(part, 8))
            elif part.isdigit():
                numbers.append(int(part, 10))
            else:
                return None
        except ValueError:
            return None
    if any(number > 255 for number in numbers[:-1]):
        return None
    if numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    value = numbers[-1]
    for index, number in enumerate(numbers[:-1]):
        value += number * 256 ** (3 - index)
    return ipaddress.IPv4Address(value)


def _normalized_host(url: str) -> str | None:
    """提取并规范化 URL 主机名，尽量与实际抓取器（curl/urllib/浏览器）一致。

    curl 与 urllib 会在连接前百分号解码主机名（``%31%32%37.0.0.1`` 即
    127.0.0.1），IDNA 规范化会把全角字符与 ``。`` 等 Unicode 点映射为
    ASCII；只看 urlsplit 的原始 hostname 会漏掉这些拼写。无法确定主机
    （如 ``http:///127.0.0.1`` 被 curl 当作 host=127.0.0.1，而 urlsplit
    报告无主机）时返回 None，调用方应 fail-closed。
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    if not host or "\\" in parts.netloc:
        # WHATWG 解析器把反斜杠当斜杠，权威段含反斜杠时主机归属有歧义。
        return None
    host = unicodedata.normalize("NFKC", unquote(host))
    host = host.replace("\u3002", ".").lower().strip().rstrip(".")
    if not host or any(ord(ch) < 0x20 or ch in "/@\\[]" for ch in host):
        return None
    return host


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """取出 IPv6 过渡形式中内嵌的 IPv4 地址。

    ``::127.0.0.1``（兼容形式）、``::ffff:0:127.0.0.1``（可翻译形式）与
    ``64:ff9b::a9fe:a9fe``（NAT64）被 ipaddress 判为全局地址，但经
    NAT64/兼容栈实际到达的是内嵌的 IPv4。
    """
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    value = int(ip)
    if value >> 32 in (0, 0xFFFF0000, 0x0064FF9B << 64):
        return ipaddress.IPv4Address(value & 0xFFFFFFFF)
    return None


_NUMERIC_LABEL_RE = re.compile(r"0[xX][0-9a-fA-F]+|[0-9]+")


def is_private_url(url: str) -> bool:
    """判断显式 localhost/内网 IP；域名不做 DNS 查询，避免解析阶段产生网络请求。

    DNS 解析到私网的域名由 :func:`url_host_resolves_to_private` 在真正
    发起请求前另行校验。
    """
    host = _normalized_host(url)
    if host is None:
        return True
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = _parse_numeric_ipv4(host)
        if ip is None:
            # 全数字标签却不是合法 inet_aton 地址（如溢出的
            # 4294967296、无效八进制 08.0.0.1）：不是可注册域名，
            # 部分协议栈会回绕/重解释，fail-closed。
            labels = host.split(".")
            return all(_NUMERIC_LABEL_RE.fullmatch(label) for label in labels)
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            ip = embedded
    return not ip.is_global


def is_forbidden_resolved_ip(addr: str) -> bool:
    """检查域名解析出的 IP 是否属于本机回环、局域网私网或链路本地地址；放行 Clash/Mihomo 等 TUN Fake-IP (198.18.0.0/15, fc00::/18)。"""
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            ip = embedded
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        # 放行 RFC 2544 (198.18.0.0/15)：桌面端代理软件 TUN Fake-IP 虚拟 DNS 标准网段
        if ip in ipaddress.IPv4Network("198.18.0.0/15"):
            return False
        if (
            ip in ipaddress.IPv4Network("10.0.0.0/8")
            or ip in ipaddress.IPv4Network("172.16.0.0/12")
            or ip in ipaddress.IPv4Network("192.168.0.0/16")
            or ip in ipaddress.IPv4Network("100.64.0.0/10")
            or ip in ipaddress.IPv4Network("0.0.0.0/8")
        ):
            return True
        return not ip.is_global
    # IPv6: 放行 TUN Fake-IP 常用段 fc00::/18 (如 fdfe:dcba:9876::/48)，拦截其余 ULA/非全局地址
    if ip in ipaddress.IPv6Network("fc00::/18") or ip in ipaddress.IPv6Network(
        "fdfe:dcba:9876::/48"
    ):
        return False
    return not ip.is_global


def url_host_resolves_to_private(url: str) -> bool:
    """直连请求前校验域名 DNS 解析结果不含私网地址，防范 DNS 重绑定 SSRF。

    仅适用于直连：走代理时 DNS 在代理端解析，本地结果不代表实际
    连接目标。解析失败时返回 False，让抓取器自己报告连接错误；
    注意校验与连接之间仍有 TOCTOU 窗口，本函数只能挡住稳定解析
    到私网的域名。
    """
    host = _normalized_host(url)
    if host is None:
        return True
    try:
        ipaddress.ip_address(host)
        return is_private_url(url)
    except ValueError:
        pass
    if _parse_numeric_ipv4(host) is not None:
        return is_private_url(url)
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return any(is_forbidden_resolved_ip(info[4][0]) for info in infos)


class _YDLLogger:
    def __init__(self) -> None:
        self.warnings: list[str] = []
        self.errors: list[str] = []

    def debug(self, message: str) -> None:
        # yt-dlp 会把部分普通信息也送到 debug，不需要写进接口返回。
        return None

    def warning(self, message: str) -> None:
        self.warnings.append(str(message))

    def error(self, message: str) -> None:
        self.errors.append(str(message))


def _quality_format(quality: str, *, allow_merge: bool = True) -> str:
    q = (quality or "highest").lower().strip()
    if q in {"highest", "best", "原画"}:
        return "bv*+ba/b" if allow_merge else "b/bv*"
    if q in {"lowest", "worst", "省流"}:
        return "wv*+wa/w" if allow_merge else "w/wv*"
    if q in {"audio", "音频"}:
        # 有 ffmpeg 时允许回退到音视频合一流，随后由后处理器提取音轨；
        # 没有 ffmpeg 时只能选择平台提供的独立音频，不能把 MP4 当成“仅音频”返回。
        return "ba/b" if allow_merge else "ba"
    height_match = re.fullmatch(r"(\d{3,4})(?:p)?", q)
    if height_match:
        height = int(height_match.group(1))
        if not 144 <= height <= 4320:
            raise ShareDownloadError(f"不支持的画质高度：{height}")
        if allow_merge:
            return (
                f"bv*[height<={height}]+ba/"
                f"b[height<={height}]/bv*+ba/b"
            )
        return f"b[height<={height}]/bv*[height<={height}]/b/bv*"
    raise ShareDownloadError(f"不支持的画质：{quality}")


def _is_audio_quality(quality: str) -> bool:
    return (quality or "").lower().strip() in {"audio", "音频"}


def _find_ffmpeg() -> str:
    from app.runtime_tools import find_ffmpeg
    return find_ffmpeg()


def _find_node() -> str:
    from app.runtime_tools import find_node
    return find_node()


def _is_youtube_url(url: str) -> bool:
    return detect_platform(url) == "youtube"


def _download_format_options(quality: str, ffmpeg_location: str = "") -> dict[str, Any]:
    """构建格式和后处理参数，保证“仅音频”不会直接产出带画面的文件。"""
    audio_only = _is_audio_quality(quality)
    options: dict[str, Any] = {
        "format": _quality_format(quality, allow_merge=bool(ffmpeg_location)),
    }
    if ffmpeg_location:
        options["ffmpeg_location"] = ffmpeg_location
    if audio_only:
        if ffmpeg_location:
            options["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                # best 会尽量复制原音频编码，只更换为合适的纯音频容器。
                "preferredcodec": "best",
            }]
    else:
        options["merge_output_format"] = "mp4"
    return options


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    return str(value)


def _one_summary(info: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id", "title", "description", "uploader", "uploader_id", "channel",
        "duration", "timestamp", "upload_date", "view_count", "like_count",
        "comment_count", "repost_count", "thumbnail", "webpage_url",
        "original_url", "extractor", "extractor_key", "ext", "format_id",
        "format", "width", "height", "fps", "vcodec", "acodec", "filesize",
        "filesize_approx",
    )
    out = {key: _json_value(info.get(key)) for key in fields if info.get(key) is not None}
    out["platform"] = detect_platform(
        str(info.get("webpage_url") or info.get("original_url") or "")
    )
    return out


def summarize_info(info: Any, max_entries: int = 20) -> dict[str, Any]:
    """把 yt-dlp 的非 JSON 安全对象压缩成稳定的接口字段。"""
    if not isinstance(info, dict):
        return {"value": str(info)}
    entries = info.get("entries")
    summary = _one_summary(info)
    if entries:
        cleaned = [
            _one_summary(entry) for entry in entries
            if isinstance(entry, dict)
        ][:max_entries]
        summary["entries"] = cleaned
        summary["entry_count"] = len(cleaned)
    return summary


def _file_role(path: Path) -> str:
    suffix = path.suffix.lower()
    if path.name.lower().endswith(".info.json"):
        return "metadata"
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".avif"}:
        return "thumbnail"
    if suffix in {".srt", ".vtt", ".ass", ".lrc", ".ttml"}:
        return "subtitle"
    if suffix in {".json", ".description"}:
        return "metadata"
    if suffix in {
        ".mp4", ".mkv", ".webm", ".mov", ".flv", ".avi", ".m4v",
        ".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wav", ".flac",
    }:
        return "media"
    return "other"


def _list_output_files(job_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if not job_dir.exists():
        return files
    for path in sorted(job_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() in {".part", ".ytdl"}:
            continue
        files.append({
            "name": path.name,
            "path": str(path.resolve()),
            "relative_path": path.relative_to(job_dir).as_posix(),
            "size": path.stat().st_size,
            "role": _file_role(path),
        })
    return files


class ShareDownloader:
    """基于 yt-dlp 的异步外观；阻塞下载在工作线程中运行。"""

    def __init__(
        self,
        output_dir: str | os.PathLike[str],
        user_agent: str = "",
        timeout: float = 120.0,
        *,
        allow_private: bool = False,
    ) -> None:
        self.output_dir = Path(output_dir).expanduser()
        self.user_agent = user_agent
        self.timeout = max(5.0, float(timeout))
        self.allow_private = allow_private

    @staticmethod
    def _load_yt_dlp():
        try:
            import yt_dlp  # type: ignore
        except ImportError as exc:
            raise ShareDownloadError(
                "缺少 yt-dlp 依赖，请先执行：python -m pip install -r requirements.txt"
            ) from exc
        return yt_dlp

    def _check_url(self, url: str, proxy: str = "") -> None:
        canonical = _canonical_url(url)
        if not canonical:
            raise ShareDownloadError("链接格式无效，只接受 http(s) URL")
        if self.allow_private:
            return
        if is_private_url(canonical):
            raise ShareDownloadError("链接指向本机或内网地址，已停止请求")
        # 直连时再校验 DNS 解析结果，防止域名解析到内网（DNS 重绑定）；
        # 走代理时 DNS 在代理端解析，本地结果不代表实际连接目标。
        if not proxy and url_host_resolves_to_private(canonical):
            raise ShareDownloadError("链接域名解析指向本机或内网地址，已停止请求")

    def _base_options(
        self,
        *,
        logger: _YDLLogger,
        proxy: str = "",
        cookie_file: str = "",
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "noprogress": True,
            "logger": logger,
            "socket_timeout": self.timeout,
            "retries": 3,
            "fragment_retries": 3,
            "extractor_retries": 2,
            "file_access_retries": 2,
            "continuedl": True,
            "concurrent_fragment_downloads": 4,
            "noplaylist": True,
            "playlistend": 20,
            "windowsfilenames": True,
            "trim_file_name": 180,
            "http_headers": {
                "User-Agent": self.user_agent,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            },
        }
        node_path = _find_node()
        if node_path:
            options["js_runtimes"] = {"node": {"path": str(node_path)}}
        from app.netfp import curl_proxy_url
        # 显式传入空字符串可禁止 yt-dlp 隐式读取系统注册表/环境变量代理；socks5 自动转 socks5h 走远端 DNS
        options["proxy"] = curl_proxy_url(proxy) if proxy else ""
        if cookie_file:
            options["cookiefile"] = cookie_file
        return options

    @staticmethod
    def _youtube_attempt_options(
        base_options: dict[str, Any],
        *,
        quality: str = "highest",
        ffmpeg_location: str = "",
    ) -> list[dict[str, Any]]:
        """构造 YouTube 多客户端回退配置：
        1) 默认客户端（无 PO Token 限制的视频 / Shorts 可拿到高清 DASH + FFmpeg 无损合流）；
        2) android 客户端单流封装（规避 YouTube 对 android_vr/DASH >2MB 无 PO Token 返回 403 Forbidden）；
        3) android_vr + tv + ios 兜底。
        注意移动端 Innertube 客户端不强塞桌面 UA，避免客户端校验失败。
        """
        primary = dict(base_options)
        primary.pop("cookiefile", None)

        audio_only = _is_audio_quality(quality)
        android_opts = dict(primary)
        android_opts.pop("http_headers", None)
        android_opts["extractor_args"] = {"youtube": {"player_client": ["android"]}}
        if audio_only:
            android_opts["format"] = "ba/b[ext=mp4][acodec!=none]/b" if ffmpeg_location else "ba/b"
        else:
            android_opts["format"] = "best[ext=mp4][acodec!=none][vcodec!=none]/best[ext=mp4]/best"
            android_opts.pop("merge_output_format", None)

        fallback_opts = dict(primary)
        fallback_opts.pop("http_headers", None)
        fallback_opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "tv", "ios"]}}

        return [primary, android_opts, fallback_opts]

    @staticmethod
    def _cleanup_partial_downloads(job_dir: Path, temp_dir: Path) -> None:
        """清理上一轮失败残留的 .part / 分离 DASH 临时流，保留后续成功产物干净。"""
        for folder in (temp_dir, job_dir):
            if not folder.exists():
                continue
            for p in list(folder.rglob("*")):
                if not p.is_file():
                    continue
                low = p.name.lower()
                if (
                    folder == temp_dir
                    or p.suffix.lower() in {".part", ".ytdl"}
                    or re.search(r"\.f\d+\.(mp4|m4a|webm|mkv)$", low)
                ):
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass

    def _inspect_sync(
        self,
        url: str,
        *,
        proxy: str = "",
        cookie_file: str = "",
    ) -> dict[str, Any]:
        self._check_url(url, proxy=proxy)
        yt_dlp = self._load_yt_dlp()
        logger = _YDLLogger()
        options = self._base_options(logger=logger, proxy=proxy, cookie_file=cookie_file)
        options.update({
            "skip_download": True,
            "simulate": True,
        })
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as exc:
            detail = logger.errors[-1] if logger.errors else str(exc)
            raise ShareDownloadError(_clean_ydl_error(detail)) from exc
        return {
            "ok": True,
            "url": url,
            "metadata": summarize_info(info),
            "warnings": logger.warnings[-10:],
        }

    async def inspect(
        self,
        url: str,
        *,
        proxy: str = "",
        cookie_file: str = "",
    ) -> dict[str, Any]:
        return await run_in_media_pool(
            self._inspect_sync, url, proxy=proxy, cookie_file=cookie_file
        )

    def _download_sync(
        self,
        url: str,
        *,
        quality: str = "highest",
        save_metadata: bool = True,
        save_thumbnail: bool = True,
        save_subtitles: bool = False,
        proxy: str = "",
        cookie_file: str = "",
        max_filesize_mb: int = 0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        self._check_url(url, proxy=proxy)
        if cancel_event is not None and cancel_event.is_set():
            raise ShareDownloadError("下载已取消")
        yt_dlp = self._load_yt_dlp()
        logger = _YDLLogger()
        root = self.output_dir.resolve()
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"share_{stamp}_{uuid.uuid4().hex[:8]}"
        job_dir = root / job_id
        temp_dir = job_dir / ".tmp"
        job_dir.mkdir(parents=True, exist_ok=False)
        temp_dir.mkdir(parents=True, exist_ok=True)

        progress: dict[str, Any] = {"status": "starting"}
        ffmpeg_location = _find_ffmpeg()
        has_ffmpeg = bool(ffmpeg_location)

        def emit_progress() -> None:
            if on_progress is not None:
                try:
                    on_progress(dict(progress))
                except Exception:
                    pass

        def hook(data: dict[str, Any]) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise ShareDownloadError("下载已取消")
            status = str(data.get("status") or "")
            progress["status"] = status
            for key in (
                "downloaded_bytes", "total_bytes", "total_bytes_estimate",
                "elapsed", "eta", "speed", "filename",
            ):
                if data.get(key) is not None:
                    progress[key] = _json_value(data.get(key))
            frag_idx = int(data.get("fragment_index") or 0)
            frag_cnt = int(data.get("fragment_count") or 0)
            if frag_cnt > 1 and frag_idx > 0:
                if not (data.get("total_bytes") or data.get("total_bytes_estimate")):
                    progress["percent"] = round(min(99.5, (frag_idx * 100.0) / frag_cnt), 1)
                progress["phase_label"] = f"正在下载媒体 ({frag_idx}/{frag_cnt}片)"
            elif status == "downloading":
                progress["phase_label"] = "正在下载媒体"
            info_dict = data.get("info_dict")
            if isinstance(info_dict, dict) and info_dict.get("title") and not progress.get("title"):
                progress["title"] = str(info_dict.get("title") or "")[:200]
            emit_progress()

        def post_hook(data: dict[str, Any]) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise ShareDownloadError("下载已取消")
            pp_status = str(data.get("status") or "")
            if pp_status == "started":
                progress["status"] = "postprocessing"
                progress["postprocessor"] = str(data.get("postprocessor") or "")
                emit_progress()

        options = self._base_options(logger=logger, proxy=proxy, cookie_file=cookie_file)
        options.update({
            # 没有 ffmpeg 时只选自带音视频的单文件格式，避免下载完两条流却合并失败。
            "paths": {"home": str(job_dir), "temp": str(temp_dir)},
            "outtmpl": {
                "default": (
                    "%(extractor_key|generic)s/%(uploader|unknown)s/"
                    "%(id|media)s_%(title).120B.%(ext)s"
                ),
                "thumbnail": (
                    "%(extractor_key|generic)s/%(uploader|unknown)s/"
                    "%(id|media)s_%(title).120B.%(ext)s"
                ),
                "subtitle": (
                    "%(extractor_key|generic)s/%(uploader|unknown)s/"
                    "%(id|media)s_%(title).120B.%(language)s.%(ext)s"
                ),
                "infojson": (
                    "%(extractor_key|generic)s/%(uploader|unknown)s/"
                    "%(id|media)s_%(title).120B.%(ext)s"
                ),
            },
            "writeinfojson": bool(save_metadata),
            "writethumbnail": bool(save_thumbnail),
            "writesubtitles": bool(save_subtitles),
            "writeautomaticsub": bool(save_subtitles),
            "subtitleslangs": ["zh-Hans", "zh-Hant", "zh", "en"],
            "progress_hooks": [hook],
            "postprocessor_hooks": [post_hook],
        })
        options.update(_download_format_options(quality, ffmpeg_location))
        if max_filesize_mb:
            if max_filesize_mb < 1:
                raise ShareDownloadError("max_filesize_mb 必须大于 0")
            options["max_filesize"] = int(max_filesize_mb) * 1024 * 1024

        attempts = (
            self._youtube_attempt_options(
                options, quality=quality, ffmpeg_location=ffmpeg_location
            )
            if _is_youtube_url(url)
            else [options]
        )
        info: Any = None
        last_exc: Exception | None = None
        last_detail = ""
        try:
            for idx, attempt_opts in enumerate(attempts):
                if idx > 0:
                    self._cleanup_partial_downloads(job_dir, temp_dir)
                    logger.errors.clear()
                try:
                    with yt_dlp.YoutubeDL(attempt_opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                    last_exc = None
                    last_detail = ""
                    break
                except Exception as exc:
                    last_exc = exc
                    last_detail = logger.errors[-1] if logger.errors else str(exc)
            if last_exc is not None:
                files = _list_output_files(job_dir)
                raise ShareDownloadError(
                    f"{_clean_ydl_error(last_detail or str(last_exc))}"
                    + (f"；已保留 {len(files)} 个临时/附属文件：{job_dir}" if files else "")
                ) from last_exc
        finally:
            try:
                if temp_dir.exists() and not any(temp_dir.iterdir()):
                    temp_dir.rmdir()
            except OSError:
                pass

        files = _list_output_files(job_dir)
        media_files = [item for item in files if item["role"] == "media"]
        if not media_files:
            raise ShareDownloadError(
                f"提取已完成，但没有生成媒体文件；请检查该链接是否为可下载作品：{job_dir}"
            )
        warnings = logger.warnings[-10:]
        if not has_ffmpeg and (quality or "").lower() not in {"audio", "音频"}:
            warnings.append(
                "未检测到 ffmpeg，已优先选择平台提供的音视频合一格式；"
                "安装 ffmpeg 后可下载并合并更高画质的分离流"
            )
        return {
            "ok": True,
            "job_id": job_id,
            "url": url,
            "output_dir": str(job_dir.resolve()),
            "metadata": summarize_info(info),
            "files": files,
            "progress": progress,
            "warnings": warnings,
        }

    async def download(
        self,
        url: str,
        *,
        quality: str = "highest",
        save_metadata: bool = True,
        save_thumbnail: bool = True,
        save_subtitles: bool = False,
        proxy: str = "",
        cookie_file: str = "",
        max_filesize_mb: int = 0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        return await run_in_media_pool(
            self._download_sync,
            url,
            quality=quality,
            save_metadata=save_metadata,
            save_thumbnail=save_thumbnail,
            save_subtitles=save_subtitles,
            proxy=proxy,
            cookie_file=cookie_file,
            max_filesize_mb=max_filesize_mb,
            on_progress=on_progress,
            cancel_event=cancel_event,
        )


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean_ydl_error(message: str) -> str:
    clean = _ANSI_RE.sub("", str(message or "")).strip()
    clean = re.sub(r"(?i)^error:\s*", "", clean)
    lowered = clean.lower()
    if "fresh cookies" in lowered:
        return ("抖音要求刷新浏览器会话 Cookie（不一定代表账号失效）；"
                "请选择抖音账号并使用混合或浏览器读取模式后重试")
    if (
        "unsupported url" in lowered
        and (
            "iesdouyin.com/share/user/" in lowered
            or "douyin.com/user/" in lowered
            or "douyin.com/share/user/" in lowered
        )
    ):
        return (
            "这条分享口令对应的是抖音用户主页，不是单条视频作品；"
            "请进入具体视频后点击“分享→复制链接”。"
            "如需持续下载该账号作品，可把该主页链接添加到“主页作品监控”"
        )
    if (
        "unsupported url" in lowered
        and (
            "douyin.com/note/" in lowered
            or "douyin.com/slides/" in lowered
            or "iesdouyin.com/share/slides/" in lowered
        )
    ):
        return (
            "这是抖音图文作品；请在“复用账号登录态”中选择一个已登录的抖音账号，"
            "CreatorHub 将通过原生抖音接口下载全部图片和作品元数据"
        )
    return clean or "媒体提取失败"


async def download_from_share_text(
    share_text: str | bytes,
    output_dir: str | os.PathLike[str],
    *,
    all_links: bool = False,
    quality: str = "highest",
    save_metadata: bool = True,
    save_thumbnail: bool = True,
    save_subtitles: bool = False,
    proxy: str = "",
    cookie_file: str = "",
    max_filesize_mb: int = 0,
    user_agent: str = "",
    timeout: float = 120.0,
    allow_private: bool = False,
) -> dict[str, Any]:
    """通用入口：从分享文案提取链接并下载第一条或全部链接。"""
    normalized = normalize_share_text(share_text)
    links = require_share_urls(normalized)
    selected: Sequence[ShareURL] = links if all_links else links[:1]
    downloader = ShareDownloader(
        output_dir, user_agent=user_agent, timeout=timeout, allow_private=allow_private
    )
    results: list[dict[str, Any]] = []
    for link in selected:
        try:
            result = await downloader.download(
                link.url,
                quality=quality,
                save_metadata=save_metadata,
                save_thumbnail=save_thumbnail,
                save_subtitles=save_subtitles,
                proxy=proxy,
                cookie_file=cookie_file,
                max_filesize_mb=max_filesize_mb,
            )
            result["input_platform"] = link.platform
            results.append(result)
        except ShareDownloadError as exc:
            results.append({
                "ok": False,
                "url": link.url,
                "input_platform": link.platform,
                "error": str(exc),
            })
    return {
        "ok": bool(results) and all(item.get("ok") for item in results),
        "normalized_text": normalized,
        "links": [item.to_dict() for item in links],
        "results": results,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="从平台分享文案中提取链接并下载媒体与元数据"
    )
    parser.add_argument("share_text", help="分享链接或包含链接的完整分享文案")
    parser.add_argument("-o", "--output", default="./data/media/share")
    parser.add_argument("-q", "--quality", default="highest")
    parser.add_argument("--all", action="store_true", help="下载文案里的所有链接")
    parser.add_argument("--no-metadata", action="store_true")
    parser.add_argument("--no-thumbnail", action="store_true")
    parser.add_argument("--subtitles", action="store_true")
    parser.add_argument("--proxy", default="")
    parser.add_argument("--max-filesize-mb", type=int, default=0)
    parser.add_argument("--allow-private", action="store_true")
    parser.add_argument(
        "--links-only", action="store_true", help="只清洗并输出链接，不请求网络"
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    if args.links_only:
        links = require_share_urls(args.share_text)
        print(json.dumps([item.to_dict() for item in links], ensure_ascii=False, indent=2))
        return 0
    result = asyncio.run(download_from_share_text(
        args.share_text,
        args.output,
        all_links=args.all,
        quality=args.quality,
        save_metadata=not args.no_metadata,
        save_thumbnail=not args.no_thumbnail,
        save_subtitles=args.subtitles,
        proxy=args.proxy,
        max_filesize_mb=args.max_filesize_mb,
        allow_private=args.allow_private,
    ))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
