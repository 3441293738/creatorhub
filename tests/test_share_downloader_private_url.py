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
            "https://example.com./",
            "http://[64:ff9b::8.8.8.8]/",  # NAT64 embedding a public IPv4
            "http://[::ffff:8.8.8.8]/",
        ):
            with self.subTest(url=url):
                self.assert_public(url)

    def test_zero_and_ipv6_forms(self) -> None:
        for url in (
            "http://0/",
            "http://0x0/",
            "http://00/",
            "http://0.0.0.0/",
            "http://[::]/",
            "http://[::ffff:7f00:1]/",
            "http://[fe80::1]/",
            "http://[fe80::1%25eth0]/",
            "http://[fd00::1]/",
            # IPv4 embedded in IPv6 transition forms: ipaddress reports
            # these as global, but NAT64/compat stacks reach the IPv4.
            "http://[::127.0.0.1]/",
            "http://[::7f00:1]/",
            "http://[::ffff:0:127.0.0.1]/",
            "http://[64:ff9b::127.0.0.1]/",
            "http://[64:ff9b::a9fe:a9fe]/",  # 169.254.169.254
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_percent_encoded_and_unicode_hosts(self) -> None:
        # curl and urllib percent-decode the host before connecting, and
        # IDNA normalization maps unicode dots/fullwidth digits, so all
        # of these reach 127.0.0.1 / localhost.
        for url in (
            "http://%31%32%37.0.0.1/admin",
            "http://127%2e0%2e0%2e1/admin",
            "http://%6cocalhost/admin",
            "http://127。0。0。1/admin",
            "http://127．0．0．1/admin",
            "http://１２７。0。0。1/admin",
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_invalid_numeric_hosts_fail_closed(self) -> None:
        # All-numeric hosts that overflow inet_aton ranges or use invalid
        # octal digits are not registrable names; some stacks wrap or
        # reinterpret them, so they must not pass as public.
        for url in (
            "http://4294967296/",
            "http://127.0.0.257/",
            "http://08.0.0.1/",
            "http://127.0.0.08/",
            "http://1.2.3.4.5/",
        ):
            with self.subTest(url=url):
                self.assert_private(url)

    def test_hostless_and_backslash_urls_fail_closed(self) -> None:
        # curl treats http:///127.0.0.1 as host 127.0.0.1 while urlsplit
        # reports no hostname; WHATWG parsers treat backslash as slash.
        for url in (
            "http:///127.0.0.1/admin",
            "http://127.0.0.1\\@example.com/",
            "file:///etc/passwd",
        ):
            with self.subTest(url=url):
                self.assert_private(url)


class ResolvedIpTest(unittest.TestCase):
    def test_forbidden_resolved_ips(self) -> None:
        forbidden = share_downloader.is_forbidden_resolved_ip
        for addr in (
            "127.0.0.1",
            "10.0.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "0.0.0.0",
            "::1",
            "fe80::1",
            "fd00::1",
            "::ffff:127.0.0.1",
            "64:ff9b::a9fe:a9fe",
        ):
            with self.subTest(addr=addr):
                self.assertTrue(forbidden(addr), addr)
        for addr in (
            "8.8.8.8",
            "198.18.0.1",  # TUN Fake-IP range, allowed by design
            "fdfe:dcba:9876::1",  # TUN Fake-IP IPv6, allowed by design
        ):
            with self.subTest(addr=addr):
                self.assertFalse(forbidden(addr), addr)

    def test_url_host_resolves_to_private(self) -> None:
        import socket
        from unittest import mock

        def fake_getaddrinfo(host, *args, **kwargs):
            table = {
                "rebind.example.com": "127.0.0.1",
                "mixed.example.com": None,
                "public.example.com": "8.8.8.8",
                "fakeip.example.com": "198.18.0.9",
            }
            if host == "mixed.example.com":
                return [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.0.1", 0)),
                ]
            addr = table[host]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 0))]

        check = share_downloader.url_host_resolves_to_private
        with mock.patch.object(
            share_downloader.socket, "getaddrinfo", fake_getaddrinfo
        ):
            self.assertTrue(check("https://rebind.example.com/"))
            self.assertTrue(check("https://mixed.example.com/"))
            self.assertFalse(check("https://public.example.com/"))
            self.assertFalse(check("https://fakeip.example.com/"))


if __name__ == "__main__":
    unittest.main()
