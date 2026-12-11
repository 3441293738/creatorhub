import json
from pathlib import Path

import pytest

from app.platforms.facebook.extract import parse_facebook_aweme

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"


@pytest.mark.contract
def test_parse_comet_nested_post_fixture():
    raw = json.loads((FIXTURES / "comet_post.json").read_text(encoding="utf-8"))
    aweme = parse_facebook_aweme(raw)

    assert aweme is not None
    assert aweme.aweme_id == "555000111"
    assert aweme.desc == "Comet nested post"
    assert aweme.author_name == "Comet Alice"
    assert aweme.author_unique_id == "comet-alice"
    assert aweme.avatar == "https://cdn.example.com/comet-avatar.jpg"
    assert aweme.media_type == "video"
    assert aweme.duration == 90
    assert aweme.like_count == 25
    assert aweme.comment_count == 4
    assert aweme.medias[0].url == "https://cdn.example.com/comet-video.mp4"
    assert aweme.cover == "https://cdn.example.com/comet-cover.jpg"
    assert aweme.source_url.startswith("https://www.facebook.com/")
