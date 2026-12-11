import json
from pathlib import Path

import pytest

from app.platforms.youtube.extract import extract_channel_profile

FIXTURES = Path(__file__).parent / "fixtures" / "youtube"


@pytest.mark.contract
def test_extract_channel_profile_from_page_header_fixture():
    payload = json.loads((FIXTURES / "channel_profile.json").read_text(encoding="utf-8"))
    profile = extract_channel_profile(payload)

    assert profile["uid"] == "UCDETAIL"
    assert profile["sec_uid"] == "@detail-channel"
    assert profile["unique_id"] == "@detail-channel"
    assert profile["nickname"] == "Detail Channel"
    assert profile["avatar"] == "https://yt3.ggpht.com/channel-avatar.jpg"
    assert profile["signature"] == "Channel bio"
    assert profile["follower_count"] == 12000
    assert profile["aweme_count"] == 345


@pytest.mark.contract
def test_extract_channel_profile_from_legacy_c4_header():
    profile = extract_channel_profile(
        {
            "header": {
                "c4TabbedHeaderRenderer": {
                    "channelId": "UCLEGACY",
                    "title": "Legacy Channel",
                    "channelHandleText": {"runs": [{"text": "@legacy"}]},
                    "avatar": {
                        "thumbnails": [
                            { "url": "https://yt3.ggpht.com/legacy.jpg" }
                        ]
                    },
                    "subscriberCountText": {
                        "simpleText": "9.8K subscribers"
                    },
                    "videosCountText": { "simpleText": "77 videos" },
                }
            }
        }
    )

    assert profile["uid"] == "UCLEGACY"
    assert profile["unique_id"] == "@legacy"
    assert profile["nickname"] == "Legacy Channel"
    assert profile["avatar"] == "https://yt3.ggpht.com/legacy.jpg"
    assert profile["follower_count"] == 9800
    assert profile["aweme_count"] == 77


@pytest.mark.contract
def test_extract_channel_profile_empty_payload():
    assert extract_channel_profile({}) == {}
    assert extract_channel_profile(None) == {}
