import json
from pathlib import Path

import pytest

from app.platforms.youtube.extract import extract_channel_videos

FIXTURES = Path(__file__).parent / "fixtures" / "youtube"


@pytest.mark.contract
def test_extract_lockup_view_model_and_shorts_lockup():
    payload = json.loads((FIXTURES / "lockup_videos.json").read_text(encoding="utf-8"))
    items, token = extract_channel_videos(payload, default_author="Lockup Channel")
    by_id = {item["video_id"]: item for item in items}

    assert set(by_id) == {"lockupvid01", "shortvid01"}
    assert token == "LOCKUP_TOKEN"

    lockup = by_id["lockupvid01"]
    assert lockup["title"] == "Lockup Video"
    assert lockup["duration"] == 225
    assert lockup["play_count"] == 1200
    assert lockup["author_name"] == "Lockup Channel"
    assert lockup["channel_id"] == "UCLOCKUP"
    assert lockup["channel_handle"] == "@lockup-channel"
    assert lockup["avatar"] == "https://yt3.ggpht.com/avatar.jpg"
    assert lockup["is_short"] is False

    short = by_id["shortvid01"]
    assert short["title"] == "Short Title"
    assert short["play_count"] == 5000
    assert short["is_short"] is True
    assert "shortvid01" in short["source_url"]
