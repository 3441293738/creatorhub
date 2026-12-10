from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.platforms.youtube.extract import (
    extract_yt_initial_data,
    extract_yt_initial_player_response,
    parse_youtube_timestamp,
)

FIXTURES = Path(__file__).parent / "fixtures" / "youtube"


@pytest.mark.contract
def test_extract_yt_initial_data_from_ssr_fixture():
    html = (FIXTURES / "watch_page.html").read_text(encoding="utf-8")
    data = extract_yt_initial_data(html)
    assert isinstance(data, dict)
    assert "contents" in data
    assert data["responseContext"]["visitorData"] == "fixture-visitor"


@pytest.mark.contract
def test_extract_yt_initial_player_response_from_ssr_fixture():
    html = (FIXTURES / "watch_page.html").read_text(encoding="utf-8")
    data = extract_yt_initial_player_response(html)
    assert data["videoDetails"]["videoId"] == "abc123"


@pytest.mark.contract
def test_extract_supports_window_assignment_form():
    html = '<script>window["ytInitialData"] = {"a": 1};</script>'
    assert extract_yt_initial_data(html) == {"a": 1}


@pytest.mark.contract
@pytest.mark.parametrize(
    "raw, expected",
    [
        (1700000000, 1700000000),
        (1700000000000, 1700000000),
        ("1700000000", 1700000000),
    ],
)
def test_parse_youtube_timestamp_epoch(raw, expected):
    assert parse_youtube_timestamp(raw) == expected


@pytest.mark.contract
def test_parse_youtube_timestamp_iso():
    expected = int(datetime(2025, 11, 1, 12, 0, tzinfo=timezone.utc).timestamp())
    assert parse_youtube_timestamp("2025-11-01T12:00:00Z") == expected


@pytest.mark.contract
@pytest.mark.parametrize("raw", [None, "", "not-a-date"])
def test_parse_youtube_timestamp_invalid_returns_zero(raw):
    assert parse_youtube_timestamp(raw) == 0
