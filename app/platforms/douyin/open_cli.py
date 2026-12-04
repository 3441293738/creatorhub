"""抖音官方开放 CLI (`douyin-open-cli`) 异步适配客户端与多账号隔离管理。

设计约束：
1. 绝不硬编码或暴露任何 token / 私钥；每个 CreatorHub 抖音账号使用独立的
   `DOUYIN_OPEN_CLI_AUTH_DIR` 与 `DOUYIN_OPEN_CLI_CONFIG_DIR`，删号时同步清理磁盘凭据目录。
2. 所有子进程均使用参数列表调用（`asyncio.to_thread` + `subprocess.Popen`，无 shell，关闭 stdin），
   Windows 静默无弹窗且兼容 Proactor/Selector 事件循环；仅解析 stdout JSON，忽略 stderr 中的版本检测或升级提示。
3. 写操作（投稿、发表/回复评论）严格遵循幂等边界：触发 `on_submit` 后若遇到超时、中断、
   `WRITE_OUTCOME_UNKNOWN` 或请求已发出但响应不完整，一律返回 `write_uncertain:...`，
   禁止自动重试或回退浏览器造成重复提交。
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
from typing import Any, Awaitable, Callable
import zipfile

import httpx

from .._submit import notify_stage as _notify_stage, notify_submit as _notify_submit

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

SCOPE_VIDEO_CREATE = "video.create"
SCOPE_COMMENT_WRITE = "douyin_comment_write"
SCOPE_VIDEO_LIST = "user.video.list.info"
SCOPE_VIDEO_ENGAGEMENT = "user.video.engagement.records"
SCOPE_SEARCH_VIDEO = "aweme.dy.video_search_v3"
SCOPE_SEARCH_ALL = "aweme.dy.search_v3"
SCOPE_FOLLOWING_LIST = "user.following.list"
SCOPE_FOLLOWER_COUNT = "follower.count"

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


def read_account_cli_meta(data_dir: str | Path, account_id: int) -> dict[str, Any]:
    """零子进程读取账号 CLI 授权缓存摘要（供账号列表与矩阵快速渲染）。"""
    try:
        meta_file = account_cli_meta_path(data_dir, account_id)
        if not meta_file.is_file():
            return {}
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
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
            "capabilities": dict(status_dict.get("capabilities") or {}),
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
    uncertain: bool = False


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


def _is_write_uncertain(error_code: str, details: dict[str, Any], message: str = "") -> bool:
    code = str(error_code or "").upper()
    if code in {"WRITE_OUTCOME_UNKNOWN", "REQUEST_TIMEOUT", "REQUEST_CANCELED"}:
        if code == "WRITE_OUTCOME_UNKNOWN":
            return True
        if details.get("request_headers_sent") or details.get("response_received"):
            return True
        # 未明确标明未发送时保守判定为不确定
        if "request_headers_sent" not in details:
            return True
    if details.get("timeout") or details.get("canceled"):
        if details.get("request_headers_sent") is not False:
            return True
    if details.get("request_headers_sent") is True and details.get("response_complete") is False:
        return True
    if "WRITE_OUTCOME_UNKNOWN" in str(message or ""):
        return True
    return False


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
            "publish": False,
            "comment_write": False,
            "comment_read": False,
            "video_list": False,
            "video_text": False,
            "search": False,
        }
    missing = {str(s) for s in (status_data.get("missing_scopes") or [])}
    return {
        "publish": SCOPE_VIDEO_CREATE not in missing,
        "comment_write": SCOPE_COMMENT_WRITE not in missing,
        "comment_read": SCOPE_VIDEO_LIST not in missing,
        "video_list": SCOPE_VIDEO_LIST not in missing,
        "video_text": SCOPE_VIDEO_ENGAGEMENT not in missing,
        "search": (SCOPE_SEARCH_VIDEO not in missing or SCOPE_SEARCH_ALL not in missing),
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


def normalize_cli_comment(raw: dict[str, Any], default_aweme_id: str = "", default_parent_id: str = "") -> dict[str, Any] | None:
    """将 douyin-open-cli 返回的评论对象归一化为 CreatorHub 标准评论结构。"""
    if not isinstance(raw, dict):
        return None
    cid = str(
        _first_present(raw, "CommentId", "comment_id", "cid", "Cid", "id", "Id") or ""
    ).strip()
    if not cid:
        return None
    user = raw.get("User") or raw.get("user") or raw.get("Author") or raw.get("author") or {}
    if not isinstance(user, dict):
        user = {}
    avatar = ""
    av_obj = _first_present(user, "Avatar", "avatar", "avatar_thumb", "AvatarThumb", "avatar_url", "AvatarUrl")
    if isinstance(av_obj, str):
        avatar = av_obj
    elif isinstance(av_obj, dict):
        urls = av_obj.get("url_list") or av_obj.get("UrlList") or []
        if isinstance(urls, list) and urls:
            avatar = str(urls[0] or "")
    aweme_id = str(
        _first_present(raw, "ItemId", "item_id", "aweme_id", "AwemeId", "video_id", "VideoId")
        or default_aweme_id
    ).strip()
    parent_id = str(
        _first_present(raw, "ReplyId", "reply_id", "parent_comment_id", "ParentCommentId")
        or default_parent_id
    ).strip()
    if parent_id == "0":
        parent_id = default_parent_id
    text = str(_first_present(raw, "Text", "text", "Content", "content") or "").strip()
    nickname = str(
        _first_present(user, "Nickname", "nickname", "NickName", "nick_name", "Name", "name")
        or _first_present(raw, "UserNickname", "nickname", "author_name")
        or ""
    ).strip()
    uid = str(
        _first_present(user, "Uid", "uid", "UserId", "user_id", "OpenUid", "open_uid", "OpenId", "open_id")
        or _first_present(raw, "UserId", "user_id", "OpenUid", "open_uid", "OpenId", "open_id")
        or ""
    ).strip()
    sec_uid = str(
        _first_present(user, "SecUid", "sec_uid", "SecUserId", "sec_user_id")
        or _first_present(raw, "SecUid", "sec_uid")
        or ""
    ).strip()
    ip_label = str(
        _first_present(raw, "IpLabel", "ip_label", "ip_location", "IpLocation")
        or _first_present(user, "IpLabel", "ip_label", "ip_location")
        or ""
    ).strip()
    digg = _to_int(_first_present(raw, "DiggCount", "digg_count", "LikeCount", "like_count"), 0)
    reply_cnt = _to_int(
        _first_present(raw, "ReplyCommentTotal", "reply_comment_total", "ReplyCount", "reply_count"),
        0,
    )
    create_ts = _normalize_timestamp_sec(
        _first_present(raw, "CreateTime", "create_time", "CreatedAt", "created_at")
    )
    return {
        "comment_id": cid,
        "aweme_id": aweme_id,
        "parent_comment_id": parent_id,
        "user_id": uid,
        "sec_uid": sec_uid,
        "nickname": nickname,
        "avatar": avatar,
        "text": text,
        "digg_count": digg,
        "reply_count": reply_cnt,
        "create_time": create_ts,
        "ip_label": ip_label,
    }


def _strip_internal_byted_urls(raw_text: str) -> str:
    """移除官方文案文本中夹带的字节内网关键帧截图 URL。"""
    cleaned_lines = [
        line.strip()
        for line in str(raw_text or "").splitlines()
        if line.strip() and not re.match(r"^https?://[^\s]*\.byted\.org/", line.strip(), re.I)
    ]
    return "\n".join(cleaned_lines).strip()


def cli_comment_to_parsed_record(item: dict[str, Any]) -> dict[str, Any]:
    """将 normalize_cli_comment 输出转换为 CreatorHub parse_comment 标准结构（供采集评论与评论监控入库）。"""
    parent_id = str(item.get("parent_comment_id") or "").strip()
    if parent_id == "0":
        parent_id = ""
    return {
        "comment_id": str(item.get("comment_id") or "").strip(),
        "text": str(item.get("text") or "").strip(),
        "user_nickname": str(item.get("nickname") or "").strip(),
        "user_sec_uid": str(item.get("sec_uid") or item.get("user_id") or "").strip(),
        "ip_label": str(item.get("ip_label") or "").strip(),
        "like_count": _to_int(item.get("digg_count"), 0),
        "create_time": _to_int(item.get("create_time"), 0),
        "reply_to": parent_id,
    }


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


def normalize_cli_search_item(
    raw: dict[str, Any],
    *,
    default_media_type: str = "video",
) -> dict[str, Any] | None:
    """将 douyin-open-cli V3 搜索结果（video / image-text / all）归一化为 CreatorHub 抖音采集兼容结构。"""
    if not isinstance(raw, dict):
        return None
    node = raw.get("aweme_info") if isinstance(raw.get("aweme_info"), dict) else raw
    item_id = str(
        _first_present(node, "aweme_id", "item_id", "ItemId", "video_id", "VideoId", "id")
        or ""
    ).strip()
    if not item_id or not item_id.isdigit():
        return None

    desc = str(
        _first_present(node, "desc", "title", "Title", "Desc", "caption")
        or ""
    ).strip()
    create_ts = _normalize_timestamp_sec(
        _first_present(node, "create_time", "CreateTime", "publish_time", "PublishTime")
    )
    author = node.get("author") if isinstance(node.get("author"), dict) else {}
    nickname = str(
        _first_present(author, "nickname", "Nickname", "name")
        or _first_present(node, "nickname", "Nickname", "author_name")
        or ""
    ).strip()
    avatar = (
        _extract_url_from_media_obj(
            _first_present(author, "avatar_thumb", "avatar_medium", "avatar_larger", "avatar")
        )
        or _extract_url_from_media_obj(_first_present(node, "avatar", "avatar_url", "author_avatar"))
    )
    sec_uid = str(_first_present(author, "sec_uid", "SecUid") or _first_present(node, "sec_uid") or "").strip()
    uid = str(_first_present(author, "uid", "Uid", "user_id") or _first_present(node, "uid", "user_id") or "").strip()

    video_obj = node.get("video") if isinstance(node.get("video"), dict) else {}
    cover = (
        _extract_url_from_media_obj(_first_present(video_obj, "origin_cover", "OriginCover", "cover_original_scale", "cover", "Cover"))
        or _extract_url_from_media_obj(_first_present(node, "origin_cover", "cover", "Cover", "cover_url"))
    )
    duration_ms = _to_int(
        _first_present(video_obj, "duration", "Duration")
        or _first_present(node, "duration", "Duration"),
        0,
    )
    stats = node.get("statistics") if isinstance(node.get("statistics"), dict) else (
        node.get("Statistics") if isinstance(node.get("Statistics"), dict) else {}
    )
    digg_count = _to_int(_first_present(stats, "digg_count", "DiggCount", "like_count"), 0)
    raw_cmt = _first_present(stats, "comment_count", "CommentCount")
    has_comment_count = raw_cmt is not None
    comment_count = _to_int(raw_cmt, 0)
    collect_count = _to_int(_first_present(stats, "collect_count", "CollectCount"), 0)
    share_count = _to_int(_first_present(stats, "share_count", "ShareCount"), 0)

    is_image_text = (
        default_media_type == "images"
        or _to_int(node.get("content_type"), 0) == 2
        or bool(node.get("images"))
    )
    source_url = str(
        _first_present(node, "link", "share_url", "ShareUrl")
        or (video_obj.get("play_addr") if isinstance(video_obj.get("play_addr"), str) else "")
        or ""
    ).strip()
    if not source_url.startswith("http"):
        source_url = f"https://www.douyin.com/video/{item_id}"
    hq_text = _strip_internal_byted_urls(str(node.get("high_quality_text") or ""))

    return {
        "aweme_id": item_id,
        "desc": desc,
        "create_time": create_ts,
        "author": {
            "nickname": nickname,
            "avatar_thumb": {"url_list": [avatar]} if avatar else {},
            "sec_uid": sec_uid,
            "uid": uid,
        },
        "statistics": {
            "digg_count": digg_count,
            "comment_count": comment_count,
            "collect_count": collect_count,
            "share_count": share_count,
        },
        "video": {
            "duration": duration_ms,
            "cover": {"url_list": [cover]} if cover else {},
        },
        "_cli_source": "douyin_open_cli",
        "_cli_media_type": "images" if is_image_text else "video",
        "_cli_source_url": source_url,
        "_cli_high_quality_text": hq_text,
        "_cli_has_comment_count": has_comment_count,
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
        write_op: bool = False,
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
                uncertain=write_op,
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
                uncertain=(write_op and returncode != 0),
            )

        ok = bool(parsed.get("ok"))
        err_obj = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
        err_code = str(err_obj.get("code") or "")
        err_msg = str(err_obj.get("message") or "")
        err_details = err_obj.get("details") if isinstance(err_obj.get("details"), dict) else {}
        retryable = bool(err_obj.get("retryable"))
        uncertain = write_op and (
            _is_write_uncertain(err_code, err_details, err_msg)
            or (not ok and not err_code and returncode != 0)
        )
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
            uncertain=uncertain,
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

    # ── 视频上传与发布 ──

    async def upload_video(self, video_path: str, *, retries: int = 2) -> tuple[bool, str, str]:
        p = Path(video_path)
        if not p.is_file():
            return False, "", f"视频文件不存在：{video_path}"
        res = await self._run(
            ["video", "upload", "--file", str(p.resolve()), "--retries", str(max(0, min(3, retries))), "--yes"],
            timeout=max(120.0, self.timeout_seconds),
            write_op=True,
        )
        if not res.ok:
            prefix = "write_uncertain:" if res.uncertain else ""
            return False, "", f"{prefix}{res.error_code or 'upload_failed'}: {res.error_message or '视频上传失败'}"
        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return False, "", f"api_rejected: 视频上传被拒绝 ({b_msg})"
        video_id = str(_walk_find(res.data, ("video_id", "VideoId")) or "").strip()
        if not video_id:
            return False, "", "api_rejected: 视频上传响应缺少 video_id"
        return True, video_id, ""

    async def upload_image(self, image_path: str) -> tuple[bool, str, str]:
        p = Path(image_path)
        if not p.is_file():
            return False, "", f"封面图片不存在：{image_path}"
        res = await self._run(
            ["video", "upload-image", "--file", str(p.resolve()), "--yes"],
            timeout=max(60.0, self.timeout_seconds),
            write_op=True,
        )
        if not res.ok:
            prefix = "write_uncertain:" if res.uncertain else ""
            return False, "", f"{prefix}{res.error_code or 'cover_upload_failed'}: {res.error_message or '封面上传失败'}"
        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return False, "", f"api_rejected: 封面上传被拒绝 ({b_msg})"
        image_id = str(_walk_find(res.data, ("image_id", "ImageId")) or "").strip()
        if not image_id:
            return False, "", "api_rejected: 封面上传响应缺少 image_id"
        return True, image_id, ""

    async def publish_video(
        self,
        *,
        video_path: str,
        title: str = "",
        desc: str = "",
        topics: str = "",
        visibility: str = "public",
        allow_save: bool = True,
        cover_path: str = "",
        on_submit: Callable[[], object | Awaitable[object]] | None = None,
        on_stage: Callable[[str], object | Awaitable[object]] | None = None,
    ) -> tuple[bool, str, str]:
        """使用 douyin-open-cli 官方 OpenAPI 上传并发布单条视频作品。"""
        if not self.installed:
            return False, "", "cli_not_installed: 未检测到 douyin-open-cli"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return False, "", "cli_not_authorized: 该抖音账号尚未完成官方 CLI 扫码授权"
        if not (st.get("capabilities") or {}).get("publish"):
            return False, "", "cli_scope_missing: 官方 CLI 授权缺少 video.create 投稿权限，请重新扫码授权"

        cover_image_id = ""
        if cover_path and Path(cover_path).is_file():
            await _notify_stage(on_stage, "正在通过抖音官方 CLI 上传自定义封面…")
            cov_ok, cover_image_id, cov_err = await self.upload_image(cover_path)
            if not cov_ok:
                return False, "", cov_err

        await _notify_stage(on_stage, "正在通过抖音官方 CLI 上传视频素材…")
        up_ok, video_id, up_err = await self.upload_video(video_path)
        if not up_ok:
            return False, "", up_err

        # 组合标题、正文与话题，遵循官方 text max_len=1000
        tags = [t.strip().lstrip("#") for t in (topics or "").replace("，", ",").split(",") if t.strip()]
        parts: list[str] = []
        clean_title = (title or "").strip()
        clean_desc = (desc or "").strip()
        if clean_title and clean_title not in clean_desc:
            parts.append(clean_title)
        if clean_desc:
            parts.append(clean_desc)
        if tags:
            tag_str = " ".join(f"#{t}" for t in tags if f"#{t}" not in clean_desc)
            if tag_str:
                parts.append(tag_str)
        text = "\n".join(p for p in parts if p).strip()[:1000]

        vis_map = {"public": 0, "private": 1, "friends": 2}
        private_status = vis_map.get(str(visibility or "public").strip().lower(), 0)
        payload: dict[str, Any] = {
            "video_id": video_id,
            "text": text,
            "private_status": private_status,
            "download_type": 0 if allow_save else 1,
            "publish_way": 0,
        }
        if cover_image_id:
            payload["custom_cover_image_url"] = cover_image_id

        tmp_file: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".json",
                prefix="dy-cli-pub-",
                delete=False,
            ) as fh:
                json.dump(payload, fh, ensure_ascii=False)
                tmp_file = Path(fh.name)

            await _notify_stage(on_stage, "正在提交抖音官方 CLI 投稿发布…")
            await _notify_submit(on_submit)
            res = await self._run(
                ["video", "publish", "--data", f"@{tmp_file}", "--yes"],
                timeout=max(90.0, self.timeout_seconds),
                write_op=True,
            )
        finally:
            if tmp_file is not None:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass

        if not res.ok:
            if res.uncertain:
                return (
                    False,
                    "",
                    f"write_uncertain:抖音官方 CLI 发布结果待确认（{res.error_code or res.error_message}），"
                    "请先到抖音创作中心核对，系统不会自动重发。",
                )
            return False, "", f"{res.error_code or 'cli_publish_failed'}: {res.error_message or '官方 CLI 发布失败'}"

        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return False, "", f"api_rejected: 抖音官方接口拒绝投稿 ({b_msg})"

        item_id = str(_walk_find(res.data, ("item_id", "ItemId", "aweme_id", "AwemeId")) or "").strip()
        share_url = str(_walk_find(res.data, ("share_url", "ShareUrl")) or "").strip()
        if share_url.startswith("http"):
            result_url = share_url
        elif item_id.isdigit() and private_status == 0:
            result_url = f"https://www.douyin.com/video/{item_id}"
        else:
            result_url = "https://creator.douyin.com/creator-micro/content/manage"
        await _notify_stage(on_stage, "抖音官方 CLI 投稿已提交")
        return True, result_url, ""

    # ── 评论创建、回复与读取 ──

    async def post_comment(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_comment_id: str = "",
        reply_to_reply_id: str = "",
        on_submit: Callable[[], object | Awaitable[object]] | None = None,
    ) -> tuple[bool, str, str]:
        """使用 douyin-open-cli 发表一级评论或回复评论。返回 (ok, comment_id, error)。"""
        if not self.installed:
            return False, "", "cli_not_installed: 未检测到 douyin-open-cli"
        aid_str = str(aweme_id or "").strip()
        content = str(text or "").strip()
        if not aid_str.isdigit():
            return False, "", "invalid_aweme_id: 官方 CLI 评论需要纯数字作品 ID"
        if not content:
            return False, "", "empty_comment: 评论文案为空"

        st = await self.auth_status()
        if not st.get("logged_in"):
            return False, "", "cli_not_authorized: 该抖音账号尚未完成官方 CLI 扫码授权"
        if not (st.get("capabilities") or {}).get("comment_write"):
            return False, "", "cli_scope_missing: 官方 CLI 授权缺少 douyin_comment_write 权限"

        payload: dict[str, Any] = {
            "ItemId": int(aid_str),
            "Text": content,
        }
        subcmd = "create"
        rep_str = str(reply_comment_id or "").strip()
        rep2_str = str(reply_to_reply_id or "").strip()
        if rep_str.isdigit() and int(rep_str) > 0:
            payload["ReplyId"] = int(rep_str)
            subcmd = "reply"
        if rep2_str.isdigit() and int(rep2_str) > 0:
            payload["ReplyToReplyId"] = int(rep2_str)
            subcmd = "reply"

        tmp_file: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".json",
                prefix="dy-cli-cmt-",
                delete=False,
            ) as fh:
                json.dump(payload, fh, ensure_ascii=False)
                tmp_file = Path(fh.name)

            await _notify_submit(on_submit)
            res = await self._run(
                ["comment", subcmd, "--data", f"@{tmp_file}", "--yes"],
                timeout=35.0,
                write_op=True,
            )
        finally:
            if tmp_file is not None:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass

        if not res.ok:
            if res.uncertain:
                return (
                    False,
                    "",
                    f"write_uncertain:抖音官方 CLI 评论结果待确认（{res.error_code or res.error_message}），"
                    "系统不会自动重复发送。",
                )
            return False, "", f"{res.error_code or 'cli_comment_failed'}: {res.error_message or '官方 CLI 发评失败'}"

        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return False, "", f"api_rejected: 官方 CLI 评论接口返回错误 ({b_msg})"

        comment_node = _walk_find(res.data, ("Comment", "comment"))
        cid = ""
        if isinstance(comment_node, dict):
            cid = str(
                _first_present(comment_node, "Id", "id", "CommentId", "comment_id", "cid", "Cid")
                or ""
            ).strip()
        if not cid:
            cid = str(
                _walk_find(res.data, ("CommentId", "comment_id", "cid", "Cid")) or "ok"
            ).strip()
        return True, cid, ""

    async def fetch_comments(
        self,
        aweme_id: str,
        *,
        max_pages: int = 10,
        page_size: int = 50,
        with_replies: bool = True,
        max_reply_pages: int = 4,
    ) -> tuple[list[dict[str, Any]], str]:
        """读取作品一级评论及可选二级回复，返回 (normalized_comments, error)。"""
        if not self.installed:
            return [], "cli_not_installed"
        aid_str = str(aweme_id or "").strip()
        if not aid_str.isdigit():
            return [], "invalid_aweme_id"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return [], "cli_not_authorized"
        if not (st.get("capabilities") or {}).get("comment_read"):
            return [], "cli_scope_missing"

        size = max(1, min(50, int(page_size or 50)))
        token = "0"
        seen_ids: set[str] = set()
        results: list[dict[str, Any]] = []

        for _ in range(max(1, min(30, int(max_pages or 10)))):
            res = await self._run(
                [
                    "comment", "list",
                    "--video-id", aid_str,
                    "--page-size", str(size),
                    "--page-token", str(token),
                ],
                timeout=30.0,
            )
            if not res.ok:
                return results, f"{res.error_code or 'cli_comment_list_failed'}: {res.error_message}"
            b_code, b_msg = _extract_nested_business_error(res.data)
            if b_code is not None:
                return results, f"api_rejected:{b_msg}"

            raw_list = _walk_find(res.data, ("Comments", "comments", "CommentList", "comment_list", "List", "list"))
            if not isinstance(raw_list, list):
                raw_list = []
            page_top: list[tuple[dict[str, Any], int]] = []
            for item in raw_list:
                norm = normalize_cli_comment(item, default_aweme_id=aid_str)
                if not norm or norm["comment_id"] in seen_ids:
                    continue
                seen_ids.add(norm["comment_id"])
                inline_raw = (
                    item.get("reply_comment")
                    or item.get("ReplyComment")
                    or item.get("replies")
                    or []
                ) if isinstance(item, dict) else []
                inline_count = len(inline_raw) if isinstance(inline_raw, list) else 0
                if inline_count > norm.get("reply_count", 0):
                    norm["reply_count"] = inline_count
                results.append(norm)
                page_top.append((norm, inline_count))
                if with_replies and isinstance(inline_raw, list):
                    for ritem in inline_raw:
                        rnorm = normalize_cli_comment(
                            ritem,
                            default_aweme_id=aid_str,
                            default_parent_id=norm["comment_id"],
                        )
                        if rnorm and rnorm["comment_id"] not in seen_ids:
                            seen_ids.add(rnorm["comment_id"])
                            results.append(rnorm)

            if with_replies:
                for parent, inline_count in page_top:
                    if parent.get("reply_count", 0) <= 0 and inline_count <= 0:
                        continue
                    rtoken = "0"
                    for _ in range(max(1, min(10, int(max_reply_pages or 4)))):
                        rres = await self._run(
                            [
                                "comment", "reply-list",
                                "--video-id", aid_str,
                                "--comment-id", parent["comment_id"],
                                "--page-size", str(size),
                                "--page-token", str(rtoken),
                            ],
                            timeout=25.0,
                        )
                        if not rres.ok:
                            break
                        rb_code, _ = _extract_nested_business_error(rres.data)
                        if rb_code is not None:
                            break
                        rlist = _walk_find(rres.data, ("Comments", "comments", "ReplyList", "reply_list", "List", "list"))
                        if not isinstance(rlist, list) or not rlist:
                            break
                        for ritem in rlist:
                            rnorm = normalize_cli_comment(
                                ritem,
                                default_aweme_id=aid_str,
                                default_parent_id=parent["comment_id"],
                            )
                            if rnorm and rnorm["comment_id"] not in seen_ids:
                                seen_ids.add(rnorm["comment_id"])
                                results.append(rnorm)
                        r_has_more = bool(_walk_find(rres.data, ("HasMore", "has_more")))
                        r_next = _walk_find(rres.data, ("Cursor", "cursor", "NextCursor", "next_cursor", "PageToken", "page_token"))
                        if not r_has_more or r_next is None or str(r_next) == str(rtoken):
                            break
                        rtoken = str(r_next)

            has_more = bool(_walk_find(res.data, ("HasMore", "has_more")))
            next_token = _walk_find(res.data, ("Cursor", "cursor", "NextCursor", "next_cursor", "PageToken", "page_token"))
            if not has_more or next_token is None or str(next_token) == str(token):
                break
            token = str(next_token)
        return results, ""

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

    # ── 官方 V3 搜索（视频 / 图文 / 综合）──

    async def search_contents(
        self,
        keyword: str,
        *,
        max_results: int = 20,
        max_pages: int = 3,
        stagnant_pages: int = 2,
        search_sort: str = "general",
        publish_time: str = "all",
        content_type: str = "all",
        min_likes: int = 0,
        min_comments: int = 0,
    ) -> tuple[list[dict[str, Any]], str]:
        """调用官方 `search video` / `search image-text` / `search all` 执行零验证码关键词搜索。"""
        kw = str(keyword or "").strip()
        if not kw:
            return [], "empty_keyword"
        if not self.installed:
            return [], "cli_not_installed"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return [], "cli_not_authorized"
        if not (st.get("capabilities") or {}).get("search"):
            return [], "cli_scope_missing"

        sort_map = {
            "general": 0, "relevance": 0, "0": 0, "": 0,
            "most_liked": 1, "likes": 1, "digg": 1, "1": 1,
            "latest": 2, "newest": 2, "time": 2, "2": 2,
        }
        time_map = {
            "all": 0, "0": 0, "": 0,
            "day": 1, "1": 1, "1d": 1, "24h": 1,
            "week": 7, "7": 7, "7d": 7,
            "half_year": 180, "180": 180, "180d": 180,
        }
        sort_code = sort_map.get(str(search_sort or "").strip().lower(), 0)
        time_code = time_map.get(str(publish_time or "").strip().lower(), 0)
        ctype = str(content_type or "all").strip().lower()
        target_count = max(1, min(100, int(max_results or 20)))
        pages_cap = max(1, min(8, int(max_pages or 3)))
        stagnant_cap = max(1, min(5, int(stagnant_pages or 2)))

        async def _run_subcmd(subcmd: str, default_media: str) -> tuple[list[dict[str, Any]], str]:
            cursor = 0
            search_id = ""
            seen: set[str] = set()
            collected: list[dict[str, Any]] = []
            stagnant = 0
            page_size = max(5, min(15, target_count))
            for page_idx in range(pages_cap):
                args = ["search", subcmd, "--keyword", kw, "--count", str(page_size)]
                if sort_code:
                    args.extend(["--sort-type", str(sort_code)])
                if time_code and subcmd in {"video", "all"}:
                    args.extend(["--publish-time", str(time_code)])
                if page_idx > 0:
                    if cursor > 0:
                        args.extend(["--cursor", str(cursor)])
                    if search_id:
                        args.extend(["--search-id", search_id])
                res = await self._run(args, timeout=30.0)
                if not res.ok:
                    return collected, f"{res.error_code or 'cli_search_failed'}: {res.error_message}"
                b_code, b_msg = _extract_nested_business_error(res.data)
                if b_code is not None:
                    return collected, f"api_rejected:{b_msg}"

                data_node = res.data.get("result") if isinstance(res.data, dict) and isinstance(res.data.get("result"), dict) else res.data
                payload = data_node.get("data") if isinstance(data_node, dict) and isinstance(data_node.get("data"), dict) else data_node
                if not isinstance(payload, dict):
                    break

                raw_list = (
                    payload.get("video_list")
                    or payload.get("data")
                    or payload.get("result")
                    or payload.get("aweme_list")
                    or []
                )
                if not isinstance(raw_list, list) or not raw_list:
                    break

                added_this_page = 0
                for entry in raw_list:
                    norm = normalize_cli_search_item(entry, default_media_type=default_media)
                    if not norm:
                        continue
                    aid = norm["aweme_id"]
                    if aid in seen:
                        continue
                    seen.add(aid)
                    likes = _to_int((norm.get("statistics") or {}).get("digg_count"), 0)
                    cmts = _to_int((norm.get("statistics") or {}).get("comment_count"), 0)
                    if min_likes > 0 and likes < min_likes:
                        continue
                    if min_comments > 0 and norm.get("_cli_has_comment_count") and cmts < min_comments:
                        continue
                    collected.append(norm)
                    added_this_page += 1
                    if len(collected) >= target_count:
                        break

                if len(collected) >= target_count:
                    break
                stagnant = 0 if added_this_page > 0 else (stagnant + 1)
                if stagnant >= stagnant_cap:
                    break

                has_more = bool(payload.get("has_more"))
                next_cursor = _to_int(payload.get("cursor"), 0)
                next_sid = str(payload.get("search_id") or search_id or "").strip()
                if not has_more or (next_cursor <= 0 and not next_sid) or (next_cursor == cursor and next_sid == search_id):
                    break
                cursor = next_cursor
                search_id = next_sid
            return collected, ""

        if ctype in {"images", "image", "image_text", "note"}:
            return await _run_subcmd("image-text", "images")
        # 综合与纯视频默认优先 `search video`（返回完整时长、头像、点赞数与高质量文案）；
        # 若首轮为空且未限定仅视频，再尝试 `search all` 兜底。
        items, err = await _run_subcmd("video", "video")
        if items or ctype == "video":
            return items, err
        fallback_items, fallback_err = await _run_subcmd("all", "video")
        if fallback_items:
            return fallback_items, ""
        return items, err or fallback_err

    # ── 本账号资料与作品列表 ──

    async def fetch_self_profile(self) -> tuple[dict[str, Any] | None, str]:
        if not self.installed:
            return None, "cli_not_installed"
        st = await self.auth_status()
        if not st.get("logged_in"):
            return None, "cli_not_authorized"
        res = await self._run(["user", "profile"], timeout=25.0)
        if not res.ok:
            return None, f"{res.error_code or 'cli_profile_failed'}: {res.error_message}"
        b_code, b_msg = _extract_nested_business_error(res.data)
        if b_code is not None:
            return None, f"api_rejected:{b_msg}"
        user_info = _walk_find(res.data, ("UserInfo", "user_info"))
        node = user_info if isinstance(user_info, dict) else (res.data if isinstance(res.data, dict) else {})
        avatar = (
            _extract_url_from_media_obj(
                _first_present(
                    node,
                    "AvatarLarger", "AvatarMedium", "AvatarThumb",
                    "avatar_larger", "avatar_medium", "avatar_thumb",
                    "Avatar", "avatar", "AvatarUrl", "avatar_url",
                )
            )
        )
        profile = {
            "nickname": str(_first_present(node, "Nickname", "nickname", "NickName", "nick_name") or "").strip(),
            "avatar": avatar,
            "uid": str(_first_present(node, "Uid", "uid", "UserId", "user_id") or "").strip(),
            "sec_uid": str(_first_present(node, "SecUid", "sec_uid") or "").strip(),
            "douyin_id": str(_first_present(node, "UniqueId", "unique_id", "ShortId", "short_id", "DouyinId") or "").strip(),
            "open_id": str(st.get("open_id") or _first_present(node, "OpenUid", "open_uid", "OpenId", "open_id") or "").strip(),
            "follower_count": _to_int(_first_present(node, "FollowerCount", "follower_count", "MplatformFollowersCount", "FansCount"), 0),
            "following_count": _to_int(_first_present(node, "FollowingCount", "following_count"), 0),
            "aweme_count": _to_int(_first_present(node, "AwemeCount", "aweme_count", "VideoCount"), 0),
            "total_favorited": _to_int(_first_present(node, "TotalFavorited", "total_favorited"), 0),
        }
        return profile, ""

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


async def publish_douyin_open_cli(
    *,
    account_id: int,
    data_dir: str | Path,
    binary_path: str = "",
    media_type: str = "video",
    title: str = "",
    desc: str = "",
    media_paths: list[str] | None = None,
    topics: str = "",
    visibility: str = "public",
    allow_save: bool = True,
    cover_path: str = "",
    save_as_draft: bool = False,
    timeout_seconds: float = 180.0,
    on_submit: Callable[[], object | Awaitable[object]] | None = None,
    on_stage: Callable[[str], object | Awaitable[object]] | None = None,
) -> tuple[bool, str, str]:
    """CreatorHub 发布器签名适配入口，供 `PublishJobMixin._run_browser_publish` 直接调度。"""
    if save_as_draft:
        return False, "", "cli_unsupported: 抖音官方 CLI 不支持存草稿箱，请使用浏览器模式"
    if str(media_type or "video").lower() != "video":
        return False, "", "cli_unsupported: 抖音官方 CLI 当前仅适配普通视频投稿，图文请使用浏览器模式"
    files = [str(Path(p)) for p in (media_paths or []) if p and Path(p).is_file()]
    if not files:
        return False, "", "没有可用的本地视频文件（路径不存在）"

    client = DouyinOpenCliClient(
        binary_path=binary_path,
        data_dir=data_dir,
        account_id=account_id,
        timeout_seconds=timeout_seconds,
    )
    return await client.publish_video(
        video_path=files[0],
        title=title,
        desc=desc,
        topics=topics,
        visibility=visibility,
        allow_save=allow_save,
        cover_path=cover_path,
        on_submit=on_submit,
        on_stage=on_stage,
    )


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
