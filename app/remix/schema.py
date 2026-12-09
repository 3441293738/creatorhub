"""RemixSpec v1 声明式蓝图契约、平台安全区标准常量、局部修片 RemixPatch 与品牌套件/配方模型。"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "3:4": (1080, 1440),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}

# 11 大社媒平台安全区常量（百分比，用于前端参考线、标题栏自动留白与 ASS 字幕防遮挡）
PLATFORM_SAFE_ZONES: dict[str, dict[str, Any]] = {
    "douyin": {
        "label": "抖音",
        "recommended_aspect": "9:16",
        "top_pct": 0.10,
        "bottom_pct": 0.22,
        "right_pct": 0.15,
        "max_duration_hint": "建议 15~90s（无硬限制）",
    },
    "xhs": {
        "label": "小红书",
        "recommended_aspect": "3:4",
        "top_pct": 0.09,
        "bottom_pct": 0.18,
        "right_pct": 0.12,
        "max_duration_hint": "视频建议 ≤120s；图文 ≤9 张",
    },
    "rednote": {
        "label": "海外小红书 (Rednote)",
        "recommended_aspect": "3:4",
        "top_pct": 0.09,
        "bottom_pct": 0.18,
        "right_pct": 0.12,
        "max_duration_hint": "视频建议 ≤120s；图文 ≤9 张",
    },
    "shipinhao": {
        "label": "视频号",
        "recommended_aspect": "9:16",
        "top_pct": 0.10,
        "bottom_pct": 0.20,
        "right_pct": 0.14,
        "max_duration_hint": "建议 ≤120s",
    },
    "kuaishou": {
        "label": "快手",
        "recommended_aspect": "9:16",
        "top_pct": 0.10,
        "bottom_pct": 0.22,
        "right_pct": 0.15,
        "max_duration_hint": "建议 ≤90s",
    },
    "tiktok": {
        "label": "TikTok",
        "recommended_aspect": "9:16",
        "top_pct": 0.11,
        "bottom_pct": 0.24,
        "right_pct": 0.16,
        "max_duration_hint": "建议 15~60s",
    },
    "youtube": {
        "label": "YouTube Shorts / 视频",
        "recommended_aspect": "9:16",
        "top_pct": 0.10,
        "bottom_pct": 0.22,
        "right_pct": 0.15,
        "max_duration_hint": "Shorts ≤60s（或 ≤180s）",
    },
    "instagram": {
        "label": "Instagram Reels",
        "recommended_aspect": "9:16",
        "top_pct": 0.12,
        "bottom_pct": 0.24,
        "right_pct": 0.15,
        "max_duration_hint": "Reels ≤90s",
    },
    "bilibili": {
        "label": "哔哩哔哩",
        "recommended_aspect": "16:9",
        "top_pct": 0.06,
        "bottom_pct": 0.10,
        "right_pct": 0.06,
        "max_duration_hint": "无硬限制",
    },
    "twitter": {
        "label": "X (Twitter)",
        "recommended_aspect": "16:9",
        "top_pct": 0.08,
        "bottom_pct": 0.14,
        "right_pct": 0.08,
        "max_duration_hint": "常规 ≤140s",
    },
    "facebook": {
        "label": "Facebook",
        "recommended_aspect": "9:16",
        "top_pct": 0.08,
        "bottom_pct": 0.14,
        "right_pct": 0.08,
        "max_duration_hint": "Reels ≤90s",
    },
    "generic": {
        "label": "通用画幅",
        "recommended_aspect": "9:16",
        "top_pct": 0.09,
        "bottom_pct": 0.20,
        "right_pct": 0.12,
        "max_duration_hint": "建议 15~120s",
    },
}

EditingStyleLiteral = Literal["full_polish", "highlight_cut", "deep_mashup"]
ThemeLiteral = Literal[
    "clean_editorial",
    "gold_dark",
    "crimson_pop",
    "xhs_cream",
    "cyber_cyan",
    "minimal_glass",
]

# 模块化二创剪辑深度策略注册表（可扩展新剪辑流派而无需改动底层编译器）
EDITING_STYLE_SPECS: dict[str, dict[str, Any]] = {
    "full_polish": {
        "id": "full_polish",
        "label": "全片顺剪",
        "badge": "保完整信息",
        "description": "保留原视频完整时间轴与叙事顺序，重点升级画幅包装、双语/高亮字幕与响度标准化。",
        "hook_first": False,
        "condense": False,
        "target_dur_range": (15, 600),
        "alternating_zoom": False,
        "insert_chapter_cards": False,
        "default_transition": "none",
    },
    "highlight_cut": {
        "id": "highlight_cut",
        "label": "高光重剪",
        "badge": "3秒钩子+双机位",
        "description": "自动提炼高潮镜头前置为前 3 秒钩子，删减冗余水词浓缩节奏，并交替微推镜景别切换。",
        "hook_first": True,
        "condense": True,
        "target_dur_range": (32, 75),
        "alternating_zoom": True,
        "insert_chapter_cards": False,
        "default_transition": "none",
    },
    "deep_mashup": {
        "id": "deep_mashup",
        "label": "深度混剪",
        "badge": "海报卡+干净硬切",
        "description": "高光浓缩 + 黄金钩子前置 + 自动穿插杂志级观点海报卡 + 干净硬切与清晰调色。",
        "hook_first": True,
        "condense": True,
        "target_dur_range": (35, 80),
        "alternating_zoom": True,
        "insert_chapter_cards": True,
        "default_transition": "none",
    },
}


def _clean_hex_color(value: str, fallback: str = "#141413") -> str:
    val = (value or "").strip()
    if not val:
        return fallback
    if not val.startswith("#"):
        val = "#" + val
    if not _HEX_COLOR_RE.match(val):
        raise ValueError(f"颜色值须为 #RRGGBB 十六进制格式: {value}")
    return val[:7].upper()


def _even_dim(value: int, *, low: int = 360, high: int = 3840) -> int:
    clamped = max(low, min(high, int(value)))
    return int(math.ceil(clamped / 2.0) * 2)


def _strip_ctrl(value: str) -> str:
    txt = (value or "").strip()
    return "".join(ch for ch in txt if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127))


class CanvasSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    aspect: Literal["9:16", "3:4", "4:5", "1:1", "16:9"] = "9:16"
    width: int = Field(default=1080, ge=360, le=3840)
    height: int = Field(default=1920, ge=360, le=3840)
    fps: int = Field(default=30, ge=15, le=60)
    fit_mode: Literal["blur_bg_card", "contain_pad", "center_crop"] = "blur_bg_card"
    quality_preset: Literal["balanced", "high"] = "high"
    show_progress_bar: bool = True
    bg_color: str = Field(default="#141413", max_length=12)
    bg_blur_sigma: float = Field(default=28.0, ge=0.0, le=80.0)
    safe_zone: str = Field(default="douyin", max_length=32)

    @field_validator("bg_color")
    @classmethod
    def validate_bg(cls, v: str) -> str:
        return _clean_hex_color(v, "#141413")

    @model_validator(mode="after")
    def normalize_even_dims(self):
        self.width = _even_dim(self.width)
        self.height = _even_dim(self.height)
        sz = (self.safe_zone or "douyin").strip().lower()
        self.safe_zone = sz if sz in PLATFORM_SAFE_ZONES else "generic"
        return self


class HeaderBarSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    title: str = Field(default="", max_length=120)
    subtitle: str = Field(default="", max_length=160)
    theme: ThemeLiteral = "clean_editorial"
    display_mode: Literal["always", "hook_only"] = "always"
    hook_duration_sec: float = Field(default=4.0, ge=1.5, le=15.0)
    animate_in: bool = True
    font_scale: float = Field(default=1.0, ge=0.55, le=1.8)
    x_pct: float = Field(default=0.50, ge=0.06, le=0.94)
    top_margin_pct: float = Field(default=0.09, ge=0.01, le=0.88)
    width_pct: float = Field(default=0.89, ge=0.32, le=0.96)

    @field_validator("title", "subtitle")
    @classmethod
    def clean_txt(cls, v: str) -> str:
        return _strip_ctrl(v)


class FooterBarSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    text: str = Field(default="", max_length=120)
    x_pct: float = Field(default=0.50, ge=0.06, le=0.94)
    bottom_margin_pct: float = Field(default=0.14, ge=0.01, le=0.90)
    font_scale: float = Field(default=1.0, ge=0.6, le=1.8)

    @field_validator("text")
    @classmethod
    def clean_txt(cls, v: str) -> str:
        return _strip_ctrl(v)


class WatermarkMaskSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x_pct: float = Field(default=0.72, ge=0.0, le=0.98)
    y_pct: float = Field(default=0.03, ge=0.0, le=0.98)
    w_pct: float = Field(default=0.24, ge=0.01, le=0.90)
    h_pct: float = Field(default=0.08, ge=0.01, le=0.50)
    mode: Literal["blur", "solid", "delogo"] = "blur"


class SceneVisualSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: Literal["video_clip", "image_slide", "title_card"] = "video_clip"
    source_path: str = Field(default="", max_length=1024)
    source_kind: str = Field(default="monitor", max_length=32)
    source_id: int | None = None
    start_sec: float = Field(default=0.0, ge=0.0, le=14400.0)
    end_sec: float = Field(default=5.0, ge=0.0, le=14400.0)
    snap_to_scene: bool = True
    speed: float = Field(default=1.0, ge=0.5, le=2.5)
    zoom_ratio: float = Field(default=1.0, ge=1.0, le=1.6)
    crop_x_bias: float = Field(default=0.0, ge=-1.0, le=1.0)
    crop_y_bias: float = Field(default=-0.12, ge=-0.6, le=0.6)
    ken_burns: Literal["none", "zoom_in", "zoom_out", "pan_lr"] = "none"
    color_preset: Literal["none", "clean_vivid", "warm_film", "cool_tech", "high_contrast"] = "none"
    mirror: bool = False
    card_title: str = Field(default="", max_length=120)
    card_body: str = Field(default="", max_length=400)
    shot_guide: str = Field(default="", max_length=240)
    gen_meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_path", "card_title", "card_body", "shot_guide")
    @classmethod
    def clean_str(cls, v: str) -> str:
        return _strip_ctrl(v)

    @model_validator(mode="after")
    def ensure_valid_span(self):
        if self.end_sec <= self.start_sec:
            self.end_sec = round(self.start_sec + 3.0, 2)
        return self


class SceneNarrationSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(default="", max_length=1200)
    bilingual_text: str = Field(default="", max_length=1200)
    language: str = Field(default="zh", max_length=24)
    voice: str = Field(default="", max_length=320)
    speed: float = Field(default=1.0, ge=0.6, le=1.8)
    pause_after_sec: float = Field(default=0.18, ge=0.0, le=3.0)
    cues: list[dict[str, Any]] = Field(default_factory=list, max_length=60)

    @field_validator("text", "bilingual_text", "language", "voice")
    @classmethod
    def clean_txt(cls, v: str) -> str:
        return _strip_ctrl(v)


class SceneCalloutSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    text: str = Field(default="", max_length=60)
    position: Literal["top_left", "top_right", "bottom_left", "center_top"] = "top_left"
    x_pct: float | None = Field(default=None, ge=0.03, le=0.97)
    y_pct: float | None = Field(default=None, ge=0.02, le=0.96)
    font_scale: float = Field(default=1.0, ge=0.6, le=1.8)

    @field_validator("text")
    @classmethod
    def clean_txt(cls, v: str) -> str:
        return _strip_ctrl(v)


class SceneTransitionSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["none", "fade", "wipeleft", "slideleft", "smoothleft"] = "none"
    duration_sec: float = Field(default=0.25, ge=0.0, le=1.2)


class RemixScene(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(default="sc_01", min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    label: str = Field(default="分镜片段", max_length=80)
    enabled: bool = True
    visual: SceneVisualSpec = Field(default_factory=SceneVisualSpec)
    audio_mode: Literal["original_keep", "tts_replace", "mute"] = "original_keep"
    audio_source_path: str = Field(default="", max_length=1024)
    original_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    narration: SceneNarrationSpec = Field(default_factory=SceneNarrationSpec)
    callout: SceneCalloutSpec = Field(default_factory=SceneCalloutSpec)
    transition_out: SceneTransitionSpec = Field(default_factory=SceneTransitionSpec)

    @field_validator("label")
    @classmethod
    def clean_lbl(cls, v: str) -> str:
        return _strip_ctrl(v) or "分镜片段"

    @field_validator("audio_source_path")
    @classmethod
    def clean_aud_src(cls, v: str) -> str:
        return _strip_ctrl(v)


class AudioGlobalSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bgm_path: str = Field(default="", max_length=1024)
    bgm_volume: float = Field(default=0.18, ge=0.0, le=1.0)
    bgm_ducking: bool = True
    bgm_duck_threshold: float = Field(default=0.03, ge=0.005, le=0.5)
    bgm_duck_ratio: float = Field(default=6.0, ge=1.5, le=20.0)
    loudnorm_lufs: float = Field(default=-14.0, ge=-24.0, le=-8.0)
    fade_in_sec: float = Field(default=0.35, ge=0.0, le=5.0)
    fade_out_sec: float = Field(default=0.65, ge=0.0, le=5.0)

    @field_validator("bgm_path")
    @classmethod
    def clean_bgm(cls, v: str) -> str:
        return _strip_ctrl(v)


class SubtitlesSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    mode: Literal["burn_ass", "none"] = "burn_ass"
    bilingual: bool = False
    style_preset: Literal[
        "douyin_bold_yellow",
        "clean_white_outline",
        "xhs_soft_box",
        "bilingual_cinema",
        "neon_cyan",
    ] = "douyin_bold_yellow"
    font_name: str = Field(default="Microsoft YaHei", max_length=120)
    font_size: int = Field(default=54, ge=24, le=120)
    primary_color: str = Field(default="#FAFAF8", max_length=12)
    highlight_color: str = Field(default="#ECC268", max_length=12)
    outline_color: str = Field(default="#141210", max_length=12)
    box_bg_alpha: float = Field(default=0.45, ge=0.0, le=1.0)
    x_pct: float = Field(default=0.50, ge=0.08, le=0.92)
    y_pct: float = Field(default=0.74, ge=0.05, le=0.95)
    max_chars_per_line: int = Field(default=14, ge=6, le=42)
    highlight_keywords: list[str] = Field(default_factory=list, max_length=30)
    erase_original: Literal["none", "delogo_blur", "frosted_bar"] = "none"
    erase_x_pct: float = Field(default=0.06, ge=0.0, le=0.92)
    erase_y_pct: float = Field(default=0.71, ge=0.02, le=0.95)
    erase_w_pct: float = Field(default=0.88, ge=0.06, le=1.0)
    erase_h_pct: float = Field(default=0.11, ge=0.03, le=0.65)

    @field_validator("primary_color")
    @classmethod
    def val_primary(cls, v: str) -> str:
        return _clean_hex_color(v, "#FAFAF8")

    @field_validator("highlight_color")
    @classmethod
    def val_highlight(cls, v: str) -> str:
        return _clean_hex_color(v, "#ECC268")

    @field_validator("outline_color")
    @classmethod
    def val_outline(cls, v: str) -> str:
        return _clean_hex_color(v, "#141210")

    @field_validator("highlight_keywords")
    @classmethod
    def clean_kws(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in items or []:
            kw = _strip_ctrl(str(item or ""))[:32]
            if kw and kw not in seen:
                seen.add(kw)
                out.append(kw)
        return out[:30]


class BrandAssetsSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    logo_path: str = Field(default="", max_length=1024)
    logo_corner: Literal["top_right", "top_left", "bottom_right", "bottom_left"] = "top_right"
    logo_opacity: float = Field(default=0.85, ge=0.1, le=1.0)
    intro_path: str = Field(default="", max_length=1024)
    outro_path: str = Field(default="", max_length=1024)

    @field_validator("logo_path", "intro_path", "outro_path")
    @classmethod
    def clean_p(cls, v: str) -> str:
        return _strip_ctrl(v)


class CoverSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: Literal["auto_frame", "custom_image", "none"] = "auto_frame"
    frame_sec: float = Field(default=1.2, ge=0.0, le=14400.0)
    custom_path: str = Field(default="", max_length=1024)
    headline: str = Field(default="", max_length=80)
    subheadline: str = Field(default="", max_length=100)
    theme: ThemeLiteral = "clean_editorial"

    @field_validator("custom_path", "headline", "subheadline")
    @classmethod
    def clean_str(cls, v: str) -> str:
        return _strip_ctrl(v)


class CarouselSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_slides: int = Field(default=6, ge=1, le=18)
    aspect: Literal["3:4", "1:1", "9:16"] = "3:4"
    theme: ThemeLiteral = "xhs_cream"


class VariantPolicySpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    speed_jitter_range: tuple[float, float] = (1.01, 1.05)
    color_jitter: bool = True
    per_account_headline: bool = False
    strip_metadata: bool = True
    auto_platform_aspect: bool = True
    subtle_crop_pct: float = Field(default=0.018, ge=0.0, le=0.08)

    @model_validator(mode="after")
    def normalize_speed_range(self):
        lo, hi = float(self.speed_jitter_range[0]), float(self.speed_jitter_range[1])
        lo = max(0.90, min(1.20, lo))
        hi = max(lo, min(1.25, hi))
        self.speed_jitter_range = (round(lo, 3), round(hi, 3))
        return self


class RemixSpec(BaseModel):
    """统一声明式视频二创蓝图（RemixSpec v1）。"""
    model_config = ConfigDict(extra="ignore")

    version: Literal[1] = 1
    project_title: str = Field(default="未命名视频二创工程", max_length=160)
    target_platform: str = Field(default="douyin", max_length=32)
    output_mode: Literal["video", "carousel"] = "video"
    recipe_id: str = Field(default="vertical_title_frame", max_length=64)
    brand_kit_id: str = Field(default="default", max_length=64)
    editing_style: EditingStyleLiteral = "highlight_cut"
    canvas: CanvasSpec = Field(default_factory=CanvasSpec)
    header_bar: HeaderBarSpec = Field(default_factory=HeaderBarSpec)
    footer_bar: FooterBarSpec = Field(default_factory=FooterBarSpec)
    watermark_masks: list[WatermarkMaskSpec] = Field(default_factory=list, max_length=8)
    timing_strategy: Literal["match_narration", "match_visual", "original_keep"] = "original_keep"
    scenes: list[RemixScene] = Field(default_factory=list, max_length=80)
    audio_global: AudioGlobalSpec = Field(default_factory=AudioGlobalSpec)
    subtitles: SubtitlesSpec = Field(default_factory=SubtitlesSpec)
    brand_assets: BrandAssetsSpec = Field(default_factory=BrandAssetsSpec)
    cover: CoverSpec = Field(default_factory=CoverSpec)
    carousel: CarouselSpec = Field(default_factory=CarouselSpec)
    variant_policy: VariantPolicySpec = Field(default_factory=VariantPolicySpec)

    @field_validator("project_title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        return _strip_ctrl(v) or "未命名视频二创工程"

    @model_validator(mode="after")
    def ensure_unique_scene_ids(self):
        pf = (self.target_platform or "douyin").strip().lower()
        self.target_platform = pf if pf in PLATFORM_SAFE_ZONES else "douyin"
        seen: set[str] = set()
        for idx, sc in enumerate(self.scenes, 1):
            base_id = re.sub(r"[^a-zA-Z0-9_-]", "", sc.id or "") or f"sc_{idx:02d}"
            cand = base_id
            suffix = 2
            while cand in seen:
                cand = f"{base_id}_{suffix}"
                suffix += 1
            sc.id = cand
            seen.add(cand)
        return self

    def compute_spec_hash(self) -> str:
        payload = json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ─────────────────── 品牌套件与配方定义 ───────────────────

class BrandKit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    matrix_group_name: str = Field(default="", max_length=80)
    header_theme: ThemeLiteral = "clean_editorial"
    subtitle_preset: Literal[
        "douyin_bold_yellow",
        "clean_white_outline",
        "xhs_soft_box",
        "bilingual_cinema",
        "neon_cyan",
    ] = "douyin_bold_yellow"
    bg_color: str = Field(default="#141413", max_length=12)
    primary_color: str = Field(default="#FAFAF8", max_length=12)
    highlight_color: str = Field(default="#ECC268", max_length=12)
    default_footer_text: str = Field(default="", max_length=120)
    logo_path: str = Field(default="", max_length=1024)
    logo_corner: Literal["top_right", "top_left", "bottom_right", "bottom_left"] = "top_right"
    intro_path: str = Field(default="", max_length=1024)
    outro_path: str = Field(default="", max_length=1024)
    default_voice: str = Field(default="", max_length=320)
    builtin: bool = False

    @field_validator("bg_color")
    @classmethod
    def val_bg(cls, v: str) -> str:
        return _clean_hex_color(v, "#141413")

    @field_validator("primary_color")
    @classmethod
    def val_pri(cls, v: str) -> str:
        return _clean_hex_color(v, "#FAFAF8")

    @field_validator("highlight_color")
    @classmethod
    def val_hi(cls, v: str) -> str:
        return _clean_hex_color(v, "#ECC268")


class RemixRecipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=60)
    badge: str = Field(default="", max_length=24)
    description: str = Field(default="", max_length=240)
    requires_ai: bool = False
    requires_tts: bool = False
    target_aspect: Literal["9:16", "3:4", "4:5", "1:1", "16:9"] = "9:16"
    fit_mode: Literal["blur_bg_card", "contain_pad", "center_crop"] = "blur_bg_card"
    timing_strategy: Literal["match_narration", "match_visual", "original_keep"] = "original_keep"
    editing_style: EditingStyleLiteral = "full_polish"
    audio_mode: Literal["original_keep", "tts_replace", "mute"] = "original_keep"
    header_enabled: bool = True
    header_theme: ThemeLiteral = "clean_editorial"
    footer_enabled: bool = False
    subtitle_preset: Literal[
        "douyin_bold_yellow",
        "clean_white_outline",
        "xhs_soft_box",
        "bilingual_cinema",
        "neon_cyan",
    ] = "douyin_bold_yellow"
    bilingual_subtitles: bool = False
    erase_original_subtitles: Literal["none", "delogo_blur", "frosted_bar"] = "none"
    target_language: str = Field(default="zh", max_length=24)
    color_preset: Literal["none", "clean_vivid", "warm_film", "cool_tech", "high_contrast"] = "none"
    director_prompt: str = Field(default="", max_length=2000)
    builtin: bool = False


# ─────────────────── 对话式局部修片协议 RemixPatch ───────────────────

_ALLOWED_SET_ROOTS = frozenset({
    "project_title",
    "target_platform",
    "output_mode",
    "editing_style",
    "timing_strategy",
    "canvas",
    "header_bar",
    "footer_bar",
    "watermark_masks",
    "audio_global",
    "subtitles",
    "brand_assets",
    "cover",
    "carousel",
    "variant_policy",
})


class RemixPatchOp(BaseModel):
    model_config = ConfigDict(extra="ignore")

    op: Literal["set", "update_scene", "reorder_scenes", "delete_scene", "add_scene"]
    path: str = Field(default="", max_length=120)
    value: Any = None
    scene_id: str = Field(default="", max_length=64)
    patch: dict[str, Any] = Field(default_factory=dict)
    order: list[str] = Field(default_factory=list, max_length=80)
    scene: dict[str, Any] | None = None
    after_scene_id: str = Field(default="", max_length=64)


class RemixPatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = Field(default="已完成局部修改预览", max_length=300)
    ops: list[RemixPatchOp] = Field(default_factory=list, max_length=15)


def _set_nested_value(target: dict[str, Any], dotted_path: str, value: Any) -> None:
    parts = [p.strip() for p in (dotted_path or "").split(".") if p.strip()]
    if not parts or len(parts) > 4:
        raise ValueError(f"不支持的修改路径: {dotted_path}")
    cur: Any = target
    for key in parts[:-1]:
        if isinstance(cur, list) and key.isdigit():
            idx = int(key)
            if 0 <= idx < len(cur):
                cur = cur[idx]
                continue
        if not isinstance(cur, dict) or key not in cur:
            raise ValueError(f"蓝图路径不存在: {dotted_path}")
        cur = cur[key]
    leaf = parts[-1]
    if isinstance(cur, dict):
        cur[leaf] = value
    else:
        raise ValueError(f"无法写入非对象节点: {dotted_path}")


def apply_remix_patch(spec: RemixSpec, patch: RemixPatch) -> RemixSpec:
    """将结构化 RemixPatch 安全应用到蓝图副本并通过 Pydantic 全量重校验。"""
    raw = spec.model_dump(mode="json")
    for item in patch.ops:
        if item.op == "set":
            root_key = (item.path or "").split(".", 1)[0].strip()
            if root_key not in _ALLOWED_SET_ROOTS:
                raise ValueError(f"不允许直接修改顶层字段: {root_key}")
            _set_nested_value(raw, item.path, item.value)
            if item.path == "canvas.aspect" and str(item.value) in ASPECT_DIMENSIONS:
                w, h = ASPECT_DIMENSIONS[str(item.value)]
                raw["canvas"]["width"] = w
                raw["canvas"]["height"] = h
        elif item.op == "update_scene":
            scenes = raw.get("scenes") or []
            target_sc = next((s for s in scenes if s.get("id") == item.scene_id), None)
            if target_sc is None and item.scene_id == "*" and scenes:
                for sc in scenes:
                    for k, v in (item.patch or {}).items():
                        _set_nested_value(sc, k, v)
            elif target_sc is not None:
                for k, v in (item.patch or {}).items():
                    if k == "id":
                        continue
                    _set_nested_value(target_sc, k, v)
        elif item.op == "reorder_scenes":
            scenes = raw.get("scenes") or []
            by_id = {s["id"]: s for s in scenes if isinstance(s, dict) and s.get("id")}
            reordered: list[dict[str, Any]] = []
            seen: set[str] = set()
            for sid in item.order or []:
                if sid in by_id and sid not in seen:
                    reordered.append(by_id[sid])
                    seen.add(sid)
            for s in scenes:
                sid = s.get("id")
                if sid and sid not in seen:
                    reordered.append(s)
                    seen.add(sid)
            raw["scenes"] = reordered
        elif item.op == "delete_scene":
            scenes = raw.get("scenes") or []
            if len(scenes) > 1:
                raw["scenes"] = [s for s in scenes if s.get("id") != item.scene_id]
        elif item.op == "add_scene" and isinstance(item.scene, dict):
            scenes = list(raw.get("scenes") or [])
            if len(scenes) < 80:
                new_sc = RemixScene.model_validate(item.scene).model_dump(mode="json")
                if item.after_scene_id:
                    idx = next((i for i, s in enumerate(scenes) if s.get("id") == item.after_scene_id), -1)
                    if idx >= 0:
                        scenes.insert(idx + 1, new_sc)
                    else:
                        scenes.append(new_sc)
                else:
                    scenes.append(new_sc)
                raw["scenes"] = scenes
    return RemixSpec.model_validate(raw)
