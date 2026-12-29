"""Cover validation must fail closed instead of uploading the original."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from PIL import Image
except ImportError:  # pragma: no cover - Pillow is a project dependency
    Image = None

from app import media_tools
from app.media_tools import MediaToolError, cover_to_data_uri, prepared_cover_file


@unittest.skipIf(Image is None, "Pillow not installed")
class CoverValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _png(self, name: str = "cover.png", size=(4, 4)) -> Path:
        path = self.dir / name
        Image.new("RGB", size, (10, 20, 30)).save(path, format="PNG")
        return path

    def test_valid_png_is_used_as_is(self) -> None:
        path = self._png()
        with prepared_cover_file(str(path)) as (upload_path, size):
            self.assertEqual(upload_path, str(path.resolve()))
            self.assertEqual(size, (4, 4))
        self.assertTrue(cover_to_data_uri(str(path)).startswith("data:image/png;base64,"))

    def test_invalid_cover_is_rejected_not_uploaded(self) -> None:
        path = self.dir / "cover.png"
        path.write_bytes(b"not an image at all")
        with self.assertRaises(MediaToolError):
            with prepared_cover_file(str(path)):
                pass
        with self.assertRaises(MediaToolError):
            cover_to_data_uri(str(path))

    def test_pixel_and_input_bounds_are_enforced(self) -> None:
        path = self._png()
        with mock.patch.object(media_tools, "MAX_COVER_PIXELS", 10):
            with self.assertRaises(MediaToolError):
                with prepared_cover_file(str(path)):
                    pass
            with self.assertRaises(MediaToolError):
                cover_to_data_uri(str(path))
        with mock.patch.object(media_tools, "MAX_COVER_INPUT_BYTES", 10):
            with self.assertRaises(MediaToolError):
                with prepared_cover_file(str(path)):
                    pass
            with self.assertRaises(MediaToolError):
                cover_to_data_uri(str(path))


if __name__ == "__main__":
    unittest.main()
