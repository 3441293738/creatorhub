"""多渠道 AI 生图 / 生视频统一引擎（即梦/火山方舟 Seedance、可灵 Kling、MiniMax H3 海螺、聚合中转兼容网关）。

核心特性：
1. 官方直连 + 第三方聚合中转双支持：
   - `minimax_h3`：MiniMax 海螺视频 H3（v2 全模态参考 + 音画同构 + 768P/2K）与 Hailuo 2.3/02（v1）、image-01 生图；
   - `volcengine_ark`：字节即梦 / 火山方舟 Seedance 2.0/2.5/1.5（首尾帧/多图参考/音画同步）与 Seedream 生图；
   - `kling`：快手可灵官方（纯标准库 HS256 JWT AK/SK 鉴权，兼容单 Bearer 中转）文生/图生/首尾帧视频与生图；
   - `openai_compatible`：New-API / DMXAPI / AiHubMix / OpenAI Videos 等聚合中转及自定义提交/轮询路径；
2. 轻量零重型依赖：仅复用内置 httpx / Pillow / imageio-ffmpeg / 标准库 hmac；
3. 自动抽取首帧缩略图与尾帧衔接锚点（支持上一镜尾帧 -> 下一镜首帧无缝连贯）；
4. SHA-256 内容寻址防误扣费缓存、SSE 实时进度推送、服务重启后可单点刷新拉取远端已完成视频而免重复扣费；
5. 完整支持节点画布（Canvas Graph）与 RemixSpec 分镜工程双向同步。
"""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
import logging
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Literal
from urllib.parse import quote as url_quote, urlsplit
import uuid

import httpx
from PIL import Image, ImageOps
from sqlmodel import select

from app import runtime as app_runtime
from app.agent.privacy import redact
from app.db import get_session
from app.models import RemixAsset, RemixGenTask, RemixProject
from app.progress_hub import progress_hub, run_in_media_pool
from app.scheduling import utc_iso
from app.transcript.config import resolve_httpx_proxy_kwargs

from .config import (
    AUDIO_EXTS,
    IMAGE_EXTS,
    MEDIAGEN_PROVIDER_PRESETS,
    VIDEO_EXTS,
    MediaGenChannel,
    MediaGenChannelUpdate,
    RemixSettings,
    get_remix_settings,
    resolve_runtime_director,
    resolve_runtime_mediagen_channel,
    validate_local_media_path,
)
from .director import _invoke_director_llm
from .probe import ffmpeg_creation_kwargs, probe_video_info, require_ffmpeg
from .schema import (
    ASPECT_DIMENSIONS,
    RemixScene,
    RemixSpec,
    SceneCalloutSpec,
    SceneNarrationSpec,
    SceneTransitionSpec,
    SceneVisualSpec,
)

log = logging.getLogger("creatorhub.remix.mediagen")

ACTIVE_GEN_STATUSES = frozenset({"queued", "submitting", "running", "downloading"})
_GEN_SEM = asyncio.Semaphore(4)
_active_gen_tasks: dict[int, asyncio.Task[Any]] = {}
_gen_cancel_flags: set[int] = set()

_IMAGE_SIZE_BY_ASPECT: dict[str, str] = {
    "9:16": "1440x2560",
    "16:9": "2560x1440",
    "3:4": "1728x2304",
    "4:5": "1664x2080",
    "1:1": "2048x2048",
}

_IMAGE_SIZE_OPENAI: dict[str, str] = {
    "9:16": "1024x1536",
    "16:9": "1536x1024",
    "3:4": "1024x1536",
    "4:5": "1024x1536",
    "1:1": "1024x1024",
}


class MediaGenError(RuntimeError):
    """脱敏后的 AI 生图/生视频错误。"""


class MediaGenCanceledError(MediaGenError):
    """用户主动取消的生成任务。"""


def _safe_json_loads(raw: str, default: Any) -> Any:
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(default)) else default
    except Exception:
        return default


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _encode_kling_jwt(access_key: str, secret_key: str, *, ttl_seconds: int = 1800) -> str:
    """使用纯 Python 标准库签发可灵官方要求的 HS256 JWT（免外部 PyJWT 依赖）。"""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": access_key.strip(),
        "exp": now + max(120, ttl_seconds),
        "nbf": now - 5,
    }
    seg_h = _b64url(json.dumps(header, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))
    seg_p = _b64url(json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))
    signing_input = f"{seg_h}.{seg_p}".encode("ascii")
    sig = hmac.new(secret_key.strip().encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{seg_h}.{seg_p}.{_b64url(sig)}"


def _volc_hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sign_volcengine_cv_request(
    *,
    access_key: str,
    secret_key: str,
    base_url: str,
    action: str,
    body_bytes: bytes,
    version: str = "2022-08-31",
    region: str = "cn-north-1",
    service: str = "cv",
) -> tuple[str, dict[str, str]]:
    """纯标准库计算火山引擎智能视觉 OpenAPI V4 (HMAC-SHA256) 签名，免装 volcengine SDK。"""
    parsed = urlsplit(base_url.strip())
    host = parsed.netloc or "visual.volcengineapi.com"
    scheme = parsed.scheme or "https"
    canonical_uri = "/"
    query_pairs = sorted([("Action", action), ("Version", version)])
    canonical_query = "&".join(
        f"{url_quote(k, safe='-_.~')}={url_quote(v, safe='-_.~')}"
        for k, v in query_pairs
    )
    payload_hash = hashlib.sha256(body_bytes).hexdigest()
    now = datetime.now(timezone.utc)
    x_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    canonical_headers = (
        f"content-type:application/json\n"
        f"host:{host}\n"
        f"x-content-sha256:{payload_hash}\n"
        f"x-date:{x_date}\n"
    )
    signed_headers = "content-type;host;x-content-sha256;x-date"
    canonical_request = (
        f"POST\n{canonical_uri}\n{canonical_query}\n"
        f"{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )
    credential_scope = f"{date_stamp}/{region}/{service}/request"
    string_to_sign = (
        f"HMAC-SHA256\n{x_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )
    k_date = _volc_hmac(secret_key.strip().encode("utf-8"), date_stamp)
    k_region = _volc_hmac(k_date, region)
    k_service = _volc_hmac(k_region, service)
    k_signing = _volc_hmac(k_service, "request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers = {
        "Host": host,
        "Content-Type": "application/json",
        "X-Date": x_date,
        "X-Content-Sha256": payload_hash,
        "Authorization": (
            f"HMAC-SHA256 Credential={access_key.strip()}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    url = f"{scheme}://{host}{canonical_uri}?{canonical_query}"
    return url, headers


def _candidate_volc_secret_keys(raw_sk: str) -> list[str]:
    """兼容控制台原始 SK 与 Base64 导出格式（优先按官方规范原样签名，签名不匹配时自动回退解码一次）。"""
    sk = (raw_sk or "").strip()
    if not sk:
        return []
    out = [sk]
    if len(sk) >= 16 and len(sk) % 4 == 0 and re.fullmatch(r"[A-Za-z0-9+/=]+", sk):
        try:
            decoded = base64.b64decode(sk).decode("utf-8").strip()
            if decoded and decoded != sk and all(32 <= ord(c) < 127 for c in decoded):
                out.append(decoded)
        except Exception:
            pass
    return out


async def _post_volcengine_cv(
    client: httpx.AsyncClient,
    ch: MediaGenChannel,
    *,
    action: str,
    body_dict: dict[str, Any],
    base_override: str = "",
) -> tuple[httpx.Response, dict[str, Any]]:
    if not (ch.api_key and ch.secret_key):
        raise MediaGenError("即梦视觉官方接口需要同时填写 Access Key ID 与 Secret Access Key")
    eff_base = (base_override or ch.base_url or "https://visual.volcengineapi.com").strip()
    body_bytes = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    candidates = _candidate_volc_secret_keys(ch.secret_key)
    last_resp: httpx.Response | None = None
    last_body: dict[str, Any] = {}
    for idx, sk_val in enumerate(candidates):
        url, headers = _sign_volcengine_cv_request(
            access_key=ch.api_key,
            secret_key=sk_val,
            base_url=eff_base,
            action=action,
            body_bytes=body_bytes,
        )
        resp = await client.post(url, headers=headers, content=body_bytes)
        parsed = _safe_json_loads(resp.text, {})
        last_resp, last_body = resp, parsed
        meta_err = ((parsed.get("ResponseMetadata") or {}) if isinstance(parsed.get("ResponseMetadata"), dict) else {}).get("Error") or {}
        err_code = str(meta_err.get("Code") or "")
        # 仅在明确返回签名不匹配时尝试备选 SK 格式，绝不把业务 403/50401 误判为签名错误
        if idx == 0 and len(candidates) > 1 and "SignatureDoesNotMatch" in err_code:
            continue
        return resp, parsed
    assert last_resp is not None
    return last_resp, last_body


def _resolve_jimeng_video_req_key(
    model: str,
    *,
    has_first_frame: bool,
    has_last_frame: bool,
    resolution: str = "",
) -> str:
    m = (model or "jimeng_t2v_v30").strip()
    is_1080 = ("1080" in m.lower()) or ("1080" in (resolution or "").lower())
    # 防御跨厂商串模型（例如画布未配置时残留的 MiniMax-H3 / kling-v3）：即梦官方接口只认 jimeng_* req_key
    if not m.lower().startswith("jimeng_"):
        m = "jimeng_t2v_v30_1080p" if is_1080 else "jimeng_t2v_v30"
    if m == "jimeng_ti2v_v30_pro":
        return m
    if has_first_frame and has_last_frame:
        return "jimeng_i2v_first_tail_v30"
    if has_first_frame:
        if "i2v" in m.lower():
            return m
        return "jimeng_i2v_first_v30_1080" if is_1080 else "jimeng_i2v_first_v30"
    if "i2v" in m.lower() and not has_first_frame:
        return "jimeng_t2v_v30_1080p" if is_1080 else "jimeng_t2v_v30"
    return m


def _channel_secrets(ch: MediaGenChannel, extra: list[str] | None = None) -> list[str]:
    vals = [s for s in (ch.api_key, ch.secret_key, *(extra or [])) if s]
    return vals


def _build_auth_headers(ch: MediaGenChannel) -> tuple[dict[str, str], list[str]]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    extra_secrets: list[str] = []
    if ch.provider_type == "kling" and ch.api_key and ch.secret_key:
        token = _encode_kling_jwt(ch.api_key, ch.secret_key)
        headers["Authorization"] = f"Bearer {token}"
        extra_secrets.append(token)
    elif ch.api_key:
        headers["Authorization"] = f"Bearer {ch.api_key}"
    return headers, _channel_secrets(ch, extra_secrets)


def _httpx_client_kwargs(ch: MediaGenChannel, *, timeout: float = 60.0) -> dict[str, Any]:
    proxy_kw = resolve_httpx_proxy_kwargs(
        proxy_mode=ch.proxy_mode,
        proxy_url=ch.proxy_url,
        target_url=ch.base_url,
    )
    return {
        "timeout": httpx.Timeout(timeout, connect=20.0),
        "follow_redirects": True,
        "trust_env": False,
        **proxy_kw,
    }


def _strip_version_root(base_url: str) -> str:
    raw = (base_url or "").strip().rstrip("/")
    return re.sub(r"/v[123]$", "", raw, flags=re.IGNORECASE).rstrip("/")


def _ensure_v1_root(base_url: str) -> str:
    raw = (base_url or "").strip().rstrip("/")
    path_part = urlsplit(raw).path.rstrip("/")
    if re.search(r"/v\d+$", path_part, re.IGNORECASE):
        return raw
    return f"{raw}/v1"


def _encode_local_image(
    raw_path: str,
    *,
    cfg: RemixSettings,
    raw_base64_only: bool = False,
    max_side: int = 1920,
) -> str:
    """将本地参考图片标准化缩放并编码为 Data URI 或纯 Base64 字符串（防超出厂商体积上限）。"""
    valid = validate_local_media_path(raw_path, allowed_exts=IMAGE_EXTS, label="参考图片", cfg=cfg)
    with Image.open(valid) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "L"):
            bg = Image.new("RGB", im.size, (16, 16, 18))
            if im.mode == "RGBA":
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
        elif im.mode == "L":
            im = im.convert("RGB")
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return b64 if raw_base64_only else f"data:image/jpeg;base64,{b64}"


def _prepare_ref_image_value(
    item: dict[str, Any],
    *,
    cfg: RemixSettings,
    raw_base64_only: bool = False,
) -> str:
    url = str(item.get("url") or "").strip()
    if url.startswith(("http://", "https://", "data:image/")):
        if raw_base64_only and url.startswith("data:image/"):
            return url.split(",", 1)[-1]
        return url
    path_str = str(item.get("path") or "").strip()
    if path_str:
        return _encode_local_image(path_str, cfg=cfg, raw_base64_only=raw_base64_only)
    return ""


def _compute_file_fingerprint(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    try:
        st = p.stat()
        # 对 <= 25MB 的参考图/短视频按内容计算 SHA-256，重复上传同一张参考图也能跨工程 0 费用命中缓存
        if st.st_size <= 25 * 1024 * 1024:
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return f"sha256:{h.hexdigest()[:24]}"
        return f"{p.name}:{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return path_str


def compute_mediagen_cache_key(
    *,
    channel: MediaGenChannel,
    kind: str,
    model: str,
    mode: str,
    prompt: str,
    negative_prompt: str,
    aspect_ratio: str,
    duration_sec: int,
    resolution: str,
    generate_audio: bool,
    ref_inputs: list[dict[str, Any]],
) -> str:
    ref_sigs = [
        {
            "role": str(r.get("role") or ""),
            "fp": _compute_file_fingerprint(str(r.get("path") or "")) or str(r.get("url") or "")[:200],
        }
        for r in (ref_inputs or [])
    ]
    payload = {
        "v": 1,
        "provider_id": channel.id,
        "provider_type": channel.provider_type,
        "base": channel.base_url.rstrip("/").lower(),
        "kind": kind,
        "model": model,
        "mode": mode,
        "prompt": prompt.strip(),
        "neg": negative_prompt.strip(),
        "aspect": aspect_ratio,
        "dur": int(duration_sec) if kind == "video" else 0,
        "res": resolution,
        "audio": bool(generate_audio) if kind == "video" else False,
        "refs": ref_sigs,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _extract_error_msg(data: Any, fallback_text: str = "", secrets: list[str] | None = None) -> str:
    msg = ""
    if isinstance(data, dict):
        for key in ("error", "base_resp", "data"):
            sub = data.get(key)
            if isinstance(sub, dict):
                for sk in ("message", "status_msg", "msg", "detail", "task_status_msg", "fail_reason"):
                    val = sub.get(sk)
                    if isinstance(val, str) and val.strip():
                        msg = val.strip()
                        break
            elif isinstance(sub, str) and sub.strip() and key == "error":
                msg = sub.strip()
            if msg:
                break
        if not msg:
            for k in ("message", "msg", "detail", "fail_reason", "status_msg"):
                val = data.get(k)
                if isinstance(val, str) and val.strip():
                    msg = val.strip()
                    break
    if not msg:
        msg = (fallback_text or "上游接口返回异常").strip()
    return redact(msg[:260], secrets or [])


def _extract_recursive_media_urls(obj: Any, *, kind: str = "video") -> tuple[str, str]:
    """从各厂商/中转站多态 JSON 响应中稳健提取 (media_url, b64_data)。"""
    url_keys = (
        ("video_url", "download_url", "play_url", "mp4_url", "url")
        if kind == "video"
        else ("image_url", "download_url", "url")
    )
    b64_keys = ("b64_json", "image_base64", "base64", "b64")
    found_url = ""
    found_b64 = ""

    def _walk(node: Any, depth: int = 0) -> None:
        nonlocal found_url, found_b64
        if depth > 7 or (found_url and found_b64):
            return
        if isinstance(node, dict):
            for k in url_keys:
                v = node.get(k)
                if isinstance(v, str) and v.startswith(("http://", "https://")):
                    if kind == "video" and k == "url":
                        # 避开明显是图片封面的键
                        if any(ext in v.lower().split("?", 1)[0] for ext in (".jpg", ".jpeg", ".png", ".webp")):
                            continue
                    if not found_url:
                        found_url = v
            for k in b64_keys:
                v = node.get(k)
                if isinstance(v, str) and len(v) > 100 and not found_b64:
                    found_b64 = v
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node[:12]:
                _walk(item, depth + 1)

    _walk(obj)
    return found_url, found_b64


def _extract_task_id(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    for k in ("task_id", "id", "job_id"):
        v = data.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    sub = data.get("data")
    if isinstance(sub, dict):
        for k in ("task_id", "id", "job_id"):
            v = sub.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
    return ""


def _normalize_remote_status(raw_status: Any) -> Literal["running", "succeeded", "failed"]:
    s = str(raw_status or "").strip().lower()
    if s in {"succeeded", "succeed", "success", "completed", "complete", "done", "finished"}:
        return "succeeded"
    if s in {"failed", "fail", "failure", "error", "canceled", "cancelled", "expired", "timeout"}:
        return "failed"
    return "running"


def _extract_remote_status(data: Any) -> tuple[Literal["running", "succeeded", "failed"], float | None, str]:
    if not isinstance(data, dict):
        return "running", None, ""
    raw_st = ""
    pct: float | None = None
    err = ""
    candidates = [data]
    if isinstance(data.get("data"), dict):
        candidates.append(data["data"])
    if isinstance(data.get("task"), dict):
        candidates.append(data["task"])
    for obj in candidates:
        for k in ("status", "task_status", "state"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                raw_st = v.strip()
                break
        for pk in ("progress", "progress_pct", "percent"):
            pv = obj.get(pk)
            if isinstance(pv, (int, float)):
                pct = float(pv * 100.0) if 0.0 < float(pv) <= 1.0 else float(pv)
            elif isinstance(pv, str) and pv.strip().endswith("%"):
                try:
                    pct = float(pv.strip().rstrip("%"))
                except ValueError:
                    pass
        for ek in ("task_status_msg", "fail_reason", "error_message"):
            ev = obj.get(ek)
            if isinstance(ev, str) and ev.strip():
                err = ev.strip()
        if isinstance(obj.get("error"), dict):
            ev = obj["error"].get("message") or obj["error"].get("msg")
            if isinstance(ev, str) and ev.strip():
                err = ev.strip()
        elif isinstance(obj.get("error"), str) and obj["error"].strip():
            err = obj["error"].strip()
        if raw_st:
            break
    return _normalize_remote_status(raw_st), pct, err


def _extract_video_thumbs_sync(video_path: Path, thumb_path: Path, tail_path: Path) -> tuple[bool, bool]:
    """抽取生成视频的首帧缩略图与尾帧衔接图（供分镜卡片与下一镜首帧延续使用）。"""
    ffmpeg = require_ffmpeg()
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    ok_first = False
    ok_tail = False

    cmd_first = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", "0.15", "-i", str(video_path),
        "-frames:v", "1", "-q:v", "3", str(thumb_path),
    ]
    try:
        res = subprocess.run(cmd_first, capture_output=True, timeout=20, **ffmpeg_creation_kwargs())
        ok_first = res.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0
    except Exception:
        ok_first = False

    if not ok_first:
        try:
            res = subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path), "-frames:v", "1", "-q:v", "3", str(thumb_path)],
                capture_output=True, timeout=20, **ffmpeg_creation_kwargs(),
            )
            ok_first = res.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0
        except Exception:
            ok_first = False

    cmd_tail = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-sseof", "-0.12", "-i", str(video_path),
        "-frames:v", "1", "-q:v", "2", str(tail_path),
    ]
    try:
        res = subprocess.run(cmd_tail, capture_output=True, timeout=20, **ffmpeg_creation_kwargs())
        ok_tail = res.returncode == 0 and tail_path.is_file() and tail_path.stat().st_size > 0
    except Exception:
        ok_tail = False

    if not ok_tail and ok_first:
        try:
            tail_path.write_bytes(thumb_path.read_bytes())
            ok_tail = True
        except OSError:
            pass
    return ok_first, ok_tail


async def extract_tail_frame_for_video(video_path_str: str, *, cfg: RemixSettings | None = None) -> Path:
    """为任意本地视频抽取高精度尾帧 JPG，用于「上一镜尾帧 -> 下一镜首帧」连贯衔接。"""
    cfg = cfg or get_remix_settings()
    valid = validate_local_media_path(video_path_str, allowed_exts=VIDEO_EXTS, label="源视频", cfg=cfg)
    cache_root = Path(cfg.cache_dir).expanduser().resolve() / "tail_frames"
    cache_root.mkdir(parents=True, exist_ok=True)
    fp = _compute_file_fingerprint(str(valid))
    key = hashlib.sha256(f"{valid}:{fp}".encode("utf-8")).hexdigest()[:20]
    out_jpg = cache_root / f"tail_{key}.jpg"
    if out_jpg.is_file() and out_jpg.stat().st_size > 0:
        return out_jpg
    dummy_thumb = cache_root / f"head_{key}.jpg"
    _, ok_tail = await run_in_media_pool(_extract_video_thumbs_sync, valid, dummy_thumb, out_jpg)
    if not ok_tail:
        raise MediaGenError("无法从该视频提取尾帧画面，请确认视频文件完整")
    return out_jpg


async def _upload_minimax_ref_file(
    client: httpx.AsyncClient,
    root_url: str,
    headers: dict[str, str],
    local_path: str,
    *,
    cfg: RemixSettings,
    secrets: list[str],
) -> str:
    """将本地视频/音频参考素材上传至 MiniMax Files API 获取 file_id 或临时 URL。"""
    valid = validate_local_media_path(
        local_path,
        allowed_exts=VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS,
        label="多模态参考文件",
        cfg=cfg,
    )
    upload_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    raw_bytes = valid.read_bytes()
    if len(raw_bytes) > 64 * 1024 * 1024:
        raise MediaGenError(f"参考文件「{valid.name}」超过 64 MB，请先裁剪或压缩后再上传")
    resp = await client.post(
        f"{root_url}/v1/files/upload",
        headers=upload_headers,
        data={"purpose": "video_generation"},
        files={"file": (valid.name, raw_bytes)},
    )
    body = _safe_json_loads(resp.text, {})
    if resp.status_code >= 400:
        raise MediaGenError(f"上传参考素材至 MiniMax 失败：{_extract_error_msg(body, resp.text, secrets)}")
    f_obj = body.get("file") if isinstance(body.get("file"), dict) else body
    dl_url = str(f_obj.get("download_url") or f_obj.get("url") or "").strip()
    file_id = str(f_obj.get("file_id") or f_obj.get("id") or "").strip()
    if dl_url:
        return dl_url
    if file_id:
        # 通过 retrieve 拿临时签名链接，避免直接传 file_id 不兼容
        try:
            r2 = await client.get(
                f"{root_url}/v1/files/retrieve",
                headers=upload_headers,
                params={"file_id": file_id},
            )
            b2 = _safe_json_loads(r2.text, {})
            u2 = str(((b2.get("file") or {}) if isinstance(b2.get("file"), dict) else b2).get("download_url") or "").strip()
            if u2:
                return u2
        except Exception:
            pass
        return file_id
    raise MediaGenError("MiniMax 文件上传成功但未返回有效文件标识")


# ─────────────────── 渠道连通性测试（零生视频扣费） ───────────────────

async def test_mediagen_channel(
    channel: MediaGenChannel,
) -> dict[str, Any]:
    """安全探测 AI 生图/生视频渠道密钥与网络连通性（绝不发起扣费生片任务）。"""
    t0 = time.monotonic()
    headers, secrets = _build_auth_headers(channel)
    base = channel.base_url.rstrip("/")

    try:
        async with httpx.AsyncClient(**_httpx_client_kwargs(channel, timeout=25.0)) as client:
            if channel.provider_type == "volcengine_jimeng":
                probe_req_key = channel.default_video_model or "jimeng_t2v_v30"
                resp, body = await _post_volcengine_cv(
                    client,
                    channel,
                    action="CVSync2AsyncGetResult",
                    body_dict={"req_key": probe_req_key, "task_id": "0"},
                )
                lat = int((time.monotonic() - t0) * 1000)
                rm = body.get("ResponseMetadata") if isinstance(body.get("ResponseMetadata"), dict) else {}
                rm_err = rm.get("Error") if isinstance(rm.get("Error"), dict) else {}
                err_code = str(rm_err.get("Code") or "")
                if err_code in {"SignatureDoesNotMatch", "InvalidAccessKey", "AccessDenied", "Unauthorized"} or (
                    resp.status_code == 401 and not body.get("code")
                ):
                    return {
                        "ok": False,
                        "latency_ms": lat,
                        "error": f"火山视觉 V4 鉴权失败（{err_code or resp.status_code}）：{redact(str(rm_err.get('Message') or body.get('message') or resp.text[:160]), secrets)}",
                    }
                if body.get("code") == 50401:
                    return {
                        "ok": True,
                        "latency_ms": lat,
                        "message": f"火山视觉 V4 签名校验已通过（查询占位 task 返回 50401 属正常；若提交生片也报 50401 请确认控制台已开通正式调用或有可用试用额度）",
                    }
                if resp.status_code < 500:
                    return {
                        "ok": True,
                        "latency_ms": lat,
                        "message": f"火山智能视觉 · 即梦 AI V4 签名鉴权通过（当前模型 {probe_req_key}）",
                    }
                return {"ok": False, "latency_ms": lat, "error": _extract_error_msg(body, resp.text, secrets)}

            if channel.provider_type == "volcengine_ark":
                url = f"{base}/models"
                resp = await client.get(url, headers=headers)
                lat = int((time.monotonic() - t0) * 1000)
                if resp.status_code == 200:
                    data = _safe_json_loads(resp.text, {})
                    models = data.get("data") if isinstance(data.get("data"), list) else []
                    return {
                        "ok": True,
                        "latency_ms": lat,
                        "message": f"火山方舟 Ark 鉴权与网络连通正常（检测到 {len(models)} 个可用模型）",
                    }
                if resp.status_code in (401, 403):
                    return {"ok": False, "latency_ms": lat, "error": "API Key 鉴权失败（401/403），请核对方舟 API Key"}
                # 部分 Ark 账号 /models 返回 404 但任务端点可用，做只读查询探测
                r2 = await client.get(f"{base}/contents/generations/tasks/cgt-probe-check", headers=headers)
                if r2.status_code in (200, 400, 404):
                    return {"ok": True, "latency_ms": int((time.monotonic() - t0) * 1000), "message": "火山方舟 Ark 接口连通与鉴权校验通过"}
                return {"ok": False, "latency_ms": lat, "error": _extract_error_msg(_safe_json_loads(r2.text, {}), r2.text, secrets)}

            if channel.provider_type == "kling":
                url = f"{base}/v1/videos/text2video"
                resp = await client.get(url, headers=headers, params={"pageNum": 1, "pageSize": 1})
                lat = int((time.monotonic() - t0) * 1000)
                body = _safe_json_loads(resp.text, {})
                if resp.status_code == 200 and (body.get("code") in (0, None)):
                    auth_hint = "AK/SK JWT 签名" if (channel.api_key and channel.secret_key) else "Bearer 令牌"
                    return {"ok": True, "latency_ms": lat, "message": f"可灵 Kling 接口连通正常（{auth_hint}通过）"}
                if resp.status_code in (401, 403) or body.get("code") in (1000, 1001, 1002, 1003, 1004):
                    return {"ok": False, "latency_ms": lat, "error": f"可灵鉴权失败：{_extract_error_msg(body, resp.text, secrets)}"}
                return {"ok": False, "latency_ms": lat, "error": _extract_error_msg(body, resp.text, secrets)}

            if channel.provider_type == "minimax_h3":
                root = _strip_version_root(base)
                resp = await client.get(
                    f"{root}/v1/query/video_generation",
                    headers=headers,
                    params={"task_id": "0"},
                )
                lat = int((time.monotonic() - t0) * 1000)
                body = _safe_json_loads(resp.text, {})
                bresp = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
                sc = bresp.get("status_code")
                if resp.status_code in (401, 403) or sc in (1004, 2049):
                    return {"ok": False, "latency_ms": lat, "error": f"MiniMax API Key 无效：{_extract_error_msg(body, resp.text, secrets)}"}
                if resp.status_code < 500:
                    return {"ok": True, "latency_ms": lat, "message": "MiniMax 海螺视频接口连通与鉴权校验通过"}
                return {"ok": False, "latency_ms": lat, "error": _extract_error_msg(body, resp.text, secrets)}

            # openai_compatible 聚合中转
            v1_root = _ensure_v1_root(base)
            resp = await client.get(f"{v1_root}/models", headers=headers)
            lat = int((time.monotonic() - t0) * 1000)
            if resp.status_code == 200:
                body = _safe_json_loads(resp.text, {})
                models = body.get("data") if isinstance(body.get("data"), list) else []
                video_hits = [
                    str(m.get("id") or "")
                    for m in models
                    if isinstance(m, dict)
                    and re.search(r"video|seedance|kling|hailuo|minimax|h3|sora|veo|wan|jimeng|vidu|runway|luma", str(m.get("id") or ""), re.I)
                ]
                hint = f"，含 {len(video_hits)} 个视频模型（如 {', '.join(video_hits[:3])}）" if video_hits else ""
                return {"ok": True, "latency_ms": lat, "message": f"聚合中转连通正常（共 {len(models)} 个模型{hint}）", "video_models": video_hits[:30]}
            if resp.status_code in (401, 403):
                return {"ok": False, "latency_ms": lat, "error": "中转 API Key 鉴权失败（401/403）"}
            return {"ok": False, "latency_ms": lat, "error": f"HTTP {resp.status_code}: {_extract_error_msg(_safe_json_loads(resp.text, {}), resp.text, secrets)}"}
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error": redact(str(exc) or exc.__class__.__name__, secrets),
        }


# ─────────────────── 各厂商提交 & 轮询适配器 ───────────────────

async def _submit_provider_task(
    client: httpx.AsyncClient,
    ch: MediaGenChannel,
    *,
    kind: Literal["video", "image"],
    model: str,
    prompt: str,
    negative_prompt: str,
    aspect_ratio: str,
    duration_sec: int,
    resolution: str,
    generate_audio: bool,
    ref_inputs: list[dict[str, Any]],
    cfg: RemixSettings,
) -> dict[str, Any]:
    """向对应厂商或聚合网关提交任务，返回 {upstream_task_id, poll_url, immediate_url, immediate_b64, extra}。"""
    headers, secrets = _build_auth_headers(ch)
    base = ch.base_url.rstrip("/")

    first_frame_item = next((r for r in ref_inputs if r.get("role") == "first_frame"), None)
    last_frame_item = next((r for r in ref_inputs if r.get("role") == "last_frame"), None)
    image_refs = [r for r in ref_inputs if r.get("role") in ("image_ref", "subject_ref")]
    video_refs = [r for r in ref_inputs if r.get("role") == "video_ref"]
    audio_refs = [r for r in ref_inputs if r.get("role") == "audio_ref"]
    if not first_frame_item and image_refs and ch.provider_type in ("kling", "volcengine_jimeng"):
        first_frame_item = image_refs[0]

    # ════════ 0. 火山引擎智能视觉 · 即梦 AI 官方 (visual.volcengineapi.com, AK/SK V4 签名) ════════
    if ch.provider_type == "volcengine_jimeng":
        if kind == "image":
            eff_req_key = (model or ch.default_image_model or "jimeng_t2i_v30").strip()
            if not eff_req_key.lower().startswith("jimeng_"):
                eff_req_key = (ch.default_image_model or "jimeng_t2i_v30").strip() or "jimeng_t2i_v30"
            dim_map = {
                "9:16": (1080, 1920),
                "16:9": (1920, 1080),
                "3:4": (1152, 1536),
                "4:5": (1152, 1440),
                "1:1": (1328, 1328),
            }
            w_img, h_img = dim_map.get(aspect_ratio or "9:16", (1080, 1920))
            payload: dict[str, Any] = {
                "req_key": eff_req_key,
                "prompt": prompt[:800],
                "width": w_img,
                "height": h_img,
                "use_pre_llm": True,
                "seed": -1,
            }
            # 即梦 4.0 / 图生图变体支持传参考图锁定角色/产品外貌；纯 3.0 文生图依赖融合后的 prompt_dna，不强传多余字段
            if any(k in eff_req_key.lower() for k in ("i2i", "v40", "v4")):
                ref_list = [x for x in ([first_frame_item] + image_refs) if x][:4]
                img_b64s: list[str] = []
                img_urls_in: list[str] = []
                for item in ref_list:
                    u_str = str(item.get("url") or "").strip()
                    if u_str.startswith(("http://", "https://")):
                        img_urls_in.append(u_str)
                    else:
                        v = _prepare_ref_image_value(item, cfg=cfg, raw_base64_only=True)
                        if v:
                            img_b64s.append(v)
                if img_b64s:
                    payload["binary_data_base64"] = img_b64s
                elif img_urls_in:
                    payload["image_urls"] = img_urls_in
            resp, body = await _post_volcengine_cv(client, ch, action="CVSync2AsyncSubmitTask", body_dict=payload)
            if resp.status_code >= 400 or body.get("code") not in (10000, 0, None):
                raise MediaGenError(f"即梦视觉生图提交失败：{_extract_error_msg(body, resp.text, secrets)}")
            tid = _extract_task_id(body)
            if not tid:
                raise MediaGenError(f"即梦视觉生图未返回 task_id：{_extract_error_msg(body, resp.text, secrets)}")
            return {
                "upstream_task_id": tid,
                "poll_url": f"volc_cv::{base}::{eff_req_key}",
                "immediate_url": "",
                "immediate_b64": "",
                "extra": {"req_key": eff_req_key},
            }

        eff_req_key = _resolve_jimeng_video_req_key(
            model or ch.default_video_model or "jimeng_t2v_v30",
            has_first_frame=bool(first_frame_item),
            has_last_frame=bool(last_frame_item),
            resolution=resolution,
        )
        eff_frames = 241 if int(duration_sec or 5) >= 8 else 121
        payload: dict[str, Any] = {
            "req_key": eff_req_key,
            "prompt": prompt[:800],
            "frames": eff_frames,
            "seed": -1,
        }
        b64_list: list[str] = []
        url_list: list[str] = []
        for item in [x for x in (first_frame_item, last_frame_item) if x]:
            u_str = str(item.get("url") or "").strip()
            if u_str.startswith(("http://", "https://")):
                url_list.append(u_str)
            else:
                val = _prepare_ref_image_value(item, cfg=cfg, raw_base64_only=True)
                if val:
                    b64_list.append(val)
        if b64_list:
            payload["binary_data_base64"] = b64_list
        elif url_list:
            payload["image_urls"] = url_list
        # 即梦纯 I2V (jimeng_i2v_*) 输出比例由参考图决定，仅 T2V / TI2V Pro 需要显式传 aspect_ratio
        if (not b64_list and not url_list) or ("t2v" in eff_req_key.lower()) or ("ti2v" in eff_req_key.lower()):
            payload["aspect_ratio"] = aspect_ratio or "9:16"

        resp, body = await _post_volcengine_cv(client, ch, action="CVSync2AsyncSubmitTask", body_dict=payload)
        if resp.status_code >= 400 or body.get("code") not in (10000, 0, None):
            raise MediaGenError(f"即梦视觉视频提交失败：{_extract_error_msg(body, resp.text, secrets)}")
        tid = _extract_task_id(body)
        if not tid:
            raise MediaGenError(f"即梦视觉视频未返回 task_id：{_extract_error_msg(body, resp.text, secrets)}")
        return {
            "upstream_task_id": tid,
            "poll_url": f"volc_cv::{base}::{eff_req_key}",
            "immediate_url": "",
            "immediate_b64": "",
            "extra": {"req_key": eff_req_key},
        }

    # ════════ 1. 即梦 / 火山方舟 Seedance & Seedream ════════
    if ch.provider_type == "volcengine_ark":
        if kind == "image":
            payload: dict[str, Any] = {
                "model": model or ch.default_image_model or "doubao-seedream-4-5-251128",
                "prompt": prompt,
                "size": _IMAGE_SIZE_BY_ASPECT.get(aspect_ratio, "1440x2560"),
                "response_format": "url",
                "watermark": False,
            }
            ref_pool = [x for x in ([first_frame_item] + image_refs) if x][:4]
            ref_vals = [v for v in (_prepare_ref_image_value(it, cfg=cfg) for it in ref_pool) if v]
            if len(ref_vals) == 1:
                payload["image"] = ref_vals[0]
            elif len(ref_vals) > 1:
                # Seedream 4.0/4.5 支持多图融合参考（如角色定妆图 + 固定场景图）
                payload["image"] = ref_vals
            resp = await client.post(f"{base}/images/generations", headers=headers, json=payload)
            body = _safe_json_loads(resp.text, {})
            if resp.status_code >= 400:
                raise MediaGenError(f"即梦/Seedream 生图失败：{_extract_error_msg(body, resp.text, secrets)}")
            img_url, img_b64 = _extract_recursive_media_urls(body, kind="image")
            if not (img_url or img_b64):
                raise MediaGenError("即梦/Seedream 未返回有效图片地址")
            return {"upstream_task_id": "", "poll_url": "", "immediate_url": img_url, "immediate_b64": img_b64, "extra": {}}

        content_blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if first_frame_item:
            val = _prepare_ref_image_value(first_frame_item, cfg=cfg)
            if val:
                blk: dict[str, Any] = {"type": "image_url", "image_url": {"url": val}}
                if last_frame_item or image_refs:
                    blk["role"] = "first_frame"
                content_blocks.append(blk)
        if last_frame_item:
            val = _prepare_ref_image_value(last_frame_item, cfg=cfg)
            if val:
                content_blocks.append({"type": "image_url", "image_url": {"url": val}, "role": "last_frame"})
        for ir in image_refs[:9]:
            val = _prepare_ref_image_value(ir, cfg=cfg)
            if val:
                content_blocks.append({"type": "image_url", "image_url": {"url": val}, "role": "reference_image"})
        for vr in video_refs[:3]:
            v_url = str(vr.get("url") or "").strip()
            if v_url.startswith(("http://", "https://")):
                content_blocks.append({"type": "video_url", "video_url": {"url": v_url}})
        for ar in audio_refs[:3]:
            a_url = str(ar.get("url") or "").strip()
            if a_url.startswith(("http://", "https://")):
                content_blocks.append({"type": "audio_url", "audio_url": {"url": a_url}})

        payload = {
            "model": model or ch.default_video_model or "doubao-seedance-2-0-260128",
            "content": content_blocks,
            "ratio": aspect_ratio or "9:16",
            "duration": max(4, min(30, int(duration_sec or 5))),
            "watermark": False,
        }
        if resolution:
            payload["resolution"] = resolution
        if generate_audio:
            payload["generate_audio"] = True

        resp = await client.post(f"{base}/contents/generations/tasks", headers=headers, json=payload)
        body = _safe_json_loads(resp.text, {})
        if resp.status_code >= 400:
            raise MediaGenError(f"即梦/Seedance 提交失败：{_extract_error_msg(body, resp.text, secrets)}")
        tid = _extract_task_id(body)
        if not tid:
            raise MediaGenError(f"即梦/Seedance 未返回任务 ID：{_extract_error_msg(body, resp.text, secrets)}")
        return {
            "upstream_task_id": tid,
            "poll_url": f"{base}/contents/generations/tasks/{tid}",
            "immediate_url": "",
            "immediate_b64": "",
            "extra": {"provider_mode": "ark"},
        }

    # ════════ 2. 可灵 Kling AI 官方 ════════
    if ch.provider_type == "kling":
        if kind == "image":
            payload = {
                "model_name": model or ch.default_image_model or "kling-v2",
                "prompt": prompt,
                "aspect_ratio": aspect_ratio or "9:16",
                "n": 1,
            }
            if negative_prompt:
                payload["negative_prompt"] = negative_prompt
            ref_img_item = first_frame_item or (image_refs[0] if image_refs else None)
            if ref_img_item:
                val = _prepare_ref_image_value(ref_img_item, cfg=cfg, raw_base64_only=True)
                if val:
                    payload["image"] = val
                    if ref_img_item.get("role") in ("image_ref", "subject_ref"):
                        payload["image_reference"] = "subject"
            resp = await client.post(f"{base}/v1/images/generations", headers=headers, json=payload)
            body = _safe_json_loads(resp.text, {})
            if resp.status_code >= 400 or (body.get("code") not in (0, None)):
                raise MediaGenError(f"可灵生图提交失败：{_extract_error_msg(body, resp.text, secrets)}")
            tid = _extract_task_id(body)
            if not tid:
                raise MediaGenError("可灵生图未返回 task_id")
            return {
                "upstream_task_id": tid,
                "poll_url": f"{base}/v1/images/generations/{tid}",
                "immediate_url": "",
                "immediate_b64": "",
                "extra": {"endpoint": "images"},
            }

        has_img = bool(first_frame_item)
        endpoint = "image2video" if has_img else "text2video"
        eff_model = model or ch.default_video_model or "kling-v3"
        eff_dur = "10" if int(duration_sec or 5) >= 8 else "5"
        eff_mode = "pro" if str(resolution or "").lower() in ("pro", "1080p", "2k") else "std"
        payload = {
            "model_name": eff_model,
            "prompt": prompt,
            "mode": eff_mode,
            "duration": eff_dur,
            "cfg_scale": 0.5,
        }
        if negative_prompt:
            payload["negative_prompt"] = negative_prompt
        if not has_img:
            payload["aspect_ratio"] = aspect_ratio or "9:16"
        else:
            img_val = _prepare_ref_image_value(first_frame_item, cfg=cfg, raw_base64_only=True)
            if img_val:
                payload["image"] = img_val
            if last_frame_item:
                tail_val = _prepare_ref_image_value(last_frame_item, cfg=cfg, raw_base64_only=True)
                if tail_val:
                    payload["image_tail"] = tail_val
        if generate_audio and any(k in eff_model.lower() for k in ("v2-6", "v2.6", "v3")):
            payload["sound"] = "on"

        resp = await client.post(f"{base}/v1/videos/{endpoint}", headers=headers, json=payload)
        body = _safe_json_loads(resp.text, {})
        if resp.status_code >= 400 or (body.get("code") not in (0, None)):
            raise MediaGenError(f"可灵视频提交失败：{_extract_error_msg(body, resp.text, secrets)}")
        tid = _extract_task_id(body)
        if not tid:
            raise MediaGenError("可灵视频未返回 task_id")
        return {
            "upstream_task_id": tid,
            "poll_url": f"{base}/v1/videos/{endpoint}/{tid}",
            "immediate_url": "",
            "immediate_b64": "",
            "extra": {"endpoint": endpoint},
        }

    # ════════ 3. MiniMax 海螺视频 H3 (v2) & Hailuo (v1) ════════
    if ch.provider_type == "minimax_h3":
        root = _strip_version_root(base)
        if kind == "image":
            payload = {
                "model": model or ch.default_image_model or "image-01",
                "prompt": prompt,
                "aspect_ratio": aspect_ratio or "9:16",
                "response_format": "url",
                "n": 1,
            }
            ref_img_item = first_frame_item or (image_refs[0] if image_refs else None)
            if ref_img_item:
                val = _prepare_ref_image_value(ref_img_item, cfg=cfg)
                if val:
                    payload["subject_reference"] = [{"type": "character", "image_file": val}]
            resp = await client.post(f"{root}/v1/image_generation", headers=headers, json=payload)
            body = _safe_json_loads(resp.text, {})
            bresp = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
            if resp.status_code >= 400 or (bresp.get("status_code") not in (0, None)):
                raise MediaGenError(f"MiniMax 生图失败：{_extract_error_msg(body, resp.text, secrets)}")
            img_url, img_b64 = _extract_recursive_media_urls(body, kind="image")
            if not (img_url or img_b64):
                img_urls = ((body.get("data") or {}) if isinstance(body.get("data"), dict) else {}).get("image_urls")
                if isinstance(img_urls, list) and img_urls:
                    img_url = str(img_urls[0])
            if not (img_url or img_b64):
                raise MediaGenError("MiniMax 生图未返回有效图片链接")
            return {"upstream_task_id": "", "poll_url": "", "immediate_url": img_url, "immediate_b64": img_b64, "extra": {}}

        eff_model = model or ch.default_video_model or "MiniMax-H3"
        use_v2 = (ch.api_variant == "v2") or (ch.api_variant != "v1" and "h3" in eff_model.lower())

        if use_v2:
            content_blocks = [{"type": "text", "text": prompt}]
            if first_frame_item:
                val = _prepare_ref_image_value(first_frame_item, cfg=cfg)
                if val:
                    content_blocks.append({"type": "image_url", "image_url": {"url": val}, "role": "first_frame"})
            if last_frame_item:
                val = _prepare_ref_image_value(last_frame_item, cfg=cfg)
                if val:
                    content_blocks.append({"type": "image_url", "image_url": {"url": val}, "role": "last_frame"})
            for ir in image_refs[:9]:
                val = _prepare_ref_image_value(ir, cfg=cfg)
                if val:
                    content_blocks.append({"type": "image_url", "image_url": {"url": val}})
            for vr in video_refs[:3]:
                v_url = str(vr.get("url") or "").strip()
                if not v_url and vr.get("path"):
                    v_url = await _upload_minimax_ref_file(client, root, headers, str(vr["path"]), cfg=cfg, secrets=secrets)
                if v_url:
                    content_blocks.append({"type": "video_url", "video_url": {"url": v_url}})
            for ar in audio_refs[:3]:
                a_url = str(ar.get("url") or "").strip()
                if not a_url and ar.get("path"):
                    a_url = await _upload_minimax_ref_file(client, root, headers, str(ar["path"]), cfg=cfg, secrets=secrets)
                if a_url:
                    content_blocks.append({"type": "audio_url", "audio_url": {"url": a_url}})

            eff_res = resolution.upper() if resolution else "768P"
            if eff_res not in ("768P", "2K", "1080P"):
                eff_res = "2K" if "2k" in eff_res.lower() else "768P"
            payload = {
                "model": eff_model,
                "content": content_blocks,
                "resolution": eff_res,
                "duration": max(4, min(15, int(duration_sec or 5))),
                "ratio": aspect_ratio or "9:16",
            }
            if generate_audio:
                payload["generate_audio"] = True

            resp = await client.post(f"{root}/v2/video_generation", headers=headers, json=payload)
            body = _safe_json_loads(resp.text, {})
            bresp = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
            if resp.status_code >= 400 or (bresp.get("status_code") not in (0, None)):
                raise MediaGenError(f"MiniMax H3 提交失败：{_extract_error_msg(body, resp.text, secrets)}")
            tid = _extract_task_id(body)
            if not tid:
                raise MediaGenError(f"MiniMax H3 未返回 task_id：{_extract_error_msg(body, resp.text, secrets)}")
            return {
                "upstream_task_id": tid,
                "poll_url": f"{root}/v2/query/video_generation?task_id={tid}",
                "immediate_url": "",
                "immediate_b64": "",
                "extra": {"root": root, "minimax_v2": True},
            }

        # MiniMax v1 (Hailuo 2.3 / 02 / T2V-01 / I2V-01)
        payload = {
            "model": eff_model,
            "prompt": prompt,
            "duration": 10 if int(duration_sec or 6) >= 8 else 6,
            "resolution": "1080P" if str(resolution or "").lower() in ("1080p", "2k", "pro") else "768P",
            "prompt_optimizer": True,
        }
        if first_frame_item:
            val = _prepare_ref_image_value(first_frame_item, cfg=cfg)
            if val:
                payload["first_frame_image"] = val
        if last_frame_item:
            val = _prepare_ref_image_value(last_frame_item, cfg=cfg)
            if val:
                payload["last_frame_image"] = val
        if image_refs:
            subj = []
            for ir in image_refs[:3]:
                val = _prepare_ref_image_value(ir, cfg=cfg)
                if val:
                    subj.append({"type": "character", "image": [val]})
            if subj:
                payload["subject_reference"] = subj

        resp = await client.post(f"{root}/v1/video_generation", headers=headers, json=payload)
        body = _safe_json_loads(resp.text, {})
        bresp = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
        if resp.status_code >= 400 or (bresp.get("status_code") not in (0, None)):
            raise MediaGenError(f"MiniMax 海螺提交失败：{_extract_error_msg(body, resp.text, secrets)}")
        tid = _extract_task_id(body)
        if not tid:
            raise MediaGenError("MiniMax 海螺未返回 task_id")
        return {
            "upstream_task_id": tid,
            "poll_url": f"{root}/v1/query/video_generation?task_id={tid}",
            "immediate_url": "",
            "immediate_b64": "",
            "extra": {"root": root, "minimax_v2": False},
        }

    # ════════ 4. 聚合中转 / OpenAI 兼容视频与生图网关 ════════
    v1_root = _ensure_v1_root(base)
    if kind == "image":
        payload = {
            "model": model or ch.default_image_model or "gpt-image-1",
            "prompt": prompt,
            "size": _IMAGE_SIZE_OPENAI.get(aspect_ratio, "1024x1536"),
            "n": 1,
        }
        ref_img_item = first_frame_item or (image_refs[0] if image_refs else None)
        if ref_img_item:
            val = _prepare_ref_image_value(ref_img_item, cfg=cfg)
            if val:
                payload["image"] = val
        resp = await client.post(f"{v1_root}/images/generations", headers=headers, json=payload)
        body = _safe_json_loads(resp.text, {})
        if resp.status_code >= 400:
            raise MediaGenError(f"聚合网关生图失败：{_extract_error_msg(body, resp.text, secrets)}")
        img_url, img_b64 = _extract_recursive_media_urls(body, kind="image")
        tid = _extract_task_id(body)
        if img_url or img_b64:
            return {"upstream_task_id": tid, "poll_url": "", "immediate_url": img_url, "immediate_b64": img_b64, "extra": {}}
        if tid:
            return {"upstream_task_id": tid, "poll_url": f"{v1_root}/images/generations/{tid}", "immediate_url": "", "immediate_b64": "", "extra": {}}
        raise MediaGenError("聚合网关生图未返回有效图片或任务 ID")

    # Video on OpenAI-compatible / New-API / DMXAPI / custom gateway
    payload = {
        "model": model or ch.default_video_model or "MiniMax-H3",
        "prompt": prompt,
        "aspect_ratio": aspect_ratio or "9:16",
        "ratio": aspect_ratio or "9:16",
        "duration": max(4, min(30, int(duration_sec or 5))),
    }
    if negative_prompt:
        payload["negative_prompt"] = negative_prompt
    if resolution:
        payload["resolution"] = resolution
    if generate_audio:
        payload["generate_audio"] = True
    if first_frame_item:
        val = _prepare_ref_image_value(first_frame_item, cfg=cfg)
        if val:
            payload["image"] = val
            payload["image_url"] = val
            payload["first_frame_image"] = val
    if last_frame_item:
        val = _prepare_ref_image_value(last_frame_item, cfg=cfg)
        if val:
            payload["last_frame_image"] = val
            payload["image_tail"] = val
    if image_refs:
        ref_vals = [v for v in (_prepare_ref_image_value(r, cfg=cfg) for r in image_refs[:6]) if v]
        if ref_vals:
            payload["reference_images"] = ref_vals
            if "image_url" not in payload:
                payload["image_url"] = ref_vals[0]

    variant = (ch.api_variant or "auto").strip().lower()
    if variant == "custom" and ch.submit_path:
        sp = ch.submit_path if ch.submit_path.startswith("/") else f"/{ch.submit_path}"
        submit_candidates = [(f"{base}{sp}", ch.poll_path or "")]
    elif variant == "openai_videos":
        submit_candidates = [(f"{v1_root}/videos", f"{v1_root}/videos/{{task_id}}")]
    elif variant == "videos_generations":
        submit_candidates = [(f"{v1_root}/videos/generations", f"{v1_root}/videos/generations/{{task_id}}")]
    else:
        submit_candidates = [
            (f"{v1_root}/videos/generations", f"{v1_root}/videos/generations/{{task_id}}"),
            (f"{v1_root}/videos", f"{v1_root}/videos/{{task_id}}"),
        ]

    last_err = ""
    for sub_url, poll_tpl in submit_candidates:
        resp = await client.post(sub_url, headers=headers, json=payload)
        body = _safe_json_loads(resp.text, {})
        if resp.status_code == 404 and len(submit_candidates) > 1:
            last_err = _extract_error_msg(body, resp.text, secrets)
            continue
        if resp.status_code >= 400:
            raise MediaGenError(f"聚合网关提交视频任务失败：{_extract_error_msg(body, resp.text, secrets)}")
        direct_url, direct_b64 = _extract_recursive_media_urls(body, kind="video")
        tid = _extract_task_id(body)
        if direct_url or direct_b64:
            return {"upstream_task_id": tid, "poll_url": "", "immediate_url": direct_url, "immediate_b64": direct_b64, "extra": {}}
        if not tid:
            raise MediaGenError(f"聚合网关未返回 task_id：{_extract_error_msg(body, resp.text, secrets)}")
        if poll_tpl:
            if poll_tpl.startswith("http"):
                p_url = poll_tpl.replace("{task_id}", tid)
            else:
                pp = poll_tpl if poll_tpl.startswith("/") else f"/{poll_tpl}"
                p_url = f"{base}{pp}".replace("{task_id}", tid)
        else:
            p_url = f"{sub_url.rstrip('/')}/{tid}"
        return {
            "upstream_task_id": tid,
            "poll_url": p_url,
            "immediate_url": "",
            "immediate_b64": "",
            "extra": {"v1_root": v1_root},
        }
    raise MediaGenError(f"聚合网关不支持默认视频生成端点，请在引擎设置自定义接口路径：{last_err}")


async def _poll_provider_once(
    client: httpx.AsyncClient,
    ch: MediaGenChannel,
    *,
    kind: Literal["video", "image"],
    upstream_task_id: str,
    poll_url: str,
) -> dict[str, Any]:
    """查询单次远端异步任务状态，返回 {status, progress_pct, media_url, media_b64, error}。"""
    headers, secrets = _build_auth_headers(ch)

    if ch.provider_type == "volcengine_jimeng" or poll_url.startswith("volc_cv::"):
        parts = poll_url.split("::", 2)
        eff_base = parts[1] if len(parts) >= 2 and parts[1] else ch.base_url
        eff_req_key = parts[2] if len(parts) >= 3 and parts[2] else (
            ch.default_image_model if kind == "image" else ch.default_video_model
        )
        poll_body: dict[str, Any] = {
            "req_key": eff_req_key,
            "task_id": upstream_task_id,
        }
        if kind == "image":
            poll_body["req_json"] = json.dumps({"return_url": True})
        resp, body = await _post_volcengine_cv(
            client,
            ch,
            action="CVSync2AsyncGetResult",
            body_dict=poll_body,
            base_override=eff_base,
        )
        if resp.status_code >= 400 or body.get("code") not in (10000, 0, None):
            return {
                "status": "failed",
                "progress_pct": None,
                "media_url": "",
                "media_b64": "",
                "error": _extract_error_msg(body, resp.text, secrets),
            }
        data_obj = body.get("data") if isinstance(body.get("data"), dict) else {}
        st_raw = str(data_obj.get("status") or "").strip().lower()
        if st_raw in {"in_queue", "generating", "queued", "processing", "running"}:
            return {"status": "running", "progress_pct": None, "media_url": "", "media_b64": "", "error": ""}
        if st_raw in {"not_found", "expired", "failed", "error"}:
            return {
                "status": "failed",
                "progress_pct": None,
                "media_url": "",
                "media_b64": "",
                "error": f"即梦任务状态异常：{st_raw} ({_extract_error_msg(body, resp.text, secrets)})",
            }
        if st_raw == "done":
            media_url, media_b64 = _extract_recursive_media_urls(data_obj, kind=kind)
            if not media_url and kind == "image":
                iu = data_obj.get("image_urls")
                if isinstance(iu, list) and iu:
                    media_url = str(iu[0])
            if not media_b64 and kind == "image":
                bd = data_obj.get("binary_data_base64")
                if isinstance(bd, list) and bd:
                    media_b64 = str(bd[0])
            if not (media_url or media_b64):
                return {
                    "status": "failed",
                    "progress_pct": 100.0,
                    "media_url": "",
                    "media_b64": "",
                    "error": "即梦任务已完成，但未返回成片链接（可能触发内容安全审核被拦截）",
                }
            return {
                "status": "succeeded",
                "progress_pct": 100.0,
                "media_url": media_url,
                "media_b64": media_b64,
                "error": "",
            }
        return {"status": "running", "progress_pct": None, "media_url": "", "media_b64": "", "error": ""}

    resp = await client.get(poll_url, headers=headers)
    # MiniMax H3 v2 兼容兜底：若 /v2/query/video_generation 返回 404 自动切 /v1/query/video_generation
    if resp.status_code == 404 and ch.provider_type == "minimax_h3" and "/v2/query/" in poll_url:
        alt_url = poll_url.replace("/v2/query/", "/v1/query/")
        resp = await client.get(alt_url, headers=headers)
    # 聚合中转 /videos/generations/{id} 返回 404 时尝试 /videos/{id}
    if resp.status_code == 404 and ch.provider_type == "openai_compatible" and "/videos/generations/" in poll_url:
        alt_url = poll_url.replace("/videos/generations/", "/videos/")
        resp = await client.get(alt_url, headers=headers)

    body = _safe_json_loads(resp.text, {})
    if resp.status_code >= 400:
        return {
            "status": "failed",
            "progress_pct": None,
            "media_url": "",
            "media_b64": "",
            "error": _extract_error_msg(body, resp.text, secrets),
        }

    # 检查 MiniMax / 可灵 业务错误码
    if ch.provider_type == "kling" and body.get("code") not in (0, None):
        return {
            "status": "failed",
            "progress_pct": None,
            "media_url": "",
            "media_b64": "",
            "error": _extract_error_msg(body, resp.text, secrets),
        }
    if ch.provider_type == "minimax_h3":
        bresp = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
        if bresp.get("status_code") not in (0, None):
            return {
                "status": "failed",
                "progress_pct": None,
                "media_url": "",
                "media_b64": "",
                "error": _extract_error_msg(body, resp.text, secrets),
            }

    st, pct, err = _extract_remote_status(body)
    if st == "failed":
        return {
            "status": "failed",
            "progress_pct": pct,
            "media_url": "",
            "media_b64": "",
            "error": redact(err or _extract_error_msg(body, resp.text, secrets), secrets),
        }
    if st != "succeeded":
        return {"status": "running", "progress_pct": pct, "media_url": "", "media_b64": "", "error": ""}

    media_url, media_b64 = _extract_recursive_media_urls(body, kind=kind)

    # MiniMax file_id 二次取下载链接
    if not media_url and ch.provider_type == "minimax_h3":
        fid = str(body.get("file_id") or ((body.get("data") or {}) if isinstance(body.get("data"), dict) else {}).get("file_id") or "").strip()
        if fid:
            root = _strip_version_root(ch.base_url)
            r_file = await client.get(f"{root}/v1/files/retrieve", headers=headers, params={"file_id": fid})
            b_file = _safe_json_loads(r_file.text, {})
            f_obj = b_file.get("file") if isinstance(b_file.get("file"), dict) else b_file
            media_url = str(f_obj.get("download_url") or f_obj.get("url") or "").strip()

    # OpenAI /v1/videos/{id}/content 二进制直下兜底
    if not media_url and not media_b64 and ch.provider_type == "openai_compatible" and kind == "video" and upstream_task_id:
        v1_root = _ensure_v1_root(ch.base_url)
        media_url = f"{v1_root}/videos/{upstream_task_id}/content"

    if not (media_url or media_b64):
        return {
            "status": "failed",
            "progress_pct": 100.0,
            "media_url": "",
            "media_b64": "",
            "error": "远端任务已标记成功，但响应中未找到成片下载链接",
        }
    return {
        "status": "succeeded",
        "progress_pct": 100.0,
        "media_url": media_url,
        "media_b64": media_b64,
        "error": "",
    }


async def _download_or_decode_media(
    client: httpx.AsyncClient,
    ch: MediaGenChannel,
    *,
    kind: Literal["video", "image"],
    media_url: str,
    media_b64: str,
    dest_dir: Path,
    stem: str,
) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    headers, secrets = _build_auth_headers(ch)

    if media_b64:
        clean_b64 = media_b64.split(",", 1)[-1]
        raw = base64.b64decode(clean_b64)
        ext = ".mp4" if kind == "video" else (".png" if raw[:4] == b"\x89PNG" else ".jpg")
        out_path = dest_dir / f"{stem}{ext}"
        out_path.write_bytes(raw)
        return out_path

    # CDN 直链通常不需要上游鉴权头，仅同域 /videos/{id}/content 附带 Authorization
    same_host = (urlsplit(media_url).hostname or "").lower() == (urlsplit(ch.base_url).hostname or "").lower()
    dl_headers = {"Authorization": headers["Authorization"]} if (same_host and "Authorization" in headers) else {}

    async with client.stream("GET", media_url, headers=dl_headers, timeout=httpx.Timeout(180.0, connect=20.0)) as resp:
        if resp.status_code >= 400:
            err_txt = (await resp.aread()).decode("utf-8", errors="ignore")[:240]
            raise MediaGenError(f"下载生成成片失败（HTTP {resp.status_code}）：{redact(err_txt, secrets)}")
        ct = (resp.headers.get("content-type") or "").lower()
        if kind == "video":
            ext = ".webm" if "webm" in ct else ".mp4"
        else:
            if "png" in ct:
                ext = ".png"
            elif "webp" in ct:
                ext = ".webp"
            else:
                ext = ".jpg"
        out_path = dest_dir / f"{stem}{ext}"
        tmp_path = out_path.with_suffix(ext + ".part")
        total_bytes = 0
        with tmp_path.open("wb") as fh:
            async for chunk in resp.aiter_bytes(1 << 18):
                total_bytes += len(chunk)
                if total_bytes > 512 * 1024 * 1024:
                    raise MediaGenError("生成媒体体积超过 512 MB 安全上限")
                fh.write(chunk)
        if total_bytes <= 0:
            tmp_path.unlink(missing_ok=True)
            raise MediaGenError("下载到的成片文件为空")
        tmp_path.replace(out_path)
        return out_path


# ─────────────────── 序列化、SSE 推送与重启恢复 ───────────────────

def serialize_gen_task(row: RemixGenTask) -> dict[str, Any]:
    out_ok = bool(row.output_path and Path(row.output_path).is_file())
    thumb_ok = bool(row.thumb_path and Path(row.thumb_path).is_file())
    tail_ok = bool(row.tail_frame_path and Path(row.tail_frame_path).is_file())
    ts = int((row.finished_at or row.updated_at or datetime.utcnow()).timestamp())
    return {
        "id": row.id,
        "project_id": row.project_id,
        "scene_id": row.scene_id,
        "node_id": row.node_id,
        "kind": row.kind,
        "provider_id": row.provider_id,
        "provider_type": row.provider_type,
        "model": row.model,
        "mode": row.mode,
        "prompt": row.prompt,
        "negative_prompt": row.negative_prompt,
        "aspect_ratio": row.aspect_ratio,
        "duration_sec": row.duration_sec,
        "resolution": row.resolution,
        "generate_audio": row.generate_audio,
        "ref_inputs": _safe_json_loads(row.ref_inputs_json, []),
        "upstream_task_id": row.upstream_task_id,
        "can_refresh_remote": bool(row.upstream_task_id and row.upstream_poll_url and row.status != "completed"),
        "status": row.status,
        "progress_pct": round(float(row.progress_pct or 0.0), 1),
        "stage_label": row.stage_label or "",
        "output_path": row.output_path if out_ok else "",
        "media_url": f"/api/remix/mediagen/tasks/{row.id}/media?t={ts}" if out_ok else "",
        "thumb_url": f"/api/remix/mediagen/tasks/{row.id}/thumb?t={ts}" if thumb_ok else (
            f"/api/remix/mediagen/tasks/{row.id}/media?t={ts}" if (out_ok and row.kind == "image") else ""
        ),
        "tail_frame_path": row.tail_frame_path if tail_ok else "",
        "tail_frame_url": f"/api/remix/mediagen/tasks/{row.id}/tail-frame?t={ts}" if tail_ok else "",
        "has_audio": bool(row.has_audio),
        "actual_duration_sec": round(float(row.actual_duration_sec or 0.0), 2),
        "width": int(row.width or 0),
        "height": int(row.height or 0),
        "cached": bool(row.cached),
        "error": row.error or "",
        "created_at": utc_iso(row.created_at),
        "started_at": utc_iso(row.started_at),
        "finished_at": utc_iso(row.finished_at),
        "updated_at": utc_iso(row.updated_at),
    }


def _emit_gen_sse(row: RemixGenTask) -> None:
    progress_hub.emit_event("remix_gen_updated", serialize_gen_task(row))


def _push_gen_progress(
    task_id: int,
    *,
    project_id: int,
    scene_id: str,
    node_id: str,
    title: str,
    status: str,
    phase_label: str,
    percent: float | None = None,
    error: str = "",
    immediate: bool = False,
) -> None:
    hub_status = (
        "running"
        if status in {"submitting", "running", "downloading"}
        else ("completed" if status == "completed" else ("canceled" if status == "canceled" else ("failed" if status == "failed" else "queued")))
    )
    progress_hub.upsert(
        f"remix_gen:{task_id}",
        category="remix_gen",
        title=title[:64],
        platform="all",
        status=hub_status,
        phase_label=phase_label[:80],
        determinate=percent is not None,
        percent=percent,
        error=error[:240],
        cancellable=hub_status in {"queued", "running"},
        extra={"gen_task_id": task_id, "project_id": project_id, "scene_id": scene_id, "node_id": node_id},
        immediate=immediate,
    )


def recover_interrupted_mediagen_tasks() -> int:
    """服务重启时将未完成 AI 生片任务安全标记为中断（保留 upstream_task_id，允许用户点「拉取远端结果」免重复计费）。"""
    now = datetime.utcnow()
    recovered = 0
    with get_session() as session:
        rows = session.exec(
            select(RemixGenTask).where(RemixGenTask.status.in_(tuple(ACTIVE_GEN_STATUSES)))
        ).all()
        for row in rows:
            row.status = "failed"
            row.error = (
                "服务重启已中断轮询；可点击「拉取远端结果」尝试回收已生成视频（不重复扣费）"
                if row.upstream_task_id
                else "服务重启已中断提交，请手动重试"
            )
            row.stage_label = "服务重启已中断"
            row.updated_at = now
            row.finished_at = now
            session.add(row)
            recovered += 1
        if recovered:
            session.commit()
    return recovered


# ─────────────────── AI 提示词优化器（分镜台词/拍摄提示 -> 电影级生片 Prompt） ───────────────────

async def optimize_mediagen_prompt(
    *,
    shot_guide: str = "",
    narration_text: str = "",
    role: str = "",
    style_hint: str = "",
    provider_type: str = "minimax_h3",
    kind: Literal["video", "image"] = "video",
    has_ref_image: bool = False,
    aspect_ratio: str = "9:16",
    duration_sec: int = 5,
    cfg: RemixSettings | None = None,
) -> dict[str, Any]:
    """借助共享对话模型将中文分镜说明/口播台词改写为高质感 AI 生视频/生图提示词（无模型时优雅本地回退）。"""
    cfg = cfg or get_remix_settings()
    base_desc = (shot_guide or "").strip() or (narration_text or "").strip() or (role or "主体特写镜头").strip()
    style_txt = (style_hint or "真实电影感自然光影、浅景深、高清 4K 质感、无任何文字水印").strip()

    def _local_fallback() -> dict[str, Any]:
        motion_hint = (
            "镜头平稳缓慢推近，主体自然连贯动作，光线流动自然，物理细节真实，画面干净无文字字幕"
            if kind == "video"
            else "构图平衡高级，自然电影布光，细节锐利清晰，画面干净无任何文字水印"
        )
        ref_hint = "严格保持参考图主体外观、服饰与场景一致性，" if has_ref_image else ""
        prompt = f"{ref_hint}{base_desc}。{style_txt}，{motion_hint}（{aspect_ratio} 画幅）。"
        return {"prompt": prompt[:900], "mode": "local_fallback"}

    route = resolve_runtime_director(cfg=cfg)
    if route is None:
        return _local_fallback()

    prov_name = (MEDIAGEN_PROVIDER_PRESETS.get(provider_type) or {}).get("label", provider_type)
    sys_prompt = (
        f"你是顶级 AI 视频与商业广告分镜提示词专家，精通 {prov_name} 的提示词语法。\n"
        f"请将用户的分镜意图改写为一段可直接提交给 AI {'视频' if kind == 'video' else '图像'}模型的精准中文提示词（120~260字）：\n"
        "1. 必须包含：主体与动作细节、景别与运镜方式（如缓推/环绕/特写微距）、光线氛围与色彩质感；\n"
        "2. 严禁在画面描述中出现屏幕字幕、花字、Logo 或水印要求；\n"
        f"3. {'用户提供了参考首帧/主体图，请重点描述动作演变、神态变化与运镜，避免重新发明与参考图冲突的外貌；' if has_ref_image else '请完整描述主体外貌、场景环境与动作；'}\n"
        "4. 直接输出纯提示词正文，不要加任何引号、解释或 Markdown 标题。"
    )
    user_prompt = (
        f"目标形态：{'短视频镜头 (' + str(duration_sec) + '秒)' if kind == 'video' else '静态关键帧画面'}，画幅：{aspect_ratio}\n"
        f"分镜角色：{role or '核心镜头'}\n"
        f"画面/跟拍说明：{shot_guide or '无'}\n"
        f"对应口播台词（仅作画面意境参考，不要把文字画进画面）：{narration_text or '无'}\n"
        f"期望视觉风格：{style_txt}"
    )
    try:
        raw, _ = await _invoke_director_llm(
            route,
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=0.65,
        )
        cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", (raw or "").strip()).strip().strip('"“”')
        if cleaned:
            return {"prompt": cleaned[:1000], "mode": "llm", "model": route.get("model", "")}
    except Exception:
        pass
    return _local_fallback()


# ─────────────────── 核心异步执行与结果入轨 ───────────────────

async def _finalize_downloaded_media(
    task_id: int,
    *,
    kind: Literal["video", "image"],
    out_path: Path,
    remote_url: str,
    auto_apply_scene: bool = False,
) -> RemixGenTask:
    thumb_path = out_path.with_name(f"{out_path.stem}_thumb.jpg")
    tail_path = out_path.with_name(f"{out_path.stem}_tail.jpg")
    has_audio = False
    actual_dur = 0.0
    width = 0
    height = 0
    saved_thumb = ""
    saved_tail = ""

    if kind == "video":
        try:
            info = await run_in_media_pool(probe_video_info, out_path)
            has_audio = bool(info.get("has_audio"))
            actual_dur = float(info.get("duration") or 0.0)
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
        except Exception:
            pass
        try:
            ok_head, ok_tail = await run_in_media_pool(_extract_video_thumbs_sync, out_path, thumb_path, tail_path)
            if ok_head:
                saved_thumb = str(thumb_path)
            if ok_tail:
                saved_tail = str(tail_path)
        except Exception:
            pass
    else:
        saved_thumb = str(out_path)
        saved_tail = str(out_path)
        try:
            with Image.open(out_path) as im:
                width, height = im.size
        except Exception:
            pass

    now = datetime.utcnow()
    with get_session() as session:
        row = session.get(RemixGenTask, task_id)
        if row is None:
            raise MediaGenError("生成任务记录已不存在")
        row.status = "completed"
        row.progress_pct = 100.0
        row.stage_label = "生成完成"
        row.output_path = str(out_path)
        row.thumb_path = saved_thumb
        row.tail_frame_path = saved_tail
        row.remote_url = redact(remote_url)[:1000]
        row.has_audio = has_audio
        row.actual_duration_sec = actual_dur
        row.width = width
        row.height = height
        row.error = ""
        row.finished_at = now
        row.updated_at = now
        session.add(row)
        session.commit()
        session.refresh(row)

    if auto_apply_scene and row.project_id and row.scene_id:
        try:
            apply_gentask_to_scene(
                project_id=row.project_id,
                scene_id=row.scene_id,
                task_id=int(row.id or 0),
                use_native_audio=bool(row.generate_audio and row.has_audio),
            )
        except Exception as exc:
            log.warning("自动将生成结果写入分镜失败 (task=%s): %r", task_id, exc)

    _emit_gen_sse(row)
    _push_gen_progress(
        int(row.id or task_id),
        project_id=row.project_id,
        scene_id=row.scene_id,
        node_id=row.node_id,
        title=f"AI {'生视频' if kind == 'video' else '生图'} · {row.model}",
        status="completed",
        phase_label="生成完成",
        percent=100.0,
        immediate=True,
    )
    return row


def cancel_mediagen_task(task_id: int) -> dict[str, Any]:
    _gen_cancel_flags.add(int(task_id))
    bg = _active_gen_tasks.get(int(task_id))
    if bg and not bg.done():
        bg.cancel()
    now = datetime.utcnow()
    with get_session() as session:
        row = session.get(RemixGenTask, int(task_id))
        if not row:
            raise ValueError("生成任务不存在")
        if row.status in ACTIVE_GEN_STATUSES:
            row.status = "canceled"
            row.stage_label = "已取消"
            row.error = "用户已取消任务"
            row.finished_at = now
            row.updated_at = now
            session.add(row)
            session.commit()
            session.refresh(row)
            _emit_gen_sse(row)
            _push_gen_progress(
                int(row.id or task_id),
                project_id=row.project_id,
                scene_id=row.scene_id,
                node_id=row.node_id,
                title=f"AI {'生视频' if row.kind == 'video' else '生图'} · {row.model}",
                status="canceled",
                phase_label="已取消",
                percent=row.progress_pct,
                immediate=True,
            )
        return serialize_gen_task(row)


async def enqueue_mediagen_task(
    *,
    project_id: int = 0,
    scene_id: str = "",
    node_id: str = "",
    kind: Literal["video", "image"] = "video",
    channel_id: str = "",
    model: str = "",
    prompt: str = "",
    negative_prompt: str = "",
    aspect_ratio: str = "9:16",
    duration_sec: int = 5,
    resolution: str = "",
    generate_audio: bool = False,
    ref_inputs: list[dict[str, Any]] | None = None,
    force_regenerate: bool = False,
    auto_apply_scene: bool = False,
    cfg: RemixSettings | None = None,
) -> dict[str, Any]:
    """创建并异步调度一条 AI 生图 / 生视频任务（命中内容寻址缓存时 0 费用秒返回）。"""
    cfg = cfg or get_remix_settings()
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("请填写画面生成提示词（Prompt）")

    ch = resolve_runtime_mediagen_channel(channel_id, kind=kind, cfg=cfg)
    eff_model = (model or (ch.default_image_model if kind == "image" else ch.default_video_model) or "").strip()
    if not eff_model:
        raise ValueError(f"渠道「{ch.name}」未指定模型名称")
    eff_res = (resolution or ch.default_resolution or "").strip()
    eff_dur = max(4, min(30, int(duration_sec or ch.default_duration or 5)))
    eff_audio = bool(generate_audio) if kind == "video" else False

    # 校验并规范化参考输入列表
    clean_refs: list[dict[str, Any]] = []
    for item in (ref_inputs or [])[:12]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "image_ref").strip()
        if role not in {"first_frame", "last_frame", "image_ref", "subject_ref", "video_ref", "audio_ref"}:
            role = "image_ref"
        p_str = str(item.get("path") or "").strip()
        u_str = str(item.get("url") or "").strip()
        if p_str:
            allowed = VIDEO_EXTS if role == "video_ref" else (AUDIO_EXTS if role == "audio_ref" else IMAGE_EXTS)
            vp = validate_local_media_path(p_str, allowed_exts=allowed, label="参考素材", cfg=cfg)
            clean_refs.append({"role": role, "path": str(vp), "name": vp.name})
        elif u_str.startswith(("http://", "https://")):
            clean_refs.append({"role": role, "url": u_str, "name": Path(urlsplit(u_str).path).name or "ref"})

    # 推断生成模式标签
    roles = {r["role"] for r in clean_refs}
    if kind == "image":
        eff_mode = "i2i" if clean_refs else "t2i"
    elif "video_ref" in roles or "audio_ref" in roles or len(clean_refs) >= 3:
        eff_mode = "multimodal_ref"
    elif "first_frame" in roles and "last_frame" in roles:
        eff_mode = "first_last_frame"
    elif "first_frame" in roles or "image_ref" in roles or "subject_ref" in roles:
        eff_mode = "i2v"
    else:
        eff_mode = "t2v"

    cache_key = compute_mediagen_cache_key(
        channel=ch,
        kind=kind,
        model=eff_model,
        mode=eff_mode,
        prompt=clean_prompt,
        negative_prompt=negative_prompt,
        aspect_ratio=aspect_ratio,
        duration_sec=eff_dur,
        resolution=eff_res,
        generate_audio=eff_audio,
        ref_inputs=clean_refs,
    )

    # 1) 缓存命中（避免相同参数重复扣费；抽卡重生成传 force_regenerate=True 即可绕过）
    if not force_regenerate:
        with get_session() as session:
            hit = session.exec(
                select(RemixGenTask)
                .where(
                    RemixGenTask.cache_key == cache_key,
                    RemixGenTask.status == "completed",
                )
                .order_by(RemixGenTask.id.desc())
                .limit(1)
            ).first()
            if hit and hit.output_path and Path(hit.output_path).is_file():
                now = datetime.utcnow()
                cloned = RemixGenTask(
                    project_id=int(project_id or 0),
                    scene_id=scene_id,
                    node_id=node_id,
                    kind=kind,
                    provider_id=ch.id,
                    provider_type=ch.provider_type,
                    model=eff_model,
                    mode=eff_mode,
                    prompt=clean_prompt,
                    negative_prompt=negative_prompt,
                    aspect_ratio=aspect_ratio,
                    duration_sec=eff_dur,
                    resolution=eff_res,
                    generate_audio=eff_audio,
                    ref_inputs_json=json.dumps(clean_refs, ensure_ascii=False),
                    cache_key=cache_key,
                    upstream_task_id=hit.upstream_task_id,
                    status="completed",
                    progress_pct=100.0,
                    stage_label="命中本地缓存（0 费用复用）",
                    output_path=hit.output_path,
                    thumb_path=hit.thumb_path,
                    tail_frame_path=hit.tail_frame_path,
                    has_audio=hit.has_audio,
                    actual_duration_sec=hit.actual_duration_sec,
                    width=hit.width,
                    height=hit.height,
                    cached=True,
                    started_at=now,
                    finished_at=now,
                    updated_at=now,
                )
                session.add(cloned)
                session.commit()
                session.refresh(cloned)
                if auto_apply_scene and cloned.project_id and cloned.scene_id:
                    apply_gentask_to_scene(
                        project_id=cloned.project_id,
                        scene_id=cloned.scene_id,
                        task_id=int(cloned.id or 0),
                        use_native_audio=bool(cloned.generate_audio and cloned.has_audio),
                    )
                _emit_gen_sse(cloned)
                return serialize_gen_task(cloned)

    now = datetime.utcnow()
    row = RemixGenTask(
        project_id=int(project_id or 0),
        scene_id=scene_id,
        node_id=node_id,
        kind=kind,
        provider_id=ch.id,
        provider_type=ch.provider_type,
        model=eff_model,
        mode=eff_mode,
        prompt=clean_prompt,
        negative_prompt=negative_prompt,
        aspect_ratio=aspect_ratio,
        duration_sec=eff_dur,
        resolution=eff_res,
        generate_audio=eff_audio,
        ref_inputs_json=json.dumps(clean_refs, ensure_ascii=False),
        cache_key=cache_key,
        status="queued",
        progress_pct=4.0,
        stage_label=f"排队提交至 {ch.name}…",
        created_at=now,
        updated_at=now,
    )
    with get_session() as session:
        session.add(row)
        session.commit()
        session.refresh(row)
    tid = int(row.id or 0)
    _emit_gen_sse(row)
    _push_gen_progress(
        tid,
        project_id=row.project_id,
        scene_id=scene_id,
        node_id=node_id,
        title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
        status="queued",
        phase_label=f"排队提交至 {ch.name}…",
        percent=4.0,
        immediate=True,
    )
    progress_hub.register_cancel(f"remix_gen:{tid}", lambda _id=tid: cancel_mediagen_task(_id))

    async def _runner() -> None:
        secrets = _channel_secrets(ch)
        out_root = Path(cfg.output_dir).expanduser().resolve() / "generated" / ch.provider_type
        stem = f"{cache_key[:12]}_{tid}_{uuid.uuid4().hex[:6]}"
        try:
            async with _GEN_SEM:
                if tid in _gen_cancel_flags:
                    raise MediaGenCanceledError("用户已取消任务")

                def _update_row(status: str, pct: float, label: str, **extra_fields: Any) -> RemixGenTask:
                    with get_session() as s:
                        r = s.get(RemixGenTask, tid)
                        if r is None:
                            raise MediaGenError("任务记录已删除")
                        r.status = status
                        r.progress_pct = pct
                        r.stage_label = label
                        r.updated_at = datetime.utcnow()
                        if status == "submitting" and r.started_at is None:
                            r.started_at = datetime.utcnow()
                        for k, v in extra_fields.items():
                            setattr(r, k, v)
                        s.add(r)
                        s.commit()
                        s.refresh(r)
                        _emit_gen_sse(r)
                        return r

                _update_row("submitting", 10.0, f"正在提交至 {ch.name} ({eff_model})…")
                _push_gen_progress(
                    tid, project_id=row.project_id, scene_id=scene_id, node_id=node_id,
                    title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
                    status="submitting", phase_label=f"正在提交至 {ch.name}…", percent=10.0,
                )

                async with httpx.AsyncClient(**_httpx_client_kwargs(ch, timeout=90.0)) as client:
                    sub = await _submit_provider_task(
                        client,
                        ch,
                        kind=kind,
                        model=eff_model,
                        prompt=clean_prompt,
                        negative_prompt=negative_prompt,
                        aspect_ratio=aspect_ratio,
                        duration_sec=eff_dur,
                        resolution=eff_res,
                        generate_audio=eff_audio,
                        ref_inputs=clean_refs,
                        cfg=cfg,
                    )
                    up_id = str(sub.get("upstream_task_id") or "")
                    poll_url = str(sub.get("poll_url") or "")
                    media_url = str(sub.get("immediate_url") or "")
                    media_b64 = str(sub.get("immediate_b64") or "")

                    if up_id or poll_url:
                        _update_row(
                            "running",
                            18.0,
                            f"{ch.name} 正在云端生成（任务 {up_id[:16]}）…",
                            upstream_task_id=up_id,
                            upstream_poll_url=poll_url,
                        )

                    if not (media_url or media_b64):
                        deadline = time.monotonic() + max(60, int(ch.timeout_seconds or 360))
                        poll_step = 0
                        while True:
                            if tid in _gen_cancel_flags:
                                raise MediaGenCanceledError("用户已取消任务")
                            if time.monotonic() > deadline:
                                raise MediaGenError(f"云端生成超时（>{ch.timeout_seconds}s），可稍后点击「拉取远端结果」免扣费回收")
                            await asyncio.sleep(3.0 if poll_step < 4 else 5.0)
                            poll_step += 1
                            if tid in _gen_cancel_flags:
                                raise MediaGenCanceledError("用户已取消任务")
                            pr = await _poll_provider_once(
                                client,
                                ch,
                                kind=kind,
                                upstream_task_id=up_id,
                                poll_url=poll_url,
                            )
                            if pr["status"] == "failed":
                                raise MediaGenError(pr["error"] or "云端生成失败")
                            if pr["status"] == "succeeded":
                                media_url = pr["media_url"]
                                media_b64 = pr["media_b64"]
                                break
                            est_pct = pr["progress_pct"] if pr["progress_pct"] is not None else min(86.0, 20.0 + poll_step * 4.2)
                            lbl = f"{ch.name} 生成中（已等待 {poll_step * 4}s）…"
                            _update_row("running", round(est_pct, 1), lbl)
                            _push_gen_progress(
                                tid, project_id=row.project_id, scene_id=scene_id, node_id=node_id,
                                title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
                                status="running", phase_label=lbl, percent=round(est_pct, 1),
                            )

                    _update_row("downloading", 90.0, "正在下载生成成片到本地并抽取尾帧…")
                    _push_gen_progress(
                        tid, project_id=row.project_id, scene_id=scene_id, node_id=node_id,
                        title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
                        status="downloading", phase_label="正在下载成片至本地…", percent=90.0,
                    )
                    out_path = await _download_or_decode_media(
                        client,
                        ch,
                        kind=kind,
                        media_url=media_url,
                        media_b64=media_b64,
                        dest_dir=out_root,
                        stem=stem,
                    )
                    await _finalize_downloaded_media(
                        tid,
                        kind=kind,
                        out_path=out_path,
                        remote_url=media_url,
                        auto_apply_scene=auto_apply_scene,
                    )
        except (asyncio.CancelledError, MediaGenCanceledError):
            now_c = datetime.utcnow()
            with get_session() as s:
                r = s.get(RemixGenTask, tid)
                if r and r.status != "canceled":
                    r.status = "canceled"
                    r.stage_label = "已取消"
                    r.error = "用户已取消任务"
                    r.finished_at = now_c
                    r.updated_at = now_c
                    s.add(r)
                    s.commit()
                    s.refresh(r)
                    _emit_gen_sse(r)
            _push_gen_progress(
                tid, project_id=row.project_id, scene_id=scene_id, node_id=node_id,
                title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
                status="canceled", phase_label="已取消", immediate=True,
            )
        except Exception as exc:
            safe_err = redact(str(exc) or exc.__class__.__name__, secrets)[:320]
            now_e = datetime.utcnow()
            with get_session() as s:
                r = s.get(RemixGenTask, tid)
                if r:
                    r.status = "failed"
                    r.stage_label = "生成失败"
                    r.error = safe_err
                    r.finished_at = now_e
                    r.updated_at = now_e
                    s.add(r)
                    s.commit()
                    s.refresh(r)
                    _emit_gen_sse(r)
            _push_gen_progress(
                tid, project_id=row.project_id, scene_id=scene_id, node_id=node_id,
                title=f"AI {'生视频' if kind == 'video' else '生图'} · {eff_model}",
                status="failed", phase_label="生成失败", error=safe_err, immediate=True,
            )
        finally:
            _active_gen_tasks.pop(tid, None)
            _gen_cancel_flags.discard(tid)
            progress_hub.unregister_cancel(f"remix_gen:{tid}")

    bg_task = asyncio.create_task(_runner(), name=f"remix-mediagen-{tid}")
    _active_gen_tasks[tid] = bg_task
    return serialize_gen_task(row)


async def refresh_mediagen_task(task_id: int, *, auto_apply_scene: bool = False) -> dict[str, Any]:
    """对超时或重启中断但已有 upstream_task_id 的任务执行单次远端查询与下载，绝不重新提交扣费。"""
    cfg = get_remix_settings()
    with get_session() as session:
        row = session.get(RemixGenTask, int(task_id))
        if not row:
            raise ValueError("生成任务不存在")
        if row.status == "completed" and row.output_path and Path(row.output_path).is_file():
            return serialize_gen_task(row)
        if not (row.upstream_task_id and row.upstream_poll_url):
            raise ValueError("该任务未记录远端任务 ID，无法查询回收")
        ch = resolve_runtime_mediagen_channel(row.provider_id, kind=row.kind, cfg=cfg)  # type: ignore[arg-type]

    async with httpx.AsyncClient(**_httpx_client_kwargs(ch, timeout=60.0)) as client:
        pr = await _poll_provider_once(
            client,
            ch,
            kind=row.kind,  # type: ignore[arg-type]
            upstream_task_id=row.upstream_task_id,
            poll_url=row.upstream_poll_url,
        )
        if pr["status"] == "running":
            return {**serialize_gen_task(row), "remote_state": "running", "message": "远端仍在生成中，请稍后再拉取"}
        if pr["status"] == "failed":
            raise MediaGenError(pr["error"] or "远端任务已失败")
        out_root = Path(cfg.output_dir).expanduser().resolve() / "generated" / ch.provider_type
        stem = f"{(row.cache_key or 'rec')[:12]}_{row.id}_{uuid.uuid4().hex[:6]}"
        out_path = await _download_or_decode_media(
            client,
            ch,
            kind=row.kind,  # type: ignore[arg-type]
            media_url=pr["media_url"],
            media_b64=pr["media_b64"],
            dest_dir=out_root,
            stem=stem,
        )
        final_row = await _finalize_downloaded_media(
            int(row.id or task_id),
            kind=row.kind,  # type: ignore[arg-type]
            out_path=out_path,
            remote_url=pr["media_url"],
            auto_apply_scene=auto_apply_scene,
        )
        return serialize_gen_task(final_row)


def apply_gentask_to_scene(
    *,
    project_id: int,
    scene_id: str,
    task_id: int,
    use_native_audio: bool | None = None,
) -> dict[str, Any]:
    """将已完成的 AI 生成视频/图片直接写入指定分镜并保存工程。"""
    from .pipeline import serialize_project

    with get_session() as session:
        proj = session.get(RemixProject, int(project_id))
        if not proj:
            raise ValueError("二创工程不存在")
        task = session.get(RemixGenTask, int(task_id))
        if not task or task.status != "completed" or not task.output_path or not Path(task.output_path).is_file():
            raise ValueError("生成任务尚未完成或本地文件已缺失")

        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        target = next((s for s in spec.scenes if s.id == scene_id), None)
        if target is None:
            raise ValueError(f"分镜 {scene_id} 不存在")

        if task.kind == "video":
            target.visual.kind = "video_clip"
            target.visual.source_path = task.output_path
            target.visual.start_sec = 0.0
            eff_dur = round(max(1.5, float(task.actual_duration_sec or task.duration_sec or 5.0)), 2)
            target.visual.end_sec = eff_dur
            target.visual.ken_burns = "none"
            if use_native_audio is True and task.has_audio:
                target.audio_mode = "original_keep"
                target.original_volume = 1.0
                target.audio_source_path = task.output_path
        else:
            target.visual.kind = "image_slide"
            target.visual.source_path = task.output_path
            target.visual.ken_burns = "zoom_in"

        target.visual.gen_meta = {
            "task_id": task.id,
            "kind": task.kind,
            "provider_id": task.provider_id,
            "provider_type": task.provider_type,
            "model": task.model,
            "prompt": task.prompt[:400],
            "tail_frame_path": task.tail_frame_path,
            "has_native_audio": bool(task.has_audio and task.generate_audio),
        }

        # 若工程原本为 0 素材纯观点卡模式，写入真实 AI 画面后自动恢复字幕烧录与工程封面缩略图
        if ((not spec.subtitles.enabled) or spec.subtitles.mode == "none") and any((s.narration.text or "").strip() for s in spec.scenes):
            spec.subtitles.enabled = True
            spec.subtitles.mode = "burn_ass"
        if (not proj.cover_preview_path) or ("replicated_seeds" in str(proj.cover_preview_path).replace("\\", "/")):
            cand_thumb = task.thumb_path if (task.thumb_path and Path(task.thumb_path).is_file()) else (task.output_path if task.kind == "image" else "")
            if cand_thumb:
                proj.cover_preview_path = cand_thumb

        proj.spec_json = json.dumps(spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        return serialize_project(proj, include_spec=True)


# ─────────────────── 节点式无限画布（Canvas Graph）自动编排与双向回写 ───────────────────

def build_default_canvas_graph_from_spec(
    proj: RemixProject,
    spec: RemixSpec,
    gen_tasks: list[RemixGenTask] | None = None,
) -> dict[str, Any]:
    """根据当前二创/复刻工程的分镜蓝图，自动生成即梦/TapNow 风格的节点式工作流画布。"""
    from .config import _is_mediagen_channel_ready

    cfg = get_remix_settings()
    ready_chs = [c for c in cfg.mediagen_channels if _is_mediagen_channel_ready(c)]
    ready_v = (
        next((c for c in ready_chs if c.id == cfg.mediagen_default_video_channel_id), None)
        or next((c for c in ready_chs if "video" in c.capabilities), None)
        or (ready_chs[0] if ready_chs else None)
    )
    ready_i = (
        next((c for c in ready_chs if c.id == cfg.mediagen_default_image_channel_id), None)
        or next((c for c in ready_chs if "image" in c.capabilities), None)
        or ready_v
    )
    def_v_ch = ready_v.id if ready_v else ""
    def_v_model = (ready_v.default_video_model if ready_v else "")
    def_v_type = (ready_v.provider_type if ready_v else "")
    def_i_ch = ready_i.id if ready_i else def_v_ch
    def_i_model = (ready_i.default_image_model if ready_i else "")

    video_task_by_scene: dict[str, RemixGenTask] = {}
    kf_task_by_scene: dict[str, RemixGenTask] = {}
    for t in (gen_tasks or []):
        if not t.scene_id or t.status != "completed":
            continue
        if t.kind == "video" and t.scene_id not in video_task_by_scene:
            video_task_by_scene[t.scene_id] = t
        elif t.kind == "image" and (t.node_id or "").endswith("__kf") and t.scene_id not in kf_task_by_scene:
            kf_task_by_scene[t.scene_id] = t

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    # 1) 顶部参考区：全局画风总纲 + 全局主体/产品参考图（免去蛛网式紫线，自动作用于全片）
    nodes.append({
        "id": "n_script",
        "type": "script_hub",
        "x": 40,
        "y": 24,
        "data": {
            "title": spec.project_title or proj.title or "全局画风与总纲",
            "aspect": spec.canvas.aspect,
            "platform": spec.target_platform,
            "scenes_count": len(spec.scenes),
            "style_prompt": "电影级真实自然光影，主体清晰，画面干净无水印",
        },
    })
    nodes.append({
        "id": "n_asset_global",
        "type": "asset_ref",
        "x": 360,
        "y": 24,
        "data": {
            "title": "全局主体 / 产品参考图",
            "role": "image_ref",
            "path": "",
            "preview_url": "",
            "note": "上传角色定妆图或产品图，拖线连到分镜可锁一致性",
        },
    })

    # 2) 中央故事板主流水线：3 镜一排紧凑排布，既大又清晰，上一镜尾帧 -> 下一镜首帧
    enabled_scenes = [s for s in spec.scenes if s.enabled][:16]
    prev_vnode_id = ""
    per_row = 3
    col_step = 320
    row_step = 304
    start_y = 272
    for idx, sc in enumerate(enabled_scenes):
        nid = f"n_vid_{sc.id}"
        row_i = idx // per_row
        col_i = idx % per_row
        col_x = 40 + col_i * col_step
        row_y = start_y + row_i * row_step
        matched_t = video_task_by_scene.get(sc.id)
        matched_kf = kf_task_by_scene.get(sc.id)
        init_refs: list[dict[str, Any]] = []
        if matched_kf and matched_kf.output_path and Path(matched_kf.output_path).is_file():
            init_refs.append({
                "role": "first_frame",
                "path": matched_kf.output_path,
                "name": "AI首帧关键帧",
                "preview_url": f"/api/remix/mediagen/tasks/{matched_kf.id}/media",
            })
        span = max(4, min(15, int(round(max(2.0, sc.visual.end_sec - sc.visual.start_sec)))))
        init_prompt = (
            (sc.visual.gen_meta or {}).get("prompt")
            or sc.visual.shot_guide
            or sc.narration.text
            or sc.label
        )
        existing_path = sc.visual.source_path if (sc.visual.kind == "video_clip" and sc.visual.source_path and "replicated_seeds" not in sc.visual.source_path) else ""
        nodes.append({
            "id": nid,
            "type": "video_gen",
            "x": col_x,
            "y": row_y,
            "data": {
                "title": f"#{idx + 1:02d} {sc.label[:20]}",
                "scene_id": sc.id,
                "narration": sc.narration.text,
                "prompt": init_prompt,
                "negative_prompt": "",
                "channel_id": (matched_t.provider_id if matched_t else def_v_ch),
                "provider_type": (matched_t.provider_type if matched_t else def_v_type),
                "model": (matched_t.model if matched_t else def_v_model),
                "aspect_ratio": spec.canvas.aspect,
                "duration_sec": (matched_t.duration_sec if matched_t else span),
                "resolution": (matched_t.resolution if matched_t else ""),
                "generate_audio": bool(matched_t.generate_audio) if matched_t else False,
                "ref_inputs": init_refs,
                "active_task_id": int(matched_t.id) if (matched_t and matched_t.id) else None,
                "output_path": (matched_t.output_path if matched_t else existing_path),
                "tail_frame_path": (matched_t.tail_frame_path if matched_t else ""),
                "use_native_audio": bool(matched_t and matched_t.generate_audio and matched_t.has_audio),
            },
        })
        if prev_vnode_id:
            edges.append({
                "id": f"e_chain_{prev_vnode_id}_{nid}",
                "source": prev_vnode_id,
                "sourcePort": "tail_frame",
                "target": nid,
                "targetPort": "first_frame",
            })
        prev_vnode_id = nid

    # 3) 合片输出节点：若末排有空位则顺接放在末排右侧，整体紧凑保持高缩放清晰度
    n_sc = len(enabled_scenes)
    rem = n_sc % per_row
    rows_used = max(1, (n_sc + per_row - 1) // per_row)
    if n_sc > per_row and rem > 0:
        compose_x = 40 + rem * col_step
        compose_y = start_y + (rows_used - 1) * row_step
    else:
        compose_x = 40 + min(per_row, max(1, n_sc)) * col_step
        compose_y = start_y
    nodes.append({
        "id": "n_compose",
        "type": "compose_out",
        "x": compose_x,
        "y": compose_y,
        "data": {
            "title": "合片输出",
            "target_platform": spec.target_platform,
            "aspect": spec.canvas.aspect,
            "note": "汇总连入镜头并回写二创工程渲染成片或导出剪映",
        },
    })
    for sc in enabled_scenes:
        nid = f"n_vid_{sc.id}"
        edges.append({
            "id": f"e_out_{nid}",
            "source": nid,
            "sourcePort": "video",
            "target": "n_compose",
            "targetPort": "clips_in",
        })

    return {
        "version": 1,
        "viewport": {"x": 14, "y": 24, "zoom": 0.72},
        "default_image_channel_id": def_i_ch,
        "default_image_model": def_i_model,
        "nodes": nodes,
        "edges": edges,
    }


def sync_canvas_graph_to_spec(
    *,
    project_id: int,
    graph: dict[str, Any],
) -> dict[str, Any]:
    """将画布中连入「合片输出」节点的视频/图片节点产物按顺序回写到 RemixProject.spec_json。"""
    from .pipeline import serialize_project

    raw_nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
    raw_edges = graph.get("edges") if isinstance(graph.get("edges"), list) else []
    nodes_by_id = {str(n.get("id")): n for n in raw_nodes if isinstance(n, dict) and n.get("id")}

    compose_node = next((n for n in raw_nodes if isinstance(n, dict) and n.get("type") == "compose_out"), None)
    connected_sources: list[dict[str, Any]] = []
    if compose_node:
        cid = str(compose_node["id"])
        in_edges = [e for e in raw_edges if isinstance(e, dict) and str(e.get("target")) == cid]
        for e in in_edges:
            src_node = nodes_by_id.get(str(e.get("source")))
            if src_node and src_node.get("type") in {"video_gen", "image_gen", "asset_ref"}:
                connected_sources.append(src_node)
    else:
        connected_sources = [n for n in raw_nodes if isinstance(n, dict) and n.get("type") in {"video_gen", "image_gen"}]

    # 按画布「行优先（从上到下、同排从左到右）」排列镜头顺序，完美兼容横向故事板流与纵列排布
    connected_sources.sort(key=lambda n: (int(round(float(n.get("y") or 0.0) / 140.0)), float(n.get("x") or 0.0)))

    with get_session() as session:
        proj = session.get(RemixProject, int(project_id))
        if not proj:
            raise ValueError("二创工程不存在")
        spec = RemixSpec.model_validate_json(proj.spec_json or "{}")
        existing_by_id = {s.id: s for s in spec.scenes}

        updated_scenes: list[RemixScene] = []
        applied_count = 0
        for idx, node in enumerate(connected_sources, 1):
            nd = node.get("data") if isinstance(node.get("data"), dict) else {}
            sc_id = str(nd.get("scene_id") or f"sc_cv_{idx:02d}")
            base_sc = existing_by_id.get(sc_id)

            # 解析该节点当前生效产物路径（优先 active_task_id 查表，再回退 node.data.output_path / path）
            task_rec: RemixGenTask | None = None
            act_tid = nd.get("active_task_id")
            if act_tid:
                try:
                    task_rec = session.get(RemixGenTask, int(act_tid))
                except Exception:
                    task_rec = None

            media_path = ""
            media_kind: Literal["video_clip", "image_slide"] = "video_clip"
            actual_dur = float(nd.get("duration_sec") or 5.0)
            has_native_audio = False
            tail_path = ""
            if task_rec and task_rec.status == "completed" and task_rec.output_path and Path(task_rec.output_path).is_file():
                media_path = task_rec.output_path
                media_kind = "video_clip" if task_rec.kind == "video" else "image_slide"
                if task_rec.actual_duration_sec > 0.5:
                    actual_dur = float(task_rec.actual_duration_sec)
                has_native_audio = bool(task_rec.has_audio and task_rec.generate_audio)
                tail_path = task_rec.tail_frame_path
            else:
                cand_p = str(nd.get("output_path") or nd.get("path") or "").strip()
                if cand_p and Path(cand_p).is_file():
                    media_path = cand_p
                    media_kind = "image_slide" if Path(cand_p).suffix.lower() in IMAGE_EXTS else "video_clip"

            if base_sc is not None:
                sc_copy = base_sc.model_copy(deep=True)
                if nd.get("narration") is not None and str(nd.get("narration")).strip():
                    sc_copy.narration.text = str(nd["narration"]).strip()[:1200]
                if nd.get("prompt"):
                    sc_copy.visual.shot_guide = str(nd["prompt"]).strip()[:240]
                if media_path:
                    sc_copy.visual.kind = media_kind
                    sc_copy.visual.source_path = media_path
                    if media_kind == "video_clip":
                        sc_copy.visual.start_sec = 0.0
                        sc_copy.visual.end_sec = round(max(1.5, actual_dur), 2)
                        sc_copy.visual.ken_burns = "none"
                    else:
                        sc_copy.visual.ken_burns = "zoom_in"
                    if nd.get("use_native_audio") and has_native_audio:
                        sc_copy.audio_mode = "original_keep"
                        sc_copy.original_volume = 1.0
                        sc_copy.audio_source_path = media_path
                    # 若上游连入的角色资产绑定了专属音色且当前分镜使用 AI 配音，则自动继承该角色音色
                    bound_voice = ""
                    for e in raw_edges:
                        if isinstance(e, dict) and str(e.get("target")) == str(node.get("id")):
                            s_node = nodes_by_id.get(str(e.get("source")))
                            if s_node and s_node.get("type") == "asset_ref":
                                v_uri = str((s_node.get("data") or {}).get("voice_uri") or "").strip()
                                if v_uri:
                                    bound_voice = v_uri
                                    break
                    if bound_voice and sc_copy.audio_mode == "tts_replace":
                        sc_copy.narration.voice = bound_voice
                    if task_rec:
                        sc_copy.visual.gen_meta = {
                            "task_id": task_rec.id,
                            "kind": task_rec.kind,
                            "provider_id": task_rec.provider_id,
                            "provider_type": task_rec.provider_type,
                            "model": task_rec.model,
                            "prompt": task_rec.prompt[:400],
                            "tail_frame_path": tail_path,
                            "has_native_audio": has_native_audio,
                        }
                    applied_count += 1
                updated_scenes.append(sc_copy)
            elif media_path:
                new_sc = RemixScene(
                    id=re.sub(r"[^a-zA-Z0-9_-]", "", sc_id) or f"sc_cv_{idx:02d}",
                    label=str(nd.get("title") or f"画布镜头 {idx:02d}")[:60],
                    enabled=True,
                    visual=SceneVisualSpec(
                        kind=media_kind,
                        source_path=media_path,
                        start_sec=0.0,
                        end_sec=round(max(1.5, actual_dur), 2),
                        ken_burns="zoom_in" if media_kind == "image_slide" else "none",
                        shot_guide=str(nd.get("prompt") or "")[:240],
                        gen_meta=(
                            {
                                "task_id": task_rec.id,
                                "kind": task_rec.kind,
                                "provider_id": task_rec.provider_id,
                                "provider_type": task_rec.provider_type,
                                "model": task_rec.model,
                                "prompt": task_rec.prompt[:400],
                                "tail_frame_path": tail_path,
                                "has_native_audio": has_native_audio,
                            }
                            if task_rec
                            else {}
                        ),
                    ),
                    audio_mode=("original_keep" if (nd.get("use_native_audio") and has_native_audio) else "tts_replace"),
                    original_volume=(1.0 if (nd.get("use_native_audio") and has_native_audio) else 0.0),
                    narration=SceneNarrationSpec(text=str(nd.get("narration") or "")[:1000]),
                    callout=SceneCalloutSpec(enabled=False),
                    transition_out=SceneTransitionSpec(type="none", duration_sec=0.2),
                )
                updated_scenes.append(new_sc)
                applied_count += 1

        if updated_scenes:
            spec.scenes = updated_scenes
        # 若工程从 0 素材纯观点卡进入画布并回写了真实 AI 画面，自动恢复字幕与封面图
        if applied_count > 0:
            if ((not spec.subtitles.enabled) or spec.subtitles.mode == "none") and any((s.narration.text or "").strip() for s in spec.scenes):
                spec.subtitles.enabled = True
                spec.subtitles.mode = "burn_ass"
            if (not proj.cover_preview_path) or ("replicated_seeds" in str(proj.cover_preview_path).replace("\\", "/")):
                for sc in spec.scenes:
                    gm = sc.visual.gen_meta or {}
                    t_id = gm.get("task_id")
                    if t_id:
                        t_row = session.get(RemixGenTask, int(t_id))
                        if t_row and t_row.thumb_path and Path(t_row.thumb_path).is_file():
                            proj.cover_preview_path = t_row.thumb_path
                            break
                    if sc.visual.kind == "image_slide" and sc.visual.source_path and Path(sc.visual.source_path).is_file() and "replicated_seeds" not in str(sc.visual.source_path).replace("\\", "/"):
                        proj.cover_preview_path = sc.visual.source_path
                        break
        proj.canvas_graph_json = json.dumps(graph, ensure_ascii=False)
        proj.spec_json = json.dumps(spec.model_dump(mode="json"), ensure_ascii=False)
        proj.spec_hash = spec.compute_spec_hash()
        proj.updated_at = datetime.utcnow()
        session.add(proj)
        session.commit()
        session.refresh(proj)
        return {
            "ok": True,
            "applied_count": applied_count,
            "scenes_count": len(spec.scenes),
            "project": serialize_project(proj, include_spec=True),
        }


# ─────────────────── 持久化角色 / 产品 / 场景资产库（Asset Vault） ───────────────────

ASSET_KIND_LABELS: dict[str, str] = {
    "character": "角色定妆",
    "product": "产品主体",
    "scene": "固定场景",
    "style": "画风基准",
}


def serialize_remix_asset(row: RemixAsset) -> dict[str, Any]:
    extra_raw = _safe_json_loads(row.extra_images_json, [])
    extras: list[dict[str, str]] = []
    if isinstance(extra_raw, list):
        for p_str in extra_raw[:6]:
            s = str(p_str or "").strip()
            if s and Path(s).is_file():
                extras.append({
                    "path": s,
                    "preview_url": f"/api/remix/mediagen/ref-media?path={url_quote(s)}",
                })
    has_img = bool(row.image_path and Path(row.image_path).is_file())
    ver = int(row.updated_at.timestamp()) if row.updated_at else 0
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind if row.kind in ASSET_KIND_LABELS else "character",
        "kind_label": ASSET_KIND_LABELS.get(row.kind, "角色定妆"),
        "image_path": row.image_path if has_img else "",
        "preview_url": f"/api/remix/assets/{row.id}/media?v={ver}" if has_img and row.id else "",
        "extra_images": extras,
        "prompt_dna": row.prompt_dna or "",
        "voice_uri": row.voice_uri or "",
        "provider_model": row.provider_model or "",
        "notes": row.notes or "",
        "created_at": utc_iso(row.created_at),
        "updated_at": utc_iso(row.updated_at),
    }


def list_remix_assets(*, kind: str = "", q: str = "", limit: int = 120) -> list[dict[str, Any]]:
    with get_session() as session:
        stmt = select(RemixAsset).order_by(RemixAsset.updated_at.desc(), RemixAsset.id.desc())
        if kind and kind in ASSET_KIND_LABELS:
            stmt = stmt.where(RemixAsset.kind == kind)
        rows = list(session.exec(stmt.limit(max(1, min(300, int(limit or 120))))).all())
        kw = (q or "").strip().lower()
        if kw:
            rows = [
                r for r in rows
                if kw in (r.name or "").lower()
                or kw in (r.prompt_dna or "").lower()
                or kw in (r.notes or "").lower()
            ]
        return [serialize_remix_asset(r) for r in rows]


def _persist_asset_image_copy(src_path: Path, cfg: RemixSettings) -> str:
    """将资产图片持久化复制到 media/remix/assets 目录，避免清理缓存或删任务时丢失。"""
    import shutil as _shutil

    assets_dir = Path(cfg.output_dir).expanduser().resolve() / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    src_resolved = src_path.expanduser().resolve()
    if str(src_resolved).startswith(str(assets_dir)):
        return str(src_resolved)
    ext = src_resolved.suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = ".jpg"
    dest = assets_dir / f"asset_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
    _shutil.copy2(src_resolved, dest)
    return str(dest)


def create_remix_asset(
    *,
    name: str,
    kind: str = "character",
    image_path: str = "",
    task_id: int | None = None,
    prompt_dna: str = "",
    voice_uri: str = "",
    provider_model: str = "",
    notes: str = "",
    cfg: RemixSettings | None = None,
) -> dict[str, Any]:
    cfg = cfg or get_remix_settings()
    clean_name = (name or "").strip()[:80]
    if not clean_name:
        raise ValueError("请填写资产名称（如：女主小夏 / 意式咖啡机 / 暖木咖啡馆）")
    clean_kind = kind if kind in ASSET_KIND_LABELS else "character"

    resolved_img = ""
    resolved_model = (provider_model or "").strip()[:80]
    if task_id and int(task_id) > 0:
        with get_session() as session:
            t_row = session.get(RemixGenTask, int(task_id))
        if not t_row or t_row.status != "completed":
            raise ValueError("关联的 AI 生图任务尚未完成")
        cand = t_row.output_path if t_row.kind == "image" else t_row.thumb_path
        if cand and Path(cand).is_file():
            resolved_img = _persist_asset_image_copy(Path(cand), cfg)
            resolved_model = resolved_model or t_row.model
    elif (image_path or "").strip():
        valid_p = validate_local_media_path(image_path, allowed_exts=IMAGE_EXTS, label="资产参考图", cfg=cfg)
        resolved_img = _persist_asset_image_copy(valid_p, cfg)

    now = datetime.utcnow()
    row = RemixAsset(
        name=clean_name,
        kind=clean_kind,
        image_path=resolved_img,
        extra_images_json="[]",
        prompt_dna=(prompt_dna or "").strip()[:1000],
        voice_uri=(voice_uri or "").strip()[:240],
        provider_model=resolved_model,
        notes=(notes or "").strip()[:400],
        created_at=now,
        updated_at=now,
    )
    with get_session() as session:
        session.add(row)
        session.commit()
        session.refresh(row)
        return serialize_remix_asset(row)


def update_remix_asset(
    asset_id: int,
    *,
    name: str | None = None,
    kind: str | None = None,
    image_path: str | None = None,
    task_id: int | None = None,
    prompt_dna: str | None = None,
    voice_uri: str | None = None,
    notes: str | None = None,
    cfg: RemixSettings | None = None,
) -> dict[str, Any]:
    cfg = cfg or get_remix_settings()
    with get_session() as session:
        row = session.get(RemixAsset, int(asset_id))
        if not row:
            raise ValueError("资产不存在")
        if name is not None and name.strip():
            row.name = name.strip()[:80]
        if kind is not None and kind in ASSET_KIND_LABELS:
            row.kind = kind
        if prompt_dna is not None:
            row.prompt_dna = prompt_dna.strip()[:1000]
        if voice_uri is not None:
            row.voice_uri = voice_uri.strip()[:240]
        if notes is not None:
            row.notes = notes.strip()[:400]
        if image_path is not None and image_path.strip():
            valid_p = validate_local_media_path(image_path, allowed_exts=IMAGE_EXTS, label="资产参考图", cfg=cfg)
            row.image_path = _persist_asset_image_copy(valid_p, cfg)
        elif task_id and int(task_id) > 0:
            t_row = session.get(RemixGenTask, int(task_id))
            if not t_row or t_row.status != "completed":
                raise ValueError("关联的 AI 生图任务尚未完成")
            cand = t_row.output_path if t_row.kind == "image" else t_row.thumb_path
            if cand and Path(cand).is_file():
                row.image_path = _persist_asset_image_copy(Path(cand), cfg)
                if t_row.model:
                    row.provider_model = t_row.model[:80]
        row.updated_at = datetime.utcnow()
        session.add(row)
        session.commit()
        session.refresh(row)
        return serialize_remix_asset(row)


def delete_remix_asset(asset_id: int) -> bool:
    with get_session() as session:
        row = session.get(RemixAsset, int(asset_id))
        if not row:
            return False
        img_p = row.image_path
        session.delete(row)
        session.commit()
    if img_p and "assets" in str(img_p).replace("\\", "/"):
        try:
            Path(img_p).unlink(missing_ok=True)
        except OSError:
            pass
    return True


def build_asset_portrait_prompt(*, name: str, kind: str, prompt_dna: str) -> str:
    """为资产库一键 AI 生成定妆照 / 产品白底图 / 固定场景空镜构造标准影视定妆提示词。"""
    core = (prompt_dna or name or "").strip()
    if kind == "character":
        return f"影视级角色定妆照，正面半身清晰肖像，五官与服装细节清晰稳定，干净柔和纯色背景，自然电影布光，4K 超清无水印：{core}"
    if kind == "product":
        return f"商业广告级产品主体棚拍图，产品外观与材质细节清晰锐利，干净高级背景，柔和轮廓布光，4K 超清无文字水印：{core}"
    if kind == "scene":
        return f"电影级固定场景空镜环境参考图，构图稳定纵深感强，光影氛围统一，无人物遮挡，4K 超清无水印：{core}"
    return f"统一视觉画风基准参考图，电影级色彩与光影质感，4K 超清无水印：{core}"
