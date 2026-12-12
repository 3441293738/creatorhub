"""文案提取与 AI 拆解持久化配置模型、密钥边界保护与预设模板管理。"""
from __future__ import annotations

import json
from pathlib import Path
import re
import socket
import threading
from typing import Any, Literal
import urllib.request
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.agent.config import (
    AgentSettings,
    ConnectionSettings,
    get_settings as get_agent_channel_settings,
)
from app.ai_copywriting import get_shared_channels_summary
from app.db import get_session
from app.models import AppSetting
from app.runtime_tools import find_ffmpeg

TRANSCRIPT_SETTINGS_KEY = "transcript.settings.v1"
_settings_lock = threading.RLock()


def _validate_http_url(value: str, *, allow_socks: bool = False, label: str = "地址") -> str:
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{label}格式无效") from exc
    schemes = {"http", "https", "socks5", "socks5h"} if allow_socks else {"http", "https"}
    if parsed.scheme not in schemes or not parsed.hostname or any(c.isspace() for c in value):
        raise ValueError(f"{label}格式无效，请填写合法的协议与主机地址")
    if not allow_socks and (parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError(f"{label}不应包含账号凭据、查询参数或片段")
    return value


def detect_system_proxy_url() -> str:
    """读取操作系统级 HTTP/HTTPS 代理（兼容 Windows 注册表 Internet Settings 与环境变量）。"""
    try:
        proxies = urllib.request.getproxies() or {}
    except Exception:
        return ""
    raw = (proxies.get("https") or proxies.get("http") or proxies.get("all") or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"http://{raw}"
    # Windows 注册表代理常把本地 HTTP 代理写成 https://127.0.0.1:port，修正为 http://
    if raw.lower().startswith(("https://127.0.0.1:", "https://localhost:")):
        raw = "http://" + raw[8:]
    try:
        return _validate_http_url(raw, allow_socks=True, label="系统代理")
    except ValueError:
        return ""


def is_loopback_target(target_url: str) -> bool:
    try:
        host = (urlsplit(target_url).hostname or "").lower()
    except Exception:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def is_fake_ip_target(target_url: str) -> bool:
    """检测目标域名是否被本地 TUN 代理模式解析为 198.18.0.0/15 Fake-IP 地址段。"""
    try:
        host = (urlsplit(target_url).hostname or "").strip()
        if not host or host in {"127.0.0.1", "localhost", "::1"}:
            return False
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
        for item in infos:
            ip = str(item[4][0] or "")
            if ip.startswith("198.18.") or ip.startswith("198.19."):
                return True
    except Exception:
        pass
    return False


def resolve_httpx_proxy_kwargs(
    *,
    proxy_mode: str = "direct",
    proxy_url: str = "",
    target_url: str = "",
) -> dict[str, Any]:
    """统一构建 httpx 代理参数：默认严格 trust_env=False；system 模式显式读取 Windows/OS 系统代理。"""
    if target_url and is_loopback_target(target_url):
        return {"trust_env": False}
    mode = (proxy_mode or "direct").strip().lower()
    if mode == "custom" and (proxy_url or "").strip():
        return {"trust_env": False, "proxy": proxy_url.strip()}
    if mode == "system":
        sys_p = detect_system_proxy_url()
        if sys_p:
            return {"trust_env": False, "proxy": sys_p}
        return {"trust_env": True}
    return {"trust_env": False}


class AnalysisPreset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=240)
    system_prompt: str = Field(default="", max_length=4000)
    output_kind: Literal["raw_verbatim", "clean_copy", "viral_breakdown", "storyboard_script", "cross_platform_rewrite", "custom"] = "custom"
    builtin: bool = False

    @field_validator("name", "description", "system_prompt")
    @classmethod
    def clean_text(cls, value: str) -> str:
        return (value or "").strip()


BUILTIN_ANALYSIS_PRESETS: tuple[AnalysisPreset, ...] = (
    AnalysisPreset(
        id="raw_verbatim",
        name="纯原文逐字稿（不改写）",
        description="跳过 AI 改写与精简，100% 保留原始语音转写 / 原生字幕原话（0 大模型改写成本）。",
        output_kind="raw_verbatim",
        system_prompt="",
        builtin=True,
    ),
    AnalysisPreset(
        id="clean_copy",
        name="口播精校纯文案",
        description="严格保留完整原话与全部细节，仅补全标点、自然分段并修正语音同音错别字，不删减不缩写。",
        output_kind="clean_copy",
        system_prompt=(
            "请对原始口播逐字稿进行高保真标点与错别字精校，输出完整、准确、忠实于原话的纯文案。\n"
            "严格要求：\n"
            "1. 严禁删减、缩写、概括、重排或自行脑补原话内容，必须完整保留作者说的每一句实质内容、案例与细节；\n"
            "2. 仅允许：补充合适标点、按语义自然分段、结合作品标题修正明显的 ASR 同音错别字与专有名词；\n"
            "3. 不要改成书面精简稿或提纲，确保精校后的字数与信息量与原口播基本一致，同时提炼 1~2 句核心摘要与 3~6 个主题关键词。"
        ),
        builtin=True,
    ),
    AnalysisPreset(
        id="viral_breakdown",
        name="爆款结构拆解",
        description="完整保留口播原稿，同时深度拆解黄金前 3 秒钩子、核心痛点爽点、情绪节奏推进、转化话术及评论区关注点。",
        output_kind="viral_breakdown",
        system_prompt=(
            "请以资深短视频/图文内容策略专家视角，对该作品进行全维度爆款结构拆解，同时在 `polished_text` 字段输出高保真精校后的完整原稿。\n"
            "严格要求：\n"
            "0. `polished_text` 必须忠实保留完整口播原话（仅补标点、分段与纠同音错字），严禁把原稿缩写、删减或改写成精简提纲；所有分析结论请写入 `summary`/`hook`/`pain_points`/`sections` 等拆解字段；\n"
            "1. 黄金前 3 秒钩子（Hook）：分析开篇如何用悬念、反常识、痛点或视觉冲击留住用户；\n"
            "2. 核心痛点与价值点：提炼击中目标受众的核心需求、干货信息或情绪共鸣点；\n"
            "3. 叙事结构与情绪节奏：梳理起承转合、信息密度变化与留存转折设计；\n"
            "4. 互动与转化话术（CTA）：提取引导点赞、评论、收藏、关注或带货转化的关键句式；\n"
            "5. 评论区关注点对照（如有评论数据）：总结真实观众最关心的提问、争议点或二次创作切入机会。"
        ),
        builtin=True,
    ),
    AnalysisPreset(
        id="storyboard_script",
        name="分镜逐字脚本表",
        description="结合时间轴分段与画面信息，还原可直接用于拍摄复刻的「时间段 / 画面要点 / 口播台词 / 剪辑建议」脚本表。",
        output_kind="storyboard_script",
        system_prompt=(
            "请结合带时间戳的逐字稿与画面文字信息，将作品拆解为一份结构清晰、可直接指导拍摄与剪辑的分镜逐字脚本表。\n"
            "要求：\n"
            "1. 按叙事节点划分为若干连续镜头段落（标注起止时间段，如 00:00-00:04）；\n"
            "2. 每个分镜明确给出：画面/景别/花字要点、对应完整口播台词（不要删减省略）、剪辑节奏/音效/运镜建议；\n"
            "3. 同时在 `polished_text` 中完整保留全部口播原稿以便提词器直接使用，严禁压缩删减。"
        ),
        builtin=True,
    ),
    AnalysisPreset(
        id="cross_platform_rewrite",
        name="跨平台二创改写",
        description="提炼原作品核心观点与高光信息，去重重构为可直接用于矩阵发布的「吸睛标题 + 结构化正文 + 推荐话题标签」。",
        output_kind="cross_platform_rewrite",
        system_prompt=(
            "请提炼原作品的核心干货、亮点论据与受众痛点，在不照搬原句的前提下进行高质量跨平台二创改写。\n"
            "要求：\n"
            "1. 输出一个高点击率、自然不标题党的二创主标题（控制在 18~28 字以内）；\n"
            "2. 输出结构清晰、节奏紧凑、适合短视频口播或小红书/多平台图文发布的二创正文（去重改写，无洗稿痕迹、无 AI 腔）；\n"
            "3. 提取 4~6 个精准高热度话题标签（不含 # 号）。"
        ),
        builtin=True,
    ),
)

BUILTIN_PRESET_IDS = frozenset(p.id for p in BUILTIN_ANALYSIS_PRESETS)


class TranscriptSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # ── 第 2 层：语音转写 (ASR) 配置 ──
    asr_mode: Literal["openai_whisper", "multimodal_audio", "subtitle_only"] = "openai_whisper"
    asr_source: Literal["custom", "channel"] = "custom"
    asr_channel_id: str = Field(default="", max_length=64)
    asr_base_url: str = Field(default="", max_length=500)
    asr_api_key: str = Field(default="", max_length=4096)
    asr_api_path_mode: Literal["auto", "exact"] = "auto"
    asr_model: str = Field(default="FunAudioLLM/SenseVoiceSmall", max_length=160)
    asr_language: str = Field(default="", max_length=24)  # 空=自动识别, zh/en/ja/ko/yue 等
    asr_prompt: str = Field(default="", max_length=500)
    asr_timeout_seconds: int = Field(default=120, ge=15, le=600)
    asr_concurrency: int = Field(default=2, ge=1, le=4)

    # ── 第 3 层：AI 精校与深度拆解模型配置 ──
    llm_enabled: bool = True
    llm_source: Literal["channel", "custom"] = "channel"
    llm_channel_id: str = Field(default="", max_length=64)
    llm_model_override: str = Field(default="", max_length=160)
    llm_provider: Literal["openai_compatible", "openai_responses", "anthropic"] = "openai_compatible"
    llm_base_url: str = Field(default="", max_length=500)
    llm_api_key: str = Field(default="", max_length=4096)
    llm_api_path_mode: Literal["auto", "exact"] = "auto"
    llm_model: str = Field(default="", max_length=160)
    llm_output_token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"

    # ── 视觉多模态覆写（用于图集 OCR 与无声花字视频抽帧识别） ──
    vision_enabled: bool = True
    vision_channel_id: str = Field(default="", max_length=64)
    vision_model: str = Field(default="", max_length=160)

    # ── 生成参数与网络代理 ──
    temperature: float | None = Field(default=0.35, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=3072, ge=256, le=8192)
    llm_timeout_seconds: int = Field(default=90, ge=10, le=300)
    proxy_mode: Literal["direct", "system", "custom"] = "direct"
    proxy_url: str = Field(default="", max_length=500)

    # ── 默认预设、上下文融合与本地 Sidecar 落盘 ──
    default_preset_id: str = Field(default="clean_copy", max_length=64)
    custom_prompt: str = Field(default="", max_length=4000)
    custom_presets: list[AnalysisPreset] = Field(default_factory=list, max_length=20)
    include_comments: bool = True
    auto_sidecar_md: bool = True
    auto_sidecar_srt: bool = True
    sidecar_dir: str = Field(default="", max_length=500)
    max_concurrent_jobs: int = Field(default=2, ge=1, le=4)

    @field_validator(
        "asr_channel_id",
        "asr_model",
        "asr_language",
        "llm_channel_id",
        "llm_model_override",
        "llm_model",
        "vision_channel_id",
        "vision_model",
        "default_preset_id",
    )
    @classmethod
    def clean_ident(cls, value: str) -> str:
        value = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("配置字段包含非法控制字符")
        return value

    @field_validator("asr_api_key", "llm_api_key")
    @classmethod
    def clean_secret(cls, value: str) -> str:
        value = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("API Key 包含非法控制字符，请重新粘贴")
        return value

    @field_validator("asr_base_url")
    @classmethod
    def clean_asr_base(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=False, label="语音转写接口地址")

    @field_validator("llm_base_url")
    @classmethod
    def clean_llm_base(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=False, label="AI 解析接口地址")

    @field_validator("proxy_url")
    @classmethod
    def clean_proxy(cls, value: str) -> str:
        return _validate_http_url(value, allow_socks=True, label="代理地址")

    @field_validator("sidecar_dir")
    @classmethod
    def clean_sidecar_dir(cls, value: str) -> str:
        value = (value or "").strip()
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("归档目录路径包含非法控制字符")
        return value

    @field_validator("custom_presets")
    @classmethod
    def validate_custom_presets(cls, items: list[AnalysisPreset]) -> list[AnalysisPreset]:
        seen: set[str] = set()
        cleaned: list[AnalysisPreset] = []
        for item in items:
            if item.id in BUILTIN_PRESET_IDS:
                raise ValueError(f"自定义预设 ID 不能与内置预设冲突: {item.id}")
            if item.id in seen:
                raise ValueError(f"自定义预设 ID 重复: {item.id}")
            seen.add(item.id)
            cleaned.append(item.model_copy(update={"builtin": False}))
        return cleaned

    @model_validator(mode="after")
    def validate_combinations(self):
        if self.proxy_mode == "custom" and not self.proxy_url:
            raise ValueError("选择自定义代理时，请填写代理地址（如 http://127.0.0.1:7890）")
        valid_ids = set(BUILTIN_PRESET_IDS) | {p.id for p in self.custom_presets}
        if self.default_preset_id not in valid_ids:
            self.default_preset_id = "clean_copy"
        return self


class TranscriptSettingsUpdate(TranscriptSettings):
    clear_asr_api_key: bool = False
    clear_llm_api_key: bool = False


def get_transcript_settings() -> TranscriptSettings:
    with get_session() as session:
        row = session.get(AppSetting, TRANSCRIPT_SETTINGS_KEY)
        if row and row.value:
            try:
                return TranscriptSettings.model_validate_json(row.value)
            except Exception:
                pass
    return TranscriptSettings()


def all_analysis_presets(cfg: TranscriptSettings | None = None) -> list[AnalysisPreset]:
    cfg = cfg or get_transcript_settings()
    return [*BUILTIN_ANALYSIS_PRESETS, *cfg.custom_presets]


def find_analysis_preset(preset_id: str | None, cfg: TranscriptSettings | None = None) -> AnalysisPreset:
    cfg = cfg or get_transcript_settings()
    target = (preset_id or "").strip() or cfg.default_preset_id
    for item in all_analysis_presets(cfg):
        if item.id == target:
            return item
    return BUILTIN_ANALYSIS_PRESETS[0]


def _resolve_asr_key(body: TranscriptSettingsUpdate, old: TranscriptSettings) -> str:
    if body.clear_asr_api_key:
        return ""
    if body.asr_api_key:
        return body.asr_api_key
    if (
        body.asr_source == "custom"
        and old.asr_api_key
        and body.asr_base_url != old.asr_base_url
    ):
        raise ValueError("更换语音转写接口地址时，请重新填写 ASR API Key，或勾选清除已保存密钥")
    return old.asr_api_key


def _resolve_llm_key(body: TranscriptSettingsUpdate, old: TranscriptSettings) -> str:
    if body.clear_llm_api_key:
        return ""
    if body.llm_api_key:
        return body.llm_api_key
    if (
        body.llm_source == "custom"
        and old.llm_api_key
        and (body.llm_base_url, body.llm_provider) != (old.llm_base_url, old.llm_provider)
    ):
        raise ValueError("更换 AI 解析接口地址或协议时，请重新填写 API Key，或勾选清除已保存密钥")
    return old.llm_api_key


def save_transcript_settings(body: TranscriptSettingsUpdate) -> TranscriptSettings:
    with _settings_lock:
        old = get_transcript_settings()
        values = body.model_dump(exclude={"clear_asr_api_key", "clear_llm_api_key"})
        values["asr_api_key"] = _resolve_asr_key(body, old)
        values["llm_api_key"] = _resolve_llm_key(body, old)
        cfg = TranscriptSettings(**values)

        if cfg.asr_source == "channel" and cfg.asr_channel_id:
            try:
                get_agent_channel_settings(cfg.asr_channel_id)
            except ValueError as exc:
                raise ValueError("ASR 所选共享渠道不存在，请刷新渠道列表后重选") from exc

        if cfg.llm_source == "channel" and cfg.llm_channel_id:
            try:
                get_agent_channel_settings(cfg.llm_channel_id)
            except ValueError as exc:
                raise ValueError("AI 解析所选共享渠道不存在，请刷新渠道列表后重选") from exc

        if cfg.vision_channel_id:
            try:
                get_agent_channel_settings(cfg.vision_channel_id)
            except ValueError as exc:
                raise ValueError("视觉模型所选共享渠道不存在，请刷新渠道列表后重选") from exc

        if cfg.sidecar_dir:
            try:
                Path(cfg.sidecar_dir).expanduser().mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"Sidecar 归档目录不可用：{exc}") from exc

        with get_session() as session:
            row = session.get(AppSetting, TRANSCRIPT_SETTINGS_KEY) or AppSetting(key=TRANSCRIPT_SETTINGS_KEY)
            row.value = json.dumps(cfg.model_dump(), ensure_ascii=False)
            session.add(row)
            session.commit()
        return cfg


_ASR_MODEL_RE = re.compile(
    r"(?:whisper|sensevoice|fun-?asr|paraformer|telechat-asr|audio-transcribe|-transcribe\b)",
    re.IGNORECASE,
)
_EXCLUDED_IMAGE_RE = re.compile(
    r"(?:gpt-image|dall-?e|imagen|flux|stable-diffusion|sdxl|midjourney|ideogram|kolors|wanx|cogview|kling|sora|veo|runway|seedream)",
    re.IGNORECASE,
)
_EXCLUDED_EMBED_RE = re.compile(
    r"(?:embedding|bge-|rerank|jina-embeddings|text-moderation|omni-moderation)",
    re.IGNORECASE,
)
_EXCLUDED_TTS_RE = re.compile(
    r"(?:\btts\b|tts-|cosyvoice|fish-speech|chattts|index-tts)",
    re.IGNORECASE,
)
_EXCLUDED_SPECIAL_RE = re.compile(
    r"(?:codex-auto-review)",
    re.IGNORECASE,
)
_VISION_LIKELY_RE = re.compile(
    r"(?:gpt-4o|gpt-4\.1|gpt-5|gpt-6|claude-3|claude-(?:sonnet|opus|haiku)-4|gemini|qwen.*vl|qvq|omni|vl\b|vision|pixtral|glm-4v|kimi|doubao.*(?:vision|pro|1\.5))",
    re.IGNORECASE,
)

_NATIVE_ASR_HOSTS: tuple[tuple[str, str, str], ...] = (
    ("siliconflow.cn", "FunAudioLLM/SenseVoiceSmall", "硅基流动原生支持 SenseVoice 语音转写"),
    ("api.groq.com", "whisper-large-v3-turbo", "Groq 原生支持 Whisper 高速语音转写"),
    ("api.openai.com", "gpt-4o-mini-transcribe", "OpenAI 官方原生支持语音转写"),
)


def classify_model_id(model_id: str) -> dict[str, Any]:
    """智能识别模型类别：区分语音转写(asr)、可用文本/多模态拆解(llm)与不适用模型(excluded)。"""
    mid = (model_id or "").strip()
    if not mid:
        return {"id": "", "kind": "excluded", "reason": "空模型 ID", "vision_likely": False}
    if _ASR_MODEL_RE.search(mid):
        return {"id": mid, "kind": "asr", "reason": "语音转写模型", "vision_likely": False}
    if _EXCLUDED_IMAGE_RE.search(mid):
        return {"id": mid, "kind": "excluded", "reason": "图像/视频生成模型", "vision_likely": False}
    if _EXCLUDED_EMBED_RE.search(mid):
        return {"id": mid, "kind": "excluded", "reason": "向量/重排/审核模型", "vision_likely": False}
    if _EXCLUDED_TTS_RE.search(mid):
        return {"id": mid, "kind": "excluded", "reason": "语音合成(TTS)模型", "vision_likely": False}
    if _EXCLUDED_SPECIAL_RE.search(mid):
        return {"id": mid, "kind": "excluded", "reason": "代码审查专用模型", "vision_likely": False}
    return {
        "id": mid,
        "kind": "llm",
        "reason": "",
        "vision_likely": bool(_VISION_LIKELY_RE.search(mid)),
    }


def _pick_best_llm_model(cur_model: str, models_list: list[dict[str, Any]]) -> str:
    cur = (cur_model or "").strip()
    if cur and classify_model_id(cur)["kind"] == "llm":
        return cur
    for item in models_list:
        mid = str(item.get("id") or "").strip()
        if mid and classify_model_id(mid)["kind"] == "llm":
            return mid
    return cur


def _enrich_channels_capabilities(channels_info: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """为每个共享渠道附加已过滤的可用拆解模型、ASR 模型列表，并探测可零配置复用的 ASR 渠道。"""
    active_id = str(channels_info.get("active_channel_id") or "default")
    raw_channels = list(channels_info.get("channels") or [])
    enriched_channels: list[dict[str, Any]] = []
    auto_asr_candidates: list[tuple[int, dict[str, Any]]] = []

    for ch in raw_channels:
        ch_copy = dict(ch)
        raw_models = list(ch.get("models") or [])
        llm_models: list[dict[str, Any]] = []
        asr_models: list[dict[str, Any]] = []
        excluded_models: list[dict[str, Any]] = []

        for m in raw_models:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            info = classify_model_id(mid)
            entry = {
                "id": mid,
                "name": str(m.get("name") or mid),
                "vision_likely": info["vision_likely"],
                "reason": info["reason"],
            }
            if info["kind"] == "llm":
                llm_models.append(entry)
            elif info["kind"] == "asr":
                asr_models.append(entry)
            else:
                excluded_models.append(entry)

        base_url = str(ch.get("base_url") or "").strip()
        host = (urlsplit(base_url).hostname or "").lower() if base_url else ""
        host_asr_hint = ""
        for domain_suffix, default_asr_model, reason_txt in _NATIVE_ASR_HOSTS:
            if host == domain_suffix or host.endswith("." + domain_suffix):
                host_asr_hint = reason_txt
                if not any(x["id"] == default_asr_model for x in asr_models):
                    asr_models.insert(0, {
                        "id": default_asr_model,
                        "name": default_asr_model,
                        "vision_likely": False,
                        "reason": reason_txt,
                    })
                break

        recommended_llm = _pick_best_llm_model(str(ch.get("model") or ""), raw_models)
        ch_copy["llm_models"] = llm_models
        ch_copy["asr_models"] = asr_models
        ch_copy["excluded_models"] = excluded_models
        ch_copy["excluded_count"] = len(excluded_models)
        ch_copy["recommended_llm_model"] = recommended_llm
        ch_copy["recommended_llm_vision_likely"] = bool(
            classify_model_id(recommended_llm).get("vision_likely")
        )

        if base_url and asr_models and (ch.get("api_key_set") or host in {"127.0.0.1", "localhost", "::1"}):
            priority = 0 if ch.get("id") == active_id else 1
            auto_asr_candidates.append((
                priority,
                {
                    "channel_id": ch["id"],
                    "channel_name": ch["display_name"],
                    "model": asr_models[0]["id"],
                    "reason": host_asr_hint or "该共享渠道包含可用语音转写模型",
                },
            ))

        enriched_channels.append(ch_copy)

    auto_asr_candidates.sort(key=lambda pair: pair[0])
    best_auto_asr = auto_asr_candidates[0][1] if auto_asr_candidates else None
    return {"active_channel_id": active_id, "channels": enriched_channels}, best_auto_asr


def _describe_asr_route(
    cfg: TranscriptSettings,
    channels_info: dict[str, Any],
    auto_asr: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if cfg.asr_mode == "subtitle_only":
        llm_desc = _describe_llm_route(cfg, channels_info)
        eff_vision_model = (cfg.vision_model or llm_desc.get("model") or "").strip()
        vision_likely = bool(classify_model_id(eff_vision_model).get("vision_likely")) if eff_vision_model else False
        return {
            "ready": True,
            "mode": "subtitle_only",
            "auto_reused": False,
            "fallback_vision": True,
            "vision_likely": vision_likely,
            "label": "仅字幕/画面抽帧（不识别音频，口播原稿请配语音转写）",
            "model": "",
            "reason": (
                ""
                if vision_likely or not eff_vision_model
                else f"当前模型（{eff_vision_model}）可能不支持画面识图，无字幕视频需配置语音转写 API"
            ),
        }
    if cfg.asr_mode == "multimodal_audio":
        llm_desc = _describe_llm_route(cfg, channels_info)
        model_id = str(llm_desc.get("model") or "").strip()
        from .asr import _is_likely_non_audio_model

        bad_audio_model = bool(model_id and _is_likely_non_audio_model(model_id))
        reason = llm_desc["reason"]
        if not reason and bad_audio_model:
            reason = (
                f"当前模型（{model_id}）不支持原生音频输入：阿里云百炼请切换为 qwen-omni-turbo / qwen3-omni-flash，"
                "或改用硅基流动 SenseVoice / 本地 Whisper 专业语音转写"
            )
        return {
            "ready": bool(llm_desc["ready"] and not bad_audio_model),
            "mode": "multimodal_audio",
            "auto_reused": False,
            "fallback_vision": False,
            "label": f"多模态音频直出 · {llm_desc['label']}",
            "model": model_id,
            "reason": reason,
        }
    channels = channels_info.get("channels") or []
    active_id = channels_info.get("active_channel_id") or "default"
    if cfg.asr_source == "channel":
        chosen_id = cfg.asr_channel_id or active_id
        ch = next((c for c in channels if c["id"] == chosen_id), None)
        if not ch:
            return {
                "ready": False,
                "mode": "openai_whisper",
                "auto_reused": False,
                "fallback_vision": False,
                "label": "ASR 所选共享渠道不存在",
                "model": cfg.asr_model,
                "reason": "请重新选择有效的共享模型渠道",
            }
        eff_model = cfg.asr_model
        if not eff_model and ch.get("asr_models"):
            eff_model = ch["asr_models"][0]["id"]
        ready = bool(ch.get("base_url") and eff_model)
        return {
            "ready": ready,
            "mode": "openai_whisper",
            "auto_reused": False,
            "fallback_vision": False,
            "label": f"{ch['display_name']} · {eff_model or '未填模型'}",
            "model": eff_model,
            "reason": "" if ready else "共享渠道尚未填写接口地址或未填写 ASR 模型名",
        }

    # 自定义 ASR 未填写地址时：优先自动复用支持 ASR 的共享渠道，否则走原生字幕+画面硬字幕视觉兜底
    if not cfg.asr_base_url:
        if auto_asr:
            return {
                "ready": True,
                "mode": "openai_whisper",
                "auto_reused": True,
                "fallback_vision": False,
                "label": f"自动复用「{auto_asr['channel_name']}」· {auto_asr['model']}",
                "model": auto_asr["model"],
                "reason": auto_asr["reason"],
            }
        llm_desc = _describe_llm_route(cfg, channels_info)
        eff_vision_model = (cfg.vision_model or llm_desc.get("model") or "").strip()
        vision_likely = bool(classify_model_id(eff_vision_model).get("vision_likely")) if eff_vision_model else False
        return {
            "ready": bool(llm_desc.get("ready")),
            "mode": "smart_fallback",
            "auto_reused": False,
            "fallback_vision": True,
            "vision_likely": vision_likely,
            "label": "免额外配置（原生字幕 + 画面字幕视觉识别兜底）",
            "model": "",
            "reason": (
                f"当前模型（{eff_vision_model}）可能不支持画面识图，无字幕口播视频请配置硅基流动/本地离线/Groq 语音 API"
                if llm_desc.get("ready") and eff_vision_model and not vision_likely
                else ("" if llm_desc.get("ready") else "可先用现有 AI 渠道提取带字幕/花字作品，或一键填入硅基流动语音 Key")
            ),
        }

    ready = bool(cfg.asr_base_url and cfg.asr_model)
    return {
        "ready": ready,
        "mode": "openai_whisper",
        "auto_reused": False,
        "fallback_vision": False,
        "label": f"{urlsplit(cfg.asr_base_url).hostname or cfg.asr_base_url} · {cfg.asr_model or '未填模型'}",
        "model": cfg.asr_model,
        "reason": "" if ready else "请补全语音转写模型名称",
    }


def _describe_llm_route(cfg: TranscriptSettings, channels_info: dict[str, Any]) -> dict[str, Any]:
    if not cfg.llm_enabled:
        return {
            "ready": False,
            "enabled": False,
            "source": cfg.llm_source,
            "label": "AI 精校拆解已关闭（仅输出原始转写稿）",
            "provider": "",
            "model": "",
            "reason": "",
        }
    channels = channels_info.get("channels") or []
    active_id = channels_info.get("active_channel_id") or "default"
    if cfg.llm_source == "channel":
        chosen_id = cfg.llm_channel_id or active_id
        ch = next((c for c in channels if c["id"] == chosen_id), None)
        if not ch:
            return {
                "ready": False,
                "enabled": True,
                "source": "channel",
                "label": "所选共享渠道不存在",
                "provider": "",
                "model": "",
                "reason": "所选共享渠道不存在，请刷新后重选",
            }
        fallback_model = ch.get("recommended_llm_model") or ch.get("model") or ""
        model = (cfg.llm_model_override or fallback_model).strip()
        ready = bool(ch.get("base_url") and model)
        return {
            "ready": ready,
            "enabled": True,
            "source": "channel",
            "label": f"{ch['display_name']} · {model or '未选模型'}",
            "provider": ch.get("provider") or "openai_compatible",
            "model": model,
            "channel_id": ch["id"],
            "channel_name": ch["display_name"],
            "reason": "" if ready else f"共享渠道「{ch['display_name']}」尚未配置接口地址或可用对话模型",
        }
    model = (cfg.llm_model or "").strip()
    ready = bool(cfg.llm_base_url and model)
    return {
        "ready": ready,
        "enabled": True,
        "source": "custom",
        "label": f"独立接口 · {model or '未填模型'}",
        "provider": cfg.llm_provider,
        "model": model,
        "channel_id": "",
        "channel_name": "独立自定义接口",
        "reason": "" if ready else "请填写 AI 解析独立接口地址与模型名称",
    }


def public_transcript_settings(cfg: TranscriptSettings | None = None) -> dict[str, Any]:
    cfg = cfg or get_transcript_settings()
    raw_channels = get_shared_channels_summary()
    channels_info, auto_asr = _enrich_channels_capabilities(raw_channels)
    data = cfg.model_dump(exclude={"asr_api_key", "llm_api_key"})
    data["asr_api_key_set"] = bool(cfg.asr_api_key)
    data["llm_api_key_set"] = bool(cfg.llm_api_key)
    data["presets"] = [p.model_dump() for p in all_analysis_presets(cfg)]
    data["ffmpeg_ready"] = bool(find_ffmpeg())
    data["system_proxy_detected"] = detect_system_proxy_url()
    data["ai_channels"] = channels_info
    data["auto_asr_candidate"] = auto_asr
    data["resolved"] = {
        "asr": _describe_asr_route(cfg, channels_info, auto_asr),
        "llm": _describe_llm_route(cfg, channels_info),
    }
    return data


def resolve_runtime_asr(
    *,
    draft: TranscriptSettingsUpdate | None = None,
) -> dict[str, Any]:
    """解析一次实际语音转写所需的完整连接字典（含密钥，仅内部运行时使用）。"""
    saved = get_transcript_settings()
    if draft is not None:
        values = draft.model_dump(exclude={"clear_asr_api_key", "clear_llm_api_key"})
        values["asr_api_key"] = _resolve_asr_key(draft, saved)
        values["llm_api_key"] = _resolve_llm_key(draft, saved)
        cfg = TranscriptSettings(**values)
    else:
        cfg = saved

    asr_model = cfg.asr_model
    auto_reused = False
    if cfg.asr_source == "channel":
        ch_settings: AgentSettings = get_agent_channel_settings(cfg.asr_channel_id or None)
        base_url = ch_settings.base_url
        api_key = ch_settings.api_key
        path_mode = ch_settings.api_path_mode
        provider_label = ch_settings.display_name or "共享渠道"
    elif cfg.asr_mode == "openai_whisper" and not cfg.asr_base_url:
        _, auto_asr = _enrich_channels_capabilities(get_shared_channels_summary())
        if auto_asr:
            ch_settings = get_agent_channel_settings(auto_asr["channel_id"])
            base_url = ch_settings.base_url
            api_key = ch_settings.api_key
            path_mode = ch_settings.api_path_mode
            asr_model = auto_asr["model"]
            provider_label = ch_settings.display_name or "共享渠道自动复用"
            auto_reused = True
        else:
            base_url = ""
            api_key = ""
            path_mode = cfg.asr_api_path_mode
            provider_label = ""
    else:
        base_url = cfg.asr_base_url
        api_key = cfg.asr_api_key
        path_mode = cfg.asr_api_path_mode
        provider_label = urlsplit(base_url).hostname or "custom_asr" if base_url else ""

    return {
        "mode": cfg.asr_mode,
        "base_url": base_url,
        "api_key": api_key,
        "api_path_mode": path_mode,
        "model": asr_model,
        "language": cfg.asr_language,
        "prompt": cfg.asr_prompt,
        "timeout": cfg.asr_timeout_seconds,
        "concurrency": cfg.asr_concurrency,
        "proxy_mode": cfg.proxy_mode,
        "proxy_url": cfg.proxy_url,
        "provider_label": provider_label,
        "auto_reused": auto_reused,
    }


def resolve_runtime_llm(
    *,
    cfg: TranscriptSettings | None = None,
    draft: TranscriptSettingsUpdate | None = None,
    channel_id_override: str = "",
    model_override: str = "",
    preset_id: str = "",
    extra_instruction: str = "",
) -> dict[str, Any] | None:
    """解析一次 AI 精校/拆解所需的完整模型连接与提示词参数。"""
    if draft is not None:
        saved = get_transcript_settings()
        values = draft.model_dump(exclude={"clear_asr_api_key", "clear_llm_api_key"})
        values["asr_api_key"] = _resolve_asr_key(draft, saved)
        values["llm_api_key"] = _resolve_llm_key(draft, saved)
        cfg = TranscriptSettings(**values)
    else:
        cfg = cfg or get_transcript_settings()

    if not cfg.llm_enabled and not (channel_id_override or model_override):
        return None

    preset = find_analysis_preset(preset_id or cfg.default_preset_id, cfg)
    use_channel = bool(channel_id_override) or cfg.llm_source == "channel"
    if use_channel:
        chosen_channel = (channel_id_override or cfg.llm_channel_id or "").strip() or None
        ch_settings: AgentSettings = get_agent_channel_settings(chosen_channel)
        provider = ch_settings.provider
        base_url = ch_settings.base_url
        api_key = ch_settings.api_key
        api_path_mode = ch_settings.api_path_mode
        raw_models = [{"id": m.id, "name": m.name} for m in (ch_settings.models or [])]
        smart_default_model = _pick_best_llm_model(ch_settings.model, raw_models)
        model = (model_override or cfg.llm_model_override or smart_default_model or "").strip()
        output_token_parameter = ch_settings.output_token_parameter
        source_label = ch_settings.display_name or (chosen_channel or "默认渠道")
    else:
        provider = cfg.llm_provider
        base_url = cfg.llm_base_url
        api_key = cfg.llm_api_key
        api_path_mode = cfg.llm_api_path_mode
        model = (model_override or cfg.llm_model or "").strip()
        output_token_parameter = cfg.llm_output_token_parameter
        source_label = "独立接口"

    if not (base_url and model):
        return None

    return {
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "api_path_mode": api_path_mode,
        "model": model,
        "output_token_parameter": output_token_parameter,
        "temperature": cfg.temperature,
        "max_output_tokens": cfg.max_output_tokens,
        "timeout": cfg.llm_timeout_seconds,
        "proxy_mode": cfg.proxy_mode,
        "proxy_url": cfg.proxy_url,
        "preset": preset,
        "custom_prompt": cfg.custom_prompt,
        "extra_instruction": (extra_instruction or "").strip(),
        "source_label": source_label,
    }


def resolve_runtime_vision(cfg: TranscriptSettings | None = None) -> dict[str, Any] | None:
    """解析图文与视频关键帧视觉提取路由（默认回退复用 LLM 渠道）。"""
    cfg = cfg or get_transcript_settings()
    if not cfg.vision_enabled:
        return None
    if cfg.vision_channel_id:
        ch_settings: AgentSettings = get_agent_channel_settings(cfg.vision_channel_id)
        model = (cfg.vision_model or ch_settings.model or "").strip()
        if not (ch_settings.base_url and model):
            return None
        return {
            "provider": ch_settings.provider,
            "base_url": ch_settings.base_url,
            "api_key": ch_settings.api_key,
            "api_path_mode": ch_settings.api_path_mode,
            "model": model,
            "output_token_parameter": ch_settings.output_token_parameter,
            "timeout": cfg.llm_timeout_seconds,
            "max_output_tokens": min(4096, max(1024, cfg.max_output_tokens)),
            "proxy_mode": cfg.proxy_mode,
            "proxy_url": cfg.proxy_url,
            "source_label": ch_settings.display_name or cfg.vision_channel_id,
        }
    base_llm = resolve_runtime_llm(cfg=cfg, model_override=cfg.vision_model)
    if not base_llm:
        return None
    return {
        "provider": base_llm["provider"],
        "base_url": base_llm["base_url"],
        "api_key": base_llm["api_key"],
        "api_path_mode": base_llm["api_path_mode"],
        "model": cfg.vision_model or base_llm["model"],
        "output_token_parameter": base_llm["output_token_parameter"],
        "timeout": cfg.llm_timeout_seconds,
        "max_output_tokens": min(4096, max(1024, cfg.max_output_tokens)),
        "proxy_mode": cfg.proxy_mode,
        "proxy_url": cfg.proxy_url,
        "source_label": base_llm["source_label"],
    }


def make_llm_connection(route: dict[str, Any]) -> ConnectionSettings:
    return ConnectionSettings(
        provider=route.get("provider") or "openai_compatible",
        base_url=route.get("base_url") or "",
        api_key=route.get("api_key") or "",
        api_path_mode=route.get("api_path_mode") or "auto",
    )
