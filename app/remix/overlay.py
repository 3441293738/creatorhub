"""Pillow 2x 超采样现代排版叠层引擎（极简无框标题、柔雾毛玻璃、爆款大字、奶油杂志、金句海报卡与高清封面）。

设计原则：
1. 面向大众审美：告别廉价实底弹窗与生硬荧光细框，默认提供无框渐变暗角 + 真实高斯柔影（Drop Shadow）；
2. 全链路 2x 超采样抗锯齿：支持可变字重（Heavy/Bold/Medium/Regular）与原生 2x 无损输出供运镜直接调用；
3. 零信息冗余：观点海报卡内置顶部进度徽标、垂直居中大字版式与底部章节进度条，独立成片即具杂志海报质感。
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import IMAGE_EXTS, resolve_font_paths, validate_local_media_path
from .schema import CanvasSpec, CoverSpec, PLATFORM_SAFE_ZONES, RemixScene, RemixSpec, SceneCalloutSpec

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

THEME_PALETTES: dict[str, dict[str, Any]] = {
    "clean_editorial": {
        "header_style": "frameless",
        "card_bg": (20, 19, 18, 178),
        "card_border": (255, 252, 245, 48),
        "accent": (223, 193, 146, 255),
        "title_fg": (250, 250, 248, 255),
        "sub_fg": (242, 239, 233, 228),
        "stroke": (16, 15, 14, 150),
        "scrim_rgb": (14, 13, 12),
        "progress_hex": "DFC192",
        "pill_bg": (20, 19, 18, 186),
        "pill_border": (255, 252, 245, 56),
        "pill_fg": (250, 250, 248, 255),
        "pill_dot": (223, 193, 146, 255),
        "poster_top": (20, 20, 19),
        "poster_bot": (31, 30, 28),
        "poster_glow": (196, 154, 98),
        "poster_light": False,
        "poster_title": (250, 250, 248, 255),
        "poster_body": (228, 224, 217, 242),
        "poster_muted": (186, 178, 166, 226),
    },
    "gold_dark": {
        "header_style": "editorial_gold",
        "card_bg": (20, 19, 17, 196),
        "card_border": (214, 178, 112, 88),
        "accent": (214, 178, 112, 255),
        "title_fg": (248, 245, 238, 255),
        "sub_fg": (229, 204, 160, 242),
        "stroke": (14, 13, 11, 170),
        "scrim_rgb": (15, 14, 12),
        "progress_hex": "D6B270",
        "pill_bg": (214, 178, 112, 242),
        "pill_border": (245, 230, 198, 92),
        "pill_fg": (22, 20, 18, 255),
        "pill_dot": (22, 20, 18, 255),
        "poster_top": (19, 18, 16),
        "poster_bot": (32, 28, 23),
        "poster_glow": (198, 160, 92),
        "poster_light": False,
        "poster_title": (246, 234, 204, 255),
        "poster_body": (235, 231, 224, 240),
        "poster_muted": (192, 174, 140, 224),
    },
    "crimson_pop": {
        "header_style": "punch_badge",
        "card_bg": (24, 19, 20, 194),
        "card_border": (214, 80, 62, 96),
        "accent": (214, 80, 62, 255),
        "title_fg": (250, 247, 242, 255),
        "sub_fg": (250, 247, 242, 245),
        "stroke": (18, 13, 14, 180),
        "scrim_rgb": (18, 13, 14),
        "progress_hex": "D6503E",
        "pill_bg": (214, 80, 62, 242),
        "pill_border": (250, 247, 242, 66),
        "pill_fg": (250, 247, 242, 255),
        "pill_dot": (250, 247, 242, 255),
        "poster_top": (23, 19, 20),
        "poster_bot": (38, 27, 27),
        "poster_glow": (198, 80, 64),
        "poster_light": False,
        "poster_title": (250, 247, 242, 255),
        "poster_body": (238, 229, 224, 242),
        "poster_muted": (228, 168, 158, 226),
    },
    "xhs_cream": {
        "header_style": "soft_card",
        "card_bg": (248, 244, 237, 240),
        "card_border": (176, 152, 128, 72),
        "accent": (196, 109, 82, 255),
        "title_fg": (42, 36, 32, 255),
        "sub_fg": (122, 104, 88, 236),
        "stroke": (250, 247, 242, 160),
        "scrim_rgb": (34, 28, 24),
        "progress_hex": "C46D52",
        "pill_bg": (248, 244, 237, 238),
        "pill_border": (176, 152, 128, 86),
        "pill_fg": (42, 36, 32, 255),
        "pill_dot": (196, 109, 82, 255),
        "poster_top": (246, 241, 233),
        "poster_bot": (235, 227, 214),
        "poster_glow": (216, 174, 142),
        "poster_light": True,
        "poster_title": (42, 36, 32, 255),
        "poster_body": (82, 71, 63, 245),
        "poster_muted": (138, 114, 96, 232),
    },
    "cyber_cyan": {
        "header_style": "frosted_bar",
        "card_bg": (17, 22, 31, 204),
        "card_border": (165, 185, 206, 62),
        "accent": (126, 180, 214, 255),
        "title_fg": (243, 246, 250, 255),
        "sub_fg": (169, 194, 216, 236),
        "stroke": (12, 16, 24, 172),
        "scrim_rgb": (13, 17, 25),
        "progress_hex": "7EB4D6",
        "pill_bg": (19, 27, 39, 214),
        "pill_border": (126, 180, 214, 96),
        "pill_fg": (234, 243, 250, 255),
        "pill_dot": (126, 180, 214, 255),
        "poster_top": (17, 22, 31),
        "poster_bot": (27, 36, 51),
        "poster_glow": (108, 160, 198),
        "poster_light": False,
        "poster_title": (243, 246, 250, 255),
        "poster_body": (206, 217, 228, 242),
        "poster_muted": (146, 184, 212, 226),
    },
    "minimal_glass": {
        "header_style": "frosted_bar",
        "card_bg": (22, 22, 24, 188),
        "card_border": (255, 255, 255, 64),
        "accent": (228, 228, 231, 245),
        "title_fg": (255, 255, 255, 255),
        "sub_fg": (228, 228, 231, 222),
        "stroke": (12, 12, 14, 165),
        "scrim_rgb": (16, 16, 18),
        "progress_hex": "E4E4E7",
        "pill_bg": (248, 248, 250, 230),
        "pill_border": (255, 255, 255, 155),
        "pill_fg": (24, 24, 27, 255),
        "pill_dot": (24, 24, 27, 255),
        "poster_top": (22, 23, 25),
        "poster_bot": (36, 38, 41),
        "poster_glow": (168, 174, 184),
        "poster_light": False,
        "poster_title": (252, 252, 253, 255),
        "poster_body": (224, 226, 230, 240),
        "poster_muted": (168, 172, 180, 224),
    },
}


def _apply_variable_weight(font: ImageFont.FreeTypeFont, weight: int) -> None:
    """若当前加载的是可变字体（如 NotoSansSC-VF.ttf），精准设定 Weight 轴避免退化为极细体。"""
    get_axes = getattr(font, "get_variation_axes", None)
    set_axes = getattr(font, "set_variation_by_axes", None)
    if not callable(get_axes) or not callable(set_axes):
        return
    try:
        axes = get_axes() or []
        if not axes:
            return
        vals: list[float] = []
        for ax in axes:
            lo = float(ax.get("minimum", 100))
            hi = float(ax.get("maximum", 900))
            name_b = ax.get("name", b"")
            name_s = name_b.decode("utf-8", errors="ignore").lower() if isinstance(name_b, bytes) else str(name_b).lower()
            if "weight" in name_s or "wght" in name_s:
                vals.append(max(lo, min(hi, float(weight))))
            else:
                vals.append(float(ax.get("default", lo)))
        set_axes(vals)
    except Exception:
        pass


def _load_font(
    font_name: str,
    size_px: int,
    *,
    bold: bool | None = None,
    weight: int = 700,
    prefer_display: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    eff_weight = (700 if bold else 400) if bold is not None else int(weight)
    is_heavy = eff_weight >= 600
    reg_p, bold_p = resolve_font_paths(font_name, for_display=prefer_display)
    chosen = bold_p if is_heavy else reg_p
    for cand in (chosen, reg_p, bold_p):
        if not cand:
            continue
        try:
            f = ImageFont.truetype(cand, size=max(12, int(size_px)))
            _apply_variable_weight(f, eff_weight)
            return f
        except Exception:
            continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return max(0, int(bbox[2] - bbox[0]))


def _text_height(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return max(0, int(bbox[3] - bbox[1]))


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

    if not has_cjk:
        joined_so_far = " ".join(lines)
        rem = cleaned[len(joined_so_far) :].strip()
    else:
        idx_pos = sum(len(ln) for ln in lines)
        rem = cleaned[idx_pos:].strip()

    if rem:
        truncated = False
        while len(rem) > 2 and _text_width(draw, rem + ("…" if truncated else ""), font) > max_width:
            rem = rem[:-1].rstrip()
            truncated = True
        if truncated:
            rem = rem + "…"
        lines.append(rem)
    lines = lines[:max_lines]

    # 视觉孤字均衡保护：2 行排版时若第 2 行只剩 1~3 个孤字（如“眼”“框？”），自动在语义标点或视觉中点均衡折行
    if len(lines) == 2 and not lines[1].endswith("…") and has_cjk:
        l0, l1 = lines[0], lines[1]
        if len(l1) <= 3 and len(l0) >= 6:
            full = l0 + l1
            mid = len(full) // 2
            # 优先在中点附近寻找中文标点或空格自然断行
            best_split = -1
            for offset in range(0, min(5, mid - 2)):
                for cand_i in (mid + offset, mid - offset):
                    if 3 <= cand_i <= len(full) - 3 and full[cand_i - 1] in "，,、。；;：:！？!?· ":
                        best_split = cand_i
                        break
                if best_split > 0:
                    break
            if best_split <= 0:
                best_split = (len(full) + 1) // 2
            a, b = full[:best_split].strip(), full[best_split:].strip()
            if a and b and _text_width(draw, a, font) <= max_width and _text_width(draw, b, font) <= max_width:
                lines = [a, b]
    return lines


def _cache_digest(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:28]


def _composite_rounded_shadow(
    img: Image.Image,
    rect: tuple[int, int, int, int],
    *,
    radius: int,
    offset_y: int = 12,
    blur_radius: int = 26,
    color: tuple[int, int, int, int] = (4, 8, 16, 125),
) -> None:
    """在目标 RGBA 画布上绘制真实弥散柔影（仅局部裁剪区域做高斯模糊，耗时极低）。"""
    pad = blur_radius * 2 + abs(offset_y) + 8
    x0, y0, x1, y1 = rect
    bx0 = max(0, x0 - pad)
    by0 = max(0, y0 - pad)
    bx1 = min(img.width, x1 + pad)
    by1 = min(img.height, y1 + pad)
    if bx1 <= bx0 or by1 <= by0:
        return
    patch = Image.new("RGBA", (bx1 - bx0, by1 - by0), (0, 0, 0, 0))
    pd = ImageDraw.Draw(patch)
    pd.rounded_rectangle(
        (x0 - bx0, y0 - by0 + offset_y, x1 - bx0, y1 - by0 + offset_y),
        radius=radius,
        fill=color,
    )
    patch = patch.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    img.alpha_composite(patch, dest=(bx0, by0))


def _draw_soft_shadow_text(
    img: Image.Image,
    pos: tuple[int, int],
    text: str,
    *,
    font: Any,
    fill: tuple[int, int, int, int],
    shadow_alpha: int = 165,
    shadow_offset: tuple[int, int] = (0, 6),
    shadow_blur: int = 14,
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int, int] | None = None,
) -> None:
    """绘制带真实弥散投影的现代排版文字（无生硬漫画厚黑边，亮/暗视频底图均清晰通透）。"""
    if not text:
        return
    draw = ImageDraw.Draw(img)
    x, y = int(pos[0]), int(pos[1])
    if shadow_alpha > 0 and shadow_blur > 0:
        bbox = draw.textbbox((x, y), text, font=font, stroke_width=stroke_width)
        pad = shadow_blur * 2 + max(abs(shadow_offset[0]), abs(shadow_offset[1])) + 12
        bx0 = max(0, int(bbox[0]) - pad)
        by0 = max(0, int(bbox[1]) - pad)
        bx1 = min(img.width, int(bbox[2]) + pad)
        by1 = min(img.height, int(bbox[3]) + pad)
        if bx1 > bx0 and by1 > by0:
            patch = Image.new("RGBA", (bx1 - bx0, by1 - by0), (0, 0, 0, 0))
            pd = ImageDraw.Draw(patch)
            pd.text(
                (x - bx0 + shadow_offset[0], y - by0 + shadow_offset[1]),
                text,
                font=font,
                fill=(4, 8, 16, min(255, int(shadow_alpha))),
            )
            patch = patch.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
            img.alpha_composite(patch, dest=(bx0, by0))
            draw = ImageDraw.Draw(img)

    if stroke_width > 0 and stroke_fill is not None:
        draw.text((x, y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
    else:
        draw.text((x, y), text, font=font, fill=fill)


def _draw_gradient_scrim(
    img: Image.Image,
    y_start: int,
    y_end: int,
    *,
    max_alpha: int = 128,
    rgb: tuple[int, int, int] = (6, 10, 18),
    direction: str = "top",  # "top" | "bottom" | "band"
) -> None:
    """绘制柔和余弦缓动暗角渐变托底，让无框白字在任何视频画面上都保持高可读性。"""
    y0 = max(0, min(img.height, int(y_start)))
    y1 = max(y0 + 1, min(img.height, int(y_end)))
    span = max(1, y1 - y0)
    scrim = Image.new("RGBA", (img.width, span), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    step = 4
    for dy in range(0, span, step):
        t = dy / float(span)
        if direction == "top":
            # 顶部较深，向下按余弦曲线平滑淡出至完全透明
            w = 0.5 * (1.0 + math.cos(math.pi * t))
        elif direction == "bottom":
            w = 0.5 * (1.0 - math.cos(math.pi * t))
        else:
            # 中间柔暗，上下两端平滑淡出（适配自由拖拽到画面任意位置的无框标题）
            w = math.sin(math.pi * t) ** 1.35
        alpha = int(round(max_alpha * max(0.0, min(1.0, w))))
        if alpha > 0:
            sd.rectangle((0, dy, img.width, min(span, dy + step)), fill=(rgb[0], rgb[1], rgb[2], alpha))
    img.alpha_composite(scrim, dest=(0, y0))


def _render_poster_background(
    w: int,
    h: int,
    *,
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    light_mode: bool = False,
) -> Image.Image:
    """生成杂志级渐变氛围海报底图（多段平滑垂直渐变 + 双焦点环境光晕 + 极细点阵纹理）。"""
    # 在 1/8 缩略画布生成平滑色彩渐变与光晕，双三次放大后零色带、极快
    sw = max(64, w // 8)
    sh = max(64, h // 8)
    grad = Image.new("RGB", (1, sh))
    gpix = grad.load()
    for y in range(sh):
        t = y / max(1, sh - 1)
        # 轻微 S 曲线过渡
        s = t * t * (3.0 - 2.0 * t)
        r = int(round(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * s))
        g = int(round(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * s))
        b = int(round(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * s))
        gpix[0, y] = (r, g, b)
    base = grad.resize((sw, sh), Image.Resampling.BILINEAR).convert("RGBA")

    # 主辅双环境氛围光晕球
    glow_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    orb1_r = int(min(sw, sh) * 0.58)
    orb1_cx, orb1_cy = int(sw * 0.84), int(sh * 0.22)
    a1 = 68 if light_mode else 58
    gd.ellipse(
        (orb1_cx - orb1_r, orb1_cy - orb1_r, orb1_cx + orb1_r, orb1_cy + orb1_r),
        fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], a1),
    )
    orb2_r = int(min(sw, sh) * 0.50)
    orb2_cx, orb2_cy = int(sw * 0.14), int(sh * 0.78)
    a2 = 46 if light_mode else 38
    gd.ellipse(
        (orb2_cx - orb2_r, orb2_cy - orb2_r, orb2_cx + orb2_r, orb2_cy + orb2_r),
        fill=(glow_rgb[0], glow_rgb[1], glow_rgb[2], a2),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(14, int(min(sw, sh) * 0.26))))
    base = Image.alpha_composite(base, glow_layer)
    poster = base.resize((w, h), Image.Resampling.BICUBIC)

    # 极淡建筑感细微点阵（增加画面纸感/印刷质感，绝不喧宾夺主）
    dots = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dots)
    spacing = max(44, int(min(w, h) * 0.036))
    dot_r = max(1, int(min(w, h) * 0.0014))
    dot_col = (120, 96, 76, 18) if light_mode else (255, 255, 255, 16)
    for gy in range(spacing, h - spacing, spacing):
        for gx in range(spacing, w - spacing, spacing):
            dd.ellipse((gx - dot_r, gy - dot_r, gx + dot_r, gy + dot_r), fill=dot_col)
    poster = Image.alpha_composite(poster, dots)
    return poster


def render_frame_chrome_png(
    spec: RemixSpec,
    *,
    cache_dir: Path,
    include_header: bool = True,
    include_static: bool = True,
) -> Path | None:
    """将现代风格顶部标题、底部引导胶囊与品牌 Logo 在 2x 超采样画布合成为透明 PNG。

    支持按图层拆分为动态入场标题层（include_header=True, include_static=False）
    与常驻底栏/Logo 层（include_header=False, include_static=True），便于 FFmpeg 独立控制入场与前 4 秒淡出动效。
    """
    has_header = bool(
        include_header
        and spec.header_bar.enabled
        and (spec.header_bar.title.strip() or spec.header_bar.subtitle.strip())
    )
    has_footer = bool(include_static and spec.footer_bar.enabled and spec.footer_bar.text.strip())
    logo_file: Path | None = None
    if include_static and spec.brand_assets.logo_path.strip():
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
        "v": 10,
        "w": spec.canvas.width,
        "h": spec.canvas.height,
        "font": spec.subtitles.font_name,
        "inc_h": bool(include_header),
        "inc_s": bool(include_static),
        "header": spec.header_bar.model_dump(mode="json") if has_header else None,
        "footer": spec.footer_bar.model_dump(mode="json") if has_footer else None,
        "footer_theme": spec.header_bar.theme if has_footer else None,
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
    palette = THEME_PALETTES.get(spec.header_bar.theme, THEME_PALETTES["clean_editorial"])
    h_style = palette.get("header_style", "frameless")
    scrim_rgb = palette.get("scrim_rgb", (14, 13, 12))

    # 1) 顶部标题排版（按低饱和电影/杂志配色体系渲染：原片白金 / 黑胶流金 / 朱砂燃点 / 燕麦奶霜 / 雾蓝深空 / 烟熏纯白）
    if has_header:
        base_unit = min(w2, h2)
        f_scale = float(spec.header_bar.font_scale or 1.0)
        title_px = int(base_unit * (0.060 if h_style in {"frameless", "editorial_gold", "punch_badge"} else 0.054) * f_scale)
        sub_px = int(base_unit * 0.030 * f_scale)
        font_title = _load_font(spec.subtitles.font_name, title_px, weight=900, prefer_display=True)
        font_sub = _load_font(spec.subtitles.font_name, sub_px, weight=600 if h_style == "punch_badge" else 500, prefer_display=True)

        w_pct = max(0.36, min(0.94, float(spec.header_bar.width_pct or 0.88)))
        box_w = max(int(w2 * 0.34), min(w2 - 48, int(w2 * w_pct)))
        max_txt_w = max(160, box_w - int(w2 * (0.04 if h_style in {"frameless", "editorial_gold", "punch_badge"} else 0.10)))
        title_lines = _wrap_lines(draw, spec.header_bar.title, font_title, max_txt_w, max_lines=2)
        sub_lines = _wrap_lines(draw, spec.header_bar.subtitle, font_sub, max_txt_w, max_lines=1)

        cx = int(w2 * float(spec.header_bar.x_pct if spec.header_bar.x_pct is not None else 0.50))
        top_y_raw = int(h2 * float(spec.header_bar.top_margin_pct))

        if h_style in {"frameless", "editorial_gold", "punch_badge"}:
            # 现代无框大字体系：彻底移除笨重矩形弹窗，仅用极柔和暗角渐变 + 弥散投影保清晰
            line_h = int(title_px * 1.26)
            title_h = len(title_lines) * line_h
            sub_h = (int(sub_px * 1.45) + int(base_unit * 0.018)) if sub_lines else 0
            accent_bar_h = int(base_unit * 0.022) if h_style != "punch_badge" else 0
            total_h = title_h + sub_h + accent_bar_h
            top_y = max(24, min(h2 - total_h - 24, top_y_raw))

            # 顶部极柔和透明渐变暗角托底（在顶部附近时做顶向下暗角，拖到中部时做柔带暗角）
            if float(spec.header_bar.top_margin_pct) <= 0.22:
                _draw_gradient_scrim(
                    img,
                    0,
                    min(h2, top_y + total_h + int(base_unit * 0.19)),
                    max_alpha=174,
                    rgb=scrim_rgb,
                    direction="top",
                )
            else:
                _draw_gradient_scrim(
                    img,
                    max(0, top_y - int(base_unit * 0.07)),
                    min(h2, top_y + total_h + int(base_unit * 0.08)),
                    max_alpha=124,
                    rgb=scrim_rgb,
                    direction="band",
                )
            draw = ImageDraw.Draw(img)
            cur_y = top_y

            # 朱砂燃点 / 黑胶流金：副标题作为精致顶部小胶囊置于主标题上方，更有杂志封面张力
            if sub_lines and h_style in {"punch_badge", "editorial_gold"}:
                sub_ln = sub_lines[0]
                sw = _text_width(draw, sub_ln, font_sub)
                sp_x = int(base_unit * 0.026)
                sp_y = int(base_unit * 0.010)
                pw = min(box_w, sw + sp_x * 2)
                ph = int(sub_px * 1.28) + sp_y * 2
                px = max(24, min(w2 - pw - 24, cx - pw // 2))
                pill_rect = (px, cur_y, px + pw, cur_y + ph)
                _composite_rounded_shadow(img, pill_rect, radius=ph // 2, offset_y=6, blur_radius=16, color=(12, 10, 9, 96))
                draw = ImageDraw.Draw(img)
                if h_style == "punch_badge":
                    draw.rounded_rectangle(pill_rect, radius=ph // 2, fill=palette["accent"])
                    sub_txt_col = palette["title_fg"]
                else:
                    draw.rounded_rectangle(
                        pill_rect,
                        radius=ph // 2,
                        fill=(20, 19, 17, 190),
                        outline=(214, 178, 112, 148),
                        width=2,
                    )
                    sub_txt_col = palette["sub_fg"]
                draw.text((px + (pw - sw) // 2, cur_y + sp_y), sub_ln, font=font_sub, fill=sub_txt_col)
                cur_y += ph + int(base_unit * 0.018)

            # 主标题：900 字重 + 柔和弥散阴影
            for ln_idx, ln in enumerate(title_lines):
                tw = _text_width(draw, ln, font_title)
                tx = max(28, min(w2 - tw - 28, cx - tw // 2))
                if h_style == "editorial_gold" and ln_idx == len(title_lines) - 1 and len(title_lines) >= 2:
                    t_fill = palette["accent"]
                else:
                    t_fill = palette["title_fg"]
                _draw_soft_shadow_text(
                    img,
                    (tx, cur_y),
                    ln,
                    font=font_title,
                    fill=t_fill,
                    shadow_alpha=182,
                    shadow_offset=(0, 7),
                    shadow_blur=18,
                    stroke_width=max(1, int(title_px * 0.016)),
                    stroke_fill=palette["stroke"],
                )
                cur_y += line_h

            if h_style == "frameless":
                # 原片白金：精致香槟金短横条 + 轻盈暖灰白副标题
                draw = ImageDraw.Draw(img)
                line_w = int(base_unit * 0.072)
                line_h_bar = max(5, int(base_unit * 0.006))
                lx = max(24, min(w2 - line_w - 24, cx - line_w // 2))
                ly = cur_y + int(base_unit * 0.010)
                draw.rounded_rectangle((lx, ly, lx + line_w, ly + line_h_bar), radius=line_h_bar // 2, fill=palette["accent"])
                cur_y = ly + line_h_bar + int(base_unit * 0.016)
                if sub_lines:
                    sub_ln = sub_lines[0]
                    sw = _text_width(draw, sub_ln, font_sub)
                    sx = max(28, min(w2 - sw - 28, cx - sw // 2))
                    _draw_soft_shadow_text(
                        img,
                        (sx, cur_y),
                        sub_ln,
                        font=font_sub,
                        fill=palette["sub_fg"],
                        shadow_alpha=185,
                        shadow_offset=(0, 4),
                        shadow_blur=14,
                        stroke_width=max(1, int(sub_px * 0.022)),
                        stroke_fill=palette["stroke"],
                    )
        else:
            # 燕麦奶霜柔卡（soft_card）与 雾蓝深空/烟熏纯白毛玻璃（frosted_bar）
            pad_y = int(base_unit * 0.028 * min(1.18, max(0.82, f_scale)))
            line_gap = int(base_unit * 0.012)
            title_h = len(title_lines) * int(title_px * 1.28)
            sub_h = (len(sub_lines) * int(sub_px * 1.34) + line_gap) if sub_lines else 0
            box_h = pad_y * 2 + title_h + sub_h

            box_x = max(24, min(w2 - box_w - 24, cx - box_w // 2))
            top_y = max(24, min(h2 - box_h - 24, top_y_raw))
            box_rect = (box_x, top_y, box_x + box_w, top_y + box_h)
            radius = int(base_unit * 0.032)

            _composite_rounded_shadow(
                img,
                box_rect,
                radius=radius,
                offset_y=14,
                blur_radius=32,
                color=(28, 22, 18, 64) if h_style == "soft_card" else (10, 12, 16, 122),
            )
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle(
                box_rect,
                radius=radius,
                fill=palette["card_bg"],
                outline=palette["card_border"],
                width=max(2, scale),
            )

            # 雾蓝深空仅在顶部中段加一条极细雾蓝高光线
            if h_style == "frosted_bar" and spec.header_bar.theme == "cyber_cyan":
                sheen_w = int(box_w * 0.30)
                sx0 = box_x + (box_w - sheen_w) // 2
                draw.rounded_rectangle(
                    (sx0, top_y, sx0 + sheen_w, top_y + max(4, scale * 2)),
                    radius=scale,
                    fill=palette["accent"],
                )

            cur_y = top_y + pad_y
            for ln in title_lines:
                tw = _text_width(draw, ln, font_title)
                tx = box_x + max(int(w2 * 0.04), (box_w - tw) // 2)
                if h_style == "soft_card":
                    draw.text((tx, cur_y), ln, font=font_title, fill=palette["title_fg"])
                else:
                    _draw_soft_shadow_text(
                        img,
                        (tx, cur_y),
                        ln,
                        font=font_title,
                        fill=palette["title_fg"],
                        shadow_alpha=115,
                        shadow_offset=(0, 4),
                        shadow_blur=10,
                    )
                    draw = ImageDraw.Draw(img)
                cur_y += int(title_px * 1.28)

            if sub_lines:
                cur_y += line_gap // 2
                for ln in sub_lines:
                    sw = _text_width(draw, ln, font_sub)
                    sx = box_x + max(int(w2 * 0.04), (box_w - sw) // 2)
                    draw.text((sx, cur_y), ln, font=font_sub, fill=palette["sub_fg"])
                    cur_y += int(sub_px * 1.34)

    # 2) 底部轻量引导胶囊（柔影半透设计，不抢戏）
    if has_footer:
        base_unit = min(w2, h2)
        foot_scale = float(spec.footer_bar.font_scale or 1.0)
        foot_px = int(base_unit * 0.026 * foot_scale)
        font_foot = _load_font(spec.subtitles.font_name, foot_px, weight=600, prefer_display=True)
        foot_txt = spec.footer_bar.text.strip()[:60]
        fw = _text_width(draw, foot_txt, font_foot)
        pad_x = int(base_unit * 0.032)
        pad_y = int(base_unit * 0.013)
        pill_w = min(w2 - int(w2 * 0.10), fw + pad_x * 2)
        pill_h = int(foot_px * 1.34) + pad_y * 2
        foot_cx = int(w2 * float(spec.footer_bar.x_pct if spec.footer_bar.x_pct is not None else 0.50))
        pill_x = max(20, min(w2 - pill_w - 20, foot_cx - pill_w // 2))
        pill_y = max(20, min(h2 - pill_h - 20, h2 - int(h2 * float(spec.footer_bar.bottom_margin_pct)) - pill_h))
        f_rect = (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h)
        _composite_rounded_shadow(img, f_rect, radius=pill_h // 2, offset_y=8, blur_radius=18, color=(14, 12, 11, 92))
        draw = ImageDraw.Draw(img)
        is_light = spec.header_bar.theme == "xhs_cream"
        draw.rounded_rectangle(
            f_rect,
            radius=pill_h // 2,
            fill=(248, 244, 237, 228) if is_light else (20, 19, 18, 172),
            outline=(176, 152, 128, 86) if is_light else (255, 252, 245, 52),
            width=max(2, scale),
        )
        tx = pill_x + max(pad_x // 2, (pill_w - fw) // 2)
        ty = pill_y + pad_y
        draw.text(
            (tx, ty),
            foot_txt,
            font=font_foot,
            fill=(42, 36, 32, 240) if is_light else (246, 244, 240, 238),
        )

    # 3) 品牌角标 Logo
    if logo_file is not None:
        try:
            with Image.open(logo_file) as lg:
                lg_rgba = ImageOps.exif_transpose(lg).convert("RGBA")
                max_lw = int(min(w2, h2) * 0.15)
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
    theme: str = "clean_editorial",
    font_name: str = "Microsoft YaHei",
    header_active: bool = False,
    cache_dir: Path,
) -> Path | None:
    """渲染精致单分镜重点角标胶囊（柔影半透毛玻璃质感，全画幅 2x 透明 PNG）。"""
    if not (callout.enabled and callout.text.strip()):
        return None

    key_data = {
        "v": 8,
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
    palette = THEME_PALETTES.get(theme, THEME_PALETTES["clean_editorial"])

    base_unit = min(w2, h2)
    c_scale = float(callout.font_scale or 1.0)
    f_px = int(base_unit * 0.028 * c_scale)
    font = _load_font(font_name, f_px, weight=700, prefer_display=True)
    label = callout.text.strip()[:24]
    tw = _text_width(draw, label, font)
    pad_x = int(base_unit * 0.024 * min(1.2, max(0.8, c_scale)))
    pad_y = int(base_unit * 0.013 * min(1.2, max(0.8, c_scale)))
    dot_r = max(5, int(f_px * 0.16))
    dot_gap = max(8, int(f_px * 0.30))
    bw = pad_x * 2 + dot_r * 2 + dot_gap + tw
    bh = int(f_px * 1.30) + pad_y * 2

    if callout.x_pct is not None and callout.y_pct is not None:
        bx = max(20, min(w2 - bw - 20, int(w2 * float(callout.x_pct)) - bw // 2))
        by = max(20, min(h2 - bh - 20, int(h2 * float(callout.y_pct)) - bh // 2))
    else:
        margin_x = int(w2 * 0.055)
        top_y = int(h2 * (0.272 if header_active else 0.11))
        pos_kind = callout.position
        if pos_kind == "top_right":
            bx, by = w2 - margin_x - bw, top_y
        elif pos_kind == "bottom_left":
            bx, by = margin_x, int(h2 * 0.64)
        elif pos_kind == "center_top":
            bx, by = (w2 - bw) // 2, top_y
        else:
            bx, by = margin_x, top_y

    rect = (bx, by, bx + bw, by + bh)
    _composite_rounded_shadow(img, rect, radius=bh // 2, offset_y=8, blur_radius=18, color=(14, 12, 11, 98))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        rect,
        radius=bh // 2,
        fill=palette["pill_bg"],
        outline=palette.get("pill_border", palette["card_border"]),
        width=max(2, scale),
    )
    # 干净几何圆点徽标（规避字体缺字方框 □）
    cx = bx + pad_x + dot_r
    cy = by + bh // 2
    dot_col = palette.get("pill_dot", palette["pill_fg"])
    draw.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill=dot_col)
    draw.text((bx + pad_x + dot_r * 2 + dot_gap, by + pad_y), label, font=font, fill=palette["pill_fg"])

    final_img = img.resize((canvas.width, canvas.height), Image.Resampling.LANCZOS)
    final_img.save(out_png, format="PNG", optimize=True)
    return out_png


def _resolve_title_card_texts(
    scene: RemixScene,
    *,
    scene_index: int = 0,
    total_scenes: int = 0,
) -> tuple[str, str, str]:
    title_txt = (scene.visual.card_title or scene.callout.text or scene.label or "核心观点").strip()
    body_txt = (scene.visual.card_body or scene.narration.text or "").strip()
    kicker_raw = (scene.label or "").strip()
    if kicker_raw == title_txt:
        kicker_raw = ""
    if scene_index > 0 and total_scenes > 1:
        kicker_txt = f"{scene_index:02d} / {total_scenes:02d}" + (f" · {kicker_raw[:14]}" if kicker_raw else "")
    elif kicker_raw:
        kicker_txt = kicker_raw[:18]
    else:
        kicker_txt = "KEY INSIGHT"
    return title_txt, body_txt, kicker_txt


def _build_title_card_canvases(
    *,
    w2: int,
    h2: int,
    title_txt: str,
    body_txt: str,
    kicker_txt: str,
    theme: str,
    font_name: str,
    scene_index: int = 0,
    total_scenes: int = 0,
) -> tuple[Image.Image, Image.Image, Image.Image | None]:
    """在 2x 超采样画布构建分离的 3 层海报视觉资产：(bg_rgba, title_rgba, body_rgba | None)。"""
    palette = THEME_PALETTES.get(theme, THEME_PALETTES["clean_editorial"])
    is_light = bool(palette.get("poster_light"))

    bg_img = _render_poster_background(
        w2,
        h2,
        top_rgb=palette["poster_top"],
        bot_rgb=palette["poster_bot"],
        glow_rgb=palette["poster_glow"],
        light_mode=is_light,
    )
    measure_draw = ImageDraw.Draw(bg_img)

    base_unit = min(w2, h2)
    margin_x = int(w2 * 0.105)
    inner_w = w2 - margin_x * 2

    k_px = int(base_unit * 0.026)
    t_px = int(base_unit * 0.072)
    b_px = int(base_unit * 0.043)

    k_font = _load_font(font_name, k_px, weight=700, prefer_display=True)
    t_font = _load_font(font_name, t_px, weight=900, prefer_display=True)
    b_font = _load_font(font_name, b_px, weight=500, prefer_display=True)

    t_lines = _wrap_lines(measure_draw, title_txt, t_font, inner_w, max_lines=3)
    b_lines = _wrap_lines(measure_draw, body_txt, b_font, inner_w, max_lines=6) if body_txt else []

    kw = _text_width(measure_draw, kicker_txt, k_font)
    k_pad_x = int(base_unit * 0.028)
    k_pad_y = int(base_unit * 0.012)
    k_h = int(k_px * 1.28) + k_pad_y * 2
    k_w = min(inner_w, kw + k_pad_x * 2 + int(k_px * 0.7))

    t_lh = int(t_px * 1.28)
    b_lh = int(b_px * 1.54)
    gap_kt = int(base_unit * 0.042)
    gap_div = int(base_unit * 0.036)
    div_h = max(6, int(base_unit * 0.006))
    gap_db = int(base_unit * 0.038)

    total_block_h = k_h + gap_kt + len(t_lines) * t_lh
    if b_lines:
        total_block_h += gap_div + div_h + gap_db + len(b_lines) * b_lh

    safe_top = int(h2 * 0.14)
    safe_bot = int(h2 * 0.80)
    cur_y = max(safe_top, safe_top + (safe_bot - safe_top - total_block_h) // 2)

    # 背景层：微妙极细内嵌画框 + 底部章节进度指示条（经 alpha_composite 精准混色）
    frame_layer = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(frame_layer)
    frame_m = int(base_unit * 0.048)
    frame_col = (146, 118, 96, 46) if is_light else (255, 252, 245, 30)
    fdraw.rounded_rectangle(
        (frame_m, frame_m, w2 - frame_m, h2 - frame_m),
        radius=int(base_unit * 0.032),
        outline=frame_col,
        width=2,
    )
    if scene_index > 0 and total_scenes >= 2:
        bar_y = int(h2 * 0.855)
        bar_total_w = int(w2 * 0.44)
        seg_gap = max(8, int(base_unit * 0.010))
        seg_h = max(5, int(base_unit * 0.0055))
        seg_w = max(12, (bar_total_w - seg_gap * (total_scenes - 1)) // total_scenes)
        actual_total_w = seg_w * total_scenes + seg_gap * (total_scenes - 1)
        bar_x0 = (w2 - actual_total_w) // 2
        inactive_col = (146, 118, 96, 56) if is_light else (255, 252, 245, 44)
        for s_i in range(1, total_scenes + 1):
            sx = bar_x0 + (s_i - 1) * (seg_w + seg_gap)
            col = palette["accent"] if s_i == scene_index else (
                (palette["accent"][0], palette["accent"][1], palette["accent"][2], 140)
                if s_i < scene_index
                else inactive_col
            )
            fdraw.rounded_rectangle((sx, bar_y, sx + seg_w, bar_y + seg_h), radius=seg_h // 2, fill=col)
    bg_img = Image.alpha_composite(bg_img, frame_layer)

    # 主标题层（透明底）：章节 Kicker 胶囊 + 900 字重大字标题 + 主题强调短横线
    title_layer = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(title_layer)
    kx = (w2 - k_w) // 2
    k_pill_bg = (255, 253, 249, 214) if is_light else (255, 252, 245, 24)
    k_pill_bd = (176, 152, 128, 92) if is_light else (255, 252, 245, 52)
    tdraw.rounded_rectangle((kx, cur_y, kx + k_w, cur_y + k_h), radius=k_h // 2, fill=k_pill_bg, outline=k_pill_bd, width=2)
    dot_r = max(5, int(k_px * 0.16))
    dcx = kx + k_pad_x + dot_r
    dcy = cur_y + k_h // 2
    tdraw.ellipse((dcx - dot_r, dcy - dot_r, dcx + dot_r, dcy + dot_r), fill=palette["accent"])
    tdraw.text(
        (dcx + dot_r + int(k_px * 0.32), cur_y + k_pad_y),
        kicker_txt,
        font=k_font,
        fill=palette["poster_muted"] if not is_light else palette["sub_fg"],
    )
    cur_y += k_h + gap_kt

    for ln in t_lines:
        lw = _text_width(tdraw, ln, t_font)
        tx = (w2 - lw) // 2
        if is_light:
            tdraw.text((tx, cur_y), ln, font=t_font, fill=palette["poster_title"])
        else:
            _draw_soft_shadow_text(
                title_layer,
                (tx, cur_y),
                ln,
                font=t_font,
                fill=palette["poster_title"],
                shadow_alpha=120,
                shadow_offset=(0, 8),
                shadow_blur=20,
            )
            tdraw = ImageDraw.Draw(title_layer)
        cur_y += t_lh

    body_layer: Image.Image | None = None
    if b_lines:
        cur_y += gap_div
        div_w = int(base_unit * 0.088)
        dx0 = (w2 - div_w) // 2
        tdraw.rounded_rectangle((dx0, cur_y, dx0 + div_w, cur_y + div_h), radius=div_h // 2, fill=palette["accent"])
        cur_y += div_h + gap_db

        body_layer = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(body_layer)
        for ln in b_lines:
            lw = _text_width(bdraw, ln, b_font)
            bx = (w2 - lw) // 2
            bdraw.text((bx, cur_y), ln, font=b_font, fill=palette["poster_body"])
            cur_y += b_lh

    return bg_img, title_layer, body_layer


def render_title_card_layers(
    scene: RemixScene,
    canvas: CanvasSpec,
    *,
    theme: str = "clean_editorial",
    font_name: str = "Microsoft YaHei",
    cache_dir: Path,
    scene_index: int = 0,
    total_scenes: int = 0,
    raw_2x: bool = False,
) -> dict[str, Path | None]:
    """输出分层动态海报资产（bg / title / body），供 FFmpeg 实现错峰入场与微呼吸景深动效。"""
    title_txt, body_txt, kicker_txt = _resolve_title_card_texts(
        scene,
        scene_index=scene_index,
        total_scenes=total_scenes,
    )
    key_data = {
        "v": 8,
        "layered": True,
        "w": canvas.width,
        "h": canvas.height,
        "raw_2x": bool(raw_2x),
        "bg": canvas.bg_color,
        "theme": theme,
        "font": font_name,
        "t": title_txt,
        "b": body_txt,
        "k": kicker_txt,
        "idx": scene_index,
        "tot": total_scenes,
    }
    digest = _cache_digest(key_data)
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    bg_png = out_dir / f"tcard_{digest}_bg.png"
    title_png = out_dir / f"tcard_{digest}_title.png"
    body_png = out_dir / f"tcard_{digest}_body.png"
    has_body = bool(body_txt)

    if (
        bg_png.is_file()
        and bg_png.stat().st_size > 0
        and title_png.is_file()
        and title_png.stat().st_size > 0
        and (not has_body or (body_png.is_file() and body_png.stat().st_size > 0))
    ):
        return {"bg": bg_png, "title": title_png, "body": body_png if has_body else None}

    scale = 2
    w2, h2 = canvas.width * scale, canvas.height * scale
    bg_img, title_layer, body_layer = _build_title_card_canvases(
        w2=w2,
        h2=h2,
        title_txt=title_txt,
        body_txt=body_txt,
        kicker_txt=kicker_txt,
        theme=theme,
        font_name=font_name,
        scene_index=scene_index,
        total_scenes=total_scenes,
    )

    if raw_2x:
        bg_img.convert("RGB").save(bg_png, format="PNG")
    else:
        bg_img.convert("RGB").resize((canvas.width, canvas.height), Image.Resampling.LANCZOS).save(
            bg_png, format="PNG", optimize=True
        )
    title_layer.resize((canvas.width, canvas.height), Image.Resampling.LANCZOS).save(
        title_png, format="PNG", optimize=True
    )
    if body_layer is not None:
        body_layer.resize((canvas.width, canvas.height), Image.Resampling.LANCZOS).save(
            body_png, format="PNG", optimize=True
        )
        return {"bg": bg_png, "title": title_png, "body": body_png}
    return {"bg": bg_png, "title": title_png, "body": None}


def render_title_card_png(
    scene: RemixScene,
    canvas: CanvasSpec,
    *,
    theme: str = "clean_editorial",
    font_name: str = "Microsoft YaHei",
    cache_dir: Path,
    scene_index: int = 0,
    total_scenes: int = 0,
    raw_2x: bool = False,
) -> Path:
    """渲染合并单张杂志级现代金句/观点海报卡 PNG（供剪映草稿、静态预览或图文导出直接复用）。"""
    title_txt, body_txt, kicker_txt = _resolve_title_card_texts(
        scene,
        scene_index=scene_index,
        total_scenes=total_scenes,
    )
    key_data = {
        "v": 8,
        "w": canvas.width,
        "h": canvas.height,
        "raw_2x": bool(raw_2x),
        "bg": canvas.bg_color,
        "theme": theme,
        "font": font_name,
        "t": title_txt,
        "b": body_txt,
        "k": kicker_txt,
        "idx": scene_index,
        "tot": total_scenes,
    }
    out_dir = cache_dir / "overlays"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / f"tcard_{_cache_digest(key_data)}.png"
    if out_png.is_file() and out_png.stat().st_size > 0:
        return out_png

    scale = 2
    w2, h2 = canvas.width * scale, canvas.height * scale
    bg_img, title_layer, body_layer = _build_title_card_canvases(
        w2=w2,
        h2=h2,
        title_txt=title_txt,
        body_txt=body_txt,
        kicker_txt=kicker_txt,
        theme=theme,
        font_name=font_name,
        scene_index=scene_index,
        total_scenes=total_scenes,
    )
    merged = Image.alpha_composite(bg_img, title_layer)
    if body_layer is not None:
        merged = Image.alpha_composite(merged, body_layer)

    if raw_2x:
        merged.convert("RGB").save(out_png, format="PNG")
    else:
        final_img = merged.convert("RGB").resize((canvas.width, canvas.height), Image.Resampling.LANCZOS)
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
    """将纯净视频帧适配目标画幅并叠加 2x 现代杂志级封面排版（柔和暗角渐变 + 弥散柔影大字），输出高清 JPG。"""
    target_w, target_h = canvas.width, canvas.height
    with Image.open(base_image_path) as raw_img:
        src = ImageOps.exif_transpose(raw_img).convert("RGB")

    src_ratio = src.width / max(1, src.height)
    dst_ratio = target_w / max(1, target_h)
    if abs(src_ratio - dst_ratio) / max(dst_ratio, 0.01) <= 0.22:
        composed = ImageOps.fit(src, (target_w, target_h), method=Image.Resampling.LANCZOS)
    else:
        # 跨比例封面：深沉磨砂底图 + 悬浮圆角卡片 + 柔和阴影，与视频主体视觉语言完全统一
        bg = ImageOps.fit(src, (target_w, target_h), method=Image.Resampling.BILINEAR)
        bg = bg.filter(ImageFilter.GaussianBlur(radius=28)).convert("RGBA")
        dim = Image.new("RGBA", (target_w, target_h), (14, 13, 12, 96))
        bg = Image.alpha_composite(bg, dim)

        fg = src.copy()
        max_fw = int(target_w * 0.92)
        max_fh = int(target_h * 0.72)
        fg.thumbnail((max_fw, max_fh), Image.Resampling.LANCZOS)
        fx = (target_w - fg.width) // 2
        fy = (target_h - fg.height) // 2
        radius = max(16, int(min(target_w, target_h) * 0.026))
        _composite_rounded_shadow(
            bg,
            (fx, fy, fx + fg.width, fy + fg.height),
            radius=radius,
            offset_y=14,
            blur_radius=26,
            color=(10, 9, 8, 145),
        )
        mask = Image.new("L", fg.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, fg.width - 1, fg.height - 1), radius=radius, fill=255)
        fg_rgba = fg.convert("RGBA")
        fg_rgba.putalpha(mask)
        bg.alpha_composite(fg_rgba, dest=(fx, fy))
        rim = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        ImageDraw.Draw(rim).rounded_rectangle(
            (fx, fy, fx + fg.width - 1, fy + fg.height - 1),
            radius=radius,
            outline=(255, 252, 245, 58),
            width=2,
        )
        composed = Image.alpha_composite(bg, rim).convert("RGB")

    headline = (cover_spec.headline or "").strip()
    subheadline = (cover_spec.subheadline or "").strip()
    if headline or subheadline:
        scale = 2
        w2, h2 = target_w * scale, target_h * scale
        overlay = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
        palette = THEME_PALETTES.get(cover_spec.theme, THEME_PALETTES["clean_editorial"])
        scrim_rgb = palette.get("scrim_rgb", (14, 13, 12))

        # 电影感底部余弦平滑暗角托底
        _draw_gradient_scrim(overlay, int(h2 * 0.48), h2, max_alpha=210, rgb=scrim_rgb, direction="bottom")
        draw = ImageDraw.Draw(overlay)

        base_unit = min(w2, h2)
        h_px = int(base_unit * 0.074)
        s_px = int(base_unit * 0.036)
        h_font = _load_font(font_name, h_px, weight=900, prefer_display=True)
        s_font = _load_font(font_name, s_px, weight=700, prefer_display=True)
        max_tw = int(w2 * 0.84)
        h_lines = _wrap_lines(draw, headline, h_font, max_tw, max_lines=2)
        s_lines = _wrap_lines(draw, subheadline, s_font, max_tw, max_lines=1)

        s_pill_h = (int(s_px * 1.32) + int(base_unit * 0.022)) if s_lines else 0
        gap_sh = int(base_unit * 0.024) if (s_lines and h_lines) else 0
        total_txt_h = s_pill_h + gap_sh + len(h_lines) * int(h_px * 1.24)
        cur_y = h2 - int(h2 * 0.13) - total_txt_h

        # 副标题精巧小胶囊置于主大字上方，封面层级更干净利落
        if s_lines:
            ln = s_lines[0]
            lw = _text_width(draw, ln, s_font)
            px = int(base_unit * 0.030)
            py = int(base_unit * 0.011)
            pw = min(max_tw, lw + px * 2)
            ph = int(s_px * 1.26) + py * 2
            bx = (w2 - pw) // 2
            s_rect = (bx, cur_y, bx + pw, cur_y + ph)
            _composite_rounded_shadow(overlay, s_rect, radius=ph // 2, offset_y=8, blur_radius=18, color=(12, 10, 9, 108))
            draw = ImageDraw.Draw(overlay)
            pill_fill = palette["accent"] if cover_spec.theme in {"crimson_pop", "gold_dark"} else palette["pill_bg"]
            pill_txt = (22, 20, 18, 255) if cover_spec.theme == "gold_dark" else (
                (250, 247, 242, 255) if cover_spec.theme == "crimson_pop" else palette["pill_fg"]
            )
            draw.rounded_rectangle(s_rect, radius=ph // 2, fill=pill_fill)
            draw.text((bx + (pw - lw) // 2, cur_y + py), ln, font=s_font, fill=pill_txt)
            cur_y += ph + gap_sh

        for ln_idx, ln in enumerate(h_lines):
            lw = _text_width(draw, ln, h_font)
            fill_c = (
                palette["accent"]
                if (cover_spec.theme in {"gold_dark", "clean_editorial"} and ln_idx == len(h_lines) - 1 and len(h_lines) >= 2)
                else (250, 250, 248, 255)
            )
            _draw_soft_shadow_text(
                overlay,
                ((w2 - lw) // 2, cur_y),
                ln,
                font=h_font,
                fill=fill_c,
                shadow_alpha=200,
                shadow_offset=(0, 9),
                shadow_blur=22,
                stroke_width=max(2, int(h_px * 0.020)),
                stroke_fill=palette["stroke"],
            )
            cur_y += int(h_px * 1.24)

        overlay_down = overlay.resize((target_w, target_h), Image.Resampling.LANCZOS)
        composed = Image.alpha_composite(composed.convert("RGBA"), overlay_down).convert("RGB")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out_path, format="JPEG", quality=94, optimize=True)
    return out_path


def _hex_to_rgba(hex_rgb: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = (hex_rgb or "#FAFAF8").strip().lstrip("#")
    if len(h) < 6:
        h = "FAFAF8"
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), max(0, min(255, int(alpha))))
    except ValueError:
        return (250, 250, 248, max(0, min(255, int(alpha))))


def render_subtitle_overlay_concat(
    spec: RemixSpec,
    cue_items: list[dict[str, Any]],
    *,
    work_dir: Path,
    canvas_w: int,
    canvas_h: int,
    scale_ratio: float = 1.0,
    total_duration: float = 5.0,
) -> tuple[str, int] | None:
    """零 libass 依赖的 Pillow 2x 透明字幕轨生成器。

    当本机 FFmpeg 未编译 libass（例如 macOS imageio-ffmpeg 打包二进制或精简版 FFmpeg）时，
    将全部字幕条目渲染为紧凑横条 2x 超采样 RGBA PNG 序列并输出 FFmpeg concat 清单，
    仅需 1 路原生 overlay 即可实现与 ASS 一致的高清关键词高亮、柔雾底框与双语字幕。
    返回 (concat_filename, strip_y_px)；无有效字幕时返回 None。
    """
    from .subtitle import resolve_subtitle_style, split_keyword_runs

    sub = spec.subtitles
    if not sub.enabled or sub.mode == "none" or not cue_items:
        return None

    st = resolve_subtitle_style(sub)
    font_name = sub.font_name or "Microsoft YaHei"
    base_fs = int(sub.font_size or 48)
    fs_1x = max(20, int(round(base_fs * scale_ratio)))
    has_bi = any(bool(c.get("bilingual_text")) for c in cue_items)

    strip_w = max(2, int(math.ceil(canvas_w / 2.0) * 2))
    raw_strip_h = max(120, int(round(fs_1x * (4.4 if has_bi else 3.3))))
    strip_h = min(canvas_h, max(2, int(math.ceil(raw_strip_h / 2.0) * 2)))

    pos_x = max(32, min(canvas_w - 32, int(round(canvas_w * float(sub.x_pct if sub.x_pct is not None else 0.50)))))
    pos_y = max(28, min(canvas_h - 28, int(round(canvas_h * float(sub.y_pct if sub.y_pct is not None else 0.74)))))
    strip_y = max(0, min(canvas_h - strip_h, pos_y - strip_h // 2))

    scale = 2
    w2, h2 = strip_w * scale, strip_h * scale
    anchor_x2 = pos_x * scale
    anchor_y2 = (pos_y - strip_y) * scale

    pri_rgba = _hex_to_rgba(st["primary_hex"], 255)
    hi_rgba = _hex_to_rgba(st["highlight_hex"], 255)
    out_rgba = _hex_to_rgba(st.get("outline_hex") or "#141210", 232)
    bi_rgba = (221, 217, 208, 245)
    is_soft_box = sub.style_preset == "xhs_soft_box"
    box_alpha = int(round(max(0.42, min(0.92, float(sub.box_bg_alpha or 0.45))) * 255))
    box_hex = st.get("outline_hex") or "#221C18"
    if box_hex.upper() in {"#111827", "#000000", "#0F172A"}:
        box_hex = "#221C18"
    box_rgba = _hex_to_rgba(box_hex, box_alpha)
    stroke_w_2x = 0 if is_soft_box else max(2, int(round(float(st.get("outline_w", 2.4)) * scale_ratio * 1.45)))

    work_dir.mkdir(parents=True, exist_ok=True)
    blank_name = "sub_blank.png"
    blank_path = work_dir / blank_name
    Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0)).save(blank_path, format="PNG")

    rendered_cache: dict[tuple[str, str], str] = {}
    png_counter = 0
    max_line_w2 = int(w2 * 0.90)

    def _render_cue_png(main_txt: str, bi_txt: str) -> str:
        nonlocal png_counter
        ckey = (main_txt, bi_txt)
        if ckey in rendered_cache:
            return rendered_cache[ckey]
        png_counter += 1
        fname = f"sub_{png_counter:03d}.png"
        fpath = work_dir / fname

        img2 = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
        mdraw = ImageDraw.Draw(img2)

        runs = split_keyword_runs(main_txt, sub.highlight_keywords)
        cur_fs2 = int(round(fs_1x * scale))

        # 若单行文字较宽，平滑微调字号避免贴边裁切
        for _ in range(5):
            f_main = _load_font(font_name, cur_fs2, weight=800, prefer_display=True)
            f_hi = _load_font(font_name, int(round(cur_fs2 * 1.05)), weight=900, prefer_display=True)
            run_widths = [_text_width(mdraw, seg, f_hi if is_hi else f_main) for seg, is_hi in runs]
            tot_w = sum(run_widths)
            if tot_w <= max_line_w2 or cur_fs2 <= int(fs_1x * scale * 0.72):
                break
            cur_fs2 = max(24, int(cur_fs2 * 0.91))

        main_h = max(cur_fs2, _text_height(mdraw, main_txt, f_main))
        bi_fs2 = max(20, int(round(cur_fs2 * 0.66)))
        f_bi = _load_font(font_name, bi_fs2, weight=600, prefer_display=True) if bi_txt else None
        bi_w = _text_width(mdraw, bi_txt, f_bi) if (bi_txt and f_bi is not None) else 0
        bi_h = _text_height(mdraw, bi_txt, f_bi) if (bi_txt and f_bi is not None) else 0
        bi_gap = int(cur_fs2 * 0.24) if bi_txt else 0
        block_h = main_h + (bi_gap + bi_h if bi_txt else 0)

        top_y = max(12, min(h2 - block_h - 12, anchor_y2 - block_h // 2))
        block_w = max(tot_w, bi_w)

        if is_soft_box and block_w > 0:
            pad_x = int(cur_fs2 * 0.44)
            pad_y = int(cur_fs2 * 0.24)
            bx0 = max(16, min(w2 - block_w - pad_x * 2 - 16, anchor_x2 - block_w // 2 - pad_x))
            by0 = max(8, top_y - pad_y)
            bx1 = min(w2 - 16, bx0 + block_w + pad_x * 2)
            by1 = min(h2 - 8, top_y + block_h + pad_y)
            box_layer = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
            ImageDraw.Draw(box_layer).rounded_rectangle(
                (bx0, by0, bx1, by1),
                radius=max(14, int(cur_fs2 * 0.30)),
                fill=box_rgba,
            )
            img2 = Image.alpha_composite(img2, box_layer)

        cur_x = max(20, min(w2 - tot_w - 20, anchor_x2 - tot_w // 2))
        hi_lift = max(1, int(round(cur_fs2 * 0.03)))
        for (seg, is_hi), rw in zip(runs, run_widths):
            _draw_soft_shadow_text(
                img2,
                (cur_x, top_y - (hi_lift if is_hi else 0)),
                seg,
                font=f_hi if is_hi else f_main,
                fill=hi_rgba if is_hi else pri_rgba,
                shadow_alpha=0 if is_soft_box else 175,
                shadow_offset=(0, 5),
                shadow_blur=10,
                stroke_width=stroke_w_2x,
                stroke_fill=out_rgba if stroke_w_2x > 0 else None,
            )
            cur_x += rw

        if bi_txt and f_bi is not None:
            bi_x = max(20, min(w2 - bi_w - 20, anchor_x2 - bi_w // 2))
            bi_y = top_y + main_h + bi_gap
            _draw_soft_shadow_text(
                img2,
                (bi_x, bi_y),
                bi_txt,
                font=f_bi,
                fill=bi_rgba,
                shadow_alpha=0 if is_soft_box else 160,
                shadow_offset=(0, 4),
                shadow_blur=8,
                stroke_width=max(1, stroke_w_2x // 2) if stroke_w_2x > 0 else 0,
                stroke_fill=out_rgba if stroke_w_2x > 0 else None,
            )

        img2.resize((strip_w, strip_h), Image.Resampling.LANCZOS).save(fpath, format="PNG")
        rendered_cache[ckey] = fname
        return fname

    concat_lines: list[str] = ["ffconcat version 1.0"]
    cursor = 0.0
    for cue in cue_items:
        txt = str(cue.get("text") or "").strip()
        if not txt:
            continue
        st_s = max(cursor, float(cue.get("start") or 0.0))
        ed_s = max(st_s + 0.08, float(cue.get("end") or (st_s + 0.5)))
        if st_s - cursor >= 0.015:
            concat_lines.append(f"file '{blank_name}'")
            concat_lines.append(f"duration {st_s - cursor:.3f}")
        cue_fname = _render_cue_png(txt, str(cue.get("bilingual_text") or "").strip())
        concat_lines.append(f"file '{cue_fname}'")
        concat_lines.append(f"duration {ed_s - st_s:.3f}")
        cursor = ed_s

    if png_counter == 0:
        return None

    tail_dur = max(1.5, float(total_duration) - cursor + 1.5)
    concat_lines.append(f"file '{blank_name}'")
    concat_lines.append(f"duration {tail_dur:.3f}")
    # FFmpeg concat demuxer 规范要求末尾再写一行末帧 file 以确保前一条 duration 生效
    concat_lines.append(f"file '{blank_name}'")

    concat_name = "sub_concat.txt"
    (work_dir / concat_name).write_text("\n".join(concat_lines) + "\n", encoding="utf-8")
    return concat_name, strip_y
