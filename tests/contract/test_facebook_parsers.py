import json
from pathlib import Path

import pytest

from app.platforms.facebook.extract import parse_facebook_aweme

FIXTURES = Path(__file__).parent / "fixtures" / "facebook"


@pytest.mark.contract
def test_parse_facebook_video_post_fixture():
    raw = json.loads((FIXTURES / "post_video.json").read_text(encoding="utf-8"))
    aweme = parse_facebook_aweme(raw)

    assert aweme is not None
    assert aweme.aweme_id == "1234567890"
    assert aweme.desc == "Hello Facebook"
    assert aweme.author_name == "Alice"
    assert aweme.author_unique_id == "alice"
    assert aweme.avatar == "https://cdn.example.com/avatar.jpg"
    assert aweme.media_type == "video"
    assert aweme.quality_label == "HD"
    assert aweme.duration == 120
    assert aweme.like_count == 10
    assert aweme.comment_count == 3
    assert aweme.platform == "facebook"
    assert aweme.source_url.startswith("https://www.facebook.com/")
    assert len(aweme.medias) == 1
    assert aweme.medias[0].kind == "video"
    assert aweme.medias[0].url == "https://cdn.example.com/video.mp4"
    assert aweme.cover == "https://cdn.example.com/cover.jpg"


@pytest.mark.contract
def test_parse_facebook_photo_post_fixture():
    raw = json.loads((FIXTURES / "post_photos.json").read_text(encoding="utf-8"))
    aweme = parse_facebook_aweme(raw)

    assert aweme is not None
    assert aweme.aweme_id == "987654321"
    assert aweme.desc == "Photo post"
    assert aweme.media_type == "images"
    assert aweme.like_count == 5
    assert len(aweme.medias) == 1
    assert aweme.medias[0].kind == "image"
    assert aweme.medias[0].url == "https://cdn.example.com/photo.jpg"
    assert aweme.cover == "https://cdn.example.com/photo.jpg"


@pytest.mark.contract
@pytest.mark.parametrize("raw", [None, {}, "not-a-mapping", []])
def test_parse_facebook_aweme_invalid_input_returns_none(raw):
    assert parse_facebook_aweme(raw) is None
