"""回归保护：导入 app.main / app.api 不得构建应用或加载路由实现。"""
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
def test_main_import_is_lazy():
    result = _run(
        """
        import sys
        import app.main
        assert "patchright" not in sys.modules
        assert "app.api" not in sys.modules
        assert "app.services.lifecycle" not in sys.modules
        assert "app" not in app.main.__dict__
        assert callable(app.main.create_app)
        assert "app" in dir(app.main)
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_api_package_import_is_lazy():
    result = _run(
        """
        import sys
        import app.api
        assert "patchright" not in sys.modules
        assert "app.browser.manager" not in sys.modules
        assert "app.api.login" not in sys.modules
        assert callable(app.api.register_routes)
        """
    )
    assert result.returncode == 0, result.stderr
