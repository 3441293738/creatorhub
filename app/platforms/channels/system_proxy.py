"""Windows WinINet and macOS single-domain PAC system proxy management with backup and recovery."""
from __future__ import annotations

import json
import os
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from cryptography import x509
from cryptography.x509.oid import NameOID

from app.platforms.channels.local_ca import ALLOWED_INTERCEPT_HOSTS, CA_COMMON_NAME

INTERNET_SETTINGS_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
DEFAULT_PROXY_BYPASS_ITEMS = ("127.0.0.1", "localhost", "[::1]", "<local>")
BACKUP_FILENAME = "channels_proxy_backup.json"
PAC_PATH = "/channels.pac"
INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37


def build_channels_pac(host: str = "127.0.0.1", port: int = 2023) -> str:
    """Build a minimal PAC script that ONLY routes allowed Channels hosts to local proxy."""
    proxy_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    proxy_port = int(port or 2023)
    hosts_js = " || ".join(f'host === "{h}"' for h in sorted(ALLOWED_INTERCEPT_HOSTS))
    return (
        "function FindProxyForURL(url, host) {\n"
        f"  if ({hosts_js}) {{\n"
        f'    return "PROXY {proxy_host}:{proxy_port}";\n'
        "  }\n"
        '  return "DIRECT";\n'
        "}\n"
    )


def _is_creatorhub_pac_url(url: str | None, expected_port: int | None = None) -> bool:
    raw = str(url or "").strip().lower()
    if not raw or raw == "(null)" or not raw.endswith(PAC_PATH):
        return False
    if expected_port is not None:
        return raw in {
            f"http://127.0.0.1:{int(expected_port)}{PAC_PATH}",
            f"http://localhost:{int(expected_port)}{PAC_PATH}",
        }
    return raw.startswith(("http://127.0.0.1:", "http://localhost:"))


def _macos_list_enabled_services() -> list[str]:
    try:
        res = subprocess.run(
            ["networksetup", "-listallnetworkservices"],
            capture_output=True,
            text=True,
            timeout=6.0,
        )
    except Exception:
        return []
    if res.returncode != 0:
        return []
    services: list[str] = []
    for line in (res.stdout or "").splitlines():
        item = line.strip()
        if not item or item.startswith("*") or item.lower().startswith("an asterisk"):
            continue
        services.append(item)
    return services


def _macos_hardware_port_map() -> dict[str, str]:
    """Map BSD device name (e.g. 'en0') -> macOS hardware port / service name (e.g. 'Ethernet')."""
    try:
        res = subprocess.run(
            ["networksetup", "-listallhardwareports"],
            capture_output=True,
            text=True,
            timeout=6.0,
        )
    except Exception:
        return {}
    if res.returncode != 0:
        return {}
    mapping: dict[str, str] = {}
    current_port = ""
    for line in (res.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("Hardware Port:"):
            current_port = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Device:") and current_port:
            dev = stripped.split(":", 1)[1].strip()
            if dev:
                mapping[dev] = current_port
            current_port = ""
    return mapping


def _macos_default_route_interface() -> str:
    try:
        res = subprocess.run(
            ["route", "-n", "get", "default"],
            capture_output=True,
            text=True,
            timeout=4.0,
        )
    except Exception:
        return ""
    if res.returncode != 0:
        return ""
    for line in (res.stdout or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("interface:"):
            return stripped.split(":", 1)[1].strip()
    return ""


def _macos_interface_has_ipv4(device: str) -> bool:
    if not device:
        return False
    try:
        res = subprocess.run(
            ["ipconfig", "getifaddr", device],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return res.returncode == 0 and bool((res.stdout or "").strip())
    except Exception:
        return False


def _macos_target_services() -> list[str]:
    """Return enabled macOS network services to manage (default-route service + active primary interfaces)."""
    enabled = _macos_list_enabled_services()
    if not enabled:
        return []
    dev_to_port = _macos_hardware_port_map()
    port_to_dev = {port: dev for dev, port in dev_to_port.items()}
    default_iface = _macos_default_route_interface()
    default_service = dev_to_port.get(default_iface, "")

    chosen: list[str] = []
    if default_service and default_service in enabled:
        chosen.append(default_service)

    for svc in enabled:
        if svc in chosen:
            continue
        low = svc.lower()
        dev = port_to_dev.get(svc, "")
        if _macos_interface_has_ipv4(dev):
            chosen.append(svc)
        elif any(tok in low for tok in ("wi-fi", "wifi", "ethernet", "usb", "lan")) and "bridge" not in low:
            chosen.append(svc)

    return chosen or enabled[:1]


def _macos_read_autoproxy(service: str) -> dict[str, Any]:
    try:
        res = subprocess.run(
            ["networksetup", "-getautoproxyurl", service],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
    except Exception:
        return {"url": "", "enabled": False}
    if res.returncode != 0:
        return {"url": "", "enabled": False}
    url_val = ""
    enabled_val = False
    for line in (res.stdout or "").splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        k = key.strip().lower()
        v = val.strip()
        if k == "url":
            url_val = "" if v == "(null)" else v
        elif k == "enabled":
            enabled_val = v.lower() in {"yes", "on", "true", "1"}
    return {"url": url_val, "enabled": enabled_val}


def _macos_run_admin_shell(shell_cmd: str, *, timeout: float = 60.0) -> tuple[bool, str]:
    """Run a shell command with native macOS Touch ID / password authorization via osascript."""
    escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
    script = f'do shell script "{escaped}" with administrator privileges'
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "等待 macOS 管理员授权弹窗超时，请重试"
    except Exception as exc:
        return False, f"调用 macOS 授权弹窗失败: {exc}"
    if res.returncode == 0:
        return True, ""
    err = (res.stderr or res.stdout or "").strip()
    if "user canceled" in err.lower() or "(-128)" in err:
        return False, "已取消 macOS 管理员授权弹窗，未能修改系统代理配置"
    return False, err or f"osascript 退出码 {res.returncode}"


def _macos_run_networksetup_batch(commands: list[list[str]], *, allow_elevation: bool = True) -> tuple[bool, str]:
    """Run networksetup commands directly first; fall back to a single macOS admin prompt if needed."""
    if not commands:
        return True, ""
    pending: list[list[str]] = []
    last_err = ""
    for idx, cmd in enumerate(commands):
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=8.0)
        except Exception as exc:
            last_err = str(exc)
            pending = commands[idx:]
            break
        if res.returncode != 0:
            last_err = (res.stderr or res.stdout or "").strip()
            pending = commands[idx:]
            break
    if not pending:
        return True, ""
    if not allow_elevation:
        return False, last_err or "修改 macOS 网络代理需要管理员权限"
    shell_cmd = " && ".join(shlex.join(cmd) for cmd in pending)
    return _macos_run_admin_shell(shell_cmd)


def _macos_get_system_proxy_state(*, data_dir: Path | None = None) -> dict[str, Any]:
    backup_exists = bool(data_dir and _active_backup_path(data_dir) is not None)
    services = _macos_target_services()
    if not services:
        return {
            "supported": False,
            "mode": "pac",
            "proxy_enable": False,
            "proxy_server": "",
            "proxy_override": "",
            "pac_url": "",
            "services": [],
            "backup_present": backup_exists,
            "error": "未检测到可用的 macOS 网络服务",
        }
    active_pac_url = ""
    any_enabled = False
    service_states: dict[str, dict[str, Any]] = {}
    for svc in services:
        st = _macos_read_autoproxy(svc)
        service_states[svc] = st
        if st.get("enabled") and st.get("url"):
            any_enabled = True
            if not active_pac_url or _is_creatorhub_pac_url(st.get("url")):
                active_pac_url = str(st.get("url") or "")
    return {
        "supported": True,
        "mode": "pac",
        "proxy_enable": any_enabled,
        "proxy_server": active_pac_url,
        "proxy_override": "",
        "pac_url": active_pac_url,
        "services": services,
        "service_states": service_states,
        "backup_present": backup_exists,
    }


def _macos_enable_system_proxy(*, host: str, port: int, data_dir: Path) -> dict[str, Any]:
    services = _macos_target_services()
    if not services:
        return {
            "ok": False,
            "supported": False,
            "mode": "pac",
            "error": "未检测到可用的 macOS 网络服务，请在系统设置 → 网络 → 代理中手动配置自动代理（PAC）",
        }

    proxy_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    proxy_port = int(port)
    target_pac_url = f"http://{proxy_host}:{proxy_port}{PAC_PATH}"
    backup_path = _active_backup_path(data_dir) or backup_file_for(data_dir)
    existing_backup = _read_backup(backup_path)

    prev_services: dict[str, dict[str, Any]] = {}
    existing_prev = (
        existing_backup.get("macos_previous_services")
        if isinstance(existing_backup, dict) and isinstance(existing_backup.get("macos_previous_services"), dict)
        else {}
    )
    commands: list[list[str]] = []
    for svc in services:
        cur = _macos_read_autoproxy(svc)
        if svc in existing_prev and _is_creatorhub_pac_url(cur.get("url")):
            prev_services[svc] = dict(existing_prev[svc])
        elif _is_creatorhub_pac_url(cur.get("url")):
            prev_services[svc] = {"url": "", "enabled": False}
        else:
            prev_services[svc] = {"url": str(cur.get("url") or ""), "enabled": bool(cur.get("enabled"))}
        if not (cur.get("enabled") and str(cur.get("url") or "").strip().lower() == target_pac_url.lower()):
            commands.append(["networksetup", "-setautoproxyurl", svc, target_pac_url])
            commands.append(["networksetup", "-setautoproxystate", svc, "on"])

    backup_payload = {
        "version": 2,
        "platform": "darwin",
        "mode": "pac",
        "applied_pac_url": target_pac_url,
        "applied_proxy_port": proxy_port,
        "macos_previous_services": prev_services,
    }
    written_backup = _write_backup(backup_path, backup_payload)

    if commands:
        ok, err = _macos_run_networksetup_batch(commands, allow_elevation=True)
        if not ok:
            return {
                "ok": False,
                "supported": True,
                "mode": "pac",
                "error": f"设置 macOS 单域名 PAC 失败：{err}；也可取消勾选自动托管并在网络代理中填入 {target_pac_url}",
            }

    after = _macos_get_system_proxy_state(data_dir=data_dir)
    return {
        "ok": True,
        **after,
        "applied_server": target_pac_url,
        "backup_path": str(written_backup),
        "previous": prev_services,
    }


def _macos_restore_system_proxy(*, data_dir: Path, expected_port: int | None = None) -> dict[str, Any]:
    backup_path = _active_backup_path(data_dir)
    backup = _read_backup(backup_path) if backup_path else None
    commands: list[list[str]] = []

    if isinstance(backup, dict) and isinstance(backup.get("macos_previous_services"), dict):
        applied_pac = str(backup.get("applied_pac_url") or "").strip().lower()
        for svc, prev in backup["macos_previous_services"].items():
            cur = _macos_read_autoproxy(svc)
            cur_url = str(cur.get("url") or "").strip().lower()
            # Guard against clobbering an external PAC URL configured after CreatorHub started.
            if cur_url and applied_pac and cur_url != applied_pac and not _is_creatorhub_pac_url(cur_url):
                continue
            prev_url = str((prev or {}).get("url") or "").strip()
            prev_enabled = bool((prev or {}).get("enabled"))
            if prev_enabled and prev_url:
                commands.append(["networksetup", "-setautoproxyurl", svc, prev_url])
                commands.append(["networksetup", "-setautoproxystate", svc, "on"])
            else:
                if prev_url:
                    commands.append(["networksetup", "-setautoproxyurl", svc, prev_url])
                commands.append(["networksetup", "-setautoproxystate", svc, "off"])
        if commands:
            ok, err = _macos_run_networksetup_batch(commands, allow_elevation=True)
            if not ok:
                after = _macos_get_system_proxy_state(data_dir=data_dir)
                return {"ok": False, "restored": False, "error": err, **after}
        _remove_backup_files(data_dir)
        after = _macos_get_system_proxy_state(data_dir=data_dir)
        return {"ok": True, "restored": bool(commands), **after}

    if expected_port is not None:
        for svc in _macos_target_services():
            cur = _macos_read_autoproxy(svc)
            if cur.get("enabled") and _is_creatorhub_pac_url(cur.get("url"), expected_port=expected_port):
                commands.append(["networksetup", "-setautoproxystate", svc, "off"])
        if commands:
            ok, err = _macos_run_networksetup_batch(commands, allow_elevation=True)
            after = _macos_get_system_proxy_state(data_dir=data_dir)
            if not ok:
                return {"ok": False, "restored": False, "error": err, **after}
            return {"ok": True, "restored": True, "from_fallback": True, **after}

    after = _macos_get_system_proxy_state(data_dir=data_dir)
    return {"ok": True, "restored": False, **after}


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


def resolve_upstream_proxy(
    *,
    data_dir: Path | None = None,
    proxy_port: int,
    backend: SystemProxyBackend | None = None,
    probe_tcp: bool = True,
    timeout: float = 0.8,
) -> dict[str, Any]:
    """Inspect pre-existing WinINet loopback HTTP proxy and verify reachability before chaining."""
    ops = backend or WindowsWinInetBackend()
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

    if probe_tcp and _probe_is_creatorhub_channels_proxy(up_host, up_port, timeout=timeout):
        return {
            "enabled": False,
            "host": "",
            "port": 0,
            "server": "",
            "note": f"原代理 {server_text} 同为 CreatorHub 视频号本地代理，已跳过套娃转发并改为直连",
        }

    return {
        "enabled": True,
        "host": up_host,
        "port": up_port,
        "server": server_text,
        "note": f"链式上游 {server_text}",
    }


def _fallback_backup_file() -> Path:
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
    """Return current Windows WinINet or macOS PAC proxy state and whether CreatorHub backup exists."""
    if backend is None and sys.platform == "darwin":
        return _macos_get_system_proxy_state(data_dir=data_dir)
    ops = backend or WindowsWinInetBackend()
    backup_exists = bool(data_dir and _active_backup_path(data_dir) is not None)
    if not ops.supported:
        return {
            "supported": False,
            "proxy_enable": False,
            "proxy_server": "",
            "proxy_override": "",
            "backup_present": backup_exists,
        }
    try:
        snap = ops.read_snapshot()
        il = current_process_integrity_rid() if isinstance(ops, WindowsWinInetBackend) else None
        return {
            "supported": True,
            "mode": "wininet",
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
            "proxy_enable": False,
            "proxy_server": "",
            "proxy_override": "",
            "backup_present": backup_exists,
            "error": str(exc),
        }


def enable_system_proxy(
    *,
    host: str = "127.0.0.1",
    port: int = 2023,
    data_dir: Path,
    backend: SystemProxyBackend | None = None,
) -> dict[str, Any]:
    """Back up existing Windows WinINet (or macOS PAC) proxy settings and route Channels traffic to `host:port`."""
    if backend is None and sys.platform == "darwin":
        return _macos_enable_system_proxy(host=host, port=port, data_dir=data_dir)
    ops = backend or WindowsWinInetBackend()
    if not ops.supported:
        return {
            "ok": False,
            "supported": False,
            "error": "自动配置系统代理仅支持 Windows / macOS；请手动将 HTTPS 代理设为 127.0.0.1:" + str(port),
        }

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
    """Restore WinINet or macOS PAC settings from backup, guarding against clobbering external changes."""
    if backend is None and sys.platform == "darwin":
        return _macos_restore_system_proxy(data_dir=data_dir, expected_port=expected_port)
    ops = backend or WindowsWinInetBackend()
    backup_path = _active_backup_path(data_dir)
    if not ops.supported:
        return {"ok": True, "supported": False, "restored": False}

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
