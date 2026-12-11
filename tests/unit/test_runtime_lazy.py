"""回归保护：导入 app.runtime 不得读取配置或拉起浏览器 / 通道管理器。"""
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
def test_runtime_import_is_light():
    result = _run(
        """
        import sys
        import app.runtime
        assert "patchright" not in sys.modules
        assert "app.browser.manager" not in sys.modules
        assert "app.platforms.channels" not in sys.modules
        assert "cfg" not in app.runtime.__dict__
        assert "channels_bridge" not in app.runtime.__dict__
        assert "channels_proxy" not in app.runtime.__dict__
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_runtime_cfg_loads_lazily():
    result = _run(
        """
        import sys
        import app.runtime
        cfg = app.runtime.cfg
        assert cfg.engine.scan_interval_seconds > 0
        assert "patchright" not in sys.modules
        assert "app.platforms.channels" not in sys.modules
        """
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_runtime_dir_exposes_lazy_names():
    import app.runtime

    names = set(dir(app.runtime))
    assert {"cfg", "channels_bridge", "channels_proxy"} <= names
    assert app.runtime.get_cfg() is app.runtime.get_cfg()
