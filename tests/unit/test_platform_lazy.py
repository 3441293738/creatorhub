"""回归保护：平台包与纯解析器导入不得拉起重依赖。"""
from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
    )


@pytest.mark.unit
def test_platform_package_import_is_lazy():
    result = _run(
        """
        import sys
        import app.platforms.youtube
        assert "patchright" not in sys.modules
        assert "app.platforms.youtube.client" not in sys.modules
        assert "extract_channel_profile" in app.platforms.youtube.__all__
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_platform_export_resolves_on_demand():
    result = _run(
        """
        import sys
        from app.platforms.youtube import extract_channel_profile
        assert callable(extract_channel_profile)
        assert "app.platforms.youtube.extract" in sys.modules
        assert "patchright" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_youtube_extract_import_is_light():
    result = _run(
        """
        import sys
        import app.platforms.youtube.extract
        assert "patchright" not in sys.modules
        assert "app.platforms.youtube.publish" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_facebook_extract_import_is_light():
    result = _run(
        """
        import sys
        import app.platforms.facebook.extract
        assert "patchright" not in sys.modules
        assert "app.platforms.facebook.publish" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_package_relative_submodule_import_still_works():
    result = _run(
        """
        from app.platforms.xhs import responses
        assert responses is not None
        """
    )
    assert result.returncode == 0, result.stderr
