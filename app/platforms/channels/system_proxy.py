"""Windows (WinINet) and macOS (networksetup) system proxy management with backup and crash recovery."""
from __future__ import annotations

import json
import os
import re
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from cryptography import x509
from cryptography.x509.oid import NameOID

from app.platforms.channels.local_ca import CA_COMMON_NAME

INTERNET_SETTINGS_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
DEFAULT_PROXY_BYPASS_ITEMS = ("127.0.0.1", "localhost", "[::1]", "<local>")
DEFAULT_MACOS_BYPASS_DOMAINS = ("localhost", "127.0.0.0/8", "127.0.0.1", "::1", "*.local")
BACKUP_FILENAME = "channels_proxy_backup.json"
INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37


@dataclass
class RegistrySnapshot:
    """Captured WinINet Internet Settings values plus existence flags."""

    proxy_enable: int | None
    proxy_server: str | None
    proxy_override: str | None

    def to_backup_dict(self, *, applied_server: str, proxy_port: int) -> dict[str, Any]:
        return {
            "version": 1,
            "applied_proxy_server": applied_server,
            "applied_proxy_port": int(proxy_port),
            "previous": {
                "proxy_enable": self.proxy_enable,
                "proxy_server": self.proxy_server,
                "proxy_override": self.proxy_override,
            },
        }


class SystemProxyBackend(Protocol):
    """Abstraction over registry + WinINet refresh for safe isolated unit tests."""

    @property
    def supported(self) -> bool: ...

    def read_snapshot(self) -> RegistrySnapshot: ...

    def apply_values(
        self,
        *,
        proxy_enable: int | None,
        proxy_server: str | None,
        proxy_override: str | None,
    ) -> None: ...


def current_process_integrity_rid() -> int | None:
    """Return Windows Mandatory Integrity RID (`0x1000` Low, `0x2000` Medium, `0x3000` High)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return None
        try:
            buf = ctypes.create_string_buffer(256)
            ret_len = wintypes.DWORD(0)
            if not advapi32.GetTokenInformation(token, 25, buf, 256, ctypes.byref(ret_len)):
                return None
            psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents.value
            if not psid:
                return None
            sub_cnt = int(advapi32.GetSidSubAuthorityCount(psid).contents.value)
            if sub_cnt <= 0:
                return None
            return int(advapi32.GetSidSubAuthority(psid, sub_cnt - 1).contents.value)
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return None


def _low_integrity_hint(port: int | None = None) -> str:
    port_text = str(port or 2023)
    return (
        "当前 CreatorHub 后端进程处于 Windows 低完整性级别（Low IL），"
        "通常是工作区 .venv\\Scripts\\python.exe 继承了沙箱 Low Mandatory Level 标签，"
        "系统内核会拒绝写入 HKCU\\...\\Internet Settings。"
        f"解决方式：① 改用非低完整性路径的 Python 启动 uvicorn；或 ② 取消勾选「自动托管 Windows 系统代理」，"
        f"启动代理后在 Windows 系统代理设置或 Clash 分流规则中将流量指向 127.0.0.1:{port_text}"
    )


class WindowsWinInetBackend:
    """Real HKCU WinINet registry backend (used only on Windows)."""

    @property
    def supported(self) -> bool:
        return sys.platform == "win32"

    @staticmethod
    def _open_settings_key(winreg: Any, *, write: bool) -> Any:
        access = winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if write else 0)
        try:
            return winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_REG_PATH, 0, access)
        except FileNotFoundError:
            return winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_REG_PATH, 0, access)

    def read_snapshot(self) -> RegistrySnapshot:
        if not self.supported:
            raise RuntimeError("当前操作系统不支持 Windows WinINet 系统代理设置")
        import winreg

        with self._open_settings_key(winreg, write=False) as key:
            return RegistrySnapshot(
                proxy_enable=self._read_reg_value(winreg, key, "ProxyEnable", expected_int=True),
                proxy_server=self._read_reg_value(winreg, key, "ProxyServer", expected_int=False),
                proxy_override=self._read_reg_value(winreg, key, "ProxyOverride", expected_int=False),
            )

    def apply_values(
        self,
        *,
        proxy_enable: int | None,
        proxy_server: str | None,
        proxy_override: str | None,
    ) -> None:
        if not self.supported:
            raise RuntimeError("当前操作系统不支持 Windows WinINet 系统代理设置")
        import ctypes
        import winreg

        try:
            key = self._open_settings_key(winreg, write=True)
        except OSError as exc:
            il = current_process_integrity_rid()
            if il is not None and il < 0x2000:
                raise PermissionError(f"{_low_integrity_hint()}（原始错误: {exc}）") from exc
            raise PermissionError(
                f"打开 Windows Internet Settings 注册表键被拒绝：{exc}；可在下方取消勾选「自动托管系统代理」改用 Clash/手动代理规则"
            ) from exc

        with key:
            for name, fn, val in (
                ("ProxyEnable", self._write_dword_or_delete, proxy_enable),
                ("ProxyServer", self._write_sz_or_delete, proxy_server),
                ("ProxyOverride", self._write_sz_or_delete, proxy_override),
            ):
                try:
                    fn(winreg, key, name, val)
                except OSError as exc:
                    raise PermissionError(
                        f"写入 Windows 系统代理注册表 {name} 失败：{exc}；如被系统策略或代理守卫锁定，可先取消勾选「自动托管系统代理」"
                    ) from exc

        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(None, INTERNET_OPTION_SETTINGS_CHANGED, None, 0)
        wininet.InternetSetOptionW(None, INTERNET_OPTION_REFRESH, None, 0)

    @staticmethod
    def _read_reg_value(winreg: Any, key: Any, name: str, *, expected_int: bool) -> Any:
        try:
            value, _ = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None
        if expected_int:
            try:
                return int(value)
            except Exception:
                return 0
        return str(value) if value is not None else ""

    @staticmethod
    def _write_dword_or_delete(winreg: Any, key: Any, name: str, value: int | None) -> None:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
            return
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))

    @staticmethod
    def _write_sz_or_delete(winreg: Any, key: Any, name: str, value: str | None) -> None:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
            return
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))


@dataclass
class MacOSServiceProxySnapshot:
    """Captured per-service macOS networksetup proxy configuration."""

    service: str
    web_enabled: bool = False
    web_server: str = ""
    web_port: int = 0
    secure_enabled: bool = False
    secure_server: str = ""
    secure_port: int = 0
    socks_enabled: bool = False
    socks_server: str = ""
    socks_port: int = 0
    auto_enabled: bool = False
    auto_url: str = ""
    bypass_domains: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "service": self.service,
            "web_enabled": bool(self.web_enabled),
            "web_server": str(self.web_server or ""),
            "web_port": int(self.web_port or 0),
            "secure_enabled": bool(self.secure_enabled),
            "secure_server": str(self.secure_server or ""),
            "secure_port": int(self.secure_port or 0),
            "socks_enabled": bool(self.socks_enabled),
            "socks_server": str(self.socks_server or ""),
            "socks_port": int(self.socks_port or 0),
            "auto_enabled": bool(self.auto_enabled),
            "auto_url": str(self.auto_url or ""),
            "bypass_domains": list(self.bypass_domains),
        }

    @classmethod
    def from_dict(cls, service: str, raw: dict[str, Any]) -> "MacOSServiceProxySnapshot":
        return cls(
            service=service,
            web_enabled=bool(raw.get("web_enabled")),
            web_server=str(raw.get("web_server") or ""),
            web_port=int(raw.get("web_port") or 0),
            secure_enabled=bool(raw.get("secure_enabled")),
            secure_server=str(raw.get("secure_server") or ""),
            secure_port=int(raw.get("secure_port") or 0),
            socks_enabled=bool(raw.get("socks_enabled")),
            socks_server=str(raw.get("socks_server") or ""),
            socks_port=int(raw.get("socks_port") or 0),
            auto_enabled=bool(raw.get("auto_enabled")),
            auto_url=str(raw.get("auto_url") or ""),
            bypass_domains=[str(x).strip() for x in (raw.get("bypass_domains") or []) if str(x).strip()],
        )

    def active_http_server(self) -> str:
        if self.secure_enabled and self.secure_server and self.secure_port:
            return f"{self.secure_server}:{self.secure_port}"
        if self.web_enabled and self.web_server and self.web_port:
            return f"{self.web_server}:{self.web_port}"
        return ""

    def active_socks_server(self) -> str:
        if self.socks_enabled and self.socks_server and self.socks_port:
            return f"{self.socks_server}:{self.socks_port}"
        return ""


def merge_macos_bypass_domains(existing: list[str] | None) -> list[str]:
    """Append loopback + `.local` bypass entries for macOS without duplicates or Windows-only syntax."""
    items: list[str] = []
    seen: set[str] = set()
    for part in existing or []:
        cleaned = str(part or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            items.append(cleaned)
    for default_item in DEFAULT_MACOS_BYPASS_DOMAINS:
        if default_item.lower() not in seen:
            seen.add(default_item.lower())
            items.append(default_item)
    return items


def _parse_networksetup_proxy_output(text: str) -> tuple[bool, str, int]:
    enabled = bool(re.search(r"(?im)^Enabled:\s*Yes\b", text or ""))
    m_srv = re.search(r"(?im)^Server:\s*(\S+)", text or "")
    m_prt = re.search(r"(?im)^Port:\s*(\d+)", text or "")
    server = m_srv.group(1).strip() if m_srv else ""
    port = int(m_prt.group(1)) if m_prt else 0
    return enabled, server, port


def _parse_networksetup_autoproxy_output(text: str) -> tuple[bool, str]:
    enabled = bool(re.search(r"(?im)^Enabled:\s*Yes\b", text or ""))
    m_url = re.search(r"(?im)^URL:\s*(.+)$", text or "")
    url = m_url.group(1).strip() if m_url else ""
    if url.lower() in {"(null)", "none"}:
        url = ""
    return enabled, url


def _parse_networksetup_bypass_output(text: str) -> list[str]:
    raw = (text or "").strip()
    if not raw or "There aren't any bypass domains" in raw:
        return []
    out: list[str] = []
    for line in raw.splitlines():
        item = line.strip()
        if item and not item.startswith("There aren't"):
            out.append(item)
    return out


def _macos_needs_admin_retry(detail: str) -> bool:
    lower = (detail or "").lower()
    return any(
        marker in lower
        for marker in (
            "requires admin",
            "administrator",
            "not authorized",
            "authorization",
            "permission denied",
            "operation not permitted",
            "error: -",
            "root",
        )
    )


def _macos_is_user_cancelled_auth(detail: str) -> bool:
    lower = (detail or "").lower()
    return any(
        marker in lower
        for marker in ("user canceled", "user cancelled", "(-128)", "canceled by user")
    )


def _run_macos_networksetup_batch(commands: list[list[str]]) -> None:
    """Execute `networksetup` commands directly, falling back to a single macOS admin prompt if required."""
    if not commands:
        return
    remaining_idx = 0
    for idx, cmd in enumerate(commands):
        res = subprocess.run(["/usr/sbin/networksetup", *cmd], capture_output=True, text=True, timeout=10.0)
        if res.returncode == 0:
            remaining_idx = idx + 1
            continue
        detail = "\n".join(part for part in ((res.stdout or "").strip(), (res.stderr or "").strip()) if part)
        if _macos_needs_admin_retry(detail):
            break
        raise RuntimeError(f"macOS networksetup 执行失败（{' '.join(cmd[:2])}）: {detail or res.returncode}")
    else:
        return

    pending = commands[remaining_idx:]
    if not pending:
        return
    shell_parts = [
        " ".join(shlex.quote(arg) for arg in ("/usr/sbin/networksetup", *cmd))
        for cmd in pending
    ]
    shell_cmd = " && ".join(shell_parts)
    escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
    osa = f'do shell script "{escaped}" with administrator privileges'
    try:
        res = subprocess.run(["osascript", "-e", osa], capture_output=True, text=True, timeout=60.0)
    except subprocess.TimeoutExpired as exc:
        raise PermissionError("等待 macOS 系统代理管理员授权超时，请重试并输入密码或触控 ID") from exc
    if res.returncode != 0:
        detail = "\n".join(part for part in ((res.stdout or "").strip(), (res.stderr or "").strip()) if part)
        if _macos_is_user_cancelled_auth(detail):
            raise PermissionError("已取消 macOS 系统代理授权弹窗，未修改系统代理")
        raise PermissionError(f"修改 macOS 系统代理失败: {detail or res.returncode}")


class MacOSNetworkSetupBackend:
    """Real macOS SystemConfiguration proxy backend via `networksetup` + `scutil`."""

    @property
    def supported(self) -> bool:
        return sys.platform == "darwin"

    def list_services(self) -> list[str]:
        if not self.supported:
            return []
        try:
            out = subprocess.check_output(
                ["/usr/sbin/networksetup", "-listallnetworkservices"],
                text=True,
                timeout=5.0,
            )
        except Exception:
            return []
        services: list[str] = []
        for line in out.splitlines():
            clean = line.strip()
            if not clean or clean.startswith("*") or "An asterisk" in clean:
                continue
            services.append(clean)
        active = self.detect_active_service(services)
        if active and active in services:
            services.remove(active)
            services.insert(0, active)
        return services

    def detect_active_service(self, services: list[str] | None = None) -> str:
        if not self.supported:
            return ""
        try:
            nwi = subprocess.check_output(["/usr/sbin/scutil", "--nwi"], text=True, timeout=3.0)
            m_if = re.search(r"Network interfaces:\s*([^\s]+)", nwi)
            if not m_if:
                return (services or [""])[0]
            iface = m_if.group(1).strip()
            ports = subprocess.check_output(
                ["/usr/sbin/networksetup", "-listallhardwareports"],
                text=True,
                timeout=3.0,
            )
            for block in ports.split("Hardware Port:"):
                block = block.strip()
                if not block:
                    continue
                lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
                if not lines:
                    continue
                port_name = lines[0]
                if any(ln == f"Device: {iface}" for ln in lines[1:]):
                    if not services or port_name in services:
                        return port_name
        except Exception:
            pass
        return (services or [""])[0]

    def read_service_snapshot(self, service: str) -> MacOSServiceProxySnapshot | None:
        if not self.supported or not service:
            return None
        try:
            w_res = subprocess.run(
                ["/usr/sbin/networksetup", "-getwebproxy", service],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            if w_res.returncode != 0:
                return None
            s_res = subprocess.run(
                ["/usr/sbin/networksetup", "-getsecurewebproxy", service],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            k_res = subprocess.run(
                ["/usr/sbin/networksetup", "-getsocksfirewallproxy", service],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            a_res = subprocess.run(
                ["/usr/sbin/networksetup", "-getautoproxyurl", service],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            b_res = subprocess.run(
                ["/usr/sbin/networksetup", "-getproxybypassdomains", service],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
        except Exception:
            return None

        web_en, web_srv, web_prt = _parse_networksetup_proxy_output(w_res.stdout)
        sec_en, sec_srv, sec_prt = _parse_networksetup_proxy_output(s_res.stdout if s_res.returncode == 0 else "")
        socks_en, socks_srv, socks_prt = _parse_networksetup_proxy_output(k_res.stdout if k_res.returncode == 0 else "")
        auto_en, auto_url = _parse_networksetup_autoproxy_output(a_res.stdout if a_res.returncode == 0 else "")
        bypass = _parse_networksetup_bypass_output(b_res.stdout if b_res.returncode == 0 else "")
        return MacOSServiceProxySnapshot(
            service=service,
            web_enabled=web_en,
            web_server=web_srv,
            web_port=web_prt,
            secure_enabled=sec_en,
            secure_server=sec_srv,
            secure_port=sec_prt,
            socks_enabled=socks_en,
            socks_server=socks_srv,
            socks_port=socks_prt,
            auto_enabled=auto_en,
            auto_url=auto_url,
            bypass_domains=bypass,
        )

    def read_all_services(self) -> tuple[str, dict[str, MacOSServiceProxySnapshot]]:
        services = self.list_services()
        snaps: dict[str, MacOSServiceProxySnapshot] = {}
        for svc in services:
            snap = self.read_service_snapshot(svc)
            if snap is not None:
                snaps[svc] = snap
        primary = services[0] if services and services[0] in snaps else (next(iter(snaps), ""))
        return primary, snaps

    def apply_creatorhub_proxy(
        self,
        *,
        host: str,
        port: int,
        snaps: dict[str, MacOSServiceProxySnapshot],
    ) -> None:
        commands: list[list[str]] = []
        for svc, snap in snaps.items():
            if snap.auto_enabled:
                commands.append(["-setautoproxystate", svc, "off"])
            # Temporarily disable macOS SOCKS proxy while CreatorHub's HTTP/HTTPS proxy
            # is active (CreatorHub already chains non-Channels traffic to the original
            # upstream mixed-port); leaving SOCKS enabled causes Chromium / WeChatAppEx
            # to route https:// and wss:// directly to SOCKS, bypassing 127.0.0.1:2023.
            if snap.socks_enabled:
                commands.append(["-setsocksfirewallproxystate", svc, "off"])
            merged_bypass = merge_macos_bypass_domains(snap.bypass_domains)
            commands.append(["-setproxybypassdomains", svc, *merged_bypass])
            commands.append(["-setwebproxy", svc, host, str(port)])
            commands.append(["-setwebproxystate", svc, "on"])
            commands.append(["-setsecurewebproxy", svc, host, str(port)])
            commands.append(["-setsecurewebproxystate", svc, "on"])
        _run_macos_networksetup_batch(commands)

    def restore_services(self, targets: dict[str, MacOSServiceProxySnapshot]) -> None:
        commands: list[list[str]] = []
        for svc, orig in targets.items():
            if orig.web_server and orig.web_port:
                commands.append(["-setwebproxy", svc, orig.web_server, str(orig.web_port)])
            commands.append(["-setwebproxystate", svc, "on" if orig.web_enabled else "off"])
            if orig.secure_server and orig.secure_port:
                commands.append(["-setsecurewebproxy", svc, orig.secure_server, str(orig.secure_port)])
            commands.append(["-setsecurewebproxystate", svc, "on" if orig.secure_enabled else "off"])
            if orig.socks_server and orig.socks_port:
                commands.append(["-setsocksfirewallproxy", svc, orig.socks_server, str(orig.socks_port)])
            commands.append(["-setsocksfirewallproxystate", svc, "on" if orig.socks_enabled else "off"])
            if orig.auto_url:
                commands.append(["-setautoproxyurl", svc, orig.auto_url])
            commands.append(["-setautoproxystate", svc, "on" if orig.auto_enabled else "off"])
            if orig.bypass_domains:
                commands.append(["-setproxybypassdomains", svc, *orig.bypass_domains])
            else:
                commands.append(["-setproxybypassdomains", svc, "Empty"])
        _run_macos_networksetup_batch(commands)


def _probe_http_connect_support(host: str, port: int, *, timeout: float = 0.5) -> bool:
    """Detect whether a loopback SOCKS/mixed proxy port (e.g. v2rayN/Clash 10808) also speaks HTTP CONNECT."""
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
        sock.settimeout(timeout)
        sock.sendall(b"CONNECT 127.0.0.1:80 HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n")
        prefix = sock.recv(16)
        return prefix.startswith(b"HTTP/")
    except Exception:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _default_system_proxy_backend() -> Any:
    if sys.platform == "darwin":
        return MacOSNetworkSetupBackend()
    return WindowsWinInetBackend()


def merge_proxy_override(existing: str | None) -> str:
    """Append loopback + `<local>` bypass entries without duplicating existing items."""
    items: list[str] = []
    seen: set[str] = set()
    for part in str(existing or "").split(";"):
        cleaned = part.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            items.append(cleaned)
    for default_item in DEFAULT_PROXY_BYPASS_ITEMS:
        if default_item.lower() not in seen:
            seen.add(default_item.lower())
            items.append(default_item)
    return ";".join(items)


def _matches_creatorhub_server(current_server: str | None, applied_server: str | None) -> bool:
    current = str(current_server or "").strip().lower()
    applied = str(applied_server or "").strip().lower()
    if not current or not applied:
        return False
    if current == applied:
        return True
    # Also accept scheme-mapped form such as http=127.0.0.1:2023;https=127.0.0.1:2023
    return f"={applied}" in current


def parse_loopback_proxy_server(proxy_server: str | None) -> tuple[str, int] | None:
    """Extract `(host, port)` from a WinINet `ProxyServer` value when pointing to 127.0.0.1/localhost."""
    raw = str(proxy_server or "").strip()
    if not raw:
        return None

    candidate = ""
    if ";" in raw or "=" in raw:
        mapped: dict[str, str] = {}
        bare: list[str] = []
        for item in raw.split(";"):
            part = item.strip()
            if not part:
                continue
            if "=" in part:
                scheme, _, val = part.partition("=")
                mapped[scheme.strip().lower()] = val.strip()
            else:
                bare.append(part)
        candidate = mapped.get("https") or mapped.get("http") or (bare[0] if bare else "")
    else:
        candidate = raw

    for prefix in ("https://", "http://"):
        if candidate.lower().startswith(prefix):
            candidate = candidate[len(prefix) :]
            break
    candidate = candidate.strip().rstrip("/")
    if ":" not in candidate:
        return None
    host, _, port_str = candidate.rpartition(":")
    host_clean = host.strip().lower()
    if host_clean not in {"127.0.0.1", "localhost"} or not port_str.isdigit():
        return None
    port = int(port_str)
    if not (1 <= port <= 65535):
        return None
    return ("127.0.0.1" if host_clean == "127.0.0.1" else "localhost", port)


def _probe_tcp_endpoint(host: str, port: int, *, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


_KNOWN_LOCAL_MITM_CA_MARKERS = (
    CA_COMMON_NAME.lower(),
    "channels interceptor ca",
    "mitmproxy",
    "charles proxy",
    "proxyman",
    "fiddler",
    "whistle",
)


def _probe_is_channels_mitm_proxy(host: str, port: int, *, timeout: float = 0.6) -> bool:
    """Detect whether a loopback proxy performs TLS MITM on `channels.weixin.qq.com`.

    Chaining CreatorHub's selective MITM proxy into another local MITM proxy (such as
    another CreatorHub instance or WeChat MP Tools `Channels Interceptor CA` on :5202)
    causes double-MITM certificate verification failures inside `curl_cffi`.
    """
    sock: socket.socket | None = None
    wrapped: ssl.SSLSocket | None = None
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
        sock.settimeout(timeout)
        sock.sendall(
            b"CONNECT channels.weixin.qq.com:443 HTTP/1.1\r\n"
            b"Host: channels.weixin.qq.com:443\r\n\r\n"
        )
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 4096:
            chunk = sock.recv(1024)
            if not chunk:
                break
            buf += chunk
        first_line = buf.split(b"\r\n", 1)[0].decode("latin-1", errors="ignore")
        if " 200 " not in first_line and not first_line.endswith(" 200"):
            return False
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        wrapped = ctx.wrap_socket(sock, server_hostname="channels.weixin.qq.com")
        der = wrapped.getpeercert(binary_form=True)
        if not der:
            return False
        cert = x509.load_der_x509_certificate(der)
        issuer_cns = [
            str(attr.value or "").lower()
            for attr in cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
        ]
        if any(any(marker in cn for marker in _KNOWN_LOCAL_MITM_CA_MARKERS) for cn in issuer_cns):
            return True
        issuer_orgs = [
            str(attr.value or "").lower()
            for attr in cert.issuer.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
        ]
        if any("creatorhub" in org or "mitmproxy" in org for org in issuer_orgs):
            return True
        return False
    except Exception:
        return False
    finally:
        for handle in (wrapped, sock):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass


def _probe_is_creatorhub_channels_proxy(host: str, port: int, *, timeout: float = 0.6) -> bool:
    """Detect whether a loopback HTTP proxy is another CreatorHub Channels MITM proxy.

    When two CreatorHub instances run concurrently (e.g. a second instance fell back to an
    ephemeral port), chaining one Channels MITM proxy into another causes double-MITM:
    the inner proxy signs `channels.weixin.qq.com` with CreatorHub's local CA, which
    `curl_cffi` rejects with `curl: (60) unable to get local issuer certificate`.
    """
    sock: socket.socket | None = None
    wrapped: ssl.SSLSocket | None = None
    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
        sock.settimeout(timeout)
        sock.sendall(
            b"CONNECT channels.weixin.qq.com:443 HTTP/1.1\r\n"
            b"Host: channels.weixin.qq.com:443\r\n\r\n"
        )
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 4096:
            chunk = sock.recv(1024)
            if not chunk:
                break
            buf += chunk
        first_line = buf.split(b"\r\n", 1)[0].decode("latin-1", errors="ignore")
        if " 200 " not in first_line and not first_line.endswith(" 200"):
            return False
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        wrapped = ctx.wrap_socket(sock, server_hostname="channels.weixin.qq.com")
        der = wrapped.getpeercert(binary_form=True)
        if not der:
            return False
        cert = x509.load_der_x509_certificate(der)
        issuer_cns = [
            str(attr.value or "")
            for attr in cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
        ]
        return CA_COMMON_NAME in issuer_cns
    except Exception:
        return False
    finally:
        for handle in (wrapped, sock):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass


def _sanitize_previous_for_self_chain(
    previous: dict[str, Any],
    *,
    current_port: int,
    probe: bool = True,
) -> dict[str, Any]:
    """Strip another CreatorHub Channels proxy from backed-up WinINet baseline."""
    if not probe or int(previous.get("proxy_enable") or 0) != 1:
        return previous
    parsed = parse_loopback_proxy_server(previous.get("proxy_server"))
    if parsed is None:
        return previous
    up_host, up_port = parsed
    if up_port == int(current_port) or _probe_is_creatorhub_channels_proxy(up_host, up_port):
        return {
            "proxy_enable": 0,
            "proxy_server": None,
            "proxy_override": previous.get("proxy_override"),
        }
    return previous


def _sanitize_macos_service_dict(
    raw: dict[str, Any],
    *,
    current_port: int,
    probe: bool = True,
) -> dict[str, Any]:
    out = dict(raw)
    for prefix in ("web", "secure"):
        if not out.get(f"{prefix}_enabled"):
            continue
        srv = str(out.get(f"{prefix}_server") or "").strip()
        prt = int(out.get(f"{prefix}_port") or 0)
        parsed = parse_loopback_proxy_server(f"{srv}:{prt}") if srv and prt else None
        if parsed is None:
            continue
        up_host, up_port = parsed
        if up_port == int(current_port) or (probe and _probe_is_creatorhub_channels_proxy(up_host, up_port)):
            out[f"{prefix}_enabled"] = False
            out[f"{prefix}_server"] = ""
            out[f"{prefix}_port"] = 0
    return out


def _macos_service_matches_server(snap: MacOSServiceProxySnapshot, applied_server: str | None) -> bool:
    applied = str(applied_server or "").strip().lower()
    if not applied:
        return False
    for enabled, srv, prt in (
        (snap.secure_enabled, snap.secure_server, snap.secure_port),
        (snap.web_enabled, snap.web_server, snap.web_port),
    ):
        if enabled and srv and prt and _matches_creatorhub_server(f"{srv}:{prt}", applied):
            return True
    return False


def _extract_macos_upstream_candidate(
    services_map: dict[str, MacOSServiceProxySnapshot],
    *,
    primary_service: str,
    proxy_port: int,
    probe_tcp: bool,
    timeout: float,
) -> dict[str, Any]:
    ordered: list[MacOSServiceProxySnapshot] = []
    if primary_service and primary_service in services_map:
        ordered.append(services_map[primary_service])
    for svc, snap in services_map.items():
        if svc != primary_service:
            ordered.append(snap)

    # First pass: explicit HTTP/HTTPS loopback proxy
    for snap in ordered:
        http_srv = snap.active_http_server()
        if not http_srv:
            continue
        parsed = parse_loopback_proxy_server(http_srv)
        if parsed is None:
            return {
                "enabled": False,
                "host": "",
                "port": 0,
                "server": "",
                "note": f"原代理非本机 HTTP 端口（{http_srv}），直连",
            }
        up_host, up_port = parsed
        if up_port == int(proxy_port):
            continue
        server_text = f"{up_host}:{up_port}"
        if probe_tcp and not _probe_tcp_endpoint(up_host, up_port, timeout=timeout):
            continue
        if probe_tcp and _probe_is_channels_mitm_proxy(up_host, up_port, timeout=timeout):
            continue
        return {
            "enabled": True,
            "host": up_host,
            "port": up_port,
            "server": server_text,
            "note": f"链式上游 {server_text}",
        }

    # Second pass: loopback SOCKS mixed-port (e.g. v2rayN / Clash / sing-box) that speaks HTTP CONNECT
    for snap in ordered:
        socks_srv = snap.active_socks_server()
        if not socks_srv:
            continue
        parsed = parse_loopback_proxy_server(socks_srv)
        if parsed is None:
            continue
        up_host, up_port = parsed
        if up_port == int(proxy_port):
            continue
        server_text = f"{up_host}:{up_port}"
        if probe_tcp:
            if not _probe_tcp_endpoint(up_host, up_port, timeout=timeout):
                continue
            if _probe_is_channels_mitm_proxy(up_host, up_port, timeout=timeout):
                continue
            if not _probe_http_connect_support(up_host, up_port, timeout=min(0.6, timeout)):
                continue
        return {
            "enabled": True,
            "host": up_host,
            "port": up_port,
            "server": server_text,
            "note": f"链式上游 {server_text}（mixed-port）",
        }

    return {"enabled": False, "host": "", "port": 0, "server": "", "note": "系统代理未启用，直连"}


def resolve_upstream_proxy(
    *,
    data_dir: Path | None = None,
    proxy_port: int,
    backend: SystemProxyBackend | None = None,
    probe_tcp: bool = True,
    timeout: float = 0.8,
) -> dict[str, Any]:
    """Inspect pre-existing loopback HTTP/mixed proxy and verify reachability before chaining."""
    ops = backend or _default_system_proxy_backend()

    if isinstance(ops, MacOSNetworkSetupBackend):
        backup: dict[str, Any] | None = None
        if data_dir is not None:
            backup_path = _active_backup_path(data_dir)
            backup = _read_backup(backup_path) if backup_path else None
        if isinstance(backup, dict) and isinstance(backup.get("previous_services"), dict):
            prev_map = {
                svc: MacOSServiceProxySnapshot.from_dict(svc, raw)
                for svc, raw in backup["previous_services"].items()
                if isinstance(raw, dict)
            }
            primary = str(backup.get("primary_service") or "")
            return _extract_macos_upstream_candidate(
                prev_map,
                primary_service=primary,
                proxy_port=proxy_port,
                probe_tcp=probe_tcp,
                timeout=timeout,
            )
        if ops.supported:
            primary, snaps = ops.read_all_services()
            return _extract_macos_upstream_candidate(
                snaps,
                primary_service=primary,
                proxy_port=proxy_port,
                probe_tcp=probe_tcp,
                timeout=timeout,
            )
        return {"enabled": False, "host": "", "port": 0, "server": "", "note": "系统代理未启用，直连"}

    proxy_enable: int | None = None
    proxy_server: str | None = None

    if data_dir is not None:
        backup_path = _active_backup_path(data_dir)
        backup = _read_backup(backup_path) if backup_path else None
        if isinstance(backup, dict) and isinstance(backup.get("previous"), dict):
            prev = backup["previous"]
            proxy_enable = prev.get("proxy_enable")
            proxy_server = prev.get("proxy_server")

    if proxy_enable is None and proxy_server is None and ops.supported:
        try:
            snap = ops.read_snapshot()
            proxy_enable = snap.proxy_enable
            proxy_server = snap.proxy_server
        except Exception:
            pass

    if int(proxy_enable or 0) != 1:
        return {"enabled": False, "host": "", "port": 0, "server": "", "note": "系统代理未启用，直连"}

    parsed = parse_loopback_proxy_server(proxy_server)
    if parsed is None:
        return {
            "enabled": False,
            "host": "",
            "port": 0,
            "server": "",
            "note": f"原代理非本机 HTTP 端口（{proxy_server or '-'}），直连",
        }

    up_host, up_port = parsed
    if up_port == int(proxy_port):
        return {
            "enabled": False,
            "host": "",
            "port": 0,
            "server": "",
            "note": f"原代理端口与当前监听端口相同（{up_port}），跳过同端口转发并改为直连",
        }

    server_text = f"{up_host}:{up_port}"
    if probe_tcp and not _probe_tcp_endpoint(up_host, up_port, timeout=timeout):
        return {
            "enabled": False,
            "host": "",
            "port": 0,
            "server": "",
            "note": f"原代理 {server_text} 当前未监听，自动回退直连",
        }

    if probe_tcp and _probe_is_channels_mitm_proxy(up_host, up_port, timeout=timeout):
        return {
            "enabled": False,
            "host": "",
            "port": 0,
            "server": "",
            "note": f"原代理 {server_text} 为本地视频号拦截代理，已跳过套娃转发并改为直连",
        }

    return {
        "enabled": True,
        "host": up_host,
        "port": up_port,
        "server": server_text,
        "note": f"链式上游 {server_text}",
    }


def _fallback_backup_file() -> Path:
    if sys.platform == "darwin":
        base = Path("~/Library/Application Support").expanduser()
    else:
        base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()).expanduser()
    return (base / "CreatorHub" / BACKUP_FILENAME).resolve()


def _backup_candidates(data_dir: Path) -> tuple[Path, Path]:
    primary = backup_file_for(data_dir)
    fallback = _fallback_backup_file()
    return primary, fallback


def _active_backup_path(data_dir: Path) -> Path | None:
    for candidate in _backup_candidates(data_dir):
        if candidate.is_file():
            return candidate
    return None


def _read_backup(backup_path: Path) -> dict[str, Any] | None:
    if not backup_path.is_file():
        return None
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_backup_at(target_path: Path, text: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        try:
            tmp_path.replace(target_path)
        except PermissionError:
            # Directories with restricted child-delete/rename ACLs allow direct overwrite when replace fails.
            target_path.write_text(text, encoding="utf-8")
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _write_backup(backup_path: Path, payload: dict[str, Any]) -> Path:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        _write_backup_at(backup_path, text)
        return backup_path
    except PermissionError as exc:
        fallback = _fallback_backup_file()
        if fallback != backup_path:
            try:
                _write_backup_at(fallback, text)
                return fallback
            except PermissionError:
                pass
        raise PermissionError(
            f"无法写入代理备份文件 {backup_path}: {exc}"
        ) from exc


def _remove_backup_files(data_dir: Path) -> None:
    for candidate in _backup_candidates(data_dir):
        if not candidate.exists():
            continue
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass


def backup_file_for(data_dir: Path) -> Path:
    return (Path(data_dir).expanduser() / BACKUP_FILENAME).resolve()


def get_system_proxy_state(
    *,
    data_dir: Path | None = None,
    backend: SystemProxyBackend | None = None,
) -> dict[str, Any]:
    """Return current Windows/macOS system proxy state and whether CreatorHub backup exists."""
    ops = backend or _default_system_proxy_backend()
    backup_exists = bool(data_dir and _active_backup_path(data_dir) is not None)
    if not ops.supported:
        return {
            "supported": False,
            "platform": sys.platform,
            "proxy_enable": False,
            "proxy_server": "",
            "proxy_override": "",
            "backup_present": backup_exists,
        }
    if isinstance(ops, MacOSNetworkSetupBackend):
        try:
            primary, snaps = ops.read_all_services()
            chosen = snaps.get(primary) if primary else (next(iter(snaps.values()), None))
            if chosen is None:
                return {
                    "supported": True,
                    "platform": "darwin",
                    "proxy_enable": False,
                    "proxy_server": "",
                    "proxy_override": "",
                    "primary_service": primary,
                    "services_count": 0,
                    "backup_present": backup_exists,
                }
            active_server = chosen.active_http_server()
            if not active_server:
                for snap in snaps.values():
                    cand = snap.active_http_server()
                    if cand:
                        active_server = cand
                        chosen = snap
                        break
            return {
                "supported": True,
                "platform": "darwin",
                "proxy_enable": bool(active_server),
                "proxy_server": active_server,
                "proxy_override": ";".join(chosen.bypass_domains),
                "primary_service": primary or chosen.service,
                "services_count": len(snaps),
                "backup_present": backup_exists,
            }
        except Exception as exc:
            return {
                "supported": False,
                "platform": "darwin",
                "proxy_enable": False,
                "proxy_server": "",
                "proxy_override": "",
                "backup_present": backup_exists,
                "error": str(exc),
            }
    try:
        snap = ops.read_snapshot()
        il = current_process_integrity_rid() if isinstance(ops, WindowsWinInetBackend) else None
        return {
            "supported": True,
            "platform": "win32",
            "proxy_enable": bool(snap.proxy_enable),
            "proxy_server": str(snap.proxy_server or ""),
            "proxy_override": str(snap.proxy_override or ""),
            "backup_present": backup_exists,
            "low_integrity": bool(il is not None and il < 0x2000),
            "integrity_rid": il,
        }
    except Exception as exc:
        return {
            "supported": False,
            "platform": sys.platform,
            "proxy_enable": False,
            "proxy_server": "",
            "proxy_override": "",
            "backup_present": backup_exists,
            "error": str(exc),
        }


def _enable_macos_system_proxy(
    *,
    ops: MacOSNetworkSetupBackend,
    host: str,
    port: int,
    data_dir: Path,
) -> dict[str, Any]:
    proxy_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    proxy_port = int(port)
    target_server = f"{proxy_host}:{proxy_port}"
    backup_path = _active_backup_path(data_dir) or backup_file_for(data_dir)

    primary, snaps = ops.read_all_services()
    if not snaps:
        return {
            "ok": False,
            "supported": True,
            "platform": "darwin",
            "error": "未检测到可配置的 macOS 网络服务；请检查网络设置或取消勾选「自动托管系统代理」改用手动代理",
        }

    existing_backup = _read_backup(backup_path)
    is_real_backend = type(ops) is MacOSNetworkSetupBackend
    already_ours = bool(
        existing_backup
        and existing_backup.get("platform") == "darwin"
        and any(
            _macos_service_matches_server(snap, existing_backup.get("applied_proxy_server"))
            for snap in snaps.values()
        )
    )

    if already_ours and isinstance(existing_backup.get("previous_services"), dict):
        prev_services = {
            svc: _sanitize_macos_service_dict(
                dict(raw), current_port=proxy_port, probe=is_real_backend
            )
            for svc, raw in existing_backup["previous_services"].items()
            if isinstance(raw, dict)
        }
        # Capture any newly added network service not present in older backup
        for svc, snap in snaps.items():
            if svc not in prev_services:
                prev_services[svc] = _sanitize_macos_service_dict(
                    snap.to_dict(), current_port=proxy_port, probe=is_real_backend
                )
        base_primary = str(existing_backup.get("primary_service") or primary)
    else:
        prev_services = {
            svc: _sanitize_macos_service_dict(
                snap.to_dict(), current_port=proxy_port, probe=is_real_backend
            )
            for svc, snap in snaps.items()
        }
        base_primary = primary

    primary_prev = prev_services.get(base_primary) or next(iter(prev_services.values()), {})
    primary_snap = MacOSServiceProxySnapshot.from_dict(base_primary, primary_prev) if primary_prev else None
    summary_server = primary_snap.active_http_server() if primary_snap else ""
    summary_previous = {
        "proxy_enable": 1 if summary_server else 0,
        "proxy_server": summary_server or None,
        "proxy_override": ";".join(primary_snap.bypass_domains) if primary_snap else None,
    }
    backup_payload = {
        "version": 2,
        "platform": "darwin",
        "applied_proxy_server": target_server,
        "applied_proxy_port": proxy_port,
        "primary_service": base_primary,
        "previous_services": prev_services,
        "previous": summary_previous,
    }

    written_backup = _write_backup(backup_path, backup_payload)
    try:
        ops.apply_creatorhub_proxy(host=proxy_host, port=proxy_port, snaps=snaps)
    except Exception as exc:
        if not already_ours:
            _remove_backup_files(data_dir)
        return {
            "ok": False,
            "supported": True,
            "platform": "darwin",
            "error": str(exc),
        }

    after = get_system_proxy_state(data_dir=data_dir, backend=ops)
    return {
        "ok": True,
        **after,
        "applied_server": target_server,
        "backup_path": str(written_backup),
        "previous": summary_previous,
    }


def _restore_macos_system_proxy(
    *,
    ops: MacOSNetworkSetupBackend,
    data_dir: Path,
    expected_port: int | None = None,
) -> dict[str, Any]:
    backup_path = _active_backup_path(data_dir)
    backup = _read_backup(backup_path) if backup_path else None
    _, snaps = ops.read_all_services()

    if backup is not None and backup.get("platform") == "darwin":
        applied_server = str(backup.get("applied_proxy_server") or "")
        matching_services = [
            svc for svc, snap in snaps.items()
            if _macos_service_matches_server(snap, applied_server)
        ]
        if not matching_services:
            _remove_backup_files(data_dir)
            after = get_system_proxy_state(data_dir=data_dir, backend=ops)
            return {
                "ok": True,
                "restored": False,
                "reason": "modified_externally",
                **after,
            }
        prev_services = backup.get("previous_services") or {}
        targets: dict[str, MacOSServiceProxySnapshot] = {}
        for svc, snap in snaps.items():
            raw_prev = prev_services.get(svc)
            if not isinstance(raw_prev, dict):
                continue
            # Only restore services still pointing to CreatorHub (never clobber an external proxy set on another NIC)
            if _macos_service_matches_server(snap, applied_server) or not snap.active_http_server():
                targets[svc] = MacOSServiceProxySnapshot.from_dict(svc, raw_prev)
        if targets:
            ops.restore_services(targets)
        _remove_backup_files(data_dir)
        after = get_system_proxy_state(data_dir=data_dir, backend=ops)
        return {"ok": True, "restored": bool(targets), **after}

    if expected_port is not None:
        expected_server = f"127.0.0.1:{int(expected_port)}"
        fallback_targets: dict[str, MacOSServiceProxySnapshot] = {}
        for svc, snap in snaps.items():
            if _macos_service_matches_server(snap, expected_server):
                fallback_targets[svc] = MacOSServiceProxySnapshot(
                    service=svc,
                    web_enabled=False,
                    web_server=snap.web_server,
                    web_port=snap.web_port,
                    secure_enabled=False,
                    secure_server=snap.secure_server,
                    secure_port=snap.secure_port,
                    socks_enabled=snap.socks_enabled,
                    socks_server=snap.socks_server,
                    socks_port=snap.socks_port,
                    auto_enabled=snap.auto_enabled,
                    auto_url=snap.auto_url,
                    bypass_domains=list(snap.bypass_domains),
                )
        if fallback_targets:
            ops.restore_services(fallback_targets)
            after = get_system_proxy_state(data_dir=data_dir, backend=ops)
            return {"ok": True, "restored": True, "from_fallback": True, **after}

    after = get_system_proxy_state(data_dir=data_dir, backend=ops)
    return {"ok": True, "restored": False, **after}


def enable_system_proxy(
    *,
    host: str = "127.0.0.1",
    port: int = 2023,
    data_dir: Path,
    backend: SystemProxyBackend | None = None,
) -> dict[str, Any]:
    """Back up existing Windows/macOS proxy settings and point system HTTP/HTTPS proxy to `host:port`."""
    ops = backend or _default_system_proxy_backend()
    if not ops.supported:
        return {
            "ok": False,
            "supported": False,
            "error": "自动配置系统代理仅支持 Windows / macOS；请手动将 HTTPS 代理设为 127.0.0.1:" + str(port),
        }
    if isinstance(ops, MacOSNetworkSetupBackend):
        return _enable_macos_system_proxy(ops=ops, host=host, port=port, data_dir=data_dir)

    proxy_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    proxy_port = int(port)
    target_server = f"{proxy_host}:{proxy_port}"
    backup_path = _active_backup_path(data_dir) or backup_file_for(data_dir)

    snap = ops.read_snapshot()
    existing_backup = _read_backup(backup_path)
    # If a backup from CreatorHub is already present and the live proxy still matches it,
    # preserve the pre-CreatorHub snapshot so repeated starts never overwrite the real baseline.
    is_real_backend = isinstance(ops, WindowsWinInetBackend)
    if existing_backup and _matches_creatorhub_server(
        snap.proxy_server, existing_backup.get("applied_proxy_server")
    ):
        previous = _sanitize_previous_for_self_chain(
            dict(existing_backup.get("previous") or {}),
            current_port=proxy_port,
            probe=is_real_backend,
        )
        base_override = previous.get("proxy_override")
        backup_payload = {
            **existing_backup,
            "applied_proxy_server": target_server,
            "applied_proxy_port": proxy_port,
            "previous": previous,
        }
    else:
        raw_previous = {
            "proxy_enable": snap.proxy_enable,
            "proxy_server": snap.proxy_server,
            "proxy_override": snap.proxy_override,
        }
        clean_previous = _sanitize_previous_for_self_chain(
            raw_previous,
            current_port=proxy_port,
            probe=is_real_backend,
        )
        base_override = clean_previous.get("proxy_override")
        backup_payload = {
            "version": 1,
            "applied_proxy_server": target_server,
            "applied_proxy_port": proxy_port,
            "previous": clean_previous,
        }

    written_backup = _write_backup(backup_path, backup_payload)
    new_override = merge_proxy_override(base_override)
    ops.apply_values(
        proxy_enable=1,
        proxy_server=target_server,
        proxy_override=new_override,
    )
    after = get_system_proxy_state(data_dir=data_dir, backend=ops)
    return {
        "ok": True,
        **after,
        "applied_server": target_server,
        "backup_path": str(written_backup),
        "previous": backup_payload.get("previous") or {},
    }


def restore_system_proxy(
    *,
    data_dir: Path,
    expected_port: int | None = None,
    backend: SystemProxyBackend | None = None,
) -> dict[str, Any]:
    """Restore Windows/macOS proxy settings from backup, guarding against clobbering external user changes."""
    ops = backend or _default_system_proxy_backend()
    backup_path = _active_backup_path(data_dir)
    if not ops.supported:
        return {"ok": True, "supported": False, "restored": False}
    if isinstance(ops, MacOSNetworkSetupBackend):
        return _restore_macos_system_proxy(ops=ops, data_dir=data_dir, expected_port=expected_port)

    backup = _read_backup(backup_path) if backup_path else None
    snap = ops.read_snapshot()

    if backup is not None:
        applied_server = str(backup.get("applied_proxy_server") or "")
        # Only revert registry if system proxy still points to CreatorHub (or ProxyEnable was left on by us).
        if snap.proxy_server and not _matches_creatorhub_server(snap.proxy_server, applied_server):
            _remove_backup_files(data_dir)
            after = get_system_proxy_state(data_dir=data_dir, backend=ops)
            return {
                "ok": True,
                "restored": False,
                "reason": "modified_externally",
                **after,
            }
        prev = backup.get("previous") or {}
        ops.apply_values(
            proxy_enable=prev.get("proxy_enable"),
            proxy_server=prev.get("proxy_server"),
            proxy_override=prev.get("proxy_override"),
        )
        _remove_backup_files(data_dir)
        after = get_system_proxy_state(data_dir=data_dir, backend=ops)
        return {"ok": True, "restored": True, **after}

    if expected_port is not None and _matches_creatorhub_server(
        snap.proxy_server, f"127.0.0.1:{int(expected_port)}"
    ):
        ops.apply_values(
            proxy_enable=0,
            proxy_server=snap.proxy_server,
            proxy_override=snap.proxy_override,
        )
        after = get_system_proxy_state(data_dir=data_dir, backend=ops)
        return {"ok": True, "restored": True, "from_fallback": True, **after}

    after = get_system_proxy_state(data_dir=data_dir, backend=ops)
    return {"ok": True, "restored": False, **after}


def recover_stale_system_proxy(
    data_dir: Path,
    *,
    backend: SystemProxyBackend | None = None,
) -> dict[str, Any]:
    """Clean up a leftover Windows system proxy left active by an unclean shutdown."""
    if _active_backup_path(data_dir) is None:
        return {"ok": True, "recovered": False}
    result = restore_system_proxy(data_dir=data_dir, backend=backend)
    return {"recovered": bool(result.get("restored")), **result}
