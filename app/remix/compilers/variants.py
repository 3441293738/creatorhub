"""矩阵多号「一源多变」独立变体派生编译器。

针对每个目标发布账号独立生成物理文件哈希、像素特征、播放时长与容器元数据均不相同的专属 MP4，
同时按目标平台推荐比例自动适配画幅（横转竖模糊卡片 / 3:4 卡片），并支持按矩阵分组自动叠加 BrandKit 角标。
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import random
import tempfile
from typing import Any

from PIL import Image, ImageOps

from app.db import get_session
from app.models import DouyinAccount

from ..config import IMAGE_EXTS, VIDEO_EXTS, find_brand_kit_for_group, validate_local_media_path
from ..overlay import render_cover_jpg
from ..probe import (
    build_video_encoder_args,
    extract_video_frame_jpg,
    mark_hw_encoder_failed,
    probe_video_info,
    require_ffmpeg,
    select_video_encoder,
)
from ..schema import ASPECT_DIMENSIONS, CanvasSpec, CoverSpec, VariantPolicySpec
from .base import CompileContext, CompileResult, RemixCompileError, TargetCompiler
from .ffmpeg_video import _build_atempo_chain, _run_subprocess_checked

_VERTICAL_PLATFORMS = frozenset({"douyin", "tiktok", "kuaishou", "shipinhao", "instagram"})
_PORTRAIT_34_PLATFORMS = frozenset({"xhs", "rednote"})


def _even(v: float | int) -> int:
    return max(2, int(math.ceil(float(v) / 2.0) * 2))


class MatrixVariantCompiler(TargetCompiler):
    """为矩阵多账号批量派生防重复且适配各平台画幅的专属成片。"""

    def __init__(
        self,
        *,
        source_video_path: Path,
        account_ids: list[int],
        policy: VariantPolicySpec,
        base_cover_path: Path | None = None,
        headline: str = "",
    ) -> None:
        self.source_video_path = source_video_path
        self.account_ids = account_ids
        self.policy = policy
        self.base_cover_path = base_cover_path
        self.headline = headline

    def compile(self, ctx: CompileContext) -> CompileResult:
        exe = require_ffmpeg()
        source = validate_local_media_path(
            self.source_video_path,
            allowed_exts=VIDEO_EXTS,
            label="变体源视频",
            cfg=ctx.settings,
        )
        src_info = probe_video_info(source)
        src_w = max(360, int(src_info.get("width") or 1080))
        src_h = max(360, int(src_info.get("height") or 1920))
        src_dur = max(0.8, float(src_info.get("duration") or 10.0))
        has_audio = bool(src_info.get("has_audio"))

        with get_session() as session:
            acc_map: dict[int, dict[str, Any]] = {}
            for aid in self.account_ids:
                acc = session.get(DouyinAccount, aid)
                if acc:
                    acc_map[aid] = {
                        "id": aid,
                        "platform": acc.platform or "douyin",
                        "group_name": acc.group_name or "",
                        "name": (acc.alias or acc.nickname or f"账号#{aid}").strip(),
                    }
                else:
                    acc_map[aid] = {
                        "id": aid,
                        "platform": "douyin",
                        "group_name": "",
                        "name": f"账号#{aid}",
                    }

        out_root = Path(ctx.settings.output_dir).expanduser().resolve() / "variants" / f"batch_{ctx.job_id}"
        out_root.mkdir(parents=True, exist_ok=True)

        encoder = select_video_encoder(ctx.settings.hw_accel)
        output_paths: list[str] = []
        account_media_map: dict[str, list[str]] = {}
        account_cover_map: dict[str, str] = {}
        total_bytes = 0

        total_accs = len(self.account_ids)
        for idx, aid in enumerate(self.account_ids, 1):
            ctx.check_canceled()
            acc_meta = acc_map[aid]
            pf = acc_meta["platform"]
            pct_start = 8.0 + 86.0 * ((idx - 1) / max(1, total_accs))
            pct_end = 8.0 + 86.0 * (idx / max(1, total_accs))
            ctx.report(pct_start, f"正在派生专属成片 ({idx}/{total_accs})：{acc_meta['name']} ({pf})")

            # 每个账号使用确定性但互不相同的随机种子，确保任何两个账号输出参数与 MD5 均不重合
            seed_bytes = hashlib.sha256(f"ch-var-{ctx.job_id}-{aid}-{idx}".encode("utf-8")).digest()
            rng = random.Random(int.from_bytes(seed_bytes[:8], "big"))

            lo_spd, hi_spd = self.policy.speed_jitter_range
            if abs(hi_spd - lo_spd) < 0.004:
                speed = round(lo_spd + idx * 0.006, 4)
            else:
                slot_w = (hi_spd - lo_spd) / max(1, total_accs)
                speed = round(lo_spd + slot_w * (idx - 1) + rng.uniform(0.001, max(0.002, slot_w * 0.85)), 4)
            speed = max(0.92, min(1.20, speed))

            crop_pct = max(0.008, float(self.policy.subtle_crop_pct or 0.018)) * rng.uniform(0.75, 1.25)
            zoom_factor = 1.0 + min(0.06, crop_pct * 2.0)

            bright = round(rng.uniform(-0.014, 0.016), 4) if self.policy.color_jitter else 0.0
            contrast = round(rng.uniform(1.01, 1.045), 4) if self.policy.color_jitter else 1.0
            sat = round(rng.uniform(1.01, 1.055), 4) if self.policy.color_jitter else 1.0

            # 自动跨平台画幅适配判断
            is_src_landscape = src_w > src_h * 1.12
            reframe_mode = "keep"
            dst_w, dst_h = _even(src_w), _even(src_h)
            if self.policy.auto_platform_aspect and is_src_landscape:
                if pf in _VERTICAL_PLATFORMS:
                    reframe_mode = "blur_card"
                    dst_w, dst_h = ASPECT_DIMENSIONS["9:16"]
                elif pf in _PORTRAIT_34_PLATFORMS:
                    reframe_mode = "blur_card"
                    dst_w, dst_h = ASPECT_DIMENSIONS["3:4"]

            # 检查该账号所属矩阵分组是否绑定了专属 BrandKit 角标
            kit = find_brand_kit_for_group(acc_meta["group_name"], ctx.settings)
            logo_overlay: Path | None = None
            if kit and kit.logo_path.strip():
                try:
                    logo_src = validate_local_media_path(kit.logo_path, allowed_exts=IMAGE_EXTS, cfg=ctx.settings)
                    logo_overlay = self._build_corner_logo_png(
                        logo_src, dst_w, dst_h, kit.logo_corner, out_root / f"_logo_{aid}.png"
                    )
                except Exception:
                    logo_overlay = None

            pts_factor = 1.0 / speed
            scaled_w = _even(dst_w * zoom_factor)
            scaled_h = _even(dst_h * zoom_factor)
            dx = max(0, min(scaled_w - dst_w, int(round((scaled_w - dst_w) * rng.uniform(0.35, 0.65)))))
            dy = max(0, min(scaled_h - dst_h, int(round((scaled_h - dst_h) * rng.uniform(0.35, 0.65)))))

            eq_expr = f"eq=brightness={bright:.4f}:contrast={contrast:.4f}:saturation={sat:.4f}"
            fg_parts: list[str] = []
            inputs: list[str] = ["-i", str(source)]

            if reframe_mode == "blur_card":
                bw_q, bh_q = max(64, _even(dst_w / 4)), max(64, _even(dst_h / 4))
                fg_parts.append(
                    f"[0:v]setpts={pts_factor:.5f}*(PTS-STARTPTS),split=2[bg0][fg0];"
                    f"[bg0]scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase:flags=bilinear,"
                    f"crop={dst_w}:{dst_h}:{dx}:{dy},scale={bw_q}:{bh_q}:flags=bilinear,gblur=sigma=7.0,"
                    f"scale={dst_w}:{dst_h}:flags=bilinear,eq=brightness=-0.10,setsar=1[vbg];"
                    f"[fg0]scale={dst_w}:{dst_h}:force_original_aspect_ratio=decrease:flags=lanczos,{eq_expr},setsar=1[vfg];"
                    f"[vbg][vfg]overlay=(W-w)/2:(H-h)/2[vbase]"
                )
            else:
                fg_parts.append(
                    f"[0:v]setpts={pts_factor:.5f}*(PTS-STARTPTS),"
                    f"scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={dst_w}:{dst_h}:{dx}:{dy},{eq_expr},setsar=1[vbase]"
                )

            cur_v = "vbase"
            if logo_overlay is not None and logo_overlay.is_file():
                inputs.extend(["-i", str(logo_overlay)])
                fg_parts.append(f"[{cur_v}][1:v]overlay=0:0:format=rgb[vlg]")
                cur_v = "vlg"
            fg_parts.append(f"[{cur_v}]scale=out_color_matrix=bt709,format=yuv420p[vout]")

            map_args = ["-map", "[vout]"]
            if has_audio:
                atempo_str = _build_atempo_chain(speed)
                af_chain = f"{atempo_str},aresample=48000" if atempo_str else "aresample=48000"
                fg_parts.append(f"[0:a]{af_chain}[aout]")
                map_args.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
            else:
                map_args.append("-an")

            dest_mp4 = out_root / f"acc_{aid}_{pf}.mp4"
            expected_dur = src_dur / speed

            def _run_var_encode(chosen_enc: str) -> tuple[int, str]:
                enc_args = build_video_encoder_args(chosen_enc, mode="final")
                meta_args = ["-map_metadata", "-1"] if self.policy.strip_metadata else []
                cmd = [
                    exe,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    *inputs,
                    "-filter_complex",
                    ";".join(fg_parts),
                    *map_args,
                    *meta_args,
                    *enc_args,
                    "-y",
                    str(dest_mp4),
                ]
                return _run_subprocess_checked(
                    ctx,
                    cmd,
                    timeout=float(ctx.settings.render_timeout_seconds or 600),
                    progress_duration=expected_dur,
                    progress_range=(pct_start, pct_end),
                    progress_label=f"正在派生 {acc_meta['name']}",
                )

            rc, err_txt = _run_var_encode(encoder)
            if (rc != 0 or not dest_mp4.is_file() or dest_mp4.stat().st_size == 0) and encoder != "libx264":
                mark_hw_encoder_failed(encoder)
                encoder = "libx264"
                dest_mp4.unlink(missing_ok=True)
                rc, err_txt = _run_var_encode("libx264")

            if logo_overlay is not None:
                logo_overlay.unlink(missing_ok=True)

            if rc != 0 or not dest_mp4.is_file() or dest_mp4.stat().st_size == 0:
                raise RemixCompileError(f"账号 {acc_meta['name']} 变体生成失败：{err_txt.strip()[-200:]}")

            resolved_mp4 = str(dest_mp4.resolve())
            output_paths.append(resolved_mp4)
            account_media_map[str(aid)] = [resolved_mp4]
            total_bytes += dest_mp4.stat().st_size

            # 可选生成适配该账号画幅的专属封面图
            if self.policy.per_account_headline or (self.base_cover_path is None and self.headline.strip()):
                try:
                    frame_jpg = extract_video_frame_jpg(
                        dest_mp4,
                        sec=min(1.2, expected_dur * 0.2),
                        max_side=max(dst_w, dst_h),
                        cache_dir=ctx.cache_dir,
                    )
                    themes = ("clean_editorial", "gold_dark", "crimson_pop", "xhs_cream", "cyber_cyan")
                    chosen_theme = (
                        kit.header_theme
                        if kit
                        else ("xhs_cream" if pf in _PORTRAIT_34_PLATFORMS else themes[(idx - 1) % len(themes)])
                    )
                    cov_out = out_root / f"cover_{aid}_{pf}.jpg"
                    render_cover_jpg(
                        frame_jpg,
                        CoverSpec(
                            mode="auto_frame",
                            headline=(self.headline or ctx.spec.project_title)[:36],
                            subheadline="",
                            theme=chosen_theme,
                        ),
                        CanvasSpec(width=dst_w, height=dst_h),
                        out_path=cov_out,
                    )
                    if cov_out.is_file() and cov_out.stat().st_size > 0:
                        account_cover_map[str(aid)] = str(cov_out.resolve())
                except Exception:
                    pass

        return CompileResult(
            output_paths=output_paths,
            duration_seconds=round(src_dur, 2),
            file_size_bytes=total_bytes,
            encoder_used=encoder,
            extra={
                "account_media_map": account_media_map,
                "account_cover_map": account_cover_map,
                "variants_count": len(output_paths),
            },
        )

    def _build_corner_logo_png(self, logo_src: Path, w: int, h: int, corner: str, out_png: Path) -> Path:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        with Image.open(logo_src) as lg:
            rgba = ImageOps.exif_transpose(lg).convert("RGBA")
            max_side = int(min(w, h) * 0.14)
            rgba.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            pad = int(min(w, h) * 0.04)
            lw, lh = rgba.size
            if corner == "top_left":
                pos = (pad, int(h * 0.06))
            elif corner == "bottom_left":
                pos = (pad, int(h * 0.80) - lh)
            elif corner == "bottom_right":
                pos = (w - pad - lw, int(h * 0.80) - lh)
            else:
                pos = (w - pad - lw, int(h * 0.06))
            canvas.alpha_composite(rgba, dest=(max(0, pos[0]), max(0, pos[1])))
        canvas.save(out_png, format="PNG")
        return out_png
