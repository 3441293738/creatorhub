"""全局与单任务下载目录清洗、真实可写探测与跨平台原生文件夹选择器。"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import unquote, urlsplit
import uuid

from app import runtime as app_runtime
from app.settings import get_setting
from app.windowing import bring_window_to_front, capture_window_snapshot

_INVISIBLE_CHARS_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]"
)
_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("'", "'"),
    ("`", "`"),
    ("“", "”"),
    ("‘", "’"),
)
_WIN_INVALID_CHARS = set('<>"|?*')
_POSIX_ESCAPED_RE = re.compile(r"\\([ \t()&'\"\[\];,!])")
_folder_picker_lock = threading.Lock()


def format_bytes_human(num_bytes: int | None) -> str:
    if num_bytes is None or num_bytes < 0:
        return ""
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    value = float(num_bytes)
    for idx, unit in enumerate(units):
        if value < 1024.0 or idx == len(units) - 1:
            if idx <= 1:
                return f"{int(round(value))} {unit}"
            if value >= 100:
                return f"{value:.0f} {unit}"
            if value >= 10:
                return f"{value:.1f} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return ""


def default_download_dir_raw() -> str:
    return str(getattr(getattr(app_runtime, "cfg", None), "engine", None).media_dir or "./data/media")


def default_download_root() -> Path:
    return Path(default_download_dir_raw()).expanduser().resolve()


def normalize_user_dir_input(raw: str | os.PathLike[str] | None) -> tuple[str, list[str]]:
    """清洗用户手填或从资源管理器/Finder 粘贴的目录路径，返回 (清洗后路径, 自动修正说明列表)。"""
    text = str(raw or "")
    notices: list[str] = []

    if "\r" in text or "\n" in text:
        text = text.replace("\r", "").replace("\n", "")
    text = text.strip()
    if not text:
        return "", notices

    cleaned_invis = _INVISIBLE_CHARS_RE.sub("", text)
    if cleaned_invis != text:
        text = cleaned_invis.strip()
        notices.append("已自动清理复制携带的不可见字符")

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("路径包含非法控制字符，请重新粘贴或点击「选择文件夹」")

    unquoted = False
    while len(text) >= 2:
        matched = False
        for left, right in _QUOTE_PAIRS:
            if text.startswith(left) and text.endswith(right):
                text = text[len(left):-len(right)].strip()
                unquoted = True
                matched = True
                break
        if not matched:
            break
    if unquoted:
        notices.append("已自动去除路径两侧引号")

    if not text:
        return "", notices

    if text.lower().startswith("file://"):
        parsed = urlsplit(text)
        path_part = unquote(parsed.path or "")
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", path_part):
            path_part = path_part[1:]
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            text = f"\\\\{parsed.netloc}{path_part.replace('/', os.sep)}"
        else:
            text = path_part
        text = text.strip()
        notices.append("已自动转换 file:// 路径")

    fixed_fullwidth = False
    if "：" in text and re.match(r"^[A-Za-z]：", text):
        text = text[0] + ":" + text[2:]
        fixed_fullwidth = True
    if "＼" in text or "／" in text:
        sep = "\\" if os.name == "nt" else "/"
        text = text.replace("＼", sep).replace("／", sep)
        fixed_fullwidth = True
    if fixed_fullwidth:
        notices.append("已自动修正全角符号")

    if os.name == "nt":
        if re.fullmatch(r"[A-Za-z]:", text):
            text = f"{text}\\"
            notices.append("已自动补全磁盘根目录斜杠")
        # 校验 Windows 非法字符（保留索引 1 处的盘符冒号，如 D:\foo）
        check_part = text[2:] if re.match(r"^[A-Za-z]:", text) else text
        if ":" in check_part or any(ch in _WIN_INVALID_CHARS for ch in check_part):
            raise ValueError('路径包含 Windows 不允许的字符（如 < > " | ? * 或多余冒号）')
        # 规范化非 UNC 路径中的多余连续斜杠并统一使用系统分隔符
        if not text.startswith(("\\\\", "//")):
            if "/" in text:
                text = text.replace("/", "\\")
        else:
            text = "\\\\" + text.lstrip("\\/").replace("/", "\\")
    else:
        if "\\" in text and not Path(text).expanduser().exists():
            unescaped = _POSIX_ESCAPED_RE.sub(r"\1", text)
            if unescaped != text:
                text = unescaped
                notices.append("已自动还原路径中的转义空格")

    return text.strip(), notices


def get_effective_download_root(custom_dir: str = "") -> Path:
    """解析当前有效下载根目录：任务自定义 > 全局下载设置 > 引擎默认 media_dir。"""
    raw = str(custom_dir or "").strip()
    if not raw:
        raw = str(get_setting("download_dir", "") or "").strip()
    if raw:
        try:
            cleaned, _ = normalize_user_dir_input(raw)
            if cleaned:
                return Path(cleaned).expanduser().resolve()
        except ValueError:
            pass
    return default_download_root()


def is_default_equivalent(raw_dir: str) -> bool:
    cleaned = str(raw_dir or "").strip()
    if not cleaned:
        return True
    try:
        norm, _ = normalize_user_dir_input(cleaned)
        if not norm:
            return True
        if norm == default_download_dir_raw().strip():
            return True
        return Path(norm).expanduser().resolve() == default_download_root()
    except (ValueError, OSError, RuntimeError):
        return False


def _friendly_fs_error(exc: BaseException, target: Path) -> str:
    winerr = getattr(exc, "winerror", None)
    errno = getattr(exc, "errno", None)
    if isinstance(exc, PermissionError) or winerr in {5, 19} or errno in {13, 30}:
        return f"当前账户对目录无写入权限（或所在磁盘为只读）：{target}"
    if isinstance(exc, FileExistsError):
        return f"该路径已存在同名文件，无法作为文件夹使用：{target}"
    if winerr in {3, 15, 21, 53, 67, 1231}:
        return f"找不到目标磁盘或网络位置，请确认盘符拼写正确且外置硬盘已连接：{target}"
    if winerr in {123, 161, 206}:
        return f"目录路径格式不合法或路径过长：{target}"
    if errno == 28 or winerr == 112:
        return f"所在磁盘空间已满，无法写入：{target}"
    return f"目录不可用（{exc}）"


def _probe_dir_writable(directory: Path) -> tuple[bool, str]:
    probe_name = f".creatorhub_write_probe_{uuid.uuid4().hex[:10]}.tmp"
    probe_path = directory / probe_name
    fd: int | None = None
    try:
        fd = os.open(str(probe_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        fd = None
        return True, ""
    except OSError as exc:
        return False, _friendly_fs_error(exc, directory)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            probe_path.unlink(missing_ok=True)
        except OSError:
            pass


def _nearest_existing_ancestor(target: Path) -> Path | None:
    cur = target
    seen: set[str] = set()
    while True:
        key = str(cur)
        if key in seen:
            return None
        seen.add(key)
        try:
            if cur.exists():
                return cur
        except OSError:
            return None
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def _disk_free_bytes(directory: Path) -> tuple[int | None, int | None]:
    try:
        usage = shutil.disk_usage(str(directory))
        return int(usage.free), int(usage.total)
    except OSError:
        return None, None


def picker_supported() -> bool:
    if sys.platform in {"win32", "darwin"}:
        return True
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    if shutil.which("zenity") or shutil.which("kdialog"):
        return True
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def build_module_subdirs(root: Path) -> list[dict[str, str]]:
    return [
        {"module": "主页作品监控", "pattern": str(root / "<作者昵称>")},
        {"module": "通用链接下载", "pattern": str(root / "share")},
        {"module": "关键词采集", "pattern": str(root / "keyword-collections")},
        {"module": "推荐流采集", "pattern": str(root / "feed_works" / "<平台>")},
    ]


def inspect_download_dir(
    raw_dir: str | None,
    *,
    probe_write: bool = True,
) -> dict[str, Any]:
    """在不创建/修改目标目录的前提下，检测输入路径的合法性、绝对路径、剩余空间与写入权限。"""
    default_root = default_download_root()
    raw_input = str(raw_dir or "")
    notices: list[str] = []
    warnings: list[str] = []

    try:
        cleaned, notices = normalize_user_dir_input(raw_input)
    except ValueError as exc:
        return {
            "ok": False,
            "configured_dir": "",
            "cleaned_dir": raw_input.strip(),
            "effective_dir": str(default_root),
            "default_dir": str(default_root),
            "is_custom": False,
            "is_relative": False,
            "is_unc": False,
            "exists": False,
            "will_create": False,
            "writable": False,
            "free_bytes": None,
            "total_bytes": None,
            "free_label": "",
            "notices": notices,
            "warning": "",
            "error": str(exc),
            "subdirs": build_module_subdirs(default_root),
            "picker_supported": picker_supported(),
        }

    using_default = not cleaned
    is_unc = os.name == "nt" and cleaned.startswith("\\\\")
    if is_unc:
        warnings.append("检测到局域网共享路径（UNC），建议在资源管理器中「映射网络驱动器」为本地盘符（如 Z:\\），以确保二创工坊等全部模块稳定兼容")

    expanded = default_root if using_default else Path(cleaned).expanduser()
    is_relative = (not using_default) and (not expanded.is_absolute())
    try:
        resolved = expanded.resolve()
    except (OSError, RuntimeError) as exc:
        return {
            "ok": False,
            "configured_dir": cleaned,
            "cleaned_dir": cleaned,
            "effective_dir": cleaned or str(default_root),
            "default_dir": str(default_root),
            "is_custom": not using_default,
            "is_relative": is_relative,
            "is_unc": is_unc,
            "exists": False,
            "will_create": False,
            "writable": False,
            "free_bytes": None,
            "total_bytes": None,
            "free_label": "",
            "notices": notices,
            "warning": "；".join(warnings),
            "error": _friendly_fs_error(exc, expanded),
            "subdirs": build_module_subdirs(default_root),
            "picker_supported": picker_supported(),
        }

    is_custom = (not using_default) and (resolved != default_root)
    if is_relative and is_custom:
        warnings.append(
            "你填写的是相对路径，实际会保存在软件数据目录内；如需存到外部文件夹或移动硬盘，请点击「选择文件夹」或填写带盘符/根目录的完整路径"
        )

    exists = False
    will_create = False
    writable = False
    error = ""
    free_bytes: int | None = None
    total_bytes: int | None = None

    try:
        exists = resolved.exists()
    except OSError as exc:
        error = _friendly_fs_error(exc, resolved)

    if not error:
        if exists:
            if not resolved.is_dir():
                error = f"该路径指向的是文件而不是文件夹，请选择一个目录：{resolved}"
            else:
                free_bytes, total_bytes = _disk_free_bytes(resolved)
                if probe_write:
                    writable, error = _probe_dir_writable(resolved)
                else:
                    writable = True
        else:
            ancestor = _nearest_existing_ancestor(resolved)
            if ancestor is None:
                drive_hint = f"（{resolved.drive}\\）" if getattr(resolved, "drive", "") else ""
                error = f"找不到目标磁盘或根目录{drive_hint}，请确认盘符拼写正确或外置硬盘已连接"
            elif not ancestor.is_dir():
                error = f"上级路径是文件而非文件夹，无法创建子目录：{ancestor}"
            else:
                will_create = True
                free_bytes, total_bytes = _disk_free_bytes(ancestor)
                if probe_write:
                    writable, error = _probe_dir_writable(ancestor)
                else:
                    writable = True

    if not error and free_bytes is not None and free_bytes < 500 * 1024 * 1024:
        warnings.append(f"所在磁盘剩余空间仅 {format_bytes_human(free_bytes)}，下载高清视频可能因空间不足失败")

    return {
        "ok": not bool(error),
        "configured_dir": "" if not is_custom else str(resolved),
        "cleaned_dir": cleaned,
        "effective_dir": str(resolved),
        "default_dir": str(default_root),
        "is_custom": is_custom,
        "is_relative": is_relative,
        "is_unc": is_unc,
        "exists": exists,
        "will_create": will_create,
        "writable": writable,
        "free_bytes": free_bytes,
        "total_bytes": total_bytes,
        "free_label": format_bytes_human(free_bytes),
        "notices": notices,
        "warning": "；".join(warnings),
        "error": error,
        "subdirs": build_module_subdirs(resolved),
        "picker_supported": picker_supported(),
    }


def ensure_writable_download_dir(
    raw_dir: str | None,
    *,
    allow_empty: bool = True,
    collapse_default: bool = False,
) -> tuple[str, dict[str, Any]]:
    """清洗、创建并实测写入权限；成功返回 (规范化存储路径, 诊断信息)，失败抛 ValueError。"""
    cleaned, notices = normalize_user_dir_input(raw_dir)
    if not cleaned:
        if not allow_empty:
            raise ValueError("下载目录不能为空")
        info = inspect_download_dir("", probe_write=True)
        return "", info

    info = inspect_download_dir(cleaned, probe_write=False)
    if not info["ok"]:
        raise ValueError(info["error"] or "目录不可用")

    target = Path(info["effective_dir"])
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(_friendly_fs_error(exc, target)) from exc

    writable, write_err = _probe_dir_writable(target)
    if not writable:
        raise ValueError(write_err or f"目录不可写入：{target}")

    stored = "" if (collapse_default and target == default_download_root()) else str(target)
    final_info = inspect_download_dir(stored, probe_write=False)
    final_info["notices"] = notices
    final_info["exists"] = True
    final_info["will_create"] = False
    final_info["writable"] = True
    return stored, final_info


# ─────────────────── 跨平台原生系统文件夹选择器 ───────────────────

def _pick_folder_windows_com(initial_dir: str, title: str) -> str | None:
    """使用 Windows 现代资源管理器 IFileOpenDialog（FOS_PICKFOLDERS），零额外依赖。"""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _guid(text: str) -> GUID:
        u = uuid.UUID(text)
        b = u.bytes_le
        g = GUID()
        ctypes.memmove(ctypes.byref(g), b, 16)
        return g

    CLSID_FileOpenDialog = _guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")
    IID_IFileDialog = _guid("{42F85136-DB7E-439C-85F1-E4075D135FC8}")
    IID_IShellItem = _guid("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")

    COINIT_APARTMENTTHREADED = 0x2
    COINIT_DISABLE_OLE1DDE = 0x4
    CLSCTX_INPROC_SERVER = 0x1
    FOS_NOCHANGEDIR = 0x00000008
    FOS_PICKFOLDERS = 0x00000020
    FOS_FORCEFILESYSTEM = 0x00000040
    FOS_PATHMUSTEXIST = 0x00000800
    SIGDN_FILESYSPATH = 0x80058000
    HRESULT_CANCELLED = 0x800704C7

    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None

    shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell32.SHCreateItemFromParsingName.restype = ctypes.c_long

    def _vtable_fn(obj_ptr: int, index: int, restype: Any, *argtypes: Any):
        vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return fn_type(vtable[index])

    def _release(obj_ptr: int | None) -> None:
        if obj_ptr:
            try:
                _vtable_fn(obj_ptr, 2, wintypes.ULONG)(obj_ptr)
            except Exception:
                pass

    hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
    need_uninit = hr_init in (0, 1)
    if hr_init < 0 and (hr_init & 0xFFFFFFFF) != 0x80010106:
        raise OSError(f"CoInitializeEx failed: 0x{hr_init & 0xFFFFFFFF:08X}")

    dialog_ptr = ctypes.c_void_p(0)
    folder_item_ptr = ctypes.c_void_p(0)
    result_item_ptr = ctypes.c_void_p(0)
    display_name = ctypes.c_void_p(0)
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_FileOpenDialog),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IFileDialog),
            ctypes.byref(dialog_ptr),
        )
        if hr < 0 or not dialog_ptr.value:
            raise OSError(f"CoCreateInstance(FileOpenDialog) failed: 0x{hr & 0xFFFFFFFF:08X}")

        dlg = dialog_ptr.value

        # 读取现有选项并叠加文件夹选择与不修改当前工作目录标志
        opts = wintypes.DWORD(0)
        _vtable_fn(dlg, 10, ctypes.c_long, ctypes.POINTER(wintypes.DWORD))(dlg, ctypes.byref(opts))
        new_opts = opts.value | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR
        _vtable_fn(dlg, 9, ctypes.c_long, wintypes.DWORD)(dlg, new_opts)

        if title:
            _vtable_fn(dlg, 17, ctypes.c_long, wintypes.LPCWSTR)(dlg, title)

        if initial_dir:
            init_path = Path(initial_dir)
            if init_path.is_dir():
                hr_item = shell32.SHCreateItemFromParsingName(
                    str(init_path),
                    None,
                    ctypes.byref(IID_IShellItem),
                    ctypes.byref(folder_item_ptr),
                )
                if hr_item >= 0 and folder_item_ptr.value:
                    _vtable_fn(dlg, 12, ctypes.c_long, ctypes.c_void_p)(dlg, folder_item_ptr.value)

        # 弹窗前拍摄前台窗口快照，辅助将系统选目录对话框拉至浏览器前方
        snap = capture_window_snapshot(("#32770",))
        threading.Thread(
            target=bring_window_to_front,
            args=(snap, ("#32770",)),
            kwargs={"title_hint": title, "timeout": 2.0},
            daemon=True,
        ).start()

        hr_show = _vtable_fn(dlg, 3, ctypes.c_long, wintypes.HWND)(dlg, 0)
        if (hr_show & 0xFFFFFFFF) == HRESULT_CANCELLED:
            return None
        if hr_show < 0:
            raise OSError(f"IFileDialog.Show failed: 0x{hr_show & 0xFFFFFFFF:08X}")

        hr_res = _vtable_fn(dlg, 20, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            dlg, ctypes.byref(result_item_ptr)
        )
        if hr_res < 0 or not result_item_ptr.value:
            return None

        hr_name = _vtable_fn(
            result_item_ptr.value, 5, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)
        )(result_item_ptr.value, SIGDN_FILESYSPATH, ctypes.byref(display_name))
        if hr_name < 0 or not display_name.value:
            return None
        return ctypes.wstring_at(display_name.value)
    finally:
        if display_name.value:
            ole32.CoTaskMemFree(display_name.value)
        _release(result_item_ptr.value)
        _release(folder_item_ptr.value)
        _release(dialog_ptr.value)
        if need_uninit:
            ole32.CoUninitialize()


def _pick_folder_windows(initial_dir: str, title: str) -> str | None:
    """在独立 STA 线程中调用 Windows 现代文件夹选择器，异常时回退 tkinter。"""
    result_box: dict[str, Any] = {"path": None, "error": None}

    def _worker() -> None:
        try:
            result_box["path"] = _pick_folder_windows_com(initial_dir, title)
        except Exception as exc:
            result_box["error"] = exc

    t = threading.Thread(target=_worker, name="ch-win-folder-picker", daemon=True)
    t.start()
    t.join()
    if result_box["error"] is None:
        return result_box["path"]
    # 极端环境回退 tkinter
    try:
        return _pick_folder_tkinter(initial_dir, title)
    except Exception:
        raise result_box["error"]


def _pick_folder_macos(initial_dir: str, title: str) -> str | None:
    script = (
        "on run argv\n"
        "  set promptText to item 1 of argv\n"
        "  set defaultDir to item 2 of argv\n"
        "  if defaultDir is not \"\" then\n"
        "    try\n"
        "      set chosen to choose folder with prompt promptText default location (POSIX file defaultDir)\n"
        "    on error errMsg number errNum\n"
        "      if errNum is -128 then error errMsg number errNum\n"
        "      set chosen to choose folder with prompt promptText\n"
        "    end try\n"
        "  else\n"
        "    set chosen to choose folder with prompt promptText\n"
        "  end if\n"
        "  return POSIX path of chosen\n"
        "end run"
    )
    res = subprocess.run(
        ["osascript", "-e", script, title or "选择下载目录", initial_dir or ""],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if res.returncode != 0:
        stderr = (res.stderr or "").strip()
        if "-128" in stderr or "User canceled" in stderr:
            return None
        raise OSError(stderr or f"osascript exited with code {res.returncode}")
    picked = (res.stdout or "").strip()
    return picked.rstrip("/") or "/" if picked else None


def _pick_folder_tkinter(initial_dir: str, title: str) -> str | None:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        kwargs: dict[str, Any] = {"title": title or "选择下载目录", "mustexist": False}
        if initial_dir and Path(initial_dir).is_dir():
            kwargs["initialdir"] = initial_dir
        chosen = filedialog.askdirectory(**kwargs)
        return str(chosen).strip() or None
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def _pick_folder_linux(initial_dir: str, title: str) -> str | None:
    zenity = shutil.which("zenity")
    if zenity:
        cmd = [zenity, "--file-selection", "--directory", f"--title={title or '选择下载目录'}"]
        if initial_dir and Path(initial_dir).is_dir():
            cmd.append(f"--filename={initial_dir.rstrip('/')}/")
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if res.returncode == 0:
            return (res.stdout or "").strip() or None
        if res.returncode in (1, 5):
            return None
    kdialog = shutil.which("kdialog")
    if kdialog:
        cmd = [kdialog, "--getexistingdirectory", initial_dir or str(Path.home()), "--title", title or "选择下载目录"]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if res.returncode == 0:
            return (res.stdout or "").strip() or None
        if res.returncode == 1:
            return None
    return _pick_folder_tkinter(initial_dir, title)


def _resolve_picker_initial_dir(initial_dir: str) -> str:
    raw = str(initial_dir or "").strip()
    candidates: list[Path] = []
    if raw:
        try:
            cleaned, _ = normalize_user_dir_input(raw)
            if cleaned:
                candidates.append(Path(cleaned).expanduser())
        except ValueError:
            pass
    candidates.append(get_effective_download_root())
    candidates.append(Path.home())
    for cand in candidates:
        try:
            resolved = cand.resolve()
            ancestor = resolved if resolved.is_dir() else _nearest_existing_ancestor(resolved)
            if ancestor and ancestor.is_dir():
                return str(ancestor)
        except OSError:
            continue
    return ""


def pick_folder_dialog(initial_dir: str = "", title: str = "选择下载目录") -> dict[str, Any]:
    """同步弹出操作系统原生文件夹选择框（线程安全互斥）。"""
    if not picker_supported():
        return {
            "ok": False,
            "supported": False,
            "canceled": False,
            "busy": False,
            "path": "",
            "error": "当前运行环境不支持图形文件夹弹窗，请直接粘贴或输入完整路径",
        }
    if not _folder_picker_lock.acquire(blocking=False):
        return {
            "ok": False,
            "supported": True,
            "canceled": False,
            "busy": True,
            "path": "",
            "error": "文件夹选择窗口已打开，请先在系统弹窗中选择或取消",
        }
    try:
        start_dir = _resolve_picker_initial_dir(initial_dir)
        if sys.platform == "win32":
            chosen = _pick_folder_windows(start_dir, title)
        elif sys.platform == "darwin":
            chosen = _pick_folder_macos(start_dir, title)
        else:
            chosen = _pick_folder_linux(start_dir, title)
        if not chosen:
            return {
                "ok": True,
                "supported": True,
                "canceled": True,
                "busy": False,
                "path": "",
            }
        info = inspect_download_dir(chosen, probe_write=True)
        return {
            "ok": True,
            "supported": True,
            "canceled": False,
            "busy": False,
            "path": info["effective_dir"],
            "info": info,
        }
    except Exception as exc:
        return {
            "ok": False,
            "supported": True,
            "canceled": False,
            "busy": False,
            "path": "",
            "error": f"打开系统文件夹选择窗口失败：{exc}",
        }
    finally:
        _folder_picker_lock.release()
