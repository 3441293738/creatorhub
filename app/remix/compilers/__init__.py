"""TargetCompiler 多目标后端编译器集合（MP4 成片 / 极速样片 / 剪映本地草稿 / 矩阵多号派生变体）。"""
from __future__ import annotations

from .base import CompileContext, CompileResult, RemixCanceledError, RemixCompileError, TargetCompiler
from .carousel import CarouselCompiler
from .ffmpeg_video import FFmpegVideoCompiler
from .jianying import JianyingDraftCompiler
from .variants import MatrixVariantCompiler

__all__ = [
    "CarouselCompiler",
    "CompileContext",
    "CompileResult",
    "FFmpegVideoCompiler",
    "JianyingDraftCompiler",
    "MatrixVariantCompiler",
    "RemixCanceledError",
    "RemixCompileError",
    "TargetCompiler",
]
