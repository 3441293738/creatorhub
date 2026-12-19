"""SSRF tests for short-link expansion in app/services/link_convert.py.

Loads link_convert.py by path with stubbed app modules and a fake
curl_cffi session that records every URL it is asked to request. When
``allow_redirects=True`` the fake follows the redirect itself (as
libcurl would), so a test can prove whether a private target was ever
actually requested rather than merely reported afterwards.
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest

_ROOT = Path(__file__).resolve().parent.parent

# --- real share_downloader, stubbed app package -------------------------
_app = types.ModuleType("app")
_app.__path__ = []
_runtime = types.ModuleType("app.runtime")
_runtime.cfg = types.SimpleNamespace(
    engine=types.SimpleNamespace(user_agent="test-agent")
)
_app.runtime = _runtime
_progress_hub = types.ModuleType("app.progress_hub")
_progress_hub.run_in_media_pool = lambda fn, *a, **k: fn(*a, **k)
sys.modules.setdefault("app", _app)
sys.modules["app.runtime"] = _runtime
sys.modules["app.progress_hub"] = _progress_hub

_sd_spec = importlib.util.spec_from_file_location(
    "app.engine.share_downloader",
    _ROOT / "app" / "engine" / "share_downloader.py",
)
share_downloader = importlib.util.module_from_spec(_sd_spec)
sys.modules[_sd_spec.name] = share_downloader
_sd_spec.loader.exec_module(share_downloader)
_engine = types.ModuleType("app.engine")
_engine.__path__ = []
sys.modules.setdefault("app.engine", _engine)

_netfp = types.ModuleType("app.netfp")
_netfp.curl_proxies = lambda proxy: None
_netfp.impersonate_for_ua = lambda ua: "chrome"
sys.modules["app.netfp"] = _netfp

_lc_spec = importlib.util.spec_from_file_location(
    "creatorhub_link_convert", _ROOT / "app" / "services" / "link_convert.py"
)
link_convert = importlib.util.module_from_spec(_lc_spec)
sys.modules[_lc_spec.name] = link_convert
_lc_spec.loader.exec_module(link_convert)


class _FakeResponse:
    def __init__(self, status_code=200, headers=None, url="", text=""):
        self.status_code = status_code
        self.headers = headers or {}
        self.url = url
        self.text = text


class _FakeSession:
    """routes: url -> (status, location). Records requested URLs."""

    routes: dict = {}
    requested: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, allow_redirects=True):
        current = url
        for _ in range(10):
            type(self).requested.append(current)
            status, location = type(self).routes.get(current, (200, ""))
            if status in (301, 302, 303, 307, 308) and location:
                if not allow_redirects:
                    return _FakeResponse(status, {"location": location}, current)
                from urllib.parse import urljoin

                current = urljoin(current, location)
                continue
            return _FakeResponse(status, {}, current)
        return _FakeResponse(200, {}, current)


_curl_cffi = types.ModuleType("curl_cffi")
_curl_requests = types.ModuleType("curl_cffi.requests")
_curl_requests.AsyncSession = _FakeSession
_curl_cffi.requests = _curl_requests
sys.modules["curl_cffi"] = _curl_cffi
sys.modules["curl_cffi.requests"] = _curl_requests


class ExpandShortUrlSsrfTest(unittest.TestCase):
    def setUp(self):
        _FakeSession.routes = {}
        _FakeSession.requested = []
        # No DNS in unit tests unless a test opts in.
        self._orig_dns = getattr(
            link_convert, "url_host_resolves_to_private", None
        )
        if self._orig_dns is not None:
            link_convert.url_host_resolves_to_private = lambda url: False

    def tearDown(self):
        if self._orig_dns is not None:
            link_convert.url_host_resolves_to_private = self._orig_dns

    def test_generic_redirect_to_private_is_never_requested(self):
        _FakeSession.routes = {
            "https://v.douyin.com/abc/": (302, "http://127.0.0.1:8080/admin"),
        }
        final, expanded, err = asyncio.run(
            link_convert.expand_generic_short_url("https://v.douyin.com/abc/")
        )
        self.assertNotIn("http://127.0.0.1:8080/admin", _FakeSession.requested)
        self.assertFalse(expanded)
        self.assertIn("内网", err)

    def test_generic_redirect_to_numeric_private_is_never_requested(self):
        _FakeSession.routes = {
            "https://b23.tv/abc": (302, "http://2130706433/admin"),
        }
        _final, expanded, err = asyncio.run(
            link_convert.expand_generic_short_url("https://b23.tv/abc")
        )
        self.assertEqual(_FakeSession.requested, ["https://b23.tv/abc"])
        self.assertFalse(expanded)
        self.assertIn("内网", err)

    def test_generic_redirect_chain_to_public_still_expands(self):
        _FakeSession.routes = {
            "https://b23.tv/abc": (302, "https://www.bilibili.com/video/BV1"),
        }
        final, expanded, err = asyncio.run(
            link_convert.expand_generic_short_url("https://b23.tv/abc")
        )
        self.assertEqual(final, "https://www.bilibili.com/video/BV1")
        self.assertTrue(expanded)
        self.assertEqual(err, "")

    def test_generic_redirect_to_file_scheme_is_blocked(self):
        _FakeSession.routes = {
            "https://b23.tv/abc": (302, "file:///etc/passwd"),
        }
        _final, expanded, err = asyncio.run(
            link_convert.expand_generic_short_url("https://b23.tv/abc")
        )
        self.assertEqual(_FakeSession.requested, ["https://b23.tv/abc"])
        self.assertFalse(expanded)
        self.assertTrue(err)

    def test_xhs_redirect_to_private_is_never_requested(self):
        _FakeSession.routes = {
            "https://xhslink.com/abc": (302, "http://%31%32%37.0.0.1/admin"),
        }
        _final, expanded, err = asyncio.run(
            link_convert.expand_xhs_family_short_url("https://xhslink.com/abc")
        )
        self.assertEqual(_FakeSession.requested, ["https://xhslink.com/abc"])
        self.assertFalse(expanded)
        self.assertIn("内网", err)

    def test_dns_private_host_is_never_requested(self):
        if self._orig_dns is None:
            self.fail("link_convert does not check DNS resolution")
        link_convert.url_host_resolves_to_private = lambda url: True
        _final, expanded, err = asyncio.run(
            link_convert.expand_generic_short_url("https://b23.tv/abc")
        )
        self.assertEqual(_FakeSession.requested, [])
        self.assertFalse(expanded)
        self.assertIn("内网", err)


if __name__ == "__main__":
    unittest.main()
