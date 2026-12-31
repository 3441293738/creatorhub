"""Regression tests for app.announcements remote fetch bounds.

Stdlib-only (unittest): heavy app dependencies are stubbed before import so
the tests run without the desktop dependency set.
"""
import asyncio
import sys
import types
import unittest


def _stub(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module


class _Timeout:
    def __init__(self, **kwargs):
        pass


_stub("httpx", Timeout=_Timeout, AsyncClient=object, Response=object)
_stub("app.diagnostics", detect_app_version=lambda: "0")
_stub("app.settings", get_setting=lambda *a: "", set_setting=lambda *a: None)
_stub("app.transcript")
_stub(
    "app.transcript.config",
    detect_system_proxy_url=lambda: "",
    resolve_httpx_proxy_kwargs=lambda **kwargs: {},
)

from app import announcements  # noqa: E402


class SafeFetchUrlTest(unittest.TestCase):
    def test_public_https_allowed(self):
        self.assertTrue(announcements._is_safe_fetch_url(
            "https://3441293738.github.io/creatorhub/announcements.json"))

    def test_https_to_private_or_loopback_rejected_on_redirect(self):
        # allow_loopback=False is the redirect-hop rule: a compromised or
        # mistyped announcements host must not bounce the fetch onto the
        # LAN or this machine just by using https.
        for url in (
            "https://127.0.0.1:8443/admin",
            "https://localhost/admin",
            "https://app.localhost/admin",
            "https://192.168.1.1/admin",
            "https://10.0.0.5/admin",
            "https://169.254.169.254/latest/meta-data/",
            "https://[::1]/admin",
            "https://2130706433/admin",
            "https://0x7f000001/admin",
        ):
            self.assertFalse(
                announcements._is_safe_fetch_url(url, allow_loopback=False), url)

    def test_idna_spellings_of_private_hosts_rejected_on_redirect(self):
        # httpx IDNA-normalizes unicode dot separators (U+3002/U+FF0E/
        # U+FF61) to ".", so 127。0。0。1 connects to 127.0.0.1 even
        # though the URL spelling is not a dotted quad.
        for url in (
            "https://127。0。0。1/admin",
            "https://127．0．0．1/admin",
            "https://127｡0｡0｡1/admin",
            "https://192。168。1。1/admin",
            "https://169。254。169。254/latest/meta-data/",
            "https://localhost。/admin",
        ):
            self.assertFalse(
                announcements._is_safe_fetch_url(url, allow_loopback=False), url)
        # A public IDN / unicode-dot host is still a public https host.
        self.assertTrue(announcements._is_safe_fetch_url(
            "https://example。com/a.json", allow_loopback=False))
        self.assertTrue(announcements._is_safe_fetch_url(
            "https://münchen.de/a.json", allow_loopback=False))

    def test_ipv6_embedding_private_ipv4_rejected_on_redirect(self):
        # ipaddress reports the IPv4-compatible ::127.0.0.1 and the
        # NAT64 well-known prefix 64:ff9b::/96 as global, but both
        # denote the embedded IPv4 address.
        for url in (
            "https://[::127.0.0.1]/admin",
            "https://[64:ff9b::7f00:1]/admin",
            "https://[64:ff9b::a9fe:a9fe]/latest/meta-data/",
            "https://[64:ff9b::c0a8:101]/admin",
            "https://[::ffff:127.0.0.1]/admin",
        ):
            self.assertFalse(
                announcements._is_safe_fetch_url(url, allow_loopback=False), url)
        # Embedding a public IPv4 address is not refused for its form.
        self.assertTrue(announcements._is_safe_fetch_url(
            "https://[64:ff9b::808:808]/a.json", allow_loopback=False))

    def test_ambiguous_numeric_or_encoded_hosts_rejected(self):
        # Percent-encoded and overflowing numeric hosts are interpreted
        # inconsistently by resolvers/proxies; refuse them outright
        # instead of treating them as ordinary hostnames.
        for url in (
            "https://%31%32%37.0.0.1/admin",
            "https://127.0.0.1%09/admin",
            "https://4294967297/admin",
            "https://0x100000001/admin",
            "https://1.2.3.4.5/admin",
        ):
            self.assertFalse(
                announcements._is_safe_fetch_url(url, allow_loopback=False), url)
        # A hostname whose labels merely look hex-ish is not an IP.
        self.assertTrue(announcements._is_safe_fetch_url(
            "https://efface.de/a.json", allow_loopback=False))

    def test_loopback_http_only_when_explicitly_allowed(self):
        self.assertTrue(announcements._is_safe_fetch_url("http://127.0.0.1:9000/a.json"))
        self.assertFalse(announcements._is_safe_fetch_url(
            "http://127.0.0.1:9000/a.json", allow_loopback=False))
        self.assertFalse(announcements._is_safe_fetch_url("http://example.com/a.json"))


class _FakeResponse:
    status_code = 200

    def __init__(self, chunks, counter, headers=None):
        self._chunks = chunks
        self._counter = counter
        self.headers = headers or {}
        self.url = types.SimpleNamespace(join=lambda loc: loc)

    @property
    def content(self):
        data = b""
        for chunk in self._chunks:
            self._counter[0] += 1
            data += chunk
        return data

    async def aiter_bytes(self, chunk_size=65536):
        for chunk in self._chunks:
            self._counter[0] += 1
            yield chunk

    async def aiter_raw(self, chunk_size=65536):
        for chunk in self._chunks:
            self._counter[0] += 1
            yield chunk

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeClient:
    counter = [0]
    chunks = []
    headers = {}
    request_headers = None

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, headers=None):
        return _FakeResponse(self.chunks, self.counter, self.headers)

    def stream(self, method, url, headers=None):
        _FakeClient.request_headers = headers
        return _FakeResponse(self.chunks, self.counter, self.headers)


class DownloadCapTest(unittest.TestCase):
    def test_oversized_body_stops_at_cap_instead_of_downloading_all(self):
        chunk = b"x" * 65536
        _FakeClient.chunks = [chunk] * 64  # 4 MiB, cap is 256 KiB
        _FakeClient.counter = [0]
        announcements.httpx.AsyncClient = _FakeClient
        with self.assertRaises(RuntimeError):
            asyncio.run(announcements._download_remote_json(
                "https://example.com/announcements.json"))
        # Stopped shortly after the cap, not after all 64 chunks.
        self.assertLessEqual(_FakeClient.counter[0], 6)

    def test_compressed_body_refused_before_reading(self):
        # httpx aiter_bytes decompresses a whole compressed chunk
        # before yielding, so a 64 KiB gzip chunk can materialize
        # tens of MiB before the cap check runs. The fetch must ask
        # for identity encoding and refuse a compressed body unread.
        chunk = b"x" * 65536
        _FakeClient.chunks = [chunk] * 64
        _FakeClient.counter = [0]
        _FakeClient.headers = {"content-encoding": "gzip"}
        _FakeClient.request_headers = None
        announcements.httpx.AsyncClient = _FakeClient
        try:
            with self.assertRaises(RuntimeError):
                asyncio.run(announcements._download_remote_json(
                    "https://example.com/announcements.json"))
        finally:
            _FakeClient.headers = {}
        self.assertEqual(_FakeClient.counter[0], 0)
        self.assertEqual(
            (_FakeClient.request_headers or {}).get("Accept-Encoding"),
            "identity")


if __name__ == "__main__":
    unittest.main()
