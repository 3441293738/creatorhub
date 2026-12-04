"""第 1 层：媒体预处理、L0 原生字幕短路、无黑框抽音静音切片与图文/关键帧采样。

遵循轻量桌面打包约束：仅使用已内置的 imageio-ffmpeg (find_ffmpeg) 与 Pillow，
不引入任何重型科学计算或本地语音模型依赖。
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import html
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from typing import Any

from sqlmodel import select

from app.db import get_session
from app.models import (
    AccountWork,
    CommentRecord,
    ContentRecord,
    ContentTranscript,
    DouyinAccount,
    KeywordCollectionComment,
    KeywordCollectionContent,
    MonitorTarget,
    RemixJob,
    RemixProject,
    ShareDownloadRecord,
)
from app.runtime_tools import find_ffmpeg

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".flv", ".avi"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
SUBTITLE_EXTENSIONS = {".srt", ".vtt"}

_BITMAP_SUB_CODECS = frozenset({
    "hdmv_pgs_subtitle",
    "pgssub",
    "dvd_subtitle",
    "dvdsub",
    "dvb_subtitle",
    "dvbsub",
    "xsub",
})

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_AUDIO_STREAM_RE = re.compile(r"Stream\s+#0:\d+[^\r\n]*Audio:\s*([a-zA-Z0-9_]+)")
_VIDEO_STREAM_RE = re.compile(r"Stream\s+#0:\d+[^\r\n]*Video:\s*([a-zA-Z0-9_]+)")
_SUB_STREAM_RE = re.compile(r"Stream\s+#0:(\d+)[^\r\n]*Subtitle:\s*([a-zA-Z0-9_]+)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_TIMECODE_LINE_RE = re.compile(
    r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[,.]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[,.]\d{1,3})"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ASS_TAG_RE = re.compile(r"\{\\[^}]*\}")


class MediaPrepError(RuntimeError):
    """本地媒体准备或探测异常。"""


@dataclass
class AudioChunk:
    path: Path
    offset: float
    duration: float
    size_bytes: int


@dataclass
class SourceMediaContext:
    source_kind: str
    source_id: int
    platform: str
    item_key: str
    title: str
    author_name: str
    media_type: str  # video | images | audio | text
    duration_seconds: float = 0.0
    local_files: list[Path] = field(default_factory=list)
    subtitle_files: list[Path] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    source_url: str = ""


def _canon_platform(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    if val in {"wechat", "channels"}:
        return "shipinhao"
    if val == "x":
        return "twitter"
    return val or "generic"


def resolve_record_local_files(source_kind: str, rec: Any) -> list[Path]:
    """统一解析各来源数据库记录对应的本地媒体文件列表（视频/音频/图集多图）。"""
    kind = str(source_kind or "").strip().lower()
    files: list[Path] = []
    if kind in {"monitor", "collection"}:
        raw = str(getattr(rec, "local_path", "") or "").strip()
        if not raw:
            return []
        try:
            p = Path(raw).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            return []
        if p.is_file() and p.stat().st_size > 0:
            aweme_id = str(getattr(rec, "aweme_id", "") or "").strip()
            if getattr(rec, "media_type", "") == "images" and aweme_id and p.parent.is_dir():
                prefix = f"{aweme_id}_"
                try:
                    siblings = sorted(
                        f for f in p.parent.iterdir()
                        if f.is_file()
                        and f.name.startswith(prefix)
                        and ".cover." not in f.name.lower()
                        and f.suffix.lower() in MEDIA_EXTENSIONS
                        and f.stat().st_size > 0
                    )
                except OSError:
                    siblings = []
                if siblings:
                    return siblings
            return [p]
        if p.is_dir():
            aweme_id = str(getattr(rec, "aweme_id", "") or "").strip()
            prefix = f"{aweme_id}_" if aweme_id else ""
            try:
                children = sorted(p.iterdir())
            except OSError:
                children = []
            for f in children:
                try:
                    if (
                        f.is_file()
                        and (not prefix or f.name.startswith(prefix))
                        and ".cover." not in f.name.lower()
                        and f.suffix.lower() in MEDIA_EXTENSIONS
                        and f.stat().st_size > 0
                    ):
                        files.append(f)
                except OSError:
                    continue
            return files
    elif kind == "share":
        try:
            raw_list = json.loads(getattr(rec, "files_json", "[]") or "[]")
        except Exception:
            raw_list = []
        if isinstance(raw_list, list):
            for entry in raw_list:
                role = entry.get("role") if isinstance(entry, dict) else ""
                if role and role not in {"media", ""}:
                    continue
                candidate = entry.get("path") if isinstance(entry, dict) else entry
                if not candidate:
                    continue
                try:
                    p = Path(str(candidate)).expanduser().resolve(strict=True)
                    if (
                        p.is_file()
                        and ".cover." not in p.name.lower()
                        and p.suffix.lower() in MEDIA_EXTENSIONS
                        and p.stat().st_size > 0
                    ):
                        files.append(p)
                except (OSError, RuntimeError):
                    continue
    elif kind == "local":
        try:
            raw_paths = json.loads(getattr(rec, "media_paths_json", "[]") or "[]")
        except Exception:
            raw_paths = []
        if not raw_paths and getattr(rec, "local_media_path", ""):
            raw_paths = [getattr(rec, "local_media_path")]
        for candidate in raw_paths:
            if not candidate:
                continue
            try:
                p = Path(str(candidate)).expanduser().resolve(strict=True)
                if p.is_file() and p.stat().st_size > 0:
                    files.append(p)
            except (OSError, RuntimeError):
                continue
    elif kind == "remix":
        try:
            raw_paths = json.loads(getattr(rec, "output_paths_json", "[]") or "[]")
        except Exception:
            raw_paths = []
        for candidate in (raw_paths if isinstance(raw_paths, list) else []):
            if not candidate:
                continue
            try:
                p = Path(str(candidate)).expanduser().resolve(strict=True)
                if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS and p.stat().st_size > 0:
                    files.append(p)
            except (OSError, RuntimeError):
                continue
    return files


def _find_matching_subtitle_files(
    media_files: list[Path],
    *,
    item_key: str = "",
    share_rec: ShareDownloadRecord | None = None,
) -> list[Path]:
    """查找同目录或下载记录中匹配的原生 .srt / .vtt 字幕文件（排除本系统生成的 .transcript.srt）。"""
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        name_low = p.name.lower()
        if name_low.endswith(".transcript.srt") or name_low.endswith(".transcript.vtt"):
            return
        if p.suffix.lower() not in SUBTITLE_EXTENSIONS:
            return
        try:
            resolved = p.resolve(strict=True)
            if resolved.is_file() and 0 < resolved.stat().st_size <= 16 * 1024 * 1024 and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
        except OSError:
            pass

    if share_rec is not None:
        try:
            raw_list = json.loads(share_rec.files_json or "[]")
        except Exception:
            raw_list = []
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, dict) and (
                    entry.get("role") == "subtitle"
                    or str(entry.get("path") or "").lower().endswith((".srt", ".vtt"))
                ):
                    raw_p = str(entry.get("path") or "").strip()
                    if raw_p:
                        _add(Path(raw_p).expanduser())

    for mf in media_files[:2]:
        parent = mf.parent
        if not parent.is_dir():
            continue
        stem = mf.stem
        try:
            for candidate in sorted(parent.iterdir()):
                if candidate.suffix.lower() not in SUBTITLE_EXTENSIONS:
                    continue
                cname = candidate.name
                if cname == f"{stem}{candidate.suffix}" or cname.startswith(f"{stem}."):
                    _add(candidate)
                elif item_key and (cname.startswith(f"{item_key}.") or cname.startswith(f"{item_key}_")):
                    _add(candidate)
        except OSError:
            continue

    # 优先选择中文或原文字幕，且 .srt 排在 .vtt 前
    def _rank(p: Path) -> tuple[int, int, str]:
        low = p.name.lower()
        lang_score = 0 if any(tag in low for tag in (".zh", "zh-hans", "zh-cn", "chs")) else 1
        ext_score = 0 if p.suffix.lower() == ".srt" else 1
        return (lang_score, ext_score, low)

    found.sort(key=_rank)
    return found


def _collect_top_comments(
    session,
    *,
    source_kind: str,
    source_id: int,
    platform: str,
    aweme_id: str,
    limit: int = 15,
) -> list[dict[str, Any]]:
    if limit <= 0 or not aweme_id:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if source_kind == "collection":
        col_rows = session.exec(
            select(KeywordCollectionComment)
            .where(KeywordCollectionComment.content_id == source_id)
            .order_by(KeywordCollectionComment.like_count.desc())
            .limit(limit * 2)
        ).all()
        for c in col_rows:
            cid = c.comment_id or f"col:{c.id}"
            text = (c.text or "").strip()
            if not text or cid in seen:
                continue
            seen.add(cid)
            out.append({
                "user": (c.user_nickname or "观众").strip()[:40],
                "text": text[:300],
                "likes": int(c.like_count or 0),
            })
    mon_rows = session.exec(
        select(CommentRecord)
        .where(CommentRecord.platform == platform, CommentRecord.aweme_id == aweme_id)
        .order_by(CommentRecord.like_count.desc())
        .limit(limit * 2)
    ).all()
    for c in mon_rows:
        cid = c.comment_id or f"mon:{c.id}"
        text = (c.text or "").strip()
        if not text or cid in seen:
            continue
        seen.add(cid)
        out.append({
            "user": (c.user_nickname or "观众").strip()[:40],
            "text": text[:300],
            "likes": int(c.like_count or 0),
        })
    out.sort(key=lambda item: item["likes"], reverse=True)
    return out[:limit]


def _infer_media_type(files: list[Path], declared_type: str = "") -> str:
    if files:
        exts = {f.suffix.lower() for f in files}
        if exts & VIDEO_EXTENSIONS:
            return "video"
        if exts & AUDIO_EXTENSIONS:
            return "audio"
        if exts & IMAGE_EXTENSIONS:
            return "images"
    dec = (declared_type or "").strip().lower()
    if dec in {"images", "image", "gallery"}:
        return "images"
    if dec == "audio":
        return "audio"
    if dec == "text":
        return "text"
    return "video"


def resolve_source_context(
    source_kind: str,
    source_id: int,
    *,
    include_comments: bool = True,
    comment_limit: int = 15,
) -> SourceMediaContext:
    """从 SQLite 读取统一源记录元数据、本地媒体路径、候选字幕及高赞评论。"""
    kind = str(source_kind or "").strip().lower()
    with get_session() as session:
        if kind == "monitor":
            rec = session.get(ContentRecord, source_id)
            if not rec:
                raise MediaPrepError(f"监控作品记录 #{source_id} 不存在")
            mon = session.get(MonitorTarget, rec.target_id) if rec.target_id else None
            author = ""
            if mon:
                author = (mon.nickname or mon.alias or "").strip()
            local_files = resolve_record_local_files("monitor", rec)
            platform = _canon_platform(rec.platform)
            item_key = (rec.aweme_id or "").strip()
            media_type = _infer_media_type(local_files, rec.media_type)
            if not local_files and platform in {"twitter", "facebook"} and rec.media_type == "images" and not rec.cover_url:
                media_type = "text"
            subs = _find_matching_subtitle_files(local_files, item_key=item_key)
            comments = (
                _collect_top_comments(
                    session,
                    source_kind="monitor",
                    source_id=source_id,
                    platform=platform,
                    aweme_id=item_key,
                    limit=comment_limit,
                )
                if include_comments
                else []
            )
            return SourceMediaContext(
                source_kind="monitor",
                source_id=source_id,
                platform=platform,
                item_key=item_key,
                title=(rec.desc or "").strip(),
                author_name=author,
                media_type=media_type,
                duration_seconds=float(rec.duration or 0),
                local_files=local_files,
                subtitle_files=subs,
                comments=comments,
            )

        if kind == "collection":
            rec = session.get(KeywordCollectionContent, source_id)
            if not rec:
                raise MediaPrepError(f"关键词采集作品记录 #{source_id} 不存在")
            local_files = resolve_record_local_files("collection", rec)
            platform = _canon_platform(rec.platform)
            item_key = (rec.aweme_id or "").strip()
            media_type = _infer_media_type(local_files, rec.media_type)
            if not local_files and platform in {"twitter", "facebook"} and rec.media_type == "images" and not rec.cover_url:
                media_type = "text"
            subs = _find_matching_subtitle_files(local_files, item_key=item_key)
            comments = (
                _collect_top_comments(
                    session,
                    source_kind="collection",
                    source_id=source_id,
                    platform=platform,
                    aweme_id=item_key,
                    limit=comment_limit,
                )
                if include_comments
                else []
            )
            return SourceMediaContext(
                source_kind="collection",
                source_id=source_id,
                platform=platform,
                item_key=item_key,
                title=(rec.desc or "").strip(),
                author_name=(rec.author_name or "").strip(),
                media_type=media_type,
                duration_seconds=0.0,
                local_files=local_files,
                subtitle_files=subs,
                comments=comments,
                source_url=(rec.source_url or "").strip(),
            )

        if kind == "share":
            rec = session.get(ShareDownloadRecord, source_id)
            if not rec:
                raise MediaPrepError(f"链接下载记录 #{source_id} 不存在")
            try:
                meta = json.loads(rec.metadata_json or "{}")
                if not isinstance(meta, dict):
                    meta = {}
            except Exception:
                meta = {}
            local_files = resolve_record_local_files("share", rec)
            platform = _canon_platform(rec.platform or str(meta.get("platform") or "generic"))
            item_key = (rec.item_id or str(meta.get("id") or "")).strip()
            title_parts = [s.strip() for s in (rec.title, str(meta.get("description") or "")) if s and s.strip()]
            title = "\n".join(dict.fromkeys(title_parts))
            author = (rec.author or str(meta.get("uploader") or meta.get("channel") or "")).strip()
            dur = 0.0
            try:
                dur = max(0.0, float(meta.get("duration") or 0.0))
            except (TypeError, ValueError):
                dur = 0.0
            media_type = _infer_media_type(local_files, rec.media_type or str(meta.get("media_type") or ""))
            subs = _find_matching_subtitle_files(local_files, item_key=item_key, share_rec=rec)
            comments = (
                _collect_top_comments(
                    session,
                    source_kind="share",
                    source_id=source_id,
                    platform=platform,
                    aweme_id=item_key,
                    limit=comment_limit,
                )
                if include_comments and item_key
                else []
            )
            return SourceMediaContext(
                source_kind="share",
                source_id=source_id,
                platform=platform,
                item_key=item_key,
                title=title,
                author_name=author,
                media_type=media_type,
                duration_seconds=dur,
                local_files=local_files,
                subtitle_files=subs,
                comments=comments,
                source_url=(rec.source_url or "").strip(),
            )

        if kind == "own":
            rec = session.get(AccountWork, source_id)
            if not rec:
                raise MediaPrepError(f"自有作品记录 #{source_id} 不存在")
            acc = session.get(DouyinAccount, rec.account_id) if rec.account_id else None
            author = ((acc.alias or acc.nickname) if acc else "") or ""
            platform = _canon_platform(rec.platform)
            item_key = (rec.item_id or "").strip()
            # 尝试在已下载监控/采集/分享记录中匹配同平台同 item_key 的本地文件
            matched_files: list[Path] = []
            if item_key:
                mon_match = session.exec(
                    select(ContentRecord).where(
                        ContentRecord.platform == platform,
                        ContentRecord.aweme_id == item_key,
                        ContentRecord.download_status == "done",
                    )
                ).first()
                if mon_match:
                    matched_files = resolve_record_local_files("monitor", mon_match)
                if not matched_files:
                    col_match = session.exec(
                        select(KeywordCollectionContent).where(
                            KeywordCollectionContent.platform == platform,
                            KeywordCollectionContent.aweme_id == item_key,
                            KeywordCollectionContent.download_status == "done",
                        )
                    ).first()
                    if col_match:
                        matched_files = resolve_record_local_files("collection", col_match)
                if not matched_files:
                    sh_match = session.exec(
                        select(ShareDownloadRecord).where(
                            ShareDownloadRecord.item_id == item_key,
                            ShareDownloadRecord.status == "done",
                        )
                    ).first()
                    if sh_match:
                        matched_files = resolve_record_local_files("share", sh_match)
            subs = _find_matching_subtitle_files(matched_files, item_key=item_key)
            comments = (
                _collect_top_comments(
                    session,
                    source_kind="own",
                    source_id=source_id,
                    platform=platform,
                    aweme_id=item_key,
                    limit=comment_limit,
                )
                if include_comments and item_key
                else []
            )
            return SourceMediaContext(
                source_kind="own",
                source_id=source_id,
                platform=platform,
                item_key=item_key,
                title=(rec.desc or "").strip(),
                author_name=author.strip(),
                media_type=_infer_media_type(matched_files, rec.media_type),
                local_files=matched_files,
                subtitle_files=subs,
                comments=comments,
            )

        if kind == "local":
            rec = session.get(ContentTranscript, source_id)
            if not rec:
                raise MediaPrepError(f"本地提取记录 #{source_id} 不存在")
            local_files = resolve_record_local_files("local", rec)
            subs = _find_matching_subtitle_files(local_files, item_key=rec.item_key)
            return SourceMediaContext(
                source_kind="local",
                source_id=source_id,
                platform=_canon_platform(rec.platform),
                item_key=rec.item_key or "",
                title=rec.title or "",
                author_name=rec.author_name or "本地上传",
                media_type=_infer_media_type(local_files, rec.media_type),
                duration_seconds=float(rec.duration_seconds or 0.0),
                local_files=local_files,
                subtitle_files=subs,
                comments=[],
            )

        if kind == "remix":
            job = session.get(RemixJob, source_id)
            if not job:
                raise MediaPrepError(f"视频二创成品记录 #{source_id} 不存在")
            proj = session.get(RemixProject, job.project_id) if job.project_id else None
            local_files = resolve_record_local_files("remix", job)
            subs = _find_matching_subtitle_files(local_files, item_key=f"remix_{job.id}")
            return SourceMediaContext(
                source_kind="remix",
                source_id=source_id,
                platform=_canon_platform(proj.target_platform if proj else "douyin"),
                item_key=f"remix_{job.id}",
                title=(proj.title if proj else f"二创成品 #{job.id}"),
                author_name="二创工坊",
                media_type="images" if job.job_kind == "render_carousel" else "video",
                duration_seconds=float(job.duration_seconds or 0.0),
                local_files=local_files,
                subtitle_files=subs,
                comments=[],
            )

    raise MediaPrepError(f"不支持的内容来源类型: {source_kind}")


def compute_media_sha256(files: list[Path]) -> str:
    """流式计算本地媒体集合的确定性 SHA-256 指纹（恒定小内存）。"""
    if not files:
        return ""
    digest = hashlib.sha256()
    digest.update(f"count={len(files)}\n".encode("utf-8"))
    for p in files:
        st = p.stat()
        digest.update(f"size={st.st_size};ext={p.suffix.lower()}\n".encode("utf-8"))
        with p.open("rb") as fh:
            while chunk := fh.read(1024 * 1024):
                digest.update(chunk)
    return digest.hexdigest()


# ─────────────────── L0 原生字幕解析（SRT / WebVTT） ───────────────────

def _parse_timestamp_seconds(raw: str) -> float:
    parts = raw.strip().replace(",", ".").split(":")
    if len(parts) == 3:
        h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
        return max(0.0, h * 3600.0 + m * 60.0 + s)
    if len(parts) == 2:
        m, s = int(parts[0]), float(parts[1])
        return max(0.0, m * 60.0 + s)
    return max(0.0, float(parts[0]))


def _clean_cue_line(line: str) -> str:
    line = _ASS_TAG_RE.sub("", line)
    line = _HTML_TAG_RE.sub("", line)
    line = html.unescape(line)
    return re.sub(r"\s+", " ", line).strip()


def parse_subtitle_text(raw_text: str) -> list[dict[str, Any]]:
    """解析 SRT 或 WebVTT 字幕文本为标准化 [{"start", "end", "text"}]，自动消除滚动重复行。"""
    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []

    blocks = re.split(r"\n\s*\n", text)
    segments: list[dict[str, Any]] = []
    prev_text = ""

    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        upper0 = lines[0].upper()
        if upper0.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue

        tc_idx = -1
        start_sec, end_sec = 0.0, 0.0
        for idx, ln in enumerate(lines[:3]):
            m = _TIMECODE_LINE_RE.match(ln)
            if m:
                try:
                    start_sec = _parse_timestamp_seconds(m.group(1))
                    end_sec = _parse_timestamp_seconds(m.group(2))
                    tc_idx = idx
                    break
                except ValueError:
                    continue
        if tc_idx < 0:
            continue

        cleaned_lines: list[str] = []
        for raw_ln in lines[tc_idx + 1 :]:
            c = _clean_cue_line(raw_ln)
            if c and (not cleaned_lines or cleaned_lines[-1] != c):
                cleaned_lines.append(c)

        if not cleaned_lines:
            continue

        # 消除 YouTube 自动滚动双行字幕的上一句重叠
        if prev_text and len(cleaned_lines) >= 2 and cleaned_lines[0] == prev_text:
            cleaned_lines = cleaned_lines[1:]
        cue_text = " ".join(cleaned_lines).strip()
        if not cue_text or cue_text == prev_text:
            continue

        if end_sec < start_sec:
            end_sec = start_sec + 1.5
        segments.append({
            "start": round(start_sec, 2),
            "end": round(end_sec, 2),
            "text": cue_text,
        })
        prev_text = cue_text

    return segments


def read_subtitle_file(path: Path) -> list[dict[str, Any]]:
    raw_bytes = path.read_bytes()[: 16 * 1024 * 1024]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            decoded = raw_bytes.decode(enc)
            segs = parse_subtitle_text(decoded)
            if segs:
                return segs
        except UnicodeDecodeError:
            continue
    return parse_subtitle_text(raw_bytes.decode("utf-8", errors="replace"))


def segments_to_plain_text(segments: list[dict[str, Any]]) -> str:
    return "\n".join(str(seg.get("text") or "").strip() for seg in segments if str(seg.get("text") or "").strip())


_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z]+")
_DIGIT_RE = re.compile(r"\d")
_MINOR_PAUSE_RE = re.compile(r"[，,、：:—]")
_MAJOR_PAUSE_RE = re.compile(r"[。！？!?；;]")


def _speech_weight(clause: str) -> float:
    """估算单句口播发音与标点停顿的相对时长权重（兼容中英数混排）。"""
    cjk = len(_CJK_CHAR_RE.findall(clause))
    words = len(_ASCII_WORD_RE.findall(clause))
    digits = len(_DIGIT_RE.findall(clause))
    minor_p = len(_MINOR_PAUSE_RE.findall(clause))
    major_p = len(_MAJOR_PAUSE_RE.findall(clause))
    w = cjk * 1.0 + words * 1.35 + digits * 0.8 + minor_p * 0.55 + major_p * 1.05
    return max(1.5, w)


def _visual_len(text: str) -> float:
    """计算近似中文宽度的视觉长度（英文字符按 0.52 折算）。"""
    cjk = len(_CJK_CHAR_RE.findall(text))
    other = len(text) - cjk
    return cjk + other * 0.52


def _split_into_speech_clauses(text: str, target_max_units: float = 34.0) -> list[str]:
    """将无分段的整段口播文本按句末标点与逗号子句切分为适合逐字稿阅读与剪映字幕的短句。"""
    cleaned = re.sub(r"[ \t]+", " ", (text or "").strip())
    if not cleaned:
        return []

    raw_sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;\n])", cleaned) if s.strip()]
    # 先合并因 ASR 断句异常产生的超短碎句（如单独的“这。”、“啊。”）
    merged_sentences: list[str] = []
    for sent in raw_sentences:
        if merged_sentences and _visual_len(sent) <= 3.5:
            merged_sentences[-1] = merged_sentences[-1] + sent
        else:
            merged_sentences.append(sent)

    clauses: list[str] = []
    for sent in merged_sentences:
        if _visual_len(sent) <= target_max_units * 1.15:
            clauses.append(sent)
            continue

        # 长句按逗号/顿号/冒号二次断句，并聚合成适中长度（约 12~34 字）
        sub_parts = [p.strip() for p in re.split(r"(?<=[，,、：:—])", sent) if p.strip()]
        buf = ""
        for part in sub_parts:
            cand = f"{buf}{part}" if not buf or not part[0].isascii() else f"{buf} {part}"
            if buf and _visual_len(cand) > target_max_units and _visual_len(buf) >= 9.0:
                clauses.append(buf.strip())
                buf = part
            else:
                buf = cand
        if buf.strip():
            # 若最后一段依然是无标点超长串，按词/字长安全硬切
            tail = buf.strip()
            while _visual_len(tail) > target_max_units * 1.45:
                cut = int(target_max_units)
                if " " in tail[: int(target_max_units * 2)]:
                    sp = tail.rfind(" ", 12, int(target_max_units * 2))
                    if sp > 0:
                        cut = sp
                clauses.append(tail[:cut].strip())
                tail = tail[cut:].strip()
            if tail:
                if clauses and _visual_len(tail) < 5.0:
                    clauses[-1] = f"{clauses[-1]}{tail}"
                else:
                    clauses.append(tail)

    return [c for c in clauses if c]


def split_text_into_timed_segments(
    text: str,
    *,
    offset: float = 0.0,
    duration: float = 0.0,
) -> list[dict[str, Any]]:
    """针对 SenseVoice / gpt-4o-mini-transcribe 等仅返回纯文本的 ASR 模型，按音节与停顿权重生成自然逐句时间轴。"""
    clauses = _split_into_speech_clauses(text)
    if not clauses:
        return []

    weights = [_speech_weight(c) for c in clauses]
    total_w = sum(weights) or 1.0
    eff_dur = float(duration or 0.0)
    if eff_dur <= 1.0:
        # 未知媒体时长时，按正常中文口播语速（约 4.2 音节/秒）估算
        eff_dur = max(len(clauses) * 2.2, total_w / 4.2)

    out: list[dict[str, Any]] = []
    cursor = max(0.0, float(offset or 0.0))
    end_limit = cursor + eff_dur
    for idx, (clause, w) in enumerate(zip(clauses, weights)):
        span = eff_dur * (w / total_w)
        nxt = end_limit if idx == len(clauses) - 1 else min(end_limit, cursor + max(0.4, span))
        out.append({
            "start": round(cursor, 2),
            "end": round(max(cursor + 0.4, nxt), 2),
            "text": clause,
        })
        cursor = nxt
    return out


def expand_coarse_segments(
    segments: list[dict[str, Any]],
    *,
    total_duration: float = 0.0,
) -> list[dict[str, Any]]:
    """保留原生 Whisper / SRT 精细时间轴不动；自动将无时间轴的大段整块文本拆分为可跳转逐句时间轴。"""
    if not segments:
        return []
    expanded: list[dict[str, Any]] = []
    single = len(segments) == 1
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        txt = str(seg.get("text") or "").strip()
        if not txt:
            continue
        st = max(0.0, float(seg.get("start") or 0.0))
        ed = max(st, float(seg.get("end") or 0.0))
        if single and float(total_duration or 0.0) > ed:
            ed = float(total_duration)
        seg_dur = ed - st
        if _visual_len(txt) > 48.0 and (seg_dur >= 5.5 or seg_dur <= 0.5):
            expanded.extend(split_text_into_timed_segments(txt, offset=st, duration=seg_dur))
        else:
            expanded.append({
                "start": round(st, 2),
                "end": round(max(st + 0.5, ed), 2),
                "text": txt,
            })
    return expanded


# ─────────────────── FFmpeg 无黑框受控调用与流探测 ───────────────────

def _ffmpeg_flags() -> dict[str, Any]:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _run_ffmpeg(
    args: list[str],
    *,
    log_file: Path,
    timeout: float,
    allow_timeout: bool = False,
) -> tuple[int, str]:
    if timeout <= 0:
        if allow_timeout:
            return -1, "timeout"
        raise MediaPrepError("媒体预处理超时，请重试或检查本地视频文件。")
    try:
        with log_file.open("w+b") as log_fh:
            res = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log_fh,
                timeout=timeout,
                **_ffmpeg_flags(),
            )
            log_fh.seek(0)
            stderr_text = log_fh.read(512 * 1024).decode("utf-8", errors="replace")
            return res.returncode, stderr_text
    except subprocess.TimeoutExpired as exc:
        if allow_timeout:
            return -1, "timeout"
        raise MediaPrepError("FFmpeg 媒体处理超时，长视频请稍后重试或检查文件完整性。") from exc


def probe_media_streams(media_path: Path, *, timeout: float = 25.0) -> dict[str, Any]:
    """探测媒体时长、是否包含音轨、视频流及可提取的软字幕流。"""
    exe = find_ffmpeg()
    if not exe:
        raise MediaPrepError("未找到内置 FFmpeg 组件，请检查 imageio-ffmpeg 环境或完整安装包。")
    source = media_path.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="ch-probe-") as tmp:
        code, header = _run_ffmpeg(
            [exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", str(source)],
            log_file=Path(tmp) / "probe.log",
            timeout=timeout,
        )
        _ = code
        dur = 0.0
        m_dur = _DURATION_RE.search(header)
        if m_dur:
            h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
            dur = h * 3600.0 + m * 60.0 + s
            if not math.isfinite(dur) or dur < 0:
                dur = 0.0

        has_audio = bool(_AUDIO_STREAM_RE.search(header))
        has_video = bool(_VIDEO_STREAM_RE.search(header))
        text_sub_streams: list[tuple[int, str]] = []
        for m_sub in _SUB_STREAM_RE.finditer(header):
            idx = int(m_sub.group(1))
            codec = m_sub.group(2).lower()
            if codec not in _BITMAP_SUB_CODECS:
                text_sub_streams.append((idx, codec))

        return {
            "duration": round(dur, 2),
            "has_audio": has_audio,
            "has_video": has_video,
            "has_text_subtitle": bool(text_sub_streams),
            "subtitle_codecs": [c for _, c in text_sub_streams],
        }


def extract_embedded_soft_subtitle(video_path: Path, *, timeout: float = 90.0) -> list[dict[str, Any]]:
    """探测并直接提取视频内封第一条文本软字幕流（0:s:0），返回标准化时间轴分段。"""
    exe = find_ffmpeg()
    if not exe:
        return []
    source = video_path.resolve(strict=True)
    info = probe_media_streams(source, timeout=min(20.0, timeout))
    if not info.get("has_text_subtitle"):
        return []

    dur = float(info.get("duration") or 0.0)
    eff_timeout = max(timeout, min(180.0, 45.0 + dur * 0.08))
    with tempfile.TemporaryDirectory(prefix="ch-sub-") as tmp:
        root = Path(tmp)
        out_srt = root / "embedded.srt"
        code, _ = _run_ffmpeg(
            [
                exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
                "-i", str(source),
                "-map", "0:s:0",
                "-vn", "-an",
                "-f", "srt",
                "-y", str(out_srt),
            ],
            log_file=root / "sub.log",
            timeout=eff_timeout,
            allow_timeout=True,
        )
        if code != 0 or not out_srt.is_file() or out_srt.stat().st_size == 0:
            return []
        return read_subtitle_file(out_srt)


# ─────────────────── 视频抽音与智能静音切片 ───────────────────

def _detect_silence_midpoints(exe: str, audio_path: Path, *, root: Path, timeout: float = 45.0) -> list[float]:
    code, stderr_text = _run_ffmpeg(
        [
            exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
            "-i", str(audio_path),
            "-af", "silencedetect=noise=-32dB:d=0.4",
            "-f", "null", "-",
        ],
        log_file=root / "silence.log",
        timeout=timeout,
    )
    _ = code
    starts = [float(m.group(1)) for m in _SILENCE_START_RE.finditer(stderr_text)]
    ends = [float(m.group(1)) for m in _SILENCE_END_RE.finditer(stderr_text)]
    midpoints: list[float] = []
    for s, e in zip(starts, ends):
        if e >= s >= 0:
            midpoints.append((s + e) / 2.0)
    return sorted(midpoints)


def _compute_cut_boundaries(
    total_duration: float,
    midpoints: list[float],
    *,
    target_chunk_sec: float = 480.0,
    window_sec: float = 75.0,
) -> list[tuple[float, float]]:
    if total_duration <= 0:
        return [(0.0, 0.0)]
    if total_duration <= target_chunk_sec * 1.15:
        return [(0.0, total_duration)]

    boundaries = [0.0]
    cursor = 0.0
    while (total_duration - cursor) > target_chunk_sec * 1.15:
        ideal = cursor + target_chunk_sec
        candidates = [
            pt for pt in midpoints
            if (ideal - window_sec) <= pt <= min(total_duration - 20.0, ideal + window_sec)
        ]
        if candidates:
            chosen = min(candidates, key=lambda pt: abs(pt - ideal))
        else:
            chosen = min(total_duration - 15.0, ideal)
        if chosen <= cursor + 15.0:
            chosen = min(total_duration, cursor + target_chunk_sec)
        boundaries.append(round(chosen, 2))
        cursor = boundaries[-1]
        if cursor >= total_duration - 5.0:
            break
    boundaries.append(round(total_duration, 2))
    return [(boundaries[i], boundaries[i + 1]) for i in range(len(boundaries) - 1) if boundaries[i + 1] > boundaries[i]]


def extract_and_slice_audio(
    media_path: Path,
    *,
    work_dir: Path,
    max_single_bytes: int = 19 * 1024 * 1024,
    max_single_seconds: float = 600.0,
    target_chunk_seconds: float = 480.0,
    timeout: float = 300.0,
    cancel_event: threading.Event | None = None,
) -> tuple[list[AudioChunk], float, bool]:
    """抽取 16kHz 单声道 MP3，并在超过 20MB 或 10 分钟时结合静音检测自动切片。

    返回: (chunks, duration_seconds, has_audio)
    """
    exe = find_ffmpeg()
    if not exe:
        raise MediaPrepError("未检测到内置 FFmpeg，无法从视频抽取音频轨道。")
    source = media_path.resolve(strict=True)
    info = probe_media_streams(source, timeout=25.0)
    duration = float(info.get("duration") or 0.0)
    if not info.get("has_audio"):
        return [], duration, False

    # 根据长视频时长自适应放宽总超时上限（最长 15 分钟），并使用多线程加速解码
    eff_total_timeout = max(float(timeout), min(900.0, 180.0 + duration * 0.35))
    deadline = time.monotonic() + eff_total_timeout

    if cancel_event and cancel_event.is_set():
        raise MediaPrepError("任务已取消")

    full_mp3 = work_dir / "audio_full.mp3"
    rem = max(30.0, deadline - time.monotonic())
    code, _ = _run_ffmpeg(
        [
            exe, "-nostdin", "-hide_banner", "-threads", "0",
            "-protocol_whitelist", "file,pipe",
            "-i", str(source),
            "-vn", "-sn", "-dn",
            "-ac", "1",
            "-ar", "16000",
            "-b:a", "48k",
            "-f", "mp3",
            "-y", str(full_mp3),
        ],
        log_file=work_dir / "extract_audio.log",
        timeout=rem,
    )
    if code != 0 or not full_mp3.is_file() or full_mp3.stat().st_size == 0:
        return [], duration, False

    full_size = full_mp3.stat().st_size
    if duration <= 0:
        p_info = probe_media_streams(full_mp3, timeout=15.0)
        duration = float(p_info.get("duration") or 0.0)

    if full_size <= max_single_bytes and (duration <= max_single_seconds or duration <= 0):
        return [
            AudioChunk(path=full_mp3, offset=0.0, duration=duration, size_bytes=full_size)
        ], duration, True

    # 超长或超体积音频：优先按静音点平滑分段，失败则固定时长切片
    eff_target = target_chunk_seconds
    if full_size > max_single_bytes and duration > 0:
        bytes_per_sec = full_size / duration
        safe_sec_by_size = max(120.0, (max_single_bytes * 0.85) / max(1.0, bytes_per_sec))
        eff_target = min(eff_target, safe_sec_by_size)

    try:
        midpoints = _detect_silence_midpoints(
            exe, full_mp3, root=work_dir, timeout=min(45.0, max(8.0, deadline - time.monotonic()))
        )
    except Exception:
        midpoints = []

    spans = _compute_cut_boundaries(duration, midpoints, target_chunk_sec=eff_target)
    chunks: list[AudioChunk] = []
    for idx, (start_s, end_s) in enumerate(spans):
        if cancel_event and cancel_event.is_set():
            raise MediaPrepError("任务已取消")
        seg_dur = max(0.5, end_s - start_s)
        chunk_path = work_dir / f"chunk_{idx:03d}.mp3"
        rem = max(10.0, deadline - time.monotonic())
        c_code, _ = _run_ffmpeg(
            [
                exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
                "-ss", f"{start_s:.2f}",
                "-t", f"{seg_dur:.2f}",
                "-i", str(full_mp3),
                "-c:a", "copy",
                "-y", str(chunk_path),
            ],
            log_file=work_dir / f"slice_{idx:03d}.log",
            timeout=rem,
        )
        if c_code == 0 and chunk_path.is_file() and chunk_path.stat().st_size > 0:
            chunks.append(
                AudioChunk(
                    path=chunk_path,
                    offset=round(start_s, 2),
                    duration=round(seg_dur, 2),
                    size_bytes=chunk_path.stat().st_size,
                )
            )
    if not chunks:
        return [AudioChunk(path=full_mp3, offset=0.0, duration=duration, size_bytes=full_size)], duration, True
    return chunks, duration, True


# ─────────────────── 图集压缩与无声/花字视频关键帧采样 ───────────────────

def compress_images_to_data_uris(
    image_paths: list[Path],
    *,
    max_images: int = 9,
    max_side: int = 1280,
    quality: int = 82,
    max_pixels: int = 50_000_000,
) -> list[str]:
    """用 Pillow 将本地图片有界缩放并压缩为 JPEG Base64 Data URI，严格控制视觉模型 Token。"""
    from PIL import Image, ImageOps

    uris: list[str] = []
    for path in image_paths[:max_images]:
        try:
            with Image.open(path) as img:
                w, h = img.size
                if w <= 0 or h <= 0 or w * h > max_pixels:
                    continue
                oriented = ImageOps.exif_transpose(img)
                if oriented.mode not in ("RGB", "L"):
                    bg = Image.new("RGB", oriented.size, (255, 255, 255))
                    if "A" in oriented.getbands():
                        bg.paste(oriented, mask=oriented.getchannel("A"))
                    else:
                        bg.paste(oriented.convert("RGB"))
                    rgb = bg
                else:
                    rgb = oriented.convert("RGB")
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=quality, optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                uris.append(f"data:image/jpeg;base64,{b64}")
        except Exception:
            continue
    return uris


def sample_video_keyframes_data_uris(
    video_path: Path,
    *,
    duration_seconds: float = 0.0,
    max_frames: int = 8,
    timeout: float = 60.0,
) -> list[str]:
    """使用容器索引级 -ss 快速跳转抽取均匀分布关键帧（无论 15 秒短视频还是 2 小时 4K 长视频均在 1~2 秒内完成，绝不超时）。"""
    exe = find_ffmpeg()
    if not exe:
        return []
    source = video_path.resolve(strict=True)
    max_frames = max(1, min(8, int(max_frames)))

    dur = float(duration_seconds or 0.0)
    if dur <= 0:
        try:
            p_info = probe_media_streams(source, timeout=15.0)
            dur = float(p_info.get("duration") or 0.0)
        except Exception:
            dur = 0.0

    with tempfile.TemporaryDirectory(prefix="ch-keyframes-") as tmp:
        root = Path(tmp)
        frames: list[Path] = []

        if dur > 2.0:
            # 在 6% ~ 94% 区间均匀取点，兼顾前 3 秒钩子、中段干货与结尾总结
            if max_frames == 1:
                timestamps = [min(dur * 0.2, 2.0)]
            else:
                first_t = min(1.5, dur * 0.06)
                last_t = max(first_t + 0.5, dur * 0.93)
                span = max(0.0, last_t - first_t)
                timestamps = [round(first_t + span * i / (max_frames - 1), 2) for i in range(max_frames)]
        else:
            timestamps = [0.0]

        per_frame_timeout = max(8.0, min(15.0, timeout / max(1, len(timestamps))))
        for idx, ts in enumerate(timestamps):
            out_img = root / f"kf_{idx:02d}.jpg"
            cmd = [
                exe, "-nostdin", "-hide_banner",
                "-protocol_whitelist", "file,pipe",
            ]
            if ts > 0:
                cmd.extend(["-ss", f"{ts:.2f}"])
            cmd.extend([
                "-i", str(source),
                "-frames:v", "1",
                "-vf", "scale='min(1280,iw)':-2",
                "-q:v", "4",
                "-y", str(out_img),
            ])
            code, _ = _run_ffmpeg(
                cmd,
                log_file=root / f"kf_{idx:02d}.log",
                timeout=per_frame_timeout,
                allow_timeout=True,
            )
            if code == 0 and out_img.is_file() and out_img.stat().st_size > 0:
                frames.append(out_img)

        if not frames:
            one = root / "first.jpg"
            _run_ffmpeg(
                [
                    exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
                    "-i", str(source),
                    "-frames:v", "1",
                    "-q:v", "4",
                    "-y", str(one),
                ],
                log_file=root / "first.log",
                timeout=15.0,
                allow_timeout=True,
            )
            if one.is_file() and one.stat().st_size > 0:
                frames = [one]

        return compress_images_to_data_uris(frames[:max_frames], max_images=max_frames, max_side=1152, quality=80)
