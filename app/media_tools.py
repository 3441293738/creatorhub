"""Bounded local-video preparation using the already bundled FFmpeg runtime.

No NumPy/OpenCV, additional download, or second statically linked FFmpeg suite.
Header parsing is provided by the pinned imageio-ffmpeg dependency; both the
probe and extraction have deadlines and all temporary files are removed.
"""
from contextlib import contextmanager
import base64
import io
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Iterator, Tuple

from app.runtime_tools import find_ffmpeg


class MediaToolError(RuntimeError):
    pass


# Same bounds the agent attachment validator applies to local images: a
# cover is decoded in-process, so its file size and pixel count must be
# refused before PIL allocates the full raster.
MAX_COVER_INPUT_BYTES = 32 * 1024 * 1024
MAX_COVER_PIXELS = 50_000_000


def _check_cover_bounds(file_size: int, width: int, height: int) -> None:
    if file_size > MAX_COVER_INPUT_BYTES:
        raise MediaToolError(
            f"封面图片超过 {MAX_COVER_INPUT_BYTES // (1024 * 1024)} MiB 上限，请压缩后重试。")
    if width <= 0 or height <= 0 or width * height > MAX_COVER_PIXELS:
        raise MediaToolError("封面图片尺寸无效或超过像素上限，请缩小后重试。")


def _image_to_jpeg_bytes(image, *, max_bytes: int = 0) -> bytes:
    """Convert any PIL Image to RGB JPEG bytes, stepping quality down if ``max_bytes`` is set."""
    from PIL import Image, ImageOps

    _check_cover_bounds(0, *image.size)
    img = ImageOps.exif_transpose(image)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        rgb = bg
    elif img.mode != "RGB":
        rgb = img.convert("RGB")
    else:
        rgb = img

    for quality in (92, 85, 76, 68, 58):
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        blob = buf.getvalue()
        if not max_bytes or len(blob) <= max_bytes:
            return blob

    # Still above max_bytes: downscale proportionally
    cur = rgb
    for _ in range(4):
        w, h = cur.size
        if max(w, h) <= 640:
            break
        cur = cur.resize((max(1, int(w * 0.78)), max(1, int(h * 0.78))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        cur.save(buf, format="JPEG", quality=80, optimize=True)
        blob = buf.getvalue()
        if len(blob) <= max_bytes:
            return blob
    return blob


@contextmanager
def prepared_cover_file(
    cover_path: str,
    *,
    max_bytes: int = 0,
    allowed_formats: Tuple[str, ...] = ("JPEG", "PNG"),
) -> Iterator[Tuple[str, Tuple[int, int]]]:
    """Ensure a local cover image is a valid JPEG/PNG (converting WEBP/mismatched/oversized files).

    Yields ``(upload_path, (width, height))`` and cleans up any temporary transcoded file on exit.
    """
    resolved = Path(cover_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"自定义封面文件不存在: {cover_path}")

    allowed_upper = {fmt.upper() for fmt in allowed_formats}
    ext_map = {"JPEG": {".jpg", ".jpeg"}, "PNG": {".png"}}
    width, height = 0, 0
    needs_convert = False
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None

    try:
        from PIL import Image

        file_size = resolved.stat().st_size
        with Image.open(resolved) as img:
            width, height = img.size
            _check_cover_bounds(file_size, width, height)
            real_fmt = str(img.format or "").upper()
            ext_ok = resolved.suffix.lower() in ext_map.get(real_fmt, set())
            size_ok = (not max_bytes) or (file_size <= max_bytes)
            needs_convert = real_fmt not in allowed_upper or not ext_ok or not size_ok
            if not needs_convert:
                img.verify()
        if needs_convert:
            with Image.open(resolved) as img:
                jpeg_bytes = _image_to_jpeg_bytes(img, max_bytes=max_bytes)
            tmp_dir = tempfile.TemporaryDirectory(prefix="creatorhub-cover-")
            out_path = Path(tmp_dir.name) / "cover.jpg"
            out_path.write_bytes(jpeg_bytes)
            upload_path = str(out_path)
        else:
            upload_path = str(resolved)
    except MediaToolError:
        if tmp_dir is not None:
            tmp_dir.cleanup()
        raise
    except Exception as exc:
        if tmp_dir is not None:
            tmp_dir.cleanup()
        # Fail closed: uploading the original here would silently bypass the
        # format/size validation this helper exists to enforce.
        raise MediaToolError(f"封面图片无效或已损坏: {resolved.name}") from exc

    try:
        yield upload_path, (width, height)
    finally:
        if tmp_dir is not None:
            try:
                tmp_dir.cleanup()
            except Exception:
                pass


def cover_to_data_uri(cover_path: str, *, max_bytes: int = 4_800_000) -> str:
    """Read a cover image and encode it as an accurate ``data:image/...;base64,...`` URI."""
    resolved = Path(cover_path).resolve()
    _check_cover_bounds(resolved.stat().st_size, 1, 1)
    raw = resolved.read_bytes()
    mime = "image/jpeg"
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as img:
            _check_cover_bounds(0, *img.size)
            real_fmt = str(img.format or "").upper()
            if real_fmt in {"PNG", "JPEG"} and (not max_bytes or len(raw) <= max_bytes):
                img.verify()
                mime = "image/png" if real_fmt == "PNG" else "image/jpeg"
            else:
                raw = _image_to_jpeg_bytes(img, max_bytes=max_bytes)
                mime = "image/jpeg"
    except MediaToolError:
        raise
    except Exception as exc:
        raise MediaToolError(f"封面图片无效或已损坏: {resolved.name}") from exc
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def video_cover_and_meta(source, *, timeout=30, max_pixels=50_000_000):
    from PIL import Image
    from imageio_ffmpeg._parsing import parse_ffmpeg_header

    executable = find_ffmpeg()
    if not executable:
        raise MediaToolError("视频处理组件缺失，请重新安装完整安装包。")
    source = Path(source).resolve(strict=True)
    deadline = time.monotonic() + timeout
    base = [executable, "-nostdin", "-hide_banner", "-protocol_whitelist", "file,pipe",
            "-i", str(source)]
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with tempfile.TemporaryDirectory(prefix="creatorhub-video-") as directory:
        root = Path(directory)
        def run(args):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MediaToolError("视频处理超时，请检查文件后重试。")
            try:
                with (root / "ffmpeg.log").open("w+b") as log:
                    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=log, timeout=remaining, **flags)
                    log.seek(0)
                    header = log.read(256 * 1024).decode("utf-8", errors="replace")
                return result.returncode, header
            except subprocess.TimeoutExpired as exc:
                raise MediaToolError("视频处理超时，请检查文件后重试。") from exc

        # No output means FFmpeg exits nonzero after inspecting the input; no
        # frame is decoded before checking the original pixel dimensions.
        _, header = run(base)
        try:
            meta = parse_ffmpeg_header(header)
            width, height = meta["source_size"]
            fps, seconds = float(meta["fps"]), float(meta["duration"])
            if width <= 0 or height <= 0 or width * height > max_pixels:
                raise MediaToolError("视频像素数超过本项目资源上限。")
            if not all(math.isfinite(n) and n >= 0 for n in (fps, seconds)):
                raise ValueError("invalid media metadata")
        except (IndexError, KeyError, AttributeError, TypeError, ValueError) as exc:
            raise MediaToolError("视频元信息读取失败，请检查视频格式。") from exc

        cover = root / "cover.jpg"
        code, _ = run(base + ["-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn",
                              "-threads", "1", "-q:v", "2", "-update", "1", "-y", str(cover)])
        if code or not cover.is_file() or not 0 < cover.stat().st_size <= 32 * 1024 * 1024:
            raise MediaToolError("视频封面提取失败，请检查视频文件。")
        blob = cover.read_bytes()
        try:
            with Image.open(io.BytesIO(blob), formats=("JPEG",)) as image:
                # FFmpeg applies display rotation; describe the oriented frame.
                width, height = image.size
                if width * height > max_pixels:
                    raise MediaToolError("视频像素数超过本项目资源上限。")
                image.verify()
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise MediaToolError("视频封面校验失败。") from exc
        duration = round(seconds * 1000)
        return blob, {
            "video": {"bitrate": None, "colour_primaries": "BT.709", "duration": duration,
                      "format": "AVC", "frame_rate": round(fps, 3), "height": height,
                      "matrix_coefficients": "BT.709", "rotation": 0,
                      "transfer_characteristics": "BT.709", "width": width},
            "audio": {"bitrate": None, "channels": 2, "duration": duration,
                      "format": "AAC", "sampling_rate": 48000},
        }
