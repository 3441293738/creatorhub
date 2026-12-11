import json
from pathlib import Path

import pytest

from app.platforms.facebook.publish_pure import (
    build_facebook_caption,
    validate_facebook_publish_files,
)
from app.platforms.instagram.publish_pure import build_ig_caption
from app.platforms.tiktok.publish_pure import _video_file, build_caption
from app.platforms.twitter.publish_pure import validate_twitter_publish_files
from app.platforms.youtube.publish_pure import (
    build_youtube_metadata,
    validate_youtube_publish_files,
)

pytestmark = pytest.mark.unit


def _file(tmp_path: Path, name: str, content: bytes = b"x") -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def test_facebook_validate_text_and_images(tmp_path):
    image = _file(tmp_path, "a.jpg")
    assert validate_facebook_publish_files("image", [str(image)]) == ([image], "")
    assert validate_facebook_publish_files("text", []) == ([], "")


def test_facebook_validate_errors(tmp_path):
    video = _file(tmp_path, "a.mp4")
    image = _file(tmp_path, "a.jpg")

    paths, error = validate_facebook_publish_files("video", [str(video), str(image)])
    assert paths == []
    assert "仅支持 1 个视频" in error

    bad = _file(tmp_path, "a.txt")
    paths, error = validate_facebook_publish_files("image", [str(bad)])
    assert paths == []
    assert "不支持的图片格式" in error

    empty = _file(tmp_path, "empty.jpg", b"")
    paths, error = validate_facebook_publish_files("image", [str(empty)])
    assert paths == []
    assert "为空" in error

    paths, error = validate_facebook_publish_files(
        "image", [str(tmp_path / "missing.jpg")]
    )
    assert "不存在" in error

    many = [str(_file(tmp_path, f"{index}.jpg")) for index in range(21)]
    paths, error = validate_facebook_publish_files("image", many)
    assert paths == []
    assert "最多支持 20" in error


def test_facebook_caption_builds_and_dedupes():
    assert build_facebook_caption("", "", "") == ""
    assert build_facebook_caption("T", "D", "#t1, t2") == "T\n\nD\n\n#t1 #t2"
    assert build_facebook_caption("T", "D #t1", "t1,t1") == "T\n\nD #t1"
    assert build_facebook_caption("T", "T plus", "") == "T plus"


def test_youtube_validate_files(tmp_path):
    video = _file(tmp_path, "v.mp4")
    thumb = _file(tmp_path, "cover.jpg")

    paths, picked_thumb, error = validate_youtube_publish_files(
        "video", [str(video), str(thumb)]
    )
    assert paths == [video]
    assert picked_thumb == thumb
    assert error == ""

    paths, picked_thumb, error = validate_youtube_publish_files(
        "video", [str(thumb)]
    )
    assert paths == []
    assert picked_thumb is None
    assert "必须上传" in error

    second = _file(tmp_path, "w.mp4")
    paths, _, error = validate_youtube_publish_files(
        "video", [str(video), str(second)]
    )
    assert "仅支持 1 个视频" in error

    bad_thumb = _file(tmp_path, "thumb.txt")
    paths, _, error = validate_youtube_publish_files(
        "video", [str(video)], thumbnail_path=str(bad_thumb)
    )
    assert "缩略图仅支持" in error


def test_youtube_metadata_builds_title_desc_tags():
    title, desc, tags = build_youtube_metadata("", "First line\nsecond", "a,b")
    assert title == "First line"
    assert "#a #b" in desc
    assert tags == ["a", "b"]

    title, desc, tags = build_youtube_metadata("Clip", "body", "", post_kind="shorts")
    assert "Shorts" in tags
    assert "#Shorts" in desc

    title, _, _ = build_youtube_metadata("x" * 120, "")
    assert len(title) == 100


def test_twitter_validate_files(tmp_path):
    images = [_file(tmp_path, f"{index}.jpg") for index in range(5)]
    paths, error = validate_twitter_publish_files(
        "image", [str(image) for image in images]
    )
    assert paths == []
    assert "最多支持 4" in error

    video = _file(tmp_path, "v.mp4")
    paths, error = validate_twitter_publish_files(
        "video", [str(video), str(images[0])]
    )
    assert "仅支持 1 个视频" in error

    gif = _file(tmp_path, "a.gif")
    paths, error = validate_twitter_publish_files("video", [str(gif)])
    assert paths == [gif]
    assert error == ""
    assert validate_twitter_publish_files("text", []) == ([], "")

    images = [_file(tmp_path, "a.jpg"), _file(tmp_path, "b.png")]
    paths, error = validate_twitter_publish_files(
        "image", [str(image) for image in images]
    )
    assert paths == images
    assert error == ""


def test_instagram_caption_dedupes_and_truncates():
    assert build_ig_caption("T", "D", "a,#A,b") == "T\nD\n#a #b"
    assert build_ig_caption("T", "T", "") == "T"
    assert len(build_ig_caption("x" * 3000, "", "", limit=100)) == 100


def test_tiktok_caption_and_video_file(tmp_path):
    assert build_caption("T", "D", "a,a") == "T\nD\n#a"
    assert build_caption("", "", "") == ""

    assert _video_file("image", [])[1].startswith("TikTok")
    assert "没有可用" in _video_file("video", [str(tmp_path / "missing.mp4")])[1]

    video = _file(tmp_path, "v.mp4")
    path, error = _video_file("video", [str(video)])
    assert error == ""
    assert Path(path) == video.resolve()


def test_twitter_validate_files_edge_cases(tmp_path):
    video = _file(tmp_path, "v.mp4")
    assert validate_twitter_publish_files("text", ["", str(video)]) == ([video], "")
    missing = tmp_path / "nope.jpg"
    assert "不存在" in validate_twitter_publish_files("text", [str(missing)])[1]
    empty = _file(tmp_path, "empty.jpg", b"")
    assert "为空" in validate_twitter_publish_files("image", [str(empty)])[1]
    bad = _file(tmp_path, "a.txt")
    assert "不支持的视频格式" in validate_twitter_publish_files("video", [str(bad)])[1]
    assert "不支持的图片格式" in validate_twitter_publish_files("image", [str(bad)])[1]


def test_youtube_validate_files_edge_cases(tmp_path):
    video = _file(tmp_path, "v.mp4")
    paths, thumb, error = validate_youtube_publish_files("video", ["", str(video)])
    assert paths == [video] and thumb is None and error == ""
    assert "不存在" in validate_youtube_publish_files(
        "video", [str(tmp_path / "nope.mp4")]
    )[2]
    empty = _file(tmp_path, "empty.mp4", b"")
    assert "为空" in validate_youtube_publish_files("video", [str(empty)])[2]
    bad = _file(tmp_path, "a.txt")
    assert "不支持该媒体格式" in validate_youtube_publish_files("video", [str(bad)])[2]

    cover = _file(tmp_path, "c.png")
    paths, thumb, error = validate_youtube_publish_files(
        "video", [str(video)], thumbnail_path=str(cover)
    )
    assert paths == [video] and thumb == cover and error == ""
    assert "缩略图文件不存在" in validate_youtube_publish_files(
        "video", [str(video)], thumbnail_path=str(tmp_path / "no.jpg")
    )[2]


def test_youtube_metadata_edge_paths():
    _, desc, tags = build_youtube_metadata("t", "", "a,A")
    assert tags == ["a"] and desc == "#a"

    _, _, tags = build_youtube_metadata("clip", "body #Shorts", "", post_kind="shorts")
    assert tags == []
    _, _, tags = build_youtube_metadata("clip", "body", "shorts", post_kind="shorts")
    assert tags == ["shorts"]


def test_facebook_validate_and_caption_edge_cases(tmp_path):
    video = _file(tmp_path, "v.mp4")
    assert validate_facebook_publish_files("", ["", str(video)]) == ([video], "")
    bad = _file(tmp_path, "a.txt")
    assert "不支持的视频格式" in validate_facebook_publish_files("video", [str(bad)])[1]
    assert "不支持的图片格式" in validate_facebook_publish_files("image", [str(bad)])[1]
    assert build_facebook_caption("", "only") == "only"


def test_instagram_fallback_cover():
    pytest.importorskip("PIL")
    from app.platforms.instagram.publish_pure import _fallback_jpeg_cover

    assert _fallback_jpeg_cover()[:2] == b"\xff\xd8"
    assert _fallback_jpeg_cover(1, 1)[:2] == b"\xff\xd8"


def test_instagram_prepare_video_and_cover(tmp_path, monkeypatch):
    from app.media_tools import MediaToolError
    from app.platforms.instagram import publish_pure as pub

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video-bytes")

    monkeypatch.setattr(
        pub,
        "video_cover_and_meta",
        lambda _p: (b"cover", {"video": {"width": 1080, "height": 1920, "duration": 15000}}),
    )
    data, cover, duration, width, height = pub._prepare_video_and_cover(video)
    assert data == b"video-bytes"
    assert (cover, duration, width, height) == (b"cover", 15.0, 1080, 1920)

    # 元数据缺字段时回落 720x1280 / 5s
    monkeypatch.setattr(pub, "video_cover_and_meta", lambda _p: (b"cover", {}))
    _, _, duration, width, height = pub._prepare_video_and_cover(video)
    assert (duration, width, height) == (5.0, 720, 1280)

    # 媒体工具失败时使用纯色 JPEG 兜底封面
    def _boom(_p):
        raise MediaToolError("ffmpeg missing")

    monkeypatch.setattr(pub, "video_cover_and_meta", _boom)
    data, cover, duration, width, height = pub._prepare_video_and_cover(video)
    assert data == b"video-bytes"
    assert cover[:2] == b"\xff\xd8"
    assert (duration, width, height) == (5.0, 720, 1280)


def test_instagram_validate_files_edges(tmp_path):
    from app.platforms.instagram.publish_pure import _validate_files

    video = _file(tmp_path, "v.mp4")
    paths, error = _validate_files("video", ["", str(video)])
    assert paths == [video.resolve()] and error == ""
    paths, error = _validate_files("video", [str(tmp_path / "nope.mp4")])
    assert paths == [] and "没有可用" in error
    bad = _file(tmp_path, "a.txt")
    assert "不支持的媒体文件格式" in _validate_files("image", [str(bad)])[1]
    image = _file(tmp_path, "a.jpg")
    assert "需要视频文件" in _validate_files("video", [str(image)])[1]
    many = [_file(tmp_path, f"{i}.jpg") for i in range(11)]
    assert "最多支持 10" in _validate_files("image", [str(p) for p in many])[1]


def test_instagram_caption_only_desc():
    assert build_ig_caption("", "D") == "D"


def test_douyin_passport_decision_and_latin1():
    from app.platforms.douyin.publish_pure import (
        _fix_latin1_utf8,
        _parse_passport_decision,
    )

    assert _fix_latin1_utf8("") == ""
    assert _fix_latin1_utf8("中文") == "中文"
    assert _fix_latin1_utf8("café") == "café"
    assert _fix_latin1_utf8("caf\u00c3\u00a9") == "café"

    assert _parse_passport_decision({}) == ""
    bad = json.dumps({"common_params": {"copywriting": "not-json"}})
    assert _parse_passport_decision(
        {"x-tt-verify-passport-decision": bad}
    ) == "需要安全验证"
    ways = json.dumps({"verify_way_name_list": "mobile_sms_verify,unknown"})
    hint = _parse_passport_decision({"X-TT-Verify-Passport-Decision": ways})
    assert "短信验证" in hint
