"""Pillow 2x 超采样抗锯齿排版叠层引擎（上下标题框、角标胶囊、金句卡与爆款封面合成）。

规避 Windows FFmpeg drawtext 字体路径转义与中文断行缺陷：所有静态图形与卡片均在 Pillow 2 倍分辨率画布绘制，
经 LANCZOS 下采样输出透明 PNG 或高质量封面 JPG，并按参数 SHA-256 持久化缓存。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import IMAGE_EXTS, resolve_font_paths, validate_local_media_path
from .schema import CanvasSpec, CoverSpec, PLATFORM_SAFE_ZONES, RemixScene, RemixSpec, SceneCalloutSpec

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

THEME_PALETTES: dict[str, dict[str, Any]] = {
    "gold_dark": {
        "card_bg": (15, 23, 42, 224),
        "card_border": (250, 204, 21, 210),
        "accent": (250, 204, 21, 255),
        "title_fg": (255, 255, 255, 255),
        "sub_fg": (254, 240, 138, 245),
        "stroke": (9, 13, 22, 240),
        "pill_bg": (250, 204, 21, 242),
        "pill_fg": (15, 23, 42, 255),
    },
    "crimson_pop": {
        "card_bg": (24, 24, 27, 228),
        "card_border": (254, 44, 85, 225),
        "accent": (254, 44, 85, 255),
        "title_fg": (255, 255, 255, 255),
        "sub_fg": (253, 164, 175, 248),
        "stroke": (12, 10, 12, 245),
        "pill_bg": (254, 44, 85, 245),
        "pill_fg": (255, 255, 255, 255),
    },
    "xhs_cream": {
        "card_bg": (255, 251, 235, 236),
        "card_border": (245, 158, 11, 190),
        "accent": (225, 29, 72, 255),
        "title_fg": (28, 25, 23, 255),
        "sub_fg": (120, 53, 15, 235),
        "stroke": (255, 255, 255, 180),
        "pill_bg": (255, 36, 66, 240),
        "pill_fg": (255, 255, 255, 255),
    },
    "cyber_cyan": {
        "card_bg": (9, 13, 22, 226),
        "card_border": (56, 189, 248, 215),
        "accent": (56, 189, 248, 255),
        "title_fg": (248, 250, 252, 255),
        "sub_fg": (125, 211, 252, 245),
        "stroke": (6, 10, 18, 245),
        "pill_bg": (14, 165, 233, 242),
        "pill_fg": (255, 255, 255, 255),
    },
    "minimal_glass": {
        "card_bg": (15, 23, 42, 226),
        "card_border": (255, 255, 255, 115),
        "accent": (255, 255, 255, 255),
        "title_fg": (255, 255, 255, 255),
        "sub_fg": (226, 232, 240, 242),
        "stroke": (0, 0, 0, 225),
        "pill_bg": (255, 255, 255, 238),
        "pill_fg": (15, 23, 42, 255),
    },
}


def _load_font(font_name: str, size_px: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    reg_p, bold_p = resolve_font_paths(font_name)
    chosen = bold_p if bold else reg_p
    if chosen:
        try:
            return ImageFont.truetype(chosen, size=max(12, int(size_px)))
        except Exception:
            pass
    if reg_p and reg_p != chosen:
        try:
            return ImageFont.truetype(reg_p, size=max(12, int(size_px)))
        except Exception:
            pass
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return max(0, int(bbox[2] - bbox[0]))


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, *, max_lines: int = 2) -> list[str]:
    """兼顾中文逐字与英文按词断行的排版换行器。"""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    if _text_width(draw, cleaned, font) <= max_width:
        return [cleaned]

    has_cjk = bool(_CJK_RE.search(cleaned))
    tokens = list(cleaned) if has_cjk else cleaned.split(" ")
    sep = "" if has_cjk else " "

    lines: list[str] = []
    cur = ""
    for tok in tokens:
        cand = f"{cur}{sep}{tok}" if cur else tok
        if cur and _text_width(draw, cand, font) > max_width:
            lines.append(cur.strip())
            cur = tok
            if len(lines) >= max_lines - 1:
                break
        else:
            cur = cand

    used_chars = sum(len(x) for x in lines)
    rem = cleaned[used_chars:].strip() if has_cjk else ""
    if not has_cjk:
        # 英文拼接剩余词
        joined_so_far = " ".join(lines)
        rem = cleaned[len(joined_so_far):].strip()
    else:
        rem = cur
        idx_pos = 0
        for ln in lines:
            idx_pos += len(ln)
        rem = cleaned[idx_pos:].strip()

    if rem:
        while len(rem) > 2 and _text_width(draw, rem + "…", font) > max_width:
            rem = rem[:-1].rstrip()
        if _text_width(draw, rem, font) > max_width:
            rem = rem + "…"
        lines.append(rem)
    return lines[:max_lines]


def _cache_digest(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:28]


def render_frame_chrome_png(spec: RemixSpec, *, cache_dir: Path) -> Path | None:
    """将上下标题框与品牌角标一次性在 2x 超采样画布上合成为单张透明 PNG（极少 FFmpeg 滤镜开销）。"""
    has_header = bool(spec.header_bar.enabled and (spec.header_bar.title.strip() or spec.header_bar.subtitle.strip()))
    has_footer = bool(spec.footer_bar.enabled and spec.footer_bar.text.strip())
    logo_file: Path | None = None
    if spec.brand_assets.logo_path.strip():
        try:
            logo_file = validate_local_media_path(
                spec.brand_assets.logo_path,
                allowed_exts=IMAGE_EXTS,
                label="品牌 Logo",
            )
        except ValueError:
            logo_file = None

    if not (has_header or has_footer or logo_file):
        return None

    key_data = {
        "v": 4,
        "w": spec.canvas.width,
        "h": spec.canvas.height,
        "font": spec.subtitles.font_name,
        "header": spec.header_bar.model_dump(mode="json") if has_header else None,
        "footer": spec.footer_bar.model_dump(mode="json") if has_footer else None,
        "logo": (
            f"{logo_file}|{logo_file.stat().st_mtime_ns}|{spec.brand_assets.logo_corner}|{spec.brand_assets.logo_opacity}"
            if logo_file
            else None
        ),
    }
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / f"chrome_{_cache_digest(key_data)}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png

    scale = 2
    w2 = spec.canvas.width * scale
    h2 = spec.canvas.height * scale
    img = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    palette = THEME_PALETTES.get(spec.header_bar.theme, THEME_PALETTES["gold_dark"])

    # 1) 自由位置标题框（支持全画布 X/Y 拖拽、宽度比例与字号缩放）
    if has_header:
        base_unit = min(w2, h2)
        f_scale = float(spec.header_bar.font_scale or 1.0)
        title_px = int(base_unit * 0.056 * f_scale)
        sub_px = int(base_unit * 0.033 * f_scale)
        font_title = _load_font(spec.subtitles.font_name, title_px, bold=True)
        font_sub = _load_font(spec.subtitles.font_name, sub_px, bold=False)

        w_pct = max(0.32, min(0.96, float(spec.header_bar.width_pct or 0.89)))
        box_w = max(int(w2 * 0.30), min(w2 - 24, int(w2 * w_pct)))
        max_txt_w = max(120, box_w - int(w2 * 0.08))
        title_lines = _wrap_lines(draw, spec.header_bar.title, font_title, max_txt_w, max_lines=2)
        sub_lines = _wrap_lines(draw, spec.header_bar.subtitle, font_sub, max_txt_w, max_lines=1)

        pad_y = int(base_unit * 0.026 * min(1.2, max(0.8, f_scale)))
        line_gap = int(base_unit * 0.012)
        title_h = len(title_lines) * int(title_px * 1.28)
        sub_h = (len(sub_lines) * int(sub_px * 1.32) + line_gap) if sub_lines else 0
        box_h = pad_y * 2 + title_h + sub_h

        cx = int(w2 * float(spec.header_bar.x_pct if spec.header_bar.x_pct is not None else 0.50))
        box_x = max(12, min(w2 - box_w - 12, cx - box_w // 2))
        top_y = max(12, min(h2 - box_h - 12, int(h2 * float(spec.header_bar.top_margin_pct))))

        box_rect = (box_x, top_y, box_x + box_w, top_y + box_h)
        radius = int(base_unit * 0.028)
        draw.rounded_rectangle(
            box_rect,
            radius=radius,
            fill=palette["card_bg"],
            outline=palette["card_border"],
            width=max(2, int(scale * 2)),
        )
        # 左侧装饰高亮竖条
        bar_w = max(6, int(base_unit * 0.009))
        bar_pad = int(box_h * 0.22)
        bar_x = box_x + int(w2 * 0.024)
        draw.rounded_rectangle(
            (bar_x, top_y + bar_pad, bar_x + bar_w, top_y + box_h - bar_pad),
            radius=bar_w // 2,
            fill=palette["accent"],
        )

        cur_y = top_y + pad_y
        stroke_w = max(2, int(title_px * 0.055))
        for ln in title_lines:
            tw = _text_width(draw, ln, font_title)
            tx = box_x + max(int(w2 * 0.045), (box_w - tw) // 2)
            draw.text(
                (tx, cur_y),
                ln,
                font=font_title,
                fill=palette["title_fg"],
                stroke_width=stroke_w if spec.header_bar.theme != "xhs_cream" else 0,
                stroke_fill=palette["stroke"],
            )
            cur_y += int(title_px * 1.28)

        if sub_lines:
            cur_y += line_gap // 2
            for ln in sub_lines:
                sw = _text_width(draw, ln, font_sub)
                sx = box_x + max(int(w2 * 0.045), (box_w - sw) // 2)
                draw.text((sx, cur_y), ln, font=font_sub, fill=palette["sub_fg"])
                cur_y += int(sub_px * 1.32)

    # 2) 自由位置底部引导胶囊（支持全画布 X/Y 拖拽与字号缩放）
    if has_footer:
        base_unit = min(w2, h2)
        foot_scale = float(spec.footer_bar.font_scale or 1.0)
        foot_px = int(base_unit * 0.029 * foot_scale)
        font_foot = _load_font(spec.subtitles.font_name, foot_px, bold=True)
        foot_txt = spec.footer_bar.text.strip()[:60]
        fw = _text_width(draw, foot_txt, font_foot)
        pad_x = int(base_unit * 0.036)
        pad_y = int(base_unit * 0.015)
        pill_w = min(w2 - int(w2 * 0.08), fw + pad_x * 2)
        pill_h = int(foot_px * 1.36) + pad_y * 2
        foot_cx = int(w2 * float(spec.footer_bar.x_pct if spec.footer_bar.x_pct is not None else 0.50))
        pill_x = max(12, min(w2 - pill_w - 12, foot_cx - pill_w // 2))
        pill_y = max(12, min(h2 - pill_h - 12, h2 - int(h2 * float(spec.footer_bar.bottom_margin_pct)) - pill_h))
        draw.rounded_rectangle(
            (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h),
            radius=pill_h // 2,
            fill=(15, 23, 42, 200),
            outline=palette["card_border"],
            width=max(2, scale),
        )
        tx = pill_x + max(pad_x // 2, (pill_w - fw) // 2)
        ty = pill_y + pad_y
        draw.text((tx, ty), foot_txt, font=font_foot, fill=(248, 250, 252, 245))

    # 3) 品牌角标 Logo
    if logo_file is not None:
        try:
            with Image.open(logo_file) as lg:
                lg_rgba = ImageOps.exif_transpose(lg).convert("RGBA")
                max_lw = int(min(w2, h2) * 0.16)
                lg_rgba.thumbnail((max_lw, max_lw), Image.Resampling.LANCZOS)
                opacity = float(spec.brand_assets.logo_opacity or 0.85)
                if opacity < 0.999:
                    alpha_ch = lg_rgba.getchannel("A").point(lambda p: int(p * opacity))
                    lg_rgba.putalpha(alpha_ch)
                lw, lh = lg_rgba.size
                pad_m = int(min(w2, h2) * 0.04)
                sz = PLATFORM_SAFE_ZONES.get(spec.canvas.safe_zone, PLATFORM_SAFE_ZONES["douyin"])
                top_safe = int(h2 * max(0.04, float(sz["top_pct"]) * 0.6))
                bot_safe = int(h2 * max(0.08, float(sz["bottom_pct"]) + 0.02))
                corner = spec.brand_assets.logo_corner
                if corner == "top_left":
                    pos = (pad_m, top_safe)
                elif corner == "bottom_left":
                    pos = (pad_m, h2 - bot_safe - lh)
                elif corner == "bottom_right":
                    pos = (w2 - pad_m - lw, h2 - bot_safe - lh)
                else:
                    pos = (w2 - pad_m - lw, top_safe)
                img.alpha_composite(lg_rgba, dest=(max(0, pos[0]), max(0, pos[1])))
        except Exception:
            pass

    final_img = img.resize((spec.canvas.width, spec.canvas.height), Image.Resampling.LANCZOS)
    final_img.save(out_png, format="PNG", optimize=True)
    return out_png


def render_scene_callout_png(
    callout: SceneCalloutSpec,
    canvas: CanvasSpec,
    *,
    theme: str = "gold_dark",
    font_name: str = "Microsoft YaHei",
    header_active: bool = False,
    cache_dir: Path,
) -> Path | None:
    """渲染单分镜重点角标胶囊（全画幅透明 PNG，FFmpeg 直接 overlay=0:0 零坐标偏移误差）。"""
    if not (callout.enabled and callout.text.strip()):
        return None

    key_data = {
        "v": 4,
        "w": canvas.width,
        "h": canvas.height,
        "theme": theme,
        "font": font_name,
        "header_active": header_active,
        "callout": callout.model_dump(mode="json"),
    }
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / f"callout_{_cache_digest(key_data)}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png

    scale = 2
    w2, h2 = canvas.width * scale, canvas.height * scale
    img = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    palette = THEME_PALETTES.get(theme, THEME_PALETTES["gold_dark"])

    base_unit = min(w2, h2)
    c_scale = float(callout.font_scale or 1.0)
    f_px = int(base_unit * 0.032 * c_scale)
    font = _load_font(font_name, f_px, bold=True)
    label = callout.text.strip()[:28]
    tw = _text_width(draw, label, font)
    pad_x = int(base_unit * 0.026 * min(1.2, max(0.8, c_scale)))
    pad_y = int(base_unit * 0.014 * min(1.2, max(0.8, c_scale)))
    ic_r = max(6, int(f_px * 0.22))
    ic_gap = max(8, int(f_px * 0.34))
    bw = pad_x * 2 + ic_r * 2 + ic_gap + tw
    bh = int(f_px * 1.32) + pad_y * 2

    if callout.x_pct is not None and callout.y_pct is not None:
        bx = max(12, min(w2 - bw - 12, int(w2 * float(callout.x_pct)) - bw // 2))
        by = max(12, min(h2 - bh - 12, int(h2 * float(callout.y_pct)) - bh // 2))
    else:
        margin_x = int(w2 * 0.055)
        top_y = int(h2 * (0.262 if header_active else 0.12))
        pos_kind = callout.position
        if pos_kind == "top_right":
            bx, by = w2 - margin_x - bw, top_y
        elif pos_kind == "bottom_left":
            bx, by = margin_x, int(h2 * 0.64)
        elif pos_kind == "center_top":
            bx, by = (w2 - bw) // 2, top_y
        else:
            bx, by = margin_x, top_y

    draw.rounded_rectangle(
        (bx, by, bx + bw, by + bh),
        radius=bh // 2,
        fill=palette["pill_bg"],
    )
    # 使用几何菱形星标替代字体缺失的 Unicode 符号（避免微软雅黑渲染为方框 □）
    cx = bx + pad_x + ic_r
    cy = by + bh // 2
    draw.polygon(
        [(cx, cy - ic_r), (cx + ic_r, cy), (cx, cy + ic_r), (cx - ic_r, cy)],
        fill=palette["pill_fg"],
    )
    draw.text((bx + pad_x + ic_r * 2 + ic_gap, by + pad_y), label, font=font, fill=palette["pill_fg"])

    final_img = img.resize((canvas.width, canvas.height), Image.Resampling.LANCZOS)
    final_img.save(out_png, format="PNG", optimize=True)
    return out_png


def render_title_card_png(
    scene: RemixScene,
    canvas: CanvasSpec,
    *,
    theme: str = "gold_dark",
    font_name: str = "Microsoft YaHei",
    cache_dir: Path,
) -> Path:
    """渲染纯排版章节/金句过场卡片，供 visual.kind == 'title_card' 直接转为视频流。"""
    title_txt = (scene.visual.card_title or scene.label or "核心观点").strip()
    body_txt = (scene.visual.card_body or scene.narration.text or "").strip()
    key_data = {
        "v": 2,
        "w": canvas.width,
        "h": canvas.height,
        "bg": canvas.bg_color,
        "theme": theme,
        "font": font_name,
        "t": title_txt,
        "b": body_txt,
    }
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / f"tcard_{_cache_digest(key_data)}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png

    bg_hex = canvas.bg_color.lstrip("#")
    bg_rgb = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16), 255)
    scale = 2
    w2, h2 = canvas.width * scale, canvas.height * scale
    img = Image.new("RGBA", (w2, h2), bg_rgb)
    draw = ImageDraw.Draw(img)
    palette = THEME_PALETTES.get(theme, THEME_PALETTES["gold_dark"])

    base_unit = min(w2, h2)
    t_font = _load_font(font_name, int(base_unit * 0.065), bold=True)
    b_font = _load_font(font_name, int(base_unit * 0.042), bold=False)

    card_mx = int(w2 * 0.08)
    card_my = int(h2 * 0.24)
    draw.rounded_rectangle(
        (card_mx, card_my, w2 - card_mx, h2 - card_my),
        radius=int(base_unit * 0.04),
        fill=palette["card_bg"],
        outline=palette["card_border"],
        width=4,
    )

    inner_w = w2 - card_mx * 2 - int(w2 * 0.10)
    t_lines = _wrap_lines(draw, title_txt, t_font, inner_w, max_lines=2)
    b_lines = _wrap_lines(draw, body_txt, b_font, inner_w, max_lines=5)

    cur_y = card_my + int(base_unit * 0.09)
    for ln in t_lines:
        lw = _text_width(draw, ln, t_font)
        draw.text(((w2 - lw) // 2, cur_y), ln, font=t_font, fill=palette["accent"])
        cur_y += int(base_unit * 0.085)

    cur_y += int(base_unit * 0.04)
    for ln in b_lines:
        lw = _text_width(draw, ln, b_font)
        draw.text(((w2 - lw) // 2, cur_y), ln, font=b_font, fill=palette["title_fg"])
        cur_y += int(base_unit * 0.06)

    final_img = img.resize((canvas.width, canvas.height), Image.Resampling.LANCZOS)
    final_img.save(out_png, format="PNG", optimize=True)
    return out_png


def render_cover_jpg(
    base_image_path: Path,
    cover_spec: CoverSpec,
    canvas: CanvasSpec,
    *,
    font_name: str = "Microsoft YaHei",
    out_path: Path,
) -> Path:
    """将选定视频帧适配目标画幅（含高斯模糊填边）并叠加 2x 高对比度爆款封面标题，输出 RGB JPG。"""
    target_w, target_h = canvas.width, canvas.height
    with Image.open(base_image_path) as raw_img:
        src = ImageOps.exif_transpose(raw_img).convert("RGB")

    # 适配目标封面尺寸（比例差距大时用模糊底图 + 居中主图，比例接近时直接居中裁切）
    src_ratio = src.width / max(1, src.height)
    dst_ratio = target_w / max(1, target_h)
    if abs(src_ratio - dst_ratio) / max(dst_ratio, 0.01) <= 0.22:
        composed = ImageOps.fit(src, (target_w, target_h), method=Image.Resampling.LANCZOS)
    else:
        bg = ImageOps.fit(src, (target_w, target_h), method=Image.Resampling.BILINEAR)
        bg = bg.filter(ImageFilter.GaussianBlur(radius=24))
        fg = src.copy()
        fg.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
        composed = bg
        composed.paste(fg, ((target_w - fg.width) // 2, (target_h - fg.height) // 2))

    headline = (cover_spec.headline or "").strip()
    subheadline = (cover_spec.subheadline or "").strip()
    if headline or subheadline:
        scale = 2
        w2, h2 = target_w * scale, target_h * scale
        overlay = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        palette = THEME_PALETTES.get(cover_spec.theme, THEME_PALETTES["gold_dark"])

        # 底部渐变暗角保证封面大字清晰可读
        grad_top = int(h2 * 0.52)
        for y in range(grad_top, h2, 4):
            prog = (y - grad_top) / max(1, h2 - grad_top)
            alpha = int(205 * (prog ** 1.35))
            draw.rectangle((0, y, w2, min(h2, y + 4)), fill=(8, 12, 20, alpha))

        base_unit = min(w2, h2)
        h_px = int(base_unit * 0.072)
        s_px = int(base_unit * 0.042)
        h_font = _load_font(font_name, h_px, bold=True)
        s_font = _load_font(font_name, s_px, bold=True)
        max_tw = int(w2 * 0.86)
        h_lines = _wrap_lines(draw, headline, h_font, max_tw, max_lines=2)
        s_lines = _wrap_lines(draw, subheadline, s_font, max_tw, max_lines=1)

        total_txt_h = len(h_lines) * int(h_px * 1.26) + (len(s_lines) * int(s_px * 1.45) + int(base_unit * 0.025) if s_lines else 0)
        cur_y = h2 - int(h2 * 0.14) - total_txt_h

        for ln in h_lines:
            lw = _text_width(draw, ln, h_font)
            draw.text(
                ((w2 - lw) // 2, cur_y),
                ln,
                font=h_font,
                fill=palette["accent"] if cover_spec.theme == "gold_dark" else (255, 255, 255, 255),
                stroke_width=max(4, int(h_px * 0.08)),
                stroke_fill=(9, 13, 22, 250),
            )
            cur_y += int(h_px * 1.26)

        if s_lines:
            cur_y += int(base_unit * 0.015)
            ln = s_lines[0]
            lw = _text_width(draw, ln, s_font)
            px = int(base_unit * 0.03)
            py = int(base_unit * 0.012)
            bx = (w2 - lw) // 2 - px
            draw.rounded_rectangle(
                (bx, cur_y - py, bx + lw + px * 2, cur_y + int(s_px * 1.22) + py),
                radius=int(s_px * 0.7),
                fill=palette["pill_bg"],
            )
            draw.text(((w2 - lw) // 2, cur_y), ln, font=s_font, fill=palette["pill_fg"])

        overlay_down = overlay.resize((target_w, target_h), Image.Resampling.LANCZOS)
        composed = Image.alpha_composite(composed.convert("RGBA"), overlay_down).convert("RGB")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out_path, format="JPEG", quality=92, optimize=True)
    return out_path
