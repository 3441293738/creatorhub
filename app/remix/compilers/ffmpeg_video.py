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

from PIL import Image, ImageOps

from ..config import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, validate_local_media_path
from ..overlay import (
    render_cover_jpg,
    render_frame_chrome_png,
    render_scene_callout_png,
    render_title_card_png,
)
from ..probe import (
    build_video_encoder_args,
    extract_video_frame_jpg,
    ffmpeg_creation_kwargs,
    mark_hw_encoder_failed,
    probe_video_info,
    require_ffmpeg,
    select_video_encoder,
    snap_end_to_scene_cut,
)
from ..schema import RemixScene, RemixSpec, WatermarkMaskSpec
from ..subtitle import TimedSubtitleInput, generate_ass_subtitles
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


def _even(val: float | int) -> int:
    return max(2, int(math.ceil(float(val) / 2.0) * 2))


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
        return "eq=contrast=1.05:saturation=1.09:brightness=0.012"
    if preset == "warm_film":
        return "eq=contrast=1.04:saturation=1.08:brightness=0.018,colorbalance=rs=0.035:gs=0.01:bs=-0.025"
    if preset == "cool_tech":
        return "eq=contrast=1.06:saturation=1.04,colorbalance=rs=-0.025:gs=0.01:bs=0.045"
    if preset == "high_contrast":
        return "eq=contrast=1.13:saturation=1.12"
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

        scale_ratio = 0.5 if is_preview and min(spec.canvas.width, spec.canvas.height) >= 960 else 1.0
        canvas_w = _even(spec.canvas.width * scale_ratio)
        canvas_h = _even(spec.canvas.height * scale_ratio)
        fps = 24 if is_preview else int(spec.canvas.fps or 30)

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

            # 计算精确时间轴与转场偏移，生成 ASS 字幕
            ctx.report(50.0, "正在排版 2x 超清标题框与动态安全区字幕…")
            use_xfade = (
                not is_preview
                and 2 <= len(prepared_list) <= 10
                and any(
                    p.scene.transition_out.type != "none" and p.scene.transition_out.duration_sec >= 0.12
                    for p in prepared_list[:-1]
                )
            )

            timed_subs: list[TimedSubtitleInput] = []
            timeline_cursor = 0.0
            for idx, p in enumerate(prepared_list):
                sc_start = timeline_cursor
                sc_end = sc_start + p.duration_sec
                sub_txt = (p.scene.narration.text or "").strip()
                if sub_txt and p.scene.id not in {"__intro__", "__outro__"}:
                    timed_subs.append(
                        TimedSubtitleInput(
                            scene_id=p.scene.id,
                            start_sec=round(sc_start, 3),
                            end_sec=round(max(sc_start + 0.25, sc_end - 0.05), 3),
                            text=sub_txt,
                            bilingual_text=p.scene.narration.bilingual_text,
                        )
                    )
                overlap = 0.0
                if use_xfade and idx < len(prepared_list) - 1:
                    tr = p.scene.transition_out
                    if tr.type != "none" and tr.duration_sec >= 0.12:
                        overlap = min(tr.duration_sec, p.duration_sec * 0.35, prepared_list[idx + 1].duration_sec * 0.35)
                timeline_cursor = sc_end - overlap

            total_duration = max(0.5, round(timeline_cursor, 3))

            # 生成全局静态叠层 PNG（支持预演缩放）
            chrome_png = render_frame_chrome_png(spec, cache_dir=ctx.cache_dir)
            local_chrome_name = ""
            if chrome_png is not None and chrome_png.is_file():
                local_chrome = work_dir / "chrome.png"
                if scale_ratio != 1.0:
                    with Image.open(chrome_png) as c_im:
                        c_im.resize((canvas_w, canvas_h), Image.Resampling.LANCZOS).save(local_chrome, format="PNG")
                else:
                    shutil.copy2(chrome_png, local_chrome)
                local_chrome_name = "chrome.png"

            # 生成 ASS 字幕（直接写入 work_dir/subtitles.ass，规避 Windows 盘符冒号滤镜转义问题）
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

            out_filename = "preview_480p.mp4" if is_preview else f"final_{ctx.job_id}.mp4"
            final_mp4 = ctx.project_dir / out_filename
            temp_final_mp4 = work_dir / "output_final.mp4"

            actual_encoder = self._encode_master(
                ctx,
                exe=exe,
                joined_video=joined_video,
                joined_voice=joined_voice,
                has_any_voice=any(p.has_voice for p in prepared_list),
                local_chrome_name=local_chrome_name,
                has_ass=ass_generated is not None,
                spec=spec,
                total_duration=total_duration,
                encoder=encoder,
                is_preview=is_preview,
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
                    else:
                        frame_t = min(max(0.1, float(spec.cover.frame_sec)), max(0.1, total_duration - 0.2))
                        base_img = extract_video_frame_jpg(
                            final_resolved,
                            sec=frame_t,
                            max_side=max(spec.canvas.width, spec.canvas.height),
                            cache_dir=ctx.cache_dir,
                        )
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

        # 渲染分镜角标 PNG（如有）
        callout_png: Path | None = None
        if scene.callout.enabled and scene.callout.text.strip():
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
        progress_range: tuple[float, float] = (10.0, 48.0),
    ) -> Path:
        vis = scene.visual
        src_sig = (
            f"{source_file}|{source_file.stat().st_size}|{source_file.stat().st_mtime_ns}"
            if source_file is not None
            else f"card:{vis.card_title}:{vis.card_body}:{scene.narration.text}"
        )
        erase_sig = (
            f"{spec.subtitles.erase_original}:"
            f"{spec.subtitles.erase_x_pct:.3f}:{spec.subtitles.erase_y_pct:.3f}:"
            f"{spec.subtitles.erase_w_pct:.3f}:{spec.subtitles.erase_h_pct:.3f}"
            if spec.subtitles.erase_original != "none"
            else "none"
        )
        cache_payload = {
            "v": 5,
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

        if vis_kind in {"image_slide", "title_card"}:
            if vis_kind == "title_card" or source_file is None:
                img_src = render_title_card_png(
                    scene,
                    spec.canvas,
                    theme=spec.header_bar.theme,
                    font_name=spec.subtitles.font_name,
                    cache_dir=ctx.cache_dir,
                )
            else:
                # 先用 Pillow 合成适配好比例的高清静态底图，再交由 FFmpeg 做平滑运镜或帧流输出
                fitted_jpg = work_dir / f"slide_fit_{index:03d}.jpg"
                self._fit_image_to_canvas(source_file, canvas_w, canvas_h, spec.canvas.fit_mode, spec.canvas.bg_color, fitted_jpg)
                img_src = fitted_jpg

            total_frames = max(1, int(round(target_dur * fps)))
            kb = vis.ken_burns
            if kb != "none" and not is_preview:
                inputs.extend(["-i", str(img_src)])
                if kb == "zoom_in":
                    zp = f"zoompan=z='min(zoom+0.0012,1.12)':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                elif kb == "zoom_out":
                    zp = f"zoompan=z='if(eq(on,1),1.12,max(1.0,zoom-0.0012))':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={canvas_w}x{canvas_h}:fps={fps}"
                else:
                    zp = f"zoompan=z='1.08':d={total_frames}:x='(iw-iw/zoom)*on/{max(1, total_frames)}':y='(ih-ih/zoom)/2':s={canvas_w}x{canvas_h}:fps={fps}"
                filter_parts.append(f"[0:v]scale={canvas_w * 2}:{canvas_h * 2},{zp},setsar=1[vfit]")
            else:
                inputs.extend(["-loop", "1", "-t", f"{target_dur:.3f}", "-r", str(fps), "-i", str(img_src)])
                filter_parts.append(f"[0:v]scale={canvas_w}:{canvas_h},fps={fps},setsar=1[vfit]")
        else:
            assert source_file is not None
            if start_s > 0:
                inputs.extend(["-ss", f"{start_s:.3f}"])
            inputs.extend(["-t", f"{raw_span:.3f}", "-i", str(source_file)])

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

            if fit == "center_crop" or (fit == "blur_bg_card" and same_aspect):
                bias_01 = max(0.0, min(1.0, 0.5 + 0.5 * float(vis.crop_x_bias or 0.0)))
                filter_parts.append(
                    f"[0:v]{pts_expr},fps={fps},"
                    f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                    f"crop={canvas_w}:{canvas_h}:'(iw-{canvas_w})*{bias_01:.4f}':'(ih-{canvas_h})/2',"
                    f"setsar=1[vfit]"
                )
            elif fit == "contain_pad":
                filter_parts.append(
                    f"[0:v]{pts_expr},fps={fps},"
                    f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,"
                    f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2:color={bg_hex},"
                    f"setsar=1[vfit]"
                )
            else:
                # blur_bg_card（跨画幅重构，如 16:9 横转 9:16/3:4 竖屏）：1/4 降采样高速高斯模糊底 + 等比满宽清晰主画幅
                sigma_q = max(2.0, min(20.0, float(spec.canvas.bg_blur_sigma or 28.0) / 4.0))
                bw_q = max(64, _even(canvas_w / 4))
                bh_q = max(64, _even(canvas_h / 4))
                filter_parts.append(
                    f"[0:v]{pts_expr},fps={fps},split=2[vbg0][vfg0];"
                    f"[vbg0]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                    f"crop={canvas_w}:{canvas_h},scale={bw_q}:{bh_q},gblur=sigma={sigma_q:.1f},"
                    f"scale={canvas_w}:{canvas_h},eq=brightness=-0.07:saturation=0.92,setsar=1[vbg];"
                    f"[vfg0]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,setsar=1[vfg];"
                    f"[vbg][vfg]overlay=(W-w)/2:(H-h)/2,setsar=1[vfit]"
                )

        cur_label = "vfit"

        # 水印遮罩处理
        for m_idx, mask in enumerate(spec.watermark_masks):
            nxt_lbl = f"vwm{m_idx}"
            wm_expr = self._build_watermark_filter(cur_label, nxt_lbl, mask, canvas_w, canvas_h, bg_hex)
            if wm_expr:
                filter_parts.append(wm_expr)
                cur_label = nxt_lbl

        # 原片硬字幕无痕擦除 / 磨砂底栏遮盖（在烧录新 ASS 字幕之前先行净化底画面，彻底消除双层字幕重叠）
        if vis_kind == "video_clip" and spec.subtitles.erase_original in {"delogo_blur", "frosted_bar"}:
            sub_clean_expr = self._build_orig_subtitle_erase_filter(
                cur_label, "vsubclean", spec, canvas_w, canvas_h
            )
            if sub_clean_expr:
                filter_parts.append(sub_clean_expr)
                cur_label = "vsubclean"

        # 多机位特写切镜（zoom_ratio）与动态平滑推拉运镜（ken_burns on video_clip）
        zr = max(1.0, min(1.6, float(vis.zoom_ratio or 1.0)))
        if vis_kind == "video_clip" and (zr > 1.015 or (vis.ken_burns != "none" and not is_preview)):
            if vis.ken_burns != "none" and not is_preview:
                eff_z = max(zr, 1.14)
                zw = _even(canvas_w * eff_z)
                zh = _even(canvas_h * eff_z)
                dx = max(2, zw - canvas_w)
                dy = max(2, zh - canvas_h)
                dur_safe = max(0.5, target_dur)
                if vis.ken_burns == "zoom_in":
                    cx_expr = f"{int(dx * 0.5)}"
                    cy_expr = f"{int(dy * 0.54)}-({int(dy * 0.24)})*min(1\\,t/{dur_safe:.3f})"
                elif vis.ken_burns == "zoom_out":
                    cx_expr = f"{int(dx * 0.5)}"
                    cy_expr = f"{int(dy * 0.30)}+({int(dy * 0.24)})*min(1\\,t/{dur_safe:.3f})"
                else:
                    cx_expr = f"({dx})*min(1\\,t/{dur_safe:.3f})"
                    cy_expr = f"{int(dy * 0.40)}"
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

        # 分镜重点角标 PNG 叠加
        if callout_png is not None:
            inputs.extend(["-i", str(callout_png)])
            filter_parts.append(f"[{cur_label}][1:v]overlay=0:0:format=auto[vco]")
            cur_label = "vco"

        filter_parts.append(
            f"[{cur_label}]trim=duration={target_dur:.3f},setpts=PTS-STARTPTS,format=yuv420p[vout]"
        )
        fg_str = ";".join(filter_parts)

        enc_mode = "preview" if is_preview else "final"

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
            raise RemixCompileError(f"分镜「{scene.label}」画面预处理失败：{err_txt.strip()[-220:]}")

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
        out_jpg: Path,
    ) -> None:
        from PIL import ImageFilter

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
            canvas = ImageOps.fit(src, (w, h), method=Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(22))
            fg = src.copy()
            fg.thumbnail((w, h), Image.Resampling.LANCZOS)
            canvas.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
        canvas.save(out_jpg, format="JPEG", quality=92)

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
    ) -> str:
        """柔和遮盖原视频烧录硬字幕：采用降采样双向高斯模糊（避免大面积 delogo 产生纵向竖条拉丝伪影）。"""
        sub = spec.subtitles
        ex = max(4, min(canvas_w - 24, _even(float(sub.erase_x_pct) * canvas_w)))
        ey = max(4, min(canvas_h - 24, _even(float(sub.erase_y_pct) * canvas_h)))
        ew = max(16, min(canvas_w - ex - 4, _even(float(sub.erase_w_pct) * canvas_w)))
        eh = max(16, min(canvas_h - ey - 4, _even(float(sub.erase_h_pct) * canvas_h)))
        if ew < 16 or eh < 16:
            return ""
        dw = max(16, _even(ew / 6))
        dh = max(8, _even(eh / 6))
        if sub.erase_original == "frosted_bar":
            return (
                f"[{in_lbl}]split=2[{out_lbl}_m][{out_lbl}_c];"
                f"[{out_lbl}_c]crop={ew}:{eh}:{ex}:{ey},scale={dw}:{dh},gblur=sigma=4.5,"
                f"scale={ew}:{eh},eq=brightness=-0.22:contrast=0.82:saturation=0.85[{out_lbl}_b];"
                f"[{out_lbl}_m][{out_lbl}_b]overlay={ex}:{ey},"
                f"drawbox=x={ex}:y={ey}:w={ew}:h={eh}:color=0x090D16@0.42:t=fill[{out_lbl}]"
            )
        return (
            f"[{in_lbl}]split=2[{out_lbl}_m][{out_lbl}_c];"
            f"[{out_lbl}_c]crop={ew}:{eh}:{ex}:{ey},scale={dw}:{dh},gblur=sigma=3.8,"
            f"scale={ew}:{eh},eq=brightness=-0.06:contrast=0.92[{out_lbl}_b];"
            f"[{out_lbl}_m][{out_lbl}_b]overlay={ex}:{ey}[{out_lbl}]"
        )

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

        # 情况 B：保留原视频人声（支持原声变速同步与音量缩放）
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
                "-map", "[vout]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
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
        local_chrome_name: str,
        has_ass: bool,
        spec: RemixSpec,
        total_duration: float,
        encoder: str,
        is_preview: bool,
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

        inputs: list[str] = ["-i", str(joined_video), "-i", str(joined_voice)]
        next_idx = 2
        chrome_idx = -1
        bgm_idx = -1

        if local_chrome_name:
            inputs.extend(["-i", local_chrome_name])
            chrome_idx = next_idx
            next_idx += 1
        if bgm_file is not None:
            inputs.extend(["-stream_loop", "-1", "-t", f"{total_duration + 1.0:.2f}", "-i", str(bgm_file)])
            bgm_idx = next_idx
            next_idx += 1

        fg_lines: list[str] = []
        cur_v = "0:v"
        if chrome_idx >= 0:
            fg_lines.append(f"[{cur_v}][{chrome_idx}:v]overlay=0:0:format=auto[vch]")
            cur_v = "vch"
        if has_ass:
            # 进程 cwd 位于 work_dir，直接使用纯文件名 subtitles.ass 彻底杜绝 Windows 盘符冒号解析报错
            fg_lines.append(f"[{cur_v}]ass=subtitles.ass[vsub]")
            cur_v = "vsub"
        fg_lines.append(f"[{cur_v}]format=yuv420p[vfinal]")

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

        enc_mode = "preview" if is_preview else "final"
        timeout_sec = float(ctx.settings.render_timeout_seconds or 600)

        def _try_encode(chosen_enc: str) -> tuple[int, str]:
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

        rc, err_txt = _try_encode(encoder)
        if rc == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
            return encoder

        if encoder != "libx264":
            mark_hw_encoder_failed(encoder)
            ctx.report(56.0, f"硬件编码器 {encoder} 当前驱动不可用，已自动无缝切换 libx264 重试…")
            out_mp4.unlink(missing_ok=True)
            rc2, err_txt2 = _try_encode("libx264")
            if rc2 == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
                return "libx264"
            err_txt = err_txt2

        raise RemixCompileError(f"最终视频编码合成失败：{err_txt.strip()[-260:]}")
