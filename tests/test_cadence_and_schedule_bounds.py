"""Absurd intervals and schedule years must not crash the scheduler.

A corrupt interval (inf/NaN/huge) used to raise OverflowError from
timedelta, or read as zero and make the task due on every poll.
A schedule at the edge of the calendar raised OverflowError instead of
the ValueError callers handle for invalid appointment times.
"""
from __future__ import annotations

import importlib.util
import unittest
from datetime import datetime, timedelta
from pathlib import Path


def _load_cadence():
    # Load by path: app.engine.__init__ pulls in the whole monitor stack.
    path = Path(__file__).resolve().parent.parent / "app" / "engine" / "cadence.py"
    spec = importlib.util.spec_from_file_location("cadence_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cadence = _load_cadence()
NOW = datetime(2026, 12, 28, 12, 0, 0)


class PeriodicDeadlineBoundsTest(unittest.TestCase):
    def test_non_finite_and_huge_intervals_are_bounded(self):
        for bad in (float("inf"), float("nan"), 1e18):
            deadline = cadence.periodic_deadline(NOW, bad, key="k", jitter=0.1)
            self.assertGreater(deadline, NOW + timedelta(days=365))

    def test_non_finite_first_spread_is_bounded(self):
        deadline = cadence.periodic_deadline(
            None, 60, key="k", jitter=0.0, created_at=NOW,
            first_spread_seconds=float("inf"),
        )
        self.assertGreaterEqual(deadline, NOW)

    def test_normal_interval_unchanged(self):
        deadline = cadence.periodic_deadline(NOW, 3600, key="k", jitter=0.0)
        self.assertEqual(deadline, NOW + timedelta(hours=1))


class ParseScheduleBoundsTest(unittest.TestCase):
    def test_calendar_edge_years_are_value_errors(self):
        from app.scheduling import parse_schedule

        for value in ("0001-01-01T00:00", "9999-12-31T23:59-12:00"):
            with self.assertRaises(ValueError):
                parse_schedule(value)

    def test_normal_schedule_unchanged(self):
        from app.scheduling import parse_schedule

        self.assertEqual(
            parse_schedule("2026-12-28T20:00"), datetime(2026, 12, 28, 12, 0)
        )


if __name__ == "__main__":
    unittest.main()
