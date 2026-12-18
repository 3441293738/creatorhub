"""Patchright 浏览器管理器(多账号隔离版)。

每个账号一套**独立持久化 context**(launch_persistent_context):
  - 独立 user-data-dir(cookie/localStorage 天然隔离)
  - 独立代理 / UA / 视口 / 时区 / 指纹
常驻这些 context 并按 LRU 控制同时存活数量(省内存)。
登录/发布用同一 profile 的**有头** context(headless=False)。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional
from patchright.async_api import BrowserContext, async_playwright

_log = logging.getLogger("creatorhub.browser.manager")

from ..windowing import (CHROMIUM_WINDOW_CLASSES, bring_window_to_front,
                         capture_window_snapshot, discover_new_window_pids,
                         restore_windows_to_back, send_window_to_back)
from .adspower import AdsPowerCdpBackend, AdsPowerError
from .backends import (
    ACCOUNT_BROWSER_BACKENDS,
    ADSPOWER_BACKEND,
    DEFAULT_BACKEND,
    FINGERPRINT_CHROMIUM_BACKEND,
    LOCAL_BACKEND,
    BrowserBackendUnavailableError,
    FingerprintChromiumBackend,
)
from .identity import (
    Identity,
    build_user_agent_for_traits,
    fingerprint_script,
    resolve_effective_fingerprint_traits,
    webrtc_disable_script,
)
from .cdp import (CdpLaunchError, CdpProfileConflictError, CdpProxyError,
                  CdpProxyAuthController, XhsCdpBackend, profile_is_locked,
                  sync_profile_webrtc_preferences)
from .proxy import (HttpProxyAuthRelay, ProxyConfigError, ProxyPlan,
                    Socks5AuthRelay, try_proxy_plan)
from .storage_state import capture_context_storage_state
from .xhs_interaction import XhsInteractionPolicy, XhsVisibleActionGate

_PROXY_WEBRTC_ARGS = [
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--enforce-webrtc-ip-permission-check",
]

# Unprefixed www.rednote.com/explore & /login 302-redirect via EdgeOne to
# domestic www.xiaohongshu.com. Intercept both domestic xiaohongshu.com hosts
# and those unprefixed 302 entrypoints before Chromium follows the redirect.
_REDNOTE_DOMESTIC_GUARD_RE = re.compile(
    r"^https?://(?:"
    r"(?:[a-z0-9-]+\.)*xiaohongshu\.com(?::\d+)?(?:/|$)"
    r"|(?:www\.)?rednote\.com/(?:explore|login)(?:[/?#]|$)"
    r")",
    re.IGNORECASE,
)


async def install_rednote_domain_guard(ctx: Any) -> None:
    """Block domestic ``xiaohongshu.com`` leakage inside a Rednote BrowserContext."""
    if ctx is None or getattr(ctx, "_rednote_domain_guard_installed", False):
        return
    route_fn = getattr(ctx, "route", None)
    if not callable(route_fn):
        return
    from ..platforms.rednote.domains import FRONT_HOME_PAGE_URL

    async def _guard(route):
        req = route.request
        is_main_nav = False
        try:
            is_main_nav = (
                bool(req.is_navigation_request())
                and req.frame == req.frame.page.main_frame
            )
        except Exception:
            is_main_nav = getattr(req, "resource_type", "") == "document"
        if is_main_nav:
            body = (
                '<!doctype html><meta charset="utf-8">'
                f'<meta http-equiv="refresh" content="0;url={FRONT_HOME_PAGE_URL}">'
                f"<script>location.replace({json.dumps(FRONT_HOME_PAGE_URL)});</script>"
            )
            await route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                body=body,
            )
            return
        await route.abort()

    with suppress(Exception):
        await route_fn(_REDNOTE_DOMESTIC_GUARD_RE, _guard)
        setattr(ctx, "_rednote_domain_guard_installed", True)

# 存量 legacy 账号必须保持原来的启动参数，避免已建立的浏览器画像突然漂移。
_LEGACY_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    # 关键:禁止 WebRTC 走非代理 UDP。否则真实 Chromium 会通过 STUN 直接暴露宿主
    # 公网/内网 IP,绕过我们在 HTTP 层设的账号代理 —— 所有号在 WebRTC 上露同一真实
    # 出口 IP,一号一代理的防关联就白做了。这个 flag 让 WebRTC 只认代理路径。
    *_PROXY_WEBRTC_ARGS,
]

# storage_state 里允许注入的 Cookie 字段(Patchright add_cookies 接受的键)
_COOKIE_KEYS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")

# 第三方可视化环境体检页。它只负责向用户展示当前浏览器实际暴露的 IP、
# WebRTC、时区和浏览器指纹，不参与平台登录判定，也不作为“风控通过”证明。
ENVIRONMENT_CHECK_URL = "https://www.browserscan.net/zh"
_ENVIRONMENT_CHECK_MARKER_VERSION = 1
_ENVIRONMENT_CHECK_MARKER = "environment-check.json"


class BrowserProfileConflictError(RuntimeError):
    """账号 Profile 已被另一个 CreatorHub 进程占用。"""


def is_browser_launch_closed_error(exc: Exception) -> bool:
    """Return True when Playwright/Patchright reports an immediate browser launch crash/exit."""
    name = type(exc).__name__
    lower = str(exc or "").lower()
    if name == "TargetClosedError":
        return True
    return any(
        marker in lower
        for marker in (
            "target page, context or browser has been closed",
            "browser has been closed",
            "launch_persistent_context",
        )
    )


def _extract_browser_log_tail(raw: str) -> str:
    """Strip verbose <launching> CLI flags and keep only the concise stderr/exit tail."""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    marker = "browser logs:"
    idx = text.lower().find(marker)
    if idx < 0:
        return ""
    body = text[idx + len(marker):]
    candidates: list[str] = []
    priority: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if (
            low.startswith("<launching>")
            or low.startswith("<launched>")
            or low.startswith("call log:")
            or low.startswith("- launching")
        ):
            continue
        cleaned = re.sub(r"^\[pid=\d+\](?:\[(?:err|out)\])?\s*", "", line).strip()
        cleaned = re.sub(r"(https?|socks5)://[^/@\s]+@", r"\1://***@", cleaned, flags=re.IGNORECASE)
        if not cleaned:
            continue
        candidates.append(cleaned)
        if any(
            kw in cleaned.lower()
            for kw in (
                "error",
                "fatal",
                "failed",
                "denied",
                "sandbox",
                "exitcode",
                "exit code",
                "existing browser session",
                "processsingleton",
                "cannot",
                "unable",
            )
        ):
            priority.append(cleaned)
    chosen = priority[-2:] if priority else candidates[-2:]
    if not chosen:
        return ""
    merged = " | ".join(chosen)
    return merged[:180] + ("…" if len(merged) > 180 else "")


def format_browser_launch_error(exc: Exception) -> str:
    """Translate raw Patchright/Chromium launch exceptions into concise, actionable Chinese hints.

    Returns an empty string when *exc* is not a recognized browser launch/profile error so callers
    can keep their own domain-specific formatting.
    """
    if isinstance(exc, BrowserProfileConflictError):
        return (
            "账号浏览器目录正被占用，请先关闭该账号已打开的浏览器窗口"
            "（或在任务管理器结束残留的 chrome.exe）后重试。"
        )
    raw = str(exc or "").strip()
    lower = raw.lower()
    if "chrome profile is already in use" in lower or "profile 已被其他进程占用" in raw:
        return (
            "账号浏览器目录正被占用，请先关闭该账号已打开的浏览器窗口"
            "（或在任务管理器结束残留的 chrome.exe）后重试。"
        )
    if "executable doesn't exist" in lower or "executable does not exist" in lower:
        return "未找到可用的浏览器内核文件，请前往「浏览器内核」下载独立内核，或安装系统 Chrome 后重试。"
    if any(
        marker in lower
        for marker in (
            "page crashed",
            "target crashed",
            "target.targetcrashed",
            "sigsegv",
            "segv_accerr",
            "aw, snap",
        )
    ):
        return (
            "浏览器标签页渲染进程意外崩溃（常见于 Fingerprint Chromium 150.0.7871.186 开启 Canvas 噪点伪装后的像素读回缺陷）："
            "请确认已在「浏览器内核」刷新内核版本以启用自动防崩保护，或在账号「设备指纹配置 → 高级设置」中将 Canvas 设为关闭，"
            "也可切换至 148 内核或系统 Chrome。"
        )
    if not is_browser_launch_closed_error(exc):
        return ""

    tail = _extract_browser_log_tail(raw)
    tail_low = tail.lower()
    # 仅基于去除 <launching> 命令行后的实际错误输出分类，避免被启动参数里的关键字误伤
    header = raw.split("Browser logs:", 1)[0].lower()
    diag_text = f"{header}\n{tail_low}"

    if any(k in diag_text for k in ("existing browser session", "processsingleton", "正在现有的浏览器会话中打开")):
        summary = (
            "系统 Chrome 将启动请求转发给了已有会话并立即退出：请先在任务管理器彻底结束所有 chrome.exe 进程"
            "（或检查本机是否被组策略固定了 UserDataDir），也可以直接切到顶部「浏览器内核」改用独立开源内核。"
        )
    elif any(k in diag_text for k in ("sandbox", "appcontainer", "0xc0000022", "access is denied", "permission denied")):
        summary = (
            "浏览器沙箱或目录权限初始化失败（常见于 Administrator 账号、用户目录 Chrome 或杀软拦截）："
            "请将 CreatorHub 加入杀软白名单、避免以管理员兼容模式运行 Chrome，或在顶部「浏览器内核」改用独立开源内核。"
        )
    elif any(k in diag_text for k in ("gpu_process", "directcomposition", "vulkan", "d3d11")):
        summary = (
            "浏览器图形渲染初始化失败（常见于云服务器、远程桌面或显卡驱动异常）："
            "建议切到顶部「浏览器内核」下载并使用独立开源内核。"
        )
    else:
        summary = (
            "浏览器刚启动就意外关闭（常见原因：杀毒软件拦截、系统 Chrome 残留进程或半更新状态、"
            "或 Administrator/云服务器权限受限）。建议：① 结束任务管理器中残留的 chrome.exe 并将本软件加入杀软白名单；"
            "② 切到顶部「浏览器内核」下载并使用独立开源内核。"
        )

    if tail:
        return f"{summary}（底层日志：{tail}；完整日志可在「设置 → 日志与诊断」查看）"
    return f"{summary}（完整日志可在「设置 → 日志与诊断」查看）"


class _ProfileProcessLock:
    """Small cross-platform advisory lock kept for a browser context's lifetime."""

    def __init__(self, profile_dir: Path):
        self.path = profile_dir / ".browser.lock"
        self._fh = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        fh = self.path.open("r+b", buffering=0)
        if self.path.stat().st_size == 0:
            fh.write(b" ")
            fh.flush()
        fh.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, IOError):
            fh.close()
            raise BrowserProfileConflictError(
                f"账号浏览器 Profile 已被其他进程占用: {self.path.parent}") from None
        try:
            payload = json.dumps({"pid": os.getpid(), "locked_at": time.time()}) \
                .encode("utf-8")
            fh.seek(0)
            fh.write(payload)
            fh.truncate()
            fh.flush()
        except Exception:
            pass
        self._fh = fh

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        fh.close()


def _parse_proxy(s: str) -> Optional[Dict[str, str]]:
    """把标准代理 URL 或服务商导出格式解析成 Patchright proxy 配置。"""
    plan = try_proxy_plan(s)
    return plan.playwright() if plan else None


def normalize_proxy(s: str) -> str:
    """把用户输入规范成带协议头的代理 URL(httpx 必须带 scheme)。
    服务商导出格式统一为 URL；裸 host:port 默认 HTTP；保留账号密码。
    无效或有歧义的输入原样返回，由调用方执行校验。
    例:'1.2.3.4:8080' -> 'http://1.2.3.4:8080'。"""
    s = (s or "").strip()
    plan = try_proxy_plan(s)
    return plan.normalized if plan else s


def _sanitize_cookies(cookies: List[dict]) -> List[dict]:
    out = []
    for c in cookies:
        if not c.get("name"):
            continue
        ck = {k: c[k] for k in _COOKIE_KEYS if k in c}
        if ck.get("sameSite") not in ("Strict", "Lax", "None"):
            ck.pop("sameSite", None)
        out.append(ck)
    return out


def _cookie_key(cookie: dict) -> tuple[str, str, str]:
    """Cookie identity used when merging DB storage_state into a profile."""
    return (
        str(cookie.get("name") or ""),
        str(cookie.get("domain") or "").lstrip(".").lower(),
        str(cookie.get("path") or "/"),
    )


def _cookie_expired(cookie: dict, now: float) -> bool:
    expires = cookie.get("expires")
    if expires is None or isinstance(expires, bool):
        return False
    try:
        val = float(expires)
    except (TypeError, ValueError):
        return False
    return val > 0 and val <= now


def _bridge_cookies(states: tuple, existing: List[dict] | None = None) -> List[dict]:
    """Return usable storage_state cookies missing from the live profile.

    Chromium removes session cookies when a persistent context is closed.  A
    profile can therefore be non-empty while an auth cookie captured in
    ``storage_state`` is already absent.  This is common for Channels'
    ``_finder_auth``/``sessionid`` hand-off from the headed login context to
    the background context.

    Existing non-empty, unexpired profile cookies win so an older DB snapshot
    never overwrites a cookie Chromium has refreshed since the last snapshot,
    while empty or expired leftovers on disk cannot block restoring a valid
    session cookie.
    """
    now = time.time()
    existing_keys = {
        _cookie_key(c)
        for c in (existing or [])
        if isinstance(c, dict)
        and str(c.get("value") or "").strip()
        and not _cookie_expired(c, now)
    }
    candidates: Dict[tuple[str, str, str], dict] = {}
    for raw_state in states or ():
        try:
            cookies = json.loads(raw_state or "{}").get("cookies") or []
        except Exception:
            continue
        for cookie in _sanitize_cookies(cookies):
            key = _cookie_key(cookie)
            if not key[0] or key in existing_keys:
                continue
            if not str(cookie.get("value") or "").strip():
                continue
            if _cookie_expired(cookie, now):
                continue
            candidates[key] = cookie
    return list(candidates.values())


class BrowserManager:
    def __init__(self, default_ua: str, profiles_root: str = "./data/profiles",
                 max_live: int = 6, native_ua_callback=None,
                 xhs_browser_mode: str = "auto",
                 xhs_cdp_idle_seconds: int | None = None,
                 resident_sessions: bool = True,
                 session_idle_seconds: int = 1800,
                 native_write_gate_enabled: bool = False,
                 native_write_require_system_chrome: bool = True,
                 native_write_require_verified_proxy: bool = True,
                 native_write_proxy_max_age_seconds: int = 86400,
                 browser_exit_probe_url: str = "https://ipinfo.io/json",
                 browser_backend: str = LOCAL_BACKEND,
                 force_headed: bool = False,
                 fingerprint_chromium_path: str = "",
                 fingerprint_chromium_allow_headless: bool = False,
                 fingerprint_chromium_platform: str = "auto",
                 fingerprint_chromium_runtimes: list[dict] | None = None,
                 fingerprint_default_runtime_id: str = "",
                 adspower_api_url: str = "http://127.0.0.1:50325",
                 adspower_api_key: str = "",
                 adspower_close_on_idle: bool = True,
                 douyin_read_session_callback=None):
        self.default_ua = default_ua
        self.profiles_root = profiles_root
        self.max_live = max(1, max_live)
        self.force_headed = bool(force_headed)
        self.adspower_api_url = str(adspower_api_url or "http://127.0.0.1:50325").strip().rstrip("/")
        self.adspower_api_key = str(adspower_api_key or "").strip()
        self.adspower_close_on_idle = bool(adspower_close_on_idle)
        self._native_ua_callback = native_ua_callback
        self._douyin_read_session_callback = douyin_read_session_callback
        # ``playwright`` 是 1.61 以前配置文件使用的后端名；读取时平滑
        # 迁移到 Patchright，避免升级后意外切回 auto/CDP。
        requested_mode = "patchright" if xhs_browser_mode == "playwright" else xhs_browser_mode
        self.xhs_browser_mode = (
            requested_mode if requested_mode in {"auto", "cdp", "patchright"}
            else "auto"
        )
        # ``xhs_cdp_idle_seconds`` is the pre-resident-session option name.
        # Keep accepting it so existing config files and integrations retain
        # their exact timeout while all account browser backends now share the
        # same lifecycle policy.
        if xhs_cdp_idle_seconds is not None:
            session_idle_seconds = xhs_cdp_idle_seconds
        self.resident_sessions = bool(resident_sessions)
        self.session_idle_seconds = max(0, int(session_idle_seconds))
        self.xhs_cdp_idle_seconds = self.session_idle_seconds
        self.native_write_gate_enabled = bool(native_write_gate_enabled)
        self.native_write_require_system_chrome = bool(
            native_write_require_system_chrome)
        self.native_write_require_verified_proxy = bool(
            native_write_require_verified_proxy)
        self.native_write_proxy_max_age_seconds = max(
            0, int(native_write_proxy_max_age_seconds))
        self.browser_exit_probe_url = str(browser_exit_probe_url or "").strip()
        requested_backend = str(browser_backend or LOCAL_BACKEND).strip().lower()
        self.default_browser_backend = (
            requested_backend
            if requested_backend in {LOCAL_BACKEND, FINGERPRINT_CHROMIUM_BACKEND}
            else LOCAL_BACKEND
        )
        self._fingerprint_backends: Dict[str, FingerprintChromiumBackend] = {}
        self._fingerprint_runtime_enabled: Dict[str, bool] = {}
        self.default_fingerprint_runtime_id = str(
            fingerprint_default_runtime_id or "").strip()
        if fingerprint_chromium_path:
            configured_id = self.default_fingerprint_runtime_id or "configured"
            self.register_fingerprint_runtime(
                configured_id, fingerprint_chromium_path,
                allow_headless=fingerprint_chromium_allow_headless,
                platform=fingerprint_chromium_platform,
                label="Fingerprint Chromium · 开源内核",
                enabled=True,
            )
            if not self.default_fingerprint_runtime_id:
                self.default_fingerprint_runtime_id = configured_id
        for runtime in fingerprint_chromium_runtimes or []:
            runtime_id = str(runtime.get("runtime_id") or "").strip()
            if not runtime_id:
                continue
            self.register_fingerprint_runtime(
                runtime_id,
                str(runtime.get("executable_path") or ""),
                allow_headless=bool(runtime.get("allow_headless", False)),
                platform=str(runtime.get("platform") or "auto"),
                version=str(runtime.get("version") or ""),
                label=str(runtime.get("name") or ""),
                enabled=bool(runtime.get("enabled", True)),
            )
            if runtime.get("is_default"):
                self.default_fingerprint_runtime_id = runtime_id
        if not self.default_fingerprint_runtime_id and self._fingerprint_backends:
            self.default_fingerprint_runtime_id = next(iter(self._fingerprint_backends))
        # Compatibility alias retained for callers/tests written for one runtime.
        self._fingerprint_backend = self._default_fingerprint_backend()
        self._pw = None
        self._contexts: Dict[Any, BrowserContext] = {}   # key -> 持久化 context
        self._startup_pages: Dict[Any, tuple] = {}
        self._douyin_api_observers: Dict[Any, tuple] = {}
        self._cdp_sessions: Dict[Any, Any] = {}
        self._adspower_sessions: Dict[Any, Any] = {}
        self._external_preexisting_pages: Dict[Any, tuple] = {}
        self._backend_by_key: Dict[Any, str] = {}
        self._headless_by_key: Dict[Any, bool] = {}
        self._platform_by_key: Dict[Any, str] = {}
        self._browser_pids_by_key: Dict[Any, tuple[int, ...]] = {}
        self._background_headed_keys: set[Any] = set()
        self._recent_storage_states: Dict[Any, tuple[float, dict]] = {}
        self._runtime_by_key: Dict[Any, str] = {}
        self._fallback_reason_by_key: Dict[Any, str] = {}
        self._proxy_signature_by_key: Dict[Any, str] = {}
        self._profile_dir_by_key: Dict[Any, str] = {}
        self._proxy_relays: Dict[Any, HttpProxyAuthRelay | Socks5AuthRelay] = {}
        self._profile_process_locks: Dict[Any, _ProfileProcessLock] = {}
        self._cdp_backend = None
        self._adspower_backend: AdsPowerCdpBackend | None = None
        self.xhs_interaction = XhsInteractionPolicy()
        self._xhs_visible_gate = XhsVisibleActionGate()
        self._xhs_page_locks: Dict[Any, asyncio.Lock] = {}
        self._task_pages: Dict[Any, Any] = {}
        self._last_used: Dict[Any, float] = {}
        self._locks: Dict[Any, asyncio.Lock] = {}
        self._cv_lock = asyncio.Lock()                   # 保护 context 字典的创建/驱逐
        self._chrome_major: Optional[int] = None         # 实际 Chromium 大版本(启动时探测)
        # 优先使用机器上安装的稳定版 Chrome；没有时回退到 Patchright
        # 附带的 Chrome for Testing。登录窗口因此更接近用户日常浏览器环境。
        self._browser_channel: Optional[str] = None
        # Windows 某些 Administrator / 权限受限主机在开启沙箱时会瞬间闪退；
        # 一旦触发降级重试并成功，本进程后续启动自动跳过沙箱避免反复崩溃。
        self._win_sandbox_disabled: bool = False

    def configure_adspower(
            self, *, api_url: str, api_key: str = "",
            close_on_idle: bool = True) -> None:
        self.adspower_api_url = str(api_url or "http://127.0.0.1:50325").strip().rstrip("/")
        self.adspower_api_key = str(api_key or "").strip()
        self.adspower_close_on_idle = bool(close_on_idle)
        if self._adspower_backend is not None:
            self._adspower_backend.configure(
                api_url=self.adspower_api_url,
                api_key=self.adspower_api_key,
                close_on_idle=self.adspower_close_on_idle,
            )

    def register_fingerprint_runtime(
            self, runtime_id: str, executable_path: str, *,
            allow_headless: bool = False, platform: str = "auto",
            version: str = "", label: str = "", enabled: bool = True) -> None:
        runtime_id = str(runtime_id or "").strip()
        if not runtime_id:
            raise ValueError("runtime_id 不能为空")
        backend = FingerprintChromiumBackend(
            executable_path,
            allow_headless=allow_headless,
            platform=platform,
            runtime_id=runtime_id,
            version=version,
            label=label,
        )
        if not str(label or "").strip():
            backend.label = f"Fingerprint Chromium {backend.version or runtime_id}"
        self._fingerprint_backends[runtime_id] = backend
        self._fingerprint_runtime_enabled[runtime_id] = bool(enabled)
        if enabled and not self.default_fingerprint_runtime_id:
            self.default_fingerprint_runtime_id = runtime_id
        self._fingerprint_backend = self._default_fingerprint_backend()

    def unregister_fingerprint_runtime(self, runtime_id: str) -> None:
        runtime_id = str(runtime_id or "").strip()
        self._fingerprint_backends.pop(runtime_id, None)
        self._fingerprint_runtime_enabled.pop(runtime_id, None)
        if self.default_fingerprint_runtime_id == runtime_id:
            self.default_fingerprint_runtime_id = next(
                (key for key in self._fingerprint_backends
                 if self._fingerprint_runtime_enabled.get(key, False)), "")
        self._fingerprint_backend = self._default_fingerprint_backend()

    def set_default_fingerprint_runtime(self, runtime_id: str) -> None:
        runtime_id = str(runtime_id or "").strip()
        if runtime_id not in self._fingerprint_backends:
            raise ValueError("内核运行时不存在")
        if not self._fingerprint_runtime_enabled.get(runtime_id, False):
            raise ValueError("内核运行时已停用")
        self.default_fingerprint_runtime_id = runtime_id
        self._fingerprint_backend = self._default_fingerprint_backend()

    def clear_default_fingerprint_runtime(self) -> None:
        self.default_fingerprint_runtime_id = ""
        self._fingerprint_backend = self._default_fingerprint_backend()

    def _default_fingerprint_backend(self) -> FingerprintChromiumBackend:
        backend = self._fingerprint_backends.get(
            self.default_fingerprint_runtime_id)
        if backend is not None:
            return backend
        for runtime_id, candidate in self._fingerprint_backends.items():
            if self._fingerprint_runtime_enabled.get(runtime_id, False):
                return candidate
        return FingerprintChromiumBackend("")

    def _available_fingerprint_runtime_ids(self) -> List[str]:
        return [
            runtime_id
            for runtime_id, backend in self._fingerprint_backends.items()
            if self._fingerprint_runtime_enabled.get(runtime_id, False)
            and backend.available
        ]

    def _has_available_fingerprint_runtime(self) -> bool:
        return bool(self._available_fingerprint_runtime_ids())

    def pick_runtime_for_seed(self, fp_seed: str = "") -> str:
        """为新建账号确定性挑选一个已启用且可用的指纹内核（多内核时自动分散）。"""
        available = self._available_fingerprint_runtime_ids()
        if not available:
            return self.default_fingerprint_runtime_id
        if len(available) == 1:
            return available[0]
        digest = hashlib.sha256(
            f"creatorhub-rt-v1|{fp_seed or '0'}".encode("utf-8")
        ).digest()
        idx = int.from_bytes(digest[:4], "big") % len(available)
        return available[idx]

    def effective_fingerprint_runtime_id(self, identity: Identity) -> str:
        requested = str(
            getattr(identity, "browser_runtime_id", "") or "").strip()
        return requested or self.default_fingerprint_runtime_id

    def _fingerprint_backend_for(
            self, identity: Identity, *, require_available: bool = True,
            ) -> FingerprintChromiumBackend:
        runtime_id = self.effective_fingerprint_runtime_id(identity)
        backend = self._fingerprint_backends.get(runtime_id)
        if backend is None:
            raise BrowserBackendUnavailableError(
                f"账号选择的内核运行时不存在: {runtime_id or '未配置'}")
        if not self._fingerprint_runtime_enabled.get(runtime_id, False):
            raise BrowserBackendUnavailableError(
                f"账号选择的内核运行时已停用: {runtime_id}")
        if require_available and not backend.available:
            raise BrowserBackendUnavailableError(backend.unavailable_reason)
        return backend

    @staticmethod
    def _runtime_profile_dir(identity: Identity, runtime_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", runtime_id or "default")
        return Path(identity.profile_dir) / "runtimes" / safe

    def _environment_profile_dir(self, identity: Identity) -> Path:
        """Return the exact persistent directory that owns this environment."""
        if self.effective_browser_backend(identity) == FINGERPRINT_CHROMIUM_BACKEND:
            return self._runtime_profile_dir(
                identity, self.effective_fingerprint_runtime_id(identity))
        return Path(identity.profile_dir)

    def _environment_check_signature(self, identity: Identity) -> str:
        effective = self.effective_browser_backend(identity)
        runtime_id = (
            self.effective_fingerprint_runtime_id(identity)
            if effective == FINGERPRINT_CHROMIUM_BACKEND else ""
        )
        return self._context_signature(
            identity, effective, runtime_id,
            self.proxy_signature(identity.proxy),
            runtime_version=self._runtime_version_for(effective, runtime_id),
        )

    def _environment_check_marker_path(self, identity: Identity) -> Path:
        # 放在账号 Profile 内的 CreatorHub 专用子目录中，仍随独立环境迁移，
        # 也不会写入系统盘或共享全局目录。
        return (
            self._environment_profile_dir(identity)
            / ".creatorhub" / _ENVIRONMENT_CHECK_MARKER
        )

    def environment_check_status(self, identity: Identity) -> Dict[str, Any]:
        """Return the environment-check prompt state without launching a browser.

        A marker is valid only for the complete environment signature. Changing
        runtime, proxy, viewport or fingerprint settings therefore makes the
        next visible user session show the diagnostic page again.
        """
        effective = self.effective_browser_backend(identity)
        enabled = effective in {FINGERPRINT_CHROMIUM_BACKEND, ADSPOWER_BACKEND}
        base: Dict[str, Any] = {
            "enabled": enabled,
            "provider": "environment-check",
            "url": ENVIRONMENT_CHECK_URL,
            "required": False,
            "last_opened_at": None,
            "reason": "not_fingerprint_environment" if not enabled else "",
        }
        if not enabled:
            return base
        if effective == ADSPOWER_BACKEND:
            base["reason"] = "manual_only"
            return base
        marker_path = self._environment_check_marker_path(identity)
        marker: Dict[str, Any] = {}
        if marker_path.exists():
            try:
                loaded = json.loads(marker_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    marker = loaded
            except (OSError, ValueError, TypeError):
                marker = {}
        expected = self._environment_check_signature(identity)
        valid = (
            marker.get("version") == _ENVIRONMENT_CHECK_MARKER_VERSION
            and marker.get("signature") == expected
        )
        base["required"] = not valid
        base["last_opened_at"] = marker.get("opened_at") or None
        if valid:
            base["reason"] = "already_opened"
        elif marker:
            base["reason"] = "environment_changed"
        else:
            base["reason"] = "new_environment"
        return base

    def _mark_environment_check_opened(self, identity: Identity) -> None:
        marker_path = self._environment_check_marker_path(identity)
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": _ENVIRONMENT_CHECK_MARKER_VERSION,
            "signature": self._environment_check_signature(identity),
            "opened_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "provider": "environment-check",
            "url": ENVIRONMENT_CHECK_URL,
        }
        temporary = marker_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.replace(marker_path)

    async def open_environment_check(
            self, identity: Identity, *, context: BrowserContext | None = None,
            force: bool = False, bring_to_front: bool = False):
        """Open the environment diagnostic page in a separate tab.

        The native startup ``about:blank`` tab is intentionally preserved. XHS
        login relies on that tab for its first platform navigation; consuming it
        for the diagnostic site would make the subsequent login tab behave
        differently. The caller owns the returned page/context lifetime.
        """
        status = self.environment_check_status(identity)
        if not status["enabled"] or (not force and not status["required"]):
            return None
        ctx = context or await self.context_for(identity)
        page = await ctx.new_page()
        try:
            # ``commit`` keeps the login path responsive while the diagnostic
            # page continues rendering its detailed checks in the visible tab.
            await page.goto(
                ENVIRONMENT_CHECK_URL, wait_until="commit", timeout=12_000)
            self._mark_environment_check_opened(identity)
            if bring_to_front:
                with suppress(Exception):
                    await page.bring_to_front()
            return page
        except Exception:
            with suppress(Exception):
                await page.close()
            raise

    async def start(self):
        self._pw = await async_playwright().start()
        self._chrome_major = await self._detect_chrome_major()
        self._cdp_backend = XhsCdpBackend(
            self._pw, self.profiles_root)
        self._adspower_backend = AdsPowerCdpBackend(
            self._pw,
            api_url=self.adspower_api_url,
            api_key=self.adspower_api_key,
            close_on_idle=self.adspower_close_on_idle,
        )

    async def _detect_chrome_major(self) -> Optional[int]:
        """选择可用浏览器并探测其 Chromium 大版本。

        优先系统稳定版 Chrome，缺失时使用 Patchright bundled Chromium。
        账号 UA 池写死了 Chrome 版本,但真实内核可能是另一版本 —— 二者不一致时,
        Sec-CH-UA 请求头 / navigator.userAgentData 由真实内核发出,会和 UA 字符串对不上,
        成为自动化特征。这里读一次真实 UA,后续把账号 UA 的版本号归一到它。"""
        for channel in ("chrome", None):
            launch_kwargs: Dict[str, Any] = {
                "headless": True,
                "timeout": 8000,
            }
            if channel:
                launch_kwargs["channel"] = channel
            try:
                browser = await self._pw.chromium.launch(**launch_kwargs)
            except Exception:
                continue
            self._browser_channel = channel
            try:
                pg = await browser.new_page()
                ua = await pg.evaluate("navigator.userAgent")
                m = re.search(r"Chrome/(\d+)", ua or "")
                return int(m.group(1)) if m else None
            except Exception:
                return None
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass
        self._browser_channel = None
        return None

    def _normalize_ua(self, ua: str) -> str:
        """把账号 UA 的 Chrome/Edg 大版本对齐到真实内核版本(未探测到则原样返回)。"""
        ua = str(ua or "").replace("HeadlessChrome/", "Chrome/")
        if not self._chrome_major or not ua:
            return ua
        v = self._chrome_major
        ua = re.sub(r"Chrome/\d+", f"Chrome/{v}", ua)
        ua = re.sub(r"Edg/\d+", f"Edg/{v}", ua)
        return ua

    def environment_snapshot(self, identity: Identity, *, headless: bool) -> Dict[str, Any]:
        """返回不含代理凭据的浏览器环境诊断信息。"""
        backend = self._backend_by_key.get(identity.key)
        if backend is None:
            effective = self.effective_browser_backend(identity)
            if effective == ADSPOWER_BACKEND:
                backend = ADSPOWER_BACKEND
            elif effective == FINGERPRINT_CHROMIUM_BACKEND:
                backend = FINGERPRINT_CHROMIUM_BACKEND
            else:
                backend = "cdp" if self._uses_xhs_cdp(identity) else "patchright"
        is_cdp = backend == "cdp"
        is_adspower = backend == ADSPOWER_BACKEND
        is_fingerprint = backend == FINGERPRINT_CHROMIUM_BACKEND
        runtime_id = ""
        runtime_version = ""
        runtime_label = ""
        external_profile_id = str(getattr(identity, "external_profile_id", "") or "").strip()
        external_profile_name = str(getattr(identity, "external_profile_name", "") or "").strip()
        fingerprint_backend = self._fingerprint_backend
        if is_fingerprint:
            runtime_id = self._runtime_by_key.get(
                identity.key, self.effective_fingerprint_runtime_id(identity))
            fingerprint_backend = self._fingerprint_backends.get(
                runtime_id, self._fingerprint_backend)
            runtime_version = fingerprint_backend.version
            runtime_label = fingerprint_backend.label
        fallback_reason = self._fallback_reason_by_key.get(identity.key, "")
        # Diagnostics are user-facing, never a transport for debugger URLs or
        # proxy credentials.
        fallback_reason = re.sub(
            r"\b(?:ws|wss)://\S+", "[CDP endpoint]", fallback_reason,
            flags=re.IGNORECASE)
        fallback_reason = re.sub(
            r"\b127\.0\.0\.1:\d+(?:/\S*)?", "[loopback endpoint]",
            fallback_reason)
        fallback_reason = re.sub(
            r"(https?|socks5)://[^/@\s]+@", r"\1://***@",
            fallback_reason, flags=re.IGNORECASE)
        fallback = bool(fallback_reason)
        adspower_label = (
            f"AdsPower · {external_profile_name or external_profile_id}"
            if (external_profile_name or external_profile_id)
            else "AdsPower"
        )
        backend_label = (
            adspower_label if is_adspower
            else "系统 Chrome · CDP" if is_cdp
            else runtime_label if is_fingerprint
            else "Patchright Chromium · 回退" if fallback
            else "Patchright Chromium"
        )
        snapshot = {
            "browser": (
                "adspower" if is_adspower
                else "chrome" if is_cdp
                else "fingerprint-chromium" if is_fingerprint
                else (self._browser_channel or "chromium")
            ),
            "chrome_major": (
                None if is_adspower
                else int(runtime_version.split(".", 1)[0])
                if is_fingerprint and runtime_version.split(".", 1)[0].isdigit()
                else None if is_fingerprint else self._chrome_major),
            "headless": (
                False if (is_cdp or is_adspower or self.force_headed)
                else bool(headless and fingerprint_backend.allow_headless)
                if is_fingerprint else bool(headless)
            ),
            "identity_mode": identity.identity_mode,
            "profile_dir": (
                "" if is_adspower
                else str(self._runtime_profile_dir(identity, runtime_id))
                if is_fingerprint else identity.profile_dir),
            "has_proxy": True if is_adspower else bool(str(identity.proxy or "").strip()),
            "external_managed": is_adspower,
            "backend": backend,
            "backend_label": backend_label,
            "fallback": fallback,
            "fallback_reason": fallback_reason,
        }
        if is_fingerprint:
            compat = fingerprint_backend.compat_profile
            snapshot["runtime_id"] = runtime_id
            snapshot["runtime_version"] = runtime_version
            snapshot["compat_auto_disable_spoofing"] = list(
                compat["auto_disable_spoofing"])
            snapshot["compat_note"] = str(compat["note"] or "")
            snapshot["compat_warnings"] = list(compat["warnings"])
        if is_adspower:
            snapshot["external_profile_id"] = external_profile_id
            snapshot["external_profile_name"] = external_profile_name
        return snapshot

    def _sec_ch_ua_headers(self, ua: str) -> Optional[Dict[str, str]]:
        """按归一后的 UA 生成一致的 Client Hints 头,覆盖真实内核默认发出的值。"""
        v = self._chrome_major
        if not v:
            return None
        if "Edg/" in ua:
            brands = (f'"Chromium";v="{v}", "Microsoft Edge";v="{v}", '
                      f'"Not?A_Brand";v="99"')
        else:
            brands = (f'"Chromium";v="{v}", "Google Chrome";v="{v}", '
                      f'"Not?A_Brand";v="99"')
        platform = ('"macOS"' if "Mac OS" in ua
                    else '"Linux"' if "Linux" in ua and "Android" not in ua
                    else '"Windows"')
        return {"sec-ch-ua": brands, "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": platform}

    async def stop(self):
        async with self._cv_lock:
            for key in list(self._contexts):
                await self._close_key_unlocked(key)
            self._background_headed_keys.clear()
            self._recent_storage_states.clear()
        if self._pw:
            await self._pw.stop()
        self._pw = None
        for key in list(self._profile_process_locks):
            self._release_profile_lock(key)

    # ── 画像 ──
    def identity_for(self, acc) -> Identity:
        return Identity.from_account(acc, self.profiles_root, self.default_ua)

    def direct_request_user_agent(self, identity: Identity) -> str:
        """Return a UA aligned with the account's active browser backend & traits.

        For Fingerprint Chromium accounts, ensures OS platform, brand (Chrome/Edge),
        and Chromium major version match the exact engine launch flags — even for
        cookie-imported accounts that have never launched a browser window yet.
        """
        ua = str(getattr(identity, "ua", "") or "").strip()
        effective = self.effective_browser_backend(identity)
        if effective == FINGERPRINT_CHROMIUM_BACKEND:
            backend = None
            major = 0
            try:
                backend = self._fingerprint_backend_for(
                    identity, require_available=False)
                head = str(backend.version or "").split(".", 1)[0]
                major = int(head) if head.isdigit() else 0
            except (BrowserBackendUnavailableError, ValueError):
                major = 0
            if not major:
                m = re.search(r"Chrome/(\d+)", ua or self.default_ua or "")
                major = int(m.group(1)) if m else int(self._chrome_major or 146)
            default_platform = backend.platform if backend is not None else ""
            traits = resolve_effective_fingerprint_traits(
                identity, default_platform=default_platform
            )
            return build_user_agent_for_traits(
                platform=traits["platform"],
                brand=traits["brand"],
                chrome_major=major,
                brand_version=traits["brand_version"],
            )

        ua = ua or str(self.default_ua or "").strip()
        major = int(self._chrome_major or 0)
        if major and ua:
            ua = re.sub(
                r"Chrome/\d+(?:\.\d+){0,3}",
                f"Chrome/{major}.0.0.0", ua)
            ua = re.sub(
                r"Edg/\d+(?:\.\d+){0,3}",
                f"Edg/{major}.0.0.0", ua)
        return ua or self.default_ua

    async def _capture_context_ua(
            self, ctx: BrowserContext, identity: Identity) -> str:
        """Persist the exact UA exposed by Patchright or an attached CDP tab."""
        probe_page = None
        created_probe = False
        try:
            pages = list(ctx.pages)
            if pages:
                probe_page = next(
                    (
                        p for p in pages
                        if not p.is_closed()
                        and not str(getattr(p, "url", "") or "").lower().startswith(
                            ("devtools://", "chrome-extension://")
                        )
                    ),
                    pages[0],
                )
            else:
                probe_page = await ctx.new_page()
                created_probe = True
            actual_ua = str(
                await probe_page.evaluate("navigator.userAgent") or "").strip()
            if actual_ua:
                # Never persist a background headless marker into the account
                # identity. A later visible TikTok window would otherwise send
                # HeadlessChrome in its override and the search page suppresses
                # result APIs even though the window is visibly headed.
                actual_ua = actual_ua.replace("HeadlessChrome/", "Chrome/")
                identity.ua = actual_ua
                if identity.account_id is not None and self._native_ua_callback:
                    self._native_ua_callback(identity.account_id, actual_ua)
            return actual_ua
        except Exception:
            return ""
        finally:
            if created_probe and probe_page is not None:
                with suppress(Exception):
                    await probe_page.close()

    def effective_browser_backend(self, identity: Identity) -> str:
        """Resolve an account browser backend.

        Accounts using ``default`` follow the global ``default_browser_backend``
        (including XHS multi-account setups when Fingerprint Chromium is enabled
        and available, gracefully falling back to ``local`` if no fingerprint
        runtime is installed on this host). Explicit per-account ``local`` or
        ``fingerprint_chromium`` choices are always honored.
        """
        requested = str(
            getattr(identity, "browser_backend", DEFAULT_BACKEND)
            or DEFAULT_BACKEND
        ).strip().lower()
        if requested not in ACCOUNT_BROWSER_BACKENDS:
            requested = DEFAULT_BACKEND
        if requested == DEFAULT_BACKEND:
            if (
                self.default_browser_backend == FINGERPRINT_CHROMIUM_BACKEND
                and self._has_available_fingerprint_runtime()
            ):
                return FINGERPRINT_CHROMIUM_BACKEND
            return LOCAL_BACKEND
        return requested

    def backend_status(
            self, requested: str = DEFAULT_BACKEND,
            runtime_id: str = "",
            external_profile_id: str = "") -> Dict[str, Any]:
        value = str(requested or DEFAULT_BACKEND).strip().lower()
        if value not in ACCOUNT_BROWSER_BACKENDS:
            return {
                "name": value,
                "available": False,
                "detail": "不支持的浏览器后端",
            }
        if value == DEFAULT_BACKEND:
            name = (
                FINGERPRINT_CHROMIUM_BACKEND
                if (
                    self.default_browser_backend == FINGERPRINT_CHROMIUM_BACKEND
                    and self._has_available_fingerprint_runtime()
                )
                else LOCAL_BACKEND
            )
        else:
            name = value
        if name == ADSPOWER_BACKEND:
            configured = bool(self.adspower_api_url)
            return {
                "name": ADSPOWER_BACKEND,
                "external_profile_id": str(external_profile_id or "").strip(),
                "available": configured,
                "detail": "" if configured else "请先配置 AdsPower Local API 地址",
            }
        if name == FINGERPRINT_CHROMIUM_BACKEND:
            selected_id = str(runtime_id or self.default_fingerprint_runtime_id).strip()
            backend = self._fingerprint_backends.get(selected_id)
            if backend is None:
                return {
                    "name": name, "runtime_id": selected_id,
                    "available": False,
                    "detail": "未注册可用的 Fingerprint Chromium 内核",
                }
            enabled = self._fingerprint_runtime_enabled.get(selected_id, False)
            return {
                "name": name,
                "runtime_id": selected_id,
                "available": bool(enabled and backend.available),
                "detail": ("内核运行时已停用" if not enabled
                           else backend.unavailable_reason),
            }
        return {"name": LOCAL_BACKEND, "available": True, "detail": ""}

    def fingerprint_runtime_catalog(self) -> List[Dict[str, Any]]:
        rows = []
        for runtime_id, backend in self._fingerprint_backends.items():
            enabled = self._fingerprint_runtime_enabled.get(runtime_id, False)
            compat = backend.compat_profile
            rows.append({
                "runtime_id": runtime_id,
                "name": backend.label,
                "version": backend.version,
                "platform": backend.platform,
                "allow_headless": backend.allow_headless,
                "enabled": enabled,
                "is_default": runtime_id == self.default_fingerprint_runtime_id,
                "available": bool(enabled and backend.available),
                "detail": ("内核运行时已停用" if not enabled
                           else backend.unavailable_reason),
                "compat_auto_disable_spoofing": list(
                    compat["auto_disable_spoofing"]),
                "compat_note": str(compat["note"] or ""),
                "compat_warnings": list(compat["warnings"]),
            })
        return rows

    def backend_catalog(self) -> Dict[str, Any]:
        return {
            "default": self.default_browser_backend,
            "backends": [
                {
                    "name": LOCAL_BACKEND,
                    "label": "本地 Patchright / 系统 Chrome",
                    "available": True,
                    "detail": "",
                },
                {
                    "name": FINGERPRINT_CHROMIUM_BACKEND,
                    "label": self._fingerprint_backend.label,
                    "available": self.backend_status(
                        FINGERPRINT_CHROMIUM_BACKEND)["available"],
                    "detail": self.backend_status(
                        FINGERPRINT_CHROMIUM_BACKEND)["detail"],
                },
                {
                    "name": ADSPOWER_BACKEND,
                    "label": "AdsPower（指纹浏览器）",
                    "available": bool(self.adspower_api_url),
                    "detail": "" if self.adspower_api_url else "请先配置 AdsPower Local API",
                },
            ],
            "default_runtime_id": self.default_fingerprint_runtime_id,
            "runtimes": self.fingerprint_runtime_catalog(),
            "adspower": {
                "api_url": self.adspower_api_url,
                "api_key_set": bool(self.adspower_api_key),
                "close_on_idle": self.adspower_close_on_idle,
            },
        }

    def anon_identity(self, *, proxy: str = "", platform: str = "") -> Identity:
        from .identity import default_locale_for_platform, default_tz_for_platform
        isolated_dir = Path(self.profiles_root) / "_anon" / f"session_{uuid.uuid4().hex}"
        return Identity(
            account_id=None,
            profile_dir=str(isolated_dir),
            identity_mode="native",
            proxy=str(proxy or "").strip(),
            ua=self.default_ua,
            platform=str(platform or ""),
            timezone_id=default_tz_for_platform(platform),
            locale=default_locale_for_platform(platform),
            fp_seed=uuid.uuid4().hex,
        )

    def _uses_xhs_cdp(self, identity: Identity) -> bool:
        return (
            identity.platform in {"xhs", "rednote"}
            and self.xhs_browser_mode in {"auto", "cdp"}
            and self.effective_browser_backend(identity) == LOCAL_BACKEND
        )

    @staticmethod
    def _strict_proxy_plan(identity: Identity) -> ProxyPlan | None:
        raw = str(getattr(identity, "proxy", "") or "").strip()
        if not raw:
            return None
        try:
            return ProxyPlan.parse(raw)
        except ProxyConfigError as exc:
            if identity.platform in {"xhs", "rednote"}:
                raise CdpProxyError(str(exc)) from None
            raise

    @classmethod
    def _xhs_proxy_plan(cls, identity: Identity) -> ProxyPlan | None:
        return cls._strict_proxy_plan(identity)

    @staticmethod
    def _normalize_lock_key(key: Any) -> Any:
        if isinstance(key, str) and key.startswith("acc:") and key[4:].isdigit():
            return int(key[4:])
        return key

    def lock_for(self, key) -> asyncio.Lock:
        """每账号串行锁:统一归一化 acc:<id> 与 <id>，保证引擎与浏览器层互斥同一把锁。"""
        norm_key = self._normalize_lock_key(key)
        return self._locks.setdefault(norm_key, asyncio.Lock())

    @staticmethod
    def proxy_signature(proxy: str) -> str:
        plan = try_proxy_plan(proxy)
        return plan.signature if plan else "direct"

    def _runtime_version_for(self, effective_backend: str, runtime_id: str) -> str:
        if effective_backend != FINGERPRINT_CHROMIUM_BACKEND:
            return ""
        backend = self._fingerprint_backends.get(runtime_id)
        if backend is None:
            return ""
        return str(backend.version or "")

    @classmethod
    def _context_signature(
            cls, identity: Identity, effective_backend: str,
            runtime_id: str, proxy_signature: str, *,
            runtime_version: str = "") -> str:
        """Hash every setting that defines an account browser environment.

        The in-memory context cache is keyed by the database account id for
        compatibility with account locks.  SQLite can reuse that id after an
        account is deleted, so the id alone is not an isolation boundary.  A
        changed Profile path or fingerprint must force the stale context out.
        """
        profile_dir = (
            cls._runtime_profile_dir(identity, runtime_id)
            if effective_backend == FINGERPRINT_CHROMIUM_BACKEND
            else Path(identity.profile_dir)
        )
        payload = {
            "profile_dir": os.path.normcase(str(
                profile_dir.expanduser().resolve())),
            "backend": effective_backend,
            "runtime_id": runtime_id,
            "runtime_version": runtime_version,
            "external_profile_id": str(getattr(identity, "external_profile_id", "") or ""),
            "proxy": proxy_signature,
            "identity_mode": identity.identity_mode,
            "ua": identity.ua,
            "viewport": [identity.viewport_w, identity.viewport_h],
            "timezone_id": identity.timezone_id,
            "locale": identity.locale,
            "fp_seed": identity.fp_seed,
            "fp_platform": identity.fp_platform,
            "fp_platform_version": identity.fp_platform_version,
            "fp_brand": identity.fp_brand,
            "fp_brand_version": identity.fp_brand_version,
            "fp_hardware_concurrency": identity.fp_hardware_concurrency,
            "fp_gpu_vendor": identity.fp_gpu_vendor,
            "fp_gpu_renderer": identity.fp_gpu_renderer,
            "fp_accept_languages": identity.fp_accept_languages,
            "fp_disable_spoofing": identity.fp_disable_spoofing,
            "fp_language_mode": identity.fp_language_mode,
            "fp_timezone_mode": identity.fp_timezone_mode,
            "fp_viewport_mode": identity.fp_viewport_mode,
            "fp_location_mode": identity.fp_location_mode,
            "fp_geolocation_permission": identity.fp_geolocation_permission,
            "fp_webrtc_mode": identity.fp_webrtc_mode,
            "fp_extra_args": identity.fp_extra_args,
            "geo": [identity.geo_lat, identity.geo_lon],
        }
        raw = json.dumps(
            payload, ensure_ascii=True, sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _acquire_profile_lock(
            self, identity: Identity, profile_dir: Path | None = None) -> None:
        if identity.key in self._profile_process_locks:
            return
        lock = _ProfileProcessLock(profile_dir or Path(identity.profile_dir))
        lock.acquire()
        self._profile_process_locks[identity.key] = lock

    def _release_profile_lock(self, key: Any) -> None:
        lock = self._profile_process_locks.pop(key, None)
        if lock is not None:
            lock.release()

    @staticmethod
    def _normalized_profile_dir(profile_dir: str | os.PathLike[str] | Path) -> str:
        raw = str(profile_dir or "").strip()
        if not raw:
            return ""
        return os.path.normcase(str(Path(raw).expanduser().resolve()))

    async def _close_same_profile_aliases_unlocked(
            self, profile_dir: str | os.PathLike[str] | Path,
            *, exclude_key: Any = None) -> int:
        """Close idle managed contexts/locks registered under another key for the same Profile dir.

        Prevents an orphaned temporary key (such as ``_anon:*``) inside this
        same BrowserManager process from blocking the permanent account key from
        launching Chrome on its own persistent Profile directory.
        """
        target = self._normalized_profile_dir(profile_dir)
        if not target:
            return 0
        aliases: list[Any] = []
        for other_key, tracked_dir in list(self._profile_dir_by_key.items()):
            if other_key != exclude_key and tracked_dir == target:
                aliases.append(other_key)
        for other_key, lock in list(self._profile_process_locks.items()):
            if other_key == exclude_key or other_key in aliases:
                continue
            if self._normalized_profile_dir(lock.path.parent) == target:
                aliases.append(other_key)
        closed = 0
        for alias_key in aliases:
            if self._key_locked(alias_key):
                continue
            await self._close_key_unlocked(alias_key)
            closed += 1
        return closed

    async def _close_same_profile_aliases(self, identity: Identity) -> int:
        pdir = self._environment_profile_dir(identity)
        async with self._cv_lock:
            return await self._close_same_profile_aliases_unlocked(
                pdir, exclude_key=identity.key)

    @staticmethod
    async def _wait_for_profile_unlock(
            pdir: Path, *, timeout_seconds: float = 1.5,
            step_seconds: float = 0.15) -> bool:
        """Return True once *pdir* is unlocked, allowing a brief exit window on Windows."""
        if not profile_is_locked(pdir):
            return True
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        while time.monotonic() < deadline:
            await asyncio.sleep(max(0.05, float(step_seconds)))
            if not profile_is_locked(pdir):
                return True
        return not profile_is_locked(pdir)

    @staticmethod
    def _seed_fingerprint_profile_preferences(profile_dir: Path) -> bool:
        """Let a new dedicated fingerprint Profile accept third-party cookies.

        Fingerprint Chromium 148 initializes dedicated profiles with third-
        party cookies blocked.  Cross-site login hand-offs can then be sent to
        a device-verification page on their very first navigation.  Seed only
        a brand-new Profile; once Chromium has created Preferences, the user's
        later browser setting remains authoritative.
        """
        preferences = profile_dir / "Default" / "Preferences"
        if preferences.exists():
            return False
        preferences.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "profile": {
                "block_third_party_cookies": False,
                # Chromium CookieControlsMode::kIncognitoOnly.  In a regular
                # persistent Profile this is the UI option “允许第三方 Cookie”.
                "cookie_controls_mode": 2,
            },
        }
        temporary = preferences.with_suffix(".creatorhub.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.replace(preferences)
        return True

    def native_write_gate_error(self, account, *, headed: bool = True,
                                browser_mode: bool = True,
                                now=None) -> str:
        """仅对 native 账号执行写操作环境门禁；legacy 保持原行为。"""
        if not self.native_write_gate_enabled \
                or getattr(account, "identity_mode", "legacy") != "native":
            return ""
        if self._pw is None:
            return "write_env_blocked:浏览器管理器未启动"
        if browser_mode and not headed:
            return "write_env_blocked:native 账号写操作必须使用有头浏览器"
        # Gate tests and queued task projections may pass a lightweight account
        # view, so resolving the backend must not require full profile fields.
        effective_backend = self.effective_browser_backend(account)
        if effective_backend == ADSPOWER_BACKEND:
            if not str(getattr(account, "external_profile_id", "") or "").strip():
                return "write_env_blocked:AdsPower 账号尚未绑定环境 ID"
            return ""
        fingerprint_status = self.backend_status(
            effective_backend,
            str(getattr(account, "browser_runtime_id", "") or ""))
        if effective_backend == FINGERPRINT_CHROMIUM_BACKEND \
                and not fingerprint_status["available"]:
            return (
                "write_env_blocked:开源指纹浏览器不可用:"
                + str(fingerprint_status["detail"])
            )
        if self.native_write_require_system_chrome \
                and self._browser_channel != "chrome" \
                and effective_backend != FINGERPRINT_CHROMIUM_BACKEND:
            return "write_env_blocked:未检测到系统稳定版 Chrome 或可用指纹 Chromium"
        proxy = str(getattr(account, "proxy", "") or "").strip()
        if not proxy or not self.native_write_require_verified_proxy:
            return ""
        if getattr(account, "proxy_status", "unknown") not in {
                "ok", "rotating", "drifted"}:
            return "write_env_blocked:账号代理尚未通过浏览器出口验证"
        signature = self.proxy_signature(proxy)
        if not getattr(account, "exit_ip", "") \
                or getattr(account, "exit_proxy_signature", "") != signature:
            return "write_env_blocked:账号代理缺少当前线路的浏览器出口基线"
        checked = getattr(account, "exit_checked_at", None)
        if not checked:
            return "write_env_blocked:账号代理出口基线未记录检查时间"
        if self.native_write_proxy_max_age_seconds > 0:
            from datetime import datetime
            sampled = now or datetime.utcnow()
            if (sampled - checked).total_seconds() \
                    > self.native_write_proxy_max_age_seconds:
                return "write_env_blocked:账号代理的浏览器出口验证已过期"
        return ""

    # ── 持久化 context ──
    async def _launch_persistent(self, identity: Identity, headless: bool = True,
                                 *, start_minimized: bool = False
                                 ) -> BrowserContext:
        requested_headless = bool(headless)
        effective_backend = self.effective_browser_backend(identity)
        if (effective_backend != FINGERPRINT_CHROMIUM_BACKEND
                and self._browser_channel is None
                and os.environ.get("CREATORHUB_BROWSER_AUTO_INSTALL") == "1"):
            from .runtime_install import ensure_chromium
            executable = self._pw.chromium.executable_path
            if not Path(executable).is_file():
                # Chrome may have been installed since the service started.
                self._chrome_major = await self._detect_chrome_major()
                if self._browser_channel is None:
                    await asyncio.to_thread(ensure_chromium, executable)
                    self._chrome_major = await self._detect_chrome_major()
        fingerprint_backend = None
        runtime_id = ""
        if effective_backend == FINGERPRINT_CHROMIUM_BACKEND:
            fingerprint_backend = self._fingerprint_backend_for(identity)
            runtime_id = fingerprint_backend.runtime_id
            pdir = self._runtime_profile_dir(identity, runtime_id)
        else:
            pdir = Path(identity.profile_dir)
        pdir.mkdir(parents=True, exist_ok=True)
        # Chrome 会把相同 Profile 的持久化启动转发给已运行的浏览器后退出，
        # Patchright 随后表现为 TargetClosedError。先探测原生锁，将其转换为
        # 明确的 Profile 冲突，并避免在已有窗口中重复创建 about:blank 标签页。
        if not await self._wait_for_profile_unlock(pdir):
            raise BrowserProfileConflictError(
                f"Chrome profile is already in use: {pdir}")
        was_empty = not any(p.name != ".browser.lock" for p in pdir.iterdir())
        if fingerprint_backend is not None and was_empty:
            self._seed_fingerprint_profile_preferences(pdir)
        webrtc_mode = str(getattr(identity, "fp_webrtc_mode", "conceal") or "conceal").strip().lower()
        sync_profile_webrtc_preferences(pdir, webrtc_mode)
        self._acquire_profile_lock(identity, pdir)
        ua = self._normalize_ua(identity.ua or self.default_ua)
        fingerprint_plan = None
        if effective_backend == FINGERPRINT_CHROMIUM_BACKEND:
            try:
                fingerprint_plan = fingerprint_backend.launch_plan(
                    identity, requested_headless=headless)
            except BrowserBackendUnavailableError:
                self._release_profile_lock(identity.key)
                raise
            headless = fingerprint_plan.headless
        if self.force_headed:
            headless = False
        kwargs: Dict[str, Any] = dict(
            user_data_dir=str(pdir), headless=headless,
        )
        # Patchright 默认会添加 --no-sandbox。Windows 的 Chrome 通常可以正常
        # 使用沙箱，优先显式开启；若主机因权限/Administrator 环境导致沙箱闪退，
        # 下方捕获异常后自动关闭沙箱回退重试并缓存该主机状态。
        if os.name == "nt" and not self._win_sandbox_disabled:
            kwargs["chromium_sandbox"] = True
        ignore_default_args: List[str] = []
        if fingerprint_plan is not None:
            kwargs["executable_path"] = fingerprint_plan.executable_path
            # Fingerprint Chromium provides its own native automation surface.
            # Patchright's Chromium default would otherwise add this switch,
            # expose an unsupported-command-line warning, and make the first
            # site navigation differ from a normal user-opened window.
            ignore_default_args.append(
                "--disable-blink-features=AutomationControlled"
            )
        elif self._browser_channel:
            kwargs["channel"] = self._browser_channel
        # Engine-level fingerprint runtimes own the entire identity surface;
        # mixing the legacy JS hooks into them would make the profile drift.
        legacy = (
            identity.identity_mode != "native"
            and fingerprint_plan is None
        )
        if legacy:
            legacy_args = [
                item for item in _LEGACY_ARGS
                if webrtc_mode != "allow" or item not in _PROXY_WEBRTC_ARGS
            ]
            if not str(identity.proxy or "").strip():
                legacy_args.append("--proxy-bypass-list=channels.weixin.qq.com")
            kwargs.update(
                args=legacy_args,
                viewport={"width": identity.viewport_w, "height": identity.viewport_h},
                locale=identity.locale or "zh-CN",
                timezone_id=identity.timezone_id or "Asia/Shanghai",
                user_agent=ua,
                geolocation=identity.geolocation,
                permissions=["geolocation"],
            )
        proxy_plan = self._strict_proxy_plan(identity)
        proxy = proxy_plan.playwright() if proxy_plan else None
        relay = None
        if proxy_plan is not None and proxy_plan.authenticated:
            if proxy_plan.scheme in {"http", "https"}:
                relay = HttpProxyAuthRelay(proxy_plan)
                await relay.start()
                proxy = {"server": relay.chrome_server}
            elif proxy_plan.scheme == "socks5":
                relay = Socks5AuthRelay(proxy_plan)
                await relay.start()
                proxy = {"server": relay.chrome_server}
        if fingerprint_plan is not None:
            args = list(fingerprint_plan.args)
            args.append(
                f"--window-size={int(identity.viewport_w)},{int(identity.viewport_h)}")
            if not proxy:
                args.append("--proxy-bypass-list=channels.weixin.qq.com")
            if str(identity.fp_webrtc_mode or "conceal") != "allow":
                for item in _PROXY_WEBRTC_ARGS:
                    if item not in args:
                        args.append(item)
            geo_permission = str(
                identity.fp_geolocation_permission or "allow").lower()
            if geo_permission == "deny":
                args.append("--deny-permission-prompts")
            kwargs["args"] = args
            kwargs["no_viewport"] = True
            if geo_permission != "deny":
                kwargs["geolocation"] = identity.geolocation
            if geo_permission == "allow":
                kwargs["permissions"] = ["geolocation"]
        elif not legacy:
            # native + local 账号保留 Chrome 原生硬件栈，同时严格对齐代理出口对应的时区、语言与 WebRTC 隔离。
            kwargs["no_viewport"] = True
            native_args = list(_PROXY_WEBRTC_ARGS) if webrtc_mode != "allow" else []
            if not proxy:
                native_args.append("--proxy-bypass-list=channels.weixin.qq.com")
            loc = str(identity.locale or "").strip()
            if loc:
                native_args.append(f"--lang={loc}")
                kwargs["locale"] = loc
            tz = str(identity.timezone_id or "").strip()
            if tz:
                kwargs["timezone_id"] = tz
            if identity.geo_lat or identity.geo_lon:
                kwargs["geolocation"] = identity.geolocation
                if str(identity.fp_geolocation_permission or "allow").lower() == "allow":
                    kwargs["permissions"] = ["geolocation"]
            if headless and ua:
                # 后台无头实例绝不能把默认的 HeadlessChrome UA 裸发给 TikTok 等站点 WAF，
                # 统一清洗为正常 Chrome UA（有头窗口仍完全保留原生 UA，不做覆写）。
                kwargs["user_agent"] = ua
            kwargs["args"] = native_args
        if proxy:
            kwargs["proxy"] = proxy
            if proxy_plan is not None and proxy_plan.scheme == "socks5":
                # Patchright 遇到 socks5:// 会默认追加 --host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE <host>"，
                # 触发 Chromium 顶部「不受支持的命令行标记」警告横幅。Chromium 的 --proxy-server=socks5://
                # 本身已由远端代理解析域名(ATYP=0x03)，配合默认 --disable-background-networking 即可避免本地预解析。
                from urllib.parse import urlsplit
                parsed_host = (urlsplit(proxy["server"]).hostname or "").lower()
                socks_host = f"[{parsed_host}]" if ":" in parsed_host else parsed_host
                if socks_host:
                    ignore_default_args.append(
                        f'--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE {socks_host}"'
                    )
        if ignore_default_args:
            kwargs["ignore_default_args"] = ignore_default_args
        ctx = None
        launch_exc: Exception | None = None
        try:
            ctx = await self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:
            launch_exc = exc
            # 浏览器可能在预检查之后、真正启动之前抢先取得原生锁。此时 Chrome
            # 会把启动转发给现有会话，Patchright 抛出 TargetClosedError。将其
            # 转换为明确的 Profile 冲突，避免向上层暴露误导性的自动化错误。
            if profile_is_locked(pdir):
                await asyncio.sleep(0.25)
                if profile_is_locked(pdir):
                    if relay is not None:
                        with suppress(Exception):
                            await relay.close()
                    self._release_profile_lock(identity.key)
                    raise BrowserProfileConflictError(
                        f"Chrome profile is already in use: {pdir}") from exc

            if is_browser_launch_closed_error(exc):
                # 1) Windows 沙箱模式启动秒退兜底：关闭 chromium_sandbox（允许 --no-sandbox）重试一次
                if os.name == "nt" and kwargs.get("chromium_sandbox") is True:
                    _log.warning(
                        "Windows 沙箱模式启动浏览器失败，尝试关闭沙箱回退重试 (channel=%s): %s",
                        kwargs.get("channel") or "chromium",
                        format_browser_launch_error(exc) or str(exc)[:220],
                    )
                    retry_kwargs = dict(kwargs)
                    retry_kwargs["chromium_sandbox"] = False
                    try:
                        ctx = await self._pw.chromium.launch_persistent_context(**retry_kwargs)
                    except Exception as retry_exc:
                        launch_exc = retry_exc
                    else:
                        self._win_sandbox_disabled = True
                        _log.info("Windows 关闭沙箱回退启动成功，本进程后续将自动跳过沙箱模式")

                # 2) 系统 Chrome 仍启动失败时，若本机已备有内置 Patchright Chromium，则自动回退启动
                if (
                    ctx is None
                    and fingerprint_plan is None
                    and kwargs.get("channel") == "chrome"
                    and is_browser_launch_closed_error(launch_exc or exc)
                ):
                    bundled_exe = getattr(self._pw.chromium, "executable_path", "")
                    if bundled_exe and Path(bundled_exe).is_file():
                        _log.warning(
                            "系统 Chrome 启动失败，尝试回退到内置 Patchright Chromium: %s",
                            format_browser_launch_error(launch_exc or exc) or str(launch_exc or exc)[:220],
                        )
                        fallback_kwargs = dict(kwargs)
                        fallback_kwargs.pop("channel", None)
                        if os.name == "nt":
                            fallback_kwargs["chromium_sandbox"] = False
                        try:
                            ctx = await self._pw.chromium.launch_persistent_context(**fallback_kwargs)
                        except Exception as fb_exc:
                            launch_exc = fb_exc
                        else:
                            self._fallback_reason_by_key[identity.key] = (
                                "系统 Chrome 启动异常，已自动回退到内置 Chromium 内核"
                            )

            if ctx is None:
                if relay is not None:
                    with suppress(Exception):
                        await relay.close()
                self._release_profile_lock(identity.key)
                raise (launch_exc or exc)
        self._recent_storage_states.pop(identity.key, None)
        background_headed = (not headless) and (start_minimized or requested_headless)
        if background_headed:
            self._background_headed_keys.add(identity.key)
            # 对小红书/海外小红书避免 minimize（会导致 document.visibilityState === "hidden"），
            # 改由调用方通过置底（HWND_BOTTOM）保持 normal 视口不抢焦点；其他平台保持原行为。
            if identity.platform not in {"xhs", "rednote"}:
                init_pages = list(getattr(ctx, "pages", ()) or ())
                if init_pages:
                    with suppress(Exception):
                        await self._set_chromium_window_state(ctx, init_pages[0], "minimized")
        else:
            self._background_headed_keys.discard(identity.key)
        if relay is not None:
            previous = self._proxy_relays.pop(identity.key, None)
            if previous is not None and previous is not relay:
                with suppress(Exception):
                    await previous.close()
            self._proxy_relays[identity.key] = relay
        with suppress(Exception):
            ctx.on("close", lambda *_: self._forget_closed_context(ctx))
        if not legacy:
            # Persist the UA exposed by this exact native context. It is
            # diagnostic state only; native launches still omit any override.
            await self._capture_context_ua(ctx, identity)
        # Client Hints 与归一后的 UA 保持一致(否则内核按真实版本发 Sec-CH-UA,或无头下发出 HeadlessChrome)
        sec = self._sec_ch_ua_headers(ua) if (legacy or (headless and fingerprint_plan is None)) else None
        if sec:
            try:
                await ctx.set_extra_http_headers(sec)
            except Exception:
                pass
        self._headless_by_key[identity.key] = bool(headless)
        if legacy and identity.fp_seed:
            try:
                await ctx.add_init_script(
                    fingerprint_script(identity.fp_seed, ua, identity.locale))
            except Exception:
                pass
        if webrtc_mode == "disable":
            try:
                await ctx.add_init_script(webrtc_disable_script())
            except Exception:
                pass
        # 登录态桥接:
        # 1) 全新 profile 注入 DB storage_state，兼容旧账号迁移；
        # 2) 非空 profile 也补回“磁盘中缺失”的 Cookie。Chromium 关闭 context
        #    时会丢弃 session cookie，视频号刚扫码成功后从有头切到无头 context
        #    正好会经过这条路径。只补缺失项，不覆盖 profile 中更新过的 Cookie。
        await self._bridge_identity_cookies(
            ctx, identity, assume_empty=was_empty)
        if identity.platform == "rednote":
            await install_rednote_domain_guard(ctx)
        if (identity.platform == "douyin" and identity.account_id is not None
                and self._douyin_read_session_callback is not None):
            from .douyin_api_session import observe_douyin_api_session
            observer = observe_douyin_api_session(ctx, identity, self._douyin_read_session_callback)
            self._douyin_api_observers[identity.key] = (ctx, observer)

            def forget_observer(*_):
                entry = self._douyin_api_observers.get(identity.key)
                if entry and entry[0] is ctx:
                    self._douyin_api_observers.pop(identity.key, None)

            ctx.on("close", forget_observer)
        return ctx

    @staticmethod
    async def _bridge_identity_cookies(
            ctx: BrowserContext, identity: Identity,
            *, assume_empty: bool = False, overwrite: bool = False) -> None:
        if not identity.bridge_states:
            return
        try:
            # 常驻后台 context 默认保护 profile 中平台刚刷新的 Cookie。显式切到
            # 临时有头采集窗口时则以数据库账号登录态为准，覆盖 profile 里可能残留的
            # 访客/登出 Cookie，行为与“账号 → 打开浏览器”保持一致。
            existing = [] if (assume_empty or overwrite) else await ctx.cookies()
            cookies = _bridge_cookies(identity.bridge_states, existing)
            if not cookies:
                return
            try:
                await ctx.add_cookies(cookies)
            except Exception as bulk_exc:
                _log.warning(
                    "批量桥接 Cookie 失败，改用逐条注入 account=%s platform=%s count=%d err=%s",
                    identity.account_id,
                    identity.platform,
                    len(cookies),
                    type(bulk_exc).__name__,
                )
                failed = 0
                for cookie in cookies:
                    try:
                        await ctx.add_cookies([cookie])
                    except Exception:
                        failed += 1
                if failed:
                    _log.warning(
                        "逐条桥接 Cookie 仍有失败 account=%s platform=%s failed=%d/%d",
                        identity.account_id,
                        identity.platform,
                        failed,
                        len(cookies),
                    )
        except Exception as exc:
            _log.warning(
                "桥接账号登录态 Cookie 异常 account=%s platform=%s err=%s",
                identity.account_id,
                identity.platform,
                type(exc).__name__,
            )

    async def _evict_if_needed(self):
        """常驻 context 超过上限时,关掉最久未用且当前未被锁占用的那个。"""
        while len(self._contexts) >= self.max_live:
            cands = [k for k in self._contexts if not self._key_locked(k)]
            if not cands:
                break
            victim = min(cands, key=lambda k: self._last_used.get(k, 0))
            await self._close_key_unlocked(victim)

    def _key_locked(self, key: Any) -> bool:
        candidates = (key, f"acc:{key}") if isinstance(key, int) else (key,)
        if any(
            candidate in self._locks and self._locks[candidate].locked()
            for candidate in candidates
        ):
            return True
        page_lock = self._xhs_page_locks.get(key)
        if page_lock is not None and page_lock.locked():
            return True
        return self._xhs_visible_gate.active_account == key

    @staticmethod
    def _cdp_session_healthy(session: Any) -> bool:
        checker = getattr(getattr(session, "browser", None), "is_connected", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        return True

    async def _close_key_unlocked(self, key: Any) -> None:
        ctx = self._contexts.pop(key, None)
        self._startup_pages.pop(key, None)
        session = self._cdp_sessions.pop(key, None)
        adspower_session = self._adspower_sessions.pop(key, None)
        preexisting_pages = self._external_preexisting_pages.pop(key, ())
        owned_task_page = self._task_pages.pop(key, None)
        self._last_used.pop(key, None)
        self._backend_by_key.pop(key, None)
        self._headless_by_key.pop(key, None)
        self._platform_by_key.pop(key, None)
        self._browser_pids_by_key.pop(key, None)
        self._background_headed_keys.discard(key)
        self._runtime_by_key.pop(key, None)
        self._fallback_reason_by_key.pop(key, None)
        self._proxy_signature_by_key.pop(key, None)
        self._profile_dir_by_key.pop(key, None)
        relay = self._proxy_relays.pop(key, None)
        try:
            if ctx is not None:
                await self._flush_douyin_api_observer(key, ctx)
            if adspower_session is not None and self._adspower_backend is not None:
                # 若接管的是用户原本已经手动打开的 AdsPower 窗口，仅关闭由本程序创建的任务页后断开连接。
                if (
                    not adspower_session.started_by_us
                    and owned_task_page is not None
                    and not any(owned_task_page is p for p in preexisting_pages)
                ):
                    with suppress(Exception):
                        if not owned_task_page.is_closed():
                            await owned_task_page.close()
                with suppress(Exception):
                    await self._adspower_backend.close(adspower_session)
                return
            if session is not None and self._cdp_backend is not None:
                with suppress(Exception):
                    await self._cdp_backend.close(session)
                return
            if ctx is not None:
                with suppress(Exception):
                    await ctx.close()
        finally:
            observer = self._douyin_api_observers.get(key)
            if observer and observer[0] is ctx:
                self._douyin_api_observers.pop(key, None)
            if relay is not None:
                with suppress(Exception):
                    await relay.close()
            self._release_profile_lock(key)
            if isinstance(key, str) and key.startswith("_anon:"):
                self._cleanup_anon_dir_by_key(key)

    def _cleanup_anon_dir_by_key(self, key: str) -> None:
        anon_root = (Path(self.profiles_root) / "_anon").resolve()
        if not anon_root.is_dir():
            return
        for child in anon_root.iterdir():
            try:
                norm = os.path.normcase(str(child.resolve()))
                digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
                if f"_anon:{digest}" == key:
                    shutil.rmtree(child, ignore_errors=True)
                    break
            except Exception:
                continue

    @staticmethod
    def _host_matches_timezone(tz: str) -> bool:
        """Return True when *tz* already matches the host OS local UTC offset."""
        if not tz:
            return True
        try:
            from datetime import datetime
            from zoneinfo import ZoneInfo
            now_local = datetime.now().astimezone()
            target_now = now_local.astimezone(ZoneInfo(tz))
            return now_local.utcoffset() == target_now.utcoffset()
        except Exception:
            return False

    @staticmethod
    def _host_matches_locale(loc: str) -> bool:
        """Return True when *loc* shares the same primary language as the host OS."""
        if not loc:
            return True
        try:
            import locale as _locale
            sys_loc = str((_locale.getlocale() or ("",))[0] or "").replace("_", "-").lower()
            if not sys_loc:
                return False
            wanted = str(loc).replace("_", "-").lower()
            if sys_loc.startswith("chinese") and wanted.startswith("zh"):
                return True
            return sys_loc.split("-", 1)[0] == wanted.split("-", 1)[0]
        except Exception:
            return False

    @classmethod
    async def _apply_cdp_locality_alignment(cls, page: Any, identity: Identity) -> None:
        """通过引擎级 CDP Emulation 将系统 Chrome 页面时区/语言/经纬度对齐至账号代理出口地。
        当宿主机时区/语言已与目标一致时跳过多余覆写，减少非必要 CDP 协议特征；不注入 JS 补丁。"""
        ctx = getattr(page, "context", None)
        new_cdp = getattr(ctx, "new_cdp_session", None) if ctx is not None else None
        if not callable(new_cdp):
            return
        tz = str(getattr(identity, "timezone_id", "") or "").strip()
        loc = str(getattr(identity, "locale", "") or "").strip()
        has_geo = bool(getattr(identity, "geo_lat", 0.0) or getattr(identity, "geo_lon", 0.0))
        need_tz = bool(tz and not cls._host_matches_timezone(tz))
        need_loc = bool(loc and not cls._host_matches_locale(loc))
        need_geo = bool(
            has_geo and str(getattr(identity, "fp_geolocation_permission", "allow")).lower() != "deny"
        )
        if not (need_tz or need_loc or need_geo):
            return
        cdp = None
        try:
            cdp = await new_cdp(page)
            if need_tz:
                with suppress(Exception):
                    await cdp.send("Emulation.setTimezoneOverride", {"timezoneId": tz})
            if need_loc:
                with suppress(Exception):
                    await cdp.send("Emulation.setLocaleOverride", {"locale": loc.replace("-", "_")})
            if need_geo:
                geo = identity.geolocation
                with suppress(Exception):
                    await cdp.send("Emulation.setGeolocationOverride", {
                        "latitude": float(geo["latitude"]),
                        "longitude": float(geo["longitude"]),
                        "accuracy": float(geo.get("accuracy", 60)),
                    })
        except Exception:
            pass
        finally:
            if cdp is not None:
                with suppress(Exception):
                    await cdp.detach()

    def _forget_closed_context(self, ctx: BrowserContext) -> None:
        """Drop cache entries when callers close a managed context directly."""
        keys = [key for key, value in self._contexts.items() if value is ctx]
        for key in keys:
            self._contexts.pop(key, None)
            self._startup_pages.pop(key, None)
            self._cdp_sessions.pop(key, None)
            self._adspower_sessions.pop(key, None)
            self._external_preexisting_pages.pop(key, None)
            self._task_pages.pop(key, None)
            self._last_used.pop(key, None)
            self._backend_by_key.pop(key, None)
            self._headless_by_key.pop(key, None)
            self._platform_by_key.pop(key, None)
            self._browser_pids_by_key.pop(key, None)
            self._background_headed_keys.discard(key)
            self._runtime_by_key.pop(key, None)
            self._fallback_reason_by_key.pop(key, None)
            self._proxy_signature_by_key.pop(key, None)
            self._profile_dir_by_key.pop(key, None)
            relay = self._proxy_relays.pop(key, None)
            if relay is not None:
                with suppress(RuntimeError):
                    asyncio.create_task(relay.close())
            observer = self._douyin_api_observers.get(key)
            if observer and observer[0] is ctx:
                self._douyin_api_observers.pop(key, None)
            self._release_profile_lock(key)

    async def rebind_context(self, old_key: Any, new_key: Any) -> bool:
        """Move a live temporary-login session to its persisted account key.

        Fresh logins intentionally use a temporary identity until the QR flow
        succeeds. Closing Chrome only to reopen the same Profile under the new
        database id creates an unnecessary cold start immediately after login.
        Re-keying the ownership maps preserves the process, cookies, page and
        profile lock without weakening the per-account isolation boundary.
        """
        if old_key == new_key:
            return old_key in self._contexts
        async with self._cv_lock:
            if old_key not in self._contexts:
                return False
            if new_key in self._contexts:
                await self._close_key_unlocked(new_key)
            maps = (
                self._contexts,
                self._startup_pages,
                self._douyin_api_observers,
                self._cdp_sessions,
                self._adspower_sessions,
                self._external_preexisting_pages,
                self._task_pages,
                self._last_used,
                self._backend_by_key,
                self._headless_by_key,
                self._platform_by_key,
                self._browser_pids_by_key,
                self._runtime_by_key,
                self._fallback_reason_by_key,
                self._proxy_signature_by_key,
                self._profile_dir_by_key,
                self._proxy_relays,
                self._profile_process_locks,
            )
            for mapping in maps:
                if old_key in mapping:
                    mapping[new_key] = mapping.pop(old_key)
            page_lock = self._xhs_page_locks.pop(old_key, None)
            if page_lock is not None:
                self._xhs_page_locks[new_key] = page_lock
            if old_key in self._background_headed_keys:
                self._background_headed_keys.discard(old_key)
                self._background_headed_keys.add(new_key)
            if old_key in self._recent_storage_states:
                self._recent_storage_states[new_key] = self._recent_storage_states.pop(old_key)
            return True

    async def context_for(self, identity: Identity) -> BrowserContext:
        """取(或惰性创建)账号专属常驻 context。"""
        key = identity.key
        async with self._cv_lock:
            effective_backend = self.effective_browser_backend(identity)
            runtime_id = (
                self.effective_fingerprint_runtime_id(identity)
                if effective_backend == FINGERPRINT_CHROMIUM_BACKEND else "")
            plan = self._strict_proxy_plan(identity)
            proxy_signature = plan.signature if plan else "direct"
            signature = self._context_signature(
                identity, effective_backend, runtime_id, proxy_signature,
                runtime_version=self._runtime_version_for(
                    effective_backend, runtime_id),
            )
            ctx = self._contexts.get(key)
            session = self._cdp_sessions.get(key)
            adspower_session = self._adspower_sessions.get(key)
            if ctx is not None and (
                    self._proxy_signature_by_key.get(key) != signature):
                await self._close_key_unlocked(key)
                ctx = None
                session = None
                adspower_session = None
            elif session is not None and not self._cdp_session_healthy(session):
                await self._close_key_unlocked(key)
                ctx = None
                session = None
            elif adspower_session is not None and not self._cdp_session_healthy(adspower_session):
                await self._close_key_unlocked(key)
                ctx = None
                adspower_session = None
            if ctx is None:
                target_pdir = (
                    self._runtime_profile_dir(identity, runtime_id)
                    if effective_backend == FINGERPRINT_CHROMIUM_BACKEND
                    else Path(identity.profile_dir)
                )
                if effective_backend != ADSPOWER_BACKEND:
                    await self._close_same_profile_aliases_unlocked(
                        target_pdir, exclude_key=key)
                await self._evict_if_needed()
                if effective_backend == ADSPOWER_BACKEND:
                    if self._adspower_backend is None:
                        if self._pw is None:
                            raise AdsPowerError("浏览器管理器尚未启动")
                        self._adspower_backend = AdsPowerCdpBackend(
                            self._pw,
                            api_url=self.adspower_api_url,
                            api_key=self.adspower_api_key,
                            close_on_idle=self.adspower_close_on_idle,
                        )
                    adspower_session = await self._adspower_backend.open(identity)
                    ctx = adspower_session.context
                    self._external_preexisting_pages[key] = tuple(
                        p for p in (getattr(ctx, "pages", ()) or ())
                        if not p.is_closed()
                    )
                    # 三不原则：不注入指纹脚本、不下发 Emulation 覆写、不用旧 DB Cookie 覆盖 AdsPower 实时登录态
                    await self._capture_context_ua(ctx, identity)
                    if identity.platform == "rednote":
                        await install_rednote_domain_guard(ctx)
                    self._adspower_sessions[key] = adspower_session
                    self._backend_by_key[key] = ADSPOWER_BACKEND
                    self._headless_by_key[key] = False
                elif self._uses_xhs_cdp(identity):
                    if self._cdp_backend is None:
                        if self._pw is None:
                            raise CdpLaunchError("浏览器管理器尚未启动")
                        self._cdp_backend = XhsCdpBackend(
                            self._pw, self.profiles_root)
                    try:
                        session = await self._cdp_backend.open(identity, plan)
                    except CdpProfileConflictError:
                        raise
                    except CdpLaunchError as exc:
                        if self.xhs_browser_mode == "cdp":
                            raise
                        self._fallback_reason_by_key[key] = str(exc)[:200]
                        ctx = await self._launch_persistent(
                            identity, headless=False)
                        self._backend_by_key[key] = "patchright"
                    else:
                        ctx = session.context
                        await self._capture_context_ua(ctx, identity)
                        if str(getattr(identity, "fp_webrtc_mode", "conceal") or "conceal").strip().lower() == "disable":
                            with suppress(Exception):
                                await ctx.add_init_script(webrtc_disable_script())
                        for init_pg in list(getattr(ctx, "pages", ()) or ()):
                            await self._apply_cdp_locality_alignment(init_pg, identity)
                        await self._bridge_identity_cookies(ctx, identity)
                        if identity.platform == "rednote":
                            await install_rednote_domain_guard(ctx)
                        self._cdp_sessions[key] = session
                        self._backend_by_key[key] = "cdp"
                        self._headless_by_key[key] = False
                else:
                    is_headed_only = identity.platform in {"xhs", "rednote", "twitter"}
                    ctx = await self._launch_persistent(
                        identity,
                        headless=not is_headed_only,
                        start_minimized=(identity.platform == "twitter"),
                    )
                    self._backend_by_key[key] = (
                        FINGERPRINT_CHROMIUM_BACKEND
                        if effective_backend == FINGERPRINT_CHROMIUM_BACKEND
                        else "patchright"
                    )
                    if effective_backend == FINGERPRINT_CHROMIUM_BACKEND:
                        self._runtime_by_key[key] = runtime_id
                self._contexts[key] = ctx
                self._platform_by_key[key] = str(getattr(identity, "platform", "") or "").strip().lower()
                if effective_backend != ADSPOWER_BACKEND:
                    self._profile_dir_by_key[key] = self._normalized_profile_dir(target_pdir)
                self._startup_pages[key] = tuple(
                    page for page in (getattr(ctx, "pages", ()) or ())
                    if getattr(page, "url", "") == "about:blank")
                # Native/Fingerprint Chromium may fill ``identity.ua`` while
                # launching the first context. Store the post-launch signature;
                # keeping the pre-launch (empty-UA) value makes the very next
                # context_for() call misclassify the fresh context as stale and
                # visibly close/reopen the browser once.
                self._proxy_signature_by_key[key] = self._context_signature(
                    identity, effective_backend, runtime_id, proxy_signature,
                    runtime_version=self._runtime_version_for(
                        effective_backend, runtime_id),
                )
            self._last_used[key] = time.time()
            if key in self._cdp_sessions:
                self._cdp_sessions[key].last_used = self._last_used[key]
            if key in self._adspower_sessions:
                self._adspower_sessions[key].last_used = self._last_used[key]
            return ctx

    async def probe_browser_exit(self, identity: Identity,
                                 timeout_ms: int = 15000) -> Dict[str, str]:
        """用账号真实 BrowserContext 探测出口，不经独立 HTTP 客户端。"""
        if not self.browser_exit_probe_url:
            raise RuntimeError("未配置 browser_exit_probe_url")
        page = await self.new_page(identity, block_media=True)
        try:
            response = await page.goto(
                self.browser_exit_probe_url, wait_until="domcontentloaded",
                timeout=max(1000, int(timeout_ms)))
            status = getattr(response, "status", 0) if response else 0
            if status and not 200 <= int(status) < 300:
                raise RuntimeError(f"出口探测返回 HTTP {status}")
            raw = await page.locator("body").inner_text(timeout=3000)
            data = json.loads(raw or "{}")
            ip = str(data.get("ip") or "").strip()
            if not ip:
                raise RuntimeError("出口探测未返回 IP")
            org = str(data.get("org") or "").strip()
            asn = org.split(" ", 1)[0] if org.upper().startswith("AS") else org
            return {
                "ip": ip,
                "country": str(data.get("country") or "").strip().upper(),
                "asn": asn,
                "timezone": str(data.get("timezone") or "").strip(),
                "city": str(data.get("city") or "").strip(),
            }
        finally:
            with suppress(Exception):
                await self.release_task_page(identity, page)

    async def probe_fingerprint_runtime(
            self, runtime_id: str, profile_root: str | Path) -> Dict[str, Any]:
        """Launch one registered runtime with an isolated disposable profile.

        Besides basic navigator properties, exercises 2D Canvas (``getImageData`` /
        ``toDataURL``) and WebGL (``readPixels``) pixel readbacks so upstream
        renderer crash/freeze regressions (such as 150.0.7871.186 canvas noise
        SIGSEGV) are caught directly during runtime verification.
        """
        if self._pw is None:
            raise RuntimeError("浏览器管理器尚未启动")
        runtime_id = str(runtime_id or "").strip()
        status = self.backend_status(FINGERPRINT_CHROMIUM_BACKEND, runtime_id)
        if not status["available"]:
            raise BrowserBackendUnavailableError(str(status["detail"]))
        backend = self._fingerprint_backends.get(runtime_id)
        compat = (
            backend.compat_profile
            if backend is not None
            else {"auto_disable_spoofing": (), "note": "", "warnings": ()}
        )
        profile = Path(profile_root) / f"probe_{runtime_id}_{time.time_ns()}"
        identity = Identity(
            account_id=None,
            profile_dir=str(profile),
            identity_mode="native",
            browser_backend=FINGERPRINT_CHROMIUM_BACKEND,
            browser_runtime_id=runtime_id,
            fp_seed=f"runtime-probe-{runtime_id}",
        )
        context = None
        page = None
        try:
            context = await self._launch_persistent(identity, headless=False)
            pages = list(context.pages)
            page = pages[0] if pages else await context.new_page()
            try:
                details = await asyncio.wait_for(
                    page.evaluate("""() => {
                        let canvasOk = false;
                        let canvasLen = 0;
                        try {
                            const c = document.createElement('canvas');
                            c.width = 120; c.height = 40;
                            const ctx = c.getContext('2d');
                            if (ctx) {
                                ctx.fillStyle = '#f60';
                                ctx.fillRect(4, 4, 64, 24);
                                ctx.fillStyle = '#069';
                                ctx.font = '14px Arial';
                                ctx.fillText('CreatorHub-FP', 6, 22);
                                const img = ctx.getImageData(0, 0, 120, 40);
                                const url = c.toDataURL();
                                canvasLen = url ? url.length : 0;
                                canvasOk = Boolean(img && img.data && img.data.length === 120 * 40 * 4 && canvasLen > 64);
                            }
                        } catch (_) {
                            canvasOk = false;
                        }
                        let webglOk = null;
                        try {
                            const gc = document.createElement('canvas');
                            gc.width = 8; gc.height = 8;
                            const gl = gc.getContext('webgl2') || gc.getContext('webgl');
                            if (gl) {
                                gl.clearColor(0.22, 0.51, 0.77, 1.0);
                                gl.clear(gl.COLOR_BUFFER_BIT);
                                const buf = new Uint8Array(8 * 8 * 4);
                                gl.readPixels(0, 0, 8, 8, gl.RGBA, gl.UNSIGNED_BYTE, buf);
                                webglOk = buf.length === 256;
                            }
                        } catch (_) {
                            webglOk = false;
                        }
                        return {
                            userAgent: navigator.userAgent,
                            platform: navigator.platform,
                            language: navigator.language,
                            webdriver: navigator.webdriver,
                            deviceMemory: navigator.deviceMemory ?? null,
                            canvasOk,
                            canvasLen,
                            webglOk,
                        };
                    }"""),
                    timeout=10.0,
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    "内核启动后在 Canvas/WebGL 像素读回测试中无响应（渲染主线程卡死）；"
                    "若为 150.0.7871.186 等受影响版本，请启用 --disable-spoofing=canvas 或回退至 148 内核。"
                ) from exc
            except Exception as exc:
                hint = format_browser_launch_error(exc)
                if hint:
                    raise RuntimeError(hint) from exc
                raise
            return {
                "ok": True,
                "runtime_id": runtime_id,
                "version": str(backend.version or "") if backend is not None else "",
                "user_agent": str((details or {}).get("userAgent") or ""),
                "platform": str((details or {}).get("platform") or ""),
                "language": str((details or {}).get("language") or ""),
                "webdriver": (details or {}).get("webdriver"),
                "device_memory": (details or {}).get("deviceMemory"),
                "canvas_readback_ok": bool((details or {}).get("canvasOk")),
                "webgl_readback_ok": (details or {}).get("webglOk"),
                "compat_auto_disable_spoofing": list(
                    compat["auto_disable_spoofing"]),
                "compat_note": str(compat["note"] or ""),
                "compat_warnings": list(compat["warnings"]),
            }
        finally:
            if context is not None:
                with suppress(Exception):
                    await context.close()
            self._release_profile_lock(identity.key)
            import shutil
            with suppress(Exception):
                shutil.rmtree(profile)

    async def _claim_startup_blank_page(
            self, key: Any, ctx: BrowserContext):
        """Reuse the single untouched startup about:blank tab of a background headed context.

        Opening a second tab on a minimized Windows Chromium window restores
        the OS window back to normal and leaves a leftover about:blank tab.
        """
        async with self._cv_lock:
            if self._contexts.get(key) is not ctx:
                return None
            startup = self._startup_pages.get(key, ())
            if not startup:
                return None
            try:
                open_pages = [
                    p for p in (getattr(ctx, "pages", ()) or ())
                    if not p.is_closed()
                ]
            except Exception:
                return None
            if len(open_pages) != 1:
                return None
            candidate = open_pages[0]
            if not any(candidate is initial for initial in startup):
                return None
            try:
                if str(getattr(candidate, "url", "") or "") != "about:blank":
                    return None
            except Exception:
                return None
            self._startup_pages[key] = tuple(
                initial for initial in startup if initial is not candidate
            )
            return candidate

    async def new_page(self, identity: Identity, block_media: bool = False):
        """从账号常驻 context 开一个新 page(可屏蔽图片/视频/字体)。用完请 finish_page()/page.close()。"""
        ctx = await self.context_for(identity)
        is_bg_headed = identity.key in self._background_headed_keys
        page = (
            await self._claim_startup_blank_page(identity.key, ctx)
            if is_bg_headed else None
        )
        if page is None:
            try:
                page = await ctx.new_page()
            except Exception as exc:
                # A user can close the headed Chromium window directly. Patchright
                # then leaves the now-closed BrowserContext object in our cache for
                # a short time, so the next click would otherwise fail forever with
                # TargetClosedError. Evict and relaunch the same account profile
                # once; login cookies are bridged again by context_for().
                detail = f"{type(exc).__name__}: {exc}".lower()
                if "targetclosed" not in detail and "has been closed" not in detail:
                    raise
                await self.close_context(identity.key)
                ctx = await self.context_for(identity)
                is_bg_headed = identity.key in self._background_headed_keys
                page = (
                    await self._claim_startup_blank_page(identity.key, ctx)
                    if is_bg_headed else None
                )
                if page is None:
                    page = await ctx.new_page()
        is_adspower = self._backend_by_key.get(identity.key) == ADSPOWER_BACKEND
        if is_bg_headed and not is_adspower and identity.platform not in {"xhs", "rednote"}:
            with suppress(Exception):
                await self._set_chromium_window_state(ctx, page, "minimized")
        if (
            not is_adspower
            and self.effective_browser_backend(identity) == LOCAL_BACKEND
            and identity.identity_mode == "native"
        ):
            await self._apply_cdp_locality_alignment(page, identity)
        if block_media and identity.platform not in {"xhs", "rednote", "twitter"}:
            async def _route(route):
                if route.request.resource_type in ("image", "media", "font"):
                    await route.abort()
                else:
                    await route.continue_()
            await page.route("**/*", _route)
        return page

    async def _flush_douyin_api_observer(self, key, context) -> None:
        entry = self._douyin_api_observers.get(key)
        if entry and entry[0] is context:
            with suppress(Exception):
                await entry[1].drain_pending()

    def _context_only_has_disposable_pages(
            self, key: Any, context: BrowserContext, *, closing_page=None) -> bool:
        """Return True iff *context* is still managed and has no non-startup tabs left."""
        if context is None or self._contexts.get(key) is not context:
            return False
        if self._backend_by_key.get(key) == ADSPOWER_BACKEND:
            session = self._adspower_sessions.get(key)
            if session is None or not session.started_by_us:
                return False
        startup = self._startup_pages.get(key, ())
        preexisting = self._external_preexisting_pages.get(key, ())
        try:
            for remaining in context.pages:
                if remaining is closing_page or remaining.is_closed():
                    continue
                if any(remaining is ext for ext in preexisting):
                    return False
                if not any(remaining is initial for initial in startup):
                    return False
                if remaining.url != "about:blank":
                    return False
        except Exception:
            # An incomplete inventory is not evidence of an empty window.
            return False
        return True

    async def _cache_storage_state_before_close(
            self, identity: Identity, context: BrowserContext) -> None:
        """Snapshot live cookies/origins before closing an empty task context.

        Health probes and profile refreshes call ``capture_live_storage_state``
        immediately after ``fetch_*_self_profile`` returns. Keeping a short-lived
        snapshot ensures closing a background forced-headed window never drops
        refreshed session cookies.
        """
        if identity.account_id is None:
            return
        platform = str(getattr(identity, "platform", "") or "").strip().lower()
        if not platform:
            return
        with suppress(Exception):
            state = await capture_context_storage_state(
                context,
                platform=platform,
                filter_cookies_by_platform=(platform == "rednote"),
            )
            if isinstance(state, dict) and isinstance(state.get("cookies"), list) and state["cookies"]:
                self._recent_storage_states[identity.key] = (time.monotonic(), state)

    async def release_task_page(self, identity: Identity, page) -> bool:
        """Close a one-shot task and its otherwise-empty managed browser.

        Call under the account read guard. Only the original startup blank
        tabs are disposable; another task/user tab (even a new blank tab), a
        manual window, or a replaced context must never be closed here.
        """
        key = identity.key
        context = getattr(page, "context", None) if page is not None else self._contexts.get(key)
        should_close_context = False
        if context is not None:
            await self._flush_douyin_api_observer(key, context)
            async with self._cv_lock:
                should_close_context = self._context_only_has_disposable_pages(
                    key, context, closing_page=page
                )
            if should_close_context:
                await self._cache_storage_state_before_close(identity, context)
        if should_close_context:
            async with self._cv_lock:
                if self._context_only_has_disposable_pages(
                    key, context, closing_page=page
                ):
                    await self._close_key_unlocked(key)
                    return True
        if page is not None:
            with suppress(Exception):
                await page.close()
        async with self._cv_lock:
            if self._context_only_has_disposable_pages(
                key, context, closing_page=page
            ):
                await self._close_key_unlocked(key)
                return True
        return False

    def is_context_headless(self, key: Any) -> bool:
        """Return True if the active managed context for *key* was launched headless."""
        return bool(self._headless_by_key.get(key, False))

    def is_background_headed_context(self, key: Any) -> bool:
        """Return True if the active managed context was forced headed for background work."""
        return key in self._background_headed_keys

    async def finish_page(self, identity: Identity, page) -> bool:
        """Close a task page, and release its idle context when resident reuse is off
        or when it is a background forced-headed window (avoids leftover blank windows)."""
        if not self.resident_sessions or identity.key in self._background_headed_keys:
            return await self.release_task_page(identity, page)
        if page is not None:
            with suppress(Exception):
                await page.close()
        return False

    async def _visible_task_page(self, identity: Identity):
        """Reuse the account's owned task tab before creating a CDP page.

        Tracks task-tab ownership strictly in Python memory (never writing any
        marker string to ``window.name`` in the page's JavaScript realm, which
        would otherwise be readable by first-party anti-bot scripts).
        """
        ctx = await self.context_for(identity)
        owned = self._task_pages.get(identity.key)
        if owned is not None:
            try:
                if not owned.is_closed():
                    return owned
            except Exception:
                pass
            self._task_pages.pop(identity.key, None)
        pages = list(getattr(ctx, "pages", ()) or ())
        needs_cdp_align = (
            self.effective_browser_backend(identity) == LOCAL_BACKEND
            and identity.identity_mode == "native"
        )

        restored_chat_pages = []
        for candidate in pages:
            try:
                url = str(candidate.url or "").rstrip("/")
                if not candidate.is_closed() and url == (
                        "https://www.xiaohongshu.com/chat"):
                    restored_chat_pages.append(candidate)
            except Exception:
                continue
        if restored_chat_pages:
            candidate = restored_chat_pages[-1]
            for duplicate in restored_chat_pages[:-1]:
                with suppress(Exception):
                    await duplicate.close()
            if needs_cdp_align:
                await self._apply_cdp_locality_alignment(candidate, identity)
            self._task_pages[identity.key] = candidate
            return candidate

        is_patchright = self._backend_by_key.get(identity.key) == "patchright"
        is_adspower = self._backend_by_key.get(identity.key) == ADSPOWER_BACKEND
        preexisting = self._external_preexisting_pages.get(identity.key, ())
        if not is_patchright:
            for candidate in pages:
                try:
                    if candidate.url != "about:blank" or candidate.is_closed():
                        continue
                    if is_adspower and any(candidate is ext for ext in preexisting) and len(pages) > 1:
                        continue
                except Exception:
                    continue
                if needs_cdp_align:
                    await self._apply_cdp_locality_alignment(candidate, identity)
                self._task_pages[identity.key] = candidate
                return candidate

        page = await self.new_page(identity, block_media=False)
        if is_patchright:
            # Patchright 本地 Chrome 启动时的第 1 个 about:blank 会挂载命令行提示横幅，新建干净标签后收起空白页
            for candidate in pages:
                with suppress(Exception):
                    if candidate is not page and candidate.url == "about:blank" and not candidate.is_closed():
                        await candidate.close()
        self._task_pages[identity.key] = page
        return page

    @staticmethod
    def _listener_snapshot(emitter: Any, event: str) -> tuple[Any, ...]:
        getter = getattr(emitter, "listeners", None)
        if not callable(getter):
            return ()
        try:
            return tuple(getter(event) or ())
        except Exception:
            return ()

    @classmethod
    def _remove_new_listeners(
            cls, emitter: Any, event: str,
            before: tuple[Any, ...]) -> None:
        remover = (getattr(emitter, "remove_listener", None)
                   or getattr(emitter, "off", None))
        if not callable(remover):
            return
        allowed = {id(listener) for listener in before}
        for listener in cls._listener_snapshot(emitter, event):
            if id(listener) in allowed:
                continue
            with suppress(Exception):
                remover(event, listener)

    @asynccontextmanager
    async def visible_action(
            self, identity: Identity, *, keep_context: bool | None = None):
        """Serialize visible XHS work and retain account browser sessions.

        Resident sessions are the default for XHS: login, profile refresh and
        scheduled reads therefore use one process/Profile instead of repeatedly
        cold-starting Chrome. ``keep_context=False`` remains an explicit
        one-shot escape hatch for probes and cleanup-sensitive callers.
        """
        retain = (
            self.resident_sessions and identity.platform in {"xhs", "rednote"}
            if keep_context is None else bool(keep_context)
        )
        nested = self._xhs_visible_gate.owned_by_current_task
        if nested:
            async with self._xhs_visible_gate.acquire(identity.key):
                yield
            return
        page_lock = self._xhs_page_locks.setdefault(
            identity.key, asyncio.Lock())
        async with page_lock:
            try:
                async with self._xhs_visible_gate.acquire(identity.key):
                    yield
            finally:
                if not retain:
                    with suppress(Exception):
                        await self.close_context(identity.key)

    def _browser_pids_for_key(self, key: Any) -> tuple[int, ...]:
        """Return known OS process IDs for a managed browser context key."""
        cdp_sess = self._cdp_sessions.get(key)
        owned = getattr(cdp_sess, "owned", None) if cdp_sess is not None else None
        pid = getattr(owned, "pid", None)
        if isinstance(pid, int) and pid > 0:
            return (pid,)
        return self._browser_pids_by_key.get(key, ())

    def active_headed_context_summary(self) -> dict[str, Any]:
        """Return a non-secret snapshot of live resident headed contexts for diagnostics."""
        keys: list[str] = []
        platforms: dict[str, int] = {}
        for key in list(self._contexts):
            if self._headless_by_key.get(key, True):
                continue
            keys.append(str(key))
            pf = self._platform_by_key.get(key) or "unknown"
            platforms[pf] = platforms.get(pf, 0) + 1
        return {
            "count": len(keys),
            "keys": sorted(keys),
            "platforms": platforms,
        }

    async def close_idle_platform_contexts(
        self,
        platforms: Any,
        *,
        exclude_keys: Any = (),
    ) -> int:
        """Immediately close unlocked resident contexts belonging to *platforms*."""
        target_platforms = {
            str(p or "").strip().lower() for p in (platforms or ()) if str(p or "").strip()
        }
        if not target_platforms:
            return 0
        excluded = set(exclude_keys or ())
        async with self._cv_lock:
            victims = [
                key for key in list(self._contexts)
                if key not in excluded
                and not self._key_locked(key)
                and self._platform_by_key.get(key, "") in target_platforms
            ]
            for key in victims:
                await self._close_key_unlocked(key)
            return len(victims)

    @asynccontextmanager
    async def visible_page(
            self, identity: Identity, *, url: str = "",
            keep_context: bool | None = None, foreground: bool = True):
        """Lease the account-owned task page.

        ``foreground=False`` is for routine background reads/writes. It keeps
        the same headed Chrome process and tab, but does not steal focus from
        the CreatorHub window. Login and explicit "open browser" operations
        retain the foreground default.
        """
        retain = (
            self.resident_sessions and identity.platform in {"xhs", "rednote"}
            if keep_context is None else bool(keep_context)
        )
        async with self.visible_action(
                identity, keep_context=retain):
            snapshot = (capture_window_snapshot(CHROMIUM_WINDOW_CLASSES)
                        if foreground else None)
            page = None
            context = None
            keep_background = False
            bg_pids: tuple[int, ...] = ()
            bg_title = ""
            page_listeners: dict[int, tuple[Any, tuple[Any, ...]]] = {}
            context_page_listeners: tuple[Any, ...] = ()
            try:
                previous_page = self._task_pages.get(identity.key)
                if not foreground and snapshot is None:
                    snapshot = capture_window_snapshot(CHROMIUM_WINDOW_CLASSES)
                page = await self._visible_task_page(identity)
                context = self._contexts.get(identity.key)
                is_adspower = self._backend_by_key.get(identity.key) == ADSPOWER_BACKEND
                if not foreground and not is_adspower:
                    bg_pids = self._browser_pids_for_key(identity.key)
                    if not bg_pids and snapshot is not None:
                        discovered = await asyncio.to_thread(
                            discover_new_window_pids, snapshot, CHROMIUM_WINDOW_CLASSES
                        )
                        if discovered:
                            self._browser_pids_by_key[identity.key] = discovered
                            bg_pids = discovered
                    with suppress(Exception):
                        bg_title = str(await page.title() or "").strip()
                    # Keep background browsers in normal (non-minimized) state tucked
                    # behind active windows so document.visibilityState stays visible
                    # and viewport bounds remain authentic, without desktop focus theft.
                    keep_background = previous_page is not page
                    if context is not None and (
                        await self._chromium_window_state(context, page) == "minimized"
                    ):
                        keep_background = True
                        restored_quietly = False
                        if snapshot is not None and (bg_pids or bg_title):
                            restored_quietly = await asyncio.to_thread(
                                restore_windows_to_back,
                                snapshot,
                                CHROMIUM_WINDOW_CLASSES,
                                bg_title,
                                target_pids=bg_pids,
                                timeout=0.35,
                            )
                        if not restored_quietly or (
                            await self._chromium_window_state(context, page) == "minimized"
                        ):
                            await self._set_chromium_window_state(context, page, "normal")
                if context is not None:
                    context_page_listeners = self._listener_snapshot(
                        context, "page")
                    for candidate in list(
                            getattr(context, "pages", ()) or ()):
                        page_listeners[id(candidate)] = (
                            candidate,
                            self._listener_snapshot(candidate, "response"),
                        )
                if keep_background and snapshot is not None:
                    await asyncio.to_thread(
                        send_window_to_back, snapshot,
                        CHROMIUM_WINDOW_CLASSES, bg_title, 0.45,
                        target_pids=bg_pids)
                if url:
                    await page.goto(
                        url, wait_until="domcontentloaded", timeout=30_000)
                if not foreground and not is_adspower and snapshot is not None:
                    if not bg_pids:
                        discovered = await asyncio.to_thread(
                            discover_new_window_pids, snapshot, CHROMIUM_WINDOW_CLASSES
                        )
                        if discovered:
                            self._browser_pids_by_key[identity.key] = discovered
                            bg_pids = discovered
                    if keep_background or bg_pids:
                        await asyncio.to_thread(
                            send_window_to_back, snapshot,
                            CHROMIUM_WINDOW_CLASSES, bg_title, 0.25,
                            target_pids=bg_pids)
                if foreground:
                    if context is not None and (
                        await self._chromium_window_state(context, page) == "minimized"
                    ):
                        await self._set_chromium_window_state(
                            context, page, "normal")
                    with suppress(Exception):
                        await page.bring_to_front()
                    title = ""
                    with suppress(Exception):
                        title = await page.title()
                    default_title = "Rednote" if identity.platform == "rednote" else "小红书"
                    await asyncio.to_thread(
                        bring_window_to_front, snapshot,
                        CHROMIUM_WINDOW_CLASSES, title or default_title, 1.5)
                yield page
            finally:
                # A resident Page must not retain one response callback closure
                # for every scan/login. Keep listeners that predated this
                # lease (proxy/auth hooks) and remove only task-local handlers.
                if context is not None:
                    for candidate in list(
                            getattr(context, "pages", ()) or ()):
                        previous = page_listeners.get(id(candidate))
                        self._remove_new_listeners(
                            candidate, "response",
                            previous[1] if previous else ())
                    self._remove_new_listeners(
                        context, "page", context_page_listeners)
                if page is not None:
                    if not retain:
                        if self._task_pages.get(identity.key) is page:
                            self._task_pages.pop(identity.key, None)
                        with suppress(Exception):
                            await page.close()

    @staticmethod
    async def _chromium_window_state(context, page) -> str:
        """Read the native Chromium window state for one exact task page."""
        session = None
        try:
            session = await context.new_cdp_session(page)
            result = await session.send("Browser.getWindowForTarget")
            return str((result.get("bounds") or {}).get("windowState") or "")
        except Exception:
            return ""
        finally:
            if session is not None:
                with suppress(Exception):
                    await session.detach()

    @staticmethod
    async def _set_chromium_window_state(context, page, state: str) -> bool:
        """Set the native Chromium window state through the page's CDP target."""
        session = None
        try:
            session = await context.new_cdp_session(page)
            result = await session.send("Browser.getWindowForTarget")
            window_id = result.get("windowId")
            if window_id is None:
                return False
            await session.send("Browser.setWindowBounds", {
                "windowId": window_id,
                "bounds": {"windowState": state},
            })
            return True
        except Exception:
            return False
        finally:
            if session is not None:
                with suppress(Exception):
                    await session.detach()

    async def close_context(self, key):
        async with self._cv_lock:
            self._recent_storage_states.pop(key, None)
            await self._close_key_unlocked(key)

    async def capture_live_storage_state(self, identity: Identity) -> Optional[dict]:
        """读取当前已常驻的账号 BrowserContext 最新 storage_state（不主动拉起新浏览器，也不新建临时标签页）。"""
        key = identity.key
        ctx = self._contexts.get(key)
        if ctx is None:
            cached = self._recent_storage_states.pop(key, None)
            if cached is not None and (time.monotonic() - cached[0]) <= 30.0:
                return cached[1]
            return None
        platform = str(getattr(identity, "platform", "") or "").strip().lower()
        try:
            state = await capture_context_storage_state(
                ctx,
                platform=platform,
                filter_cookies_by_platform=(platform == "rednote"),
            )
            if isinstance(state, dict) and isinstance(state.get("cookies"), list) and state["cookies"]:
                return state
        except Exception:
            return None
        return None

    async def collect_idle_sessions(self, now: float | None = None) -> int:
        """Close inactive account sessions across all browser backends."""
        if self.session_idle_seconds <= 0:
            return 0
        sampled = time.time() if now is None else float(now)
        async with self._cv_lock:
            victims = [
                key for key in self._contexts
                if not self._key_locked(key)
                and sampled - self._last_used.get(key, sampled)
                >= self.session_idle_seconds
            ]
            for key in victims:
                await self._close_key_unlocked(key)
            return len(victims)

    async def collect_idle_cdp(self, now: float | None = None) -> int:
        """Backward-compatible alias for the former CDP-only collector."""
        return await self.collect_idle_sessions(now=now)

    async def open_headed(
            self, identity: Identity, *,
            foreground: bool = True, minimized: bool = False) -> BrowserContext:
        """Return one account-owned headed context.

        Non-XHS accounts used to launch a visible context without registering it
        in the manager cache. A manual account window could therefore keep the
        persistent Profile locked while a background reader tried to launch a
        second Chromium process for the same Profile. Registering the headed
        context makes reads, account management and manual windows share the
        already-authenticated session instead of failing with a Profile conflict.
        """
        effective_backend = self.effective_browser_backend(identity)
        reuse_resident = (
            identity.platform in {"xhs", "rednote"}
            or effective_backend == ADSPOWER_BACKEND
            or (
                identity.platform == "twitter"
                and self.resident_sessions
                and identity.key in self._contexts
            )
        )
        if reuse_resident:
            snapshot = (
                capture_window_snapshot(CHROMIUM_WINDOW_CLASSES)
                if (foreground and not minimized) else None
            )
            ctx = await self.context_for(identity)
            pages = list(getattr(ctx, "pages", ()) or ())
            if minimized and effective_backend != ADSPOWER_BACKEND and identity.platform not in {"xhs", "rednote"}:
                if pages:
                    await self._set_chromium_window_state(ctx, pages[0], "minimized")
            elif foreground:
                self._background_headed_keys.discard(identity.key)
                if pages:
                    focus_page = next(
                        (
                            p for p in reversed(pages)
                            if not p.is_closed()
                            and not str(getattr(p, "url", "") or "").lower().startswith(
                                ("devtools://", "chrome-extension://")
                            )
                        ),
                        pages[-1],
                    )
                    if await self._chromium_window_state(ctx, focus_page) == "minimized":
                        await self._set_chromium_window_state(ctx, focus_page, "normal")
                    if effective_backend == ADSPOWER_BACKEND:
                        with suppress(Exception):
                            await focus_page.bring_to_front()
                if snapshot is not None:
                    await asyncio.to_thread(bring_window_to_front, snapshot,
                                            CHROMIUM_WINDOW_CLASSES, "", 1.5)
            return ctx
        snapshot = (
            capture_window_snapshot(CHROMIUM_WINDOW_CLASSES)
            if (foreground and not minimized) else None
        )
        await self.close_context(identity.key)
        await self._close_same_profile_aliases(identity)
        ctx = await self._launch_persistent(
            identity, headless=False, start_minimized=minimized)
        effective_backend = self.effective_browser_backend(identity)
        runtime_id = (
            self.effective_fingerprint_runtime_id(identity)
            if effective_backend == FINGERPRINT_CHROMIUM_BACKEND else "")
        target_pdir = (
            self._runtime_profile_dir(identity, runtime_id)
            if effective_backend == FINGERPRINT_CHROMIUM_BACKEND
            else Path(identity.profile_dir)
        )
        proxy_signature = self.proxy_signature(identity.proxy)
        async with self._cv_lock:
            self._contexts[identity.key] = ctx
            self._platform_by_key[identity.key] = str(getattr(identity, "platform", "") or "").strip().lower()
            self._profile_dir_by_key[identity.key] = self._normalized_profile_dir(target_pdir)
            self._startup_pages[identity.key] = tuple(
                page for page in (getattr(ctx, "pages", ()) or ())
                if getattr(page, "url", "") == "about:blank")
            self._last_used[identity.key] = time.time()
            self._backend_by_key[identity.key] = (
                FINGERPRINT_CHROMIUM_BACKEND
                if effective_backend == FINGERPRINT_CHROMIUM_BACKEND
                else "patchright")
            self._headless_by_key[identity.key] = False
            if runtime_id:
                self._runtime_by_key[identity.key] = runtime_id
            self._proxy_signature_by_key[identity.key] = self._context_signature(
                identity, effective_backend, runtime_id, proxy_signature,
                runtime_version=self._runtime_version_for(
                    effective_backend, runtime_id),
            )
        with suppress(Exception):
            ctx.on("close", lambda *_: self._forget_closed_context(ctx))
        if minimized:
            pages = list(getattr(ctx, "pages", ()) or ())
            if pages:
                await self._set_chromium_window_state(ctx, pages[0], "minimized")
        elif foreground and snapshot is not None:
            await asyncio.to_thread(bring_window_to_front, snapshot,
                                    CHROMIUM_WINDOW_CLASSES, "", 1.5)
        return ctx

    async def _should_overwrite_bridge_cookies(
            self, ctx: BrowserContext, identity: Identity) -> bool:
        """Determine whether DB storage_state should overwrite live Profile cookies.

        For X (Twitter), Xiaohongshu (XHS), and Rednote, overwriting a healthy
        persistent Profile rolls back server-rotated anti-bot / session cookies
        (e.g. ``ct0``/``__cf_bm`` on X, ``websectiga``/``sec_poison_id``/``acw_tc``
        /``loadts`` on XHS). Only overwrite when the live Profile lacks a valid
        primary session cookie or holds a different session than the DB snapshot.
        """
        platform = str(getattr(identity, "platform", "") or "").strip().lower()
        if platform == "twitter":
            probe_urls = ["https://x.com", "https://twitter.com"]
            key_cookie = "auth_token"
            prefer_domain = "x.com"
        elif platform == "xhs":
            probe_urls = [
                "https://www.xiaohongshu.com",
                "https://creator.xiaohongshu.com",
            ]
            key_cookie = "web_session"
            prefer_domain = "xiaohongshu.com"
        elif platform == "rednote":
            probe_urls = [
                "https://www.rednote.com",
                "https://creator.rednote.com",
            ]
            key_cookie = "web_session"
            prefer_domain = "rednote.com"
        else:
            return True

        now = time.time()
        try:
            live_cookies = await ctx.cookies(probe_urls)
        except Exception:
            return False
        live_auth = ""
        live_names: set[str] = set()
        for ck in live_cookies or ():
            if not isinstance(ck, dict):
                continue
            name = str(ck.get("name") or "")
            val = str(ck.get("value") or "").strip()
            if name and val and not _cookie_expired(ck, now):
                live_names.add(name)
            if name != key_cookie or not val or _cookie_expired(ck, now):
                continue
            if prefer_domain in str(ck.get("domain") or "").lower() or not live_auth:
                live_auth = val
        if not live_auth:
            return True
        db_auth = ""
        db_creator_needed = False
        creator_cookie_names = {
            "galaxy_creator_session_id",
            "access-token-creator.xiaohongshu.com",
            "customer-sso-sid",
            "x-user-id-creator.xiaohongshu.com",
            "customerClientId",
        }
        for raw_state in identity.bridge_states or ():
            try:
                cookies = json.loads(raw_state or "{}").get("cookies") or ()
            except Exception:
                continue
            for ck in cookies:
                if not isinstance(ck, dict):
                    continue
                name = str(ck.get("name") or "")
                val = str(ck.get("value") or "").strip()
                if not val or _cookie_expired(ck, now):
                    continue
                if platform == "xhs" and name in creator_cookie_names:
                    db_creator_needed = True
                if name == key_cookie:
                    if prefer_domain in str(ck.get("domain") or "").lower() or not db_auth:
                        db_auth = val
        if db_auth and db_auth != live_auth:
            return True
        # If DB carries creator cookies missing from the live Profile, allow merge
        # (non-overwriting is handled elsewhere; overwrite ensures creator auth is present).
        if platform == "xhs" and db_creator_needed and not (live_names & creator_cookie_names):
            return True
        return False

    async def acquire_headed_page(
            self,
            ctx: BrowserContext,
            identity: Identity,
            *,
            reuse_task_page: bool = False):
        """Acquire or reuse a headed task page with locality alignment applied."""
        is_adspower = self._backend_by_key.get(identity.key) == ADSPOWER_BACKEND
        page = None
        if reuse_task_page:
            owned = self._task_pages.get(identity.key)
            if owned is not None:
                try:
                    if not owned.is_closed() and getattr(owned, "context", None) is ctx:
                        page = owned
                except Exception:
                    page = None
                if page is None:
                    self._task_pages.pop(identity.key, None)
        if page is None:
            pages = list(getattr(ctx, "pages", ()) or ())
            preexisting = self._external_preexisting_pages.get(identity.key, ())
            for candidate in pages:
                try:
                    if candidate.is_closed():
                        continue
                    if is_adspower and any(candidate is ext for ext in preexisting) and len(pages) > 1:
                        continue
                    cur_url = str(getattr(candidate, "url", "") or "")
                    if cur_url == "about:blank" or (
                        reuse_task_page
                        and identity.platform == "twitter"
                        and ("x.com" in cur_url.lower() or "twitter.com" in cur_url.lower())
                    ):
                        page = candidate
                        break
                except Exception:
                    continue
        if page is None:
            page = await ctx.new_page()
        if reuse_task_page:
            self._task_pages[identity.key] = page
        if (
            not is_adspower
            and self.effective_browser_backend(identity) == LOCAL_BACKEND
            and identity.identity_mode == "native"
        ):
            await self._apply_cdp_locality_alignment(page, identity)
        return page

    @asynccontextmanager
    async def temporary_headed_context(
            self,
            identity: Identity,
            *,
            minimized: bool = False,
            keep_context: bool | None = None,
            overwrite_cookies: bool | None = None):
        """Lease a visible persistent context, snapshot state afterwards, and close or park it."""
        ctx = await self.open_headed(
            identity, foreground=not minimized, minimized=minimized)
        retain = bool(keep_context) and bool(self.resident_sessions)
        effective_backend = self.effective_browser_backend(identity)
        try:
            if effective_backend != ADSPOWER_BACKEND:
                should_overwrite = (
                    bool(overwrite_cookies)
                    if overwrite_cookies is not None
                    else await self._should_overwrite_bridge_cookies(ctx, identity)
                )
                await self._bridge_identity_cookies(
                    ctx, identity, overwrite=should_overwrite)
            yield ctx
        finally:
            await self._cache_storage_state_before_close(identity, ctx)
            kept = False
            if retain:
                try:
                    live_pages = [
                        p for p in (getattr(ctx, "pages", ()) or ())
                        if not p.is_closed()
                    ]
                except Exception:
                    live_pages = []
                if live_pages and self._contexts.get(identity.key) is ctx:
                    self._last_used[identity.key] = time.time()
                    if effective_backend != ADSPOWER_BACKEND and identity.platform not in {"xhs", "rednote"}:
                        with suppress(Exception):
                            await self._set_chromium_window_state(ctx, live_pages[0], "minimized")
                    kept = True
            if not kept:
                async with self._cv_lock:
                    await self._close_key_unlocked(identity.key)

    @asynccontextmanager
    async def temporary_fresh_headed_context(self, identity: Identity):
        """Open one isolated visible context while preserving account cookies.

        Douyin can bind a verification state to the persistent browser profile even
        after the signed read API starts returning verification_required. A unique
        profile gives the idempotent browser retry a clean security context while
        keeping the account cookie bridge and stable device identity unchanged.
        """
        profile = (Path(self.profiles_root) / "_douyin_read"
                   / f"acc_{identity.account_id or 'anon'}_{uuid.uuid4().hex}")
        fresh_identity = replace(
            identity,
            account_id=None,
            profile_dir=str(profile),
        )
        ctx = None
        try:
            ctx = await self._launch_persistent(fresh_identity, headless=False)
            await self._bridge_identity_cookies(
                ctx, identity, assume_empty=True, overwrite=True)
            yield ctx
        finally:
            if ctx is not None:
                with suppress(Exception):
                    await ctx.close()
            self._release_profile_lock(fresh_identity.key)
            with suppress(Exception):
                shutil.rmtree(profile)


# 各平台 Cookie 顶域(子域如 creator./edith. 都吃顶域 cookie,一个就够)
_COOKIE_DOMAIN = {
    "douyin": ".douyin.com",
    "xhs": ".xiaohongshu.com",
    "rednote": ".rednote.com",
    "kuaishou": ".kuaishou.com",
    "shipinhao": ".weixin.qq.com",   # 视频号:finder 登录态(_finder_auth/sessionid)挂在 .weixin.qq.com
    "tiktok": ".tiktok.com",
    "bilibili": ".bilibili.com",
    "instagram": ".instagram.com",
    "twitter": ".x.com",
    "facebook": ".facebook.com",
    "youtube": ".youtube.com",
}


def cookie_string_to_state(cookie_str: str, platform: str = "douyin") -> str:
    """把粘贴的 Cookie 或会话 Token 串转成 Patchright storage_state JSON(兜底登录用)。"""
    if platform == "twitter":
        from ..platforms.twitter.protocol import (
            build_twitter_storage_state,
            parse_twitter_credential_input,
        )
        tw_cookies, _ = parse_twitter_credential_input(cookie_str)
        if tw_cookies:
            return build_twitter_storage_state(tw_cookies)
    if platform == "facebook":
        from ..platforms.facebook.protocol import (
            build_facebook_storage_state,
            parse_facebook_credential_input,
        )
        fb_cookies, _ = parse_facebook_credential_input(cookie_str)
        if fb_cookies:
            return build_facebook_storage_state(fb_cookies)
    if platform == "youtube":
        from ..platforms.youtube.protocol import (
            build_youtube_storage_state,
            parse_youtube_credential_input,
        )
        yt_cookies, _ = parse_youtube_credential_input(cookie_str)
        if yt_cookies:
            return build_youtube_storage_state(yt_cookies)
    domains = (
        [".x.com", ".twitter.com"]
        if platform == "twitter"
        else [_COOKIE_DOMAIN.get(platform, ".douyin.com")]
    )
    cookies: List[Dict[str, Any]] = []
    for part in cookie_str.strip().split(";"):
        if "=" not in part:
            continue
        k, v = part.strip().split("=", 1)
        if not k:
            continue
        for dom in domains:
            cookies.append({
                "name": k.strip(), "value": v.strip(),
                "domain": dom, "path": "/",
            })
    return json.dumps({"cookies": cookies, "origins": []})
