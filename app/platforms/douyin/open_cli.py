"""抖音官方开放 CLI (`douyin-open-cli`) 异步适配客户端与多账号隔离管理。

设计约束：
1. 绝不硬编码或暴露任何 token / 私钥；每个 CreatorHub 抖音账号使用独立的
   `DOUYIN_OPEN_CLI_AUTH_DIR` 与 `DOUYIN_OPEN_CLI_CONFIG_DIR`，删号时同步清理磁盘凭据目录。
2. 所有子进程均使用参数列表调用（`asyncio.to_thread` + `subprocess.Popen`，无 shell，关闭 stdin），
   Windows 静默无弹窗且兼容 Proactor/Selector 事件循环；仅解析 stdout JSON，忽略 stderr 中的版本检测或升级提示。
3. 对齐官方 `douyin-open-cli` 当前开放能力，仅接入只读增强场景：本账号作品列表同步（`video list`）
   与视频高质量文案直取（`video text`）。
"""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any
import zipfile

import httpx

log = logging.getLogger("creatorhub.douyin.open_cli")

OFFICIAL_RELEASE_BASE = "https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli"
OFFICIAL_VERSION_URL = "https://open.douyin.com/api/douyin/v1/cli/version/"
OFFICIAL_GUIDE_URL = f"{OFFICIAL_RELEASE_BASE}/douyin-open-cli-installation-guide.md"
OFFICIAL_NOTICE_URL = (
    "https://lf3-cdn-tos.draftstatic.com/obj/ies-hotsoon-draft/microapp/"
    "86028a46-aa98-44d8-96eb-7b6add11cbe9.html"
)
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
_VERSION_LINE_RE = re.compile(r"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)")

SCOPE_VIDEO_LIST = "user.video.list.info"
SCOPE_VIDEO_ENGAGEMENT = "user.video.engagement.records"
_CAPABILITY_KEYS = ("video_list", "video_text")

_ACCOUNT_AUTH_LOCKS: dict[str, asyncio.Lock] = {}


def _auth_lock(key: str) -> asyncio.Lock:
    lock = _ACCOUNT_AUTH_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _ACCOUNT_AUTH_LOCKS[key] = lock
    return lock


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _default_install_binary_path() -> Path:
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "douyin-open-cli" / "bin" / "douyin-open-cli.exe"
    return Path.home() / ".local" / "bin" / "douyin-open-cli"


def validate_cli_binary_path(raw_path: str) -> str:
    text = str(raw_path or "").strip()
    if not text:
        return ""
    if any(ch in text for ch in ("\x00", "\r", "\n")):
        raise ValueError("CLI 可执行文件路径不能包含换行或空字符")
    candidate = Path(text).expanduser()
    if candidate.exists() and candidate.is_dir():
        exe_name = "douyin-open-cli.exe" if sys.platform == "win32" else "douyin-open-cli"
        nested = candidate / exe_name
        if nested.is_file():
            return str(nested.resolve())
        raise ValueError("请填写具体可执行文件路径，而不是目录路径")
    if candidate.is_file():
        return str(candidate.resolve())
    raise ValueError(f"未找到指定的 douyin-open-cli 可执行文件：{text}")


def find_douyin_open_cli(custom_path: str = "") -> str:
    """按优先级查找本机 douyin-open-cli 可执行文件。"""
    candidates: list[str] = []
    for raw in (
        custom_path,
        os.environ.get("CREATORHUB_DOUYIN_OPEN_CLI_PATH", ""),
    ):
        text = str(raw or "").strip()
        if text:
            candidates.append(text)

    default_path = _default_install_binary_path()
    candidates.append(str(default_path))

    for which_name in ("douyin-open-cli", "douyin-open-cli.exe"):
        found = shutil.which(which_name)
        if found:
            candidates.append(found)

    seen: set[str] = set()
    for item in candidates:
        p = Path(item).expanduser()
        if p.is_dir():
            p = p / ("douyin-open-cli.exe" if sys.platform == "win32" else "douyin-open-cli")
        try:
            resolved = str(p.resolve())
        except OSError:
            continue
        key = os.path.normcase(resolved)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            return resolved
    return ""


def cli_root_dir(data_dir: str | Path) -> Path:
    return Path(data_dir).expanduser().resolve() / "douyin_open_cli"


def account_cli_auth_dir(data_dir: str | Path, account_id: int) -> Path:
    """每个抖音账号独占一个 CLI 凭据与配置目录，互不覆盖。"""
    aid = int(account_id)
    if aid <= 0:
        raise ValueError("account_id 必须为正整数")
    return cli_root_dir(data_dir) / f"acc_{aid}"


def account_cli_meta_path(data_dir: str | Path, account_id: int) -> Path:
    """非敏感的授权状态摘要缓存文件（独立于 CLI 凭据目录，避免干扰 CLI 内部存储）。"""
    aid = int(account_id)
    return cli_root_dir(data_dir) / "meta" / f"acc_{aid}.json"


def _ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def _filter_capabilities(raw: Any) -> dict[str, bool]:
    if not isinstance(raw, dict):
        return {k: False for k in _CAPABILITY_KEYS}
    return {k: bool(raw.get(k)) for k in _CAPABILITY_KEYS}


def read_account_cli_meta(data_dir: str | Path, account_id: int) -> dict[str, Any]:
    """零子进程读取账号 CLI 授权缓存摘要（供账号列表与矩阵快速渲染）。"""
    try:
        meta_file = account_cli_meta_path(data_dir, account_id)
        if not meta_file.is_file():
            return {}
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        if "capabilities" in data:
            data["capabilities"] = _filter_capabilities(data.get("capabilities"))
        return data
    except Exception:
        return {}


def write_account_cli_meta(data_dir: str | Path, account_id: int, status_dict: dict[str, Any]) -> None:
    """写入脱敏后的账号 CLI 授权状态摘要（绝不写入任何 token / 私钥）。"""
    try:
        meta_file = account_cli_meta_path(data_dir, account_id)
        _ensure_private_dir(meta_file.parent)
        payload = {
            "logged_in": bool(status_dict.get("logged_in")),
            "credential_status": str(status_dict.get("credential_status") or ""),
            "open_id": str(status_dict.get("open_id") or ""),
            "expires_at": str(status_dict.get("expires_at") or ""),
            "token_expired": bool(status_dict.get("token_expired")),
            "reauthorization_required": bool(status_dict.get("reauthorization_required")),
            "reauthorization_reason": str(status_dict.get("reauthorization_reason") or ""),
            "missing_scopes": list(status_dict.get("missing_scopes") or []),
            "capabilities": _filter_capabilities(status_dict.get("capabilities")),
            "checked_at": _utc_now_iso(),
        }
        meta_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        log.debug("写入账号 #%s CLI 状态摘要失败: %r", account_id, exc)


def cleanup_account_cli_auth(data_dir: str | Path, account_id: int) -> tuple[bool, str]:
    """删号或彻底清理时删除账号独占 CLI 凭据目录与状态缓存。"""
    removed = False
    errors: list[str] = []
    try:
        root = cli_root_dir(data_dir)
        auth_dir = account_cli_auth_dir(data_dir, account_id).resolve()
        auth_dir.relative_to(root)
        if auth_dir.exists():
            shutil.rmtree(auth_dir)
            removed = True
    except Exception as exc:
        errors.append(str(exc)[:180])
    try:
        meta_file = account_cli_meta_path(data_dir, account_id)
        if meta_file.is_file():
            meta_file.unlink()
            removed = True
    except Exception as exc:
        errors.append(str(exc)[:180])
    return removed, "; ".join(errors)


def _parse_iso_dt_utc(raw: str) -> datetime | None:
    """兼容 Go RFC3339Nano（7 位小数秒、Z 或 +08:00 偏移）的跨 Python 版本解析。"""
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Python 3.10 fromisoformat 最多接受 6 位小数秒，截断纳秒/7位小数
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_cli_meta_stale(meta: dict[str, Any], *, min_recheck_seconds: int = 300) -> bool:
    """判断已授权账号的本地状态缓存是否已过期或临近过期（5 分钟内），需要静默触发一次 auth status 刷新。"""
    if not isinstance(meta, dict) or not meta.get("logged_in"):
        return False
    now = datetime.now(timezone.utc)
    checked_dt = _parse_iso_dt_utc(str(meta.get("checked_at") or ""))
    if checked_dt is not None and (now - checked_dt).total_seconds() < max(30, int(min_recheck_seconds)):
        return False
    if meta.get("token_expired"):
        return True
    exp_dt = _parse_iso_dt_utc(str(meta.get("expires_at") or ""))
    if exp_dt is None:
        return False
    return (exp_dt - now).total_seconds() <= 300


def is_account_cli_authorized(data_dir: str | Path, account_id: int | None) -> bool:
    """快速判断单个抖音账号本地缓存是否已授权官方 CLI（不启动子进程）。"""
    if not account_id or int(account_id) <= 0:
        return False
    meta = read_account_cli_meta(data_dir, int(account_id))
    return bool(meta.get("logged_in"))


def list_authorized_account_ids(data_dir: str | Path) -> list[int]:
    """快速列出缓存显示已授权的抖音账号 ID（用于文案提取、匿名公开搜索/评论等场景）。"""
    meta_dir = cli_root_dir(data_dir) / "meta"
    if not meta_dir.is_dir():
        return []
    authorized: list[int] = []
    for path in sorted(meta_dir.glob("acc_*.json")):
        stem = path.stem
        if not stem.startswith("acc_"):
            continue
        raw_id = stem[4:]
        if not raw_id.isdigit():
            continue
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(info, dict) and info.get("logged_in"):
            authorized.append(int(raw_id))
    return authorized


def pick_authorized_cli_client(
    cfg: Any,
    data_dir: str | Path,
    *,
    preferred_account_id: int | None = None,
    allow_any_authorized: bool = False,
) -> "DouyinOpenCliClient | None":
    """按配置与账号授权缓存挑选可用的官方 CLI 客户端（不会隐式跨号复用，除非显式允许匿名回退）。"""
    eng = getattr(cfg, "engine", None)
    if not eng or not bool(getattr(eng, "douyin_open_cli_enabled", False)):
        return None
    cli_path = str(getattr(eng, "douyin_open_cli_path", "") or "")
    resolved = find_douyin_open_cli(cli_path)
    if not resolved:
        return None
    target_id: int | None = None
    if preferred_account_id and is_account_cli_authorized(data_dir, int(preferred_account_id)):
        target_id = int(preferred_account_id)
    elif allow_any_authorized:
        auth_ids = list_authorized_account_ids(data_dir)
        if auth_ids:
            target_id = auth_ids[0]
    if not target_id:
        return None
    timeout = float(getattr(eng, "douyin_open_cli_timeout_seconds", 120) or 120)
    return DouyinOpenCliClient(
        binary_path=resolved,
        data_dir=data_dir,
        account_id=target_id,
        timeout_seconds=timeout,
    )


@dataclass
class CliExecResult:
    ok: bool
    returncode: int
    data: Any = None
    error_code: str = ""
    error_message: str = ""
    error_details: dict[str, Any] = field(default_factory=dict)
    retryable: bool = False
    raw_stdout: str = ""
    raw_stderr: str = ""


def _parse_json_stdout(stdout_text: str) -> dict[str, Any] | None:
    text = (stdout_text or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"ok": True, "data": parsed}
    except ValueError:
        pass
    # 兜底：若 stdout 末尾包含完整 JSON 对象，尝试按最后一个 JSON 起始位置解析
    for idx in range(len(text) - 1, -1, -1):
        if text[idx] == "{":
            try:
                parsed = json.loads(text[idx:])
                if isinstance(parsed, dict) and ("ok" in parsed or "data" in parsed or "error" in parsed):
                    return parsed
            except ValueError:
                continue
    return None


def _extract_nested_business_error(payload: Any) -> tuple[int | None, str]:
    """按官方 Skill 约定检查 OpenAPI 响应内的真实业务错误码，不单凭 ok=true 误判成功。"""
    if not isinstance(payload, dict):
        return None, ""
    containers = [payload]
    for wrap_key in ("data", "result", "extra"):
        sub = payload.get(wrap_key)
        if isinstance(sub, dict):
            containers.append(sub)
            if isinstance(sub.get("data"), dict):
                containers.append(sub["data"])
    for node in containers:
        base_resp = node.get("BaseResp") or node.get("base_resp")
        if isinstance(base_resp, dict):
            sc = base_resp.get("StatusCode")
            if sc is None:
                sc = base_resp.get("status_code")
            if sc not in (None, 0, "0"):
                msg = str(
                    base_resp.get("StatusMessage")
                    or base_resp.get("status_message")
                    or f"StatusCode={sc}"
                )
                return int(sc) if str(sc).lstrip("-").isdigit() else -1, msg
        for code_key in ("error_code", "err_no", "status_code", "StatusCode"):
            val = node.get(code_key)
            if val is None or isinstance(val, bool):
                continue
            if val not in (0, "0"):
                msg = str(
                    node.get("description")
                    or node.get("err_msg")
                    or node.get("status_msg")
                    or node.get("message")
                    or node.get("StatusMessage")
                    or f"{code_key}={val}"
                )
                return int(val) if str(val).lstrip("-").isdigit() else -1, msg
    return None, ""


def _first_present(mapping: Any, *keys: str) -> Any:
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        val = mapping.get(key)
        if val is not None and val != "":
            return val
    return None


def _walk_find(obj: Any, keys: tuple[str, ...], *, max_depth: int = 5) -> Any:
    if max_depth < 0:
        return None
    if isinstance(obj, dict):
        for key in keys:
            val = obj.get(key)
            if val is not None and val != "":
                return val
        for val in obj.values():
            if isinstance(val, (dict, list)):
                hit = _walk_find(val, keys, max_depth=max_depth - 1)
                if hit is not None and hit != "":
                    return hit
    elif isinstance(obj, list):
        for item in obj[:20]:
            hit = _walk_find(item, keys, max_depth=max_depth - 1)
            if hit is not None and hit != "":
                return hit
    return None


def _summarize_capabilities(status_data: dict[str, Any]) -> dict[str, bool]:
    logged_in = bool(status_data.get("logged_in"))
    if not logged_in:
        return {
            "video_list": False,
            "video_text": False,
        }
    missing = {str(s) for s in (status_data.get("missing_scopes") or [])}
    required = {str(s).strip() for s in (status_data.get("required_scopes") or []) if str(s).strip()}

    def _has_scope(scope: str) -> bool:
        if scope in missing:
            return False
        if required and scope not in required:
            return False
        return True

    return {
        "video_list": _has_scope(SCOPE_VIDEO_LIST),
        "video_text": _has_scope(SCOPE_VIDEO_ENGAGEMENT),
    }


def _to_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or isinstance(val, bool):
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _normalize_timestamp_sec(val: Any) -> int:
    ts = _to_int(val, 0)
    if ts > 10_000_000_000_000:  # 微秒
        return ts // 1_000_000
    if ts > 10_000_000_000:      # 毫秒
        return ts // 1_000
    return ts


def _strip_internal_byted_urls(raw_text: str) -> str:
    """移除官方文案文本中夹带的字节内网关键帧截图 URL。"""
    cleaned_lines = [
        line.strip()
        for line in str(raw_text or "").splitlines()
        if line.strip() and not re.match(r"^https?://[^\s]*\.byted\.org/", line.strip(), re.I)
    ]
    return "\n".join(cleaned_lines).strip()


def _extract_url_from_media_obj(obj: Any) -> str:
    if isinstance(obj, str):
        return obj.strip()
    if isinstance(obj, dict):
        urls = obj.get("UrlList") or obj.get("url_list") or []
        if isinstance(urls, list):
            http_urls = [u.strip() for u in urls if isinstance(u, str) and u.strip().startswith("http")]
            # 优先选择浏览器可直接展示的非 .heic 格式（如 jpeg/webp/png）
            for u in http_urls:
                if ".heic" not in u.lower():
                    return u
            if http_urls:
                return http_urls[0]
        for k in ("Url", "url"):
            val = obj.get(k)
            if isinstance(val, str) and val.strip().startswith("http"):
                return val.strip()
    return ""


def normalize_cli_own_work(raw: dict[str, Any]) -> dict[str, Any] | None:
    """将 douyin-open-cli `video list` 条目归一化为 CreatorHub `AccountWork` 扁平字典。

    兼容 v1.0.0 嵌套结构 (`ItemInfo.BaseInfo` / `VideoInfo` / `StatisticsInfo`) 与扁平结构。
    """
    if not isinstance(raw, dict):
        return None
    item_info = raw.get("ItemInfo") if isinstance(raw.get("ItemInfo"), dict) else (
        raw.get("item_info") if isinstance(raw.get("item_info"), dict) else raw
    )
    base_info = item_info.get("BaseInfo") if isinstance(item_info.get("BaseInfo"), dict) else (
        item_info.get("base_info") if isinstance(item_info.get("base_info"), dict) else item_info
    )
    video_info = item_info.get("VideoInfo") if isinstance(item_info.get("VideoInfo"), dict) else (
        item_info.get("video") if isinstance(item_info.get("video"), dict) else (
            raw.get("video") if isinstance(raw.get("video"), dict) else {}
        )
    )
    stats = (
        item_info.get("StatisticsInfo")
        or item_info.get("statistics_info")
        or item_info.get("Statistics")
        or item_info.get("statistics")
        or raw.get("Statistics")
        or raw.get("statistics")
        or {}
    )
    if not isinstance(stats, dict):
        stats = {}

    item_id = str(
        _first_present(base_info, "Id", "id", "ItemId", "item_id", "AwemeId", "aweme_id", "VideoId", "video_id")
        or _first_present(raw, "ItemId", "item_id", "VideoId", "video_id", "AwemeId", "aweme_id", "Id", "id")
        or ""
    ).strip()
    if not item_id:
        return None

    cover = (
        _extract_url_from_media_obj(_first_present(video_info, "OriginCover", "origin_cover", "CoverOriginalScale", "cover_original_scale", "Cover", "cover"))
        or _extract_url_from_media_obj(_first_present(item_info, "OriginCover", "origin_cover", "Cover", "cover"))
        or str(_first_present(raw, "OriginCover", "origin_cover", "Cover", "cover", "CoverUrl", "cover_url") or "")
    )
    desc = str(
        _first_present(base_info, "Desc", "desc", "ItemTitle", "item_title", "Title", "title", "Caption", "caption")
        or _first_present(raw, "Title", "title", "Desc", "desc", "Text", "text")
        or ""
    ).strip()
    is_images = bool(
        item_info.get("Images")
        or item_info.get("images")
        or item_info.get("ImageInfos")
        or raw.get("Images")
        or raw.get("images")
        or str(_first_present(base_info, "MediaType", "media_type") or "").lower() == "image"
    )
    create_ts = _normalize_timestamp_sec(
        _first_present(base_info, "CreateTime", "create_time", "PublishTime", "publish_time")
        or _first_present(raw, "CreateTime", "create_time", "PublishTime", "publish_time")
    )
    return {
        "item_id": item_id,
        "desc": desc,
        "media_type": "images" if is_images else "video",
        "cover_url": cover,
        "create_time": create_ts,
        "like_count": _to_int(
            _first_present(stats, "DiggCountI64", "DiggCount", "digg_count", "LikeCount", "like_count")
            or _first_present(raw, "DiggCount", "like_count"),
            0,
        ),
        "comment_count": _to_int(
            _first_present(stats, "CommentCountI64", "CommentCount", "comment_count")
            or _first_present(raw, "CommentCount", "comment_count"),
            0,
        ),
        "collect_count": _to_int(
            _first_present(stats, "CollectCountI64", "CollectCount", "collect_count", "FavoriteCount")
            or _first_present(raw, "CollectCount", "collect_count"),
            0,
        ),
        "share_count": _to_int(
            _first_present(stats, "ShareCountI64", "ShareCount", "share_count")
            or _first_present(raw, "ShareCount", "share_count"),
            0,
        ),
        "play_count": _to_int(
            _first_present(stats, "PlayCountI64", "PlayCount", "play_count", "ViewCount")
            or _first_present(raw, "PlayCount", "play_count"),
            0,
        ),
        "status": str(_first_present(item_info, "VideoStatus", "video_status", "Status", "status") or ""),
    }


class DouyinOpenCliClient:
    """面向单个抖音账号（或全局检查）的 `douyin-open-cli` 异步封装。"""

    def __init__(
        self,
        *,
        binary_path: str = "",
        data_dir: str | Path = "./data",
        account_id: int | None = None,
        timeout_seconds: float = 120.0,
    ):
        self.binary_path = find_douyin_open_cli(binary_path)
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.account_id = int(account_id) if account_id else None
        self.timeout_seconds = max(10.0, float(timeout_seconds or 120.0))

    @property
    def installed(self) -> bool:
        return bool(self.binary_path and Path(self.binary_path).is_file())

    def auth_dir(self, *, create: bool = False) -> Path | None:
        if not self.account_id:
            return None
        path = account_cli_auth_dir(self.data_dir, self.account_id)
        if create:
            _ensure_private_dir(path)
        return path

    def _build_env(self, *, create_auth_dir: bool = False) -> dict[str, str]:
        env = os.environ.copy()
        env["METRICS_LOG_LEVEL"] = "none"
        env["NO_COLOR"] = "1"
        adir = self.auth_dir(create=create_auth_dir)
        if adir is not None:
            abs_dir = str(adir.resolve())
            env["DOUYIN_OPEN_CLI_AUTH_DIR"] = abs_dir
            env["DOUYIN_OPEN_CLI_CONFIG_DIR"] = abs_dir
        return env

    async def _run(
        self,
        args: list[str],
        *,
        timeout: float | None = None,
        create_auth_dir: bool = False,
    ) -> CliExecResult:
        if not self.installed:
            return CliExecResult(
                ok=False,
                returncode=-1,
                error_code="CLI_NOT_INSTALLED",
                error_message="未检测到 douyin-open-cli 可执行文件，请在「设置 → 抖音官方 CLI」安装或指定路径",
            )
        eff_timeout = max(5.0, float(timeout or self.timeout_seconds))
        env = self._build_env(create_auth_dir=create_auth_dir)
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        proc_holder: dict[str, subprocess.Popen[bytes] | None] = {"proc": None}

        def _exec_sync() -> tuple[int, bytes, bytes]:
            p = subprocess.Popen([self.binary_path, *args], **popen_kwargs)
            proc_holder["proc"] = p
            try:
                out_b, err_b = p.communicate(timeout=eff_timeout)
                return int(p.returncode or 0), out_b or b"", err_b or b""
            except subprocess.TimeoutExpired:
                try:
                    p.kill()
                    p.communicate(timeout=3)
                except Exception:
                    pass
                raise

        try:
            returncode, stdout_b, stderr_b = await asyncio.to_thread(_exec_sync)
        except subprocess.TimeoutExpired:
            return CliExecResult(
                ok=False,
                returncode=-1,
                error_code="REQUEST_TIMEOUT",
                error_message=f"douyin-open-cli 执行超时（>{int(eff_timeout)}s）",
            )
        except asyncio.CancelledError:
            p = proc_holder.get("proc")
            if p is not None and p.poll() is None:
                try:
                    p.kill()
                except Exception:
                    pass
            raise
        except OSError as exc:
            return CliExecResult(
                ok=False,
                returncode=-1,
                error_code="CLI_EXEC_ERROR",
                error_message=f"启动 douyin-open-cli 失败: {exc}",
            )

        stdout_text = stdout_b.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_b.decode("utf-8", errors="replace").strip()
        parsed = _parse_json_stdout(stdout_text)
        if parsed is None:
            return CliExecResult(
                ok=(returncode == 0),
                returncode=returncode,
                data=stdout_text,
                error_code="" if returncode == 0 else "INVALID_JSON_OUTPUT",
                error_message="" if returncode == 0 else (stderr_text[:300] or stdout_text[:300] or f"退出码 {returncode}"),
                raw_stdout=stdout_text,
                raw_stderr=stderr_text,
            )

        ok = bool(parsed.get("ok"))
        err_obj = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
        err_code = str(err_obj.get("code") or "")
        err_msg = str(err_obj.get("message") or "")
        err_details = err_obj.get("details") if isinstance(err_obj.get("details"), dict) else {}
        retryable = bool(err_obj.get("retryable"))
        return CliExecResult(
            ok=ok,
            returncode=returncode,
            data=parsed.get("data"),
            error_code=err_code,
            error_message=err_msg,
            error_details=err_details,
            retryable=retryable,
            raw_stdout=stdout_text,
            raw_stderr=stderr_text,
        )

    async def get_version(self) -> tuple[bool, str, str]:
        if not self.installed:
            return False, "", "未安装"
        res = await self._run(["--version"], timeout=10.0)
        text = (res.raw_stdout or res.raw_stderr or "").strip()
        m = _VERSION_LINE_RE.search(text)
        if res.returncode == 0 and m:
            return True, m.group(1), ""
        if res.returncode == 0 and text:
            return True, text.splitlines()[0][:64], ""
        return False, "", res.error_message or text[:200] or "无法读取版本"

    async def auth_status(self) -> dict[str, Any]:
        if not self.installed:
            return {
                "installed": False,
                "logged_in": False,
                "credential_status": "cli_not_installed",
                "open_id": "",
                "expires_at": "",
                "token_expired": False,
                "reauthorization_required": True,
                "reauthorization_reason": "cli_not_installed",
                "missing_scopes": [],
                "capabilities": _summarize_capabilities({"logged_in": False}),
                "error": "未检测到 douyin-open-cli",
            }
        # 若账号尚未创建过凭据目录，直接返回 missing 避免提前建空目录
        adir = self.auth_dir(create=False)
        if adir is not None and not adir.exists():
            result = {
                "installed": True,
                "logged_in": False,
                "credential_status": "missing",
                "open_id": "",
                "expires_at": "",
                "token_expired": False,
                "reauthorization_required": True,
                "reauthorization_reason": "credentials_missing",
                "missing_scopes": [],
                "capabilities": _summarize_capabilities({"logged_in": False}),
                "error": "",
            }
            if self.account_id:
                write_account_cli_meta(self.data_dir, self.account_id, result)
            return result

        res = await self._run(["auth", "status"], timeout=15.0, create_auth_dir=False)
        if not res.ok or not isinstance(res.data, dict):
            return {
                "installed": True,
                "logged_in": False,
                "credential_status": "error",
                "open_id": "",
                "expires_at": "",
                "token_expired": False,
                "reauthorization_required": True,
                "reauthorization_reason": res.error_code or "status_error",
                "missing_scopes": [],
                "capabilities": _summarize_capabilities({"logged_in": False}),
                "error": res.error_message or "查询授权状态失败",
            }
        data = res.data
        out = {
            "installed": True,
            "logged_in": bool(data.get("logged_in")),
            "credential_status": str(data.get("credential_status") or ""),
            "open_id": str(data.get("open_id") or ""),
            "expires_at": str(data.get("expires_at") or ""),
            "token_expired": bool(data.get("token_expired")),
            "reauthorization_required": bool(data.get("reauthorization_required")),
            "reauthorization_reason": str(data.get("reauthorization_reason") or ""),
            "missing_scopes": list(data.get("missing_scopes") or []),
            "required_scopes": list(data.get("required_scopes") or []),
            "capabilities": _summarize_capabilities(data),
            "error": "",
        }
        if self.account_id:
            write_account_cli_meta(self.data_dir, self.account_id, out)
        return out

    async def auth_login_begin(self, *, force: bool = False) -> dict[str, Any]:
        if not self.installed:
            return {"ok": False, "status": "error", "error": "未检测到 douyin-open-cli 可执行文件"}
        lock_key = f"acc:{self.account_id or 'global'}"
        async with _auth_lock(lock_key):
            args = ["auth", "login", "--begin"]
            if force:
                args.append("--force")
            res = await self._run(args, timeout=30.0, create_auth_dir=True)
            if not res.ok:
                return {
                    "ok": False,
                    "status": "error",
                    "error_code": res.error_code,
                    "error": res.error_message or "发起扫码授权失败",
                }
            data = res.data if isinstance(res.data, dict) else {}
            status = str(data.get("status") or "").strip().lower()
            qr_path = str(data.get("qr_image_path") or "").strip()
            qr_data_url = ""
            if qr_path:
                try:
                    p = Path(qr_path)
                    if p.is_file() and p.stat().st_size <= 5 * 1024 * 1024:
                        raw_png = p.read_bytes()
                        qr_data_url = "data:image/png;base64," + base64.b64encode(raw_png).decode("ascii")
                except OSError as exc:
                    log.warning("读取 CLI 登录二维码文件失败: %r", exc)

            already_logged = bool(
                data.get("logged_in")
                or status in {"logged_in", "authorized", "authenticated", "completed", "success"}
                or (not qr_path and not data.get("verification_url") and status != "pending")
            )
            if already_logged:
                st = await self.auth_status()
                return {
                    "ok": True,
                    "status": "logged_in",
                    "auth_status": st,
                    "notice_url": OFFICIAL_NOTICE_URL,
                }
            return {
                "ok": True,
                "status": "pending",
                "qr_data_url": qr_data_url,
                "verification_url": str(data.get("verification_url") or ""),
                "expires_at": str(data.get("expires_at") or ""),
                "retry_after_seconds": max(2, min(15, _to_int(data.get("retry_after_seconds"), 3))),
                "notice_url": OFFICIAL_NOTICE_URL,
            }

    async def auth_login_complete(self) -> dict[str, Any]:
        if not self.installed:
            return {"ok": False, "status": "error", "error": "未检测到 douyin-open-cli 可执行文件"}
        lock_key = f"acc:{self.account_id or 'global'}"
        async with _auth_lock(lock_key):
            res = await self._run(["auth", "login", "--complete"], timeout=25.0, create_auth_dir=True)
            if not res.ok:
                code = (res.error_code or "").upper()
                if "EXPIRE" in code or "EXPIRED" in (res.error_message or "").upper():
                    return {
                        "ok": False,
                        "status": "expired",
                        "error_code": res.error_code,
                        "error": res.error_message or "二维码已过期，请重新获取",
                    }
                return {
                    "ok": False,
                    "status": "error",
                    "error_code": res.error_code,
                    "error": res.error_message or "检查授权结果失败",
                }
            data = res.data if isinstance(res.data, dict) else {}
            status = str(data.get("status") or "").strip().lower()
            if status == "pending":
                return {
                    "ok": True,
                    "status": "pending",
                    "retry_after_seconds": max(2, min(15, _to_int(data.get("retry_after_seconds"), 3))),
                    "expires_at": str(data.get("expires_at") or ""),
                }
            st = await self.auth_status()
            if st.get("logged_in"):
                return {
                    "ok": True,
                    "status": "logged_in",
                    "auth_status": st,
                }
            if status in {"expired", "canceled", "rejected"}:
                return {
                    "ok": False,
                    "status": status,
                    "error": str(data.get("message") or "二维码已失效或被取消，请重新扫码"),
                }
            return {
                "ok": True,
                "status": "pending",
                "retry_after_seconds": max(2, min(15, _to_int(data.get("retry_after_seconds"), 3))),
            }

    async def auth_logout(self) -> dict[str, Any]:
        if self.installed:
            lock_key = f"acc:{self.account_id or 'global'}"
            async with _auth_lock(lock_key):
                await self._run(["auth", "logout"], timeout=15.0, create_auth_dir=False)
        if self.account_id:
            cleanup_account_cli_auth(self.data_dir, self.account_id)
        return {"ok": True, "logged_in": False}

    # ── 视频高质量文案直取（加速文案提取流水线） ──

    async def fetch_video_text(self, aweme_id: str) -> tuple[str, str]:
        """调用 `video text` 提取官方高质视频文案，返回 (text, error)。"""
        if not self.installed:
            return "", "cli_not_installed"
        aid_str = str(aweme_id or "").strip()
        if not aid_str.isdigit():
            return "", "invalid_aweme_id"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return "", "cli_not_authorized"
        if not (st.get("capabilities") or {}).get("video_text"):
            return "", "cli_scope_missing"

        res = await self._run(["video", "text", "--video-id", aid_str], timeout=30.0)
        if not res.ok:
            return "", f"{res.error_code or 'cli_video_text_failed'}: {res.error_message}"
        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return "", f"api_rejected:{b_msg}"
        raw_text = _walk_find(
            res.data,
            ("high_quality_text", "HighQualityText", "text", "Text", "content", "Content"),
        )
        # 清理官方高质文本中夹带的字节内网抽帧 URL（如 http://image-dy-*.byted.org/...）
        text = _strip_internal_byted_urls(str(raw_text or ""))
        if not text:
            return "", "empty_text"
        return text, ""

    # ── 本账号作品列表 ──

    async def fetch_own_videos(self, *, max_pages: int = 5, count: int = 30) -> tuple[list[dict[str, Any]], str]:
        if not self.installed:
            return [], "cli_not_installed"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return [], "cli_not_authorized"
        if not (st.get("capabilities") or {}).get("video_list"):
            return [], "cli_scope_missing"

        page_count = max(1, min(30, int(count or 30)))
        max_time = 0
        seen: set[str] = set()
        works: list[dict[str, Any]] = []
        for _ in range(max(1, min(20, int(max_pages or 5)))):
            args = ["video", "list", "--count", str(page_count)]
            if max_time > 0:
                args.extend(["--max-time", str(max_time)])
            res = await self._run(args, timeout=30.0)
            if not res.ok:
                return works, f"{res.error_code or 'cli_video_list_failed'}: {res.error_message}"
            b_code, b_msg = _extract_nested_business_error(res.data)
            if b_code is not None:
                return works, f"api_rejected:{b_msg}"
            raw_list = _walk_find(res.data, ("VideoList", "video_list", "List", "list", "Items", "items", "AwemeList"))
            if not isinstance(raw_list, list) or not raw_list:
                break
            for item in raw_list:
                norm = normalize_cli_own_work(item)
                if norm and norm["item_id"] not in seen:
                    seen.add(norm["item_id"])
                    works.append(norm)
            has_more = bool(_walk_find(res.data, ("HasMore", "has_more")))
            cursor = _to_int(_walk_find(res.data, ("Cursor", "cursor", "NextCursor", "next_cursor")), 0)
            if not has_more or cursor <= 0 or cursor == max_time:
                break
            max_time = cursor
        return works, ""


def _detect_release_platform_arch() -> tuple[str, str, str]:
    machine = (platform.machine() or "").lower()
    if machine in {"arm64", "aarch64"}:
        arch = "arm64"
    elif machine in {"amd64", "x86_64", "x64"}:
        arch = "amd64"
    else:
        raise ValueError(f"暂不支持当前 CPU 架构：{machine or 'unknown'}")

    if sys.platform == "win32":
        return "windows", arch, "zip"
    if sys.platform == "darwin":
        return "darwin", arch, "tar.gz"
    if sys.platform.startswith("linux"):
        return "linux", arch, "tar.gz"
    raise ValueError(f"暂不支持当前操作系统：{sys.platform}")


async def install_douyin_open_cli(target_dir: str = "") -> dict[str, Any]:
    """从抖音开放平台官方发行源下载、校验 SHA-256 并原子安装 douyin-open-cli 二进制。"""
    os_name, arch, ext = _detect_release_platform_arch()
    exe_name = "douyin-open-cli.exe" if os_name == "windows" else "douyin-open-cli"
    dest_bin = (
        Path(target_dir).expanduser().resolve() / exe_name
        if target_dir.strip()
        else _default_install_binary_path()
    )

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0), follow_redirects=False) as http:
        ver_resp = await http.get(OFFICIAL_VERSION_URL)
        ver_resp.raise_for_status()
        ver_json = ver_resp.json()
        version = str(((ver_json.get("data") or {}).get("latest_version") or "")).strip()
        if not _SEMVER_RE.match(version):
            raise RuntimeError(f"官方版本接口返回异常版本号：{version!r}")

        archive_name = f"douyin-open-cli-{version}-{os_name}-{arch}.{ext}"
        manifest_resp = await http.get(f"{OFFICIAL_RELEASE_BASE}/SHA256SUMS-{version}")
        manifest_resp.raise_for_status()
        expected_hash = ""
        for line in manifest_resp.text.splitlines():
            stripped = line.strip()
            if stripped.endswith(f"  {archive_name}") or stripped.endswith(f" {archive_name}"):
                expected_hash = stripped.split()[0].lower()
                break
        if not expected_hash:
            raise RuntimeError(f"官方校验清单中未找到 {archive_name}")

        dl_resp = await http.get(f"{OFFICIAL_RELEASE_BASE}/{archive_name}")
        dl_resp.raise_for_status()
        content = dl_resp.content
        actual_hash = hashlib.sha256(content).hexdigest().lower()
        if actual_hash != expected_hash:
            raise RuntimeError("安装包 SHA-256 校验失败，已中止安装")

    dest_bin.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ch-dy-cli-install-") as tmp:
        tmp_path = Path(tmp)
        archive_file = tmp_path / archive_name
        archive_file.write_bytes(content)
        extracted_bin = tmp_path / exe_name

        if ext == "zip":
            with zipfile.ZipFile(archive_file, "r") as zf:
                member = next((m for m in zf.namelist() if m == exe_name or m.endswith("/" + exe_name)), "")
                if not member:
                    raise RuntimeError(f"官方压缩包内缺少 {exe_name}")
                with zf.open(member, "r") as src, open(extracted_bin, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        else:
            with tarfile.open(archive_file, "r:gz") as tf:
                member_info = next(
                    (m for m in tf.getmembers() if m.isfile() and (m.name == exe_name or m.name.endswith("/" + exe_name))),
                    None,
                )
                if member_info is None:
                    raise RuntimeError(f"官方压缩包内缺少 {exe_name}")
                src = tf.extractfile(member_info)
                if src is None:
                    raise RuntimeError(f"无法读取压缩包内的 {exe_name}")
                with src, open(extracted_bin, "wb") as dst:
                    shutil.copyfileobj(src, dst)

        if os_name != "windows":
            os.chmod(extracted_bin, 0o755)
        staged = dest_bin.parent / f".{exe_name}.tmp.{os.getpid()}"
        shutil.copy2(extracted_bin, staged)
        os.replace(staged, dest_bin)

    client = DouyinOpenCliClient(binary_path=str(dest_bin))
    ok, detected_ver, err = await client.get_version()
    if not ok:
        raise RuntimeError(f"安装后校验版本号失败：{err}")
    return {
        "ok": True,
        "version": detected_ver or version,
        "binary_path": str(dest_bin),
        "platform": f"{os_name}/{arch}",
    }
