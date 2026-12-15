"""视频二创工坊持久化配置、密钥只写保护、内置配方与品牌套件、字体与剪映草稿目录探测及媒体路径白名单校验。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlmodel import select

from app import runtime as app_runtime
from app.agent.config import AgentSettings, get_settings as get_agent_channel_settings
from app.ai_copywriting import get_shared_channels_summary
from app.db import get_session
from app.models import (
    AppSetting,
    ContentRecord,
    ContentTranscript,
    FeedCollectionTask,
    FeedWork,
    KeywordCollectionContent,
    KeywordCollectionJob,
    MonitorTarget,
    RemixJob,
    RemixProject,
    ShareDownloadRecord,
)
from app.runtime_tools import find_ffmpeg
from app.transcript.config import (
    _enrich_channels_capabilities,
    _pick_best_llm_model,
    _validate_http_url,
    detect_system_proxy_url,
    get_transcript_settings,
    make_llm_connection,
    resolve_httpx_proxy_kwargs,
)

from .schema import (
    ASPECT_DIMENSIONS,
    EDITING_STYLE_SPECS,
    BrandAssetsSpec,
    BrandKit,
    CanvasSpec,
    CoverSpec,
    FooterBarSpec,
    HeaderBarSpec,
    PLATFORM_SAFE_ZONES,
    RemixRecipe,
    RemixScene,
    RemixSpec,
    SceneCalloutSpec,
    SceneNarrationSpec,
    SceneTransitionSpec,
    SceneVisualSpec,
    SubtitlesSpec,
    VariantPolicySpec,
)

REMIX_SETTINGS_KEY = "remix.settings.v1"
_settings_lock = threading.RLock()

VIDEO_EXTS = frozenset({".mp4", ".mov", ".webm", ".mkv", ".m4v", ".flv", ".avi"})
AUDIO_EXTS = frozenset({".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".flac"})
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"})
ALLOWED_MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS

BUILTIN_RECIPES: tuple[RemixRecipe, ...] = (
    RemixRecipe(
        id="vertical_title_frame",
        name="极简无框高质感",
        badge="大众默认",
        description="全屏通透画幅 + 无框渐变暗角大字标题 + 轻描边柔影字幕，去冗余贴纸与厚重方框，通吃全赛道。",
        requires_ai=False,
        requires_tts=False,
        target_aspect="9:16",
        fit_mode="blur_bg_card",
        timing_strategy="original_keep",
        audio_mode="original_keep",
        header_enabled=True,
        header_theme="clean_editorial",
        footer_enabled=False,
        subtitle_preset="douyin_bold_yellow",
        bilingual_subtitles=False,
        target_language="zh",
        color_preset="clean_vivid",
        director_prompt="提炼高点击率顶部大标题与黄金前 3 秒开篇画面，保留原声节奏并强化重点词字幕高亮。",
        builtin=True,
    ),
    RemixRecipe(
        id="clean_caption_reframe",
        name="纯净全屏高光字幕",
        badge="免API极速",
        description="保留原片人声并标准化至 -14 LUFS 响度，无顶底栏遮挡，仅烧录极简精致动态字幕。",
        requires_ai=False,
        requires_tts=False,
        target_aspect="9:16",
        fit_mode="center_crop",
        timing_strategy="original_keep",
        editing_style="highlight_cut",
        audio_mode="original_keep",
        header_enabled=False,
        header_theme="clean_editorial",
        footer_enabled=False,
        subtitle_preset="clean_white_outline",
        bilingual_subtitles=False,
        target_language="zh",
        color_preset="clean_vivid",
        director_prompt="挑选信息密度最高的核心片段排序，把最具冲击力的结论拉到前 3 秒。",
        builtin=True,
    ),
    RemixRecipe(
        id="ai_narration_remix",
        name="AI 解说口播重制",
        badge="深度二创",
        description="AI 导演重写去重口播稿与黄金钩子，无框质感排版 + 杂志级观点海报卡 + TTS 配音对轨与 BGM 闪避混音。",
        requires_ai=True,
        requires_tts=True,
        target_aspect="9:16",
        fit_mode="blur_bg_card",
        timing_strategy="match_narration",
        editing_style="deep_mashup",
        audio_mode="tts_replace",
        header_enabled=True,
        header_theme="clean_editorial",
        footer_enabled=False,
        subtitle_preset="douyin_bold_yellow",
        bilingual_subtitles=False,
        erase_original_subtitles="none",
        target_language="zh",
        color_preset="clean_vivid",
        director_prompt="将原素材核心观点深度改写为节奏紧凑、口语化、无洗稿痕迹的全新第一/第三人称解说词，首句必须抓人。",
        builtin=True,
    ),
    RemixRecipe(
        id="global_dubbing",
        name="11平台出海译制",
        badge="TikTok/Shorts",
        description="AI 按原镜头时长等长翻译地道外语口播，外语 TTS 精准对轨原画面并烧录双语电影感字幕。",
        requires_ai=True,
        requires_tts=True,
        target_aspect="9:16",
        fit_mode="blur_bg_card",
        timing_strategy="match_visual",
        audio_mode="tts_replace",
        header_enabled=True,
        header_theme="cyber_cyan",
        footer_enabled=False,
        subtitle_preset="bilingual_cinema",
        bilingual_subtitles=True,
        erase_original_subtitles="none",
        target_language="en",
        color_preset="clean_vivid",
        director_prompt="将每段台词地道译制为目标语种（默认英文），严格控制发音音节长度与原镜头时长相近，同时保留原文作为双语副字幕。",
        builtin=True,
    ),
    RemixRecipe(
        id="xhs_aesthetic_frame",
        name="小红书 3:4 种草卡",
        badge="小红书专属",
        description="3:4 黄金笔记画幅 + 奶油暖调柔影杂志标题 + 柔和半透明字幕底框，天然契合种草干货调性。",
        requires_ai=False,
        requires_tts=False,
        target_aspect="3:4",
        fit_mode="blur_bg_card",
        timing_strategy="original_keep",
        audio_mode="original_keep",
        header_enabled=True,
        header_theme="xhs_cream",
        footer_enabled=False,
        subtitle_preset="xhs_soft_box",
        bilingual_subtitles=False,
        target_language="zh",
        color_preset="warm_film",
        director_prompt="采用小红书真诚分享种草语气提炼标题与干货步骤，突出实用收藏价值。",
        builtin=True,
    ),
    RemixRecipe(
        id="matrix_variant_pack",
        name="矩阵多号一源多变",
        badge="防重分发",
        description="微变速扰动 + 轻微安全裁切 + 色彩微调 + 元数据清洗，支持在矩阵群发时按账号自动派生独立成片。",
        requires_ai=False,
        requires_tts=False,
        target_aspect="9:16",
        fit_mode="center_crop",
        timing_strategy="original_keep",
        editing_style="highlight_cut",
        audio_mode="original_keep",
        header_enabled=True,
        header_theme="clean_editorial",
        footer_enabled=False,
        subtitle_preset="clean_white_outline",
        bilingual_subtitles=False,
        target_language="zh",
        color_preset="clean_vivid",
        director_prompt="生成适合多账号矩阵分发的通用高完播结构。",
        builtin=True,
    ),
)

BUILTIN_RECIPE_IDS = frozenset(r.id for r in BUILTIN_RECIPES)

BUILTIN_BRAND_KITS: tuple[BrandKit, ...] = (
    BrandKit(
        id="default",
        name="原片白金（大众默认）",
        description="电影感无框暖暗角 + 象牙白粗体 + 柔和香槟金重点词，耐看高级不抢画面，通吃全赛道。",
        header_theme="clean_editorial",
        subtitle_preset="douyin_bold_yellow",
        bg_color="#141413",
        primary_color="#FAFAF8",
        highlight_color="#ECC268",
        default_footer_text="",
        builtin=True,
    ),
    BrandKit(
        id="crimson_viral",
        name="朱砂燃点（爆款观点）",
        description="低饱和漆红小徽标 + 宣纸白无框大字，告别廉价荧光粉，适合测评、避坑与热点拆解。",
        header_theme="crimson_pop",
        subtitle_preset="douyin_bold_yellow",
        bg_color="#171314",
        primary_color="#FAF7F2",
        highlight_color="#E57A66",
        default_footer_text="",
        builtin=True,
    ),
    BrandKit(
        id="xhs_warm",
        name="燕麦奶霜（杂志美学）",
        description="温润燕麦纸卡 + 陶土红点缀与暖棕柔框，适合生活方式、好物分享、美学与教程笔记。",
        header_theme="xhs_cream",
        subtitle_preset="xhs_soft_box",
        bg_color="#2A2420",
        primary_color="#FAF7F2",
        highlight_color="#DF9A6E",
        default_footer_text="",
        builtin=True,
    ),
    BrandKit(
        id="tech_cyber",
        name="雾蓝深空（科技财经）",
        description="莫兰迪雾蓝微光 + 深灰通透毛玻璃，适合 AI 数码、商业资讯与海外频道。",
        header_theme="cyber_cyan",
        subtitle_preset="bilingual_cinema",
        bg_color="#11161F",
        primary_color="#F3F6FA",
        highlight_color="#7EB4D6",
        default_footer_text="",
        builtin=True,
    ),
)

BUILTIN_BRAND_KIT_IDS = frozenset(k.id for k in BUILTIN_BRAND_KITS)


class BgmAssetItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    path: str = Field(min_length=1, max_length=1024)
    mood: str = Field(default="通用", max_length=40)


class CustomVoiceItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    voice_uri: str = Field(min_length=1, max_length=320)
    provider: str = Field(default="siliconflow", max_length=40)
    ref_audio_path: str = Field(default="", max_length=1024)
    prompt_text: str = Field(default="", max_length=400)
    created_at: str = Field(default="", max_length=40)


MediaGenProviderLiteral = Literal[
    "volcengine_jimeng",
    "volcengine_ark",
    "kling",
    "minimax_h3",
    "openai_compatible",
]


MEDIAGEN_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "volcengine_jimeng": {
        "provider_type": "volcengine_jimeng",
        "label": "即梦 AI 视觉官方 (AK/SK)",
        "badge": "官方直连 · 720P/1080P",
        "description": "火山引擎智能视觉即梦 AI 官方接口（visual.volcengineapi.com，AK/SK V4 签名），支持即梦 3.0 720P / 1080P / Pro 视频与即梦 3.0 生图。",
        "default_base_url": "https://visual.volcengineapi.com",
        "alt_base_urls": ["https://visual.volcengineapi.com"],
        "auth_mode": "volc_v4",
        "video_models": [
            {"id": "jimeng_t2v_v30", "label": "即梦 3.0 720P（最省 · 文生/图生自动适配）"},
            {"id": "jimeng_t2v_v30_1080p", "label": "即梦 3.0 1080P（高清 · 文生/图生自动适配）"},
            {"id": "jimeng_ti2v_v30_pro", "label": "即梦 3.0 Pro 1080P（旗舰文图生视频）"},
            {"id": "jimeng_i2v_first_v30", "label": "即梦 3.0 720P 首帧图生视频"},
            {"id": "jimeng_i2v_first_tail_v30", "label": "即梦 3.0 720P 首尾帧图生视频"},
        ],
        "image_models": [
            {"id": "jimeng_t2i_v30", "label": "即梦 3.0 文生图 (jimeng_t2i_v30)"},
            {"id": "jimeng_high_aes_general_v30l_zt2i", "label": "即梦 3.0 通用美学文生图"},
        ],
        "resolutions": ["720P", "1080P"],
        "durations": [5, 10],
        "supports_audio": False,
        "supports_last_frame": True,
        "supports_multimodal_ref": False,
    },
    "minimax_h3": {
        "provider_type": "minimax_h3",
        "label": "MiniMax 海螺视频 H3",
        "badge": "音画同构 · 12素材参考",
        "description": "MiniMax 官方海螺 H3（支持文生/首尾帧/多模态参考与原生音效）及 Hailuo 2.3/02、image-01 生图。",
        "default_base_url": "https://api.minimaxi.com",
        "alt_base_urls": ["https://api.minimaxi.com", "https://api.minimax.io", "https://api.minimax.chat"],
        "auth_mode": "bearer",
        "video_models": [
            {"id": "MiniMax-H3", "label": "MiniMax-H3（旗舰 · 768P/2K · 音画同构）"},
            {"id": "MiniMax-H3-Highspeed", "label": "MiniMax-H3-Highspeed（极速版）"},
            {"id": "MiniMax-H3-Lite", "label": "MiniMax-H3-Lite（高性价比轻量）"},
            {"id": "MiniMax-Hailuo-2.3", "label": "MiniMax-Hailuo-2.3（v1 经典高画质）"},
            {"id": "MiniMax-Hailuo-02", "label": "MiniMax-Hailuo-02（v1 稳定版）"},
        ],
        "image_models": [
            {"id": "image-01", "label": "MiniMax image-01（支持主体参考）"},
            {"id": "image-01-live", "label": "MiniMax image-01-live"},
        ],
        "resolutions": ["768P", "2K", "1080P"],
        "durations": [5, 6, 8, 10, 12, 15],
        "supports_audio": True,
        "supports_last_frame": True,
        "supports_multimodal_ref": True,
    },
    "volcengine_ark": {
        "provider_type": "volcengine_ark",
        "label": "即梦 / 火山方舟 Seedance",
        "badge": "中文指令极强 · 音画同步",
        "description": "字节火山方舟 Ark 官方接口（Seedance 2.5 / 2.0 视频与 Seedream 生图），支持首尾帧与多图参考。",
        "default_base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "alt_base_urls": ["https://ark.cn-beijing.volces.com/api/v3", "https://ark.ap-southeast.bytepluses.com/api/v3"],
        "auth_mode": "bearer",
        "video_models": [
            {"id": "doubao-seedance-2-0-260128", "label": "Seedance 2.0（旗舰 · 支持音画同步）"},
            {"id": "doubao-seedance-2-0-fast-260128", "label": "Seedance 2.0 Fast（极速出片）"},
            {"id": "doubao-seedance-2-5-260628", "label": "Seedance 2.5（长镜头升级版）"},
            {"id": "doubao-seedance-1-5-pro-251215", "label": "Seedance 1.5 Pro"},
            {"id": "doubao-seedance-1-0-pro-250528", "label": "Seedance 1.0 Pro"},
        ],
        "image_models": [
            {"id": "doubao-seedream-4-5-251128", "label": "Seedream 4.5（即梦级中文排版/生图）"},
            {"id": "doubao-seedream-3-0-t2i-250415", "label": "Seedream 3.0"},
        ],
        "resolutions": ["720p", "1080p", "480p"],
        "durations": [4, 5, 8, 10, 12, 15],
        "supports_audio": True,
        "supports_last_frame": True,
        "supports_multimodal_ref": True,
    },
    "kling": {
        "provider_type": "kling",
        "label": "可灵 Kling AI 官方",
        "badge": "大片运镜 · 物理一致",
        "description": "快手可灵官方开放平台（自动用 AK/SK 签发 HS256 JWT，也兼容单 Bearer 中转），擅长大运镜与首尾帧衔接。",
        "default_base_url": "https://api-beijing.klingai.com",
        "alt_base_urls": ["https://api-beijing.klingai.com", "https://api.klingai.com"],
        "auth_mode": "ak_sk_jwt",
        "video_models": [
            {"id": "kling-v3", "label": "Kling v3（最新旗舰 · 音画升级）"},
            {"id": "kling-v2-6", "label": "Kling v2.6（原生音效与高动态）"},
            {"id": "kling-v2-5-turbo", "label": "Kling v2.5 Turbo（高性价比快出）"},
            {"id": "kling-v2-1-master", "label": "Kling v2.1 Master（电影质感）"},
            {"id": "kling-v1-6", "label": "Kling v1.6（稳定经典）"},
        ],
        "image_models": [
            {"id": "kling-v2", "label": "Kling Image v2"},
            {"id": "kling-v1-5", "label": "Kling Image v1.5"},
        ],
        "resolutions": ["pro", "std"],
        "durations": [5, 10],
        "supports_audio": True,
        "supports_last_frame": True,
        "supports_multimodal_ref": False,
    },
    "openai_compatible": {
        "provider_type": "openai_compatible",
        "label": "聚合中转 / 兼容 API 网关",
        "badge": "一 Key 通调全模型",
        "description": "兼容 New-API / DMXAPI / AiHubMix / ToAPIs / OpenAI Videos 等聚合中转，一个 Key 调即梦、可灵、H3、Sora、Veo、Wan。",
        "default_base_url": "https://api.openai.com/v1",
        "alt_base_urls": [],
        "auth_mode": "bearer",
        "video_models": [
            {"id": "MiniMax-H3", "label": "MiniMax-H3（中转）"},
            {"id": "doubao-seedance-2-0-260128", "label": "Seedance 2.0（即梦中转）"},
            {"id": "kling-v3", "label": "Kling v3（可灵中转）"},
            {"id": "sora-2", "label": "Sora 2（中转）"},
            {"id": "veo-3", "label": "Veo 3（中转）"},
            {"id": "wan2.6-t2v", "label": "通义万相 Wan 2.6（中转）"},
        ],
        "image_models": [
            {"id": "gpt-image-1", "label": "gpt-image-1"},
            {"id": "doubao-seedream-4-5-251128", "label": "Seedream 4.5（中转）"},
            {"id": "flux-kontext-pro", "label": "Flux Kontext Pro（中转）"},
        ],
        "resolutions": ["1080p", "720p", "2K"],
        "durations": [4, 5, 6, 8, 10, 15],
        "supports_audio": True,
        "supports_last_frame": True,
        "supports_multimodal_ref": True,
    },
}


class MediaGenChannel(BaseModel):
    """AI 生图 / 生视频外部 API 渠道配置（即梦 / 可灵 / MiniMax H3 / 聚合中转）。"""
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    enabled: bool = True
    provider_type: MediaGenProviderLiteral = "minimax_h3"
    capabilities: list[Literal["video", "image"]] = Field(default_factory=lambda: ["video", "image"])
    base_url: str = Field(default="", max_length=500)
    api_key: str = Field(default="", max_length=4096)
    secret_key: str = Field(default="", max_length=4096)  # 可灵 SecretKey（可选）
    default_video_model: str = Field(default="", max_length=160)
    default_image_model: str = Field(default="", max_length=160)
    api_variant: str = Field(default="auto", max_length=48)  # auto | v2 | v1 | videos_generations | openai_videos | custom
    submit_path: str = Field(default="", max_length=240)
    poll_path: str = Field(default="", max_length=240)
    proxy_mode: Literal["direct", "system", "custom"] = "direct"
    proxy_url: str = Field(default="", max_length=500)
    timeout_seconds: int = Field(default=360, ge=30, le=1200)
    default_resolution: str = Field(default="", max_length=32)
    default_duration: int = Field(default=5, ge=2, le=30)
    default_generate_audio: bool = False

    @field_validator(
        "name",
        "default_video_model",
        "default_image_model",
        "api_variant",
        "submit_path",
        "poll_path",
        "default_resolution",
    )
    @classmethod
    def clean_txt(cls, value: str) -> str:
        val = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in val):
            raise ValueError("AI 生图/生视频渠道配置包含非法控制字符")
        return val

    @field_validator("api_key", "secret_key")
    @classmethod
    def clean_keys(cls, value: str) -> str:
        val = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in val):
            raise ValueError("AI 生图/生视频 API 密钥包含非法控制字符")
        return val

    @field_validator("base_url")
    @classmethod
    def clean_base(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=False, label="AI 视频/图像接口地址")

    @field_validator("proxy_url")
    @classmethod
    def clean_proxy(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=True, label="AI 视频/图像代理地址")

    @model_validator(mode="after")
    def fill_defaults(self):
        preset = MEDIAGEN_PROVIDER_PRESETS.get(self.provider_type) or {}
        if not self.base_url:
            self.base_url = str(preset.get("default_base_url") or "")
        if not self.capabilities:
            self.capabilities = ["video", "image"]
        if not self.default_video_model:
            v_models = preset.get("video_models") or []
            if v_models:
                self.default_video_model = str(v_models[0]["id"])
        if not self.default_image_model:
            i_models = preset.get("image_models") or []
            if i_models:
                self.default_image_model = str(i_models[0]["id"])
        if self.proxy_mode == "custom" and not self.proxy_url:
            raise ValueError(f"渠道「{self.name}」选择自定义代理时请填写代理地址")
        return self


class MediaGenChannelUpdate(MediaGenChannel):
    clear_api_key: bool = False
    clear_secret_key: bool = False


class RemixSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # ── TTS 多渠道语音合成配置 ──
    tts_enabled: bool = False
    tts_provider: Literal[
        "openai_compatible",
        "siliconflow",
        "minimax",
        "volcengine",
        "elevenlabs",
        "local_sidecar",
    ] = "siliconflow"
    tts_source: Literal["custom", "channel", "transcript"] = "custom"
    tts_channel_id: str = Field(default="", max_length=64)
    tts_base_url: str = Field(default="https://api.siliconflow.cn/v1", max_length=500)
    tts_api_key: str = Field(default="", max_length=4096)
    tts_api_path_mode: Literal["auto", "exact"] = "auto"
    tts_model: str = Field(default="FunAudioLLM/CosyVoice2-0.5B", max_length=160)
    tts_default_voice: str = Field(default="FunAudioLLM/CosyVoice2-0.5B:alex", max_length=320)
    tts_speed: float = Field(default=1.0, ge=0.6, le=1.8)
    tts_app_id: str = Field(default="", max_length=128)     # 火山豆包 AppID 或 MiniMax GroupID
    tts_proxy_mode: Literal["direct", "system", "custom"] = "direct"
    tts_proxy_url: str = Field(default="", max_length=500)
    tts_timeout_seconds: int = Field(default=60, ge=10, le=300)

    # ── AI 导演与视觉多模态路由（默认复用 app/agent/config.py 激活共享渠道） ──
    director_enabled: bool = True
    director_channel_id: str = Field(default="", max_length=64)
    director_model: str = Field(default="", max_length=160)
    vlm_channel_id: str = Field(default="", max_length=64)
    vlm_model: str = Field(default="", max_length=160)
    director_timeout_seconds: int = Field(default=90, ge=15, le=300)

    # ── 本地渲染引擎与存储配置 ──
    output_dir: str = Field(default="media/remix", max_length=500)
    cache_dir: str = Field(default="media/remix/.cache", max_length=500)
    hw_accel: Literal["auto", "nvenc", "qsv", "amf", "cpu"] = "auto"
    max_concurrent_renders: int = Field(default=1, ge=1, le=2)
    render_timeout_seconds: int = Field(default=600, ge=60, le=3600)
    min_free_disk_mb: int = Field(default=512, ge=128, le=65536)
    jianying_drafts_dir: str = Field(default="", max_length=500)

    # ── AI 生图 / 生视频多渠道配置（即梦 / 可灵 / MiniMax H3 / 聚合中转） ──
    mediagen_channels: list[MediaGenChannel] = Field(default_factory=list, max_length=20)
    mediagen_default_video_channel_id: str = Field(default="", max_length=64)
    mediagen_default_image_channel_id: str = Field(default="", max_length=64)

    # ── 自定义配方、品牌套件、复刻音色与本地素材库 ──
    custom_recipes: list[RemixRecipe] = Field(default_factory=list, max_length=30)
    brand_kits: list[BrandKit] = Field(default_factory=list, max_length=20)
    custom_voices: list[CustomVoiceItem] = Field(default_factory=list, max_length=30)
    bgm_library: list[BgmAssetItem] = Field(default_factory=list, max_length=50)
    broll_dirs: list[str] = Field(default_factory=list, max_length=20)

    @field_validator(
        "tts_channel_id",
        "tts_model",
        "tts_default_voice",
        "tts_app_id",
        "director_channel_id",
        "director_model",
        "vlm_channel_id",
        "vlm_model",
        "mediagen_default_video_channel_id",
        "mediagen_default_image_channel_id",
        "output_dir",
        "cache_dir",
        "jianying_drafts_dir",
    )
    @classmethod
    def clean_str_field(cls, value: str) -> str:
        val = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in val):
            raise ValueError("配置项包含非法控制字符")
        return val

    @field_validator("tts_api_key")
    @classmethod
    def clean_secret(cls, value: str) -> str:
        val = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in val):
            raise ValueError("TTS API Key 包含非法控制字符，请重新粘贴")
        return val

    @field_validator("tts_base_url")
    @classmethod
    def clean_tts_base(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=False, label="TTS 接口地址")

    @field_validator("tts_proxy_url")
    @classmethod
    def clean_tts_proxy(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=True, label="TTS 代理地址")

    @field_validator("custom_recipes")
    @classmethod
    def validate_custom_recipes(cls, items: list[RemixRecipe]) -> list[RemixRecipe]:
        seen: set[str] = set()
        out: list[RemixRecipe] = []
        for item in items or []:
            if item.id in BUILTIN_RECIPE_IDS:
                raise ValueError(f"自定义配方 ID 不能与内置配方冲突: {item.id}")
            if item.id in seen:
                raise ValueError(f"自定义配方 ID 重复: {item.id}")
            seen.add(item.id)
            out.append(item.model_copy(update={"builtin": False}))
        return out[:30]

    @field_validator("brand_kits")
    @classmethod
    def validate_brand_kits(cls, items: list[BrandKit]) -> list[BrandKit]:
        seen: set[str] = set()
        out: list[BrandKit] = []
        for item in items or []:
            if item.id in BUILTIN_BRAND_KIT_IDS:
                continue
            if item.id in seen:
                raise ValueError(f"品牌套件 ID 重复: {item.id}")
            seen.add(item.id)
            out.append(item.model_copy(update={"builtin": False}))
        return out[:20]

    @model_validator(mode="after")
    def validate_combinations(self):
        if self.tts_proxy_mode == "custom" and not self.tts_proxy_url:
            raise ValueError("选择自定义代理时，请填写代理地址（如 http://127.0.0.1:7890）")
        if not self.output_dir:
            self.output_dir = "media/remix"
        if not self.cache_dir:
            base_out = self.output_dir.rstrip("/\\")
            self.cache_dir = f"{base_out}/.cache"
        return self


class RemixSettingsUpdate(RemixSettings):
    clear_tts_api_key: bool = False
    mediagen_channels: list[MediaGenChannelUpdate] | None = None


def get_remix_settings() -> RemixSettings:
    with get_session() as session:
        row = session.get(AppSetting, REMIX_SETTINGS_KEY)
        if row and row.value:
            try:
                return RemixSettings.model_validate_json(row.value)
            except Exception:
                pass
    return RemixSettings()


def all_recipes(cfg: RemixSettings | None = None) -> list[RemixRecipe]:
    cfg = cfg or get_remix_settings()
    return [*BUILTIN_RECIPES, *cfg.custom_recipes]


def find_recipe(recipe_id: str | None, cfg: RemixSettings | None = None) -> RemixRecipe:
    cfg = cfg or get_remix_settings()
    target = (recipe_id or "").strip()
    for item in all_recipes(cfg):
        if item.id == target:
            return item
    return BUILTIN_RECIPES[0]


def all_brand_kits(cfg: RemixSettings | None = None) -> list[BrandKit]:
    cfg = cfg or get_remix_settings()
    return [*BUILTIN_BRAND_KITS, *cfg.brand_kits]


def find_brand_kit(kit_id: str | None, cfg: RemixSettings | None = None) -> BrandKit:
    cfg = cfg or get_remix_settings()
    target = (kit_id or "").strip()
    for item in all_brand_kits(cfg):
        if item.id == target:
            return item
    return BUILTIN_BRAND_KITS[0]


def find_brand_kit_for_group(group_name: str | None, cfg: RemixSettings | None = None) -> BrandKit | None:
    grp = (group_name or "").strip()
    if not grp:
        return None
    cfg = cfg or get_remix_settings()
    for item in all_brand_kits(cfg):
        if item.matrix_group_name and item.matrix_group_name.strip() == grp:
            return item
    return None


def _resolve_tts_key(body: RemixSettingsUpdate, old: RemixSettings) -> str:
    if body.clear_tts_api_key:
        return ""
    if body.tts_api_key:
        return body.tts_api_key
    if (
        body.tts_enabled
        and body.tts_source == "custom"
        and old.tts_api_key
        and (body.tts_base_url, body.tts_provider) != (old.tts_base_url, old.tts_provider)
    ):
        raise ValueError("更换 TTS 接口地址或服务商时，请重新填写 TTS API Key，或勾选清除密钥")
    return old.tts_api_key


def _resolve_mediagen_channels(
    incoming: list[MediaGenChannelUpdate] | None,
    old_channels: list[MediaGenChannel],
) -> list[MediaGenChannel]:
    """保留未修改渠道的已保存密钥；更改接口地址或服务商类型时禁止静默复用旧密钥。"""
    if incoming is None:
        return list(old_channels)
    old_by_id = {c.id: c for c in old_channels}
    seen: set[str] = set()
    resolved: list[MediaGenChannel] = []
    for item in incoming[:20]:
        if item.id in seen:
            raise ValueError(f"AI 视频/图像渠道 ID 重复: {item.id}")
        seen.add(item.id)
        prev = old_by_id.get(item.id)
        raw = item.model_dump(exclude={"clear_api_key", "clear_secret_key"})

        host_changed = bool(
            prev
            and (
                (item.base_url.rstrip("/").lower(), item.provider_type)
                != (prev.base_url.rstrip("/").lower(), prev.provider_type)
            )
        )
        if item.clear_api_key:
            raw["api_key"] = ""
        elif item.api_key:
            raw["api_key"] = item.api_key
        elif prev and prev.api_key:
            if host_changed and item.enabled:
                raise ValueError(f"渠道「{item.name}」更换接口地址或服务商类型时，请重新填写 API Key（或勾选清除旧密钥）")
            raw["api_key"] = prev.api_key
        else:
            raw["api_key"] = ""

        if item.clear_secret_key:
            raw["secret_key"] = ""
        elif item.secret_key:
            raw["secret_key"] = item.secret_key
        elif prev and prev.secret_key:
            if host_changed and item.enabled:
                raw["secret_key"] = ""
            else:
                raw["secret_key"] = prev.secret_key
        else:
            raw["secret_key"] = ""

        resolved.append(MediaGenChannel(**raw))
    return resolved


def save_remix_settings(body: RemixSettingsUpdate) -> RemixSettings:
    with _settings_lock:
        old = get_remix_settings()
        values = body.model_dump(exclude={"clear_tts_api_key", "mediagen_channels"})
        values["tts_api_key"] = _resolve_tts_key(body, old)
        values["mediagen_channels"] = _resolve_mediagen_channels(body.mediagen_channels, old.mediagen_channels)
        cfg = RemixSettings(**values)

        for cid, label in (
            (cfg.tts_channel_id if cfg.tts_source == "channel" else "", "TTS 共享渠道"),
            (cfg.director_channel_id, "AI 导演共享渠道"),
            (cfg.vlm_channel_id, "视觉辅助共享渠道"),
        ):
            if cid:
                try:
                    get_agent_channel_settings(cid)
                except ValueError as exc:
                    raise ValueError(f"{label}不存在，请刷新渠道列表后重选") from exc

        for folder, label in ((cfg.output_dir, "成片输出目录"), (cfg.cache_dir, "二创缓存目录")):
            try:
                Path(folder).expanduser().mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"{label}不可写：{exc}") from exc

        if cfg.jianying_drafts_dir:
            jy_p = Path(cfg.jianying_drafts_dir).expanduser()
            if not jy_p.exists():
                try:
                    jy_p.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise ValueError(f"剪映草稿目录无法创建：{exc}") from exc

        with get_session() as session:
            row = session.get(AppSetting, REMIX_SETTINGS_KEY) or AppSetting(key=REMIX_SETTINGS_KEY)
            row.value = json.dumps(cfg.model_dump(mode="json"), ensure_ascii=False)
            session.add(row)
            session.commit()
        return cfg


# ─────────────────── 剪映草稿目录与系统中文字体自动探测 ───────────────────

def detect_default_jianying_dir() -> str:
    """自动探测本机剪映专业版（JianyingPro）或 CapCut 默认本地草稿目录。"""
    candidates: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            base = Path(local_app)
            candidates.extend([
                base / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft",
                base / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft",
            ])
    else:
        home = Path.home()
        candidates.extend([
            home / "Movies" / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft",
            home / "Movies" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft",
        ])
    for cand in candidates:
        try:
            if cand.is_dir():
                return str(cand.resolve())
        except OSError:
            continue
    return ""


_FONT_CANDIDATES: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...], bool], ...] = (
    (
        "Source Han Sans SC",
        "思源黑体（现代推荐）",
        (
            "SourceHanSansSC-Regular.otf",
            "SourceHanSansCN-Regular.otf",
            "NotoSansCJK-Regular.ttc",
            "NotoSansSC-Regular.ttf",
            "NotoSansSC-VF.ttf",
        ),
        (
            "SourceHanSansSC-Bold.otf",
            "SourceHanSansCN-Bold.otf",
            "NotoSansCJK-Bold.ttc",
            "NotoSansSC-Bold.ttf",
            "NotoSansSC-VF.ttf",
        ),
        True,
    ),
    (
        "Alibaba PuHuiTi",
        "阿里普惠体（商用推荐）",
        ("AlibabaPuHuiTi-3-55-Regular.ttf", "Alibaba-PuHuiTi-Regular.ttf"),
        ("AlibabaPuHuiTi-3-85-Bold.ttf", "AlibabaPuHuiTi-3-75-SemiBold.ttf", "Alibaba-PuHuiTi-Bold.ttf"),
        True,
    ),
    (
        "Smiley Sans",
        "得意黑（爆款标题体）",
        ("SmileySans-Oblique.ttf", "SmileySans-Oblique.otf"),
        ("SmileySans-Oblique.ttf", "SmileySans-Oblique.otf"),
        True,
    ),
    (
        "PingFang SC",
        "苹方黑体",
        ("PingFang.ttc",),
        ("PingFang.ttc",),
        True,
    ),
    (
        "MiSans",
        "MiSans（简洁现代）",
        ("MiSans-Regular.ttf", "MiSans-Regular.otf"),
        ("MiSans-Bold.ttf", "MiSans-Semibold.ttf", "MiSans-Bold.otf", "MiSans-Regular.otf"),
        True,
    ),
    (
        "DengXian",
        "等线（清爽几何）",
        ("Deng.ttf", "deng.ttf"),
        ("Dengb.ttf", "dengb.ttf", "Deng.ttf"),
        False,
    ),
    (
        "Microsoft YaHei",
        "微软雅黑（通用兼容）",
        ("msyh.ttc", "msyh.ttf", "MicrosoftYaHei.ttf"),
        ("msyhbd.ttc", "msyhbd.ttf", "msyh.ttc"),
        False,
    ),
    (
        "SimHei",
        "黑体（醒目粗体）",
        ("simhei.ttf", "SimHei.ttf"),
        ("simhei.ttf", "SimHei.ttf"),
        False,
    ),
    (
        "KaiTi",
        "楷体（人文书卷）",
        ("simkai.ttf", "KaiTi.ttf"),
        ("simkai.ttf", "KaiTi.ttf"),
        False,
    ),
    (
        "Arial",
        "Arial（英文出海）",
        ("arial.ttf", "Arial.ttf"),
        ("arialbd.ttf", "Arial Bold.ttf", "arial.ttf"),
        False,
    ),
)

_font_cache: list[dict[str, Any]] | None = None


def _system_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    # 优先扫描项目内置/用户自定义商用免费字体目录 assets/fonts
    bundled_dir = Path.cwd() / "assets" / "fonts"
    if bundled_dir.is_dir():
        dirs.append(bundled_dir)
    if os.name == "nt":
        win_dir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(win_dir) / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    else:
        dirs.extend([
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            Path.home() / "Library" / "Fonts",
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local" / "share" / "fonts",
        ])
    valid: list[Path] = []
    for d in dirs:
        try:
            if d.is_dir():
                valid.append(d)
        except OSError:
            continue
    return valid


def discover_system_fonts() -> list[dict[str, Any]]:
    """探测项目内置与本机已安装的中英文排版字体，区分可变字体与静态字重，供 Pillow 与 libass 安全选用。"""
    global _font_cache
    if _font_cache is not None:
        return [dict(item) for item in _font_cache]

    font_dirs = _system_font_dirs()

    def _find_first(filenames: tuple[str, ...]) -> str:
        for d in font_dirs:
            for fn in filenames:
                cand = d / fn
                try:
                    if cand.is_file():
                        return str(cand)
                except OSError:
                    continue
        return ""

    discovered: list[dict[str, Any]] = []
    for family, label, reg_files, bold_files, is_display_pref in _FONT_CANDIDATES:
        reg = _find_first(reg_files)
        bold = _find_first(bold_files) or reg
        if reg or bold:
            reg_path = reg or bold
            bold_path = bold or reg
            is_vf_only = ("-vf." in Path(bold_path).name.lower()) or ("variable" in Path(bold_path).name.lower())
            discovered.append({
                "name": family,
                "label": label,
                "regular_path": reg_path,
                "bold_path": bold_path,
                "display_preferred": is_display_pref,
                "vf_only": is_vf_only,
            })

    if not discovered:
        discovered.append({
            "name": "Sans",
            "label": "系统默认无衬线体",
            "regular_path": "",
            "bold_path": "",
            "display_preferred": False,
            "vf_only": False,
        })
    _font_cache = discovered
    return [dict(item) for item in discovered]


def resolve_font_paths(preferred_name: str = "Microsoft YaHei", *, for_display: bool = False) -> tuple[str, str]:
    """返回 (regular_font_path, bold_font_path)。标题/海报排版模式下若使用默认字体，自动优选更现代的思源/苹方等字体。"""
    fonts = discover_system_fonts()
    pref_low = (preferred_name or "").strip().lower()
    if for_display and pref_low in {"", "auto", "microsoft yahei"}:
        for item in fonts:
            if item.get("display_preferred") and (item.get("bold_path") or item.get("regular_path")):
                return str(item["regular_path"]), str(item["bold_path"])
    for item in fonts:
        if str(item["name"]).lower() == pref_low:
            return str(item["regular_path"]), str(item["bold_path"])
    first = fonts[0]
    return str(first["regular_path"]), str(first["bold_path"])


def resolve_ass_font_family(preferred_name: str = "Microsoft YaHei") -> str:
    """解析 libass 安全字体族名：规避 Windows 上单文件可变字体（如 NotoSansSC-VF）默认退化为 Thin 100 极细字的问题。"""
    fonts = discover_system_fonts()
    pref_clean = (preferred_name or "Microsoft YaHei").replace(",", " ").strip()
    pref_low = pref_clean.lower()
    matched = next((it for it in fonts if str(it["name"]).lower() == pref_low), None)
    if matched and not matched.get("vf_only"):
        return str(matched["name"])
    # 若指定字体是单文件 VF（libass 无法激活 Bold 轴），回退到最清爽的静态粗体中文字体
    for fallback_name in ("PingFang SC", "DengXian", "Microsoft YaHei", "SimHei"):
        cand = next((it for it in fonts if str(it["name"]).lower() == fallback_name.lower() and not it.get("vf_only")), None)
        if cand:
            return str(cand["name"])
    static_first = next((it for it in fonts if not it.get("vf_only")), None)
    if static_first:
        return str(static_first["name"])
    return pref_clean or "Microsoft YaHei"


TTS_BUILTIN_VOICE_PRESETS: dict[str, list[dict[str, str]]] = {
    "siliconflow": [
        {"value": "FunAudioLLM/CosyVoice2-0.5B:alex", "label": "Alex（沉稳磁性男声 · 干货商业）"},
        {"value": "FunAudioLLM/CosyVoice2-0.5B:anna", "label": "Anna（自然亲切女声 · 种草口播）"},
        {"value": "FunAudioLLM/CosyVoice2-0.5B:bella", "label": "Bella（活力轻快女声 · 短视频）"},
        {"value": "FunAudioLLM/CosyVoice2-0.5B:david", "label": "David（专业深沉男声 · 深度解说）"},
        {"value": "FunAudioLLM/CosyVoice2-0.5B:claire", "label": "Claire（温柔知性女声 · 故事出海）"},
    ],
    "openai_compatible": [
        {"value": "nova", "label": "Nova（自然清亮女声 · 多语种通用）"},
        {"value": "alloy", "label": "Alloy（均衡中性音色）"},
        {"value": "onyx", "label": "Onyx（深沉叙事男声）"},
        {"value": "shimmer", "label": "Shimmer（柔和种草女声）"},
        {"value": "echo", "label": "Echo（温和男声）"},
    ],
    "minimax": [
        {"value": "male-qn-qingse", "label": "青涩青年男声 (male-qn-qingse)"},
        {"value": "presenter_male", "label": "专业播音男声 (presenter_male)"},
        {"value": "female-shaonv", "label": "清甜活力女声 (female-shaonv)"},
        {"value": "female-yujie", "label": "成熟知性女声 (female-yujie)"},
    ],
    "volcengine": [
        {"value": "BV700_V2_streaming", "label": "灿灿 2.0（火山超自然女声）"},
        {"value": "BV001_streaming", "label": "通用女声（清晰口播）"},
        {"value": "BV002_streaming", "label": "通用男声（新闻解说）"},
    ],
    "elevenlabs": [
        {"value": "21m00Tcm4TlvDq8ikWAM", "label": "Rachel（自然美式女声）"},
        {"value": "pNInz6obpgDQGcFmaJgB", "label": "Adam（深沉叙事男声）"},
        {"value": "EXAVITQu4vr4xnSDxMaL", "label": "Bella（温柔故事女声）"},
    ],
    "local_sidecar": [
        {"value": "default", "label": "默认本地音色 (default)"},
    ],
}


def list_available_voices(cfg: RemixSettings | None = None) -> dict[str, Any]:
    """统一列出当前可用音色清单（自定义复刻音色置顶 + 当前配音引擎预设音色 + 默认音色解析）。"""
    cfg = cfg or get_remix_settings()
    try:
        tts_rt = resolve_runtime_tts(cfg=cfg)
    except Exception:
        tts_rt = {
            "provider": cfg.tts_provider,
            "model": cfg.tts_model,
            "default_voice": cfg.tts_default_voice,
            "provider_label": cfg.tts_provider,
        }
    eff_provider = str(tts_rt.get("provider") or cfg.tts_provider or "siliconflow").strip().lower()
    eff_model = str(tts_rt.get("model") or cfg.tts_model or "").strip()
    default_voice = str(tts_rt.get("default_voice") or cfg.tts_default_voice or "").strip()
    presets = list(TTS_BUILTIN_VOICE_PRESETS.get(eff_provider) or TTS_BUILTIN_VOICE_PRESETS["openai_compatible"])

    custom_items: list[dict[str, Any]] = []
    unified: list[dict[str, Any]] = []
    for cv in cfg.custom_voices or []:
        c_prov = (cv.provider or "siliconflow").strip().lower()
        compatible = (
            (c_prov == "local_sidecar" and eff_provider == "local_sidecar")
            or (c_prov != "local_sidecar" and eff_provider in {"siliconflow", "openai_compatible"})
        )
        entry = {
            "id": cv.id,
            "name": cv.name,
            "voice_uri": cv.voice_uri,
            "provider": c_prov,
            "kind": "custom",
            "compatible": compatible,
            "created_at": cv.created_at,
        }
        custom_items.append(entry)
        unified.append(entry)

    for p in presets:
        unified.append({
            "id": p["value"],
            "name": p["label"],
            "voice_uri": p["value"],
            "provider": eff_provider,
            "kind": "preset",
            "compatible": True,
            "created_at": "",
        })

    default_label = default_voice
    for it in unified:
        if it["voice_uri"] == default_voice:
            default_label = f"★ {it['name']}" if it["kind"] == "custom" else it["name"]
            break

    return {
        "provider": eff_provider,
        "provider_label": str(tts_rt.get("provider_label") or eff_provider),
        "model": eff_model,
        "tts_enabled": bool(cfg.tts_enabled),
        "tts_ready": is_tts_ready(cfg),
        "default_voice": default_voice,
        "default_voice_label": default_label,
        "custom_voices": custom_items,
        "preset_voices": presets,
        "items": unified,
    }


# ─────────────────── 运行时路由解析与脱敏公开配置 ───────────────────

def _describe_transcript_tts_reusable() -> dict[str, Any]:
    """探测【设置 → 文案提取】中是否已有可直接给视频二创 TTS 复用的同源密钥（如硅基流动 / OpenAI / 兼容中转）。"""
    try:
        tr = get_transcript_settings()
    except Exception:
        return {"available": False}

    if tr.asr_mode == "subtitle_only":
        return {"available": False}

    if tr.asr_source == "channel":
        try:
            ch = get_agent_channel_settings(tr.asr_channel_id or None)
        except Exception:
            return {"available": False}
        if not (ch.base_url and ch.api_key):
            return {"available": False}
        host = (urlsplit(ch.base_url).hostname or "").lower()
        if "groq.com" in host:
            return {"available": False}
        is_sf = "siliconflow" in host
        return {
            "available": True,
            "provider": "siliconflow" if is_sf else "openai_compatible",
            "base_url": ch.base_url,
            "recommended_model": "FunAudioLLM/CosyVoice2-0.5B" if is_sf else "tts-1",
            "recommended_voice": "FunAudioLLM/CosyVoice2-0.5B:alex" if is_sf else "nova",
            "proxy_mode": tr.proxy_mode,
            "label": f"共享渠道「{ch.display_name or host}」（文案提取同源）",
        }

    base = (tr.asr_base_url or "").strip()
    if not (base and tr.asr_api_key):
        return {"available": False}
    host = (urlsplit(base).hostname or "").lower()
    # Groq Whisper 专用于语音识别，不兼容标准 CosyVoice2 / tts-1 语音合成
    if "groq.com" in host:
        return {"available": False}
    is_sf = "siliconflow" in host
    return {
        "available": True,
        "provider": "siliconflow" if is_sf else "openai_compatible",
        "base_url": base,
        "recommended_model": "FunAudioLLM/CosyVoice2-0.5B" if is_sf else "tts-1",
        "recommended_voice": "FunAudioLLM/CosyVoice2-0.5B:alex" if is_sf else "nova",
        "proxy_mode": tr.proxy_mode,
        "label": "硅基流动 API Key（来自【文案提取】已保存密钥）" if is_sf else f"{host} 语音密钥（来自【文案提取】）",
    }


def resolve_runtime_tts(
    *,
    cfg: RemixSettings | None = None,
    draft: RemixSettingsUpdate | None = None,
) -> dict[str, Any]:
    """解析单次 TTS 语音合成所需的完整连接参数（含密钥，仅内部运行时使用）。"""
    if draft is not None:
        saved = cfg or get_remix_settings()
        values = draft.model_dump(exclude={"clear_tts_api_key", "mediagen_channels"})
        values["tts_api_key"] = _resolve_tts_key(draft, saved)
        values["mediagen_channels"] = _resolve_mediagen_channels(draft.mediagen_channels, saved.mediagen_channels)
        eff_cfg = RemixSettings(**values)
    else:
        eff_cfg = cfg or get_remix_settings()

    eff_provider = eff_cfg.tts_provider
    if eff_cfg.tts_source == "channel":
        ch_settings: AgentSettings = get_agent_channel_settings(eff_cfg.tts_channel_id or None)
        base_url = ch_settings.base_url
        api_key = ch_settings.api_key
        path_mode = ch_settings.api_path_mode
        if "siliconflow" in (urlsplit(base_url).hostname or "").lower():
            eff_provider = "siliconflow"
        provider_label = ch_settings.display_name or "共享渠道"
    elif eff_cfg.tts_source == "transcript":
        tr = get_transcript_settings()
        if tr.asr_source == "channel":
            ch_settings = get_agent_channel_settings(tr.asr_channel_id or None)
            base_url = ch_settings.base_url
            api_key = ch_settings.api_key
            path_mode = ch_settings.api_path_mode
            provider_label = f"复用文案提取渠道 ({ch_settings.display_name or '共享渠道'})"
        else:
            base_url = tr.asr_base_url
            api_key = tr.asr_api_key
            path_mode = "auto"
            provider_label = "复用【文案提取】语音密钥"
        if not (base_url and api_key):
            raise ValueError("【设置 → 文案提取】中尚未保存可复用的语音接口地址与 API Key，请先在文案提取中保存或直接在此填写")
        eff_provider = "siliconflow" if "siliconflow" in (urlsplit(base_url).hostname or "").lower() else "openai_compatible"
    else:
        base_url = eff_cfg.tts_base_url
        api_key = eff_cfg.tts_api_key
        path_mode = eff_cfg.tts_api_path_mode
        provider_label = urlsplit(base_url).hostname or eff_cfg.tts_provider if base_url else eff_cfg.tts_provider

    return {
        "enabled": eff_cfg.tts_enabled,
        "provider": eff_provider,
        "source": eff_cfg.tts_source,
        "base_url": base_url,
        "api_key": api_key,
        "api_path_mode": path_mode,
        "model": eff_cfg.tts_model,
        "default_voice": eff_cfg.tts_default_voice,
        "speed": eff_cfg.tts_speed,
        "app_id": eff_cfg.tts_app_id,
        "proxy_mode": eff_cfg.tts_proxy_mode,
        "proxy_url": eff_cfg.tts_proxy_url,
        "timeout": eff_cfg.tts_timeout_seconds,
        "provider_label": provider_label,
    }


def is_tts_ready(cfg: RemixSettings | None = None) -> bool:
    """判断当前二创配置是否已开启且具备可调用的 TTS 合成凭据。"""
    eff_cfg = cfg or get_remix_settings()
    if not eff_cfg.tts_enabled:
        return False
    try:
        tts_rt = resolve_runtime_tts(cfg=eff_cfg)
    except Exception:
        return False
    return bool(
        tts_rt.get("base_url")
        and tts_rt.get("model")
        and (
            tts_rt.get("provider") == "local_sidecar"
            or bool(tts_rt.get("api_key"))
            or (urlsplit(str(tts_rt.get("base_url") or "")).hostname or "") in {"127.0.0.1", "localhost", "::1"}
        )
    )


def resolve_runtime_director(
    *,
    cfg: RemixSettings | None = None,
    channel_id_override: str = "",
    model_override: str = "",
) -> dict[str, Any] | None:
    """解析 AI 导演 LLM 路由（直接复用 app/agent/config.py 共享渠道池）。"""
    cfg = cfg or get_remix_settings()
    chosen_channel = (channel_id_override or cfg.director_channel_id or "").strip() or None
    try:
        ch_settings: AgentSettings = get_agent_channel_settings(chosen_channel)
    except ValueError:
        return None
    raw_models = [{"id": m.id, "name": m.name} for m in (ch_settings.models or [])]
    smart_default = _pick_best_llm_model(ch_settings.model, raw_models)
    model = (model_override or cfg.director_model or smart_default or "").strip()
    if not (ch_settings.base_url and model):
        return None
    return {
        "provider": ch_settings.provider,
        "base_url": ch_settings.base_url,
        "api_key": ch_settings.api_key,
        "api_path_mode": ch_settings.api_path_mode,
        "model": model,
        "output_token_parameter": ch_settings.output_token_parameter,
        "timeout": cfg.director_timeout_seconds,
        "max_output_tokens": max(2048, min(8192, int(ch_settings.max_output_tokens or 4096))),
        "proxy_mode": cfg.tts_proxy_mode,
        "proxy_url": cfg.tts_proxy_url,
        "source_label": ch_settings.display_name or (chosen_channel or "默认共享渠道"),
        "connection": make_llm_connection({
            "provider": ch_settings.provider,
            "base_url": ch_settings.base_url,
            "api_key": ch_settings.api_key,
            "api_path_mode": ch_settings.api_path_mode,
        }),
    }


def resolve_runtime_vlm(cfg: RemixSettings | None = None) -> dict[str, Any] | None:
    """解析 VLM 视觉辅助路由（选封面帧 / 主体居中 / 水印定位）。"""
    cfg = cfg or get_remix_settings()
    return resolve_runtime_director(
        cfg=cfg,
        channel_id_override=cfg.vlm_channel_id or cfg.director_channel_id,
        model_override=cfg.vlm_model or cfg.director_model,
    )


def _is_mediagen_channel_ready(ch: MediaGenChannel) -> bool:
    if not (ch.enabled and ch.base_url):
        return False
    host = (urlsplit(ch.base_url).hostname or "").lower()
    if host in {"127.0.0.1", "localhost", "::1"}:
        return True
    if ch.provider_type == "volcengine_jimeng":
        return bool(ch.api_key and ch.secret_key)
    return bool(ch.api_key)


def resolve_runtime_mediagen_channel(
    channel_id: str = "",
    *,
    kind: Literal["video", "image"] = "video",
    cfg: RemixSettings | None = None,
    draft_channel: MediaGenChannelUpdate | None = None,
) -> MediaGenChannel:
    """解析单次 AI 生图/生视频运行时渠道（含明文密钥，仅内部运行时使用）。"""
    cfg = cfg or get_remix_settings()
    if draft_channel is not None:
        resolved_list = _resolve_mediagen_channels([draft_channel], cfg.mediagen_channels)
        if not resolved_list:
            raise ValueError("AI 生图/生视频渠道配置无效")
        return resolved_list[0]

    target_id = (channel_id or "").strip()
    if not target_id:
        target_id = (
            cfg.mediagen_default_image_channel_id
            if kind == "image"
            else cfg.mediagen_default_video_channel_id
        ).strip()

    if target_id:
        matched = next((c for c in cfg.mediagen_channels if c.id == target_id), None)
        if matched is None:
            raise ValueError(f"指定的 AI 生图/生视频渠道不存在：{target_id}")
        if not matched.enabled:
            raise ValueError(f"渠道「{matched.name}」当前未启用，请在引擎设置中开启")
        if not _is_mediagen_channel_ready(matched):
            raise ValueError(f"渠道「{matched.name}」尚未填写 API Key，请先在引擎设置中配置")
        return matched

    for ch in cfg.mediagen_channels:
        if _is_mediagen_channel_ready(ch) and kind in ch.capabilities:
            return ch
    for ch in cfg.mediagen_channels:
        if _is_mediagen_channel_ready(ch):
            return ch
    raise ValueError("尚未配置可用的 AI 生图/生视频 API 渠道（支持即梦 / 可灵 / MiniMax H3 / 聚合中转），请先点击「引擎设置」添加渠道")


def serialize_public_mediagen_channel(ch: MediaGenChannel) -> dict[str, Any]:
    raw = ch.model_dump(exclude={"api_key", "secret_key"}, mode="json")
    raw["api_key_set"] = bool(ch.api_key)
    raw["secret_key_set"] = bool(ch.secret_key)
    raw["ready"] = _is_mediagen_channel_ready(ch)
    preset = MEDIAGEN_PROVIDER_PRESETS.get(ch.provider_type) or {}
    raw["provider_label"] = str(preset.get("label") or ch.provider_type)
    raw["auth_mode"] = str(preset.get("auth_mode") or "bearer")
    return raw


def public_remix_settings(cfg: RemixSettings | None = None) -> dict[str, Any]:
    """返回前端安全配置视图（绝不回显明文密钥）。"""
    from .probe import detect_hw_encoders, select_video_encoder

    cfg = cfg or get_remix_settings()
    raw_channels = get_shared_channels_summary()
    channels_info, _ = _enrich_channels_capabilities(raw_channels)
    hw_list = detect_hw_encoders()
    selected_enc = select_video_encoder(cfg.hw_accel, available=hw_list)
    director_route = resolve_runtime_director(cfg=cfg)
    try:
        tts_rt = resolve_runtime_tts(cfg=cfg)
    except Exception:
        tts_rt = {
            "base_url": "",
            "model": cfg.tts_model,
            "provider": cfg.tts_provider,
            "api_key": "",
            "provider_label": cfg.tts_provider,
        }
    tts_credentials_ready = bool(
        tts_rt["base_url"]
        and tts_rt["model"]
        and (
            tts_rt["provider"] == "local_sidecar"
            or bool(tts_rt["api_key"])
            or (urlsplit(tts_rt["base_url"]).hostname or "") in {"127.0.0.1", "localhost", "::1"}
        )
    )
    tts_ready = bool(cfg.tts_enabled and tts_credentials_ready)

    data = cfg.model_dump(exclude={"tts_api_key", "mediagen_channels"}, mode="json")
    data["tts_api_key_set"] = bool(cfg.tts_api_key)
    public_mg = [serialize_public_mediagen_channel(c) for c in cfg.mediagen_channels]
    ready_video_chs = [c for c in public_mg if c["ready"] and "video" in (c.get("capabilities") or [])]
    ready_image_chs = [c for c in public_mg if c["ready"] and "image" in (c.get("capabilities") or [])]
    data["mediagen_channels"] = public_mg
    data["mediagen_presets"] = MEDIAGEN_PROVIDER_PRESETS
    data["ffmpeg_ready"] = bool(find_ffmpeg())
    data["hw_encoders"] = hw_list
    data["selected_encoder"] = selected_enc
    data["system_proxy_detected"] = detect_system_proxy_url()
    data["jianying_detected_dir"] = detect_default_jianying_dir()
    data["fonts"] = discover_system_fonts()
    data["recipes"] = [r.model_dump(mode="json") for r in all_recipes(cfg)]
    data["all_brand_kits"] = [k.model_dump(mode="json") for k in all_brand_kits(cfg)]
    data["safe_zones"] = PLATFORM_SAFE_ZONES
    data["editing_styles"] = EDITING_STYLE_SPECS
    data["ai_channels"] = channels_info
    data["transcript_tts_reusable"] = _describe_transcript_tts_reusable()
    data["available_voices"] = list_available_voices(cfg)
    data["resolved"] = {
        "tts": {
            "ready": tts_ready,
            "credentials_ready": tts_credentials_ready,
            "enabled": cfg.tts_enabled,
            "source": cfg.tts_source,
            "provider": cfg.tts_provider,
            "model": cfg.tts_model,
            "voice": cfg.tts_default_voice,
            "label": (
                f"{tts_rt['provider_label']} · {cfg.tts_model}"
                if tts_ready
                else "免配音原声二创模式（保留原声 + 烧录字幕/标题框 0 配置即用）"
            ),
        },
        "director": {
            "ready": director_route is not None,
            "model": director_route["model"] if director_route else "",
            "label": (
                f"{director_route['source_label']} · {director_route['model']}"
                if director_route
                else "未检测到共享对话模型（可在极速配置或右下角 AI 助手选择渠道）"
            ),
        },
        "mediagen": {
            "ready": bool(ready_video_chs or ready_image_chs),
            "video_ready": bool(ready_video_chs),
            "image_ready": bool(ready_image_chs),
            "ready_count": len([c for c in public_mg if c["ready"]]),
            "default_video_channel_id": cfg.mediagen_default_video_channel_id or (ready_video_chs[0]["id"] if ready_video_chs else ""),
            "default_image_channel_id": cfg.mediagen_default_image_channel_id or (ready_image_chs[0]["id"] if ready_image_chs else ""),
            "label": (
                f"已就绪 {len(ready_video_chs)} 个视频 / {len(ready_image_chs)} 个生图渠道"
                if (ready_video_chs or ready_image_chs)
                else "未配置 AI 生视频渠道（支持即梦 / 可灵 / MiniMax H3 / 聚合中转）"
            ),
        },
    }
    return data


# ─────────────────── 本地媒体路径白名单与防穿越校验 ───────────────────

def _collect_allowed_media_roots(cfg: RemixSettings | None = None) -> tuple[list[Path], list[Path]]:
    """返回 (allowed_roots, denied_roots) 规范化目录列表。"""
    cfg = cfg or get_remix_settings()
    workspace_root = Path.cwd().resolve()

    denied_candidates = [
        Path(app_runtime.cfg.engine.profiles_dir),
        Path(app_runtime.cfg.db_path).parent / "profiles",
        workspace_root / "app",
        workspace_root / "frontend",
        workspace_root / ".git",
        workspace_root / ".venv",
    ]
    denied_roots: list[Path] = []
    for d in denied_candidates:
        try:
            denied_roots.append(d.expanduser().resolve())
        except OSError:
            continue

    allowed_candidates: list[Path] = [
        workspace_root / "data",
        workspace_root / "media",
        Path(app_runtime.cfg.engine.media_dir),
        Path("./data/uploads"),
        Path(cfg.output_dir),
        Path(cfg.cache_dir),
    ]
    for bdir in cfg.broll_dirs:
        if bdir:
            allowed_candidates.append(Path(bdir))
    for bgm in cfg.bgm_library:
        if bgm.path:
            allowed_candidates.append(Path(bgm.path).parent)

    try:
        with get_session() as session:
            for key_name in ("download_dir", "default_download_dir"):
                dl_setting = session.get(AppSetting, key_name)
                if dl_setting and dl_setting.value.strip():
                    allowed_candidates.append(Path(dl_setting.value.strip()))
            for d_str in session.exec(select(MonitorTarget.download_dir).where(MonitorTarget.download_dir != "")).all():
                if d_str:
                    allowed_candidates.append(Path(d_str))
            for d_str in session.exec(
                select(KeywordCollectionJob.download_dir).where(KeywordCollectionJob.download_dir != "")
            ).all():
                if d_str:
                    allowed_candidates.append(Path(d_str))
            for d_str in session.exec(
                select(FeedCollectionTask.download_dir).where(FeedCollectionTask.download_dir != "")
            ).all():
                if d_str:
                    allowed_candidates.append(Path(d_str))
            for d_str in session.exec(
                select(ShareDownloadRecord.output_dir).where(ShareDownloadRecord.output_dir != "")
            ).all():
                if d_str:
                    allowed_candidates.append(Path(d_str))
            for p_str in session.exec(select(ContentRecord.local_path).where(ContentRecord.local_path != "")).all():
                if p_str:
                    p_obj = Path(p_str)
                    allowed_candidates.append(p_obj if p_obj.is_dir() else p_obj.parent)
            for p_str in session.exec(
                select(KeywordCollectionContent.local_path).where(KeywordCollectionContent.local_path != "")
            ).all():
                if p_str:
                    p_obj = Path(p_str)
                    allowed_candidates.append(p_obj if p_obj.is_dir() else p_obj.parent)
            for p_str in session.exec(
                select(FeedWork.local_path).where(FeedWork.local_path != "")
            ).all():
                if p_str:
                    p_obj = Path(p_str)
                    allowed_candidates.append(p_obj if p_obj.is_dir() else p_obj.parent)
            for p_str in session.exec(
                select(ContentTranscript.local_media_path).where(ContentTranscript.local_media_path != "")
            ).all():
                if p_str:
                    allowed_candidates.append(Path(p_str).parent)
            for p_str in session.exec(
                select(RemixProject.last_output_path).where(RemixProject.last_output_path != "")
            ).all():
                if p_str:
                    allowed_candidates.append(Path(p_str).parent)
    except Exception:
        pass

    allowed_roots: list[Path] = []
    seen: set[Path] = set()
    for c in allowed_candidates:
        try:
            rp = c.expanduser().resolve()
            if rp not in seen:
                seen.add(rp)
                allowed_roots.append(rp)
        except OSError:
            continue
    return allowed_roots, denied_roots


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def validate_local_media_path(
    raw_path: str | Path,
    *,
    allowed_exts: frozenset[str] = ALLOWED_MEDIA_EXTS,
    label: str = "媒体文件",
    cfg: RemixSettings | None = None,
) -> Path:
    """严格规范化并校验本地媒体路径在受信任媒体目录白名单内，阻断路径穿越与敏感目录读取。"""
    text = str(raw_path or "").strip()
    if not text:
        raise ValueError(f"{label}路径不能为空")
    if text.startswith("\\\\") or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError(f"{label}路径包含不安全的前缀或控制字符")

    try:
        resolved = Path(text).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{label}不存在或无法访问: {Path(text).name}") from exc

    if not resolved.is_file():
        raise ValueError(f"{label}不是有效常规文件: {resolved.name}")
    try:
        if resolved.stat().st_size <= 0:
            raise ValueError(f"{label}内容为空: {resolved.name}")
    except OSError as exc:
        raise ValueError(f"无法读取{label}状态: {resolved.name}") from exc

    ext = resolved.suffix.lower()
    if ext not in allowed_exts:
        raise ValueError(f"不支持的{label}扩展名: {ext or resolved.name}")

    allowed_roots, denied_roots = _collect_allowed_media_roots(cfg)
    for d_root in denied_roots:
        if _is_relative_to(resolved, d_root):
            raise ValueError(f"{label}位于受保护目录，拒绝访问")

    if not any(_is_relative_to(resolved, a_root) for a_root in allowed_roots):
        raise ValueError(f"{label}不在允许的媒体库或下载目录范围内: {resolved.name}")

    return resolved


# ─────────────────── 零配置默认蓝图生成器（从源作品与逐字稿直接构建 RemixSpec） ───────────────────

def _extract_headline_pair(title: str, structured: dict[str, Any] | None = None) -> tuple[str, str]:
    rw = (structured or {}).get("rewrite") if isinstance(structured, dict) else None
    rw_title = str((rw or {}).get("title") or "").strip()
    clean_lines = [
        re.sub(r"#\S+", "", ln).strip()
        for ln in (title or "").splitlines()
        if re.sub(r"#\S+", "", ln).strip()
    ]
    raw_first = rw_title or (clean_lines[0] if clean_lines else "实用干货精选")
    # 按标点拆成上下两行标题
    parts = [p.strip() for p in re.split(r"[！!？?：:｜|，,—-]", raw_first) if p.strip()]
    if len(parts) >= 2:
        headline = parts[0][:22]
        sub = " · ".join(parts[1:3])[:32]
    else:
        headline = raw_first[:22]
        sub = (clean_lines[1][:32] if len(clean_lines) > 1 else str((structured or {}).get("summary") or "")[:30])
    return headline or "高光精选", sub


def _group_transcript_segments_into_scenes(
    segments: list[dict[str, Any]],
    *,
    source_path: str,
    source_kind: str,
    source_id: int | None,
    total_duration: float,
    recipe: RemixRecipe,
) -> list[RemixScene]:
    """将细粒度逐字稿分段智能聚合成 3~12 秒一个的自然叙事分镜卡片。"""
    valid_segs = [
        s for s in (segments or [])
        if isinstance(s, dict) and str(s.get("text") or "").strip()
    ]
    if not valid_segs:
        return []

    buckets: list[dict[str, Any]] = []
    cur_start = max(0.0, float(valid_segs[0].get("start") or 0.0))
    cur_end = max(cur_start + 0.8, float(valid_segs[0].get("end") or (cur_start + 3.0)))
    cur_texts: list[str] = [str(valid_segs[0].get("text") or "").strip()]
    cur_segs: list[tuple[float, float, str]] = [(cur_start, cur_end, cur_texts[0])]

    for seg in valid_segs[1:]:
        st = max(0.0, float(seg.get("start") or cur_end))
        ed = max(st + 0.6, float(seg.get("end") or (st + 2.5)))
        txt = str(seg.get("text") or "").strip()
        cur_span = cur_end - cur_start
        joined_len = sum(len(t) for t in cur_texts)
        ends_major = bool(re.search(r"[。！？!?]$", cur_texts[-1]))
        if (cur_span >= 4.2 and ends_major) or cur_span >= 8.5 or joined_len >= 46 or (st - cur_end) > 1.5:
            buckets.append({"start": cur_start, "end": cur_end, "text": "，".join(cur_texts), "segs": list(cur_segs)})
            cur_start = st
            cur_end = ed
            cur_texts = [txt]
            cur_segs = [(st, ed, txt)]
        else:
            cur_end = max(cur_end, ed)
            cur_texts.append(txt)
            cur_segs.append((st, ed, txt))
        if len(buckets) >= 24:
            break

    if cur_texts and len(buckets) < 25:
        buckets.append({"start": cur_start, "end": cur_end, "text": "，".join(cur_texts), "segs": list(cur_segs)})

    scenes: list[RemixScene] = []
    for idx, b in enumerate(buckets, 1):
        s_sec = round(max(0.0, float(b["start"])), 2)
        e_sec = round(max(s_sec + 1.0, float(b["end"])), 2)
        if total_duration > 1.0:
            e_sec = round(min(total_duration, e_sec), 2)
            if e_sec <= s_sec + 0.4:
                s_sec = round(max(0.0, e_sec - 2.0), 2)
        raw_txt = re.sub(r"，([。！？!?，,、])", r"\1", str(b["text"])).strip()
        rel_cues = [
            {
                "start": round(max(0.0, seg_st - s_sec), 3),
                "end": round(max(0.16, min(e_sec - s_sec, seg_ed - s_sec)), 3),
                "text": seg_t,
            }
            for (seg_st, seg_ed, seg_t) in (b.get("segs") or [])
            if seg_t and seg_ed > s_sec + 0.05
        ][:60]
        lbl = "黄金 3 秒钩子" if idx == 1 else ("结尾互动引导" if idx == len(buckets) and len(buckets) >= 3 else f"分镜 {idx:02d}")
        scenes.append(
            RemixScene(
                id=f"sc_{idx:02d}",
                label=lbl,
                enabled=True,
                visual=SceneVisualSpec(
                    kind="video_clip",
                    source_path=source_path,
                    source_kind=source_kind,
                    source_id=source_id,
                    start_sec=s_sec,
                    end_sec=e_sec,
                    snap_to_scene=True,
                    speed=1.0,
                    color_preset=recipe.color_preset,
                ),
                audio_mode=recipe.audio_mode,
                original_volume=0.0 if recipe.audio_mode == "tts_replace" else 1.0,
                narration=SceneNarrationSpec(
                    text=raw_txt[:1000],
                    bilingual_text="",
                    language=recipe.target_language or "zh",
                    speed=1.0,
                    pause_after_sec=0.18,
                    cues=rel_cues,
                ),
                callout=SceneCalloutSpec(
                    enabled=False,
                    text="核心看点" if idx == 1 else "",
                    position="top_left",
                ),
                transition_out=SceneTransitionSpec(
                    type="none",
                    duration_sec=0.22,
                ),
            )
        )
    return scenes


def build_initial_spec(
    *,
    project_title: str,
    target_platform: str,
    source_kind: str,
    source_id: int | None,
    media_files: list[Path],
    media_type: str,
    duration_seconds: float,
    raw_title: str = "",
    segments: list[dict[str, Any]] | None = None,
    structured: dict[str, Any] | None = None,
    recipe_id: str = "vertical_title_frame",
    brand_kit_id: str = "default",
    cfg: RemixSettings | None = None,
) -> RemixSpec:
    """根据本地源媒体、已有文案拆解、所选配方与品牌套件构建可直接预览和渲染的初始蓝图。"""
    cfg = cfg or get_remix_settings()
    recipe = find_recipe(recipe_id, cfg)
    kit = find_brand_kit(brand_kit_id, cfg)
    pf = (target_platform or "douyin").strip().lower()
    if pf not in PLATFORM_SAFE_ZONES:
        pf = "douyin"

    aspect = recipe.target_aspect
    if pf in {"bilibili", "twitter"} and recipe.id not in {"vertical_title_frame", "xhs_aesthetic_frame"}:
        aspect = "16:9"
    elif pf in {"xhs", "rednote"} and recipe.id == "xhs_aesthetic_frame":
        aspect = "3:4"
    width, height = ASPECT_DIMENSIONS.get(aspect, (1080, 1920))
    sz_info = PLATFORM_SAFE_ZONES.get(pf, PLATFORM_SAFE_ZONES["douyin"])

    headline, subheadline = _extract_headline_pair(raw_title or project_title, structured)
    keywords = []
    if isinstance(structured, dict) and isinstance(structured.get("keywords"), list):
        keywords = [str(k).strip().lstrip("#") for k in structured["keywords"] if str(k).strip()][:8]

    scenes: list[RemixScene] = []
    first_media_str = str(media_files[0]) if media_files else ""

    if media_type == "images" and media_files:
        for idx, img_path in enumerate(media_files[:15], 1):
            seg_txt = ""
            if segments and idx - 1 < len(segments):
                seg_txt = str(segments[idx - 1].get("text") or "").strip()
            scenes.append(
                RemixScene(
                    id=f"sc_{idx:02d}",
                    label=f"图文卡 {idx:02d}",
                    enabled=True,
                    visual=SceneVisualSpec(
                        kind="image_slide",
                        source_path=str(img_path),
                        source_kind=source_kind,
                        source_id=source_id,
                        start_sec=0.0,
                        end_sec=3.5,
                        ken_burns="zoom_in" if idx % 2 == 1 else "zoom_out",
                        color_preset=recipe.color_preset,
                    ),
                    audio_mode="tts_replace" if recipe.audio_mode == "tts_replace" else "mute",
                    original_volume=0.0,
                    narration=SceneNarrationSpec(
                        text=seg_txt or (headline if idx == 1 else ""),
                        language=recipe.target_language or "zh",
                    ),
                    transition_out=SceneTransitionSpec(type="fade", duration_sec=0.25),
                )
            )
    elif first_media_str:
        dur = max(2.0, float(duration_seconds or 12.0))
        if segments:
            scenes = _group_transcript_segments_into_scenes(
                segments,
                source_path=first_media_str,
                source_kind=source_kind,
                source_id=source_id,
                total_duration=dur,
                recipe=recipe,
            )
        if not scenes:
            # 无转写分段时按视频时长自动切分为 1~5 个可调镜头段
            if dur <= 8.0:
                spans = [(0.0, round(dur, 2))]
            else:
                clip_cnt = min(5, max(2, int(round(dur / 6.5))))
                step = dur / clip_cnt
                spans = [(round(i * step, 2), round(min(dur, (i + 1) * step), 2)) for i in range(clip_cnt)]
            for idx, (st, ed) in enumerate(spans, 1):
                scenes.append(
                    RemixScene(
                        id=f"sc_{idx:02d}",
                        label="开篇吸睛镜头" if idx == 1 else f"镜头片段 {idx:02d}",
                        enabled=True,
                        visual=SceneVisualSpec(
                            kind="video_clip",
                            source_path=first_media_str,
                            source_kind=source_kind,
                            source_id=source_id,
                            start_sec=st,
                            end_sec=max(st + 1.0, ed),
                            snap_to_scene=True,
                            speed=1.0,
                            color_preset=recipe.color_preset,
                        ),
                        audio_mode=recipe.audio_mode,
                        original_volume=0.0 if recipe.audio_mode == "tts_replace" else 1.0,
                        narration=SceneNarrationSpec(
                            text=(headline if idx == 1 and recipe.audio_mode == "tts_replace" else ""),
                            language=recipe.target_language or "zh",
                        ),
                        callout=SceneCalloutSpec(
                            enabled=False,
                            text="重点关注" if idx == 1 else "",
                            position="top_left",
                        ),
                        transition_out=SceneTransitionSpec(type="none", duration_sec=0.2),
                    )
                )

    sub_y_pct = round(max(0.58, min(0.84, 1.0 - float(sz_info["bottom_pct"]) - 0.04)), 2)

    return RemixSpec(
        version=1,
        project_title=(project_title or headline or "视频二创工程")[:160],
        target_platform=pf,
        output_mode="video",
        recipe_id=recipe.id,
        brand_kit_id=kit.id,
        editing_style=recipe.editing_style,
        canvas=CanvasSpec(
            aspect=aspect,
            width=width,
            height=height,
            fps=30,
            fit_mode=recipe.fit_mode,
            bg_color=kit.bg_color,
            bg_blur_sigma=28.0,
            safe_zone=pf,
        ),
        header_bar=HeaderBarSpec(
            enabled=recipe.header_enabled,
            title=headline,
            subtitle=subheadline,
            theme=kit.header_theme if brand_kit_id != "default" else recipe.header_theme,
            font_scale=1.0,
            top_margin_pct=round(max(0.06, float(sz_info["top_pct"])), 2),
        ),
        footer_bar=FooterBarSpec(
            enabled=recipe.footer_enabled and bool(kit.default_footer_text),
            text=kit.default_footer_text,
            bottom_margin_pct=round(max(0.10, float(sz_info["bottom_pct"]) * 0.65), 2),
        ),
        watermark_masks=[],
        timing_strategy=recipe.timing_strategy,
        scenes=scenes,
        subtitles=SubtitlesSpec(
            enabled=True,
            mode="burn_ass",
            bilingual=recipe.bilingual_subtitles,
            style_preset=kit.subtitle_preset if brand_kit_id != "default" else recipe.subtitle_preset,
            font_name="Microsoft YaHei",
            font_size=54 if aspect != "16:9" else 46,
            primary_color=kit.primary_color,
            highlight_color=kit.highlight_color,
            outline_color="#141210",
            box_bg_alpha=0.45,
            y_pct=sub_y_pct,
            max_chars_per_line=14 if aspect != "16:9" else 24,
            highlight_keywords=keywords,
        ),
        brand_assets=BrandAssetsSpec(
            logo_path=kit.logo_path,
            logo_corner=kit.logo_corner,
            logo_opacity=0.85,
            intro_path=kit.intro_path,
            outro_path=kit.outro_path,
        ),
        cover=CoverSpec(
            mode="auto_frame",
            frame_sec=min(1.5, max(0.2, float(duration_seconds or 3.0) * 0.15)),
            headline=headline,
            subheadline=subheadline,
            theme=kit.header_theme if brand_kit_id != "default" else recipe.header_theme,
        ),
        variant_policy=VariantPolicySpec(
            enabled=(recipe.id == "matrix_variant_pack"),
            speed_jitter_range=(1.01, 1.05),
            color_jitter=True,
            per_account_headline=False,
            strip_metadata=True,
        ),
    )
