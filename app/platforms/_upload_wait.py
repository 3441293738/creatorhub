"""Shared progress-aware upload/transcode wait budget & network liveness helpers."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable, Sequence, Tuple

DEFAULT_UPLOAD_TIMEOUT_SECONDS = 900

DEFAULT_UPLOAD_URL_KEYWORDS: Tuple[str, ...] = (
    "upload",
    "vod",
    "/tos/",
    "tos-",
    "chunk",
    "partnumber",
    "applyupload",
    "commitupload",
    "rupload",
    "media/upload",
    "upos",
    "biliup",
    "myqcloud",
    "sns-video",
    "googleapis.com/upload",
    "youtube.com/upload",
    "video-upload",
    "transcode",
)

_TELEMETRY_URL_EXCLUSIONS: Tuple[str, ...] = (
    "app_log",
    "/monitor/",
    "/collect",
    "telemetry",
    "metrics",
    "/log/",
    "mcs.",
    "mon.",
    "analytics",
    "beacon",
)


def _now() -> float:
    return time.monotonic()


def format_media_size(paths: Iterable[str | Path]) -> str:
    """Return a concise human-readable total size for existing local media files."""
    total = 0
    for item in paths or ():
        if not item:
            continue
        try:
            p = Path(item)
            if p.is_file():
                total += int(p.stat().st_size)
        except OSError:
            continue
    if total <= 0:
        return ""
    if total < 1024 * 1024:
        return f"{max(1, round(total / 1024))} KB"
    mb = total / (1024 * 1024)
    if mb < 1024:
        return f"{mb:.1f} MB"
    return f"{mb / 1024:.2f} GB"


def compute_upload_budget(
    upload_timeout_seconds: int | float | None,
    *,
    default_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
    min_hard: float = 30.0,
    stall_ratio: float = 0.35,
    min_stall: float = 120.0,
    max_stall: float = 240.0,
) -> Tuple[float, float]:
    """Compute ``(hard_cap_seconds, stall_timeout_seconds)`` for an upload wait loop.

    * ``hard_cap_seconds`` honors the configured upper bound so large files on
      slow lines can complete while progress keeps advancing.
    * ``stall_timeout_seconds`` stops genuinely stuck/disconnected uploads early
      without monopolizing the browser publish queue until the full hard cap.
    """
    raw = float(default_seconds if upload_timeout_seconds is None else upload_timeout_seconds)
    hard_cap = max(float(min_hard), raw)
    stall_timeout = min(hard_cap, max(float(min_stall), min(float(max_stall), hard_cap * float(stall_ratio))))
    return hard_cap, stall_timeout


class UploadProgressTracker:
    """Dual-threshold upload/transcode wait tracker (stall timeout + hard cap)."""

    def __init__(
        self,
        upload_timeout_seconds: int | float | None = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
        *,
        default_seconds: int = DEFAULT_UPLOAD_TIMEOUT_SECONDS,
        min_hard: float = 30.0,
        stall_ratio: float = 0.35,
        min_stall: float = 120.0,
        max_stall: float = 240.0,
    ) -> None:
        self.hard_cap, self.stall_timeout = compute_upload_budget(
            upload_timeout_seconds,
            default_seconds=default_seconds,
            min_hard=min_hard,
            stall_ratio=stall_ratio,
            min_stall=min_stall,
            max_stall=max_stall,
        )
        now = _now()
        self.started_at: float = now
        self.last_activity_at: float = now
        self.last_signature: str = ""
        self.last_phase: str = ""
        self.last_label: str = ""
        self.saw_progress: bool = False
        self.progress_events: int = 0

    def elapsed(self, now: float | None = None) -> float:
        ts = _now() if now is None else float(now)
        return max(0.0, ts - self.started_at)

    def idle(self, now: float | None = None) -> float:
        ts = _now() if now is None else float(now)
        return max(0.0, ts - self.last_activity_at)

    def note_activity(
        self,
        signature: str = "",
        *,
        phase: str = "",
        label: str = "",
        now: float | None = None,
    ) -> bool:
        """Record observed DOM/API progress; resets the stall timer when state advances."""
        ts = _now() if now is None else float(now)
        clean_sig = str(signature or "").strip()
        clean_phase = str(phase or "").strip()
        clean_label = str(label or "").strip()

        advanced = False
        if clean_sig and clean_sig != self.last_signature:
            self.last_signature = clean_sig
            advanced = True
        if clean_phase and clean_phase != self.last_phase:
            self.last_phase = clean_phase
            advanced = True
        if clean_label:
            self.last_label = clean_label

        if advanced:
            self.last_activity_at = ts
            self.saw_progress = True
            self.progress_events += 1
        return advanced

    def note_pulse(
        self,
        *,
        phase: str = "",
        label: str = "",
        now: float | None = None,
    ) -> None:
        """Record a non-DOM upload activity pulse (e.g. media chunk upload request)."""
        ts = _now() if now is None else float(now)
        self.last_activity_at = ts
        self.saw_progress = True
        self.progress_events += 1
        if phase and not self.last_phase:
            self.last_phase = str(phase).strip()
        if label and not self.last_label:
            self.last_label = str(label).strip()

    def pause_stall(self, now: float | None = None) -> None:
        """Keep stall timer fresh while waiting on manual user action (e.g. captcha)."""
        ts = _now() if now is None else float(now)
        self.last_activity_at = ts

    def timeout_reason(self, now: float | None = None) -> str:
        """Return ``'hard_cap'``, ``'stalled'``, or ``''`` if waiting should continue."""
        ts = _now() if now is None else float(now)
        if self.elapsed(ts) >= self.hard_cap:
            return "hard_cap"
        if self.idle(ts) >= self.stall_timeout:
            return "stalled"
        return ""


class UploadNetworkMonitor:
    """Lightweight Playwright request listener detecting active media chunk uploads."""

    def __init__(
        self,
        page,
        *,
        url_keywords: Sequence[str] = DEFAULT_UPLOAD_URL_KEYWORDS,
        min_content_length: int = 32768,
    ) -> None:
        self._page = page
        self._keywords = tuple(str(k).lower() for k in (url_keywords or ()) if k)
        self._min_content_length = max(0, int(min_content_length))
        self.events: int = 0
        self._seen_events: int = 0
        self.last_event_at: float = 0.0
        self._attached: bool = False

        def _handle_req(req) -> None:
            try:
                method = str(getattr(req, "method", "") or "").upper()
                if method not in ("PUT", "POST"):
                    return
                url = str(getattr(req, "url", "") or "").lower()
                if any(ex in url for ex in _TELEMETRY_URL_EXCLUSIONS):
                    return
                if method == "PUT":
                    self.events += 1
                    self.last_event_at = _now()
                    return
                if any(kw in url for kw in self._keywords):
                    self.events += 1
                    self.last_event_at = _now()
                    return
                headers = getattr(req, "headers", None)
                if isinstance(headers, dict):
                    cl = headers.get("content-length") or headers.get("Content-Length") or ""
                    if str(cl).isdigit() and int(cl) >= self._min_content_length:
                        self.events += 1
                        self.last_event_at = _now()
            except Exception:
                pass

        self._handler = _handle_req
        try:
            page.on("request", self._handler)
            page.on("requestfinished", self._handler)
            self._attached = True
        except Exception:
            self._attached = False

    def consume_new(self) -> bool:
        """Return True if at least one new upload chunk event arrived since last check."""
        if self.events > self._seen_events:
            self._seen_events = self.events
            return True
        return False

    def detach(self) -> None:
        if not self._attached:
            return
        self._attached = False
        for ev in ("request", "requestfinished"):
            try:
                self._page.remove_listener(ev, self._handler)
            except Exception:
                pass


def attach_upload_activity_monitor(
    page,
    *,
    url_keywords: Sequence[str] = DEFAULT_UPLOAD_URL_KEYWORDS,
    min_content_length: int = 32768,
) -> UploadNetworkMonitor:
    return UploadNetworkMonitor(
        page,
        url_keywords=url_keywords,
        min_content_length=min_content_length,
    )
