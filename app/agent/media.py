"""Bounded local image & video validation, path resolution, preview tokens, and multimodal encoding."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import stat
import threading
from urllib.parse import unquote, urlsplit
import uuid

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"})
TEXT_EXTENSIONS = frozenset({".txt", ".md"})
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
MAX_ATTACHMENTS = 9
MAX_IMAGE_FILE_BYTES = 32 * 1024 * 1024
MAX_VIDEO_FILE_BYTES = 1024 * 1024 * 1024
MAX_TEXT_FILE_BYTES = 1024 * 1024
TEXT_PREVIEW_CHARS = 500
# Total preview budget shared by one listing. Tool results are capped at
# 8000 chars by runtime.bounded() and item metadata is serialized twice
# ("images" + "files"), so per-file previews alone could overflow it.
TEXT_PREVIEW_TOTAL_CHARS = 1000
MAX_IMAGE_PIXELS = 50_000_000
_MAX_PREVIEW_TOKENS = 400

_EXT_PATTERN = r"(?:jpg|jpeg|png|webp|gif|bmp|mp4|mov|mkv|webm|m4v|avi)"
_QUOTED_PATH_RE = re.compile(
    rf"""(["'`])((?:[A-Za-z]:[\\/]|/|~[\\/])[^"'`\r\n]{{1,480}}\.{_EXT_PATTERN})\1""",
    re.IGNORECASE,
)
_FILE_URI_RE = re.compile(
    rf"""file://[^\s"'`<>]{{2,480}}?\.{_EXT_PATTERN}(?![A-Za-z0-9_])""",
    re.IGNORECASE,
)
_WINDOWS_PATH_RE = re.compile(
    rf"""(?<![A-Za-z0-9_/:])([A-Za-z]:[\\/][^\r\n"'`<>|*?:]{{1,480}}?\.{_EXT_PATTERN})(?![A-Za-z0-9_])""",
    re.IGNORECASE,
)
_POSIX_PATH_RE = re.compile(
    rf"""(?<![A-Za-z0-9_.:])((?:/|~/)[^\s"'`<>|*?，。；;()\[\]【】]{{1,480}}?\.{_EXT_PATTERN})(?![A-Za-z0-9_])""",
    re.IGNORECASE,
)

_token_lock = threading.Lock()
_preview_tokens: OrderedDict[str, str] = OrderedDict()


def clean_local_path_token(raw: str) -> str:
    """Normalize pasted Windows/macOS/Linux file paths, including quoted 'Copy as path' strings."""
    text = str(raw or "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'", "`"}:
        text = text[1:-1].strip()
    if text.lower().startswith("file://"):
        parsed = urlsplit(text)
        path_part = unquote(parsed.path or "")
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", path_part):
            path_part = path_part[1:]
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            text = f"\\\\{parsed.netloc}{path_part.replace('/', os.sep)}"
        else:
            text = path_part
    return text.strip()


def register_preview_token(path: str | Path) -> str:
    """Bind an already-validated local image path to an opaque session preview token."""
    resolved = str(Path(path).expanduser().resolve())
    with _token_lock:
        for existing_token, existing_path in _preview_tokens.items():
            if existing_path == resolved:
                _preview_tokens.move_to_end(existing_token)
                return existing_token
        token = uuid.uuid4().hex
        _preview_tokens[token] = resolved
        while len(_preview_tokens) > _MAX_PREVIEW_TOKENS:
            _preview_tokens.popitem(last=False)
        return token


def resolve_preview_token(token: str) -> Path | None:
    if not token or not re.fullmatch(r"[0-9a-f]{32}", token):
        return None
    with _token_lock:
        raw = _preview_tokens.get(token)
    if not raw:
        return None
    path = Path(raw)
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None
    return path


def default_media_roots(extra_dirs: Sequence[str] = ()) -> list[Path]:
    """Return resolved directories the assistant is permitted to browse for local media."""
    candidates: list[Path] = [Path("./data/uploads"), Path("./media")]
    try:
        from .. import runtime as app_runtime
        from ..settings import get_setting

        configured_download = str(get_setting("download_dir", "") or "").strip()
        if configured_download:
            candidates.append(Path(configured_download))
        cfg = getattr(app_runtime, "cfg", None)
        engine_cfg = getattr(cfg, "engine", None)
        media_dir = str(getattr(engine_cfg, "media_dir", "") or "").strip()
        if media_dir:
            candidates.append(Path(media_dir))
    except Exception:
        pass
    for raw in extra_dirs or ():
        text = clean_local_path_token(raw)
        if text:
            candidates.append(Path(text))

    roots: list[Path] = []
    seen: set[str] = set()
    for item in candidates:
        try:
            resolved = item.expanduser().resolve()
        except OSError:
            continue
        if not resolved.is_dir():
            continue
        key = str(resolved).lower()
        if key not in seen:
            seen.add(key)
            roots.append(resolved)
    return roots


def _is_within_roots(path: Path, allowed_roots: Sequence[Path], allowed_exact: set[Path] | None = None) -> bool:
    if allowed_exact and path in allowed_exact:
        return True
    for root in allowed_roots:
        if path == root or root in path.parents:
            return True
    return False


def validate_local_image(
    raw_path: str,
    *,
    allowed_roots: Sequence[Path] | None = None,
    allowed_exact: set[Path] | None = None,
    include_preview_token: bool = False,
) -> dict:
    """Validate that raw_path points to a readable, genuine local image within size & scope bounds."""
    from PIL import Image

    cleaned = clean_local_path_token(raw_path)
    if not cleaned:
        raise ValueError("图片路径为空")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("图片路径包含非法控制字符")
    if cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("仅支持本地图片文件路径，不支持直接填写网络链接")

    try:
        resolved = Path(cleaned).expanduser().resolve(strict=True)
        info = resolved.stat()
    except OSError as exc:
        raise ValueError(f"本地图片不存在或无法访问：{cleaned}") from exc

    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"路径不是常规图片文件：{resolved.name}")
    if info.st_size <= 0:
        raise ValueError(f"图片文件为空：{resolved.name}")
    if info.st_size > MAX_IMAGE_FILE_BYTES:
        raise ValueError(f"图片超过 {MAX_IMAGE_FILE_BYTES // (1024 * 1024)} MiB 上限：{resolved.name}")
    if resolved.suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"不支持的图片格式（{resolved.suffix or '无扩展名'}），仅支持 JPG/PNG/WEBP/GIF/BMP")

    if allowed_roots is not None and not _is_within_roots(resolved, allowed_roots, allowed_exact):
        raise ValueError(
            "该路径不在允许访问的本地素材目录范围内；请在对话框直接添加/粘贴该文件路径，或在「AI 助手 → 模型设置 → 高级设置」中添加授权素材目录"
        )

    try:
        with Image.open(resolved) as img:
            width, height = img.size
            fmt = str(img.format or resolved.suffix.lstrip(".")).upper()
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError(f"图片尺寸无效或超过像素上限：{resolved.name}")
            img.verify()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"文件不是有效的图片或已损坏：{resolved.name}") from exc

    record = {
        "kind": "image",
        "path": str(resolved),
        "name": resolved.name,
        "size": int(info.st_size),
        "width": int(width),
        "height": int(height),
        "format": fmt,
    }
    if include_preview_token:
        token = register_preview_token(resolved)
        record["preview_token"] = token
        record["preview_url"] = f"/api/agent/attachments/preview/{token}"
    return record


def validate_local_media_file(
    raw_path: str,
    *,
    media_type: str = "images",
    allowed_roots: Sequence[Path] | None = None,
    allowed_exact: set[Path] | None = None,
    include_preview_token: bool = False,
) -> dict:
    """Validate an image or video path intended for attachments or publishing workflows."""
    if media_type != "video":
        return validate_local_image(
            raw_path,
            allowed_roots=allowed_roots,
            allowed_exact=allowed_exact,
            include_preview_token=include_preview_token,
        )

    cleaned = clean_local_path_token(raw_path)
    if not cleaned:
        raise ValueError("视频路径为空")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("视频路径包含非法控制字符")
    if cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("仅支持本地视频文件路径，不支持直接填写网络链接")
    try:
        resolved = Path(cleaned).expanduser().resolve(strict=True)
        info = resolved.stat()
    except OSError as exc:
        raise ValueError(f"本地视频不存在或无法访问：{cleaned}") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        raise ValueError(f"本地视频无效或为空：{resolved.name}")
    if info.st_size > MAX_VIDEO_FILE_BYTES:
        raise ValueError(f"视频超过 {MAX_VIDEO_FILE_BYTES // (1024 * 1024)} MiB 上限：{resolved.name}")
    if resolved.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError(f"不支持的视频格式（{resolved.suffix or '无扩展名'}）")
    if allowed_roots is not None and not _is_within_roots(resolved, allowed_roots, allowed_exact):
        raise ValueError(
            "该视频路径不在允许访问的本地素材目录范围内；请在对话框直接添加/粘贴路径，或在高级设置中添加授权素材目录"
        )
    return {
        "kind": "video",
        "path": str(resolved),
        "name": resolved.name,
        "size": int(info.st_size),
        "width": 0,
        "height": 0,
        "format": resolved.suffix.lstrip(".").upper(),
        "preview_url": "",
    }


def validate_local_attachment(
    raw_path: str,
    *,
    allowed_roots: Sequence[Path] | None = None,
    allowed_exact: set[Path] | None = None,
    include_preview_token: bool = False,
) -> dict:
    """Auto-detect local image or video by extension and validate it."""
    cleaned = clean_local_path_token(raw_path)
    ext = Path(cleaned).suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return validate_local_media_file(
            cleaned,
            media_type="video",
            allowed_roots=allowed_roots,
            allowed_exact=allowed_exact,
        )
    return validate_local_image(
        cleaned,
        allowed_roots=allowed_roots,
        allowed_exact=allowed_exact,
        include_preview_token=include_preview_token,
    )


def _candidate_spans(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for regex in (_QUOTED_PATH_RE, _FILE_URI_RE, _WINDOWS_PATH_RE, _POSIX_PATH_RE):
        for match in regex.finditer(text):
            raw = match.group(2) if regex is _QUOTED_PATH_RE else match.group(1) if match.lastindex else match.group(0)
            cleaned = clean_local_path_token(raw)
            if cleaned and not cleaned.lower().startswith(("http://", "https://")):
                found.append((match.start(), cleaned))
    found.sort(key=lambda item: item[0])
    return found


def extract_media_paths_from_text(text: str, *, limit: int = MAX_ATTACHMENTS) -> list[str]:
    """Extract existing local image or video file paths mentioned directly inside a user's prompt."""
    if not text:
        return []
    resolved_paths: list[str] = []
    seen: set[str] = set()
    for _, candidate in _candidate_spans(text):
        attempts = [candidate]
        if os.name == "nt" and not re.match(r"^[A-Za-z]:[\\/]", candidate):
            idx = re.search(r"[A-Za-z]:[\\/]", candidate)
            if idx:
                attempts.insert(0, candidate[idx.start():])
        for attempt in attempts:
            try:
                p = Path(attempt).expanduser()
                if not p.is_file() or p.suffix.lower() not in MEDIA_EXTENSIONS:
                    continue
                resolved = str(p.resolve())
            except OSError:
                continue
            key = resolved.lower()
            if key not in seen:
                seen.add(key)
                resolved_paths.append(resolved)
                break
        if len(resolved_paths) >= limit:
            break
    return resolved_paths


extract_image_paths_from_text = extract_media_paths_from_text


def resolve_user_attachments(
    explicit_paths: Sequence[str] = (),
    *,
    prompt_text: str = "",
    limit: int = MAX_ATTACHMENTS,
    include_preview_token: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Validate explicit user-supplied image/video paths plus any local media paths pasted into prompt_text."""
    attachments: list[dict] = []
    skipped: list[dict] = []
    seen: set[str] = set()

    for raw in explicit_paths or ():
        if len(attachments) >= limit:
            raise ValueError(f"单条消息最多附带 {limit} 个媒体文件")
        meta = validate_local_attachment(raw, include_preview_token=include_preview_token)
        key = meta["path"].lower()
        if key not in seen:
            seen.add(key)
            meta["source"] = "attached"
            attachments.append(meta)

    if prompt_text and len(attachments) < limit:
        for extracted in extract_media_paths_from_text(prompt_text, limit=limit):
            if len(attachments) >= limit:
                break
            key = extracted.lower()
            if key in seen:
                continue
            try:
                meta = validate_local_attachment(extracted, include_preview_token=include_preview_token)
                seen.add(key)
                meta["source"] = "prompt_path"
                attachments.append(meta)
            except ValueError as exc:
                skipped.append({"path": extracted, "error": str(exc)})

    return attachments, skipped


def compress_attachments_to_data_uris(
    attachments: Sequence[dict | str],
    *,
    max_images: int = MAX_ATTACHMENTS,
    max_side: int = 1280,
    quality: int = 82,
) -> list[str]:
    """Convert validated local images (compressed JPEG) and local videos (sampled keyframes) into Data URIs."""
    from ..transcript.media_prep import compress_images_to_data_uris, sample_video_keyframes_data_uris

    uris: list[str] = []
    selected = attachments[:max_images]
    # Preserve attachment order and budget at least one slot for each file.
    paths = [Path(item["path"] if isinstance(item, dict) else item) for item in selected]
    videos_left = sum(p.suffix.lower() in VIDEO_EXTENSIONS for p in paths)
    for idx, p in enumerate(paths):
        if p.suffix.lower() in VIDEO_EXTENSIONS:
            free = max_images - len(uris) - (len(paths) - idx)
            frames = min(4, 1 + free // videos_left)
            videos_left -= 1
            try:
                encoded = sample_video_keyframes_data_uris(p, max_frames=frames, timeout=30.0)[:frames]
            except Exception:
                encoded = []
        else:
            encoded = compress_images_to_data_uris([p], max_images=1, max_side=max_side, quality=quality)
        if not encoded:
            raise ValueError(f"素材读取或抽帧失败：{p.name}，请检查文件后重试")
        item = selected[idx]
        if isinstance(item, dict):
            item["visual_indices"] = list(range(len(uris) + 1, len(uris) + len(encoded) + 1))
        uris.extend(encoded)
    return uris


def _read_text_preview(path: Path, max_chars: int = TEXT_PREVIEW_CHARS) -> tuple[str, bool]:
    """Return (preview, truncated): a bounded UTF-8 preview, never the whole file.

    Reads at most (max_chars + 1) * 4 bytes: UTF-8 uses at most 4 bytes per
    character, so that always fills max_chars and reveals whether more text
    follows (distinguishing exactly max_chars from a truncated preview).
    """
    try:
        with path.open("rb") as fh:
            raw = fh.read((max_chars + 1) * 4)
    except OSError:
        return "", False
    text = raw.decode("utf-8", errors="replace")
    return text[:max_chars], len(text) > max_chars


def list_images_in_roots(
    directory: str = "",
    *,
    allowed_roots: Sequence[Path],
    q: str = "",
    media_type: str = "all",
    limit: int = 30,
) -> dict:
    """List local image, video and/or text material files inside user-authorized directories (bounded depth <= 2)."""
    if not allowed_roots:
        return {"roots": [], "images": [], "files": [], "truncated": False, "note": "当前没有可用的本地素材目录"}

    scan_dirs: list[Path] = []
    if directory.strip():
        cleaned = clean_local_path_token(directory)
        try:
            target = Path(cleaned).expanduser().resolve(strict=True)
        except OSError as exc:
            raise ValueError(f"目录不存在或无法访问：{cleaned}") from exc
        if not target.is_dir():
            raise ValueError(f"路径不是目录：{cleaned}")
        if not _is_within_roots(target, allowed_roots):
            raise ValueError(
                "该目录不在已授权的本地素材目录范围内；请在「AI 助手 → 模型设置 → 高级设置」添加授权素材目录"
            )
        scan_dirs = [target]
    else:
        scan_dirs = list(allowed_roots)

    if media_type == "images":
        allowed_exts = IMAGE_EXTENSIONS
    elif media_type == "video":
        allowed_exts = VIDEO_EXTENSIONS
    elif media_type == "text":
        allowed_exts = TEXT_EXTENSIONS
    else:
        allowed_exts = MEDIA_EXTENSIONS | TEXT_EXTENSIONS

    q_low = q.strip().lower()
    found: list[tuple[float, dict]] = []
    max_scan = 400
    scanned = 0

    for root in scan_dirs:
        if scanned >= max_scan:
            break
        base_depth = len(root.parts)
        for cur_root, dirnames, filenames in os.walk(root):
            cur_path = Path(cur_root)
            depth = len(cur_path.parts) - base_depth
            if depth >= 2:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if not d.startswith(".")][:40]
            for name in filenames:
                if scanned >= max_scan:
                    break
                ext = Path(name).suffix.lower()
                if ext not in allowed_exts:
                    continue
                if q_low and q_low not in name.lower():
                    continue
                try:
                    fp = (cur_path / name).resolve(strict=True)
                    if not _is_within_roots(fp, allowed_roots):
                        continue
                    info = fp.stat()
                except (OSError, RuntimeError):
                    continue
                is_vid = ext in VIDEO_EXTENSIONS
                is_text = ext in TEXT_EXTENSIONS
                if is_vid:
                    cap = MAX_VIDEO_FILE_BYTES
                elif is_text:
                    cap = MAX_TEXT_FILE_BYTES
                else:
                    cap = MAX_IMAGE_FILE_BYTES
                if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > cap:
                    continue
                scanned += 1
                mtime = float(info.st_mtime)
                found.append((
                    mtime,
                    {
                        "kind": "video" if is_vid else "text" if is_text else "image",
                        "path": str(fp.resolve()),
                        "name": name,
                        "size": int(info.st_size),
                        "modified_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
                    },
                ))

    found.sort(key=lambda pair: pair[0], reverse=True)
    items = [item for _, item in found[:limit]]
    # Read previews only for the selected items, not every scanned file,
    # and share one total budget across them (see TEXT_PREVIEW_TOTAL_CHARS).
    text_items = [item for item in items if item["kind"] == "text"]
    if text_items:
        per_file_chars = min(TEXT_PREVIEW_CHARS, TEXT_PREVIEW_TOTAL_CHARS // len(text_items))
        for item in text_items:
            item["preview"], item["preview_truncated"] = _read_text_preview(
                Path(item["path"]), per_file_chars
            )
    return {
        "roots": [str(r) for r in allowed_roots],
        # Legacy field with the same items; previews live only in "files"
        # so they are not serialized twice.
        "images": [
            {key: value for key, value in item.items() if key not in ("preview", "preview_truncated")}
            for item in items
        ],
        "files": items,
        "truncated": len(found) > limit or scanned >= max_scan,
        "note": "仅扫描 CreatorHub 默认素材目录及用户显式授权的本地素材目录（支持图片、视频与文案文本 .txt/.md，最多两层；文本预览见 files，仅为截断预览）",
    }
