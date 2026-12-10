import pytest

from app.platforms.facebook.extract import (
    parse_facebook_dm_conversations,
    parse_facebook_dm_messages,
    parse_facebook_user,
)


@pytest.mark.contract
def test_parse_facebook_user_profile():
    profile = parse_facebook_user(
        {
            "id": "42",
            "name": "Alice",
            "username": "alice",
            "profile_picture": {"uri": "https://cdn.example.com/avatar.jpg"},
            "bio": "Hello bio",
            "followers_count": "1,200",
            "following_count": 34,
            "post_count": 12,
            "likes_count": "5.6K",
        }
    )

    assert profile["uid"] == "42"
    assert profile["unique_id"] == "alice"
    assert profile["nickname"] == "Alice"
    assert profile["avatar"] == "https://cdn.example.com/avatar.jpg"
    assert profile["signature"] == "Hello bio"
    assert profile["follower_count"] == 1200
    assert profile["following_count"] == 34
    assert profile["aweme_count"] == 12
    assert profile["total_favorited"] == 5600


@pytest.mark.contract
def test_parse_facebook_user_nested_payload_and_invalid():
    nested = parse_facebook_user(
        {"user": {"c_user": "99", "vanity": "bob", "full_name": "Bob"}}
    )
    assert nested["uid"] == "99"
    assert nested["unique_id"] == "bob"
    assert nested["nickname"] == "Bob"

    assert parse_facebook_user(None) == {}
    assert parse_facebook_user("bad") == {}


@pytest.mark.contract
def test_parse_facebook_dm_conversations():
    conversations = parse_facebook_dm_conversations(
        [
            {
                "conv_id": "t_1",
                "peer_uid": "u_1",
                "peer_nickname": "Alice",
                "avatar": "https://cdn.example.com/a.jpg",
                "last_text": "hi",
                "last_time": 1700000000,
                "unread_count": "2",
            },
            {
                "thread_id": "t_2",
                "peer_uid": "u_2",
                "name": "Bob",
                "last_time": "2025-11-01T12:00:00Z",
            },
            {"conv_id": "t_1", "peer_uid": "duplicate"},
            "bad",
        ]
    )

    assert len(conversations) == 2
    first = conversations[0]
    assert first["conv_id"] == "t_1"
    assert first["peer_sec_uid"] == "u_1"
    assert first["peer_nickname"] == "Alice"
    assert first["peer_avatar"] == "https://cdn.example.com/a.jpg"
    assert first["last_time"] == 1700000000
    assert first["unread_count"] == 2

    second = conversations[1]
    assert second["conv_id"] == "t_2"
    assert second["peer_nickname"] == "Bob"
    assert second["last_time"] > 0


@pytest.mark.contract
def test_parse_facebook_dm_messages():
    messages = parse_facebook_dm_messages(
        [
            {
                "msg_id": "m1",
                "direction": "in",
                "sender_uid": "u1",
                "sender_name": "Alice",
                "text": "hello",
                "created_at": 1700000000,
            },
            {
                "direction": "out",
                "text": "hi",
                "create_time": "2025-11-01T12:00:00Z",
            },
            {"direction": "weird", "text": "fallback", "created_at": 1700000001},
            {"text": ""},
            {"msg_id": "m1", "text": "duplicate"},
            "bad",
        ],
        conv_id="t_1",
    )

    assert len(messages) == 3
    assert messages[0]["msg_id"] == "m1"
    assert messages[0]["direction"] == "in"
    assert messages[0]["sender_name"] == "Alice"
    assert messages[0]["created_at"] == 1700000000

    assert messages[1]["direction"] == "out"
    assert messages[1]["msg_id"]
    assert messages[1]["created_at"] > 0

    assert messages[2]["direction"] == "in"
    assert messages[2]["text"] == "fallback"
