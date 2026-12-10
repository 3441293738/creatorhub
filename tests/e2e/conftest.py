import os

import pytest


def pytest_collection_modifyitems(config, items):
    if os.environ.get("CREATORHUB_E2E") == "1":
        return
    skip = pytest.mark.skip(reason="E2E 默认关闭；设置 CREATORHUB_E2E=1 后执行")
    for item in items:
        if item.get_closest_marker("e2e"):
            item.add_marker(skip)
