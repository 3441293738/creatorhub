import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.platforms.youtube.extract import extract_video_detail

FIXTURES = Path(__file__).parent / "fixtures" / "youtube"


@pytest.mark.contract
def test_extract_video_detail_from_watch_fixture():
    data = json.loads((FIXTURES / "video_detail.json").read_text(encoding="utf-8"))
    video, comments_token = extract_video_detail(
        data["initial_data"], data["player_response"]
    )

    assert video is not None
    assert video["video_id"] == "detailvid01"
    assert video["title"] == "Detail Video"
    assert video["desc"] == "Detail Video\n\nA detailed description"
    assert video["author_name"] == "Detail Author"
    assert video["channel_id"] == "UCDETAIL"
    assert video["channel_handle"] == "@detail-channel"
    assert video["avatar"] == "https://yt3.ggpht.com/detail-avatar.jpg"
    assert video["duration"] == 125
    assert video["play_count"] == 12345
    assert video["like_count"] == 1200
    assert video["comment_count"] == 42
    assert video["is_short"] is False
    assert video["source_url"] == "https://www.youtube.com/watch?v=detailvid01"
    assert video["direct_formats"] == [
        {
            "url": "https://cdn.example.com/video.mp4",
            "quality": "720p",
            "mime": "video/mp4",
            "height": 720,
        }
    ]
    assert video["keywords"] == ["tag1", "tag2"]
    assert video["create_time"] == int(
        datetime(2025, 11, 1, 12, 0, tzinfo=timezone.utc).timestamp()
    )
    assert comments_token == "COMMENT_DETAIL_TOKEN"


@pytest.mark.contract
def test_extract_video_detail_without_video_id_returns_none():
    assert extract_video_detail({}, {}) == (None, "")
