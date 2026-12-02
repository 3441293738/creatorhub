"""视频 / 蓝图分镜 → 图文轮播卡片编译器（小红书 3:4 / IG 1:1 / 竖版套图）。"""
from __future__ import annotations

from pathlib import Path

from ..config import IMAGE_EXTS, VIDEO_EXTS, validate_local_media_path
from ..overlay import render_cover_jpg
from ..probe import extract_video_frame_jpg
from ..schema import ASPECT_DIMENSIONS, CanvasSpec, CoverSpec
from .base import CompileContext, CompileResult, RemixCompileError, TargetCompiler


class CarouselCompiler(TargetCompiler):
    """抽取各分镜高光帧并使用 Pillow 2x 超采样排版生成小红书/IG 图文轮播套图。"""

    def compile(self, ctx: CompileContext) -> CompileResult:
        spec = ctx.spec
        enabled_scenes = [sc for sc in spec.scenes if sc.enabled]
        if not enabled_scenes:
            raise RemixCompileError("当前工程没有启用的分镜，无法生成图文轮播")

        max_slides = max(1, min(18, int(spec.carousel.max_slides or 6)))
        target_w, target_h = ASPECT_DIMENSIONS.get(spec.carousel.aspect, (1080, 1440))
        slide_canvas = CanvasSpec(aspect=spec.carousel.aspect, width=target_w, height=target_h)

        out_dir = ctx.project_dir / f"carousel_{ctx.job_id}"
        out_dir.mkdir(parents=True, exist_ok=True)

        selected = enabled_scenes[:max_slides]
        slide_paths: list[str] = []
        total_bytes = 0

        for idx, sc in enumerate(selected, 1):
            ctx.check_canceled()
            pct = 12.0 + 82.0 * (idx / max(1, len(selected)))
            ctx.report(pct, f"正在排版图文卡片 ({idx}/{len(selected)})…")

            vis = sc.visual
            src = validate_local_media_path(
                vis.source_path,
                allowed_exts=VIDEO_EXTS | IMAGE_EXTS,
                label=f"图文卡 {idx} 素材",
                cfg=ctx.settings,
            )
            mid_sec = (float(vis.start_sec) + float(vis.end_sec)) / 2.0
            base_frame = extract_video_frame_jpg(
                src,
                sec=mid_sec,
                max_side=max(target_w, target_h),
                cache_dir=ctx.cache_dir,
            )
            headline = (
                spec.header_bar.title or spec.cover.headline or spec.project_title
                if idx == 1
                else (sc.callout.text or sc.label or f"要点 {idx}")
            )
            subline = (
                spec.header_bar.subtitle if idx == 1 else (sc.narration.text or "")[:44]
            )
            slide_jpg = out_dir / f"slide_{idx:02d}.jpg"
            render_cover_jpg(
                base_frame,
                CoverSpec(
                    mode="auto_frame",
                    headline=headline[:34],
                    subheadline=subline[:42],
                    theme=spec.carousel.theme,
                ),
                slide_canvas,
                font_name=spec.subtitles.font_name,
                out_path=slide_jpg,
            )
            slide_paths.append(str(slide_jpg.resolve()))
            total_bytes += slide_jpg.stat().st_size

        return CompileResult(
            output_paths=slide_paths,
            cover_path=slide_paths[0] if slide_paths else "",
            duration_seconds=0.0,
            file_size_bytes=total_bytes,
            encoder_used="pillow_carousel_2x",
        )
