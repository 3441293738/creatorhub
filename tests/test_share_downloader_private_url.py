"""Unit tests for the SSRF guard in app/engine/share_downloader.py.

Loads share_downloader.py directly by path (stubbing its only app import)
so the tests do not depend on the full app package.

Regression: ``is_private_url`` only recognized dotted-quad IPs, so the
numeric IPv4 spellings that curl/browsers resolve through inet_aton
(``2130706433``, ``0x7f000001``, ``0177.0.0.1``, ``127.1``) and
trailing-dot hosts (``127.0.0.1.``, ``localhost.``) bypassed the
private-address check used before fetching share/short links and
thumbnail URLs.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types
import unittest

_app = types.ModuleType("app")
_progress_hub = types.ModuleType("app.progress_hub")
_progress_hub.run_in_media_pool = lambda fn, *a, **k: fn(*a, **k)
sys.modules.setdefault("app", _app)
sys.modules["app.progress_hub"] = _progress_hub

_PATH = (
    Path(__file__).resolve().parent.parent
    / "app" / "engine" / "share_downloader.py"
)
_spec = importlib.util.spec_from_file_location("creatorhub_share_downloader", _PATH)
share_downloader = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = share_downloader
_spec.loader.exec_module(share_downloader)

is_private_url = share_downloader.is_private_url


class IsPrivateUrlTest(unittest.TestCase):
    def assert_private(self, url: str) -> None:
        self.assertTrue(is_private_url(url), url)

    def assert_public(self, url: str) -> None:
        self.assertFalse(is_private_url(url), url)

    def test_dotted_quad_and_localhost(self) -> None:
        for url in (
            "http://127.0.0.1/admin",
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://localhost/admin",
            "http://foo.localhost/admin",
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_trailing_dot_hosts(self) -> None:
        for url in (
            "http://127.0.0.1./admin",
            "http://10.0.0.1./",
            "http://localhost./admin",
            "http://foo.localhost./admin",
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_numeric_ipv4_spellings(self) -> None:
        # Every host below resolves to 127.0.0.1 / 192.168.0.1 through
        # inet_aton-style parsing in curl and browsers.
        for url in (
            "http://2130706433/admin",
            "http://0x7f000001/admin",
            "http://0177.0.0.1/admin",
            "http://127.1/admin",
            "http://0x7f.1/admin",
            "http://3232235521/",
            "http://192.168.1/",
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_public_hosts_stay_public(self) -> None:
        for url in (
            "https://www.xiaohongshu.com/explore/abc",
            "https://example.com/",
            "http://8.8.8.8/",
            "http://134744072/",  # 8.8.8.8 as a single integer
            "http://0x08080808/",
            "https://2130706433.example.com/",
        ):
            with self.subTest(url=url):
                self.assert_public(url)


if __name__ == "__main__":
    unittest.main()
