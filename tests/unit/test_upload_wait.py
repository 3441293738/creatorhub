import os
from types import SimpleNamespace

import pytest

from app.platforms._upload_wait import (
    UploadNetworkMonitor,
    UploadProgressTracker,
    attach_upload_activity_monitor,
    compute_upload_budget,
    format_media_size,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "configured, expected",
    [
        (None, (900.0, 240.0)),
        (60, (60.0, 60.0)),
        (10, (30.0, 30.0)),
        (300, (300.0, 120.0)),
        (1000, (1000.0, 240.0)),
    ],
)
def test_compute_upload_budget(configured, expected):
    assert compute_upload_budget(configured) == expected


def _tracker(seconds: int = 900) -> UploadProgressTracker:
    """构造 tracker 并把时钟固定为 0，避免大浮点时间戳在阈值边界处产生舍入误差。"""
    tracker = UploadProgressTracker(seconds)
    tracker.started_at = 0.0
    tracker.last_activity_at = 0.0
    return tracker


@pytest.mark.unit
def test_tracker_stall_timeout_and_activity_reset():
    tracker = _tracker()
    t0 = 0.0

    assert tracker.timeout_reason(t0 + 10) == ""
    assert tracker.note_activity("10%", phase="uploading", label="10%", now=t0 + 10) is True
    assert tracker.saw_progress is True
    assert tracker.progress_events == 1
    assert tracker.last_label == "10%"

    # 到达停滞阈值
    assert tracker.timeout_reason(t0 + 10 + 239) == ""
    assert tracker.timeout_reason(t0 + 10 + 240) == "stalled"

    # 进度推进后重新计时
    assert tracker.note_activity("20%", now=t0 + 300) is True
    assert tracker.timeout_reason(t0 + 300 + 240) == "stalled"


@pytest.mark.unit
def test_tracker_ignores_repeated_signature():
    tracker = _tracker()
    t0 = 0.0

    assert tracker.note_activity("10%", now=t0 + 10) is True
    assert tracker.note_activity("10%", now=t0 + 20) is False
    assert tracker.progress_events == 1
    assert tracker.idle(t0 + 20) == 10


@pytest.mark.unit
def test_tracker_pulse_and_pause_stall_reset_idle():
    tracker = _tracker()
    t0 = 0.0

    tracker.note_pulse(phase="uploading", now=t0 + 100)
    assert tracker.saw_progress is True
    assert tracker.progress_events == 1
    assert tracker.idle(t0 + 100) == 0

    tracker.pause_stall(now=t0 + 200)
    assert tracker.timeout_reason(t0 + 200 + 239) == ""
    assert tracker.timeout_reason(t0 + 200 + 240) == "stalled"


@pytest.mark.unit
def test_tracker_hard_cap_wins_over_recent_activity():
    tracker = _tracker()
    t0 = 0.0
    tracker.note_pulse(now=t0 + 899)
    assert tracker.timeout_reason(t0 + 900) == "hard_cap"


@pytest.mark.unit
def test_format_media_size(tmp_path):
    assert format_media_size([]) == ""
    assert format_media_size([tmp_path / "missing.mp4"]) == ""

    small = tmp_path / "small.bin"
    small.write_bytes(b"x" * 500)
    assert format_media_size([small]) == "1 KB"

    medium = tmp_path / "medium.bin"
    medium.write_bytes(b"x" * (1536 * 1024))
    assert format_media_size([medium]) == "1.5 MB"

    large = tmp_path / "large.bin"
    large.touch()
    os.truncate(large, 2 * 1024**3)
    assert format_media_size([large]) == "2.00 GB"


class _FakePage:
    def __init__(self):
        self.listeners: dict[str, list] = {}

    def on(self, event, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event, handler):
        self.listeners[event].remove(handler)


def _fire(page: _FakePage, request, event: str = "request") -> None:
    for handler in list(page.listeners.get(event, [])):
        handler(request)


@pytest.mark.unit
def test_upload_monitor_counts_chunk_requests():
    page = _FakePage()
    monitor = UploadNetworkMonitor(page)
    try:
        _fire(page, SimpleNamespace(method="PUT", url="https://cdn.example.com/chunk", headers={}))
        assert monitor.consume_new() is True
        assert monitor.consume_new() is False

        _fire(page, SimpleNamespace(method="POST", url="https://api.example.com/upload", headers={}))
        assert monitor.consume_new() is True
    finally:
        monitor.detach()


@pytest.mark.unit
def test_upload_monitor_ignores_telemetry_and_small_posts():
    page = _FakePage()
    monitor = UploadNetworkMonitor(page)
    try:
        _fire(page, SimpleNamespace(method="POST", url="https://analytics.example.com/collect", headers={}))
        assert monitor.consume_new() is False

        _fire(page, SimpleNamespace(
            method="POST",
            url="https://api.example.com/event",
            headers={"content-length": "1024"},
        ))
        assert monitor.consume_new() is False

        _fire(page, SimpleNamespace(
            method="POST",
            url="https://api.example.com/event",
            headers={"content-length": "40000"},
        ))
        assert monitor.consume_new() is True
    finally:
        monitor.detach()


@pytest.mark.unit
def test_upload_monitor_detach_stops_counting():
    page = _FakePage()
    monitor = attach_upload_activity_monitor(page)
    monitor.detach()
    _fire(page, SimpleNamespace(method="PUT", url="https://cdn.example.com/chunk", headers={}))
    assert monitor.consume_new() is False
