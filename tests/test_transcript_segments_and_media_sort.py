"""Malformed stored segment times and media filenames must not crash.

openpyxl is a real dependency (requirements.txt) and is imported for
real here -- the Excel export test round-trips an actual .xlsx through
it. Only the heavy non-Excel app dependencies (DB/web/settings stack)
are stubbed so the pure helpers and the workbook builder can load, and
that stubbing is isolated with patch.dict(sys.modules) so sys.modules
is restored afterwards and no fake module leaks into other tests.
"""
import copy
from datetime import datetime
import importlib
from io import BytesIO
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook


def _stub(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module


def _load():
    # app.transcript.__init__ pulls the settings stack; load submodules
    # of a bare package pointing at the real directory.
    root = Path(__file__).resolve().parent.parent
    pkg = _stub("app.transcript")
    pkg.__path__ = [str(root / "app" / "transcript")]
    _stub("sqlmodel", select=lambda *a, **k: None)
    _stub("app.db", get_session=lambda: None)
    _stub(
        "app.models",
        **{
            name: object
            for name in (
                "AccountWork", "CommentRecord", "ContentRecord",
                "ContentTranscript", "DouyinAccount",
                "KeywordCollectionComment", "KeywordCollectionContent",
                "MonitorTarget", "ShareDownloadRecord",
            )
        },
    )
    media_prep = importlib.import_module("app.transcript.media_prep")

    # export.py: stub only its settings/copywriting config; app.reporting
    # and openpyxl load for real so the workbook bytes are genuine.
    _stub("app.ai_copywriting", PLATFORM_LABELS={"douyin": "抖音"})
    _stub(
        "app.transcript.config",
        find_analysis_preset=lambda preset_id: types.SimpleNamespace(
            name=f"预设:{preset_id}"
        ),
    )
    export = importlib.import_module("app.transcript.export")

    # contents.py imports the web/DB stack for two pure helpers.
    _stub("fastapi", HTTPException=type("HTTPException", (Exception,), {}))
    _stub(
        "pydantic",
        BaseModel=object,
        Field=lambda default=None, **k: default,
    )
    _stub("sqlalchemy", func=types.SimpleNamespace(), or_=lambda *a: None)
    _stub("app.runtime")
    _stub("app.platforms.tiktok", tiktok_display_text=lambda text: text)
    _stub("app.services.metadata")
    _stub("app.services.thumb_cache")
    _stub(
        "app.windowing",
        EXPLORER_WINDOW_CLASSES=(),
        bring_window_to_front=lambda *a, **k: None,
        capture_window_snapshot=lambda *a, **k: None,
    )
    contents = importlib.import_module("app.services.contents")
    return media_prep, export, contents


# Isolate every stub (and the modules loaded against them) so
# sys.modules is restored to its pre-import state; the loaded module
# objects stay usable through these references, and openpyxl above was
# imported for real before the isolation block.
with patch.dict(sys.modules):
    media_prep, export, contents = _load()


def _record(**overrides):
    fields = dict(
        id=7,
        platform="douyin",
        source_kind="monitor",
        author_name="作者甲",
        item_key="item-7",
        media_type="video",
        duration_seconds=12.34,
        extract_source="asr_api",
        analysis_preset="clean_copy",
        title="原标题",
        polished_text="精校正文",
        structured_json=json.dumps(
            {
                "summary": "摘要一",
                "hook": "钩子一",
                "keywords": ["关键词一", "关键词二"],
                "comment_insights": "评论关注点",
            },
            ensure_ascii=False,
        ),
        raw_transcript="原始逐字稿",
        visual_ocr_text="画面文字",
        local_media_path="/tmp/media/item-7.mp4",
        sidecar_md_path="/tmp/media/item-7.transcript.md",
        finished_at=datetime(2026, 12, 26, 10, 30, 0),
        updated_at=None,
        created_at=None,
    )
    fields.update(overrides)
    return types.SimpleNamespace(**fields)


class MalformedSegmentTimesTest(unittest.TestCase):
    def test_expand_tolerates_non_numeric_and_non_finite_times(self):
        segments = media_prep.expand_coarse_segments(
            [
                {"start": "abc", "end": None, "text": "第一句"},
                {"start": float("nan"), "end": float("inf"), "text": "第二句"},
                {"start": True, "end": "2.5", "text": "第三句"},
            ],
            total_duration=float("nan"),
        )
        self.assertEqual([s["text"] for s in segments], ["第一句", "第二句", "第三句"])
        for seg in segments:
            self.assertGreaterEqual(seg["start"], 0)
            self.assertGreater(seg["end"], seg["start"])

    def test_bool_start_end_and_total_duration_read_as_zero(self):
        segments = media_prep.expand_coarse_segments(
            [
                {"start": True, "end": True, "text": "甲"},
                {"start": False, "end": 2, "text": "乙"},
            ]
        )
        self.assertEqual(
            [(s["start"], s["end"]) for s in segments],
            [(0.0, 0.5), (0.0, 2.0)],
        )
        # A bool total_duration must not stretch a lone segment to 1s.
        single = media_prep.expand_coarse_segments(
            [{"start": 0, "end": 0, "text": "甲"}], total_duration=True
        )
        self.assertEqual([(s["start"], s["end"]) for s in single], [(0.0, 0.5)])
        # The export formatters apply the same rule.
        self.assertEqual(export.format_srt_timestamp(True), "00:00:00,000")
        self.assertEqual(export.format_srt_timestamp(False), "00:00:00,000")
        self.assertEqual(export.format_short_time(True), "00:00")

    def test_shared_reference_malformed_times_do_not_pollute(self):
        shared_dict = {"bad": 1}
        shared_list = [9]
        segments_in = [
            {"start": shared_dict, "end": shared_list, "text": "甲"},
            {"start": shared_list, "end": shared_dict, "text": "乙"},
            {"start": 1, "end": 2, "text": "丙"},
        ]
        snapshot = copy.deepcopy(segments_in)
        segments = media_prep.expand_coarse_segments(segments_in)
        self.assertEqual(
            [(s["start"], s["end"], s["text"]) for s in segments],
            [(0.0, 0.5, "甲"), (0.0, 0.5, "乙"), (1.0, 2.0, "丙")],
        )
        # Inputs and the shared objects are untouched.
        self.assertEqual(segments_in, snapshot)
        self.assertEqual(shared_dict, {"bad": 1})
        self.assertEqual(shared_list, [9])

        # The same segment dict object listed twice expands independently.
        shared_seg = {"start": "bad", "end": True, "text": "重复句"}
        expanded = media_prep.expand_coarse_segments([shared_seg, shared_seg])
        self.assertEqual(len(expanded), 2)
        self.assertIsNot(expanded[0], expanded[1])
        expanded[0]["start"] = 99.0
        self.assertEqual(expanded[1]["start"], 0.0)
        self.assertEqual(shared_seg, {"start": "bad", "end": True, "text": "重复句"})

    def test_render_srt_tolerates_bool_times_in_stored_json(self):
        rec = _record(
            segments_json=json.dumps(
                [{"start": True, "end": True, "text": "甲"}]
            ),
            duration_seconds=True,
            polished_text="",
            raw_transcript="",
            visual_ocr_text="",
        )
        self.assertEqual(
            export.render_transcript_srt(rec),
            "1\n00:00:00,000 --> 00:00:00,500\n甲\n",
        )


class ExcelWorkbookRoundTripTest(unittest.TestCase):
    def test_build_transcripts_workbook_round_trips_through_openpyxl(self):
        rows = [
            _record(),
            _record(
                id=8,
                author_name="作者乙",
                item_key="item-8",
                duration_seconds=True,  # malformed stored duration
                title="=2+5",  # must not become a formula
                structured_json="not json",
                local_media_path="",
                sidecar_md_path="",
                finished_at=None,
            ),
        ]
        data = export.build_transcripts_workbook(rows)
        self.assertTrue(data.startswith(b"PK\x03\x04"))  # real .xlsx zip

        wb = load_workbook(BytesIO(data))
        self.assertEqual(wb.sheetnames, ["文案提取总表"])
        ws = wb["文案提取总表"]
        self.assertEqual((ws.max_row, ws.max_column), (3, 19))
        self.assertEqual(ws.freeze_panes, "A2")
        self.assertEqual(ws.auto_filter.ref, "A1:S3")
        headers = [c.value for c in ws[1]]
        self.assertEqual(headers[0], "记录ID")
        self.assertEqual(headers[6], "时长(秒)")
        self.assertEqual(headers[-1], "完成时间")

        first = [c.value for c in ws[2]]
        self.assertEqual(first[0], 7)
        self.assertEqual(first[1], "抖音")
        self.assertEqual(first[3], "作者甲")
        self.assertEqual(first[4], "item-7")
        self.assertEqual(first[6], 12.3)
        self.assertEqual(first[9], "原标题")
        self.assertEqual(first[10], "精校正文")
        self.assertEqual(first[11], "关键词一, 关键词二")
        self.assertIn("【摘要】摘要一", first[13])
        self.assertIn("【钩子】钩子一", first[13])
        self.assertEqual(first[14], "原始逐字稿")
        self.assertTrue(first[16].startswith('=HYPERLINK("'))
        self.assertIn("item-7.mp4", first[16])
        self.assertEqual(first[18], "2026-12-26 10:30:00")

        second = [c.value for c in ws[3]]
        self.assertEqual(second[0], 8)
        self.assertEqual(second[6], 0.0)  # bool duration reads as 0
        self.assertEqual(second[9], "'=2+5")  # formula injection neutralised
        self.assertIsNone(second[16])  # empty path stays empty
        self.assertIsNone(second[18])

    def test_empty_workbook_round_trips_with_headers_only(self):
        wb = load_workbook(BytesIO(export.build_transcripts_workbook([])))
        ws = wb["文案提取总表"]
        self.assertEqual((ws.max_row, ws.max_column), (1, 19))
        self.assertEqual(ws["A1"].value, "记录ID")


class MediaSortKeyTest(unittest.TestCase):
    def test_unicode_digit_suffix_does_not_crash_sorting(self):
        # "²".isdigit() is True but int("²") raises ValueError.
        paths = [Path("work_².jpg"), Path("work_2.jpg"), Path("work_10.jpg")]
        ordered = sorted(paths, key=contents._content_media_sort_key)
        self.assertEqual([p.name for p in ordered[:2]], ["work_2.jpg", "work_10.jpg"])


if __name__ == "__main__":
    unittest.main()
