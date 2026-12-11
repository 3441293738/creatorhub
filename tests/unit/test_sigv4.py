from datetime import datetime, timezone

import pytest

from app.protocols.aws_sigv4 import (
    AwsCredentials,
    SigV4Request,
    canonical_query,
    crc32_hex,
    sign_sigv4,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def _req(**overrides):
    values = {
        "method": "GET",
        "host": "example.com",
        "path": "/",
        "region": "cn-north-1",
        "service": "vod",
    }
    values.update(overrides)
    return SigV4Request(**values)


@pytest.mark.unit
def test_crc32_and_naive_datetime():
    assert crc32_hex(b"abc") == f"{__import__('zlib').crc32(b'abc') & 0xFFFFFFFF:08x}"
    assert crc32_hex([b"a", b"bc"]) == crc32_hex(b"abc")
    assert crc32_hex(bytearray(b"abc")) == crc32_hex(b"abc")

    creds = AwsCredentials("AKID", "SECRET")
    naive = sign_sigv4(_req(), creds, now=datetime(2026, 1, 2, 3, 4, 5))
    assert naive["x-amz-date"] == "20260102T030405Z"


@pytest.mark.unit
def test_signature_is_deterministic():
    creds = AwsCredentials("AKID", "SECRET")
    first = sign_sigv4(_req(), creds, now=NOW)
    second = sign_sigv4(_req(), creds, now=NOW)
    assert first == second
    assert first["x-amz-date"] == "20260102T030405Z"
    assert (
        "Credential=AKID/20260102/cn-north-1/vod/aws4_request"
        in first["Authorization"]
    )
    assert "SignedHeaders=x-amz-date" in first["Authorization"]


@pytest.mark.unit
def test_body_changes_signature():
    creds = AwsCredentials("AKID", "SECRET")
    first = sign_sigv4(_req(body=b"a"), creds, now=NOW)
    second = sign_sigv4(_req(body=b"b"), creds, now=NOW)
    assert first["Authorization"] != second["Authorization"]


@pytest.mark.unit
def test_session_token_is_signed():
    creds = AwsCredentials("AKID", "SECRET", "TOKEN")
    headers = sign_sigv4(_req(), creds, now=NOW)
    assert headers["x-amz-security-token"] == "TOKEN"
    assert "x-amz-security-token" in headers["Authorization"]


@pytest.mark.unit
def test_canonical_query_sorted_and_encoded():
    assert canonical_query({"b": "2", "a": "1"}) == "a=1&b=2"
    assert canonical_query([("q", "a b")]) == "q=a%20b"
