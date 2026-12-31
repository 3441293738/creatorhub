"""Malformed platform numbers must not crash notifications or the feed report.

Platform JSON can carry values like 1e999 (parsed as float infinity) and
millisecond timestamps; both used to raise OverflowError/ValueError while
formatting a monitor notification or exporting the feed-works workbook.
"""
from __future__ import annotations

import datetime
import importlib
import io
import sys
import types
import unittest
from unittest import mock

from openpyxl import load_workbook


def _load_monitor_notify():
    """Import app.monitor_notify with its heavy deps stubbed, isolated."""
    fastapi = types.ModuleType("fastapi")
    fastapi.HTTPException = type("HTTPException", (Exception,), {})
    sqlmodel = types.ModuleType("sqlmodel")
    sqlmodel.select = lambda *a, **k: None
    models = types.ModuleType("app.models")
    models.NotificationChannel = object
    stubs = {"fastapi": fastapi, "sqlmodel": sqlmodel, "app.models": models}
    import app

    # patch.dict restores sys.modules, but importing a submodule also sets
    # it as an attribute on the package; save/restore that too so the
    # stub-loaded module does not leak into other tests.
    missing = object()
    saved_attr = getattr(app, "monitor_notify", missing)
    try:
        with mock.patch.dict(sys.modules, stubs):
            sys.modules.pop("app.monitor_notify", None)
            return importlib.import_module("app.monitor_notify")
    finally:
        if saved_attr is missing:
            if hasattr(app, "monitor_notify"):
                delattr(app, "monitor_notify")
        else:
            app.monitor_notify = saved_attr


class NotifyFormatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notify = _load_monitor_notify()

    def test_non_finite_counts_and_durations_read_as_empty(self):
        for bad in (float("inf"), float("-inf"), float("nan")):
            self.assertEqual(self.notify._fmt_count(bad), "0")
            self.assertEqual(self.notify._fmt_duration(bad), "")
            self.assertEqual(self.notify._fmt_bj_time(bad), "")

    def test_clean_channel_ids_skips_non_finite(self):
        bad = [float("inf"), float("-inf"), float("nan")]
        self.assertEqual(self.notify.clean_channel_ids(bad), [])
        self.assertEqual(
            self.notify.clean_channel_ids([3, *bad, "4", 3, 0, -1, None, "x"]),
            [3, 4],
        )

    def test_normal_values_still_format(self):
        self.assertEqual(self.notify._fmt_count(12345), "1.2万")
        self.assertEqual(self.notify._fmt_duration(65), "1:05")
        self.assertEqual(self.notify._fmt_bj_time(1735689600), "01-01 08:00")


class TimestampGuardTest(unittest.TestCase):
    def test_non_finite_timestamp_reads_as_none(self):
        from app.reporting import _timestamp

        for bad in (float("inf"), float("-inf"), float("nan")):
            self.assertIsNone(_timestamp(bad))


class FeedReportTest(unittest.TestCase):
    def _work(self, publish_time):
        return {
            "id": 1, "platform": "douyin", "item_id": "x", "desc": "t",
            "author_name": "a", "media_type": "video",
            "publish_time": publish_time, "like_count": 1,
            "comment_count": 0, "collect_count": 0, "share_count": 0,
            "play_count": 0, "discovery_count": 1,
            "distinct_account_count": 1, "first_seen_at": None,
            "last_seen_at": None, "download_status": "done", "source_url": "",
        }

    def test_millisecond_publish_time_does_not_crash_export(self):
        from app.reporting import build_feed_works_report

        data = build_feed_works_report([self._work(1735689600000)], [])
        sheet = load_workbook(io.BytesIO(data)).worksheets[0]
        rows = list(sheet.iter_rows(values_only=True))
        # The publish-time cell (column F) is blank rather than a wrong date.
        self.assertEqual(rows[1][5], None)

    def test_second_publish_time_still_exports(self):
        from app.reporting import build_feed_works_report

        # Mid-year, midday UTC: no timezone shifts this across a year edge.
        publish_time = 1751371200  # 2025-07-01 12:00 UTC
        data = build_feed_works_report([self._work(publish_time)], [])
        sheet = load_workbook(io.BytesIO(data)).worksheets[0]
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(
            rows[1][5], datetime.datetime.fromtimestamp(publish_time)
        )


if __name__ == "__main__":
    unittest.main()
