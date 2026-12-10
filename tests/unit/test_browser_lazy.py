"""回归保护：导入 app.browser 包本身不得拉起 Patchright。"""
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
def test_browser_package_import_is_lazy():
    result = _run(
        """
        import sys
        import app.browser
        assert "patchright" not in sys.modules
        assert "app.browser.manager" not in sys.modules
        assert "BrowserManager" in app.browser.__all__
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_browser_export_resolves_on_demand():
    result = _run(
        """
        import sys
        import app.browser
        assert app.browser.Identity is not None
        assert "app.browser.identity" in sys.modules
        # 访问纯逻辑导出不应顺带拉起重依赖
        assert "patchright" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_browser_unknown_attribute_raises():
    import app.browser

    with pytest.raises(AttributeError):
        app.browser.not_a_real_export
