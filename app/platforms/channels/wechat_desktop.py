"""Desktop WeChat process lookup, foreground wake, and clean restart helpers (zero injection)."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .wmpf_cdp import discover_wechat_processes

_MAIN_WECHAT_EXES = ("Weixin.exe", "WeChat.exe")
_MAIN_WECHAT_EXES_LOWER = frozenset(name.lower() for name in _MAIN_WECHAT_EXES)
_MAIN_WECHAT_MAC_LOWER = frozenset({"wechat", "weixin"})
_MACOS_WECHAT_BUNDLE_IDS = ("com.tencent.xinWeChat",)
_SIMPLE_CACHE_ENTRY_RE = re.compile(r"^[0-9a-f]{16}_0$")
_WECHAT_CACHE_SCRIPT_TARGETS = (
    b"libpag.min.js",
    b"libpag.js",
    b"virtual_svg-icons-register.publish",
)


def _wechat_web_profile_roots() -> list[Path]:
    """Return WeChat Chromium/Radium web profile directories for the current OS."""
    roots: list[Path] = []
    if sys.platform == "darwin":
        roots.append(
            Path("~/Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/radium/web/profiles").expanduser()
        )
    elif sys.platform == "win32":
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            raw = os.environ.get(env_key)
            if not raw:
                continue
            base = Path(raw)
            roots.append(base / "Tencent" / "xwechat" / "radium" / "web" / "profiles")
            roots.append(base / "Tencent" / "WeChat" / "radium" / "web" / "profiles")
    return roots


def _match_channels_script_cache_entry(entry_path: Path) -> bool:
    """Return True if a Chromium SimpleCache *_0 header belongs to a hookable res.wx.qq.com JS asset."""
    try:
        with entry_path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        return False
    if b"res.wx.qq.com" not in head:
        return False
    return any(marker in head for marker in _WECHAT_CACHE_SCRIPT_TARGETS)


def evict_wechat_channels_script_cache() -> int:
    """Evict ONLY stale long-lived CDN JS cache files (`libpag*.js`, `virtual_svg*.js`) in WeChat web profiles.

    WeChat 4.2 LiteApp fetches `res.wx.qq.com/.../libpag.min.js` which Tencent CDN serves with
    `Cache-Control: max-age=31536000`. If cached before CreatorHub's proxy started, Chromium serves it
    from disk for a full year without ever hitting `127.0.0.1:2023`. Removing only those specific
    SimpleCache files preserves all login state, cookies, IndexedDB, and chat data.
    """
    removed = 0
    for root in _wechat_web_profile_roots():
        if not root.is_dir():
            continue
        try:
            profiles = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
        except OSError:
            continue
        for prof in profiles:
            cache_data = prof / "Cache" / "Cache_Data"
            if not cache_data.is_dir():
                continue
            try:
                entries = list(cache_data.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or not _SIMPLE_CACHE_ENTRY_RE.fullmatch(entry.name):
                    continue
                if not _match_channels_script_cache_entry(entry):
                    continue
                prefix = entry.name[:-2]
                for suffix in ("_0", "_1", "_s"):
                    target = cache_data / f"{prefix}{suffix}"
                    if target.is_file():
                        try:
                            target.unlink()
                            removed += 1
                        except OSError:
                            pass
    return removed


def _creation_flags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _query_process_exe_path(pid: int) -> Path | None:
    """Resolve full executable path of a local PID using PROCESS_QUERY_LIMITED_INFORMATION."""
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            buf_len = wintypes.DWORD(4096)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return None
            raw = str(buf.value or "").strip()
            if not raw:
                return None
            candidate = Path(raw)
            return candidate if candidate.is_file() else None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def _registry_install_candidates() -> list[Path]:
    if sys.platform != "win32":
        return []
    candidates: list[Path] = []
    try:
        import winreg

        roots = [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]
        subkeys = [
            (r"Software\Tencent\Weixin", "Weixin.exe"),
            (r"Software\Tencent\WeChat", "WeChat.exe"),
            (r"Software\WOW6432Node\Tencent\Weixin", "Weixin.exe"),
            (r"Software\WOW6432Node\Tencent\WeChat", "WeChat.exe"),
        ]
        for root in roots:
            for subkey, exe_name in subkeys:
                try:
                    with winreg.OpenKey(root, subkey, 0, winreg.KEY_QUERY_VALUE) as key:
                        for value_name in ("InstallPath", "ExePath"):
                            try:
                                val, _ = winreg.QueryValueEx(key, value_name)
                            except FileNotFoundError:
                                continue
                            raw = str(val or "").strip().strip('"')
                            if not raw:
                                continue
                            p = Path(raw)
                            if p.suffix.lower() == ".exe":
                                candidates.append(p)
                            else:
                                candidates.append(p / exe_name)
                except OSError:
                    continue
    except Exception:
        pass
    return candidates


def _standard_install_candidates() -> list[Path]:
    if sys.platform != "win32":
        return []
    bases: list[Path] = []
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        raw = os.environ.get(env_key)
        if raw:
            bases.append(Path(raw))
    out: list[Path] = []
    for base in bases:
        out.append(base / "Tencent" / "Weixin" / "Weixin.exe")
        out.append(base / "Tencent" / "WeChat" / "WeChat.exe")
    return out


def _macos_app_candidates() -> list[Path]:
    return [
        Path("/Applications/WeChat.app"),
        Path("/Applications/Weixin.app"),
        Path("~/Applications/WeChat.app").expanduser(),
        Path("~/Applications/Weixin.app").expanduser(),
    ]


def find_wechat_executable() -> Path | None:
    """Locate desktop WeChat (`Weixin.exe`/`WeChat.exe` on Windows or `WeChat.app` on macOS)."""
    if sys.platform == "darwin":
        for proc in discover_wechat_processes():
            if str(proc.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER:
                raw_path = str(proc.get("path") or "").strip()
                if raw_path:
                    p = Path(raw_path)
                    for parent in p.parents:
                        if parent.suffix.lower() == ".app" and parent.is_dir():
                            return parent
        for candidate in _macos_app_candidates():
            try:
                if candidate.is_dir():
                    return candidate.resolve()
            except OSError:
                continue
        return None

    if sys.platform != "win32":
        return None

    for proc in discover_wechat_processes():
        name = str(proc.get("name") or "")
        pid = int(proc.get("pid") or 0)
        if name.lower() in _MAIN_WECHAT_EXES_LOWER and pid > 0:
            exe = _query_process_exe_path(pid)
            if exe is not None and exe.name.lower() in _MAIN_WECHAT_EXES_LOWER:
                return exe

    for candidate in (*_registry_install_candidates(), *_standard_install_candidates()):
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _launch_executable_detached(exe_path: Path) -> None:
    flags = 0
    if sys.platform == "win32":
        flags = int(getattr(subprocess, "DETACHED_PROCESS", 0x00000008)) | int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    subprocess.Popen(
        [str(exe_path)],
        cwd=str(exe_path.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )


def open_or_focus_wechat() -> dict[str, Any]:
    """Wake or launch desktop WeChat without triggering browser protocol dialogs."""
    if sys.platform == "darwin":
        was_running = any(
            str(p.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER
            for p in discover_wechat_processes()
        )
        app_path = find_wechat_executable()
        if app_path is not None:
            try:
                res = subprocess.run(["/usr/bin/open", "-a", str(app_path)], capture_output=True, text=True, timeout=8.0)
                if res.returncode == 0:
                    return {
                        "ok": True,
                        "launched": not was_running,
                        "was_running": was_running,
                        "exe_path": str(app_path),
                        "message": "已唤起电脑微信窗口" if was_running else "已启动电脑微信客户端",
                    }
                last_err = (res.stderr or res.stdout or "").strip()
            except Exception as exc:
                last_err = str(exc)
        else:
            last_err = ""
        for bid in _MACOS_WECHAT_BUNDLE_IDS:
            try:
                res = subprocess.run(["/usr/bin/open", "-b", bid], capture_output=True, text=True, timeout=8.0)
                if res.returncode == 0:
                    return {
                        "ok": True,
                        "launched": not was_running,
                        "was_running": was_running,
                        "exe_path": "",
                        "message": "已唤起电脑微信窗口" if was_running else "已启动电脑微信客户端",
                    }
            except Exception as exc:
                last_err = str(exc)
        return {
            "ok": False,
            "error": f"未能自动唤起电脑微信，请手动打开桌面微信（{last_err or '未检测到 WeChat.app'}）",
        }

    if sys.platform != "win32":
        return {"ok": False, "error": "仅支持在 Windows / macOS 桌面环境自动唤起微信"}

    was_running = any(
        str(p.get("name") or "").lower() in _MAIN_WECHAT_EXES_LOWER
        for p in discover_wechat_processes()
    )
    exe_path = find_wechat_executable()
    if exe_path is not None:
        try:
            _launch_executable_detached(exe_path)
            return {
                "ok": True,
                "launched": not was_running,
                "was_running": was_running,
                "exe_path": str(exe_path),
                "message": "已唤起电脑微信窗口" if was_running else "已启动电脑微信客户端",
            }
        except Exception as exc:
            last_err = str(exc)
    else:
        last_err = ""

    startfile = getattr(os, "startfile", None)
    if callable(startfile):
        try:
            startfile("weixin://")
            return {
                "ok": True,
                "launched": not was_running,
                "was_running": was_running,
                "exe_path": "",
                "message": "已唤起电脑微信",
            }
        except OSError as exc:
            last_err = str(exc)

    return {
        "ok": False,
        "error": f"未能自动唤起电脑微信，请手动打开桌面微信（{last_err or '未检测到安装路径'}）",
    }


def restart_wechat(*, wait_timeout: float = 3.0) -> dict[str, Any]:
    """Close running desktop WeChat and relaunch it so system proxy settings take effect."""
    if sys.platform == "darwin":
        app_path = find_wechat_executable()
        if app_path is None:
            return {
                "ok": False,
                "error": "未定位到 WeChat.app，请手动在顶部菜单栏退出微信后重新打开",
            }
        running_main = [
            p
            for p in discover_wechat_processes()
            if str(p.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER
        ]
        if running_main:
            try:
                subprocess.run(
                    ["/usr/bin/osascript", "-e", 'tell application id "com.tencent.xinWeChat" to quit'],
                    capture_output=True,
                    timeout=5.0,
                )
            except Exception:
                pass
            deadline = time.monotonic() + max(1.0, float(wait_timeout))
            while time.monotonic() < deadline:
                still = [
                    p
                    for p in discover_wechat_processes()
                    if str(p.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER
                ]
                if not still:
                    break
                time.sleep(0.15)
            else:
                # Graceful fallback SIGTERM only to verified WeChat.app main PIDs
                for p in discover_wechat_processes():
                    if str(p.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER:
                        pid = int(p.get("pid") or 0)
                        if pid > 0:
                            try:
                                os.kill(pid, signal.SIGTERM)
                            except OSError:
                                pass
                grace_end = time.monotonic() + 1.5
                while time.monotonic() < grace_end:
                    if not any(
                        str(p.get("name") or "").lower() in _MAIN_WECHAT_MAC_LOWER
                        for p in discover_wechat_processes()
                    ):
                        break
                    time.sleep(0.15)
        try:
            evict_wechat_channels_script_cache()
        except Exception:
            pass
        try:
            res = subprocess.run(["/usr/bin/open", "-a", str(app_path)], capture_output=True, text=True, timeout=8.0)
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or str(res.returncode)).strip())
        except Exception as exc:
            return {"ok": False, "error": f"重新启动微信失败，请手动打开桌面微信: {exc}"}
        return {
            "ok": True,
            "restarted": bool(running_main),
            "exe_path": str(app_path),
            "message": (
                "已重新启动电脑微信，请在弹出的微信窗口登录进入后，点开「文件传输助手」中的桥接链接"
                if running_main
                else "已启动电脑微信，请登录后在「文件传输助手」点开桥接链接"
            ),
        }

    if sys.platform != "win32":
        return {"ok": False, "error": "仅支持在 Windows / macOS 桌面环境自动重开微信"}

    exe_path = find_wechat_executable()
    if exe_path is None:
        return {
            "ok": False,
            "error": "未定位到桌面微信安装路径，请手动在右下角托盘退出微信后重新打开",
        }

    running_main = [
        p
        for p in discover_wechat_processes()
        if str(p.get("name") or "").lower() in _MAIN_WECHAT_EXES_LOWER
    ]
    if running_main:
        seen_names = sorted({str(p["name"]) for p in running_main if p.get("name")})
        for exe_name in seen_names:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/IM", exe_name],
                    capture_output=True,
                    timeout=6.0,
                    creationflags=_creation_flags(),
                )
            except Exception:
                pass

        deadline = time.monotonic() + max(0.5, float(wait_timeout))
        while time.monotonic() < deadline:
            still_alive = any(
                str(p.get("name") or "").lower() in _MAIN_WECHAT_EXES_LOWER
                for p in discover_wechat_processes()
            )
            if not still_alive:
                break
            time.sleep(0.15)

    try:
        _launch_executable_detached(exe_path)
    except Exception as exc:
        return {"ok": False, "error": f"重新启动微信失败，请手动打开桌面微信: {exc}"}

    return {
        "ok": True,
        "restarted": bool(running_main),
        "exe_path": str(exe_path),
        "message": (
            "已重新启动电脑微信，请在弹出的微信窗口点击「进入微信」，再点开「文件传输助手」中的桥接链接"
            if running_main
            else "已启动电脑微信，请登录后在「文件传输助手」点开桥接链接"
        ),
    }
