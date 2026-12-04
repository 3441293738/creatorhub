"""剪映专业版（JianyingPro / CapCut）多轨本地草稿导出编译器。

自动生成自包含草稿包（draft_content.json + draft_meta_info.json + materials/），
将粗剪分镜轨、2x 标题叠层轨、可二次编辑字幕文本轨、TTS 配音轨与 BGM 轨完整交付给剪映精修。
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import time
import uuid
from typing import Any

from ..config import (
    AUDIO_EXTS,
    IMAGE_EXTS,
    VIDEO_EXTS,
    detect_default_jianying_dir,
    validate_local_media_path,
)
from ..overlay import render_frame_chrome_png, render_title_card_png
from ..probe import probe_video_info
from ..subtitle import TimedSubtitleInput, _speech_weight, split_text_for_subtitle_lines
from .base import CompileContext, CompileResult, RemixCompileError, TargetCompiler

US_PER_SEC = 1_000_000


def _jy_id() -> str:
    return str(uuid.uuid4()).upper()


def _hex_to_float_rgb(hex_color: str) -> list[float]:
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) < 6:
        h = "FFFFFF"
    return [
        round(int(h[0:2], 16) / 255.0, 4),
        round(int(h[2:4], 16) / 255.0, 4),
        round(int(h[4:6], 16) / 255.0, 4),
    ]


def _safe_folder_name(raw: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (raw or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    return (cleaned or "CreatorHub_Remix")[:56]


class JianyingDraftCompiler(TargetCompiler):
    """将 RemixSpec 编译为剪映专业版多轨本地工程目录。"""

    def compile(self, ctx: CompileContext) -> CompileResult:
        spec = ctx.spec
        enabled_scenes = [sc for sc in spec.scenes if sc.enabled]
        if not enabled_scenes:
            raise RemixCompileError("当前工程没有启用的分镜片段，无法导出剪映草稿")

        ctx.report(12.0, "正在收集草稿媒体素材与时间轴…")
        safe_title = _safe_folder_name(f"{spec.project_title}_{ctx.job_id}")
        local_bundle_root = ctx.project_dir / f"jianying_{ctx.job_id}" / safe_title
        materials_dir = local_bundle_root / "materials"
        materials_dir.mkdir(parents=True, exist_ok=True)

        videos_mat: list[dict[str, Any]] = []
        audios_mat: list[dict[str, Any]] = []
        texts_mat: list[dict[str, Any]] = []
        speeds_mat: list[dict[str, Any]] = []
        canvases_mat: list[dict[str, Any]] = []
        sound_mappings_mat: list[dict[str, Any]] = []

        copied_media_map: dict[Path, tuple[str, Path, dict[str, Any]]] = {}

        def _stage_video_or_photo(src_path: Path, *, is_photo: bool = False) -> tuple[str, Path, dict[str, Any]]:
            resolved = src_path.resolve()
            if resolved in copied_media_map:
                return copied_media_map[resolved]
            mat_id = _jy_id()
            dest_name = f"{mat_id[:8]}_{resolved.name}"
            dest_path = (materials_dir / dest_name).resolve()
            shutil.copy2(resolved, dest_path)

            if is_photo or resolved.suffix.lower() in IMAGE_EXTS:
                from PIL import Image

                with Image.open(dest_path) as im:
                    w, h = im.size
                info = {"duration": 10800.0, "width": w, "height": h, "has_audio": False}
                m_type = "photo"
                dur_us = 10800 * US_PER_SEC
            else:
                info = probe_video_info(dest_path)
                m_type = "video"
                dur_us = max(US_PER_SEC, int(round(float(info.get("duration") or 5.0) * US_PER_SEC)))

            videos_mat.append({
                "audio_fade": None,
                "category_id": "",
                "category_name": "local",
                "check_flag": 63487,
                "crop": {
                    "lower_left_x": 0.0, "lower_left_y": 1.0,
                    "lower_right_x": 1.0, "lower_right_y": 1.0,
                    "upper_left_x": 0.0, "upper_left_y": 0.0,
                    "upper_right_x": 1.0, "upper_right_y": 0.0,
                },
                "crop_ratio": "free",
                "crop_scale": 1.0,
                "duration": dur_us,
                "height": int(info.get("height") or spec.canvas.height),
                "id": mat_id,
                "local_material_id": "",
                "material_id": mat_id,
                "material_name": resolved.name,
                "media_path": "",
                "path": str(dest_path),
                "type": m_type,
                "volume": 1.0,
                "width": int(info.get("width") or spec.canvas.width),
            })
            copied_media_map[resolved] = (mat_id, dest_path, info)
            return mat_id, dest_path, info

        def _stage_audio(src_path: Path, name_hint: str) -> tuple[str, int]:
            resolved = src_path.resolve()
            mat_id = _jy_id()
            dest_name = f"aud_{mat_id[:8]}_{resolved.name}"
            dest_path = (materials_dir / dest_name).resolve()
            shutil.copy2(resolved, dest_path)
            info = probe_video_info(dest_path)
            dur_us = max(int(0.3 * US_PER_SEC), int(round(float(info.get("duration") or 3.0) * US_PER_SEC)))
            audios_mat.append({
                "app_id": 0,
                "category_id": "",
                "category_name": "local",
                "check_flag": 1,
                "duration": dur_us,
                "id": mat_id,
                "local_material_id": mat_id,
                "music_id": mat_id,
                "name": name_hint or resolved.stem,
                "path": str(dest_path),
                "source_platform": 0,
                "type": "extract_music",
                "wave_points": [],
            })
            return mat_id, dur_us

        main_video_segments: list[dict[str, Any]] = []
        tts_audio_segments: list[dict[str, Any]] = []
        timed_subs: list[TimedSubtitleInput] = []
        timeline_us = 0

        for idx, sc in enumerate(enabled_scenes, 1):
            ctx.check_canceled()
            pct = 20.0 + 45.0 * (idx / max(1, len(enabled_scenes)))
            ctx.report(pct, f"正在写入分镜轨道 ({idx}/{len(enabled_scenes)})：{sc.label}")

            vis = sc.visual
            if vis.kind == "title_card":
                card_png = render_title_card_png(
                    sc,
                    spec.canvas,
                    theme=spec.header_bar.theme,
                    font_name=spec.subtitles.font_name,
                    cache_dir=ctx.cache_dir,
                    scene_index=idx,
                    total_scenes=len(enabled_scenes),
                )
                mat_id, _, _ = _stage_video_or_photo(card_png, is_photo=True)
                src_start_us = 0
                raw_span_sec = max(1.0, vis.end_sec - vis.start_sec)
            else:
                src_file = validate_local_media_path(
                    vis.source_path,
                    allowed_exts=VIDEO_EXTS | IMAGE_EXTS,
                    label=f"分镜「{sc.label}」素材",
                    cfg=ctx.settings,
                )
                is_img = src_file.suffix.lower() in IMAGE_EXTS or vis.kind == "image_slide"
                mat_id, _, m_info = _stage_video_or_photo(src_file, is_photo=is_img)
                src_total = float(m_info.get("duration") or 10.0)
                st_s = max(0.0, float(vis.start_sec or 0.0))
                ed_s = max(st_s + 0.8, float(vis.end_sec or (st_s + 4.0)))
                if not is_img and src_total > 0.5:
                    ed_s = min(src_total, ed_s)
                    if ed_s <= st_s + 0.3:
                        st_s = max(0.0, src_total - min(3.0, src_total))
                        ed_s = src_total
                src_start_us = 0 if is_img else int(round(st_s * US_PER_SEC))
                raw_span_sec = max(0.8, ed_s - st_s)

            speed_val = max(0.5, float(vis.speed or 1.0))
            tts_clip = ctx.tts_clips.get(sc.id)
            if sc.audio_mode == "tts_replace" and tts_clip is not None and tts_clip.audio_path.is_file():
                aud_id, aud_dur_us = _stage_audio(tts_clip.audio_path, f"配音_{sc.id}")
                pause_us = int(round(float(sc.narration.pause_after_sec or 0.18) * US_PER_SEC))
                target_dur_us = aud_dur_us + pause_us
                speed_id_a = _jy_id()
                speeds_mat.append({"curve_speed": None, "id": speed_id_a, "mode": 0, "speed": 1.0, "type": "speed"})
                sm_id_a = _jy_id()
                sound_mappings_mat.append({"audio_channel_mapping": 0, "id": sm_id_a, "is_config_open": False, "type": ""})
                tts_audio_segments.append({
                    "enable_adjust": True,
                    "extra_material_refs": [speed_id_a, sm_id_a],
                    "id": _jy_id(),
                    "material_id": aud_id,
                    "render_index": 0,
                    "source_timerange": {"duration": aud_dur_us, "start": 0},
                    "speed": 1.0,
                    "target_timerange": {"duration": aud_dur_us, "start": timeline_us},
                    "track_attribute": 0,
                    "visible": True,
                    "volume": 1.0,
                })
            else:
                target_dur_us = max(int(0.6 * US_PER_SEC), int(round((raw_span_sec / speed_val) * US_PER_SEC)))

            src_dur_us = int(round(raw_span_sec * US_PER_SEC))
            eff_speed = round(src_dur_us / max(1, target_dur_us), 4)

            sp_id = _jy_id()
            speeds_mat.append({"curve_speed": None, "id": sp_id, "mode": 0, "speed": eff_speed, "type": "speed"})
            cv_id = _jy_id()
            canvases_mat.append({
                "album_image": "",
                "blur": round(min(1.0, float(spec.canvas.bg_blur_sigma or 0.0) / 50.0), 3)
                if spec.canvas.fit_mode == "blur_bg_card"
                else 0.0,
                "color": spec.canvas.bg_color,
                "id": cv_id,
                "image": "",
                "image_id": "",
                "image_name": "",
                "source_platform": 0,
                "team_id": "",
                "type": "canvas_blur" if spec.canvas.fit_mode == "blur_bg_card" else "canvas_color",
            })
            sm_id = _jy_id()
            sound_mappings_mat.append({"audio_channel_mapping": 0, "id": sm_id, "is_config_open": False, "type": ""})

            clip_vol = 0.0 if sc.audio_mode in {"tts_replace", "mute"} else float(sc.original_volume)
            main_video_segments.append({
                "cartoon": False,
                "clip": {
                    "alpha": 1.0,
                    "flip": {"horizontal": bool(vis.mirror), "vertical": False},
                    "rotation": 0.0,
                    "scale": {"x": 1.0, "y": 1.0},
                    "transform": {"x": 0.0, "y": 0.0},
                },
                "enable_adjust": True,
                "enable_color_curves": True,
                "enable_color_wheels": True,
                "enable_lut": True,
                "enable_smart_color_adjust": False,
                "extra_material_refs": [sp_id, cv_id, sm_id],
                "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
                "id": _jy_id(),
                "material_id": mat_id,
                "render_index": 0,
                "source_timerange": {"duration": src_dur_us, "start": src_start_us},
                "speed": eff_speed,
                "target_timerange": {"duration": target_dur_us, "start": timeline_us},
                "track_attribute": 0,
                "visible": True,
                "volume": clip_vol,
            })

            if (sc.narration.text or "").strip():
                timed_subs.append(
                    TimedSubtitleInput(
                        scene_id=sc.id,
                        start_sec=timeline_us / US_PER_SEC,
                        end_sec=(timeline_us + target_dur_us) / US_PER_SEC,
                        text=sc.narration.text.strip(),
                        bilingual_text=sc.narration.bilingual_text.strip(),
                    )
                )

            timeline_us += target_dur_us

        tracks: list[dict[str, Any]] = [
            {
                "attribute": 0,
                "flag": 0,
                "id": _jy_id(),
                "is_default_name": True,
                "name": "",
                "segments": main_video_segments,
                "type": "video",
            }
        ]

        # 轨道 2：2x 超采样上下标题框 + Logo 透明 PNG 覆叠轨
        chrome_png = render_frame_chrome_png(spec, cache_dir=ctx.cache_dir)
        if chrome_png is not None and chrome_png.is_file():
            ch_mat_id, _, _ = _stage_video_or_photo(chrome_png, is_photo=True)
            sp_ch = _jy_id()
            speeds_mat.append({"curve_speed": None, "id": sp_ch, "mode": 0, "speed": 1.0, "type": "speed"})
            tracks.append({
                "attribute": 0,
                "flag": 0,
                "id": _jy_id(),
                "is_default_name": True,
                "name": "标题框叠层",
                "segments": [{
                    "cartoon": False,
                    "clip": {
                        "alpha": 1.0,
                        "flip": {"horizontal": False, "vertical": False},
                        "rotation": 0.0,
                        "scale": {"x": 1.0, "y": 1.0},
                        "transform": {"x": 0.0, "y": 0.0},
                    },
                    "enable_adjust": True,
                    "extra_material_refs": [sp_ch],
                    "id": _jy_id(),
                    "material_id": ch_mat_id,
                    "render_index": 4000,
                    "source_timerange": {"duration": timeline_us, "start": 0},
                    "speed": 1.0,
                    "target_timerange": {"duration": timeline_us, "start": 0},
                    "track_attribute": 0,
                    "visible": True,
                    "volume": 0.0,
                }],
                "type": "video",
            })

        # 轨道 3：可二次编辑字幕文本轨
        if spec.subtitles.enabled and timed_subs:
            text_segments: list[dict[str, Any]] = []
            fill_rgb = _hex_to_float_rgb(spec.subtitles.primary_color)
            stroke_rgb = _hex_to_float_rgb(spec.subtitles.outline_color)
            # 剪映坐标系 y 范围 [-1.0, 1.0]（中心为 0，向下为负或正视版本而定，常用 -0.52 表示偏下字幕区）
            jy_y = round((0.5 - float(spec.subtitles.y_pct)) * 2.0, 3)

            for item in timed_subs:
                lines = split_text_for_subtitle_lines(item.text, max_chars=spec.subtitles.max_chars_per_line)
                if not lines:
                    continue
                weights = [_speech_weight(ln) for ln in lines]
                total_w = sum(weights) or 1.0
                seg_total_us = max(int(0.3 * US_PER_SEC), int(round((item.end_sec - item.start_sec) * US_PER_SEC)))
                cur_us = int(round(item.start_sec * US_PER_SEC))
                end_limit_us = cur_us + seg_total_us

                for i_ln, (ln, w) in enumerate(zip(lines, weights)):
                    span_us = int(round(seg_total_us * (w / total_w)))
                    nxt_us = end_limit_us if i_ln == len(lines) - 1 else min(end_limit_us, cur_us + max(250_000, span_us))
                    dur_ln_us = max(200_000, nxt_us - cur_us)
                    txt_id = _jy_id()
                    jy_font_size = round(max(5.0, min(18.0, spec.subtitles.font_size / 6.5)), 1)
                    rich_content = json.dumps({
                        "styles": [{
                            "fill": {"alpha": 1.0, "content": {"render_type": "solid", "solid": {"alpha": 1.0, "color": fill_rgb}}},
                            "range": [0, len(ln)],
                            "size": jy_font_size,
                            "bold": True,
                            "strokes": [{"content": {"solid": {"alpha": 1.0, "color": stroke_rgb}}, "width": 0.08}],
                        }],
                        "text": ln,
                    }, ensure_ascii=False)
                    texts_mat.append({
                        "add_type": 0,
                        "alignment": 1,
                        "background_alpha": float(spec.subtitles.box_bg_alpha),
                        "background_color": spec.subtitles.outline_color,
                        "background_style": 1 if spec.subtitles.style_preset == "xhs_soft_box" else 0,
                        "bold_width": 0.0,
                        "check_flag": 7,
                        "content": rich_content,
                        "font_name": spec.subtitles.font_name,
                        "font_size": jy_font_size,
                        "global_alpha": 1.0,
                        "id": txt_id,
                        "letter_spacing": 0.0,
                        "line_spacing": 0.02,
                        "text_color": spec.subtitles.primary_color,
                        "text_size": int(round(jy_font_size * 2)),
                        "type": "subtitle",
                    })
                    text_segments.append({
                        "clip": {
                            "alpha": 1.0,
                            "flip": {"horizontal": False, "vertical": False},
                            "rotation": 0.0,
                            "scale": {"x": 1.0, "y": 1.0},
                            "transform": {"x": 0.0, "y": jy_y},
                        },
                        "extra_material_refs": [],
                        "id": _jy_id(),
                        "material_id": txt_id,
                        "render_index": 14000,
                        "source_timerange": None,
                        "speed": 1.0,
                        "target_timerange": {"duration": dur_ln_us, "start": cur_us},
                        "track_attribute": 0,
                        "visible": True,
                        "volume": 1.0,
                    })
                    cur_us = nxt_us

            if text_segments:
                tracks.append({
                    "attribute": 0,
                    "flag": 0,
                    "id": _jy_id(),
                    "is_default_name": True,
                    "name": "智能字幕",
                    "segments": text_segments,
                    "type": "text",
                })

        # 轨道 4：TTS 配音轨
        if tts_audio_segments:
            tracks.append({
                "attribute": 0,
                "flag": 0,
                "id": _jy_id(),
                "is_default_name": True,
                "name": "AI 配音",
                "segments": tts_audio_segments,
                "type": "audio",
            })

        # 轨道 5：BGM 音轨
        if spec.audio_global.bgm_path.strip() and float(spec.audio_global.bgm_volume) > 0.005:
            try:
                bgm_src = validate_local_media_path(
                    spec.audio_global.bgm_path,
                    allowed_exts=AUDIO_EXTS | VIDEO_EXTS,
                    label="BGM",
                    cfg=ctx.settings,
                )
                bgm_id, bgm_dur_us = _stage_audio(bgm_src, bgm_src.stem)
                use_dur_us = min(bgm_dur_us, timeline_us)
                sp_bgm = _jy_id()
                speeds_mat.append({"curve_speed": None, "id": sp_bgm, "mode": 0, "speed": 1.0, "type": "speed"})
                tracks.append({
                    "attribute": 0,
                    "flag": 0,
                    "id": _jy_id(),
                    "is_default_name": True,
                    "name": "BGM",
                    "segments": [{
                        "enable_adjust": True,
                        "extra_material_refs": [sp_bgm],
                        "id": _jy_id(),
                        "material_id": bgm_id,
                        "render_index": 0,
                        "source_timerange": {"duration": use_dur_us, "start": 0},
                        "speed": 1.0,
                        "target_timerange": {"duration": use_dur_us, "start": 0},
                        "track_attribute": 0,
                        "visible": True,
                        "volume": round(float(spec.audio_global.bgm_volume), 3),
                    }],
                    "type": "audio",
                })
            except Exception:
                pass

        ctx.report(82.0, "正在生成 draft_content.json 与草稿索引…")
        now_us = int(time.time() * US_PER_SEC)
        draft_id = _jy_id()

        draft_content = {
            "canvas_config": {
                "height": spec.canvas.height,
                "ratio": spec.canvas.aspect,
                "width": spec.canvas.width,
            },
            "color_space": 0,
            "config": {
                "adjust_max_index": 1,
                "attachment_info": [],
                "combination_max_index": 1,
                "export_range": None,
                "extract_audio_last_index": 1,
                "lyrics_recognition_id": "",
                "lyrics_sync": True,
                "maintrack_adsorb": True,
                "material_save_mode": 0,
                "multi_language_current": "none",
                "multi_language_list": [],
                "multi_language_main": "none",
                "multi_language_mode": "none",
                "original_sound_last_index": 1,
                "record_audio_last_index": 1,
                "sticker_max_index": 1,
                "subtitle_keywords_config": None,
                "subtitle_recognition_id": "",
                "subtitle_sync": True,
                "system_font_list": [],
                "video_mute": False,
                "zoom_info_params": None,
            },
            "cover": None,
            "create_time": now_us,
            "duration": timeline_us,
            "extra_info": None,
            "fps": float(spec.canvas.fps or 30),
            "free_render_index_mode_on": False,
            "group_container": None,
            "id": draft_id,
            "keyframes": {
                "adjusts": [], "audios": [], "effects": [], "filters": [],
                "handwrites": [], "stickers": [], "texts": [], "videos": [],
            },
            "last_modified_platform": {
                "app_id": 3704,
                "app_source": "lv",
                "app_version": "5.9.0",
                "os": "windows",
            },
            "materials": {
                "ai_translates": [],
                "audio_balances": [],
                "audio_effects": [],
                "audio_fades": [],
                "audio_track_indexes": [],
                "audios": audios_mat,
                "beats": [],
                "canvases": canvases_mat,
                "chromas": [],
                "color_curves": [],
                "digital_humans": [],
                "drafts": [],
                "effects": [],
                "flowers": [],
                "green_screens": [],
                "handwrites": [],
                "hsl": [],
                "images": [],
                "log_color_wheels": [],
                "loudnesses": [],
                "manual_deformations": [],
                "masks": [],
                "material_animations": [],
                "material_colors": [],
                "multi_language_refs": [],
                "placeholders": [],
                "plugin_effects": [],
                "primary_color_wheels": [],
                "realtime_denoises": [],
                "shapes": [],
                "smart_crops": [],
                "smart_relights": [],
                "sound_channel_mappings": sound_mappings_mat,
                "speeds": speeds_mat,
                "stickers": [],
                "tail_leaders": [],
                "text_templates": [],
                "texts": texts_mat,
                "time_marks": [],
                "transitions": [],
                "video_effects": [],
                "video_trackings": [],
                "videos": videos_mat,
                "vocal_beautifys": [],
                "vocal_separations": [],
            },
            "mutable_config": None,
            "name": safe_title,
            "new_version": "110.0.0",
            "platform": {
                "app_id": 3704,
                "app_source": "lv",
                "app_version": "5.9.0",
                "os": "windows",
            },
            "relationships": [],
            "render_index_track_mode_on": True,
            "retouch_cover": None,
            "source": "default",
            "static_cover_image_path": "",
            "time_marks": None,
            "tracks": tracks,
            "update_time": now_us,
            "version": 360000,
        }

        draft_meta = {
            "cloud_package_completed_time": "",
            "draft_cloud_capcut_purchase_info": "",
            "draft_cloud_last_action_download": False,
            "draft_cloud_materials": [],
            "draft_cloud_purchase_info": "",
            "draft_cloud_template_id": "",
            "draft_cloud_tutorial_info": "",
            "draft_cloud_videocut_purchase_info": "",
            "draft_cover": "draft_cover.jpg",
            "draft_deeplink_url": "",
            "draft_enterprise_info": {
                "draft_enterprise_extra": "",
                "draft_enterprise_id": "",
                "draft_enterprise_name": "",
                "enterprise_material": [],
            },
            "draft_fold_path": str(local_bundle_root.resolve()),
            "draft_id": draft_id,
            "draft_is_ai_packaging_used": False,
            "draft_is_ai_shorts": False,
            "draft_is_article_video_draft": False,
            "draft_is_from_deeplink": "false",
            "draft_is_invisible": False,
            "draft_materials": [
                {"type": 0, "value": []},
                {"type": 1, "value": []},
                {"type": 2, "value": []},
                {"type": 3, "value": []},
                {"type": 6, "value": []},
                {"type": 7, "value": []},
                {"type": 8, "value": []},
            ],
            "draft_materials_copied_info": [],
            "draft_name": safe_title,
            "draft_new_version": "",
            "draft_removable_storage_device": "",
            "draft_root_path": str(local_bundle_root.parent.resolve()),
            "draft_segment_extra_info": [],
            "draft_timeline_materials_size_": sum(
                f.stat().st_size for f in materials_dir.iterdir() if f.is_file()
            ),
            "draft_type": "",
            "tm_draft_cloud_completed": "",
            "tm_draft_cloud_modified": 0,
            "tm_draft_create": now_us,
            "tm_draft_modified": now_us,
            "tm_draft_removed": 0,
            "tm_duration": timeline_us,
        }

        (local_bundle_root / "draft_content.json").write_text(
            json.dumps(draft_content, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (local_bundle_root / "draft_meta_info.json").write_text(
            json.dumps(draft_meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        output_paths = [str(local_bundle_root.resolve())]

        # 若指定或探测到本机剪映草稿目录，同步复制一份（修正草稿内的材料绝对路径指向剪映目录）
        jy_dir_raw = (
            ctx.jianying_target_dir.strip()
            or ctx.settings.jianying_drafts_dir.strip()
            or detect_default_jianying_dir()
        )
        synced_jianying_dir = ""
        if jy_dir_raw:
            try:
                jy_parent = Path(jy_dir_raw).expanduser().resolve()
                if jy_parent.is_dir():
                    jy_dest = jy_parent / safe_title
                    if jy_dest.exists():
                        jy_dest = jy_parent / f"{safe_title}_{int(time.time()) % 10000}"
                    shutil.copytree(local_bundle_root, jy_dest)
                    # 重写草稿内路径引用指向剪映目录自身，确保移动原工程后剪映仍不丢素材
                    old_prefix = str(local_bundle_root.resolve())
                    new_prefix = str(jy_dest.resolve())
                    for fn in ("draft_content.json", "draft_meta_info.json"):
                        fp = jy_dest / fn
                        txt = fp.read_text(encoding="utf-8")
                        txt = txt.replace(
                            json.dumps(old_prefix)[1:-1],
                            json.dumps(new_prefix)[1:-1],
                        )
                        fp.write_text(txt, encoding="utf-8")
                    synced_jianying_dir = str(jy_dest.resolve())
                    output_paths.insert(0, synced_jianying_dir)
            except Exception:
                synced_jianying_dir = ""

        total_bytes = sum(f.stat().st_size for f in local_bundle_root.rglob("*") if f.is_file())
        return CompileResult(
            output_paths=output_paths,
            duration_seconds=round(timeline_us / US_PER_SEC, 2),
            file_size_bytes=total_bytes,
            encoder_used="jianying_draft_v5",
            extra={
                "local_draft_dir": str(local_bundle_root.resolve()),
                "synced_jianying_dir": synced_jianying_dir,
                "tracks_count": len(tracks),
            },
        )
