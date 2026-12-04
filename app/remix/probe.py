"""FFmpeg 流元数据探测、硬件编码器自动检测与无感降级、scdet 镜头切点分析与关键帧高速抽取。"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
from typing import Any

from app.runtime_tools import find_ffmpeg

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_LINE_RE = re.compile(
    r"Stream\s+#0:\d+[^\r\n]*Video:\s*([a-zA-Z0-9_]+)[^\r\n]*?,\s*(\d{2,5})x(\d{2,5})(?:[\s,\[])"
)
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_AUDIO_LINE_RE = re.compile(r"Stream\s+#0:\d+[^\r\n]*Audio:\s*([a-zA-Z0-9_]+)")
_ROTATE_RE = re.compile(r"(?:rotate\s*:\s*|rotation of\s*)(-?\d+(?:\.\d+)?)")
_SCDET_TIME_RE = re.compile(r"lavfi\.scd\.time:\s*(\d+(?:\.\d+)?)")
_FILTER_LINE_RE = re.compile(r"^\s*[T.][S.][C.]\s+([a-zA-Z0-9_]+)\s+")

_hw_lock = threading.Lock()
_hw_encoders_cache: list[str] | None = None
_bad_hw_encoders: set[str] = set()
_filters_cache: dict[str, frozenset[str]] = {}
_remix_ffmpeg_cache: str | None = None


class MediaProbeError(RuntimeError):
    """媒体流探测或抽帧异常。"""


def ffmpeg_creation_kwargs() -> dict[str, Any]:
    """Windows 下强制隐藏控制台黑框并阻断标准输入挂起。"""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def detect_ffmpeg_filters(exe: str | None = None) -> frozenset[str]:
    """探测并缓存指定 FFmpeg 可执行文件内置支持的全部滤镜名（用于自动适配无 libass / cas 的精简构建）。"""
    target = (exe or find_ffmpeg() or "").strip()
    if not target:
        return frozenset()
    with _hw_lock:
        cached = _filters_cache.get(target)
        if cached is not None:
            return cached

    found: set[str] = set()
    try:
        res = subprocess.run(
            [target, "-nostdin", "-hide_banner", "-filters"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6.0,
            **ffmpeg_creation_kwargs(),
        )
        out_txt = (res.stdout or b"").decode("utf-8", errors="ignore")
        for line in out_txt.splitlines():
            m = _FILTER_LINE_RE.match(line)
            if m:
                found.add(m.group(1).lower())
    except Exception:
        pass

    result = frozenset(found)
    with _hw_lock:
        _filters_cache[target] = result
    return result


def ffmpeg_supports_filter(filter_name: str, exe: str | None = None) -> bool:
    """判断指定 FFmpeg 是否支持某滤镜（例如 ass / cas / unsharp）。"""
    name = (filter_name or "").strip().lower()
    if not name:
        return False
    return name in detect_ffmpeg_filters(exe)


def resolve_remix_ffmpeg() -> str:
    """优先返回支持 libass（ass 字幕滤镜）的 FFmpeg，兼容 macOS 打包版及精简 PATH 构建。"""
    global _remix_ffmpeg_cache
    with _hw_lock:
        if _remix_ffmpeg_cache and Path(_remix_ffmpeg_cache).is_file():
            return _remix_ffmpeg_cache

    primary = (find_ffmpeg() or "").strip()
    if primary and Path(primary).is_file() and ffmpeg_supports_filter("ass", primary):
        with _hw_lock:
            _remix_ffmpeg_cache = primary
        return primary

    # 若默认 FFmpeg 不含 libass（如 macOS imageio-ffmpeg 或精简 Conda FFmpeg），尝试探测本机完整版 FFmpeg
    candidates: list[str] = []
    for raw_c in (
        shutil.which("ffmpeg"),
        shutil.which("ffmpeg.exe"),
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/usr/bin/ffmpeg",
    ):
        if raw_c:
            candidates.append(str(raw_c))
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        img_ff = get_ffmpeg_exe()
        if img_ff:
            candidates.append(str(img_ff))
    except Exception:
        pass

    seen: set[str] = {primary} if primary else set()
    chosen = primary
    for cand in candidates:
        c_str = str(cand).strip()
        if not c_str or c_str in seen:
            continue
        seen.add(c_str)
        try:
            if not Path(c_str).is_file():
                continue
        except OSError:
            continue
        if ffmpeg_supports_filter("ass", c_str):
            chosen = c_str
            break
        if not chosen:
            chosen = c_str

    if chosen:
        with _hw_lock:
            _remix_ffmpeg_cache = chosen
    return chosen


def require_ffmpeg() -> str:
    exe = resolve_remix_ffmpeg()
    if not exe:
        raise MediaProbeError("未检测到内置 FFmpeg 运行时，请确认 imageio-ffmpeg 已正常安装")
    return exe


def probe_video_info(media_path: Path, *, timeout: float = 20.0) -> dict[str, Any]:
    """探测视频/音频时长、原始宽高（含旋转修正）、帧率及音视频流存在性。"""
    exe = require_ffmpeg()
    source = media_path.resolve(strict=True)
    res = subprocess.run(
        [exe, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", str(source)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout,
        **ffmpeg_creation_kwargs(),
    )
    stderr_txt = (res.stderr or b"").decode("utf-8", errors="replace")

    duration = 0.0
    m_dur = _DURATION_RE.search(stderr_txt)
    if m_dur:
        h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
        duration = h * 3600.0 + m * 60.0 + s
        if not math.isfinite(duration) or duration < 0:
            duration = 0.0

    video_codec = ""
    width, height = 0, 0
    fps = 30.0
    m_vid = _VIDEO_LINE_RE.search(stderr_txt)
    if m_vid:
        video_codec = m_vid.group(1)
        width, height = int(m_vid.group(2)), int(m_vid.group(3))
        vid_line = stderr_txt[m_vid.start() : m_vid.end() + 120]
        m_fps = _FPS_RE.search(vid_line)
        if m_fps:
            val_fps = float(m_fps.group(1))
            if 1.0 <= val_fps <= 120.0:
                fps = round(val_fps, 2)

    rotation = 0
    m_rot = _ROTATE_RE.search(stderr_txt)
    if m_rot:
        try:
            rotation = int(round(float(m_rot.group(1)))) % 360
        except ValueError:
            rotation = 0
    if rotation in {90, 270} and width > 0 and height > 0:
        width, height = height, width

    m_aud = _AUDIO_LINE_RE.search(stderr_txt)
    audio_codec = m_aud.group(1) if m_aud else ""

    return {
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "rotation": rotation,
        "has_video": bool(m_vid),
        "has_audio": bool(m_aud),
        "video_codec": video_codec,
        "audio_codec": audio_codec,
    }


def detect_hw_encoders(*, force_refresh: bool = False) -> list[str]:
    """执行极轻量 1 帧合成编码探测并缓存本机真实可用的硬件加速编码器列表。"""
    global _hw_encoders_cache
    with _hw_lock:
        if _hw_encoders_cache is not None and not force_refresh:
            return [e for e in _hw_encoders_cache if e not in _bad_hw_encoders]

    exe = find_ffmpeg()
    if not exe:
        return ["libx264"]

    available: list[str] = []
    candidates = ("h264_nvenc", "h264_qsv", "h264_amf")
    with tempfile.TemporaryDirectory(prefix="ch-hwprobe-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, enc in enumerate(candidates):
            if enc in _bad_hw_encoders:
                continue
            out_mp4 = tmp_root / f"probe_{idx}.mp4"
            try:
                res = subprocess.run(
                    [
                        exe,
                        "-nostdin",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=black:s=256x256:d=0.1:r=30",
                        "-frames:v",
                        "1",
                        "-c:v",
                        enc,
                        "-pix_fmt",
                        "yuv420p",
                        "-y",
                        str(out_mp4),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                    **ffmpeg_creation_kwargs(),
                )
                if res.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
                    available.append(enc)
            except Exception:
                continue

    available.append("libx264")
    with _hw_lock:
        _hw_encoders_cache = available
        return [e for e in available if e not in _bad_hw_encoders]


def mark_hw_encoder_failed(encoder: str) -> None:
    """当某硬件编码器在实际尺寸/驱动上运行报错时自动拉黑并无感回退 libx264。"""
    if encoder and encoder != "libx264":
        with _hw_lock:
            _bad_hw_encoders.add(encoder)


def select_video_encoder(hw_accel_pref: str = "auto", *, available: list[str] | None = None) -> str:
    avail = available if available is not None else detect_hw_encoders()
    pref = (hw_accel_pref or "auto").strip().lower()
    if pref == "cpu":
        return "libx264"
    pref_map = {
        "nvenc": "h264_nvenc",
        "qsv": "h264_qsv",
        "amf": "h264_amf",
    }
    if pref in pref_map:
        wanted = pref_map[pref]
        return wanted if wanted in avail else "libx264"
    for candidate in ("h264_nvenc", "h264_qsv", "h264_amf"):
        if candidate in avail:
            return candidate
    return "libx264"


def build_video_encoder_args(encoder: str, *, mode: str = "final") -> list[str]:
    """构建兼容全平台移动端播放的高清晰 H.264 编码参数（强制 bt709 + yuv420p + faststart）。

    mode 支持：
    - intermediate：单分镜缓存/转场中间轨，近无损高码率，杜绝多代压缩糊化
    - final：超清成片输出（默认），高清晰度 + 自适应量化 + High Profile
    - final_balanced：标准极速成片输出，兼顾速度与体积
    - preview：5 秒高清快速预演样片
    """
    is_preview = mode == "preview"
    is_inter = mode == "intermediate"
    is_bal = mode == "final_balanced"
    color_tags = [
        "-colorspace", "bt709",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
    ]
    if encoder == "h264_nvenc":
        if is_inter:
            return [
                "-c:v", "h264_nvenc",
                "-preset", "p4",
                "-tune", "hq",
                "-rc", "vbr",
                "-cq", "14",
                "-b:v", "0",
                "-profile:v", "high",
                *color_tags,
                "-pix_fmt", "yuv420p",
            ]
        cq = "21" if is_preview else ("20" if is_bal else "18")
        preset = "p3" if is_preview else ("p4" if is_bal else "p5")
        args = [
            "-c:v", "h264_nvenc",
            "-preset", preset,
            "-tune", "hq",
            "-rc", "vbr",
            "-cq", cq,
            "-b:v", "0",
            "-spatial-aq", "1",
            "-profile:v", "high",
            *color_tags,
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
        ]
        if not is_preview:
            args.extend(["-temporal-aq", "1"])
        return args
    if encoder == "h264_qsv":
        q = "15" if is_inter else ("21" if is_preview else ("20" if is_bal else "18"))
        args = [
            "-c:v", "h264_qsv",
            "-global_quality", q,
            *color_tags,
            "-pix_fmt", "yuv420p",
        ]
        if not is_inter:
            args.extend(["-movflags", "+faststart"])
        return args
    if encoder == "h264_amf":
        args = [
            "-c:v", "h264_amf",
            "-quality", "speed" if is_preview else ("balanced" if (is_inter or is_bal) else "quality"),
            *color_tags,
            "-pix_fmt", "yuv420p",
        ]
        if is_inter:
            args.extend(["-rc", "cqp", "-qp_i", "15", "-qp_p", "15"])
        else:
            args.extend(["-movflags", "+faststart"])
        return args
    if is_inter:
        return [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "14",
            "-profile:v", "high",
            *color_tags,
            "-pix_fmt", "yuv420p",
        ]
    preset = "veryfast" if is_preview else ("fast" if is_bal else "medium")
    crf = "20" if is_preview else ("19" if is_bal else "17")
    return [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", crf,
        "-profile:v", "high",
        *color_tags,
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]


def detect_scene_cuts(
    video_path: Path,
    *,
    start_sec: float = 0.0,
    end_sec: float = 60.0,
    threshold: float = 8.5,
    timeout: float = 25.0,
) -> list[float]:
    """使用内置 scdet 滤镜检测区间内的镜头切换时间点（秒），用于分镜切点自然吸附。"""
    exe = find_ffmpeg()
    if not exe:
        return []
    source = video_path.resolve(strict=True)
    st = max(0.0, float(start_sec))
    dur = max(1.0, min(90.0, float(end_sec) - st))
    cmd = [
        exe,
        "-nostdin",
        "-hide_banner",
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        f"{st:.2f}",
        "-t",
        f"{dur:.2f}",
        "-i",
        str(source),
        "-an",
        "-sn",
        "-vf",
        f"scale=240:-2,scdet=threshold={threshold:.1f}:sc_pass=1",
        "-f",
        "null",
        "-",
    ]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
            **ffmpeg_creation_kwargs(),
        )
        stderr_txt = (res.stderr or b"").decode("utf-8", errors="replace")
    except Exception:
        return []

    cuts: list[float] = []
    for m in _SCDET_TIME_RE.finditer(stderr_txt):
        try:
            rel_t = float(m.group(1))
            abs_t = round(st + rel_t, 2)
            if not cuts or (abs_t - cuts[-1]) >= 0.35:
                cuts.append(abs_t)
        except ValueError:
            continue
    return cuts


def snap_end_to_scene_cut(
    video_path: Path,
    *,
    start_sec: float,
    ideal_end_sec: float,
    window_sec: float = 1.1,
    total_duration: float = 0.0,
) -> float:
    """在目标结束秒附近 [ideal-window, ideal+window] 寻找最近 scdet 镜头切换点平滑截断。"""
    lo = max(start_sec + 1.0, ideal_end_sec - window_sec)
    hi = ideal_end_sec + window_sec
    if total_duration > 0:
        hi = min(total_duration, hi)
    if hi <= lo + 0.15:
        return round(ideal_end_sec, 2)
    cuts = detect_scene_cuts(video_path, start_sec=lo, end_sec=hi, timeout=12.0)
    if not cuts:
        return round(ideal_end_sec, 2)
    best = min(cuts, key=lambda c: abs(c - ideal_end_sec))
    if best > start_sec + 0.8:
        return round(best, 2)
    return round(ideal_end_sec, 2)


def extract_video_frame_jpg(
    media_path: Path,
    *,
    sec: float = 1.0,
    max_side: int = 960,
    cache_dir: Path | None = None,
    timeout: float = 15.0,
) -> Path:
    """高速抽取指定秒数单帧 JPG（支持图片直转与 SHA-256 磁盘缓存），用于缩略图与封面底图。"""
    source = media_path.resolve(strict=True)
    st_info = source.stat()
    sec_clamped = max(0.0, round(float(sec or 0.0), 2))
    max_side = max(160, min(2160, int(max_side or 960)))

    key_raw = f"{source}|{st_info.st_size}|{st_info.st_mtime_ns}|{sec_clamped}|{max_side}"
    digest = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:28]
    root = (cache_dir or Path("media/remix/.cache")) / "frames"
    root.mkdir(parents=True, exist_ok=True)
    out_jpg = root / f"f_{digest}.jpg"
    if out_jpg.is_file() and out_jpg.stat().st_size > 0:
        return out_jpg

    if source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".avif"}:
        from PIL import Image, ImageOps

        with Image.open(source) as img:
            oriented = ImageOps.exif_transpose(img).convert("RGB")
            oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            oriented.save(out_jpg, format="JPEG", quality=88, optimize=True)
        return out_jpg

    exe = require_ffmpeg()
    cmd = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file,pipe"]
    if sec_clamped > 0:
        cmd.extend(["-ss", f"{sec_clamped:.2f}"])
    cmd.extend([
        "-i", str(source),
        "-frames:v", "1",
        "-vf", f"scale='min({max_side},iw)':-2:flags=lanczos",
        "-q:v", "2",
        "-y", str(out_jpg),
    ])
    res = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        **ffmpeg_creation_kwargs(),
    )
    if res.returncode != 0 or not out_jpg.is_file() or out_jpg.stat().st_size == 0:
        # 若超出视频末尾导致空帧，回退抽取第 0 秒首帧
        res2 = subprocess.run(
            [
                exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-protocol_whitelist", "file,pipe",
                "-i", str(source),
                "-frames:v", "1",
                "-vf", f"scale='min({max_side},iw)':-2:flags=lanczos",
                "-q:v", "2",
                "-y", str(out_jpg),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            **ffmpeg_creation_kwargs(),
        )
        if res2.returncode != 0 or not out_jpg.is_file() or out_jpg.stat().st_size == 0:
            raise MediaProbeError(f"无法从媒体文件抽取预览帧: {source.name}")
    return out_jpg
