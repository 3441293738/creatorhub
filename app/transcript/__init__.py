"""全平台视频/图文内容文案提取与 AI 解析引擎。

采用三层解耦架构：
1. media_prep：原生字幕探测与解析、FFmpeg 无黑框抽音与静音切片、图文/关键帧压缩采样、SHA-256 去重；
2. asr：标准 OpenAI 兼容 `/audio/transcriptions` 转写（含免 Key 本地服务）及多模态视觉/音频直出；
3. analyzer：复用共享模型渠道（三协议）结合作品描述与高赞评论进行精校、爆款拆解、分镜脚本与二创改写。
"""
from __future__ import annotations

from .config import (
    BUILTIN_ANALYSIS_PRESETS,
    TRANSCRIPT_SETTINGS_KEY,
    AnalysisPreset,
    TranscriptSettings,
    TranscriptSettingsUpdate,
    all_analysis_presets,
    find_analysis_preset,
    get_transcript_settings,
    public_transcript_settings,
    resolve_runtime_asr,
    resolve_runtime_llm,
    resolve_runtime_vision,
    save_transcript_settings,
)

__all__ = [
    "AnalysisPreset",
    "BUILTIN_ANALYSIS_PRESETS",
    "TRANSCRIPT_SETTINGS_KEY",
    "TranscriptSettings",
    "TranscriptSettingsUpdate",
    "all_analysis_presets",
    "find_analysis_preset",
    "get_transcript_settings",
    "public_transcript_settings",
    "resolve_runtime_asr",
    "resolve_runtime_llm",
    "resolve_runtime_vision",
    "save_transcript_settings",
]
