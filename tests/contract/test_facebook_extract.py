from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.platforms.facebook.extract import (
    parse_facebook_timestamp,
    parse_ndjson_payloads,
)

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"


@pytest.mark.contract
def test_parse_ndjson_payloads():
    text = (FIXTURES / "comet.ndjson").read_text(encoding="utf-8")
    payloads = parse_ndjson_payloads(text)
    assert [item["data"]["node"]["id"] for item in payloads] == ["1001", "1002"]


@pytest.mark.contract
def test_parse_ndjson_strips_for_loop_prefix():
    text = 'for (;;);{"data":{"node":{"id":"2001"}}}'
    payloads = parse_ndjson_payloads(text)
    assert len(payloads) == 1
    assert payloads[0]["data"]["node"]["id"] == "2001"


@pytest.mark.contract
def test_parse_ndjson_ignores_invalid_lines():
    text = '{"ok": 1}\nnot json\n{"ok": 2}\n'
    assert [item["ok"] for item in parse_ndjson_payloads(text)] == [1, 2]


@pytest.mark.contract
@pytest.mark.parametrize(
    "raw, expected",
    [
        (1700000000, 1700000000),
        (1700000000000, 1700000000),
        ("1700000000", 1700000000),
    ],
)
def test_parse_facebook_timestamp_epoch(raw, expected):
    assert parse_facebook_timestamp(raw) == expected


@pytest.mark.contract
def test_parse_facebook_timestamp_iso():
    expected = int(datetime(2025, 11, 1, 12, 0, tzinfo=timezone.utc).timestamp())
    assert parse_facebook_timestamp("2025-11-01T12:00:00Z") == expected


@pytest.mark.contract
@pytest.mark.parametrize("raw", [None, "", "not-a-date"])
def test_parse_facebook_timestamp_invalid_returns_zero(raw):
    assert parse_facebook_timestamp(raw) == 0
