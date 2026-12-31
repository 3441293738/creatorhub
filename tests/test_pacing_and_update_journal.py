import json
import math
import tempfile
import unittest
from pathlib import Path

from app.pacing import PagePacer, jitter_delay
from desktop.launcher import recover_interrupted_update
from desktop.update_delta import read_journal


class PacingBoundsTest(unittest.TestCase):
    def test_non_finite_and_huge_delays_are_bounded(self):
        for base in (math.inf, 1e308):
            delay = jitter_delay(base, ratio=math.nan, min_delay=math.inf)
            self.assertTrue(math.isfinite(delay))
            self.assertLessEqual(delay, 3600.0)
        self.assertEqual(jitter_delay(math.nan), 0.0)
        self.assertLessEqual(jitter_delay(10.0, max_delay=math.nan), 3600.0)

    def test_page_pacer_tolerates_reversed_long_pause_ranges(self):
        pacer = PagePacer(math.inf, long_pause_every=(7, 4),
                          long_pause_range=(3.6, 1.6))
        self.assertEqual(pacer.base, 3600.0)
        self.assertEqual(pacer._long_pause_every, (4, 7))
        self.assertEqual(pacer._long_pause_range, (1.6, 3.6))

    def test_page_pacer_tolerates_malformed_long_pause_config(self):
        for every in ((math.inf, 7), (math.nan, 7), ("x", 7), (7,), 7, (0, 7)):
            pacer = PagePacer(0.6, long_pause_every=every)
            self.assertIsNone(pacer._long_pause_every, every)
            self.assertEqual(pacer._next_long_pause, 0)
        for bad_range in (None, (1.6,), "x"):
            pacer = PagePacer(0.6, long_pause_range=bad_range)
            self.assertEqual(pacer._long_pause_range, (1.6, 3.6), bad_range)


class UpdateJournalTest(unittest.TestCase):
    def _home_with_journal(self, content):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        runtime = home / "runtime"
        runtime.mkdir()
        (runtime / "update-transaction.json").write_text(content, encoding="utf-8")
        return home

    def test_corrupt_journal_is_value_error_not_attribute_error(self):
        for content in ("[]", "not json", '{"schema": 1, "attempt": 3}'):
            with self.assertRaises(ValueError):
                read_journal(self._home_with_journal(content))

    def test_unknown_phase_is_rejected(self):
        attempt = "update-" + "a" * 32
        journal = {
            "schema": 1, "attempt": attempt, "phase": "bogus", "version": "1.2.3",
            "install_dir": "/tmp/app",
            "candidate": f"/tmp/.CreatorHub-next-{attempt}",
            "previous": f"/tmp/.CreatorHub-previous-{attempt}",
        }
        with self.assertRaises(ValueError):
            read_journal(self._home_with_journal(json.dumps(journal)))

    def test_launcher_reports_corrupt_journal_in_plain_words(self):
        home = self._home_with_journal("[]")
        with self.assertRaisesRegex(RuntimeError, "完整安装包"):
            recover_interrupted_update(home)


if __name__ == "__main__":
    unittest.main()
