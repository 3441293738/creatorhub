"""通用视频创作工具箱引擎：长视频高光章节拆条、关键帧拼图视觉解说、本地素材库语义配画与多开头钩子裂变。"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlmodel import select

from app.agent.privacy import redact
from app.db import get_session
from app.models import ContentRecord, KeywordCollectionContent, ShareDownloadRecord
from app.progress_hub import run_in_io_pool, run_in_media_pool

from .config import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    RemixSettings,
    find_recipe,
    get_remix_settings,
    is_tts_ready,
    resolve_font_paths,
    resolve_runtime_director,
    resolve_runtime_vlm,
    validate_local_media_path,
)
from .director import (
    RemixDirectorError,
    _analyze_frames_locally_pillow,
    _escape_boundary,
    _extract_json_dict,
    _invoke_director_llm,
    _score_segment_hook_power,
)
from .probe import extract_video_frame_jpg, probe_video_info
from .schema import (
    ASPECT_DIMENSIONS,
    PLATFORM_SAFE_ZONES,
    RemixScene,
    RemixSpec,
    SceneCalloutSpec,
    SceneNarrationSpec,
    SceneTransitionSpec,
    SceneVisualSpec,
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2,}")
_STOP_WORDS = frozenset({
    "这个", "那个", "一个", "我们", "你们", "他们", "就是", "所以", "因为", "但是",
    "如果", "可以", "非常", "今天", "大家", "其实", "时候", "什么", "怎么", "没有",
    "视频", "画面", "镜头", "片段", "the", "and", "for", "with", "that", "this",
})


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(float(sec or 0.0))))
    return f"{s // 60:02d}:{s % 60:02d}"


def _extract_semantic_tokens(text: str) -> set[str]:
    """提取中英文关键词与中文双字切分特征集合，用于无向量库依赖的轻量级本地语义检索评分。"""
    raw = (text or "").lower()
    tokens: set[str] = set()
    for match in _TOKEN_RE.findall(raw):
        if match in _STOP_WORDS:
            continue
        if "\u4e00" <= match[0] <= "\u9fff":
            if len(match) <= 4:
                tokens.add(match)
            for idx in range(len(match) - 1):
                bg = match[idx : idx + 2]
                if bg not in _STOP_WORDS:
                    tokens.add(bg)
        else:
            tokens.add(match)
    return tokens


# ─────────────────── 1. 长视频高光章节识别与一源拆多条（1-to-N Highlight Splitter） ───────────────────

def _propose_highlights_locally(
    *,
    segments: list[dict[str, Any]],
    total_duration: float,
    max_clips: int,
    min_clip_sec: float,
    max_clip_sec: float,
    raw_title: str,
) -> list[dict[str, Any]]:
    """无外部模型调用时的本地高光章节切分与能量打分算法。"""
    dur = max(6.0, float(total_duration or 30.0))
    target_span = min(max_clip_sec, max(min_clip_sec, min(42.0, dur / max(2.0, min(float(max_clips), 5.0)))))

    clean_segs = [
        {
            "start": max(0.0, float(s.get("start") or 0.0)),
            "end": max(0.5, float(s.get("end") or 0.0)),
            "text": str(s.get("text") or "").strip(),
        }
        for s in (segments or [])
        if isinstance(s, dict) and str(s.get("text") or "").strip()
    ]

    windows: list[dict[str, Any]] = []
    if clean_segs:
        idx = 0
        n = len(clean_segs)
        while idx < n:
            st = clean_segs[idx]["start"]
            ed = clean_segs[idx]["end"]
            txts = [clean_segs[idx]["text"]]
            j = idx + 1
            while j < n and (clean_segs[j]["end"] - st) <= max_clip_sec:
                ed = clean_segs[j]["end"]
                txts.append(clean_segs[j]["text"])
                cur_len = ed - st
                if cur_len >= target_span and re.search(r"[。！？!?]$", clean_segs[j]["text"]):
                    j += 1
                    break
                j += 1
            if (ed - st) >= min(10.0, min_clip_sec * 0.7):
                joined = "，".join(txts)
                raw_sc = _score_segment_hook_power(st, ed, joined, dur)
                norm_score = max(62, min(96, int(round(58 + raw_sc * 9.5))))
                first_clause = re.split(r"[，,。！？!?；;]", txts[0])[0].strip()[:22]
                windows.append({
                    "start_sec": round(st, 2),
                    "end_sec": round(min(dur, ed), 2),
                    "title": first_clause or f"高光切片 {len(windows) + 1:02d}",
                    "hook_line": txts[0][:48],
                    "summary": joined[:140],
                    "score": norm_score,
                    "reason": "台词信息密度高、叙事起承完整",
                })
            idx = max(idx + 1, j)
    else:
        cursor = 0.0
        seq = 1
        base_name = (raw_title or "精选片段").splitlines()[0][:14]
        while cursor < dur - 5.0 and len(windows) < max_clips * 2:
            ed = min(dur, cursor + target_span)
            windows.append({
                "start_sec": round(cursor, 2),
                "end_sec": round(ed, 2),
                "title": f"{base_name} · 片段 {seq:02d}",
                "hook_line": f"{_fmt_mmss(cursor)} - {_fmt_mmss(ed)} 核心画面节选",
                "summary": "按均匀叙事时长切分的独立短视频窗口",
                "score": max(65, 88 - seq * 3),
                "reason": "按黄金完播时长均匀切分章节",
            })
            cursor = ed
            seq += 1

    windows.sort(key=lambda w: w["score"], reverse=True)
    picked = sorted(windows[:max_clips], key=lambda w: w["start_sec"])
    for idx_c, item in enumerate(picked, 1):
        item["id"] = f"hl_{idx_c:02d}"
    return picked


async def analyze_highlight_chapters(
    *,
    raw_title: str,
    segments: list[dict[str, Any]],
    total_duration: float,
    max_clips: int = 5,
    min_clip_sec: float = 15.0,
    max_clip_sec: float = 60.0,
    focus_instruction: str = "",
    cfg: RemixSettings | None = None,
) -> dict[str, Any]:
    """识别长视频中的高价值传播片段并输出 0~100 评分、独立标题与起止时间码。"""
    cfg = cfg or get_remix_settings()
    dur = max(5.0, float(total_duration or 30.0))
    cap = max(1, min(12, int(max_clips or 5)))
    min_s = max(8.0, min(90.0, float(min_clip_sec or 15.0)))
    max_s = max(min_s + 5.0, min(180.0, float(max_clip_sec or 60.0)))

    route = resolve_runtime_director(cfg=cfg)
    if route is not None and segments:
        seg_lines: list[str] = []
        for s in segments[:160]:
            if not isinstance(s, dict):
                continue
            txt = str(s.get("text") or "").strip()
            if not txt:
                continue
            st = float(s.get("start") or 0.0)
            ed = float(s.get("end") or (st + 3.0))
            seg_lines.append(f"[{st:.1f}s-{ed:.1f}s] {txt}")

        if seg_lines:
            sys_prompt = (
                "你是长视频高光切片主编。请从时间轴逐字稿中挑选最适合单独发成爆款短视频的高光章节。\n"
                f"要求：最多挑选 {cap} 条互不重叠的独立片段，每条时长尽量在 {min_s:.0f}~{max_s:.0f} 秒之间（总视频较短时可自适应缩放），"
                "每条必须上下文完整、具备抓人开头或高密度干货/情绪金句。\n"
                "严格输出 JSON 对象：\n"
                "{\n"
                '  "clips": [\n'
                "    {\n"
                '      "start_sec": 12.5,\n'
                '      "end_sec": 46.0,\n'
                '      "title": "16字内吸睛短视频标题",\n'
                '      "hook_line": "前3秒核心金句或悬念钩子",\n'
                '      "score": 92,\n'
                '      "reason": "简短说明推荐理由（如：反常识结论+完整案例闭环）"\n'
                "    }\n"
                "  ]\n"
                "}"
            )
            extra = f"\n【筛选偏好】{focus_instruction.strip()[:400]}" if focus_instruction.strip() else ""
            usr_prompt = (
                f"<media_context>\n源视频总时长：{dur:.1f}s\n原片标题：{_escape_boundary(raw_title[:300])}\n\n"
                + _escape_boundary("\n".join(seg_lines))
                + f"\n</media_context>{extra}\n\n请直接返回 JSON："
            )
            try:
                raw_txt, _ = await _invoke_director_llm(
                    route,
                    system_prompt=sys_prompt,
                    user_prompt=usr_prompt,
                    temperature=0.4,
                )
                parsed = _extract_json_dict(raw_txt)
                out_clips: list[dict[str, Any]] = []
                for idx_c, raw_c in enumerate((parsed.get("clips") or [])[:cap], 1):
                    if not isinstance(raw_c, dict):
                        continue
                    st = max(0.0, min(dur - 2.0, float(raw_c.get("start_sec") or 0.0)))
                    ed = max(st + 3.0, min(dur, float(raw_c.get("end_sec") or (st + 25.0))))
                    score = max(50, min(99, int(raw_c.get("score") or 85)))
                    out_clips.append({
                        "id": f"hl_{idx_c:02d}",
                        "start_sec": round(st, 2),
                        "end_sec": round(ed, 2),
                        "title": str(raw_c.get("title") or f"高光切片 {idx_c:02d}").strip()[:40],
                        "hook_line": str(raw_c.get("hook_line") or "").strip()[:120],
                        "summary": str(raw_c.get("hook_line") or "").strip()[:140],
                        "score": score,
                        "reason": str(raw_c.get("reason") or "高信息密度独立传播段落").strip()[:100],
                    })
                if out_clips:
                    return {"mode": "llm_scored", "clips": out_clips}
            except Exception:
                pass

    local_clips = _propose_highlights_locally(
        segments=segments,
        total_duration=dur,
        max_clips=cap,
        min_clip_sec=min_s,
        max_clip_sec=max_s,
        raw_title=raw_title,
    )
    return {"mode": "local_heuristic", "clips": local_clips}


async def build_spec_for_highlight_clip(
    *,
    parent_spec: RemixSpec,
    clip: dict[str, Any],
    segments: list[dict[str, Any]],
    smart_center_crop: bool = True,
    cfg: RemixSettings | None = None,
) -> RemixSpec:
    """将单条高光章节区间切分为独立完整的短视频二创工程 RemixSpec，支持自动计算人物横向居中偏移。"""
    cfg = cfg or get_remix_settings()
    st_bound = max(0.0, float(clip.get("start_sec") or 0.0))
    ed_bound = max(st_bound + 2.0, float(clip.get("end_sec") or (st_bound + 20.0)))
    clip_title = str(clip.get("title") or "高光切片").strip()[:48]
    hook_line = str(clip.get("hook_line") or "").strip()[:80]

    existing_scenes = parent_spec.scenes or []
    primary_source = next(
        ((s.visual.source_path or s.audio_source_path) for s in existing_scenes if (s.visual.source_path or s.audio_source_path)),
        "",
    )
    if not primary_source:
        raise ValueError("父工程缺少有效的本地源视频文件")

    crop_bias = 0.0
    if smart_center_crop and Path(primary_source).suffix.lower() in VIDEO_EXTS:
        try:
            cache_root = Path(cfg.cache_dir).expanduser().resolve()
            mid_sec = round((st_bound + ed_bound) * 0.5, 2)
            fp = await run_in_media_pool(
                extract_video_frame_jpg,
                Path(primary_source),
                sec=mid_sec,
                max_side=480,
                cache_dir=cache_root,
            )
            sal = await run_in_media_pool(_analyze_frames_locally_pillow, [(mid_sec, fp)], "smart_reframe")
            crop_bias = float(sal.get("crop_x_bias") or 0.0)
        except Exception:
            crop_bias = 0.0

    in_range = [
        s for s in (segments or [])
        if isinstance(s, dict)
        and str(s.get("text") or "").strip()
        and float(s.get("end") or 0.0) > st_bound + 0.3
        and float(s.get("start") or 0.0) < ed_bound - 0.3
    ]

    sub_scenes: list[RemixScene] = []
    if in_range:
        cur_s = max(st_bound, float(in_range[0].get("start") or st_bound))
        cur_e = min(ed_bound, max(cur_s + 0.8, float(in_range[0].get("end") or (cur_s + 3.0))))
        cur_t = [str(in_range[0].get("text") or "").strip()]
        buckets: list[tuple[float, float, str]] = []
        for seg in in_range[1:]:
            s0 = max(st_bound, float(seg.get("start") or cur_e))
            e0 = min(ed_bound, max(s0 + 0.6, float(seg.get("end") or (s0 + 2.5))))
            tx = str(seg.get("text") or "").strip()
            if (e0 - cur_s) >= 7.2 or sum(len(x) for x in cur_t) >= 42:
                buckets.append((round(cur_s, 2), round(cur_e, 2), "，".join(cur_t)))
                cur_s, cur_e, cur_t = s0, e0, [tx]
            else:
                cur_e = max(cur_e, e0)
                cur_t.append(tx)
        buckets.append((round(cur_s, 2), round(max(cur_s + 1.0, cur_e), 2), "，".join(cur_t)))

        for idx_b, (bs, be, btxt) in enumerate(buckets[:18], 1):
            sub_scenes.append(
                RemixScene(
                    id=f"sc_{idx_b:02d}",
                    label="开篇高光钩子" if idx_b == 1 else f"分镜 {idx_b:02d}",
                    enabled=True,
                    visual=SceneVisualSpec(
                        kind="video_clip",
                        source_path=primary_source,
                        start_sec=bs,
                        end_sec=be,
                        speed=1.0,
                        zoom_ratio=1.12 if (idx_b % 2 == 0) else 1.0,
                        crop_x_bias=crop_bias,
                        color_preset=existing_scenes[0].visual.color_preset if existing_scenes else "clean_vivid",
                    ),
                    audio_mode="original_keep",
                    original_volume=1.0,
                    narration=SceneNarrationSpec(
                        text=btxt[:800],
                        language="zh",
                        speed=1.0,
                    ),
                    callout=SceneCalloutSpec(
                        enabled=(idx_b == 1),
                        text="高光看点" if idx_b == 1 else "",
                        position="top_left",
                    ),
                )
            )
    else:
        span_total = ed_bound - st_bound
        step = max(4.0, min(8.0, span_total / 3.0))
        cur = st_bound
        idx_b = 1
        while cur < ed_bound - 0.8 and idx_b <= 12:
            nxt = min(ed_bound, cur + step)
            sub_scenes.append(
                RemixScene(
                    id=f"sc_{idx_b:02d}",
                    label="开篇高光钩子" if idx_b == 1 else f"分镜 {idx_b:02d}",
                    enabled=True,
                    visual=SceneVisualSpec(
                        kind="video_clip",
                        source_path=primary_source,
                        start_sec=round(cur, 2),
                        end_sec=round(nxt, 2),
                        speed=1.0,
                        zoom_ratio=1.12 if (idx_b % 2 == 0) else 1.0,
                        crop_x_bias=crop_bias,
                        color_preset="clean_vivid",
                    ),
                    audio_mode="original_keep",
                    original_volume=1.0,
                    narration=SceneNarrationSpec(text=hook_line if idx_b == 1 else "", language="zh", speed=1.0),
                    callout=SceneCalloutSpec(enabled=(idx_b == 1), text="核心片段" if idx_b == 1 else ""),
                )
            )
            cur = nxt
            idx_b += 1

    child_spec = parent_spec.model_copy(deep=True)
    child_spec.project_title = clip_title
    child_spec.header_bar.title = clip_title[:24]
    child_spec.header_bar.subtitle = hook_line[:32] if hook_line and hook_line != clip_title else child_spec.header_bar.subtitle
    child_spec.header_bar.enabled = True
    child_spec.cover.headline = clip_title[:24]
    child_spec.cover.frame_sec = round(st_bound + min(1.5, (ed_bound - st_bound) * 0.2), 2)
    child_spec.timing_strategy = "original_keep"
    child_spec.scenes = sub_scenes
    return RemixSpec.model_validate(child_spec.model_dump(mode="json"))


# ─────────────────── 2. 视觉关键帧拼图识片写解说（Visual Contact-Sheet Narration） ───────────────────

def _compose_contact_sheet_data_uri(frames: list[tuple[float, Path]], *, cols: int = 3, tile_w: int = 320) -> str:
    """将多张时间点抽帧合成为带时间码角标的单张高清网格拼图 Data URI，兼顾时序全局视野与低 Token 消耗。"""
    if not frames:
        raise ValueError("无可用关键帧")
    rows = (len(frames) + cols - 1) // cols
    tile_h = int(round(tile_w * 0.62))
    sheet = Image.new("RGB", (cols * tile_w, rows * tile_h), (15, 23, 42))
    draw = ImageDraw.Draw(sheet)

    reg_font_path, bold_font_path = resolve_font_paths("Microsoft YaHei")
    try:
        badge_font = ImageFont.truetype(bold_font_path or reg_font_path, 16) if (bold_font_path or reg_font_path) else ImageFont.load_default()
    except Exception:
        badge_font = ImageFont.load_default()

    for idx, (sec, fp) in enumerate(frames):
        r, c = divmod(idx, cols)
        x0, y0 = c * tile_w, r * tile_h
        try:
            with Image.open(fp) as im:
                rgb = ImageOps.exif_transpose(im).convert("RGB")
                fitted = ImageOps.fit(rgb, (tile_w - 4, tile_h - 4), method=Image.Resampling.LANCZOS)
                sheet.paste(fitted, (x0 + 2, y0 + 2))
        except Exception:
            pass
        label = f"#{idx + 1:02d}  {_fmt_mmss(sec)} ({sec:.1f}s)"
        draw.rounded_rectangle((x0 + 8, y0 + 8, x0 + 168, y0 + 34), radius=6, fill=(9, 13, 22))
        draw.text((x0 + 15, y0 + 12), label, fill=(250, 204, 21), font=badge_font)

    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=82)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


async def generate_visual_storyboard_narration(
    *,
    base_spec: RemixSpec,
    style_tone: str = "story_commentary",
    target_language: str = "zh",
    custom_instruction: str = "",
    frame_count: int = 9,
    cfg: RemixSettings | None = None,
) -> tuple[RemixSpec, dict[str, Any]]:
    """对无台词或实拍原片抽帧生成时间码网格拼图，基于画面内容自动创作分镜与同步解说词。"""
    cfg = cfg or get_remix_settings()
    scenes = base_spec.scenes or []
    media_sources = [
        (s.visual.source_path or s.audio_source_path)
        for s in scenes
        if (s.visual.source_path or s.audio_source_path) and "replicated_seeds" not in str(s.visual.source_path)
    ]
    if not media_sources:
        raise RemixDirectorError("当前工程尚未放入实拍视频或图片素材，请先选入素材后再执行看片写解说")

    primary_path = validate_local_media_path(media_sources[0], cfg=cfg)
    cache_root = Path(cfg.cache_dir).expanduser().resolve()
    n_frames = max(4, min(9, int(frame_count or 9)))

    sampled: list[tuple[float, Path]] = []
    total_dur = 15.0
    if primary_path.suffix.lower() in VIDEO_EXTS:
        info = await run_in_media_pool(probe_video_info, primary_path)
        total_dur = max(3.0, float(info.get("duration") or 15.0))
        step = total_dur / float(n_frames)
        for i in range(n_frames):
            sec = round(min(total_dur - 0.15, max(0.1, (i + 0.45) * step)), 2)
            try:
                fp = await run_in_media_pool(
                    extract_video_frame_jpg,
                    primary_path,
                    sec=sec,
                    max_side=540,
                    cache_dir=cache_root,
                )
                sampled.append((sec, fp))
            except Exception:
                continue
    elif primary_path.suffix.lower() in IMAGE_EXTS:
        for idx_img, raw_p in enumerate(media_sources[:n_frames]):
            try:
                vp = validate_local_media_path(raw_p, cfg=cfg)
                sampled.append((round(idx_img * 4.0, 2), vp))
            except Exception:
                continue
        total_dur = max(8.0, len(sampled) * 4.0)

    if not sampled:
        raise RemixDirectorError("无法从源素材抽取关键画面帧")

    vlm_route = resolve_runtime_vlm(cfg=cfg)
    if vlm_route is None:
        raise RemixDirectorError("尚未配置可用的 AI 模型渠道，请先在【设置 → 视频二创】中选择共享模型渠道")

    sheet_uri = await run_in_media_pool(_compose_contact_sheet_data_uri, sampled, cols=3)
    tone_guides = {
        "story_commentary": "沉浸式叙事解说：开头制造画面悬念，中段紧扣画面动作与细节递进，结尾升华点题",
        "product_review": "真实种草测评：突出画面展示的质感、核心细节卖点与实际使用场景，真诚口语化",
        "knowledge_explain": "硬核干货拆解：根据画面演示过程分步骤清晰讲解关键要点，逻辑利落无废话",
        "cinematic_vlog": "电影感第一人称独白：克制有温度的旁白，贴合画面情绪氛围与节奏留白",
    }
    tone_desc = tone_guides.get(style_tone, tone_guides["story_commentary"])
    frame_timeline_desc = ", ".join(f"#{i + 1}={sec:.1f}s" for i, (sec, _) in enumerate(sampled))
    lang_hint = "简体中文口语" if target_language in {"", "zh", "zh-cn"} else f"{target_language} 地道短视频口语（并在 bilingual_text 附中文对照）"

    sys_prompt = (
        "你是专业的视频视觉分镜编导与解说撰稿人。你将收到一张按时间顺序排列的视频关键帧九宫格拼图（每格左上角标有帧序号与精确秒数）。\n"
        f"创作风格：{tone_desc}\n"
        f"配音语种：{lang_hint}\n"
        "请仔细观察每格画面的场景、人物动作、物品细节与镜头变化，编写与画面严丝合缝的分镜剪辑时间码及口播解说词（每段朗读字数须与镜头时长自然匹配，约每秒 4~4.5 个中文字或 2.4 个英文词）。\n"
        "严格输出 JSON：\n"
        "{\n"
        '  "header_title": "16字内吸睛主标题",\n'
        '  "header_subtitle": "22字内副标题",\n'
        '  "highlight_keywords": ["重点词1", "重点词2", "重点词3"],\n'
        '  "scenes": [\n'
        "    {\n"
        '      "label": "镜头小标题",\n'
        '      "start_sec": 0.0,\n'
        '      "end_sec": 4.2,\n'
        '      "callout_text": "左上角标（可选）",\n'
        '      "narration_text": "贴合该时间段画面内容的口播解说词",\n'
        '      "bilingual_text": ""\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    extra_usr = f"\n补充背景或创作要求：{custom_instruction.strip()[:600]}" if custom_instruction.strip() else ""
    usr_prompt = (
        f"源视频总时长：{total_dur:.1f}s，拼图各格对应时间点：{frame_timeline_desc}。"
        f"{extra_usr}\n请看图输出完整 JSON 分镜解说蓝图："
    )

    used_vision = True
    try:
        raw_resp, usage = await _invoke_director_llm(
            vlm_route,
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            data_uris=[sheet_uri],
            temperature=0.5,
        )
        parsed = _extract_json_dict(raw_resp)
    except Exception as exc:
        # 若当前渠道模型不支持图像输入，自动回退纯文本节奏编排并告知前端
        used_vision = False
        try:
            fallback_usr = (
                f"源视频标题：{_escape_boundary(base_spec.project_title)}，总时长：{total_dur:.1f}s。"
                f"{extra_usr}\n当前模型不支持图像输入，请按时长节奏编排通用解说分镜 JSON："
            )
            raw_resp, usage = await _invoke_director_llm(
                vlm_route,
                system_prompt=sys_prompt,
                user_prompt=fallback_usr,
                temperature=0.5,
            )
            parsed = _extract_json_dict(raw_resp)
        except Exception as inner_exc:
            raise RemixDirectorError(f"生成看片解说失败：{redact(str(exc or inner_exc))[:180]}") from inner_exc

    tts_ready = is_tts_ready(cfg)
    audio_mode = "tts_replace" if tts_ready else "original_keep"
    is_img = primary_path.suffix.lower() in IMAGE_EXTS

    rebuilt: list[RemixScene] = []
    for idx, item in enumerate((parsed.get("scenes") or [])[:24], 1):
        if not isinstance(item, dict):
            continue
        st = max(0.0, min(total_dur - 1.0, float(item.get("start_sec") or 0.0)))
        ed = max(st + 1.8, min(total_dur, float(item.get("end_sec") or (st + 4.0))))
        src_p = media_sources[(idx - 1) % len(media_sources)]
        co = str(item.get("callout_text") or "").strip()[:32]
        rebuilt.append(
            RemixScene(
                id=f"sc_vis_{idx:02d}",
                label=str(item.get("label") or f"解说分镜 {idx:02d}").strip()[:50],
                enabled=True,
                visual=SceneVisualSpec(
                    kind="image_slide" if is_img else "video_clip",
                    source_path=src_p,
                    start_sec=0.0 if is_img else round(st, 2),
                    end_sec=round(ed - st, 2) if is_img else round(ed, 2),
                    speed=1.0,
                    zoom_ratio=1.12 if (not is_img and idx % 2 == 0) else 1.0,
                    ken_burns="zoom_in" if is_img else "none",
                    color_preset="clean_vivid",
                ),
                audio_mode=audio_mode,  # type: ignore[arg-type]
                original_volume=0.0 if audio_mode == "tts_replace" else 0.25,
                narration=SceneNarrationSpec(
                    text=str(item.get("narration_text") or "").strip()[:800],
                    bilingual_text=str(item.get("bilingual_text") or "").strip()[:800],
                    language=target_language or "zh",
                    voice=cfg.tts_default_voice if cfg.tts_enabled else "",
                    speed=cfg.tts_speed,
                ),
                callout=SceneCalloutSpec(enabled=bool(co), text=co, position="top_left"),
                transition_out=SceneTransitionSpec(type="fade" if idx < 8 else "none", duration_sec=0.2),
            )
        )

    if not rebuilt:
        raise RemixDirectorError("模型未返回有效解说分镜，请重试或补充一句画面主题说明")

    next_spec = base_spec.model_copy(deep=True)
    if parsed.get("header_title"):
        next_spec.header_bar.title = str(parsed["header_title"]).strip()[:48]
        next_spec.header_bar.enabled = True
    if parsed.get("header_subtitle"):
        next_spec.header_bar.subtitle = str(parsed["header_subtitle"]).strip()[:64]
    if isinstance(parsed.get("highlight_keywords"), list) and parsed["highlight_keywords"]:
        next_spec.subtitles.highlight_keywords = [str(x).strip() for x in parsed["highlight_keywords"] if str(x).strip()][:10]
    next_spec.subtitles.enabled = True
    if target_language not in {"", "zh", "zh-cn"}:
        next_spec.subtitles.bilingual = True
    next_spec.timing_strategy = "match_narration" if tts_ready else "original_keep"
    next_spec.scenes = rebuilt

    validated = RemixSpec.model_validate(next_spec.model_dump(mode="json"))
    meta = {
        "used_vision": used_vision,
        "sampled_frames": len(sampled),
        "tts_ready": tts_ready,
        "usage": usage,
    }
    return validated, meta


# ─────────────────── 3. 本地素材库与文件夹语义配画引擎（Semantic B-Roll Matcher） ───────────────────

def _scan_local_broll_candidates(cfg: RemixSettings, *, exclude_paths: set[str]) -> list[dict[str, Any]]:
    """收集本地 MediaHub 已下载媒体与用户配置的 B-Roll 素材目录候选池。"""
    candidates: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    def _add_candidate(raw_path: str, text_meta: str, source_kind: str = "local", source_id: int | None = None, dur_hint: float = 0.0):
        if not raw_path:
            return
        try:
            p = Path(raw_path).expanduser().resolve()
        except OSError:
            return
        p_str = str(p)
        if p_str in seen_paths or p_str in exclude_paths or "replicated_seeds" in p_str:
            return
        if not p.is_file():
            return
        ext = p.suffix.lower()
        if ext not in VIDEO_EXTS and ext not in IMAGE_EXTS:
            return
        seen_paths.add(p_str)
        candidates.append({
            "path": p_str,
            "kind": "video_clip" if ext in VIDEO_EXTS else "image_slide",
            "source_kind": source_kind,
            "source_id": source_id,
            "duration": float(dur_hint or 0.0),
            "title": (text_meta or p.stem)[:200],
            "tokens": _extract_semantic_tokens(f"{text_meta} {p.stem}"),
        })

    try:
        with get_session() as session:
            c_rows = session.exec(
                select(ContentRecord).where(ContentRecord.local_path != "").order_by(ContentRecord.id.desc()).limit(240)
            ).all()
            for r in c_rows:
                lp = Path(r.local_path)
                if lp.is_dir():
                    for sub in sorted(lp.iterdir())[:6]:
                        _add_candidate(str(sub), f"{r.title or ''} {r.author_name or ''}", "monitor", r.id)
                else:
                    _add_candidate(r.local_path, f"{r.title or ''} {r.author_name or ''}", "monitor", r.id)

            k_rows = session.exec(
                select(KeywordCollectionContent).where(KeywordCollectionContent.local_path != "").order_by(KeywordCollectionContent.id.desc()).limit(180)
            ).all()
            for r in k_rows:
                lp = Path(r.local_path)
                if lp.is_dir():
                    for sub in sorted(lp.iterdir())[:4]:
                        _add_candidate(str(sub), f"{r.title or ''} {r.matched_keyword or ''}", "collection", r.id)
                else:
                    _add_candidate(r.local_path, f"{r.title or ''} {r.matched_keyword or ''}", "collection", r.id)

            s_rows = session.exec(
                select(ShareDownloadRecord).where(ShareDownloadRecord.status == "done").order_by(ShareDownloadRecord.id.desc()).limit(120)
            ).all()
            for r in s_rows:
                try:
                    files = json.loads(r.files_json or "[]")
                    if isinstance(files, list):
                        for fp in files[:4]:
                            _add_candidate(str(fp), f"{r.title or ''} {r.author or ''}", "share", r.id, float(r.duration_seconds or 0.0))
                except Exception:
                    continue
    except Exception:
        pass

    for raw_dir in cfg.broll_dirs:
        if not raw_dir:
            continue
        try:
            d_path = Path(raw_dir).expanduser().resolve()
            if d_path.is_dir():
                for child in sorted(d_path.rglob("*"))[:200]:
                    if child.is_file():
                        _add_candidate(str(child), f"{child.parent.name} {child.stem}", "broll_dir", None)
        except OSError:
            continue

    return candidates


async def auto_match_local_broll(
    *,
    spec: RemixSpec,
    only_empty: bool = False,
    prefer_video: bool = True,
    cfg: RemixSettings | None = None,
) -> tuple[RemixSpec, dict[str, Any]]:
    """根据每段分镜的口播台词、小标题与跟拍提示，从本地素材中心智能检索并匹配最契合的画面素材。"""
    cfg = cfg or get_remix_settings()
    candidates = await run_in_io_pool(_scan_local_broll_candidates, cfg, exclude_paths=set())
    if not candidates:
        raise ValueError("本地素材中心暂无已下载的视频或图片素材，请先通过链接下载/监控入库或直接拖入本地文件")

    next_spec = spec.model_copy(deep=True)
    used_counts: dict[str, int] = {}
    matched_count = 0
    dur_cache: dict[str, float] = {}

    for idx, sc in enumerate(next_spec.scenes):
        cur_src = str(sc.visual.source_path or "")
        is_placeholder = (
            sc.visual.kind == "title_card"
            or not cur_src
            or "replicated_seeds" in cur_src
        )
        if only_empty and not is_placeholder:
            continue
        # 若保留全片中特意插入的简短观点卡（无口播台词且非待拍槽位），不强行覆盖
        if sc.visual.kind == "title_card" and not (sc.narration.text or "").strip() and not (sc.visual.shot_guide or "").strip():
            continue

        query_text = " ".join(
            filter(None, [sc.narration.text, sc.label, sc.visual.shot_guide, sc.callout.text, next_spec.project_title])
        )
        q_tokens = _extract_semantic_tokens(query_text)

        best_cand: dict[str, Any] | None = None
        best_score = -1e9
        for cand in candidates:
            overlap = len(q_tokens & cand["tokens"])
            type_bonus = 2.5 if (prefer_video and cand["kind"] == "video_clip") else 0.0
            reuse_penalty = used_counts.get(cand["path"], 0) * 4.2
            same_as_cur_penalty = 2.0 if (not is_placeholder and cand["path"] == cur_src and len(candidates) > 1) else 0.0
            # 相邻微调打散，确保在无命中词时也能顺序轮换不同素材而非重复同一条
            tie_breaker = ((idx * 7 + hash(cand["path"]) % 13) % 13) * 0.04
            score = overlap * 3.2 + type_bonus - reuse_penalty - same_as_cur_penalty + tie_breaker
            if score > best_score:
                best_score = score
                best_cand = cand

        if best_cand is None:
            continue

        c_path = best_cand["path"]
        used_counts[c_path] = used_counts.get(c_path, 0) + 1
        target_span = max(2.5, min(10.0, float(sc.visual.end_sec - sc.visual.start_sec or 4.5)))

        if best_cand["kind"] == "video_clip":
            if c_path not in dur_cache:
                if best_cand["duration"] > 1.0:
                    dur_cache[c_path] = best_cand["duration"]
                else:
                    info = await run_in_media_pool(probe_video_info, Path(c_path))
                    dur_cache[c_path] = max(2.0, float(info.get("duration") or 6.0))
            v_dur = dur_cache[c_path]
            # 若同一条长视频被多次复用，自动错开截取起点避免画面雷同
            occurrence = used_counts[c_path] - 1
            offset = (occurrence * target_span) % max(1.0, max(1.0, v_dur - target_span)) if v_dur > target_span + 1.5 else 0.0
            st = round(max(0.0, min(v_dur - 1.0, offset)), 2)
            ed = round(min(v_dur, max(st + 1.5, st + target_span)), 2)
            sc.visual.kind = "video_clip"
            sc.visual.source_path = c_path
            sc.visual.source_kind = best_cand["source_kind"]
            sc.visual.source_id = best_cand["source_id"]
            sc.visual.start_sec = st
            sc.visual.end_sec = ed
            sc.visual.ken_burns = "none"
        else:
            sc.visual.kind = "image_slide"
            sc.visual.source_path = c_path
            sc.visual.source_kind = best_cand["source_kind"]
            sc.visual.source_id = best_cand["source_id"]
            sc.visual.start_sec = 0.0
            sc.visual.end_sec = round(target_span, 2)
            sc.visual.ken_burns = "zoom_in" if idx % 2 == 0 else "pan_lr"

        if sc.audio_mode == "mute" and (sc.narration.text or "").strip() and is_tts_ready(cfg):
            sc.audio_mode = "tts_replace"
            sc.original_volume = 0.0
        matched_count += 1

    validated = RemixSpec.model_validate(next_spec.model_dump(mode="json"))
    return validated, {
        "matched_scenes": matched_count,
        "candidate_pool_size": len(candidates),
        "unique_assets_used": len(used_counts),
    }


# ─────────────────── 4. 黄金前 3 秒多钩子批量裂变引擎（Multi-Hook Variant Fission） ───────────────────

async def generate_multi_hook_variants(
    *,
    base_spec: RemixSpec,
    variant_count: int = 3,
    angle_hint: str = "",
    cfg: RemixSettings | None = None,
) -> list[dict[str, Any]]:
    """固定核心主体分镜不变，裂变多组不同切入角度的黄金前 3 秒钩子台词、顶部标题框与角标方案。"""
    cfg = cfg or get_remix_settings()
    count = max(2, min(5, int(variant_count or 3)))
    scenes = base_spec.scenes or []
    if not scenes:
        raise ValueError("当前工程没有可用分镜")

    first_sc = scenes[0]
    body_preview = "；".join(
        (s.narration.text or s.label) for s in scenes[:5] if (s.narration.text or s.label)
    )[:500]
    cur_title = base_spec.header_bar.title or base_spec.project_title

    hook_archetypes = [
        ("反常识悬念钩", "颠覆常规认知，用强烈反差抛出疑问"),
        ("痛点直击钩", "一句话戳中目标受众最头疼的高频踩坑场景"),
        ("结论数字钩", "直接亮出量化结果或核心干货结论，零铺垫进正题"),
        ("对比冲突钩", "对比错误做法与高手做法的巨大差距"),
        ("场景代入钩", "用极具画面感的具体情境瞬间留住划屏观众"),
    ]

    variants_raw: list[dict[str, str]] = []
    route = resolve_runtime_director(cfg=cfg)
    if route is not None:
        sys_p = (
            "你是短视频赛马裂变增长专家。请针对同一条视频主体内容，设计多组截然不同的「黄金前 3 秒开头钩子 + 顶部吸睛主副标题」。\n"
            f"请输出 {count} 个差异显著的裂变版本（如：反常识提问、痛点共鸣、直接亮结果、数字反差等），"
            "开篇第一镜口播句控制在 14~32 字以内，确保能无缝衔接后续正文。\n"
            "严格输出 JSON：\n"
            "{\n"
            '  "variants": [\n'
            "    {\n"
            '      "style_tag": "反常识悬念版",\n'
            '      "header_title": "16字内顶部主标题",\n'
            '      "header_subtitle": "20字内副标题",\n'
            '      "callout_text": "6字内左上角标",\n'
            '      "opening_narration": "第一镜全新黄金3秒钩子台词",\n'
            '      "theme": "crimson_pop"\n'
            "    }\n"
            "  ]\n"
            "}"
        )
        extra = f"\n受众或方向提示：{angle_hint.strip()[:300]}" if angle_hint.strip() else ""
        usr_p = (
            f"<media_context>\n原工程标题：{_escape_boundary(cur_title)}\n"
            f"原第一镜台词：{_escape_boundary(first_sc.narration.text or first_sc.label)}\n"
            f"全片核心内容摘要：{_escape_boundary(body_preview)}\n</media_context>{extra}\n\n请直接输出 JSON："
        )
        try:
            raw_txt, _ = await _invoke_director_llm(
                route,
                system_prompt=sys_p,
                user_prompt=usr_p,
                temperature=0.72,
            )
            parsed = _extract_json_dict(raw_txt)
            for item in (parsed.get("variants") or [])[:count]:
                if isinstance(item, dict) and (item.get("header_title") or item.get("opening_narration")):
                    variants_raw.append({
                        "style_tag": str(item.get("style_tag") or "裂变钩子").strip()[:24],
                        "header_title": str(item.get("header_title") or cur_title).strip()[:40],
                        "header_subtitle": str(item.get("header_subtitle") or "").strip()[:56],
                        "callout_text": str(item.get("callout_text") or "核心看点").strip()[:24],
                        "opening_narration": str(item.get("opening_narration") or first_sc.narration.text).strip()[:400],
                        "theme": str(item.get("theme") or "").strip(),
                    })
        except Exception:
            pass

    themes_cycle = ("clean_editorial", "crimson_pop", "gold_dark", "cyber_cyan", "xhs_cream", "minimal_glass")
    if not variants_raw:
        core_topic = (cur_title or "这件事").strip()[:14]
        orig_line = (first_sc.narration.text or first_sc.label or core_topic).strip()
        fallback_templates = [
            ("反问悬念版", f"为什么90%的人做{core_topic}都踩坑？", "先看懂底层逻辑再动手", "避坑必看", f"同样是{core_topic}，为什么别人事半功倍？关键就在第一步。"),
            ("结论前置版", f"{core_topic}最稳的一套实操解法", "省时省力 · 建议先收藏", "核心干货", f"不绕弯子直接说结论：{orig_line}"),
            ("痛点共鸣版", f"别再盲目折腾{core_topic}了！", "换个顺序效率直接翻倍", "痛点拆解", f"你是不是也在{core_topic}上花了大把时间却没效果？看清这几点。"),
            ("对比拆解版", f"{core_topic}：普通做法 vs 高手思路", "30秒讲透关键分水岭", "关键差异", f"做{core_topic}最怕用力过猛，真正有效的方法其实很简单。"),
            ("重点提炼版", f"花1分钟看懂{core_topic}核心关键", "干货浓缩版", "重点关注", orig_line),
        ]
        for idx_f in range(count):
            tag, h_t, h_s, co, op_txt = fallback_templates[idx_f % len(fallback_templates)]
            variants_raw.append({
                "style_tag": tag,
                "header_title": h_t[:40],
                "header_subtitle": h_s[:56],
                "callout_text": co,
                "opening_narration": op_txt[:400],
                "theme": themes_cycle[idx_f % len(themes_cycle)],
            })

    valid_themes = {"clean_editorial", "gold_dark", "crimson_pop", "xhs_cream", "cyber_cyan", "minimal_glass"}
    results: list[dict[str, Any]] = []
    for idx_v, v in enumerate(variants_raw[:count], 1):
        v_spec = base_spec.model_copy(deep=True)
        tag = v["style_tag"]
        v_spec.project_title = f"{base_spec.project_title[:36]} · {tag}"
        v_spec.header_bar.enabled = True
        v_spec.header_bar.title = v["header_title"]
        if v["header_subtitle"]:
            v_spec.header_bar.subtitle = v["header_subtitle"]
        t_cand = v.get("theme") or ""
        v_spec.header_bar.theme = t_cand if t_cand in valid_themes else themes_cycle[(idx_v - 1) % len(themes_cycle)]  # type: ignore[assignment]
        v_spec.cover.headline = v["header_title"]
        v_spec.cover.theme = v_spec.header_bar.theme

        if v_spec.scenes:
            sc0 = v_spec.scenes[0]
            if v["opening_narration"]:
                sc0.narration.text = v["opening_narration"]
            sc0.label = f"黄金钩子（{tag}）"[:48]
            if v["callout_text"]:
                sc0.callout.enabled = True
                sc0.callout.text = v["callout_text"]
            # 微调开篇景别形成视觉差异化防重
            if sc0.visual.kind == "video_clip" and idx_v % 2 == 0 and sc0.visual.zoom_ratio <= 1.02:
                sc0.visual.zoom_ratio = 1.12

        validated = RemixSpec.model_validate(v_spec.model_dump(mode="json"))
        results.append({
            "index": idx_v,
            "style_tag": tag,
            "title": validated.project_title,
            "header_title": validated.header_bar.title,
            "opening_narration": validated.scenes[0].narration.text if validated.scenes else "",
            "spec": validated,
        })

    return results
