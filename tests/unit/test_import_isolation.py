"""回归保护：单元测试路径不得拉起 Patchright 浏览器栈。"""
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
def test_risk_import_does_not_load_browser_stack():
    result = _run(
        """
        import sys
        import app.risk
        assert "patchright" not in sys.modules
        assert "app.browser.manager" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_netfp_import_does_not_load_browser_stack():
    result = _run(
        """
        import sys
        import app.netfp
        assert "patchright" not in sys.modules
        assert "app.browser.manager" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr
