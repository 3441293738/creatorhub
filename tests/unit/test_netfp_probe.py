import sys
from types import SimpleNamespace

import pytest

from app.netfp import curl_proxies, probe_ip_region


@pytest.mark.unit
def test_curl_proxies():
    assert curl_proxies("") is None
    assert curl_proxies("1.2.3.4:8080") == {
        "http": "http://1.2.3.4:8080",
        "https": "http://1.2.3.4:8080",
    }
    assert curl_proxies("socks5://1.2.3.4:1080") == {
        "http": "socks5h://1.2.3.4:1080",
        "https": "socks5h://1.2.3.4:1080",
    }


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _install_session(monkeypatch, response=None, error=None):
    class Session:
        def __init__(self, *args, **kwargs):
            self._response = response

        async def __aenter__(self):
            if error:
                raise error
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, *args, **kwargs):
            return self._response

    requests = SimpleNamespace(AsyncSession=Session)
    monkeypatch.setitem(sys.modules, "curl_cffi", SimpleNamespace(requests=requests))
    monkeypatch.setitem(sys.modules, "curl_cffi.requests", requests)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_probe_ip_region_success(monkeypatch):
    _install_session(
        monkeypatch,
        _FakeResponse(
            200,
            {
                "ip": "1.2.3.4",
                "country": "cn",
                "loc": "31.2,121.4",
                "city": "Shanghai",
            },
        ),
    )
    data = await probe_ip_region("socks5://1.2.3.4:1080")
    assert data == {
        "ip": "1.2.3.4",
        "country": "CN",
        "lat": 31.2,
        "lon": 121.4,
        "city": "Shanghai",
    }


@pytest.mark.unit
@pytest.mark.asyncio
async def test_probe_ip_region_non_200(monkeypatch):
    _install_session(monkeypatch, _FakeResponse(500, {}))
    assert await probe_ip_region("") is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_probe_ip_region_invalid_location(monkeypatch):
    _install_session(
        monkeypatch,
        _FakeResponse(200, {"ip": "", "country": "", "loc": "bad", "city": ""}),
    )
    data = await probe_ip_region("")
    assert data["lat"] == 0.0
    assert data["lon"] == 0.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_probe_ip_region_non_numeric_location(monkeypatch):
    _install_session(
        monkeypatch,
        _FakeResponse(
            200,
            {"ip": "1.2.3.4", "country": "us", "loc": "abc,def", "city": "NY"},
        ),
    )
    data = await probe_ip_region("")
    assert data == {
        "ip": "1.2.3.4",
        "country": "US",
        "lat": 0.0,
        "lon": 0.0,
        "city": "NY",
    }


@pytest.mark.unit
@pytest.mark.asyncio
async def test_probe_ip_region_failure_returns_none(monkeypatch):
    _install_session(monkeypatch, error=RuntimeError("boom"))
    assert await probe_ip_region("") is None
