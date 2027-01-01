import json
import unittest

from fastapi import HTTPException

from app.event_center import merge_and_validate_headers, normalize_timeout, parse_headers
from app.progress_hub import ProgressHub


class ProgressNumericTest(unittest.TestCase):
    def test_malformed_and_non_finite_numbers_do_not_crash_or_emit_invalid_json(self):
        hub = ProgressHub()
        task = hub.upsert("t", status="running", current=5, total=10)
        self.assertEqual(task["percent"], 50.0)
        task = hub.upsert(
            "t", status="running", current=float("inf"), total="abc",
            percent=float("nan"), speed_bps=float("inf"), eta_seconds=float("nan"),
        )
        # Last good values are kept; nothing non-finite reaches the snapshot.
        self.assertEqual((task["current"], task["total"], task["percent"]), (5, 10, 50.0))
        self.assertIsNone(task["speed_bps"])
        self.assertIsNone(task["eta_seconds"])
        json.dumps(task, allow_nan=False)

    def test_percent_is_clamped_and_negative_counts_floor_at_zero(self):
        hub = ProgressHub()
        task = hub.upsert("t", status="running", percent=250, current=-3, total=10)
        self.assertEqual(task["percent"], 100.0)
        self.assertEqual(task["current"], 0)


class WebhookHeaderTest(unittest.TestCase):
    def test_normalize_timeout_tolerates_non_finite_and_bool(self):
        self.assertEqual(normalize_timeout(float("inf")), 10)
        self.assertEqual(normalize_timeout(float("nan")), 10)
        self.assertEqual(normalize_timeout(True), 10)
        self.assertEqual(normalize_timeout(5), 5)

    def test_duplicate_case_variant_and_non_scalar_headers_rejected(self):
        with self.assertRaises(HTTPException):
            merge_and_validate_headers({}, {"X-A": "1", "x-a": "2"})
        for value in ({"b": 1}, ["x"], True):
            with self.assertRaises(HTTPException):
                merge_and_validate_headers({}, {"X-A": value})

    def test_stored_reserved_and_duplicate_headers_are_dropped(self):
        parsed = parse_headers(
            '{"Host": "evil", "X-CreatorHub-Signature-256": "fake",'
            ' "x-a": "1", "X-A": "2", "X-B": "ok"}'
        )
        self.assertEqual(parsed, {"x-a": "1", "X-B": "ok"})


if __name__ == "__main__":
    unittest.main()
