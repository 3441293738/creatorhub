import json
from pathlib import Path

import pytest

from app.platforms.facebook.extract import (
    extract_graphql_comments,
    extract_graphql_groups,
    extract_graphql_pages,
    extract_graphql_posts,
    extract_pages_from_html,
    extract_sjs_json_from_html,
    parse_facebook_aweme,
)

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"


@pytest.mark.contract
def test_extract_graphql_posts_from_comet_fixture():
    payload = json.loads((FIXTURES / "comet_post.json").read_text(encoding="utf-8"))
    posts = extract_graphql_posts(payload)

    assert len(posts) == 1
    assert "comet_sections" in posts[0]
    assert parse_facebook_aweme(posts[0]).aweme_id == "555000111"


@pytest.mark.contract
def test_extract_graphql_comments_and_deduplicates():
    payload = {
        "data": {
            "node": {
                "__typename": "Comment",
                "id": "c1",
                "body": {"text": "hello"},
                "author": {"name": "Alice", "id": "u1"},
            },
            "echo": {
                "__typename": "Comment",
                "id": "c1",
                "body": {"text": "hello"},
                "author": {"name": "Alice", "id": "u1"},
            },
        }
    }
    comments = extract_graphql_comments(payload)

    assert len(comments) == 1
    assert comments[0]["comment_id"] == "c1"
    assert comments[0]["text"] == "hello"


@pytest.mark.contract
def test_extract_graphql_pages():
    payload = {
        "data": {
            "node": {
                "__typename": "Page",
                "id": "p1",
                "name": "Page One",
                "url": "https://www.facebook.com/page-one",
                "followers_count": "1,200",
                "profile_picture": {"uri": "https://cdn.example.com/page.jpg"},
            }
        }
    }
    pages = extract_graphql_pages(payload)

    assert len(pages) == 1
    page = pages[0]
    assert page["page_id"] == "p1"
    assert page["name"] == "Page One"
    assert page["members_count"] == 1200
    assert page["avatar"] == "https://cdn.example.com/page.jpg"
    assert page["is_profile_plus"] is False


@pytest.mark.contract
def test_extract_graphql_groups():
    payload = {
        "data": {
            "node": {
                "__typename": "Group",
                "id": "g1",
                "name": "Group One",
                "url": "https://www.facebook.com/groups/g1",
                "group_member_profiles": {
                    "formatted_count_text": "2.3K members"
                },
            }
        }
    }
    groups = extract_graphql_groups(payload)

    assert len(groups) == 1
    group = groups[0]
    assert group["group_id"] == "g1"
    assert group["name"] == "Group One"
    assert group["members_count"] == 2300
    assert group["is_admin"] is False


@pytest.mark.contract
def test_extract_pages_from_html():
    html = (
        '<script>{"is_profile_plus":true,"id":"123456",'
        '"name":"Page One"}</script>'
    )
    pages = extract_pages_from_html(html)

    assert len(pages) == 1
    assert pages[0]["page_id"] == "123456"
    assert pages[0]["name"] == "Page One"
    assert "profile.php?id=123456" in pages[0]["link"]
    assert pages[0]["is_profile_plus"] is True


@pytest.mark.contract
def test_extract_sjs_json_from_html_filters_chunks():
    valid = (
        '<script type="application/json">'
        '{"comet_sections":{"content":{}},"pad":"' + "x" * 80 + '"}'
        "</script>"
    )
    invalid = (
        '<script type="application/json">{not-json comet_sections}</script>'
    )
    short = '<script type="application/json">comet_sections</script>'

    result = extract_sjs_json_from_html(valid + invalid + short)
    assert result == [{"comet_sections": {"content": {}}, "pad": "x" * 80}]
    assert extract_sjs_json_from_html("") == []
