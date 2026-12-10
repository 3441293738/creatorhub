import json
from pathlib import Path

import pytest

from app.platforms.youtube.extract import extract_channel_videos, extract_comments

FIXTURES = Path(__file__).parent / "fixtures" / "youtube"


@pytest.mark.contract
def test_extract_channel_videos_from_rich_grid_fixture():
    payload = json.loads((FIXTURES / "channel_videos.json").read_text(encoding="utf-8"))
    items, token = extract_channel_videos(payload)

    assert len(items) == 1
    row = items[0]
    assert row["video_id"] == "vid000001"
    assert row["title"] == "First Video"
    assert row["desc"] == "First Video\ndesc one"
    assert row["duration"] == 85
    assert row["play_count"] == 1234
    assert row["author_name"] == "Channel A"
    assert row["channel_id"] == "UC123"
    assert row["channel_handle"] == "@channel-a"
    assert row["is_short"] is False
    assert "vid000001" in row["source_url"]
    assert token == "NEXT_TOKEN_1"


@pytest.mark.contract
def test_extract_comments_from_entity_payload_fixture():
    payload = json.loads((FIXTURES / "comments.json").read_text(encoding="utf-8"))
    comments, token = extract_comments(payload, video_id="vid000001")

    assert len(comments) == 2
    top = comments[0]
    assert top["comment_id"] == "Ugx123"
    assert top["text"] == "Nice video"
    assert top["user_nickname"] == "Alice"
    assert top["user_sec_uid"] == "UCAlice"
    assert top["like_count"] == 7
    assert top["reply_to"] == ""
    assert top["create_time"] > 0

    reply = comments[1]
    assert reply["comment_id"] == "Ugx123.UgxReply"
    assert reply["reply_to"] == "Ugx123"
    assert reply["create_time"] == 1700000000
    assert token == "COMMENT_TOKEN"


@pytest.mark.contract
def test_extract_channel_videos_tolerates_non_mapping():
    assert extract_channel_videos(None) == ([], "")
    assert extract_comments("not-a-mapping") == ([], "")
