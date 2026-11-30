"""Resilient HTTPS transport for desktop update checks and downloads.

Handles real-world Windows/macOS proxy and TLS environments that stdlib urllib
misses:
- Combined OS trust store + certifi CA bundle (fixes Windows machines missing
  newer roots like Sectigo E46 / USERTrust ECC and frozen macOS builds).
- Windows WinHTTP PAC (AutoConfigURL) and IE proxy resolution.
- Robust Windows Registry / macOS / environment proxy parsing (including
  SOCKS5 via httpx[socks], ALL_PROXY, uppercase keys, trailing semicolons,
  and local https:// proxy scheme fallback).
- Ordered multi-route fallback (system proxy -> env proxy -> direct -> WPAD)
  so a stale proxy entry never blocks a working TUN/direct connection.
- Strict manual redirect allowlist checking on every hop.
"""
from __future__ import annotations

import ctypes
from fnmatch import fnmatch
import os
import re
import ssl
import sys
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
import urllib.request

try:
    import certifi
except ImportError:  # pragma: no cover - optional fallback in stripped envs
    certifi = None

try:
    import httpx
except ImportError:  # pragma: no cover - optional fallback in stripped envs
    httpx = None


ALLOWED_CUSTOM_PROXY_SCHEMES = {"http", "https", "socks5", "socks5h", "socks"}
PROXY_RETRY_STATUSES = {407, 502, 503, 504}
MAX_REDIRECTS = 6
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class UpdateNetworkError(OSError):
    """Sanitized network/TLS/proxy error compatible with OSError callers."""

    def __init__(self, message: str, *, kind: str = "network", attempts: list[dict] | None = None):
        super().__init__(message)
        self.kind = kind
        self.attempts = list(attempts or [])


class UpdateHTTPError(UpdateNetworkError):
    """Non-2xx HTTP response returned by the target server."""

    def __init__(self, code: int, message: str = "", *, attempts: list[dict] | None = None):
        super().__init__(message or f"HTTP {code}", kind="http", attempts=attempts)
        self.code = int(code)


def mask_proxy_url(url: str | None) -> str:
    """Strip credentials from a proxy URL before logging or diagnostics."""
    if not url:
        return "direct"
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        if parts.username or parts.password:
            netloc = f"***@{netloc}"
        return f"{parts.scheme}://{netloc}" if parts.scheme and netloc else "***"
    except ValueError:
        return "***"


def normalize_proxy_url(raw: str | None, *, default_scheme: str = "http", strict: bool = False) -> str | None:
    """Validate and normalize a proxy URL for httpx[socks]."""
    if not isinstance(raw, str):
        if strict:
            raise ValueError("代理地址格式无效。")
        return None
    value = raw.strip()
    if not value:
        if strict:
            raise ValueError("选择自定义代理时，请填写代理地址（如 http://127.0.0.1:7890）。")
        return None
    if len(value) > 500 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        if strict:
            raise ValueError("代理地址包含非法字符或过长。")
        return None
    if "://" not in value:
        value = f"{default_scheme}://{value}"
    try:
        parts = urlsplit(value)
    except ValueError:
        if strict:
            raise ValueError("代理地址格式无效，请检查协议、主机与端口。")
        return None
    scheme = parts.scheme.lower()
    if scheme in {"socks", "socks4", "socks4a"}:
        # Modern desktop proxy tools (Clash/v2rayN/Shadowsocks/sing-box) speak
        # SOCKS5; httpx+socksio only accepts socks5/socks5h.
        scheme = "socks5"
    if scheme not in {"http", "https", "socks5", "socks5h"}:
        if strict:
            raise ValueError("代理协议仅支持 http、https、socks5 或 socks5h。")
        return None
    if not parts.hostname:
        if strict:
            raise ValueError("代理地址缺少主机名或 IP。")
        return None
    try:
        port = parts.port
    except ValueError:
        if strict:
            raise ValueError("代理端口无效，请输入 1-65535 之间的数字。")
        return None
    if strict and port is None:
        raise ValueError("代理地址缺少端口号（如 http://127.0.0.1:7890）。")
    if port is not None and not (1 <= port <= 65535):
        if strict:
            raise ValueError("代理端口超出有效范围（1-65535）。")
        return None
    return urlunsplit((scheme, parts.netloc, "", "", ""))


def _is_loopback_https_proxy(proxy_url: str) -> bool:
    try:
        parts = urlsplit(proxy_url)
        return parts.scheme == "https" and (parts.hostname or "").lower() in _LOOPBACK_HOSTS
    except ValueError:
        return False


def _downgrade_https_proxy(proxy_url: str) -> str | None:
    try:
        parts = urlsplit(proxy_url)
        if parts.scheme != "https":
            return None
        return urlunsplit(("http", parts.netloc, "", "", ""))
    except ValueError:
        return None


def build_ssl_context() -> ssl.SSLContext:
    """Trust both the OS certificate store and certifi's up-to-date CA bundle.

    Windows machines with disabled/delayed Root CA auto-update often miss newly
    rolled roots (such as Sectigo Public Server Authentication Root E46 or
    USERTrust ECC), while frozen macOS builds lack OpenSSL default CA paths.
    Merging both keeps enterprise/custom OS roots working while preventing false
    certificate failures against GitHub.
    """
    cafile = certifi.where() if certifi is not None else None
    if cafile and not os.path.isfile(cafile):
        cafile = None
    try:
        ctx = ssl.create_default_context()
    except (OSError, ssl.SSLError):
        if cafile:
            return ssl.create_default_context(cafile=cafile)
        raise
    if cafile:
        try:
            ctx.load_verify_locations(cafile=cafile)
        except (OSError, ssl.SSLError):
            pass
    # If a broken SSL_CERT_FILE env var left the context with zero roots,
    # rebuild cleanly from certifi so HTTPS still works.
    if cafile and ctx.cert_store_stats().get("x509_ca", 0) == 0:
        ctx = ssl.create_default_context(cafile=cafile)
    return ctx


def _host_matches_bypass(host: str, bypass: str | None) -> bool:
    if not host or not bypass:
        return False
    target = host.strip().lower()
    for raw_item in re.split(r"[;,\s]+", bypass):
        rule = raw_item.strip().lower()
        if not rule:
            continue
        if rule == "<local>":
            if "." not in target or target in _LOOPBACK_HOSTS:
                return True
            continue
        if rule == "*":
            return True
        if rule.startswith("."):
            if target == rule[1:] or target.endswith(rule):
                return True
            continue
        if fnmatch(target, rule):
            return True
    return False


def parse_windows_proxy_string(raw: str | None, *, target_scheme: str = "https") -> list[str]:
    """Parse Windows IE/WinHTTP ProxyServer or PAC result strings robustly."""
    if not raw or not isinstance(raw, str):
        return []
    text = raw.strip()
    if not text:
        return []
    scheme = target_scheme.lower()
    by_proto: dict[str, list[str]] = {}
    generic: list[str] = []

    for segment in text.split(";"):
        item = segment.strip()
        if not item:
            continue
        upper = item.upper()
        if upper == "DIRECT":
            continue
        # Handle PAC-style tokens like "PROXY 127.0.0.1:7890" / "SOCKS5 127.0.0.1:10808"
        pac_match = re.fullmatch(r"(?i)(PROXY|HTTP|HTTPS|SOCKS5|SOCKS4|SOCKS)\s+(.+)", item)
        if pac_match:
            kw, addr = pac_match[1].lower(), pac_match[2].strip()
            default = "socks5" if kw.startswith("socks") else "http"
            norm = normalize_proxy_url(addr, default_scheme=default)
            if norm:
                generic.append(norm)
            continue
        if "=" in item and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", item):
            proto, addr = item.split("=", 1)
            proto = proto.strip().lower()
            addr = addr.strip()
            if not proto or not addr:
                continue
            default = "socks5" if proto.startswith("socks") else "http"
            norm = normalize_proxy_url(addr, default_scheme=default)
            if norm:
                by_proto.setdefault(proto, []).append(norm)
        else:
            norm = normalize_proxy_url(item, default_scheme="http")
            if norm:
                generic.append(norm)

    ordered: list[str] = []
    if scheme == "https":
        for key in ("https", "http", "socks5", "socks", "socks4"):
            ordered.extend(by_proto.get(key, ()))
    else:
        for key in (scheme, "http", "https", "socks5", "socks", "socks4"):
            ordered.extend(by_proto.get(key, ()))
    ordered.extend(generic)

    # Deduplicate while preserving order. For loopback https:// proxies (often
    # misconfigured local HTTP CONNECT proxies), prefer http:// first and keep
    # https:// right after as fallback.
    result: list[str] = []
    for candidate in ordered:
        if _is_loopback_https_proxy(candidate):
            downgraded = _downgrade_https_proxy(candidate)
            if downgraded and downgraded not in result:
                result.append(downgraded)
        if candidate not in result:
            result.append(candidate)
    return result


def _winhttp_ie_config() -> dict:
    """Read current user's Windows IE/WinHTTP proxy settings safely."""
    if sys.platform != "win32":
        return {}
    from ctypes import wintypes

    class WINHTTP_CURRENT_USER_IE_PROXY_CONFIG(ctypes.Structure):
        _fields_ = [
            ("fAutoDetect", wintypes.BOOL),
            ("lpszAutoConfigUrl", ctypes.c_void_p),
            ("lpszProxy", ctypes.c_void_p),
            ("lpszProxyBypass", ctypes.c_void_p),
        ]

    try:
        winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        winhttp.WinHttpGetIEProxyConfigForCurrentUser.argtypes = [
            ctypes.POINTER(WINHTTP_CURRENT_USER_IE_PROXY_CONFIG)
        ]
        winhttp.WinHttpGetIEProxyConfigForCurrentUser.restype = wintypes.BOOL
        cfg = WINHTTP_CURRENT_USER_IE_PROXY_CONFIG()
        if not winhttp.WinHttpGetIEProxyConfigForCurrentUser(ctypes.byref(cfg)):
            return {}

        def _take_wstr(ptr):
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalFree(ptr)

        return {
            "auto_detect": bool(cfg.fAutoDetect),
            "pac_url": _take_wstr(cfg.lpszAutoConfigUrl),
            "proxy": _take_wstr(cfg.lpszProxy),
            "bypass": _take_wstr(cfg.lpszProxyBypass),
        }
    except OSError:
        return {}


def _winhttp_resolve_autoproxy(url: str, *, pac_url: str | None = None, auto_detect: bool = False) -> list[str]:
    """Evaluate Windows PAC (AutoConfigURL) or WPAD for a specific HTTPS URL."""
    if sys.platform != "win32" or (not pac_url and not auto_detect):
        return []
    from ctypes import wintypes

    WINHTTP_ACCESS_TYPE_NO_PROXY = 1
    WINHTTP_ACCESS_TYPE_NAMED_PROXY = 3
    WINHTTP_AUTOPROXY_AUTO_DETECT = 0x00000001
    WINHTTP_AUTOPROXY_CONFIG_URL = 0x00000002
    WINHTTP_AUTO_DETECT_TYPE_DHCP = 0x00000001
    WINHTTP_AUTO_DETECT_TYPE_DNS_A = 0x00000002

    class WINHTTP_AUTOPROXY_OPTIONS(ctypes.Structure):
        _fields_ = [
            ("dwFlags", wintypes.DWORD),
            ("dwAutoDetectFlags", wintypes.DWORD),
            ("lpszAutoConfigUrl", wintypes.LPCWSTR),
            ("lpvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("fAutoLogonIfChallenged", wintypes.BOOL),
        ]

    class WINHTTP_PROXY_INFO(ctypes.Structure):
        _fields_ = [
            ("dwAccessType", wintypes.DWORD),
            ("lpszProxy", ctypes.c_void_p),
            ("lpszProxyBypass", ctypes.c_void_p),
        ]

    winhttp = None
    session = None
    try:
        winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p

        winhttp.WinHttpOpen.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ]
        winhttp.WinHttpOpen.restype = ctypes.c_void_p
        winhttp.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]
        winhttp.WinHttpCloseHandle.restype = wintypes.BOOL
        winhttp.WinHttpSetTimeouts.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        winhttp.WinHttpSetTimeouts.restype = wintypes.BOOL
        winhttp.WinHttpGetProxyForUrl.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(WINHTTP_AUTOPROXY_OPTIONS),
            ctypes.POINTER(WINHTTP_PROXY_INFO),
        ]
        winhttp.WinHttpGetProxyForUrl.restype = wintypes.BOOL

        session = winhttp.WinHttpOpen("CreatorHub-Desktop-Updater", WINHTTP_ACCESS_TYPE_NO_PROXY, None, None, 0)
        if not session:
            return []
        # Keep PAC/WPAD lookup bounded so a stale PAC endpoint never hangs.
        winhttp.WinHttpSetTimeouts(session, 2500, 2500, 2500, 2500)

        opts = WINHTTP_AUTOPROXY_OPTIONS()
        if pac_url:
            opts.dwFlags = WINHTTP_AUTOPROXY_CONFIG_URL
            opts.lpszAutoConfigUrl = pac_url
        else:
            opts.dwFlags = WINHTTP_AUTOPROXY_AUTO_DETECT
            opts.dwAutoDetectFlags = WINHTTP_AUTO_DETECT_TYPE_DHCP | WINHTTP_AUTO_DETECT_TYPE_DNS_A
        opts.fAutoLogonIfChallenged = False

        info = WINHTTP_PROXY_INFO()
        if not winhttp.WinHttpGetProxyForUrl(session, url, ctypes.byref(opts), ctypes.byref(info)):
            return []
        proxy_str = None
        bypass_str = None
        try:
            if info.lpszProxy:
                proxy_str = ctypes.wstring_at(info.lpszProxy)
            if info.lpszProxyBypass:
                bypass_str = ctypes.wstring_at(info.lpszProxyBypass)
        finally:
            if info.lpszProxy:
                kernel32.GlobalFree(info.lpszProxy)
            if info.lpszProxyBypass:
                kernel32.GlobalFree(info.lpszProxyBypass)

        if info.dwAccessType != WINHTTP_ACCESS_TYPE_NAMED_PROXY or not proxy_str:
            return []
        host = urlsplit(url).hostname or ""
        if _host_matches_bypass(host, bypass_str):
            return []
        return parse_windows_proxy_string(proxy_str, target_scheme=urlsplit(url).scheme or "https")
    except OSError:
        return []
    finally:
        if session and winhttp is not None:
            try:
                winhttp.WinHttpCloseHandle(session)
            except OSError:
                pass


def _windows_registry_proxies(url: str) -> list[str]:
    """Fallback Windows Registry proxy reader with edge-case-safe parsing."""
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                enabled = bool(winreg.QueryValueEx(key, "ProxyEnable")[0])
            except OSError:
                enabled = False
            if not enabled:
                return []
            try:
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except OSError:
                return []
            try:
                override = str(winreg.QueryValueEx(key, "ProxyOverride")[0])
            except OSError:
                override = ""
        host = urlsplit(url).hostname or ""
        if _host_matches_bypass(host, override):
            return []
        return parse_windows_proxy_string(server, target_scheme=urlsplit(url).scheme or "https")
    except OSError:
        return []


def _macos_system_proxies(url: str) -> list[str]:
    if sys.platform != "darwin":
        return []
    host = urlsplit(url).hostname or ""
    try:
        bypass_fn = getattr(urllib.request, "proxy_bypass_macosx_sysconf", None)
        if callable(bypass_fn) and host and bypass_fn(host):
            return []
        getter = getattr(urllib.request, "getproxies_macosx_sysconf", None)
        raw = getter() if callable(getter) else {}
    except Exception:
        return []
    scheme = (urlsplit(url).scheme or "https").lower()
    keys = ("https", "http", "socks", "socks5") if scheme == "https" else (scheme, "http", "https", "socks", "socks5")
    results: list[str] = []
    for key in keys:
        norm = normalize_proxy_url(raw.get(key))
        if norm and norm not in results:
            results.append(norm)
    return results


def _env_proxies(url: str) -> list[str]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    no_proxy = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
    if _host_matches_bypass(host, no_proxy):
        return []
    scheme = (parts.scheme or "https").lower()
    # Lowercase env vars take precedence over uppercase (standard curl/urllib convention).
    var_groups = (
        (("https_proxy", "HTTPS_PROXY"), ("all_proxy", "ALL_PROXY"), ("http_proxy", "HTTP_PROXY"))
        if scheme == "https"
        else ((f"{scheme}_proxy", f"{scheme.upper()}_PROXY"), ("all_proxy", "ALL_PROXY"))
    )
    results: list[str] = []
    for lower_name, upper_name in var_groups:
        raw = os.environ.get(lower_name)
        if raw is None:
            raw = os.environ.get(upper_name)
        if not raw:
            continue
        norm = normalize_proxy_url(raw)
        if not norm:
            continue
        if _is_loopback_https_proxy(norm):
            downgraded = _downgrade_https_proxy(norm)
            if downgraded and downgraded not in results:
                results.append(downgraded)
        if norm not in results:
            results.append(norm)
    return results


def resolve_routes(url: str, *, proxy_mode: str = "auto", proxy_url: str = "") -> list[tuple[str, str | None]]:
    """Build an ordered, deduplicated list of (route_label, proxy_url_or_None)."""
    mode = (proxy_mode or "auto").strip().lower()
    if mode == "direct":
        return [("direct", None)]
    if mode == "custom":
        norm = normalize_proxy_url(proxy_url, strict=True)
        routes: list[tuple[str, str | None]] = []
        if _is_loopback_https_proxy(norm):
            downgraded = _downgrade_https_proxy(norm)
            if downgraded:
                routes.append(("custom-proxy", downgraded))
        routes.append(("custom-proxy", norm))
        return routes

    routes = []
    seen: set[str | None] = set()

    def add(label: str, proxy: str | None):
        if proxy not in seen:
            seen.add(proxy)
            routes.append((label, proxy))

    wpad_candidate = False
    if sys.platform == "win32":
        ie = _winhttp_ie_config()
        pac_url = (ie.get("pac_url") or "").strip()
        if pac_url:
            for proxy in _winhttp_resolve_autoproxy(url, pac_url=pac_url):
                add("winhttp-pac", proxy)
        host = urlsplit(url).hostname or ""
        static_proxy = ie.get("proxy")
        if static_proxy and not _host_matches_bypass(host, ie.get("bypass")):
            for proxy in parse_windows_proxy_string(static_proxy, target_scheme=urlsplit(url).scheme or "https"):
                add("system-proxy", proxy)
        elif not static_proxy:
            for proxy in _windows_registry_proxies(url):
                add("system-proxy", proxy)
        if not routes and ie.get("auto_detect"):
            wpad_candidate = True
    elif sys.platform == "darwin":
        for proxy in _macos_system_proxies(url):
            add("system-proxy", proxy)

    for proxy in _env_proxies(url):
        add("env-proxy", proxy)

    # Always include direct fallback in auto mode (handles TUN VPNs and stale proxy configs).
    add("direct", None)

    # Only probe WPAD lazily if explicitly enabled with no static/PAC/env proxy;
    # keeping it after direct avoids adding 2-5s latency on normal home networks
    # where Windows' "Automatically detect settings" toggle is checked by default.
    if wpad_candidate:
        add("winhttp-wpad", "__WPAD__")

    return routes


def _classify_exception(exc: Exception, *, via_proxy: bool) -> tuple[str, str]:
    """Return (kind, sanitized_reason) without leaking secrets or URLs."""
    text = f"{type(exc).__name__}: {exc}".strip()
    lower = text.lower()
    if isinstance(exc, ssl.SSLError) or "certificate" in lower or "ssl" in lower or "tls" in lower:
        if via_proxy and ("wrong_version_number" in lower or "eof occurred in violation of protocol" in lower):
            return "proxy", f"proxy TLS handshake failed ({type(exc).__name__})"
        return "ssl", f"TLS verification error ({type(exc).__name__})"
    if httpx is not None and isinstance(exc, httpx.ProxyError):
        return "proxy", f"proxy connection failed ({type(exc).__name__})"
    if httpx is not None and isinstance(exc, httpx.TimeoutException):
        return "timeout", f"request timed out ({type(exc).__name__})"
    if isinstance(exc, TimeoutError) or "timed out" in lower or "timeout" in lower:
        return "timeout", f"request timed out ({type(exc).__name__})"
    if via_proxy and ("connection refused" in lower or "10061" in lower or "socks" in lower or "proxy" in lower):
        return "proxy", f"proxy unreachable ({type(exc).__name__})"
    if "getaddrinfo" in lower or "name or service not known" in lower or "nodename nor servname" in lower:
        return "dns", f"DNS lookup failed ({type(exc).__name__})"
    return "network", type(exc).__name__


class UpdateStreamResponse:
    """Streaming response adapter matching desktop/update_download.py's contract."""

    def __init__(self, client, response, stream_cm):
        self._client = client
        self._response = response
        self._stream_cm = stream_cm
        self._iter = response.iter_raw()
        self._buf = bytearray()
        self._eof = False
        self.status = response.status_code
        self.headers = response.headers

    def read(self, size: int = -1) -> bytes:
        try:
            if size is None or size < 0:
                chunks = [bytes(self._buf)] if self._buf else []
                self._buf.clear()
                if not self._eof:
                    for chunk in self._iter:
                        chunks.append(chunk)
                    self._eof = True
                return b"".join(chunks)
            if size == 0:
                return b""
            while len(self._buf) < size and not self._eof:
                try:
                    chunk = next(self._iter)
                    if chunk:
                        self._buf.extend(chunk)
                except StopIteration:
                    self._eof = True
                    break
            data = bytes(self._buf[:size])
            del self._buf[:size]
            return data
        except Exception as exc:
            if httpx is not None and isinstance(exc, httpx.HTTPError):
                kind, reason = _classify_exception(exc, via_proxy=False)
                raise UpdateNetworkError(reason, kind=kind) from exc
            raise

    def close(self):
        try:
            if self._stream_cm is not None:
                self._stream_cm.__exit__(None, None, None)
        finally:
            self._stream_cm = None
            if self._client is not None:
                self._client.close()
                self._client = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _make_client(proxy: str | None, *, connect_timeout: float, read_timeout: float, ssl_ctx: ssl.SSLContext):
    timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout, write=10.0, pool=10.0)
    return httpx.Client(
        proxy=proxy,
        verify=ssl_ctx,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        http2=False,
    )


def _expand_routes_for_attempt(url: str, routes: list[tuple[str, str | None]]):
    """Yield (label, proxy_or_None), resolving lazy WPAD only if reached."""
    emitted: set[str | None] = set()
    for label, proxy in routes:
        if proxy == "__WPAD__":
            for resolved in _winhttp_resolve_autoproxy(url, auto_detect=True):
                if resolved not in emitted:
                    emitted.add(resolved)
                    yield "winhttp-wpad", resolved
            continue
        if proxy not in emitted:
            emitted.add(proxy)
            yield label, proxy


def _open_with_redirects(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    proxy: str | None,
    ssl_ctx: ssl.SSLContext,
    connect_timeout: float,
    read_timeout: float,
    allowed_redirect=None,
    stream: bool = False,
    max_bytes: int | None = None,
):
    """Execute one request (optionally streaming) with strict hop-by-hop redirect validation."""
    current = url
    client = _make_client(proxy, connect_timeout=connect_timeout, read_timeout=read_timeout, ssl_ctx=ssl_ctx)
    try:
        for _ in range(MAX_REDIRECTS + 1):
            stream_cm = client.stream(method, current, headers=headers)
            response = stream_cm.__enter__()
            if response.status_code in {301, 302, 303, 307, 308} and "location" in response.headers:
                location = urljoin(current, response.headers["location"])
                if allowed_redirect is None:
                    if not stream:
                        status = response.status_code
                        resp_headers = {k.lower(): v for k, v in response.headers.items()}
                        stream_cm.__exit__(None, None, None)
                        client.close()
                        return (status, resp_headers, b""), current, None
                    stream_cm.__exit__(None, None, None)
                    raise UpdateHTTPError(response.status_code, "Unexpected redirect")
                stream_cm.__exit__(None, None, None)
                if not allowed_redirect(location):
                    raise ValueError("更新下载地址校验失败。")
                current = location
                continue
            if stream:
                return UpdateStreamResponse(client, response, stream_cm), current, None
            try:
                status = response.status_code
                resp_headers = {k.lower(): v for k, v in response.headers.items()}
                body = b""
                if method.upper() != "HEAD":
                    chunks = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if not chunk:
                            continue
                        total += len(chunk)
                        if max_bytes is not None and total > max_bytes:
                            raise ValueError("Release response too large")
                        chunks.append(chunk)
                    body = b"".join(chunks)
            finally:
                stream_cm.__exit__(None, None, None)
            client.close()
            return (status, resp_headers, body), current, None
        raise UpdateNetworkError("重定向次数过多。", kind="network")
    except Exception:
        client.close()
        raise


def request_url(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    max_bytes: int = 1024 * 1024,
    connect_timeout: float = 10.0,
    read_timeout: float = 15.0,
    proxy_mode: str = "auto",
    proxy_url: str = "",
    allowed_redirect=None,
    accept_redirects: bool = False,
) -> tuple[int, dict[str, str], bytes, str, dict]:
    """Fetch a bounded response across resolved routes.

    Returns (status_code, headers_lower_map, body_bytes, final_url, meta).
    Raises UpdateHTTPError on non-2xx responses from target, UpdateNetworkError
    on transport/TLS/proxy failures, or ValueError on size/redirect violations.
    """
    if httpx is None:
        return _urllib_fallback_request(
            url, method=method, headers=headers, max_bytes=max_bytes,
            timeout=read_timeout, allowed_redirect=allowed_redirect,
        )

    req_headers = dict(headers or {})
    ssl_ctx = build_ssl_context()
    routes = resolve_routes(url, proxy_mode=proxy_mode, proxy_url=proxy_url)
    attempts: list[dict] = []
    last_error: UpdateNetworkError | None = None
    last_http_error: UpdateHTTPError | None = None

    for label, proxy in _expand_routes_for_attempt(url, routes):
        started = time.monotonic()
        via_proxy = proxy is not None
        try:
            (status, resp_headers, body), final_url, _ = _open_with_redirects(
                method,
                url,
                headers=req_headers,
                proxy=proxy,
                ssl_ctx=ssl_ctx,
                connect_timeout=connect_timeout,
                read_timeout=read_timeout,
                allowed_redirect=allowed_redirect,
                stream=False,
                max_bytes=max_bytes,
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)

            attempt_info = {
                "route": label,
                "proxy": mask_proxy_url(proxy),
                "host": urlsplit(url).hostname or "",
                "status": status,
                "ms": elapsed_ms,
            }
            attempts.append(attempt_info)

            if 200 <= status < 300 or (accept_redirects and status in {301, 302, 303, 307, 308}):
                return status, resp_headers, body, final_url, {
                    "route": label,
                    "proxy": mask_proxy_url(proxy),
                    "attempts": attempts,
                }
            # Proxy gateway/auth failures should fall through to the next route.
            if via_proxy and status in PROXY_RETRY_STATUSES:
                last_error = UpdateNetworkError(
                    f"proxy returned HTTP {status}",
                    kind="proxy",
                    attempts=attempts,
                )
                continue
            last_http_error = UpdateHTTPError(status, f"HTTP {status}", attempts=attempts)
            raise last_http_error
        except ValueError:
            raise
        except UpdateHTTPError:
            raise
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            kind, reason = _classify_exception(exc, via_proxy=via_proxy)
            attempts.append({
                "route": label,
                "proxy": mask_proxy_url(proxy),
                "host": urlsplit(url).hostname or "",
                "error": kind,
                "detail": reason,
                "ms": elapsed_ms,
            })
            last_error = UpdateNetworkError(reason, kind=kind, attempts=attempts)
            continue

    if last_http_error is not None:
        raise last_http_error
    if last_error is not None:
        raise last_error
    raise UpdateNetworkError("未找到可用的网络连接路径。", kind="network", attempts=attempts)


def open_stream(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    connect_timeout: float = 12.0,
    read_timeout: float = 25.0,
    proxy_mode: str = "auto",
    proxy_url: str = "",
    allowed_redirect=None,
) -> UpdateStreamResponse:
    """Open a streaming HTTPS response across resolved routes with hop validation."""
    if httpx is None:
        return _urllib_fallback_stream(url, headers=headers, timeout=read_timeout, allowed_redirect=allowed_redirect)

    req_headers = dict(headers or {})
    ssl_ctx = build_ssl_context()
    routes = resolve_routes(url, proxy_mode=proxy_mode, proxy_url=proxy_url)
    attempts: list[dict] = []
    last_error: UpdateNetworkError | None = None

    for label, proxy in _expand_routes_for_attempt(url, routes):
        started = time.monotonic()
        via_proxy = proxy is not None
        try:
            stream_resp, _, _ = _open_with_redirects(
                "GET",
                url,
                headers=req_headers,
                proxy=proxy,
                ssl_ctx=ssl_ctx,
                connect_timeout=connect_timeout,
                read_timeout=read_timeout,
                allowed_redirect=allowed_redirect,
                stream=True,
            )
            elapsed_ms = int((time.monotonic() - started) * 1000)
            status = stream_resp.status
            attempts.append({
                "route": label,
                "proxy": mask_proxy_url(proxy),
                "host": urlsplit(url).hostname or "",
                "status": status,
                "ms": elapsed_ms,
            })
            if status in {200, 206}:
                return stream_resp
            stream_resp.close()
            if via_proxy and status in PROXY_RETRY_STATUSES:
                last_error = UpdateNetworkError(f"proxy returned HTTP {status}", kind="proxy", attempts=attempts)
                continue
            raise UpdateHTTPError(status, f"HTTP {status}", attempts=attempts)
        except ValueError:
            raise
        except UpdateHTTPError:
            raise
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            kind, reason = _classify_exception(exc, via_proxy=via_proxy)
            attempts.append({
                "route": label,
                "proxy": mask_proxy_url(proxy),
                "host": urlsplit(url).hostname or "",
                "error": kind,
                "detail": reason,
                "ms": elapsed_ms,
            })
            last_error = UpdateNetworkError(reason, kind=kind, attempts=attempts)
            continue

    if last_error is not None:
        raise last_error
    raise UpdateNetworkError("无法建立更新下载连接。", kind="network", attempts=attempts)


def _urllib_fallback_request(url, *, method="GET", headers=None, max_bytes=1024 * 1024, timeout=15, allowed_redirect=None):
    """Fallback when httpx is unavailable in a minimal environment."""
    ctx = build_ssl_context()
    handlers = [urllib.request.HTTPSHandler(context=ctx)]
    if allowed_redirect is not None:
        class _Redirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                if not allowed_redirect(newurl):
                    raise ValueError("更新下载地址校验失败。")
                return super().redirect_request(req, fp, code, msg, hdrs, newurl)
        handlers.append(_Redirect())
    req = urllib.request.Request(url, headers=dict(headers or {}), method=method)
    with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as resp:
        body = b"" if method.upper() == "HEAD" else resp.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("Release response too large")
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return getattr(resp, "status", 200), resp_headers, body, resp.geturl(), {"route": "urllib", "proxy": "system", "attempts": []}


def _urllib_fallback_stream(url, *, headers=None, timeout=20, allowed_redirect=None):
    ctx = build_ssl_context()
    handlers = [urllib.request.HTTPSHandler(context=ctx)]
    if allowed_redirect is not None:
        class _Redirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                if not allowed_redirect(newurl):
                    raise ValueError("更新下载地址校验失败。")
                return super().redirect_request(req, fp, code, msg, hdrs, newurl)
        handlers.append(_Redirect())
    req = urllib.request.Request(url, headers=dict(headers or {}))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)
