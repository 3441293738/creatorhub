"""编译器统一上下文、取消句柄注册与标准产物结构定义。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
import subprocess
import threading
from typing import Any, Callable

from ..config import RemixSettings
from ..schema import RemixSpec


class RemixCompileError(RuntimeError):
    """二创编译或 FFmpeg 渲染异常。"""


class RemixCanceledError(RemixCompileError):
    """用户主动取消渲染任务。"""


@dataclass
class SynthesizedVoiceClip:
    """单分镜已合成的本地 TTS 语音片段描述。"""
    scene_id: str
    audio_path: Path
    duration_sec: float
    cached: bool = False
    chars: int = 0


@dataclass
class CompileContext:
    project_id: int
    job_id: int
    job_kind: str  # render_video | render_preview | export_jianying | render_variants
    spec: RemixSpec
    settings: RemixSettings
    project_dir: Path
    cache_dir: Path
    tts_clips: dict[str, SynthesizedVoiceClip] = field(default_factory=dict)
    jianying_target_dir: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)
    on_progress: Callable[[float, str], None] | None = None
    _proc_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _active_procs: set[subprocess.Popen] = field(default_factory=set, repr=False)

    def check_canceled(self) -> None:
        if self.cancel_event.is_set():
            raise RemixCanceledError("渲染任务已取消")

    def report(self, pct: float, stage: str) -> None:
        if self.on_progress is not None:
            try:
                self.on_progress(max(0.0, min(99.5, round(float(pct), 1))), stage)
            except Exception:
                pass

    def register_proc(self, proc: subprocess.Popen) -> None:
        with self._proc_lock:
            self._active_procs.add(proc)
        if self.cancel_event.is_set():
            self.kill_active_procs()

    def unregister_proc(self, proc: subprocess.Popen) -> None:
        with self._proc_lock:
            self._active_procs.discard(proc)

    def kill_active_procs(self) -> None:
        with self._proc_lock:
            procs = list(self._active_procs)
            self._active_procs.clear()
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass


@dataclass
class CompileResult:
    output_paths: list[str]
    cover_path: str = ""
    subtitle_path: str = ""
    duration_seconds: float = 0.0
    file_size_bytes: int = 0
    encoder_used: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class TargetCompiler(ABC):
    @abstractmethod
    def compile(self, ctx: CompileContext) -> CompileResult:
        raise NotImplementedError
