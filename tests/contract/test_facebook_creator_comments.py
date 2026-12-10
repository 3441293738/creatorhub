import json
from pathlib import Path

import pytest

from app.platforms.facebook.extract import (
    parse_facebook_comment,
    parse_facebook_creator_work,
)

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"


@pytest.mark.contract
def test_parse_facebook_creator_work_from_video_fixture():
    raw = json.loads((FIXTURES / "post_video.json").read_text(encoding="utf-8"))
    work = parse_facebook_creator_work(raw)

    assert work is not None
    assert work["item_id"] == "1234567890"
    assert work["desc"] == "Hello Facebook"
    assert work["media_type"] == "video"
    assert work["cover_url"] == "https://cdn.example.com/cover.jpg"
    assert work["create_time"] == 1700000000
    assert work["like_count"] == 10
    assert work["comment_count"] == 3
    assert work["share_count"] == 2
    assert work["play_count"] == 100
    assert work["status"] == "公开"


@pytest.mark.contract
def test_parse_facebook_comment_graphql_shape():
    comment = parse_facebook_comment(
        {
            "node": {
                "comment_id": "c_100",
                "preferred_body": {"text": "Great post &amp; nice"},
                "author": {"name": "Commenter", "id": "u_1"},
                "feedback": {"reactors": {"count": 5}},
                "create_time": 1700000300,
            }
        }
    )

    assert comment is not None
    assert comment["comment_id"] == "c_100"
    assert comment["text"] == "Great post & nice"
    assert comment["user_nickname"] == "Commenter"
    assert comment["user_sec_uid"] == "u_1"
    assert comment["like_count"] == 5
    assert comment["create_time"] == 1700000300
    assert comment["reply_to"] == ""


@pytest.mark.contract
def test_parse_facebook_comment_reply_and_profile_url():
    reply = parse_facebook_comment(
        {
            "id": "c_200",
            "body": "A reply",
            "author": {
                "name": "Bob",
                "url": "https://www.facebook.com/bob",
            },
        },
        reply_to="c_100",
    )

    assert reply is not None
    assert reply["reply_to"] == "c_100"
    assert reply["user_sec_uid"] == "bob"


@pytest.mark.contract
def test_parse_facebook_comment_falls_back_to_generated_id():
    comment = parse_facebook_comment({"body": "text only", "user_nickname": "Nick"})
    assert comment is not None
    assert comment["comment_id"]
    assert comment["text"] == "text only"


@pytest.mark.contract
def test_parse_facebook_comment_invalid_returns_none():
    assert parse_facebook_comment(None) is None
    assert parse_facebook_comment({}) is None
