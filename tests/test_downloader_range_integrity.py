"""A download must never be reported as saved when the bytes are not the
complete file: unsolicited/mismatched 206 slices, empty bodies, overlong
bodies and stale .part files promoted by a 416 all used to be accepted."""
import asyncio
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Stub heavy/network deps so the downloader can be imported standalone.
for pkg, sub in (("app", "app"), ("app.engine", "app/engine"),
                 ("app.platforms", "app/platforms"),
                 ("app.platforms.douyin", "app/platforms/douyin"),
                 ("app.services", "app/services")):
    mod = types.ModuleType(pkg)
    mod.__path__ = [str(ROOT / sub)]
    sys.modules.setdefault(pkg, mod)
curl = types.ModuleType("curl_cffi")
curl_req = types.ModuleType("curl_cffi.requests")
curl_req.AsyncSession = object
curl.requests = curl_req
sys.modules.setdefault("curl_cffi", curl)
sys.modules.setdefault("curl_cffi.requests", curl_req)
netfp = types.ModuleType("app.netfp")
netfp.impersonate_for_ua = lambda ua: None
sys.modules.setdefault("app.netfp", netfp)
hub = types.ModuleType("app.progress_hub")
hub.run_in_media_pool = lambda *a, **k: None
sys.modules.setdefault("app.progress_hub", hub)
thumb = types.ModuleType("app.services.thumb_cache")
thumb.xhs_unsigned_cdn_urls = lambda url, platform="": ([], False)
sys.modules.setdefault("app.services.thumb_cache", thumb)

from app.engine.downloader import Downloader  # noqa: E402


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch):
    async def instant(_seconds):
        return None
    monkeypatch.setattr(asyncio, "sleep", instant)


class _Resp:
    def __init__(self, status, headers, chunks):
        self.status_code = status
        self.headers = headers
        self._chunks = chunks

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def aiter_content(self, chunk_size=65536):
        for chunk in self._chunks:
            yield chunk


class _Cli:
    """Serves queued responses, one per request, recording request headers."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def stream(self, method, url, headers=None):
        self.requests.append(dict(headers or {}))
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def _download(tmp_path, responses, pre=b""):
    dest = tmp_path / "v.mp4"
    if pre:
        (tmp_path / "v.mp4.part").write_bytes(pre)
    cli = _Cli(responses)
    err = asyncio.run(
        Downloader(str(tmp_path), "ua")._download_one(
            cli, "https://cdn.example/v.mp4", dest))
    return err, dest, cli


def test_unsolicited_206_slice_is_not_saved(tmp_path):
    resp = _Resp(206, {"content-range": "bytes 5-9/10", "content-length": "5"},
                 [b"56789"])
    err, dest, _ = _download(tmp_path, [resp])
    assert err
    assert not dest.exists()


def test_206_from_wrong_offset_restarts_and_recovers(tmp_path):
    resp = _Resp(206, {"content-range": "bytes 0-9/10", "content-length": "10"},
                 [b"0123456789"])
    err, dest, cli = _download(tmp_path, [resp], pre=b"01234")
    assert err == ""
    assert dest.read_bytes() == b"0123456789"
    # First request resumed at 5, the retry restarted without a Range.
    assert cli.requests[0].get("Range") == "bytes=5-"
    assert "Range" not in cli.requests[1]


def test_valid_resume_appends_only_the_tail(tmp_path):
    resp = _Resp(206, {"content-range": "bytes 5-9/10", "content-length": "5"},
                 [b"56789"])
    err, dest, _ = _download(tmp_path, [resp], pre=b"01234")
    assert err == ""
    assert dest.read_bytes() == b"0123456789"


def test_partial_206_segment_resumes_until_complete(tmp_path):
    first = _Resp(206, {"content-range": "bytes 0-4/10", "content-length": "5"},
                  [b"01234"])
    second = _Resp(206, {"content-range": "bytes 5-9/10", "content-length": "5"},
                   [b"56789"])
    err, dest, _ = _download(tmp_path, [first, second])
    assert err == ""
    assert dest.read_bytes() == b"0123456789"


def test_empty_200_is_not_saved(tmp_path):
    err, dest, _ = _download(tmp_path, [_Resp(200, {"content-length": "0"}, [])])
    assert err
    assert not dest.exists()


def test_overlong_body_is_not_saved(tmp_path):
    resp = _Resp(200, {"content-length": "3"}, [b"0123456789"])
    err, dest, _ = _download(tmp_path, [resp])
    assert err
    assert not dest.exists()


def test_416_promotes_only_exact_size_partial(tmp_path):
    resp = _Resp(416, {"content-range": "bytes */10"}, [])
    err, dest, _ = _download(tmp_path, [resp], pre=b"0123456789")
    assert err == ""
    assert dest.read_bytes() == b"0123456789"


def test_416_stale_oversized_partial_is_not_promoted(tmp_path):
    resp = _Resp(416, {"content-range": "bytes */10"}, [])
    err, dest, _ = _download(tmp_path, [resp], pre=b"X" * 20)
    assert err
    assert not dest.exists()


def test_plain_200_still_saves(tmp_path):
    resp = _Resp(200, {"content-length": "10"}, [b"01234", b"56789"])
    err, dest, cli = _download(tmp_path, [resp])
    assert err == ""
    assert dest.read_bytes() == b"0123456789"
    assert cli.requests[0].get("Accept-Encoding") == "identity"
