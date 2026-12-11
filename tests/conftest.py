"""测试全局隔离：确保任何 app.* 导入前都使用临时配置路径。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# app.runtime 在导入时就会 load_config()，因此必须在导入 app 之前设置。
_SESSION_ROOT = Path(tempfile.mkdtemp(prefix="creatorhub-tests-"))
os.environ["CREATORHUB_CONFIG_PATH"] = str(_SESSION_ROOT / "config.yaml")
os.environ.setdefault("TZ", "Asia/Shanghai")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """每个用例独立的 SQLite 文件，避免污染真实 data/。"""
    return tmp_path / "creatorhub.db"
