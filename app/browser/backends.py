"""Pluggable browser runtime launch plans.

The account/profile lifecycle remains owned by :mod:`app.browser.manager`.
Backends in this module only describe which Chromium executable to launch and
which engine-level identity arguments it needs.  This keeps platform code on
the existing Playwright-compatible BrowserContext/Page API.
"""
from __future__ import annotations

import hashlib
import os
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .identity import Identity, resolve_effective_fingerprint_traits
from .runtime_catalog import detect_chromium_version


DEFAULT_BACKEND = "default"
LOCAL_BACKEND = "local"
FINGERPRINT_CHROMIUM_BACKEND = "fingerprint_chromium"
BITBROWSER_BACKEND = "bitbrowser"
ACCOUNT_BROWSER_BACKENDS = {
    DEFAULT_BACKEND,
    LOCAL_BACKEND,
    FINGERPRINT_CHROMIUM_BACKEND,
    BITBROWSER_BACKEND,
}
WEBRTC_MODES = ("conceal", "disable", "allow")

_BLOCKED_EXTRA_ARG_PREFIXES = {
    "--user-data-dir", "--remote-debugging-address",
    "--remote-debugging-port", "--remote-debugging-pipe",
    "--proxy-server", "--proxy-pac-url", "--no-proxy-server",
    "--fingerprint", "--fingerprint-platform",
    "--fingerprint-platform-version", "--fingerprint-brand",
    "--fingerprint-brand-version", "--fingerprint-hardware-concurrency",
    "--fingerprint-gpu-vendor", "--fingerprint-gpu-renderer",
    "--disable-spoofing", "--timezone", "--lang", "--accept-lang",
    "--window-size", "--no-sandbox", "--disable-web-security",
    "--ignore-certificate-errors", "--load-extension",
    "--disable-extensions-except",
}


class BrowserBackendError(RuntimeError):
    """Base error raised by a configured browser runtime."""


class BrowserBackendUnavailableError(BrowserBackendError):
    """The selected runtime cannot be launched on this machine."""


@dataclass(frozen=True)
class BrowserLaunchPlan:
    name: str
    label: str
    executable_path: str
    args: tuple[str, ...]
    headless: bool
    engine_controlled_identity: bool = False
    runtime_id: str = ""
    version: str = ""
    compat_auto_disable_spoofing: tuple[str, ...] = ()
    compat_warnings: tuple[str, ...] = ()


def _parse_version_parts(version: str) -> tuple[int, int, int, int]:
    parts: list[int] = []
    for raw in str(version or "").strip().split(".")[:4]:
        digits = "".join(ch for ch in raw if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    while len(parts) < 4:
        parts.append(0)
    return (parts[0], parts[1], parts[2], parts[3])


def fingerprint_runtime_compat(version: str) -> dict[str, object]:
    """Return known upstream compatibility guards for a Fingerprint Chromium build.

    Upstream ``adryfish/fingerprint-chromium`` ``150.0.7871.186`` has an unfixed
    canvas noise addressing regression that causes deterministic renderer
    SIGSEGV / main-thread freezes on 2D ``getImageData`` / ``toDataURL`` and
    WebGL ``readPixels`` whenever ``--fingerprint`` is active without
    ``--disable-spoofing=canvas`` (upstream issues #94, #95, #104, #112, #114, #115).
    """
    ver = str(version or "").strip()
    major, minor, build, patch = _parse_version_parts(ver)
    affected_150_canvas_crash = (
        major == 150
        and (
            build == 0
            or (minor == 0 and build == 7871 and patch <= 186)
        )
    )
    if affected_150_canvas_crash:
        label_ver = ver or "150.0.7871.186"
        return {
            "auto_disable_spoofing": ("canvas",),
            "note": "已自动启用 150 防崩保护（自动跳过 Canvas 噪点伪装）",
            "warnings": (
                f"已为 Fingerprint Chromium {label_ver} 自动启用 --disable-spoofing=canvas，"
                "规避上游 Canvas/WebGL 像素读回（getImageData / readPixels / toDataURL）"
                "导致的渲染进程崩溃或卡死；其余指纹隔离（UA/Client Hints、deviceMemory、"
                "WebGL 硬件元数据、Audio、Font、ClientRects、时区、语言、WebRTC）保持启用。",
            ),
        }
    return {
        "auto_disable_spoofing": (),
        "note": "",
        "warnings": (),
    }


class BrowserRuntimeBackend(Protocol):
    name: str
    label: str

    @property
    def available(self) -> bool: ...

    @property
    def unavailable_reason(self) -> str: ...

    def launch_plan(
        self, identity: Identity, *, requested_headless: bool,
    ) -> BrowserLaunchPlan: ...


def fingerprint_seed_u32(seed: str) -> int:
    """Map an arbitrary persistent account seed to Chromium's uint32 seed."""
    value = str(seed or "0").strip()
    if value.isdigit():
        numeric = int(value)
        if 0 <= numeric <= 0xFFFFFFFF:
            return numeric
    raw = value.encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:4], "big")


def _host_fingerprint_platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    return "linux"


def _accept_language(locale: str) -> str:
    value = str(locale or "zh-CN").strip() or "zh-CN"
    base = value.split("-", 1)[0]
    return value if base == value else f"{value},{base}"


def parse_extra_launch_args(value: str) -> tuple[str, ...]:
    """Parse user-supplied Chromium switches while protecting owned settings."""
    raw = str(value or "").strip()
    if not raw:
        return ()
    if len(raw) > 1200 or any(
            ord(char) < 32 and char not in "\t\r\n" for char in raw):
        raise ValueError("浏览器启动参数格式无效")
    # The UI documents newline/comma separation while shlex keeps quoted
    # values containing spaces together on every host platform.
    normalized = raw.replace("\r", " ").replace("\n", " ").replace(",", " ")
    try:
        tokens = shlex.split(normalized, posix=True)
    except ValueError as exc:
        raise ValueError("浏览器启动参数引号不完整") from exc
    result = []
    for token in tokens:
        if not token.startswith("--") or len(token) > 240:
            raise ValueError("启动参数必须使用 --参数 或 --参数=值 格式")
        name = token.split("=", 1)[0].lower()
        if name in _BLOCKED_EXTRA_ARG_PREFIXES:
            raise ValueError(f"启动参数与账号环境冲突: {name}")
        result.append(token)
    return tuple(dict.fromkeys(result))


class FingerprintChromiumBackend:
    """Engine-level fingerprint Chromium launched by Patchright.

    The browser owns Canvas/WebGL/Audio/navigator identity.  CreatorHub must
    therefore skip its legacy JavaScript fingerprint injection for this plan.
    """

    name = FINGERPRINT_CHROMIUM_BACKEND
    label = "Fingerprint Chromium · 开源内核"

    def __init__(
        self,
        executable_path: str = "",
        *,
        allow_headless: bool = False,
        platform: str = "auto",
        runtime_id: str = "",
        version: str = "",
        label: str = "",
    ):
        self._raw_path = str(executable_path or "").strip()
        self.allow_headless = bool(allow_headless)
        self.runtime_id = str(runtime_id or "").strip()
        provided_version = str(version or "").strip()
        detected_version = ""
        path = self.executable_path
        if path is not None and path.is_file():
            detected_version = detect_chromium_version(path)
        # 优先使用磁盘可执行文件的实时版本，避免就地覆盖升级内核（如 148 -> 150）后
        # 仍沿用库里缓存的旧版本号而漏掉对应版本的防崩兼容保护。
        self.version = detected_version or provided_version
        self.label = str(label or "").strip() or self.__class__.label
        requested_platform = str(platform or "auto").strip().lower()
        self.platform = (
            _host_fingerprint_platform()
            if requested_platform == "auto"
            else requested_platform
        )
        if self.platform not in {"windows", "linux", "macos"}:
            self.platform = _host_fingerprint_platform()

    @property
    def compat_profile(self) -> dict[str, object]:
        return fingerprint_runtime_compat(self.version)

    @property
    def executable_path(self) -> Path | None:
        if not self._raw_path:
            return None
        return Path(self._raw_path).expanduser().resolve()

    @property
    def available(self) -> bool:
        path = self.executable_path
        return bool(path and path.is_file())

    @property
    def unavailable_reason(self) -> str:
        if not self._raw_path:
            return "未配置 engine.fingerprint_chromium_path"
        if not self.available:
            return "fingerprint_chromium_path 指向的浏览器不存在"
        return ""

    def launch_plan(
        self, identity: Identity, *, requested_headless: bool,
    ) -> BrowserLaunchPlan:
        path = self.executable_path
        if path is None or not path.is_file():
            raise BrowserBackendUnavailableError(self.unavailable_reason)

        locale = str(identity.locale or "zh-CN").strip() or "zh-CN"
        timezone = (
            str(identity.timezone_id or "Asia/Shanghai").strip()
            or "Asia/Shanghai"
        )
        traits = resolve_effective_fingerprint_traits(
            identity, default_platform=self.platform
        )
        platform = traits["platform"]
        brand = traits["brand"]
        platform_version = traits["platform_version"]
        brand_version = traits["brand_version"]
        hw_concurrency = int(traits["hardware_concurrency"] or 0)
        accepted = (str(identity.fp_accept_languages or "").strip()
                    or _accept_language(locale))
        args = [
            f"--fingerprint={fingerprint_seed_u32(identity.fp_seed)}",
            f"--fingerprint-platform={platform}",
            f"--fingerprint-brand={brand}",
            f"--timezone={timezone}",
            f"--lang={locale}",
            f"--accept-lang={accepted}",
        ]
        if str(identity.fp_webrtc_mode or "conceal") != "allow":
            args.append("--disable-non-proxied-udp")
        if platform_version:
            args.append(
                f"--fingerprint-platform-version={platform_version}")
        if brand_version:
            args.append(
                f"--fingerprint-brand-version={brand_version}")
        if hw_concurrency > 0:
            args.append(
                "--fingerprint-hardware-concurrency=" + str(hw_concurrency))
        try:
            runtime_major = int(self.version.split(".", 1)[0])
        except (TypeError, ValueError):
            runtime_major = 0
        # Upstream exposed explicit WebGL vendor/renderer only in 139-143;
        # Chrome 144+ removed both flags and derives GPU from the seed.
        if 139 <= runtime_major < 144:
            if identity.fp_gpu_vendor:
                args.append(
                    f"--fingerprint-gpu-vendor={identity.fp_gpu_vendor}")
            if identity.fp_gpu_renderer:
                args.append(
                    f"--fingerprint-gpu-renderer={identity.fp_gpu_renderer}")
        compat = self.compat_profile
        auto_disabled = tuple(compat["auto_disable_spoofing"])
        compat_warnings = tuple(compat["warnings"])
        disabled = [
            value.strip().lower()
            for value in str(identity.fp_disable_spoofing or "").split(",")
            if value.strip().lower()
            in {"font", "audio", "canvas", "clientrects", "gpu"}
        ]
        for module_name in auto_disabled:
            if module_name not in disabled:
                disabled.append(module_name)
        if disabled:
            args.append("--disable-spoofing=" + ",".join(dict.fromkeys(disabled)))
        args.extend(parse_extra_launch_args(identity.fp_extra_args))
        return BrowserLaunchPlan(
            name=self.name,
            label=self.label,
            executable_path=str(path),
            args=tuple(args),
            # The upstream runtime documents that headless only normalizes the
            # UA and still leaks other headless traits.  Keep it opt-in.
            headless=bool(requested_headless and self.allow_headless),
            engine_controlled_identity=True,
            runtime_id=self.runtime_id,
            version=self.version,
            compat_auto_disable_spoofing=auto_disabled,
            compat_warnings=compat_warnings,
        )
