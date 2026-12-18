"""Unit tests for text-material support in app/agent/media.py list_images_in_roots.

Loads media.py directly by path so the tests do not depend on the full app
package (the module's top level is stdlib-only).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

_MEDIA_PATH = Path(__file__).resolve().parent.parent / "app" / "agent" / "media.py"
_spec = importlib.util.spec_from_file_location("creatorhub_agent_media", _MEDIA_PATH)
media = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = media
_spec.loader.exec_module(media)


class ListImagesInRootsTextTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        (self.root / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        (self.root / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        (self.root / "copy.txt").write_text("小红书文案正文", encoding="utf-8")
        (self.root / "notes.md").write_text("# 标题\n正文内容", encoding="utf-8")
        (self.root / "ignore.exe").write_bytes(b"MZ")
        (self.root / "big.txt").write_bytes(b"x" * (media.MAX_TEXT_FILE_BYTES + 1))
        (self.root / "long.md").write_text("文" * 2000, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _kinds(self, media_type: str) -> dict[str, dict]:
        result = media.list_images_in_roots(allowed_roots=[self.root], media_type=media_type, limit=50)
        return {item["name"]: item for item in result["files"]}

    def test_all_returns_image_video_and_text(self) -> None:
        items = self._kinds("all")
        self.assertEqual(items["photo.jpg"]["kind"], "image")
        self.assertEqual(items["clip.mp4"]["kind"], "video")
        self.assertEqual(items["copy.txt"]["kind"], "text")
        self.assertEqual(items["notes.md"]["kind"], "text")
        self.assertNotIn("ignore.exe", items)

    def test_text_only_returns_text_with_preview(self) -> None:
        items = self._kinds("text")
        self.assertEqual(set(items), {"copy.txt", "notes.md", "long.md"})
        self.assertIn("小红书文案正文", items["copy.txt"]["preview"])

    def test_preview_is_truncated(self) -> None:
        items = self._kinds("text")
        self.assertLessEqual(len(items["long.md"]["preview"]), media.TEXT_PREVIEW_CHARS)
        self.assertTrue(items["long.md"]["preview_truncated"])
        self.assertFalse(items["copy.txt"]["preview_truncated"])

    def test_preview_exactly_at_limit_is_not_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "exact.txt").write_text("文" * media.TEXT_PREVIEW_CHARS, encoding="utf-8")
            result = media.list_images_in_roots(allowed_roots=[root], media_type="text")
            (item,) = result["files"]
            self.assertEqual(len(item["preview"]), media.TEXT_PREVIEW_CHARS)
            self.assertFalse(item["preview_truncated"])

    def test_oversized_text_is_skipped(self) -> None:
        self.assertNotIn("big.txt", self._kinds("all"))
        self.assertNotIn("big.txt", self._kinds("text"))

    def test_images_and_video_behavior_unchanged(self) -> None:
        self.assertEqual(set(self._kinds("images")), {"photo.jpg"})
        self.assertEqual(set(self._kinds("video")), {"clip.mp4"})
        for item in self._kinds("images").values():
            self.assertNotIn("preview", item)

    def test_directory_outside_roots_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as outside:
            with self.assertRaises(ValueError):
                media.list_images_in_roots(outside, allowed_roots=[self.root], media_type="text")

    def test_symlink_to_outside_roots_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.txt"
            secret.write_text("授权目录外的文案", encoding="utf-8")
            try:
                (self.root / "link.txt").symlink_to(secret)
            except OSError:
                self.skipTest("symlink creation not permitted on this platform")
            self.assertNotIn("link.txt", self._kinds("text"))
            self.assertNotIn("link.txt", self._kinds("all"))

    def test_previews_read_only_for_selected_items(self) -> None:
        calls = []
        original = media._read_text_preview

        def counting(path, max_chars=media.TEXT_PREVIEW_CHARS):
            calls.append(path)
            return original(path, max_chars)

        media._read_text_preview = counting
        self.addCleanup(setattr, media, "_read_text_preview", original)
        result = media.list_images_in_roots(allowed_roots=[self.root], media_type="text", limit=2)
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual(len(calls), 2)

    def test_many_text_files_stay_within_tool_result_limit(self) -> None:
        # runtime.bounded() replaces results over 8000 chars with a plain
        # excerpt, losing the structured fields. Importing runtime here
        # would pull in FastAPI/DB deps, so assert the size invariant it
        # enforces instead.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for index in range(20):
                (root / f"copy{index:02d}.txt").write_text("文案内容" * 500, encoding="utf-8")
            result = media.list_images_in_roots(allowed_roots=[root], media_type="text", limit=20)
            self.assertEqual(len(result["files"]), 20)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 8000)
            self.assertLessEqual(
                sum(len(item["preview"]) for item in result["files"]),
                media.TEXT_PREVIEW_TOTAL_CHARS,
            )
            self.assertTrue(all(item["preview"] for item in result["files"]))
            # Previews are carried once (in "files"), not duplicated.
            self.assertTrue(all("preview" not in item for item in result["images"]))

    def test_subdirectory_within_roots_is_scanned(self) -> None:
        sub = self.root / "素材包"
        sub.mkdir()
        (sub / "文案.txt").write_text("文件夹里的文案", encoding="utf-8")
        result = media.list_images_in_roots(str(sub), allowed_roots=[self.root], media_type="text")
        names = {item["name"] for item in result["files"]}
        self.assertEqual(names, {"文案.txt"})


if __name__ == "__main__":
    unittest.main()
