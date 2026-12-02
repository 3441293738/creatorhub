"""ASS 动态字幕生成器（支持平台安全区自动避让、语义智能断行、关键词高亮/卡拉OK与中英双语字幕）。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from .schema import (
    PLATFORM_SAFE_ZONES,
    RemixScene,
    RemixSpec,
    SceneCalloutSpec,
    SceneNarrationSpec,
    SceneTransitionSpec,
    SceneVisualSpec,
    SubtitlesSpec,
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;，,、：:\n])|(?<=[A-Za-z0-9'\"”’]\.)\s+")


@dataclass
class TimedSubtitleInput:
    """对齐真实渲染时间轴后的单段分镜字幕输入。"""
    scene_id: str
    start_sec: float
    end_sec: float
    text: str
    bilingual_text: str = ""


def rgb_hex_to_ass_color(hex_rgb: str, *, opacity: float = 1.0) -> str:
    """将 #RRGGBB 与不透明度 (0.0~1.0) 转换为 ASS 样式颜色 &HAABBGGRR（注意 ASS 中 00=完全不透明，FF=全透明）。"""
    h = (hex_rgb or "#FFFFFF").strip().lstrip("#")
    if len(h) < 6:
        h = "FFFFFF"
    r, g, b = h[0:2].upper(), h[2:4].upper(), h[4:6].upper()
    clamped_op = max(0.0, min(1.0, float(opacity)))
    ass_alpha = int(round((1.0 - clamped_op) * 255))
    return f"&H{ass_alpha:02X}{b}{g}{r}"


def rgb_hex_to_ass_inline_bgr(hex_rgb: str) -> str:
    """转换为 ASS 行内覆盖标签使用的 &HBBGGRR& 格式。"""
    h = (hex_rgb or "#FACC15").strip().lstrip("#")
    if len(h) < 6:
        h = "FACC15"
    r, g, b = h[0:2].upper(), h[2:4].upper(), h[4:6].upper()
    return f"&H{b}{g}{r}&"


def _fmt_ass_ts(sec: float) -> str:
    s = max(0.0, float(sec))
    total_cs = int(round(s * 100))
    hours, rem = divmod(total_cs, 360000)
    mins, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{mins:02d}:{secs:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    cleaned = (text or "").replace("\\", "＼").replace("{", "（").replace("}", "）")
    return re.sub(r"\s+", " ", cleaned).strip()


def _visual_units(text: str) -> float:
    cjk = len(_CJK_RE.findall(text))
    other = len(text) - cjk
    return cjk + other * 0.62


def _speech_weight(text: str) -> float:
    cjk = len(_CJK_RE.findall(text))
    words = len(_ASCII_WORD_RE.findall(text))
    return max(1.2, cjk * 1.0 + words * 1.3)


def _strip_trailing_punct(line: str) -> str:
    # 短视频居中单行字幕按行业惯例去除句尾逗号/句号，保留问号/感叹号增强情绪
    return re.sub(r"[，,、。；;：:]+$", "", line.strip())


def _wrap_clause_to_lines(clause: str, max_u: float) -> list[str]:
    tail = clause.strip()
    if not tail:
        return []
    out: list[str] = []
    while _visual_units(tail) > max_u * 1.15:
        if not _CJK_RE.search(tail) and " " in tail:
            words = tail.split(" ")
            acc_words: list[str] = []
            for wd in words:
                cand_w = " ".join([*acc_words, wd]) if acc_words else wd
                if acc_words and _visual_units(cand_w) > max_u:
                    break
                acc_words.append(wd)
            chunk_raw = " ".join(acc_words)
            chunk = _strip_trailing_punct(chunk_raw)
            if chunk:
                out.append(chunk)
            tail = tail[len(chunk_raw) :].strip()
            if not tail:
                break
        else:
            cut = max(6, int(max_u))
            chunk = _strip_trailing_punct(tail[:cut])
            if chunk:
                out.append(chunk)
            tail = tail[cut:].strip()
    last = _strip_trailing_punct(tail)
    if last:
        if out and _visual_units(last) < 3.2 and _visual_units(f"{out[-1]} {last}") <= max_u * 1.18:
            out[-1] = f"{out[-1]} {last}" if out[-1][-1].isascii() else f"{out[-1]}{last}"
        else:
            out.append(last)
    return out


def split_text_for_subtitle_lines(text: str, max_chars: int = 14) -> list[str]:
    """将单段分镜台词切分为不超过 max_chars 视觉字宽的短字幕句。"""
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return []
    max_u = max(6.0, float(max_chars))
    if _visual_units(raw) <= max_u * 1.15:
        cleaned = _strip_trailing_punct(raw)
        return [cleaned] if cleaned else []

    parts = [p.strip() for p in _CLAUSE_SPLIT_RE.split(raw) if p.strip()]
    lines: list[str] = []
    buf = ""
    for part in parts:
        sep = " " if (buf and buf[-1].isascii() and part[0].isascii()) else ""
        cand = f"{buf}{sep}{part}" if buf else part
        if buf and _visual_units(cand) > max_u and _visual_units(buf) >= 4.0:
            lines.extend(_wrap_clause_to_lines(buf, max_u))
            buf = part
        else:
            buf = cand

    if buf.strip():
        lines.extend(_wrap_clause_to_lines(buf, max_u))

    return [ln for ln in lines if ln]


def _apply_keyword_highlights(
    escaped_text: str,
    *,
    keywords: list[str],
    primary_hex: str,
    highlight_hex: str,
) -> str:
    if not keywords or not escaped_text:
        return escaped_text
    hi_bgr = rgb_hex_to_ass_inline_bgr(highlight_hex)
    pri_bgr = rgb_hex_to_ass_inline_bgr(primary_hex)
    out = escaped_text
    # 长词优先替换，避免子串重复包裹
    sorted_kws = sorted(
        {_escape_ass_text(k) for k in keywords if _escape_ass_text(k)},
        key=len,
        reverse=True,
    )
    for kw in sorted_kws:
        if len(kw) < 2:
            continue
        pattern = re.compile(re.escape(kw), re.IGNORECASE)
        out = pattern.sub(lambda m: f"{{\\c{hi_bgr}\\fscx108\\fscy108}}{m.group(0)}{{\\c{pri_bgr}\\fscx100\\fscy100}}", out)
    return out


def _resolve_preset_style_params(sub: SubtitlesSpec) -> dict[str, Any]:
    preset = sub.style_preset
    pri = sub.primary_color
    hi = sub.highlight_color
    out_c = sub.outline_color
    border_style = 1
    outline_w = 3.6
    shadow_w = 1.8
    bold = -1
    back_color = rgb_hex_to_ass_color("#000000", opacity=0.45)

    if preset == "douyin_bold_yellow":
        pri = sub.primary_color or "#FFFFFF"
        hi = sub.highlight_color or "#FACC15"
        outline_w = 4.2
        shadow_w = 2.0
    elif preset == "clean_white_outline":
        pri = "#FFFFFF"
        outline_w = 3.2
        shadow_w = 1.2
    elif preset == "xhs_soft_box":
        border_style = 3
        outline_w = 10.0
        shadow_w = 0.0
        back_color = rgb_hex_to_ass_color(out_c or "#1C1917", opacity=max(0.25, sub.box_bg_alpha))
    elif preset == "bilingual_cinema":
        pri = "#F8FAFC"
        hi = sub.highlight_color or "#38BDF8"
        outline_w = 3.0
        shadow_w = 2.0
    elif preset == "neon_cyan":
        pri = "#FFFFFF"
        hi = "#22D3EE"
        out_c = "#083344"
        outline_w = 4.0
        shadow_w = 2.5

    return {
        "primary_hex": pri,
        "highlight_hex": hi,
        "primary_ass": rgb_hex_to_ass_color(pri, opacity=1.0),
        "secondary_ass": rgb_hex_to_ass_color(hi, opacity=1.0),
        "outline_ass": rgb_hex_to_ass_color(out_c, opacity=1.0),
        "back_ass": back_color,
        "border_style": border_style,
        "outline_w": outline_w,
        "shadow_w": shadow_w,
        "bold": bold,
    }


def generate_ass_subtitles(
    spec: RemixSpec,
    timed_scenes: list[TimedSubtitleInput],
    *,
    out_path: Path,
    scale_ratio: float = 1.0,
) -> Path | None:
    """生成完整的 .ass 字幕文件；当无任何有效字幕行或未开启字幕时返回 None。"""
    sub = spec.subtitles
    if not sub.enabled or sub.mode == "none":
        return None

    width = max(360, int(round(spec.canvas.width * scale_ratio)))
    height = max(360, int(round(spec.canvas.height * scale_ratio)))
    sz = PLATFORM_SAFE_ZONES.get(spec.canvas.safe_zone, PLATFORM_SAFE_ZONES["douyin"])

    # 100% 遵循用户在画布上自由拖拽的 X/Y 锚点坐标（不再强行截断或覆盖用户定位）
    pos_x = max(32, min(width - 32, int(round(width * float(sub.x_pct if sub.x_pct is not None else 0.50)))))
    pos_y = max(28, min(height - 28, int(round(height * float(sub.y_pct if sub.y_pct is not None else 0.74)))))
    margin_v = max(16, int(round(height * max(0.03, 1.0 - float(sub.y_pct or 0.74)))))
    margin_l = max(20, int(round(width * 0.05)))
    margin_r = max(margin_l, int(round(width * max(0.05, float(sz["right_pct"]) * 0.55))))

    base_fs = int(sub.font_size or 56)
    font_size = max(20, int(round(base_fs * scale_ratio)))
    bi_font_size = max(16, int(round(font_size * 0.66)))
    st = _resolve_preset_style_params(sub)
    font_family = (sub.font_name or "Microsoft YaHei").replace(",", " ").strip()

    events: list[str] = []
    for item in timed_scenes:
        dur = item.end_sec - item.start_sec
        if dur <= 0.12 or not (item.text or "").strip():
            continue

        lines = split_text_for_subtitle_lines(item.text, max_chars=sub.max_chars_per_line)
        if not lines:
            continue

        bi_lines: list[str] = []
        if sub.bilingual and (item.bilingual_text or "").strip():
            bi_lines = split_text_for_subtitle_lines(
                item.bilingual_text,
                max_chars=max(sub.max_chars_per_line + 8, int(sub.max_chars_per_line * 1.6)),
            )

        weights = [_speech_weight(ln) for ln in lines]
        total_w = sum(weights) or 1.0
        cursor = item.start_sec

        for idx, (ln, w) in enumerate(zip(lines, weights)):
            span = dur * (w / total_w)
            nxt = item.end_sec if idx == len(lines) - 1 else min(item.end_sec, cursor + max(0.32, span))
            esc_ln = _escape_ass_text(ln)
            styled_ln = _apply_keyword_highlights(
                esc_ln,
                keywords=sub.highlight_keywords,
                primary_hex=st["primary_hex"],
                highlight_hex=st["highlight_hex"],
            )
            if bi_lines:
                # 双语副字幕按比例对应当前子句
                bi_idx = min(len(bi_lines) - 1, int(idx * len(bi_lines) / max(1, len(lines))))
                esc_bi = _escape_ass_text(bi_lines[bi_idx])
                if esc_bi and esc_bi.lower() != esc_ln.lower():
                    bi_bgr = rgb_hex_to_ass_inline_bgr("#E2E8F0")
                    styled_ln = f"{styled_ln}\\N{{\\fs{bi_font_size}\\b0\\c{bi_bgr}}}{esc_bi}"

            events.append(
                f"Dialogue: 0,{_fmt_ass_ts(cursor)},{_fmt_ass_ts(nxt)},Default,,0,0,0,,{{\\an5\\pos({pos_x},{pos_y})\\fad(80,60)}}{styled_ln}"
            )
            cursor = nxt

    if not events:
        return None

    ass_content = "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: Default,{font_family},{font_size},"
            f"{st['primary_ass']},{st['secondary_ass']},{st['outline_ass']},{st['back_ass']},"
            f"{st['bold']},0,0,0,100,100,1.0,0,{st['border_style']},"
            f"{st['outline_w']:.1f},{st['shadow_w']:.1f},2,{margin_l},{margin_r},{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events,
        "",
    ])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(ass_content, encoding="utf-8-sig")
    return out_path


# ─────────────────── 标准 SRT / VTT 字幕文件双向导入与导出 ───────────────────

_SRT_TIME_LINE_RE = re.compile(
    r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[,.](\d{1,3})"
)
_INLINE_TAG_STRIP_RE = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _fmt_srt_ts(sec: float) -> str:
    s = max(0.0, float(sec))
    total_ms = int(round(s * 1000))
    hours, rem = divmod(total_ms, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _parse_ts_parts(h_str: str | None, m_str: str, s_str: str, ms_str: str) -> float:
    h = int(h_str or 0)
    m = int(m_str or 0)
    s = int(s_str or 0)
    ms_raw = (ms_str or "0").ljust(3, "0")[:3]
    return h * 3600.0 + m * 60.0 + s + int(ms_raw) / 1000.0


def export_spec_to_srt(spec: RemixSpec, *, include_bilingual: bool = True) -> str:
    """将当前二创分镜时间轴导出为标准 UTF-8 SRT 字幕文本（支持单语或双语双行格式）。"""
    enabled = [sc for sc in (spec.scenes or []) if sc.enabled]
    max_chars = max(14, int(spec.subtitles.max_chars_per_line or 16))
    blocks: list[str] = []
    timeline_cursor = 0.0
    cue_idx = 1

    for sc in enabled:
        raw_span = max(0.5, float(sc.visual.end_sec - sc.visual.start_sec))
        spd = max(0.5, float(sc.visual.speed or 1.0))
        scene_dur = max(0.4, raw_span / spd)
        primary = (sc.narration.text or "").strip()
        secondary = (sc.narration.bilingual_text or "").strip() if (include_bilingual and spec.subtitles.bilingual) else ""

        if primary:
            lines = split_text_for_subtitle_lines(primary, max_chars=max_chars) or [primary]
            bi_lines = (
                split_text_for_subtitle_lines(secondary, max_chars=int(max_chars * 1.6))
                if secondary
                else []
            )
            weights = [_speech_weight(ln) for ln in lines]
            total_w = sum(weights) or 1.0
            sub_cursor = timeline_cursor
            for idx, (ln, w) in enumerate(zip(lines, weights)):
                span = scene_dur * (w / total_w)
                nxt = (
                    timeline_cursor + scene_dur
                    if idx == len(lines) - 1
                    else min(timeline_cursor + scene_dur, sub_cursor + max(0.35, span))
                )
                text_lines = [ln]
                if bi_lines:
                    bi_i = min(len(bi_lines) - 1, int(idx * len(bi_lines) / max(1, len(lines))))
                    if bi_lines[bi_i] and bi_lines[bi_i].lower() != ln.lower():
                        text_lines.append(bi_lines[bi_i])
                blocks.append(
                    f"{cue_idx}\n{_fmt_srt_ts(sub_cursor)} --> {_fmt_srt_ts(nxt)}\n" + "\n".join(text_lines)
                )
                cue_idx += 1
                sub_cursor = nxt

        timeline_cursor += scene_dur

    return ("\n\n".join(blocks) + "\n") if blocks else ""


def parse_subtitle_file_text(raw_content: str) -> list[dict[str, Any]]:
    """解析标准 SRT 或 WebVTT 字幕文本，返回结构化时间轴条目列表。"""
    txt = (raw_content or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not txt:
        return []

    raw_blocks = re.split(r"\n\s*\n+", txt)
    entries: list[dict[str, Any]] = []
    for blk in raw_blocks:
        lines = [ln.strip() for ln in blk.split("\n") if ln.strip()]
        if not lines:
            continue
        if lines[0].upper().startswith("WEBVTT") or lines[0].upper().startswith("NOTE"):
            continue

        time_idx = -1
        m_ts = None
        for idx, ln in enumerate(lines[:3]):
            m = _SRT_TIME_LINE_RE.match(ln)
            if m:
                time_idx = idx
                m_ts = m
                break
        if m_ts is None or time_idx < 0:
            continue

        start_s = _parse_ts_parts(m_ts.group(1), m_ts.group(2), m_ts.group(3), m_ts.group(4))
        end_s = _parse_ts_parts(m_ts.group(5), m_ts.group(6), m_ts.group(7), m_ts.group(8))
        if end_s <= start_s:
            end_s = start_s + 2.0

        body_lines: list[str] = []
        for raw_ln in lines[time_idx + 1 :]:
            cleaned = _INLINE_TAG_STRIP_RE.sub("", raw_ln).strip()
            if cleaned:
                body_lines.append(cleaned)
        if not body_lines:
            continue

        primary_txt = body_lines[0]
        bilingual_txt = " ".join(body_lines[1:]).strip() if len(body_lines) >= 2 else ""
        entries.append({
            "start": round(start_s, 2),
            "end": round(end_s, 2),
            "text": primary_txt,
            "bilingual_text": bilingual_txt,
        })

    return entries


def apply_imported_subtitles_to_spec(
    spec: RemixSpec,
    entries: list[dict[str, Any]],
    *,
    sync_timecodes: bool = False,
    source_duration_sec: float = 0.0,
) -> RemixSpec:
    """将解析后的外部字幕注入当前二创工程蓝图（可选择仅更新台词或按时间轴重切分镜）。"""
    if not entries:
        raise ValueError("未在字幕文件中解析到有效时间轴与字幕文本")

    next_spec = spec.model_copy(deep=True)
    has_bilingual = any(bool(e.get("bilingual_text")) for e in entries)
    if has_bilingual:
        next_spec.subtitles.bilingual = True
    next_spec.subtitles.enabled = True

    existing = next_spec.scenes or []
    verified_sources = [
        (s.visual.source_path or s.audio_source_path)
        for s in existing
        if (s.visual.source_path or s.audio_source_path)
    ]
    primary_source = verified_sources[0] if verified_sources else ""
    base_audio_mode = existing[0].audio_mode if existing else "original_keep"
    base_lang = existing[0].narration.language if existing else "zh"
    base_voice = existing[0].narration.voice if existing else ""
    base_speed = existing[0].narration.speed if existing else 1.0
    base_color = existing[0].visual.color_preset if existing else "none"

    if sync_timecodes and primary_source:
        # 将过碎的短句合并为 2.0~9.0 秒的连贯镜头，避免产生过多零碎跳切
        merged: list[dict[str, Any]] = []
        for item in entries:
            if (
                merged
                and (item["end"] - merged[-1]["start"]) <= 7.8
                and (merged[-1]["end"] - merged[-1]["start"]) < 2.2
                and len(merged[-1]["text"]) + len(item["text"]) <= 54
            ):
                sep_main = " " if merged[-1]["text"][-1:].isascii() else "，"
                merged[-1]["end"] = item["end"]
                merged[-1]["text"] = f"{merged[-1]['text']}{sep_main}{item['text']}"
                if item.get("bilingual_text"):
                    prev_bi = merged[-1].get("bilingual_text") or ""
                    sep_bi = " " if prev_bi[-1:].isascii() else "，"
                    merged[-1]["bilingual_text"] = f"{prev_bi}{sep_bi}{item['bilingual_text']}".strip(" ，")
            else:
                merged.append(dict(item))

        capped = merged[:75]
        max_dur = float(source_duration_sec or 0.0)
        rebuilt: list[RemixScene] = []
        for idx, cue in enumerate(capped, 1):
            st = max(0.0, float(cue["start"]))
            ed = max(st + 1.2, float(cue["end"]))
            if max_dur > 2.0:
                st = min(st, max(0.0, max_dur - 1.2))
                ed = min(max(st + 1.0, ed), max_dur)
            rebuilt.append(
                RemixScene(
                    id=f"sc_srt_{idx:02d}",
                    label=f"字幕分镜 {idx:02d}",
                    enabled=True,
                    visual=SceneVisualSpec(
                        kind="video_clip",
                        source_path=verified_sources[(idx - 1) % len(verified_sources)],
                        start_sec=round(st, 2),
                        end_sec=round(ed, 2),
                        speed=1.0,
                        color_preset=base_color,
                    ),
                    audio_mode=base_audio_mode,
                    original_volume=0.0 if base_audio_mode == "tts_replace" else 1.0,
                    narration=SceneNarrationSpec(
                        text=str(cue["text"])[:800],
                        bilingual_text=str(cue.get("bilingual_text") or "")[:800],
                        language=base_lang,
                        voice=base_voice,
                        speed=base_speed,
                    ),
                    callout=SceneCalloutSpec(enabled=False, text="", position="top_left"),
                    transition_out=SceneTransitionSpec(type="none", duration_sec=0.2),
                )
            )
        next_spec.scenes = rebuilt
        return RemixSpec.model_validate(next_spec.model_dump(mode="json"))

    # 保持现有画面分镜不变，将导入字幕按镜头数量均匀或逐段映射填充到现有分镜
    if not existing:
        raise ValueError("当前工程没有可用分镜槽位")

    n_sc = len(existing)
    n_en = len(entries)
    if n_en <= n_sc:
        for idx, sc in enumerate(existing):
            if idx < n_en:
                sc.narration.text = str(entries[idx]["text"])[:800]
                if entries[idx].get("bilingual_text"):
                    sc.narration.bilingual_text = str(entries[idx]["bilingual_text"])[:800]
    else:
        for idx, sc in enumerate(existing):
            lo = int(round(idx * n_en / n_sc))
            hi = int(round((idx + 1) * n_en / n_sc))
            chunk = entries[lo:max(lo + 1, hi)]
            sep_m = " " if (chunk and chunk[0]["text"][:1].isascii()) else "，"
            sc.narration.text = sep_m.join(c["text"] for c in chunk if c.get("text"))[:800]
            bi_parts = [c["bilingual_text"] for c in chunk if c.get("bilingual_text")]
            if bi_parts:
                sep_b = " " if bi_parts[0][:1].isascii() else "，"
                sc.narration.bilingual_text = sep_b.join(bi_parts)[:800]

    return RemixSpec.model_validate(next_spec.model_dump(mode="json"))
