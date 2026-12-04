"""FFmpeg 视频渲染编译器（跨平台画幅适配、模糊底框、水印遮罩、音画对轨、xfade、Pillow 2x 叠层、ASS 字幕、侧链闪避混音与硬编无感降级）。"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from ..config import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, validate_local_media_path
from ..overlay import (
    THEME_PALETTES,
    render_cover_jpg,
    render_frame_chrome_png,
    render_scene_callout_png,
    render_subtitle_overlay_concat,
    render_title_card_layers,
    render_title_card_png,
)
from ..probe import (
    build_video_encoder_args,
    extract_video_frame_jpg,
    ffmpeg_creation_kwargs,
    ffmpeg_supports_filter,
    mark_hw_encoder_failed,
    probe_video_info,
    require_ffmpeg,
    select_video_encoder,
    snap_end_to_scene_cut,
)
from ..schema import RemixScene, RemixSpec, WatermarkMaskSpec
from ..subtitle import TimedSubtitleInput, build_subtitle_cue_items, generate_ass_subtitles
from .base import CompileContext, CompileResult, RemixCanceledError, RemixCompileError, TargetCompiler


@dataclass
class _PreparedScene:
    scene: RemixScene
    video_path: Path
    audio_path: Path
    duration_sec: float
    has_voice: bool
    source_media_path: Path | None
    actual_start_sec: float
    actual_end_sec: float
    is_title_card: bool = False


def _ensure_feathered_mask_png(w: int, h: int, cache_dir: Path) -> Path:
    """生成边缘柔和羽化的圆角矩形灰度 Alpha 遮罩，用于旧字幕擦除无硬边过渡。"""
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / f"feather_v1_{w}x{h}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    pad_x = max(4, min(32, int(round(w * 0.04))))
    pad_y = max(4, min(28, int(round(h * 0.14))))
    if w - pad_x * 2 <= 4:
        pad_x = 2
    if h - pad_y * 2 <= 4:
        pad_y = 2
    radius = max(6, min((h - pad_y * 2) // 2, 24))
    draw.rounded_rectangle((pad_x, pad_y, w - pad_x, h - pad_y), radius=radius, fill=255)
    blur_r = max(3.0, min(18.0, min(pad_x, pad_y) * 0.62))
    mask = mask.filter(ImageFilter.GaussianBlur(radius=blur_r))
    mask.save(out_png, format="PNG")
    return out_png


def _ensure_rounded_card_assets(
    fg_w: int,
    fg_h: int,
    canvas_w: int,
    canvas_h: int,
    cache_dir: Path,
) -> tuple[Path, Path]:
    """生成跨比例悬浮圆角视频卡所需的 2x 超采样抗锯齿遮罩与弥散阴影/细玻璃描边底图。"""
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    sig = f"rcard_v1_{fg_w}x{fg_h}_in_{canvas_w}x{canvas_h}"
    alpha_png = out_dir / f"{sig}_alpha.png"
    shadow_png = out_dir / f"{sig}_shadow.png"
    if (
        alpha_png.is_file()
        and alpha_png.stat().st_size > 0
        and shadow_png.is_file()
        and shadow_png.stat().st_size > 0
    ):
        return alpha_png, shadow_png

    scale = 2
    radius_1x = max(14, min(36, int(round(min(canvas_w, canvas_h) * 0.026))))
    radius_2x = radius_1x * scale

    # 1) 2x 超采样抗锯齿圆角灰度遮罩（匹配 fg_w x fg_h）
    mask_2x = Image.new("L", (fg_w * scale, fg_h * scale), 0)
    ImageDraw.Draw(mask_2x).rounded_rectangle(
        (0, 0, fg_w * scale - 1, fg_h * scale - 1),
        radius=radius_2x,
        fill=255,
    )
    mask_1x = mask_2x.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
    mask_1x.save(alpha_png, format="PNG")

    # 2) 全画幅弥散柔影 + 精致 1px 半透玻璃外沿高光线
    w2, h2 = canvas_w * scale, canvas_h * scale
    fx2 = max(0, (canvas_w - fg_w) // 2) * scale
    fy2 = max(0, (canvas_h - fg_h) // 2) * scale
    fw2, fh2 = fg_w * scale, fg_h * scale

    shadow_2x = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    off_y = max(16, int(round(min(w2, h2) * 0.013)))
    blur_r = max(24, int(round(min(w2, h2) * 0.024)))
    ImageDraw.Draw(shadow_2x).rounded_rectangle(
        (fx2, fy2 + off_y, fx2 + fw2, fy2 + fh2 + off_y),
        radius=radius_2x,
        fill=(8, 7, 6, 165),
    )
    shadow_2x = shadow_2x.filter(ImageFilter.GaussianBlur(radius=blur_r))

    rim_2x = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    ImageDraw.Draw(rim_2x).rounded_rectangle(
        (max(0, fx2 - 2), max(0, fy2 - 2), min(w2 - 1, fx2 + fw2 + 1), min(h2 - 1, fy2 + fh2 + 1)),
        radius=radius_2x + 2,
        outline=(255, 252, 245, 78),
        width=3,
    )
    composed = Image.alpha_composite(shadow_2x, rim_2x)
    composed.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(shadow_png, format="PNG", optimize=True)
    return alpha_png, shadow_png


def _merge_time_spans(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda x: x[0])
    merged: list[tuple[float, float]] = [ordered[0]]
    for st, ed in ordered[1:]:
        prev_st, prev_ed = merged[-1]
        if st <= prev_ed + 0.06:
            merged[-1] = (prev_st, max(prev_ed, ed))
        else:
            merged.append((st, ed))
    return merged


def _even(val: float | int) -> int:
    return max(2, int(math.ceil(float(val) / 2.0) * 2))


def _extract_ffmpeg_error_summary(stderr_txt: str, *, max_len: int = 280) -> str:
    """优先提取 FFmpeg 报错的首要根因行（如 No such filter / Permission denied），避免尾截断丢失关键原因。"""
    lines = [ln.strip() for ln in (stderr_txt or "").splitlines() if ln.strip()]
    if not lines:
        return "未知 FFmpeg 渲染错误"
    priority_keys = (
        "no such filter",
        "option not found",
        "error initializing",
        "could not",
        "permission denied",
        "no such file",
        "invalid data",
        "cannot",
        "failed",
    )
    picked: list[str] = []
    for ln in lines:
        low = ln.lower()
        if any(k in low for k in priority_keys):
            if "error parsing filterchain" in low and picked:
                continue
            picked.append(ln)
            if len(" | ".join(picked)) >= max_len:
                break
    if picked:
        return " | ".join(picked)[:max_len]
    return "\n".join(lines[-4:])[-max_len:]


def _build_atempo_chain(tempo: float) -> str:
    """构建安全的 FFmpeg atempo 级联滤镜（单级限制在 [0.5, 2.0]）。"""
    t = max(0.5, min(4.0, float(tempo)))
    if abs(t - 1.0) < 0.008:
        return ""
    stages: list[str] = []
    while t > 2.0:
        stages.append("atempo=2.0")
        t /= 2.0
    while t < 0.5:
        stages.append("atempo=0.5")
        t /= 0.5
    stages.append(f"atempo={t:.4f}")
    return ",".join(stages)


def _color_preset_filter(preset: str) -> str:
    if preset == "clean_vivid":
        return "eq=contrast=1.04:saturation=1.07:brightness=0.010:gamma=1.01"
    if preset == "warm_film":
        return "eq=contrast=1.05:saturation=1.04:brightness=0.008:gamma=1.02,colorbalance=rs=0.025:gs=0.008:bs=-0.022:rm=0.012:bm=-0.012"
    if preset == "cool_tech":
        return "eq=contrast=1.05:saturation=0.98:brightness=0.005,colorbalance=rs=-0.022:gs=0.005:bs=0.032:rm=-0.010:bm=0.015"
    if preset == "high_contrast":
        return "eq=contrast=1.11:saturation=1.06:gamma=0.98"
    return ""


def _run_subprocess_checked(
    ctx: CompileContext,
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 300.0,
    progress_duration: float = 0.0,
    progress_range: tuple[float, float] | None = None,
    progress_label: str = "正在合成视频画面…",
) -> tuple[int, str]:
    """受控启动 FFmpeg 子进程：支持实时 -progress 进度解析、超时强杀与即时取消。"""
    ctx.check_canceled()
    deadline = time.monotonic() + max(10.0, float(timeout))
    stderr_file = tempfile.NamedTemporaryFile(prefix="ch-fferr-", suffix=".log", delete=False)
    stderr_path = Path(stderr_file.name)
    stderr_file.close()

    use_progress_pipe = progress_duration > 0.2 and progress_range is not None
    full_cmd = list(cmd)
    if use_progress_pipe:
        # 将 -progress pipe:1 插入输出路径之前
        full_cmd = [full_cmd[0], "-progress", "pipe:1", "-nostats", *full_cmd[1:]]

    proc: subprocess.Popen | None = None
    try:
        with stderr_path.open("wb") as err_fh:
            proc = subprocess.Popen(
                full_cmd,
                cwd=str(cwd) if cwd else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if use_progress_pipe else subprocess.DEVNULL,
                stderr=err_fh,
                **ffmpeg_creation_kwargs(),
            )
            ctx.register_proc(proc)

            if use_progress_pipe and proc.stdout is not None and progress_range is not None:
                p_lo, p_hi = progress_range
                while True:
                    ctx.check_canceled()
                    if time.monotonic() > deadline:
                        proc.kill()
                        raise RemixCompileError("FFmpeg 渲染超时，请缩短视频时长或切换硬件加速设置")
                    raw_line = proc.stdout.readline()
                    if not raw_line:
                        if proc.poll() is not None:
                            break
                        time.sleep(0.04)
                        continue
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                        val_str = line.split("=", 1)[1].strip()
                        if val_str.lstrip("-").isdigit():
                            cur_sec = max(0.0, int(val_str) / 1_000_000.0)
                            ratio = min(0.99, cur_sec / max(0.5, progress_duration))
                            pct = p_lo + (p_hi - p_lo) * ratio
                            ctx.report(pct, f"{progress_label} {int(round(ratio * 100))}%")
            else:
                while proc.poll() is None:
                    ctx.check_canceled()
                    if time.monotonic() > deadline:
                        proc.kill()
                        raise RemixCompileError("FFmpeg 片段处理超时")
                    time.sleep(0.08)

            rc = proc.wait(timeout=5.0)
        stderr_txt = stderr_path.read_bytes()[:256 * 1024].decode("utf-8", errors="replace")
        return rc, stderr_txt
    except RemixCanceledError:
        if proc is not None and proc.poll() is None:
            proc.kill()
        raise
    finally:
        if proc is not None:
            ctx.unregister_proc(proc)
        stderr_path.unlink(missing_ok=True)


class FFmpegVideoCompiler(TargetCompiler):
    """将 RemixSpec v1 编译为高品质 MP4 成片或 5 秒极速预演样片。"""

    def compile(self, ctx: CompileContext) -> CompileResult:
        exe = require_ffmpeg()
        is_preview = ctx.job_kind == "render_preview"
        spec = ctx.spec

        min_side = min(spec.canvas.width, spec.canvas.height)
        quality_preset = str(getattr(spec.canvas, "quality_preset", "high") or "high")
        if is_preview and min_side > 720:
            scale_ratio = 720.0 / float(min_side)
        elif (not is_preview) and quality_preset == "balanced" and min_side > 720:
            scale_ratio = 720.0 / float(min_side)
        else:
            scale_ratio = 1.0
        canvas_w = _even(spec.canvas.width * scale_ratio)
        canvas_h = _even(spec.canvas.height * scale_ratio)
        fps = int(spec.canvas.fps or 30)

        enabled_scenes = [sc for sc in spec.scenes if sc.enabled]
        if not enabled_scenes:
            raise RemixCompileError("当前工程没有启用的分镜片段，请至少保留 1 个分镜")

        # 5 秒极速预演仅取前 1~2 个分镜并限制总时长约 5.5 秒
        if is_preview:
            preview_scenes: list[RemixScene] = []
            acc_dur = 0.0
            for sc in enabled_scenes:
                sc_copy = sc.model_copy(deep=True)
                span = max(1.0, sc_copy.visual.end_sec - sc_copy.visual.start_sec)
                rem_budget = max(1.5, 5.6 - acc_dur)
                if span > rem_budget:
                    sc_copy.visual.end_sec = round(sc_copy.visual.start_sec + rem_budget, 2)
                preview_scenes.append(sc_copy)
                acc_dur += (sc_copy.visual.end_sec - sc_copy.visual.start_sec) / max(0.5, sc_copy.visual.speed)
                if acc_dur >= 5.2 or len(preview_scenes) >= 2:
                    break
            working_scenes = preview_scenes
        else:
            working_scenes = enabled_scenes

        ctx.project_dir.mkdir(parents=True, exist_ok=True)
        clips_cache_dir = ctx.cache_dir / "clips"
        clips_cache_dir.mkdir(parents=True, exist_ok=True)

        encoder = select_video_encoder("cpu" if is_preview else ctx.settings.hw_accel)

        with tempfile.TemporaryDirectory(prefix=f"ch-remix-j{ctx.job_id}-") as tmp_str:
            work_dir = Path(tmp_str)
            ctx.report(8.0, "正在校验媒体源与计算音画时间轴…")

            # 探测工程主原声轨（用于 B-Roll 空镜替换或章节金句卡期间保持原片人声不断流）
            fallback_audio_source: Path | None = None
            for sc_cand in spec.scenes:
                raw_sp = (sc_cand.audio_source_path or sc_cand.visual.source_path or "").strip()
                if not raw_sp:
                    continue
                try:
                    p_cand = validate_local_media_path(
                        raw_sp,
                        allowed_exts=VIDEO_EXTS | AUDIO_EXTS,
                        label="主原声参考源",
                        cfg=ctx.settings,
                    )
                    if p_cand.suffix.lower() in AUDIO_EXTS:
                        fallback_audio_source = p_cand
                        break
                    p_info = probe_video_info(p_cand)
                    if p_info.get("has_audio"):
                        fallback_audio_source = p_cand
                        break
                except Exception:
                    continue

            prepared_list: list[_PreparedScene] = []
            total_sc = len(working_scenes)

            for idx, sc in enumerate(working_scenes, 1):
                ctx.check_canceled()
                pct_base = 10.0 + 38.0 * ((idx - 1) / max(1, total_sc))
                pct_next = 10.0 + 38.0 * (idx / max(1, total_sc))
                ctx.report(pct_base, f"正在预处理分镜画面 ({idx}/{total_sc})：{sc.label}")
                prep = self._prepare_single_scene(
                    ctx,
                    exe=exe,
                    scene=sc,
                    spec=spec,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                    fps=fps,
                    scale_ratio=scale_ratio,
                    encoder=encoder,
                    is_preview=is_preview,
                    clips_cache_dir=clips_cache_dir,
                    work_dir=work_dir,
                    index=idx,
                    total_scenes=total_sc,
                    fallback_audio_source=fallback_audio_source,
                    progress_range=(pct_base, pct_next),
                )
                prepared_list.append(prep)

            # 可选品牌片头 / 片尾（仅正式成片拼接）
            if not is_preview:
                if spec.brand_assets.intro_path.strip():
                    intro_prep = self._prepare_aux_clip(
                        ctx, exe, spec.brand_assets.intro_path, canvas_w, canvas_h, fps, work_dir, "intro"
                    )
                    if intro_prep:
                        prepared_list.insert(0, intro_prep)
                if spec.brand_assets.outro_path.strip():
                    outro_prep = self._prepare_aux_clip(
                        ctx, exe, spec.brand_assets.outro_path, canvas_w, canvas_h, fps, work_dir, "outro"
                    )
                    if outro_prep:
                        prepared_list.append(outro_prep)

            # 计算精确时间轴与转场偏移，生成 ASS 字幕（观点海报卡自带排版文字，自动去重不叠底字幕与顶框）
            ctx.report(50.0, "正在排版 2x 超清视觉叠层与动态安全区字幕…")
            use_xfade = (
                not is_preview
                and 2 <= len(prepared_list) <= 10
                and any(
                    p.scene.transition_out.type != "none" and p.scene.transition_out.duration_sec >= 0.12
                    for p in prepared_list[:-1]
                )
            )

            timed_subs: list[TimedSubtitleInput] = []
            scene_spans: list[tuple[float, float, bool]] = []
            timeline_cursor = 0.0
            for idx, p in enumerate(prepared_list):
                sc_start = timeline_cursor
                sc_end = sc_start + p.duration_sec
                scene_spans.append((round(sc_start, 3), round(sc_end, 3), p.is_title_card))
                sub_txt = (p.scene.narration.text or "").strip()
                if sub_txt and (not p.is_title_card) and p.scene.id not in {"__intro__", "__outro__"}:
                    timed_subs.append(
                        TimedSubtitleInput(
                            scene_id=p.scene.id,
                            start_sec=round(sc_start, 3),
                            end_sec=round(max(sc_start + 0.25, sc_end - 0.05), 3),
                            text=sub_txt,
                            bilingual_text=p.scene.narration.bilingual_text,
                            cues=list(p.scene.narration.cues or []),
                        )
                    )
                overlap = 0.0
                if use_xfade and idx < len(prepared_list) - 1:
                    tr = p.scene.transition_out
                    if tr.type != "none" and tr.duration_sec >= 0.12:
                        overlap = min(tr.duration_sec, p.duration_sec * 0.35, prepared_list[idx + 1].duration_sec * 0.35)
                timeline_cursor = sc_end - overlap

            total_duration = max(0.5, round(timeline_cursor, 3))

            # 拆分动态入场标题层（支持首屏滑入与前 4 秒片头自动淡出）与常驻底栏/Logo 层，海报卡片段自动避让
            non_card_spans = [(st, ed) for (st, ed, is_tc) in scene_spans if not is_tc]
            chrome_enable_expr = ""
            local_header_name = ""
            local_static_chrome_name = ""
            first_non_card_start = non_card_spans[0][0] if non_card_spans else 0.0
            if non_card_spans:
                if len(non_card_spans) < len(scene_spans):
                    merged_nc = _merge_time_spans(non_card_spans)
                    chrome_enable_expr = "+".join(f"between(t,{st:.3f},{ed:.3f})" for st, ed in merged_nc)

                header_png = render_frame_chrome_png(
                    spec,
                    cache_dir=ctx.cache_dir,
                    include_header=True,
                    include_static=False,
                )
                if header_png is not None and header_png.is_file():
                    local_hdr = work_dir / "header.png"
                    if scale_ratio != 1.0:
                        with Image.open(header_png) as h_im:
                            h_im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(local_hdr, format="PNG")
                    else:
                        shutil.copy2(header_png, local_hdr)
                    local_header_name = "header.png"

                static_png = render_frame_chrome_png(
                    spec,
                    cache_dir=ctx.cache_dir,
                    include_header=False,
                    include_static=True,
                )
                if static_png is not None and static_png.is_file():
                    local_st = work_dir / "static_chrome.png"
                    if scale_ratio != 1.0:
                        with Image.open(static_png) as s_im:
                            s_im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(local_st, format="PNG")
                    else:
                        shutil.copy2(static_png, local_st)
                    local_static_chrome_name = "static_chrome.png"

            # 生成 ASS 字幕与结构化字幕条目（当 FFmpeg 缺少 libass 时自动切换 Pillow 2x 透明字幕轨兜底）
            cue_items = build_subtitle_cue_items(spec, timed_subs)
            ass_local = work_dir / "subtitles.ass"
            ass_generated = generate_ass_subtitles(
                spec,
                timed_subs,
                out_path=ass_local,
                scale_ratio=scale_ratio,
            )
            saved_ass_path = ""
            if ass_generated is not None and not is_preview:
                saved_ass_dest = ctx.project_dir / f"subtitles_{ctx.job_id}.ass"
                shutil.copy2(ass_generated, saved_ass_dest)
                saved_ass_path = str(saved_ass_dest.resolve())

            # 组装主视频与主人声轨
            joined_video, joined_voice = self._join_scenes(
                ctx,
                exe=exe,
                prepared=prepared_list,
                use_xfade=use_xfade,
                fps=fps,
                work_dir=work_dir,
            )

            out_filename = "preview_720p.mp4" if is_preview else f"final_{ctx.job_id}.mp4"
            final_mp4 = ctx.project_dir / out_filename
            temp_final_mp4 = work_dir / "output_final.mp4"

            actual_encoder = self._encode_master(
                ctx,
                exe=exe,
                joined_video=joined_video,
                joined_voice=joined_voice,
                has_any_voice=any(p.has_voice for p in prepared_list),
                local_header_name=local_header_name,
                local_static_chrome_name=local_static_chrome_name,
                chrome_enable_expr=chrome_enable_expr,
                first_non_card_start=first_non_card_start,
                has_non_card_scenes=bool(non_card_spans),
                has_ass=ass_generated is not None,
                timed_cues=cue_items,
                spec=spec,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                fps=fps,
                scale_ratio=scale_ratio,
                total_duration=total_duration,
                encoder=encoder,
                is_preview=is_preview,
                quality_preset=quality_preset,
                work_dir=work_dir,
                out_mp4=temp_final_mp4,
            )

            shutil.move(str(temp_final_mp4), str(final_mp4))
            final_resolved = final_mp4.resolve()
            file_size = final_resolved.stat().st_size

            cover_path_str = ""
            if not is_preview and spec.cover.mode != "none":
                ctx.report(96.0, "正在合成高清爆款封面…")
                cover_dest = ctx.project_dir / f"cover_{ctx.job_id}.jpg"
                try:
                    if spec.cover.mode == "custom_image" and spec.cover.custom_path.strip():
                        base_img = validate_local_media_path(
                            spec.cover.custom_path,
                            allowed_exts=IMAGE_EXTS,
                            label="自定义封面底图",
                            cfg=ctx.settings,
                        )
                        render_cover_jpg(
                            base_img,
                            spec.cover,
                            spec.canvas,
                            font_name=spec.subtitles.font_name,
                            out_path=cover_dest,
                        )
                    else:
                        frame_t = min(max(0.1, float(spec.cover.frame_sec)), max(0.1, total_duration - 0.2))
                        frame_is_tcard = any(
                            is_tc and (st - 0.05) <= frame_t <= (ed + 0.05)
                            for (st, ed, is_tc) in scene_spans
                        )
                        # 从未烧录顶框与字幕的干净主画面轨（joined_video）抽帧，彻底杜绝封面大字叠穿视频字幕
                        clean_src_video = joined_video if joined_video.is_file() else final_resolved
                        base_img = extract_video_frame_jpg(
                            clean_src_video,
                            sec=frame_t,
                            max_side=max(spec.canvas.width, spec.canvas.height),
                            cache_dir=ctx.cache_dir,
                        )
                        if frame_is_tcard:
                            # 观点海报卡本身已是完整高清封面排版，直接高质量输出不重复叠大字
                            with Image.open(base_img) as card_im:
                                card_rgb = ImageOps.fit(
                                    card_im.convert("RGB"),
                                    (spec.canvas.width, spec.canvas.height),
                                    method=Image.Resampling.LANCZOS,
                                )
                                cover_dest.parent.mkdir(parents=True, exist_ok=True)
                                card_rgb.save(cover_dest, format="JPEG", quality=94, optimize=True)
                        else:
                            render_cover_jpg(
                                base_img,
                                spec.cover,
                                spec.canvas,
                                font_name=spec.subtitles.font_name,
                                out_path=cover_dest,
                            )
                    if cover_dest.is_file() and cover_dest.stat().st_size > 0:
                        cover_path_str = str(cover_dest.resolve())
                except Exception:
                    cover_path_str = ""

            return CompileResult(
                output_paths=[str(final_resolved)],
                cover_path=cover_path_str,
                subtitle_path=saved_ass_path,
                duration_seconds=total_duration,
                file_size_bytes=file_size,
                encoder_used=actual_encoder,
            )

    def _prepare_single_scene(
        self,
        ctx: CompileContext,
        *,
        exe: str,
        scene: RemixScene,
        spec: RemixSpec,
        canvas_w: int,
        canvas_h: int,
        fps: int,
        scale_ratio: float,
        encoder: str,
        is_preview: bool,
        clips_cache_dir: Path,
        work_dir: Path,
        index: int,
        total_scenes: int = 1,
        fallback_audio_source: Path | None = None,
        progress_range: tuple[float, float] = (10.0, 48.0),
    ) -> _PreparedScene:
        vis = scene.visual
        tts_clip = ctx.tts_clips.get(scene.id)
        use_tts = scene.audio_mode == "tts_replace" and tts_clip is not None and tts_clip.audio_path.is_file()

        source_file: Path | None = None
        probe_info: dict[str, Any] = {"duration": 0.0, "has_audio": False, "has_video": True}
        if vis.kind in {"video_clip", "image_slide"}:
            allowed = VIDEO_EXTS | IMAGE_EXTS
            source_file = validate_local_media_path(
                vis.source_path,
                allowed_exts=allowed,
                label=f"分镜「{scene.label}」画面素材",
                cfg=ctx.settings,
            )
            if source_file.suffix.lower() in VIDEO_EXTS:
                probe_info = probe_video_info(source_file)
            else:
                vis = vis.model_copy(update={"kind": "image_slide"})

        src_total_dur = float(probe_info.get("duration") or 0.0)
        start_s = max(0.0, float(vis.start_sec or 0.0))
        end_s = max(start_s + 0.8, float(vis.end_sec or (start_s + 4.0)))
        if src_total_dur > 0.5 and vis.kind == "video_clip":
            if start_s >= src_total_dur - 0.3:
                start_s = max(0.0, src_total_dur - min(3.0, src_total_dur))
            end_s = min(src_total_dur, end_s)
            if end_s <= start_s + 0.3:
                end_s = src_total_dur

        raw_span = max(0.5, end_s - start_s)
        base_visual_dur = raw_span / max(0.5, float(vis.speed or 1.0))

        # ── 音画时长对轨核心策略（match_narration / match_visual / original_keep） ──
        audio_tempo_override = 1.0
        if use_tts and tts_clip is not None:
            tts_dur = max(0.35, float(tts_clip.duration_sec))
            pause_sec = 0.08 if is_preview else float(scene.narration.pause_after_sec or 0.18)
            wanted_narration_dur = tts_dur + pause_sec

            if spec.timing_strategy == "match_visual" and vis.kind == "video_clip":
                # 出海译制：优先保持原镜头时长 S，对 TTS 做安全范围内 [0.88, 1.22] 变速
                target_dur = base_visual_dur
                ratio = tts_dur / max(0.4, target_dur - 0.08)
                if 0.88 <= ratio <= 1.22:
                    audio_tempo_override = ratio
                elif ratio > 1.22:
                    audio_tempo_override = 1.22
                    needed_dur = (tts_dur / 1.22) + 0.08
                    # 允许原画面轻微放慢至最多 0.82x 以完整容纳译制台词不吞字
                    target_dur = min(needed_dur, base_visual_dur / 0.82)
                else:
                    audio_tempo_override = 1.0
            else:
                # match_narration（默认口播重制）：以 TTS 真实时长为准驱动画面
                target_dur = wanted_narration_dur
                if vis.kind == "video_clip" and source_file is not None:
                    if raw_span < 0.75 * target_dur and src_total_dur > end_s + 0.2:
                        # 原片段偏短：优先向原视频后方（必要时向前方）自然延展取帧，避免鬼畜慢放
                        need_raw = target_dur * 0.92
                        extra = need_raw - raw_span
                        new_end = min(src_total_dur, end_s + extra)
                        still_short = need_raw - (new_end - start_s)
                        new_start = max(0.0, start_s - max(0.0, still_short)) if still_short > 0.1 else start_s
                        start_s, end_s = round(new_start, 2), round(new_end, 2)
                        raw_span = max(0.5, end_s - start_s)
                    elif raw_span > 1.35 * target_dur:
                        # 原片段偏长：结合 scdet 在目标切点附近寻找最近镜头切换点平滑截断
                        ideal_end = start_s + target_dur * float(vis.speed or 1.0)
                        if vis.snap_to_scene and not is_preview:
                            end_s = snap_end_to_scene_cut(
                                source_file,
                                start_sec=start_s,
                                ideal_end_sec=ideal_end,
                                total_duration=src_total_dur,
                            )
                        else:
                            end_s = round(min(end_s, ideal_end), 2)
                        raw_span = max(0.5, end_s - start_s)
        else:
            # 原声保留或静音模式：严格保持分镜原始起止时间戳，避免连续口播镜头跳帧或重复做 scdet 扫描
            target_dur = max(0.6, raw_span / max(0.5, float(vis.speed or 1.0)))

        target_dur = round(max(0.6, target_dur), 3)

        # 渲染分镜角标 PNG（观点海报卡自带顶部章节徽标，自动跳过避免与卡片边线重叠或重复显示）
        callout_png: Path | None = None
        if vis.kind != "title_card" and scene.callout.enabled and scene.callout.text.strip():
            raw_callout = render_scene_callout_png(
                scene.callout,
                spec.canvas,
                theme=spec.header_bar.theme,
                font_name=spec.subtitles.font_name,
                header_active=spec.header_bar.enabled,
                cache_dir=ctx.cache_dir,
            )
            if raw_callout is not None and raw_callout.is_file():
                if scale_ratio != 1.0:
                    scaled_co = work_dir / f"co_{index:02d}.png"
                    with Image.open(raw_callout) as im:
                        im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(scaled_co, format="PNG")
                    callout_png = scaled_co
                else:
                    callout_png = raw_callout

        # 1) 生成或命中缓存的归一化无声分镜视频流
        clip_video_path = self._render_or_reuse_scene_visual(
            ctx,
            exe=exe,
            scene=scene,
            vis_kind=vis.kind,
            source_file=source_file,
            src_w=int(probe_info.get("width") or 0),
            src_h=int(probe_info.get("height") or 0),
            start_s=start_s,
            raw_span=raw_span,
            target_dur=target_dur,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            fps=fps,
            spec=spec,
            callout_png=callout_png,
            encoder=encoder,
            is_preview=is_preview,
            clips_cache_dir=clips_cache_dir,
            work_dir=work_dir,
            index=index,
            total_scenes=total_scenes,
            progress_range=progress_range,
        )

        # 2) 生成精确对齐 target_dur 的 48kHz 双声道分镜人声 WAV（支持声画分离 B-Roll / 观点卡保持原声不断流）
        voice_source_file: Path | None = None
        if scene.audio_source_path.strip():
            try:
                voice_source_file = validate_local_media_path(
                    scene.audio_source_path,
                    allowed_exts=VIDEO_EXTS | AUDIO_EXTS,
                    label=f"分镜「{scene.label}」独立原声源",
                    cfg=ctx.settings,
                )
            except Exception:
                voice_source_file = None
        if voice_source_file is None:
            if vis.kind == "video_clip" and probe_info.get("has_audio"):
                voice_source_file = source_file
            elif scene.audio_mode == "original_keep" and fallback_audio_source is not None:
                voice_source_file = fallback_audio_source

        clip_audio_path = work_dir / f"sc_aud_{index:03d}.wav"
        has_voice = self._render_scene_voice_wav(
            ctx,
            exe=exe,
            scene=scene,
            source_file=voice_source_file,
            start_s=start_s,
            raw_span=raw_span,
            target_dur=target_dur,
            tts_clip=tts_clip if use_tts else None,
            audio_tempo_override=audio_tempo_override,
            out_wav=clip_audio_path,
        )

        return _PreparedScene(
            scene=scene,
            video_path=clip_video_path,
            audio_path=clip_audio_path,
            duration_sec=target_dur,
            has_voice=has_voice,
            source_media_path=source_file,
            actual_start_sec=start_s,
            actual_end_sec=round(start_s + raw_span, 2),
            is_title_card=(vis.kind == "title_card"),
        )

    def _render_or_reuse_scene_visual(
        self,
        ctx: CompileContext,
        *,
        exe: str,
        scene: RemixScene,
        vis_kind: str,
        source_file: Path | None,
        src_w: int = 0,
        src_h: int = 0,
        start_s: float,
        raw_span: float,
        target_dur: float,
        canvas_w: int,
        canvas_h: int,
        fps: int,
        spec: RemixSpec,
        callout_png: Path | None,
        encoder: str,
        is_preview: bool,
        clips_cache_dir: Path,
        work_dir: Path,
        index: int,
        total_scenes: int = 1,
        progress_range: tuple[float, float] = (10.0, 48.0),
    ) -> Path:
        vis = scene.visual
        src_sig = (
            f"{source_file}|{source_file.stat().st_size}|{source_file.stat().st_mtime_ns}"
            if (source_file is not None and vis_kind != "title_card")
            else f"card:{index}/{total_scenes}:{spec.header_bar.theme}:{spec.subtitles.font_name}:{vis.card_title}:{vis.card_body}:{scene.narration.text}"
        )
        erase_sig = (
            f"{spec.subtitles.erase_original}:"
            f"{spec.subtitles.erase_x_pct:.3f}:{spec.subtitles.erase_y_pct:.3f}:"
            f"{spec.subtitles.erase_w_pct:.3f}:{spec.subtitles.erase_h_pct:.3f}"
            if spec.subtitles.erase_original != "none"
            else "none"
        )
        cache_payload = {
            "v": 8,
            "src": src_sig,
            "src_wh": f"{src_w}x{src_h}",
            "kind": vis_kind,
            "st": round(start_s, 3),
            "span": round(raw_span, 3),
            "dur": round(target_dur, 3),
            "w": canvas_w,
            "h": canvas_h,
            "fps": fps,
            "fit": spec.canvas.fit_mode,
            "bg": spec.canvas.bg_color,
            "blur": spec.canvas.bg_blur_sigma,
            "hdr": spec.header_bar.enabled,
            "theme": spec.header_bar.theme,
            "zoom": round(float(vis.zoom_ratio or 1.0), 3),
            "bias": vis.crop_x_bias,
            "ybias": round(float(vis.crop_y_bias if vis.crop_y_bias is not None else -0.12), 3),
            "kb": vis.ken_burns,
            "color": vis.color_preset,
            "mirror": vis.mirror,
            "masks": [m.model_dump(mode="json") for m in spec.watermark_masks],
            "sub_erase": erase_sig,
            "callout": str(callout_png.name) if callout_png else "",
        }
        cache_key = hashlib.sha256(
            json.dumps(cache_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:28]

        cached_mp4 = clips_cache_dir / f"v_{cache_key}.mp4"
        if not is_preview and cached_mp4.is_file() and cached_mp4.stat().st_size > 0:
            return cached_mp4

        out_mp4 = work_dir / f"sc_vid_{index:03d}.mp4"
        bg_hex = "0x" + spec.canvas.bg_color.lstrip("#")

        inputs: list[str] = []
        filter_parts: list[str] = []
        next_in_idx = 0
        zoom_applied_inline = False
        upscale_ratio = 1.0
        eff_scale_ratio = canvas_w / float(max(1, spec.canvas.width))

        if vis_kind in {"image_slide", "title_card"}:
            total_frames = max(1, int(round(target_dur * fps)))
            kb = vis.ken_burns
            want_kb = kb != "none" and not is_preview
            if vis_kind == "title_card" or source_file is None:
                # 动态分层海报（Motion Graphics）：背景微呼吸景深 + 主标题三次缓动上浮淡入 + 正文错峰 0.18s 优雅滑入
                layers = render_title_card_layers(
                    scene,
                    spec.canvas,
                    theme=spec.header_bar.theme,
                    font_name=spec.subtitles.font_name,
                    cache_dir=ctx.cache_dir,
                    scene_index=index,
                    total_scenes=total_scenes,
                    raw_2x=want_kb,
                )
                bg_src = layers["bg"]
                title_src = layers["title"]
                body_src = layers["body"]
                assert bg_src is not None and title_src is not None

                if eff_scale_ratio < 0.99:
                    scaled_t = work_dir / f"tcard_t_{index:03d}.png"
                    with Image.open(title_src) as im_t:
                        im_t.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(scaled_t, format="PNG")
                    title_src = scaled_t
                    if body_src is not None:
                        scaled_b = work_dir / f"tcard_b_{index:03d}.png"
                        with Image.open(body_src) as im_b:
                            im_b.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(scaled_b, format="PNG")
                        body_src = scaled_b

                if want_kb:
                    inputs.extend(["-i", str(bg_src)])
                    next_in_idx = 1
                    max_z = 1.045
                    step_z = (max_z - 1.0) / max(30, total_frames)
                    if kb == "zoom_out":
                        zp = f"zoompan=z='if(eq(on,1),{max_z:.3f},max(1.0,zoom-{step_z:.6f}))':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                    else:
                        zp = f"zoompan=z='min(zoom+{step_z:.6f},{max_z:.3f})':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                    filter_parts.append(f"[0:v]scale={canvas_w * 2}:{canvas_h * 2}:flags=lanczos,{zp},setsar=1[vtc_bg]")
                else:
                    inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-r", str(fps), "-i", str(bg_src)])
                    next_in_idx = 1
                    filter_parts.append(f"[0:v]scale={canvas_w}:{canvas_h}:flags=lanczos,fps={fps},setsar=1[vtc_bg]")

                # 主标题层：0.02s 淡入 + 0.38s 三次方缓出平滑上浮
                t_idx = next_in_idx
                inputs.extend(["-loop", "1", "-t", f"{target_dur + 0.5:.3f}", "-r", str(fps), "-i", str(title_src)])
                next_in_idx += 1
                slide_t = max(12, int(round(28 * eff_scale_ratio)))
                filter_parts.append(f"[{t_idx}:v]format=rgba,fade=t=in:st=0.02:d=0.30:alpha=1[vtc_t]")
                t_y_expr = f"if(lt(t\\,0.38)\\,{slide_t}*(1-t/0.38)*(1-t/0.38)*(1-t/0.38)\\,0)"
                if body_src is not None and target_dur >= 0.8:
                    filter_parts.append(f"[vtc_bg][vtc_t]overlay=x=0:y='{t_y_expr}':format=rgb:shortest=1[vtc_m1]")
                    # 正文层：错峰 0.18s 淡入上浮，形成专业动效节奏感
                    b_idx = next_in_idx
                    inputs.extend(["-loop", "1", "-t", f"{target_dur + 0.5:.3f}", "-r", str(fps), "-i", str(body_src)])
                    next_in_idx += 1
                    slide_b = max(10, int(round(22 * eff_scale_ratio)))
                    filter_parts.append(f"[{b_idx}:v]format=rgba,fade=t=in:st=0.18:d=0.34:alpha=1[vtc_b]")
                    b_y_expr = (
                        f"if(lt(t\\,0.18)\\,{slide_b}\\,"
                        f"if(lt(t\\,0.56)\\,{slide_b}*(1-(t-0.18)/0.38)*(1-(t-0.18)/0.38)*(1-(t-0.18)/0.38)\\,0))"
                    )
                    filter_parts.append(f"[vtc_m1][vtc_b]overlay=x=0:y='{b_y_expr}':format=rgb:shortest=1,setsar=1[vfit]")
                else:
                    filter_parts.append(f"[vtc_bg][vtc_t]overlay=x=0:y='{t_y_expr}':format=rgb:shortest=1,setsar=1[vfit]")
            else:
                fitted_png = work_dir / f"slide_fit_{index:03d}.png"
                fit_w = canvas_w * 2 if want_kb else canvas_w
                fit_h = canvas_h * 2 if want_kb else canvas_h
                self._fit_image_to_canvas(source_file, fit_w, fit_h, spec.canvas.fit_mode, spec.canvas.bg_color, fitted_png)
                img_src = fitted_png
                if want_kb:
                    inputs.extend(["-i", str(img_src)])
                    next_in_idx = 1
                    max_z = 1.09
                    step_z = (max_z - 1.0) / max(30, total_frames)
                    if kb == "zoom_in":
                        zp = f"zoompan=z='min(zoom+{step_z:.6f},{max_z:.3f})':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                    elif kb == "zoom_out":
                        zp = f"zoompan=z='if(eq(on,1),{max_z:.3f},max(1.0,zoom-{step_z:.6f}))':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                    else:
                        zp = f"zoompan=z='1.06':d={total_frames}:x='(iw-iw/zoom)*on/{max(1, total_frames)}':y='(ih-ih/zoom)/2':s={canvas_w}x{canvas_h}:fps={fps}"
                    filter_parts.append(f"[0:v]scale={canvas_w * 2}:{canvas_h * 2}:flags=lanczos,{zp},setsar=1[vfit]")
                else:
                    inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-r", str(fps), "-i", str(img_src)])
                    next_in_idx = 1
                    filter_parts.append(f"[0:v]scale={canvas_w}:{canvas_h}:flags=lanczos,fps={fps},setsar=1[vfit]")
        else:
            assert source_file is not None
            if start_s > 0:
                inputs.extend(["-ss", f"{start_s:.3f}"])
            inputs.extend(["-t", f"{raw_span:.3f}", "-i", str(source_file)])
            next_in_idx = 1

            pts_factor = target_dur / max(0.1, raw_span)
            pts_expr = (
                f"setpts={pts_factor:.5f}*(PTS-STARTPTS)"
                if abs(pts_factor - 1.0) > 0.012
                else "setpts=PTS-STARTPTS"
            )

            fit = spec.canvas.fit_mode
            src_aspect = (src_w / src_h) if (src_w > 0 and src_h > 0) else 0.0
            dst_aspect = canvas_w / max(1, canvas_h)
            same_aspect = src_aspect > 0.0 and (abs(src_aspect - dst_aspect) / max(dst_aspect, 0.01) <= 0.12)

            zr = max(1.0, min(1.6, float(vis.zoom_ratio or 1.0)))
            has_kb = vis.ken_burns != "none" and not is_preview
            eff_z = max(zr, 1.10) if has_kb else zr

            if fit == "center_crop" or (fit == "blur_bg_card" and same_aspect):
                # 合并画幅适配与推镜/运镜为单次 Lanczos 重采样 + 裁切，彻底消除两次级联放大发糊
                zw = _even(canvas_w * eff_z)
                zh = _even(canvas_h * eff_z)
                if src_w > 0 and src_h > 0:
                    upscale_ratio = max(zw / float(src_w), zh / float(src_h))
                if has_kb:
                    dur_safe = max(0.5, target_dur)
                    if vis.ken_burns == "zoom_in":
                        cx_expr = f"(iw-{canvas_w})*0.5"
                        cy_expr = f"(ih-{canvas_h})*(0.54-0.22*min(1\\,t/{dur_safe:.3f}))"
                    elif vis.ken_burns == "zoom_out":
                        cx_expr = f"(iw-{canvas_w})*0.5"
                        cy_expr = f"(ih-{canvas_h})*(0.32+0.22*min(1\\,t/{dur_safe:.3f}))"
                    else:
                        cx_expr = f"(iw-{canvas_w})*min(1\\,t/{dur_safe:.3f})"
                        cy_expr = f"(ih-{canvas_h})*0.42"
                    filter_parts.append(
                        f"[0:v]{pts_expr},fps={fps},"
                        f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=lanczos,"
                        f"crop={canvas_w}:{canvas_h}:'{cx_expr}':'{cy_expr}',setsar=1[vfit]"
                    )
                else:
                    bx = max(0.0, min(1.0, 0.5 + 0.45 * float(vis.crop_x_bias or 0.0)))
                    by_raw = float(vis.crop_y_bias if vis.crop_y_bias is not None else -0.12)
                    by = max(0.0, min(1.0, 0.5 + 0.5 * by_raw)) if eff_z > 1.015 else 0.5
                    filter_parts.append(
                        f"[0:v]{pts_expr},fps={fps},"
                        f"scale={zw}:{zh}:force_original_aspect_ratio=increase:flags=lanczos,"
                        f"crop={canvas_w}:{canvas_h}:'(iw-{canvas_w})*{bx:.4f}':'(ih-{canvas_h})*{by:.4f}',"
                        f"setsar=1[vfit]"
                    )
                zoom_applied_inline = True
            elif fit == "contain_pad":
                if src_w > 0 and src_h > 0:
                    upscale_ratio = min(canvas_w / float(src_w), canvas_h / float(src_h)) * eff_z
                filter_parts.append(
                    f"[0:v]{pts_expr},fps={fps},"
                    f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                    f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2:color={bg_hex},"
                    f"setsar=1[vfit]"
                )
            else:
                # blur_bg_card（跨画幅重构，如 16:9 横转 9:16/3:4 竖屏）：
                # 深沉氛围高斯磨砂底 + 悬浮圆角视频卡 + 弥散柔影与 1px 细玻璃高光边（推镜运镜仅作用于卡片内部！）
                sigma_q = max(2.0, min(20.0, float(spec.canvas.bg_blur_sigma or 28.0) / 4.0))
                bw_q = max(64, _even(canvas_w / 4))
                bh_q = max(64, _even(canvas_h / 4))
                if src_w > 0 and src_h > 0:
                    max_fg_w = _even(canvas_w * 0.92)
                    max_fg_h = _even(canvas_h * 0.72)
                    scale_k = min(max_fg_w / float(src_w), max_fg_h / float(src_h))
                    fg_w = max(64, min(max_fg_w, _even(src_w * scale_k)))
                    fg_h = max(64, min(max_fg_h, _even(src_h * scale_k)))
                    fx = max(0, (canvas_w - fg_w) // 2)
                    fy = max(0, (canvas_h - fg_h) // 2)
                    upscale_ratio = max(fg_w / float(src_w), fg_h / float(src_h)) * eff_z

                    card_alpha_png, card_shadow_png = _ensure_rounded_card_assets(
                        fg_w, fg_h, canvas_w, canvas_h, ctx.cache_dir
                    )
                    shadow_idx = next_in_idx
                    inputs.extend(["-i", str(card_shadow_png)])
                    next_in_idx += 1
                    alpha_idx = next_in_idx
                    inputs.extend(["-loop", "1", "-t", f"{target_dur + 0.5:.3f}", "-r", str(fps), "-i", str(card_alpha_png)])
                    next_in_idx += 1

                    # 卡片内部单次 Lanczos 缩放与推镜裁切
                    fg_zw = _even(fg_w * eff_z)
                    fg_zh = _even(fg_h * eff_z)
                    if has_kb:
                        dur_safe = max(0.5, target_dur)
                        if vis.ken_burns == "zoom_in":
                            fcx = f"(iw-{fg_w})*0.5"
                            fcy = f"(ih-{fg_h})*(0.54-0.20*min(1\\,t/{dur_safe:.3f}))"
                        elif vis.ken_burns == "zoom_out":
                            fcx = f"(iw-{fg_w})*0.5"
                            fcy = f"(ih-{fg_h})*(0.34+0.20*min(1\\,t/{dur_safe:.3f}))"
                        else:
                            fcx = f"(iw-{fg_w})*min(1\\,t/{dur_safe:.3f})"
                            fcy = f"(ih-{fg_h})*0.45"
                        fg_scale_expr = (
                            f"scale={fg_zw}:{fg_zh}:force_original_aspect_ratio=increase:flags=lanczos,"
                            f"crop={fg_w}:{fg_h}:'{fcx}':'{fcy}'"
                        )
                    else:
                        bx = max(0.0, min(1.0, 0.5 + 0.45 * float(vis.crop_x_bias or 0.0)))
                        by_raw = float(vis.crop_y_bias if vis.crop_y_bias is not None else -0.12)
                        by = max(0.0, min(1.0, 0.5 + 0.5 * by_raw)) if eff_z > 1.015 else 0.5
                        fg_scale_expr = (
                            f"scale={fg_zw}:{fg_zh}:force_original_aspect_ratio=increase:flags=lanczos,"
                            f"crop={fg_w}:{fg_h}:'(iw-{fg_w})*{bx:.4f}':'(ih-{fg_h})*{by:.4f}'"
                        )

                    filter_parts.append(
                        f"[0:v]{pts_expr},fps={fps},split=2[vbg0][vfg0];"
                        f"[vbg0]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=bilinear,"
                        f"crop={canvas_w}:{canvas_h},scale={bw_q}:{bh_q}:flags=bilinear,gblur=sigma={sigma_q:.1f},"
                        f"scale={canvas_w}:{canvas_h}:flags=bilinear,eq=brightness=-0.16:saturation=0.80:contrast=0.96,setsar=1[vbg1];"
                        f"[vbg1][{shadow_idx}:v]overlay=0:0:format=rgb[vbg];"
                        f"[vfg0]{fg_scale_expr},setsar=1,format=rgba[vfg1];"
                        f"[{alpha_idx}:v]format=gray[vfga];"
                        f"[vfg1][vfga]alphamerge[vfg];"
                        f"[vbg][vfg]overlay={fx}:{fy}:format=rgb:shortest=1,setsar=1[vfit]"
                    )
                    zoom_applied_inline = True
                else:
                    filter_parts.append(
                        f"[0:v]{pts_expr},fps={fps},split=2[vbg0][vfg0];"
                        f"[vbg0]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=bilinear,"
                        f"crop={canvas_w}:{canvas_h},scale={bw_q}:{bh_q}:flags=bilinear,gblur=sigma={sigma_q:.1f},"
                        f"scale={canvas_w}:{canvas_h}:flags=bilinear,eq=brightness=-0.16:saturation=0.80,setsar=1[vbg];"
                        f"[vfg0]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[vfg];"
                        f"[vbg][vfg]overlay=(W-w)/2:(H-h)/2,setsar=1[vfit]"
                    )

        cur_label = "vfit"

        # 若非同比例单次合并分支且显式启用了推镜/运镜，仍做精准 Lanczos 推镜
        zr = max(1.0, min(1.6, float(vis.zoom_ratio or 1.0)))
        if (not zoom_applied_inline) and vis_kind == "video_clip" and (zr > 1.015 or (vis.ken_burns != "none" and not is_preview)):
            if vis.ken_burns != "none" and not is_preview:
                eff_z = max(zr, 1.10)
                zw = _even(canvas_w * eff_z)
                zh = _even(canvas_h * eff_z)
                dx = max(2, zw - canvas_w)
                dy = max(2, zh - canvas_h)
                dur_safe = max(0.5, target_dur)
                if vis.ken_burns == "zoom_in":
                    cx_expr = f"{int(dx * 0.5)}"
                    cy_expr = f"{int(dy * 0.54)}-({int(dy * 0.22)})*min(1\\,t/{dur_safe:.3f})"
                elif vis.ken_burns == "zoom_out":
                    cx_expr = f"{int(dx * 0.5)}"
                    cy_expr = f"{int(dy * 0.32)}+({int(dy * 0.22)})*min(1\\,t/{dur_safe:.3f})"
                else:
                    cx_expr = f"({dx})*min(1\\,t/{dur_safe:.3f})"
                    cy_expr = f"{int(dy * 0.42)}"
                filter_parts.append(
                    f"[{cur_label}]scale={zw}:{zh}:flags=lanczos,"
                    f"crop={canvas_w}:{canvas_h}:'{cx_expr}':'{cy_expr}',setsar=1[vzoom]"
                )
            else:
                zw = _even(canvas_w * zr)
                zh = _even(canvas_h * zr)
                bx = max(0.0, min(1.0, 0.5 + 0.4 * float(vis.crop_x_bias or 0.0)))
                by_raw = float(vis.crop_y_bias if vis.crop_y_bias is not None else -0.12)
                by = max(0.0, min(1.0, 0.5 + 0.5 * by_raw))
                cx = max(0, min(zw - canvas_w, int(round((zw - canvas_w) * bx))))
                cy = max(0, min(zh - canvas_h, int(round((zh - canvas_h) * by))))
                filter_parts.append(
                    f"[{cur_label}]scale={zw}:{zh}:flags=lanczos,"
                    f"crop={canvas_w}:{canvas_h}:{cx}:{cy},setsar=1[vzoom]"
                )
            cur_label = "vzoom"

        # 720p 等低清源素材升格至 1080p 时启用轻量对比度自适应锐化（按 FFmpeg 能力自动兼容 cas / unsharp）
        if vis_kind == "video_clip" and upscale_ratio >= 1.18:
            if ffmpeg_supports_filter("cas", exe):
                cas_strength = 0.26 if upscale_ratio >= 1.42 else 0.18
                filter_parts.append(f"[{cur_label}]cas={cas_strength:.2f}[vcas]")
                cur_label = "vcas"
            elif ffmpeg_supports_filter("unsharp", exe):
                filter_parts.append(f"[{cur_label}]unsharp=3:3:0.35:3:3:0.0[vcas]")
                cur_label = "vcas"

        # 水印遮罩处理
        for m_idx, mask in enumerate(spec.watermark_masks):
            nxt_lbl = f"vwm{m_idx}"
            wm_expr = self._build_watermark_filter(cur_label, nxt_lbl, mask, canvas_w, canvas_h, bg_hex)
            if wm_expr:
                filter_parts.append(wm_expr)
                cur_label = nxt_lbl

        # 原片硬字幕边缘羽化柔和擦除（无生硬矩形切边）
        if vis_kind == "video_clip" and spec.subtitles.erase_original in {"delogo_blur", "frosted_bar"}:
            sub_clean_res = self._build_orig_subtitle_erase_filter(
                cur_label,
                "vsubclean",
                spec,
                canvas_w,
                canvas_h,
                cache_dir=ctx.cache_dir,
                mask_in_idx=next_in_idx,
            )
            if sub_clean_res:
                sub_clean_expr, mask_png_path = sub_clean_res
                inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-r", str(fps), "-i", str(mask_png_path)])
                next_in_idx += 1
                filter_parts.append(sub_clean_expr)
                cur_label = "vsubclean"

        # 调色与镜像
        post_ops: list[str] = []
        c_flt = _color_preset_filter(vis.color_preset)
        if c_flt:
            post_ops.append(c_flt)
        if vis.mirror:
            post_ops.append("hflip")
        if post_ops:
            filter_parts.append(f"[{cur_label}]{','.join(post_ops)}[vpost]")
            cur_label = "vpost"

        # 分镜重点角标 PNG 叠加（使用 RGB 高色度混合避免细字边缘色度毛边）
        if callout_png is not None:
            co_idx = next_in_idx
            inputs.extend(["-i", str(callout_png)])
            next_in_idx += 1
            filter_parts.append(f"[{cur_label}][{co_idx}:v]overlay=0:0:format=rgb[vco]")
            cur_label = "vco"

        filter_parts.append(
            f"[{cur_label}]trim=duration={target_dur:.3f},setpts=PTS-STARTPTS,scale=out_color_matrix=bt709,format=yuv420p[vout]"
        )
        fg_str = ";".join(filter_parts)

        # 单分镜缓存采用近无损 intermediate 编码，避免后续主合成产生 2~3 代压缩糊化
        enc_mode = "preview" if is_preview else "intermediate"

        def _try_clip_encode(chosen_enc: str) -> tuple[int, str]:
            enc_args = build_video_encoder_args(chosen_enc, mode=enc_mode)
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
                fg_str,
                "-map",
                "[vout]",
                "-an",
                *enc_args,
                "-y",
                str(out_mp4),
            ]
            return _run_subprocess_checked(
                ctx,
                cmd,
                timeout=max(120.0, target_dur * 6.0),
                progress_duration=target_dur,
                progress_range=progress_range,
                progress_label=f"正在重绘分镜 #{index} ({scene.label})",
            )

        rc, err_txt = _try_clip_encode(encoder)
        if (rc != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0) and encoder != "libx264":
            mark_hw_encoder_failed(encoder)
            out_mp4.unlink(missing_ok=True)
            rc, err_txt = _try_clip_encode("libx264")
        if rc != 0 or not out_mp4.is_file() or out_mp4.stat().st_size == 0:
            raise RemixCompileError(f"分镜「{scene.label}」画面预处理失败：{_extract_ffmpeg_error_summary(err_txt)}")

        if not is_preview:
            try:
                shutil.copy2(out_mp4, cached_mp4)
                return cached_mp4
            except OSError:
                return out_mp4
        return out_mp4

    def _fit_image_to_canvas(
        self,
        img_path: Path,
        w: int,
        h: int,
        fit_mode: str,
        bg_color: str,
        out_path: Path,
    ) -> None:
        bg_h = bg_color.lstrip("#")
        bg_rgb = (int(bg_h[0:2], 16), int(bg_h[2:4], 16), int(bg_h[4:6], 16))
        with Image.open(img_path) as im:
            src = ImageOps.exif_transpose(im).convert("RGB")
        if fit_mode == "center_crop":
            canvas = ImageOps.fit(src, (w, h), method=Image.Resampling.LANCZOS)
        elif fit_mode == "contain_pad":
            canvas = Image.new("RGB", (w, h), bg_rgb)
            fg = src.copy()
            fg.thumbnail((w, h), Image.Resampling.LANCZOS)
            canvas.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
        else:
            src_ratio = src.width / max(1, src.height)
            dst_ratio = w / max(1, h)
            if abs(src_ratio - dst_ratio) / max(dst_ratio, 0.01) <= 0.12:
                canvas = ImageOps.fit(src, (w, h), method=Image.Resampling.LANCZOS)
            else:
                blur_r = max(18, int(round(min(w, h) * 0.022)))
                canvas = ImageOps.fit(src, (w, h), method=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(blur_r))
                fg = src.copy()
                fg.thumbnail((w, h), Image.Resampling.LANCZOS)
                canvas.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
        if out_path.suffix.lower() == ".png":
            canvas.save(out_path, format="PNG")
        else:
            canvas.save(out_path, format="JPEG", quality=94)

    def _build_watermark_filter(
        self,
        in_lbl: str,
        out_lbl: str,
        mask: WatermarkMaskSpec,
        canvas_w: int,
        canvas_h: int,
        bg_hex: str,
    ) -> str:
        mx = max(2, min(canvas_w - 12, int(round(mask.x_pct * canvas_w))))
        my = max(2, min(canvas_h - 12, int(round(mask.y_pct * canvas_h))))
        mw = max(8, min(canvas_w - mx - 2, int(round(mask.w_pct * canvas_w))))
        mh = max(8, min(canvas_h - my - 2, int(round(mask.h_pct * canvas_h))))
        if mw < 8 or mh < 8:
            return ""
        if mask.mode == "delogo":
            return f"[{in_lbl}]delogo=x={mx}:y={my}:w={mw}:h={mh}[{out_lbl}]"
        if mask.mode == "solid":
            return f"[{in_lbl}]drawbox=x={mx}:y={my}:w={mw}:h={mh}:color={bg_hex}@0.95:t=fill[{out_lbl}]"
        return (
            f"[{in_lbl}]split=2[{out_lbl}_m][{out_lbl}_c];"
            f"[{out_lbl}_c]crop={mw}:{mh}:{mx}:{my},boxblur=10:2[{out_lbl}_b];"
            f"[{out_lbl}_m][{out_lbl}_b]overlay={mx}:{my}[{out_lbl}]"
        )

    def _build_orig_subtitle_erase_filter(
        self,
        in_lbl: str,
        out_lbl: str,
        spec: RemixSpec,
        canvas_w: int,
        canvas_h: int,
        *,
        cache_dir: Path,
        mask_in_idx: int,
    ) -> tuple[str, Path] | None:
        """柔和羽化遮盖原视频烧录硬字幕：圆角高斯羽化透明遮罩 + 降采样高斯模糊，彻底消除生硬矩形切边。"""
        sub = spec.subtitles
        ex = max(4, min(canvas_w - 24, _even(float(sub.erase_x_pct) * canvas_w)))
        ey = max(4, min(canvas_h - 24, _even(float(sub.erase_y_pct) * canvas_h)))
        ew = max(16, min(canvas_w - ex - 4, _even(float(sub.erase_w_pct) * canvas_w)))
        eh = max(16, min(canvas_h - ey - 4, _even(float(sub.erase_h_pct) * canvas_h)))
        if ew < 16 or eh < 16:
            return None
        mask_png = _ensure_feathered_mask_png(ew, eh, cache_dir)
        dw = max(16, _even(ew / 5))
        dh = max(8, _even(eh / 5))
        if sub.erase_original == "frosted_bar":
            expr = (
                f"[{in_lbl}]split=2[{out_lbl}_m][{out_lbl}_c];"
                f"[{out_lbl}_c]crop={ew}:{eh}:{ex}:{ey},scale={dw}:{dh}:flags=bilinear,gblur=sigma=4.2,"
                f"scale={ew}:{eh}:flags=bilinear,eq=brightness=-0.24:contrast=0.84:saturation=0.82,"
                f"drawbox=x=0:y=0:w={ew}:h={eh}:color=0x090D16@0.38:t=fill,format=rgba[{out_lbl}_b];"
                f"[{mask_in_idx}:v]format=gray[{out_lbl}_a];"
                f"[{out_lbl}_b][{out_lbl}_a]alphamerge[{out_lbl}_s];"
                f"[{out_lbl}_m][{out_lbl}_s]overlay={ex}:{ey}:format=rgb:shortest=1[{out_lbl}]"
            )
            return expr, mask_png
        expr = (
            f"[{in_lbl}]split=2[{out_lbl}_m][{out_lbl}_c];"
            f"[{out_lbl}_c]crop={ew}:{eh}:{ex}:{ey},scale={dw}:{dh}:flags=bilinear,gblur=sigma=3.6,"
            f"scale={ew}:{eh}:flags=bilinear,eq=brightness=-0.05:contrast=0.94,format=rgba[{out_lbl}_b];"
            f"[{mask_in_idx}:v]format=gray[{out_lbl}_a];"
            f"[{out_lbl}_b][{out_lbl}_a]alphamerge[{out_lbl}_s];"
            f"[{out_lbl}_m][{out_lbl}_s]overlay={ex}:{ey}:format=rgb:shortest=1[{out_lbl}]"
        )
        return expr, mask_png

    def _render_scene_voice_wav(
        self,
        ctx: CompileContext,
        *,
        exe: str,
        scene: RemixScene,
        source_file: Path | None,
        start_s: float,
        raw_span: float,
        target_dur: float,
        tts_clip: Any | None,
        audio_tempo_override: float,
        out_wav: Path,
    ) -> bool:
        # 情况 A：使用已合成的 TTS 语音
        if tts_clip is not None and tts_clip.audio_path.is_file():
            af_parts: list[str] = []
            tempo_str = _build_atempo_chain(audio_tempo_override)
            if tempo_str:
                af_parts.append(tempo_str)
            af_parts.extend([
                "aresample=48000",
                "aformat=sample_fmts=s16:channel_layouts=stereo",
                f"apad=whole_dur={target_dur:.3f}",
                f"atrim=0:{target_dur:.3f}",
                "asetpts=PTS-STARTPTS",
            ])
            if target_dur >= 0.35:
                af_parts.append("afade=t=in:st=0:d=0.015")
                af_parts.append(f"afade=t=out:st={max(0.05, target_dur - 0.015):.3f}:d=0.015")
            cmd = [
                exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-protocol_whitelist", "file,pipe",
                "-i", str(tts_clip.audio_path),
                "-vn", "-af", ",".join(af_parts),
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
                "-y", str(out_wav),
            ]
            rc, _ = _run_subprocess_checked(ctx, cmd, timeout=45.0)
            if rc == 0 and out_wav.is_file() and out_wav.stat().st_size > 0:
                return True

        # 情况 B：保留原视频人声（支持原声变速同步、音量缩放与 15ms 防爆音微淡入淡出）
        if (
            scene.audio_mode != "mute"
            and float(scene.original_volume or 0.0) > 0.01
            and source_file is not None
        ):
            af_parts = []
            tempo_ratio = raw_span / max(0.1, target_dur)
            tempo_str = _build_atempo_chain(tempo_ratio)
            if tempo_str:
                af_parts.append(tempo_str)
            vol = float(scene.original_volume)
            if abs(vol - 1.0) > 0.01:
                af_parts.append(f"volume={vol:.3f}")
            af_parts.extend([
                "aresample=48000",
                "aformat=sample_fmts=s16:channel_layouts=stereo",
                f"apad=whole_dur={target_dur:.3f}",
                f"atrim=0:{target_dur:.3f}",
                "asetpts=PTS-STARTPTS",
            ])
            if target_dur >= 0.35:
                af_parts.append("afade=t=in:st=0:d=0.015")
                af_parts.append(f"afade=t=out:st={max(0.05, target_dur - 0.015):.3f}:d=0.015")
            cmd = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file,pipe"]
            if start_s > 0:
                cmd.extend(["-ss", f"{start_s:.3f}"])
            cmd.extend([
                "-t", f"{raw_span:.3f}",
                "-i", str(source_file),
                "-vn", "-af", ",".join(af_parts),
                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
                "-y", str(out_wav),
            ])
            rc, _ = _run_subprocess_checked(ctx, cmd, timeout=45.0)
            if rc == 0 and out_wav.is_file() and out_wav.stat().st_size > 0:
                return True

        # 情况 C：静音轨道兜底（保证拼接音轨采样率与时长严格对齐）
        cmd_sil = [
            exe, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", f"{target_dur:.3f}",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
            "-y", str(out_wav),
        ]
        rc, err_txt = _run_subprocess_checked(ctx, cmd_sil, timeout=20.0)
        if rc != 0 or not out_wav.is_file():
            raise RemixCompileError(f"无法生成分镜静音对齐轨：{err_txt[:160]}")
        return False

    def _prepare_aux_clip(
        self,
        ctx: CompileContext,
        exe: str,
        raw_path: str,
        canvas_w: int,
        canvas_h: int,
        fps: int,
        work_dir: Path,
        tag: str,
    ) -> _PreparedScene | None:
        try:
            src = validate_local_media_path(raw_path, allowed_exts=VIDEO_EXTS, label=f"品牌{tag}", cfg=ctx.settings)
            info = probe_video_info(src)
            dur = min(8.0, max(0.5, float(info.get("duration") or 2.0)))
        except Exception:
            return None

        out_v = work_dir / f"aux_{tag}.mp4"
        out_a = work_dir / f"aux_{tag}.wav"
        cmd_v = [
            exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file,pipe",
            "-t", f"{dur:.3f}", "-i", str(src),
            "-vf", f"fps={fps},scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-y", str(out_v),
        ]
        rc, _ = _run_subprocess_checked(ctx, cmd_v, timeout=45.0)
        if rc != 0 or not out_v.is_file():
            return None

        dummy_sc = RemixScene(id=f"__{tag}__", label=tag)
        has_v = self._render_scene_voice_wav(
            ctx,
            exe=exe,
            scene=dummy_sc,
            source_file=src if info.get("has_audio") else None,
            start_s=0.0,
            raw_span=dur,
            target_dur=dur,
            tts_clip=None,
            audio_tempo_override=1.0,
            out_wav=out_a,
        )
        return _PreparedScene(
            scene=dummy_sc,
            video_path=out_v,
            audio_path=out_a,
            duration_sec=dur,
            has_voice=has_v,
            source_media_path=src,
            actual_start_sec=0.0,
            actual_end_sec=dur,
        )

    def _join_scenes(
        self,
        ctx: CompileContext,
        *,
        exe: str,
        prepared: list[_PreparedScene],
        use_xfade: bool,
        fps: int,
        work_dir: Path,
    ) -> tuple[Path, Path]:
        if len(prepared) == 1:
            return prepared[0].video_path, prepared[0].audio_path

        joined_v = work_dir / "joined_v.mp4"
        joined_a = work_dir / "joined_a.wav"

        if use_xfade:
            inputs: list[str] = []
            for p in prepared:
                inputs.extend(["-i", str(p.video_path)])
            for p in prepared:
                inputs.extend(["-i", str(p.audio_path)])

            n = len(prepared)
            v_filters: list[str] = []
            a_filters: list[str] = []
            cur_v = "0:v"
            cur_a = f"{n}:a"
            acc_dur = prepared[0].duration_sec

            for i in range(1, n):
                tr = prepared[i - 1].scene.transition_out
                tr_type = tr.type if tr.type != "none" else "fade"
                d = (
                    min(tr.duration_sec, prepared[i - 1].duration_sec * 0.35, prepared[i].duration_sec * 0.35)
                    if tr.type != "none" and tr.duration_sec >= 0.12
                    else 0.04
                )
                offset = max(0.05, acc_dur - d)
                nxt_v = f"vx{i}"
                nxt_a = f"ax{i}"
                v_filters.append(
                    f"[{cur_v}][{i}:v]xfade=transition={tr_type}:duration={d:.3f}:offset={offset:.3f}[{nxt_v}]"
                )
                a_filters.append(
                    f"[{cur_a}][{n + i}:a]acrossfade=d={d:.3f}:c1=tri:c2=tri[{nxt_a}]"
                )
                cur_v = nxt_v
                cur_a = nxt_a
                acc_dur = offset + prepared[i].duration_sec

            fg_file = work_dir / "xfade_graph.txt"
            fg_file.write_text(";\n".join([*v_filters, *a_filters, f"[{cur_v}]fps={fps},format=yuv420p[vout]"]), encoding="utf-8")
            cmd = [
                exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                *inputs,
                "-filter_complex_script", "xfade_graph.txt",
                "-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-y", str(joined_v),
                "-map", f"[{cur_a}]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
                "-y", str(joined_a),
            ]
            rc, _ = _run_subprocess_checked(ctx, cmd, cwd=work_dir, timeout=180.0)
            if rc == 0 and joined_v.is_file() and joined_a.is_file():
                return joined_v, joined_a

        # 无缝极速 concat 复用器回退/主通道
        v_list_txt = work_dir / "v_concat.txt"
        a_list_txt = work_dir / "a_concat.txt"
        v_lines: list[str] = []
        a_lines: list[str] = []
        for idx, p in enumerate(prepared):
            local_v = work_dir / f"cat_v_{idx:03d}.mp4"
            if p.video_path.resolve() != local_v.resolve():
                shutil.copy2(p.video_path, local_v)
            v_lines.append(f"file '{local_v.name}'")
            a_lines.append(f"file '{p.audio_path.name}'")

        v_list_txt.write_text("\n".join(v_lines) + "\n", encoding="utf-8")
        a_list_txt.write_text("\n".join(a_lines) + "\n", encoding="utf-8")

        rc_v, err_v = _run_subprocess_checked(
            ctx,
            [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "v_concat.txt", "-c", "copy", "-y", str(joined_v)],
            cwd=work_dir,
            timeout=90.0,
        )
        if rc_v != 0 or not joined_v.is_file():
            raise RemixCompileError(f"拼接分镜视频轨道失败：{err_v[:180]}")

        rc_a, err_a = _run_subprocess_checked(
            ctx,
            [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "a_concat.txt", "-c:a", "pcm_s16le", "-y", str(joined_a)],
            cwd=work_dir,
            timeout=90.0,
        )
        if rc_a != 0 or not joined_a.is_file():
            raise RemixCompileError(f"拼接分镜音频轨道失败：{err_a[:180]}")

        return joined_v, joined_a

    def _encode_master(
        self,
        ctx: CompileContext,
        *,
        exe: str,
        joined_video: Path,
        joined_voice: Path,
        has_any_voice: bool,
        local_header_name: str,
        local_static_chrome_name: str = "",
        chrome_enable_expr: str = "",
        first_non_card_start: float = 0.0,
        has_non_card_scenes: bool = True,
        has_ass: bool,
        timed_cues: list[dict[str, Any]] | None = None,
        spec: RemixSpec,
        canvas_w: int,
        canvas_h: int,
        fps: int,
        scale_ratio: float,
        total_duration: float,
        encoder: str,
        is_preview: bool,
        quality_preset: str = "high",
        work_dir: Path,
        out_mp4: Path,
    ) -> str:
        bgm_file: Path | None = None
        if spec.audio_global.bgm_path.strip() and float(spec.audio_global.bgm_volume or 0.0) > 0.005:
            try:
                bgm_file = validate_local_media_path(
                    spec.audio_global.bgm_path,
                    allowed_exts=AUDIO_EXTS | VIDEO_EXTS,
                    label="背景音乐 BGM",
                    cfg=ctx.settings,
                )
            except ValueError:
                bgm_file = None

        anim_hdr_in = bool(getattr(spec.header_bar, "animate_in", True))
        hook_only_mode = str(getattr(spec.header_bar, "display_mode", "always") or "always") == "hook_only"
        hook_dur = max(1.5, float(getattr(spec.header_bar, "hook_duration_sec", 4.0) or 4.0))
        hdr_in_st = max(0.0, float(first_non_card_start))
        hdr_out_st = hdr_in_st + hook_dur
        fade_hdr_out = hook_only_mode and (hdr_out_st + 0.50 < total_duration)
        need_loop_hdr = bool(local_header_name) and (anim_hdr_in or fade_hdr_out)

        enc_mode = "preview" if is_preview else ("final_balanced" if quality_preset == "balanced" else "final")
        timeout_sec = float(ctx.settings.render_timeout_seconds or 600)

        pillow_sub_cache: dict[str, Any] = {"ready": False, "result": None}

        def _get_pillow_sub_overlay() -> tuple[str, int] | None:
            if not pillow_sub_cache["ready"]:
                pillow_sub_cache["ready"] = True
                if timed_cues:
                    ctx.report(53.0, "正在生成 2x 透明字幕图层（兼容无 libass 环境）…")
                    pillow_sub_cache["result"] = render_subtitle_overlay_concat(
                        spec,
                        timed_cues,
                        work_dir=work_dir,
                        canvas_w=canvas_w,
                        canvas_h=canvas_h,
                        scale_ratio=scale_ratio,
                        total_duration=total_duration,
                    )
            return pillow_sub_cache["result"]

        def _try_encode(chosen_enc: str, *, use_pillow_sub: bool) -> tuple[int, str]:
            sub_ov: tuple[str, int] | None = _get_pillow_sub_overlay() if (has_ass and use_pillow_sub) else None

            inputs: list[str] = ["-i", str(joined_video), "-i", str(joined_voice)]
            next_idx = 2
            header_idx = -1
            static_chrome_idx = -1
            sub_ov_idx = -1
            bgm_idx = -1

            if local_header_name:
                if need_loop_hdr:
                    inputs.extend(["-loop", "1", "-t", f"{total_duration + 1.0:.3f}", "-r", str(fps), "-i", local_header_name])
                else:
                    inputs.extend(["-i", local_header_name])
                header_idx = next_idx
                next_idx += 1
            if local_static_chrome_name:
                inputs.extend(["-i", local_static_chrome_name])
                static_chrome_idx = next_idx
                next_idx += 1
            if sub_ov is not None:
                inputs.extend(["-f", "concat", "-safe", "0", "-i", sub_ov[0]])
                sub_ov_idx = next_idx
                next_idx += 1
            if bgm_file is not None:
                inputs.extend(["-stream_loop", "-1", "-t", f"{total_duration + 1.0:.2f}", "-i", str(bgm_file)])
                bgm_idx = next_idx
                next_idx += 1

            fg_lines: list[str] = []
            cur_v = "0:v"
            en_opt = f":enable='{chrome_enable_expr}'" if chrome_enable_expr else ""

            # 1) 动态入场主标题层（支持缓动滑入与「仅前 4 秒片头」平滑淡出，还给观众完整干净画面）
            if header_idx >= 0:
                if need_loop_hdr:
                    hdr_ops = ["format=rgba"]
                    if anim_hdr_in:
                        hdr_ops.append(f"fade=t=in:st={hdr_in_st:.3f}:d=0.34:alpha=1")
                    if fade_hdr_out:
                        hdr_ops.append(f"fade=t=out:st={hdr_out_st:.3f}:d=0.45:alpha=1")
                    fg_lines.append(f"[{header_idx}:v]{','.join(hdr_ops)}[vhdr]")
                    if anim_hdr_in:
                        slide_h = max(10, int(round(22 * scale_ratio)))
                        if hdr_in_st <= 0.02:
                            y_expr = f"'if(lt(t\\,0.38)\\,{slide_h}*(1-t/0.38)*(1-t/0.38)*(1-t/0.38)\\,0)'"
                        else:
                            t1 = hdr_in_st + 0.38
                            y_expr = (
                                f"'if(lt(t\\,{hdr_in_st:.3f})\\,{slide_h}\\,"
                                f"if(lt(t\\,{t1:.3f})\\,{slide_h}*(1-(t-{hdr_in_st:.3f})/0.38)*(1-(t-{hdr_in_st:.3f})/0.38)*(1-(t-{hdr_in_st:.3f})/0.38)\\,0))'"
                            )
                    else:
                        y_expr = "0"
                    fg_lines.append(f"[{cur_v}][vhdr]overlay=x=0:y={y_expr}:format=rgb:shortest=1{en_opt}[vhdrout]")
                else:
                    fg_lines.append(f"[{cur_v}][{header_idx}:v]overlay=0:0:format=rgb{en_opt}[vhdrout]")
                cur_v = "vhdrout"

            # 2) 常驻底栏胶囊与品牌 Logo（不受片头 4 秒淡出影响）
            if static_chrome_idx >= 0:
                fg_lines.append(f"[{cur_v}][{static_chrome_idx}:v]overlay=0:0:format=rgb{en_opt}[vsch]")
                cur_v = "vsch"

            # 3) 极细 4px 顶部动态流光进度条（显著提升短视频完播节奏感，纯海报卡模式自动跳过）
            if bool(getattr(spec.canvas, "show_progress_bar", True)) and has_non_card_scenes:
                bar_h = max(3, int(round(4 * scale_ratio)))
                palette = THEME_PALETTES.get(spec.header_bar.theme, THEME_PALETTES["clean_editorial"])
                prog_hex = str(palette.get("progress_hex") or "DFC192").lstrip("#")
                dur_safe = max(0.5, total_duration)
                fg_lines.append(f"color=c=0x{prog_hex}:s={canvas_w}x{bar_h}:r={fps}:d={dur_safe + 1.0:.3f}[vpbar]")
                fg_lines.append(f"[{cur_v}]drawbox=x=0:y=0:w=iw:h={bar_h}:color=white@0.15:t=fill[vpb_trk]")
                fg_lines.append(
                    f"[vpb_trk][vpbar]overlay=x='-W+W*min(1\\,t/{dur_safe:.3f})':y=0:shortest=1[vpb]"
                )
                cur_v = "vpb"

            # 4) 字幕烧录（支持 libass 时走极速原生 ass 滤镜；缺失 libass 或失败时无感切换 Pillow 2x 透明字幕轨）
            if sub_ov_idx >= 0 and sub_ov is not None:
                fg_lines.append(f"[{sub_ov_idx}:v]fps={fps},format=rgba[vsub_ov]")
                fg_lines.append(f"[{cur_v}][vsub_ov]overlay=0:{sub_ov[1]}:format=rgb:shortest=1[vsub]")
                cur_v = "vsub"
            elif has_ass and not use_pillow_sub:
                # 进程 cwd 位于 work_dir，直接使用纯文件名 subtitles.ass 彻底杜绝 Windows 盘符冒号解析报错
                fg_lines.append(f"[{cur_v}]ass=subtitles.ass[vsub]")
                cur_v = "vsub"
            fg_lines.append(f"[{cur_v}]scale=out_color_matrix=bt709,format=yuv420p[vfinal]")

            # 专业听觉链路：BGM 侧链闪避（sidechaincompress）+ 响度标准化（loudnorm）+ 首尾淡入淡出
            fg_lines.append("[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[voice0]")
            cur_a = "voice0"

            if bgm_idx >= 0:
                bgm_vol = float(spec.audio_global.bgm_volume)
                fg_lines.append(
                    f"[{bgm_idx}:a]atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={bgm_vol:.3f}[bgm0]"
                )
                if spec.audio_global.bgm_ducking and has_any_voice:
                    th = max(0.005, min(0.5, float(spec.audio_global.bgm_duck_threshold)))
                    ratio = max(1.5, min(20.0, float(spec.audio_global.bgm_duck_ratio)))
                    fg_lines.append(
                        f"[{cur_a}]asplit=2[vmix][vsc];"
                        f"[bgm0][vsc]sidechaincompress=threshold={th:.4f}:ratio={ratio:.2f}:attack=25:release=320[bgmd];"
                        f"[vmix][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amixed]"
                    )
                else:
                    fg_lines.append(
                        f"[{cur_a}][bgm0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amixed]"
                    )
                cur_a = "amixed"

            audio_tail_ops: list[str] = []
            if not is_preview and (has_any_voice or bgm_idx >= 0):
                lufs = max(-24.0, min(-8.0, float(spec.audio_global.loudnorm_lufs or -14.0)))
                audio_tail_ops.append(f"loudnorm=I={lufs:.1f}:TP=-1.5:LRA=11")
            fi = float(spec.audio_global.fade_in_sec or 0.0)
            fo = float(spec.audio_global.fade_out_sec or 0.0)
            if fi >= 0.05 and total_duration > fi * 2:
                audio_tail_ops.append(f"afade=t=in:st=0:d={fi:.2f}")
            if fo >= 0.05 and total_duration > fo * 2:
                fo_st = max(0.0, total_duration - fo)
                audio_tail_ops.append(f"afade=t=out:st={fo_st:.2f}:d={fo:.2f}")
            audio_tail_ops.append("aresample=48000")
            fg_lines.append(f"[{cur_a}]{','.join(audio_tail_ops)}[afinal]")

            master_fg_file = work_dir / "master_graph.txt"
            master_fg_file.write_text(";\n".join(fg_lines), encoding="utf-8")

            enc_args = build_video_encoder_args(chosen_enc, mode=enc_mode)
            label = f"正在合成成片（{chosen_enc}）" if not is_preview else "正在生成 5 秒样片"
            cmd = [
                exe,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                *inputs,
                "-filter_complex_script",
                "master_graph.txt",
                "-map",
                "[vfinal]",
                "-map",
                "[afinal]",
                *enc_args,
                "-c:a",
                "aac",
                "-b:a",
                "128k" if is_preview else "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-shortest",
                "-y",
                str(out_mp4),
            ]
            return _run_subprocess_checked(
                ctx,
                cmd,
                cwd=work_dir,
                timeout=timeout_sec,
                progress_duration=total_duration,
                progress_range=(55.0, 94.0),
                progress_label=label,
            )

        use_pillow_sub = bool(has_ass and (not ffmpeg_supports_filter("ass", exe)))
        rc, err_txt = _try_encode(encoder, use_pillow_sub=use_pillow_sub)
        if rc == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
            return encoder

        # 运行时二次安全兜底：即使预探测通过，若 libass/fontconfig 仍触发报错，立即无感切换 Pillow 2x 字幕轨重试
        err_low = (err_txt or "").lower()
        if (
            has_ass
            and not use_pillow_sub
            and timed_cues
            and any(tok in err_low for tok in ("no such filter", "ass", "fontconfig", "around: [vsub]", "subtitles.ass"))
        ):
            use_pillow_sub = True
            ctx.report(54.0, "检测到本机 FFmpeg 字幕滤镜受限，已自动切换 2x 透明字幕轨重试…")
            out_mp4.unlink(missing_ok=True)
            rc_p, err_p = _try_encode(encoder, use_pillow_sub=True)
            if rc_p == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
                return encoder
            err_txt = err_p

        if encoder != "libx264":
            mark_hw_encoder_failed(encoder)
            ctx.report(56.0, f"硬件编码器 {encoder} 当前驱动不可用，已自动无缝切换 libx264 重试…")
            out_mp4.unlink(missing_ok=True)
            rc2, err_txt2 = _try_encode("libx264", use_pillow_sub=use_pillow_sub)
            if rc2 == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
                return "libx264"
            err_txt = err_txt2

        raise RemixCompileError(f"最终视频编码合成失败：{_extract_ffmpeg_error_summary(err_txt)}")
