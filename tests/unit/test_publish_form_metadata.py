import json

import pytest

from app.media_tools import MediaToolError
from app.platforms.bilibili.publish_pure import _merge_add_v3_payload
from app.platforms.instagram import publish_pure as ig_pure
from app.platforms.instagram.publish_pure import (
    _prepare_video_and_cover,
    _validate_files,
)

pytestmark = pytest.mark.unit


def test_merge_add_v3_rejects_invalid_payload():
    assert _merge_add_v3_payload(None, {}, explicit_tid=False) is None
    assert _merge_add_v3_payload("not-json", {}, explicit_tid=False) is None
    assert _merge_add_v3_payload("[1]", {}, explicit_tid=False) is None


def test_merge_add_v3_core_fields_and_section():
    raw = json.dumps({"tid": 0, "videos": [{"filename": "v.mp4"}], "cover": ""})
    form = {
        "title": "T",
        "desc": "D",
        "copyright": 1,
        "tid": 7,
        "tag": "a,b",
    }
    result = _merge_add_v3_payload(
        raw, form, explicit_tid=True, cover_url="https://cover", force_cover=True
    )
    merged = json.loads(result)

    assert merged["title"] == "T"
    assert merged["desc"] == "D"
    assert merged["desc_format_id"] == 9999
    assert merged["tag"] == "a,b"
    assert merged["tid"] == 7
    assert merged["cover"] == "https://cover"
    assert merged["videos"][0]["title"] == "T"
    assert merged["copyright"] == 1
    assert merged["no_reprint"] == 1


def test_merge_add_v3_high_section_and_copyright_variants():
    high = _merge_add_v3_payload(
        json.dumps({"tid": 0}),
        {"title": "T", "desc": "D", "copyright": 1, "human_type2": 1001},
        explicit_tid=True,
    )
    merged = json.loads(high)
    assert merged["human_type2"] == 1001
    assert merged["tid"] == 21

    reproduced = _merge_add_v3_payload(
        json.dumps({"copyright": 1, "no_reprint": 1}),
        {"title": "T", "desc": "D", "copyright": 2, "source": "src"},
        explicit_tid=False,
    )
    merged = json.loads(reproduced)
    assert merged["copyright"] == 2
    assert merged["source"] == "src"
    assert "no_reprint" not in merged

    preserved = _merge_add_v3_payload(
        json.dumps({"copyright": 3}),
        {"title": "T", "desc": "D", "copyright": 1},
        explicit_tid=False,
    )
    assert json.loads(preserved)["copyright"] == 3


def test_merge_add_v3_flags_topics_and_dtime():
    form = {
        "title": "T",
        "desc": "D",
        "copyright": 1,
        "dynamic": "动态",
        "topic_id": 9,
        "topic_detail": {"id": 9},
        "mission_id": 3,
        "up_close_reply": 1,
        "dtime": 10**12,
    }
    merged = json.loads(
        _merge_add_v3_payload("{}", form, explicit_tid=False)
    )
    assert merged["dynamic"] == "动态"
    assert merged["topic_id"] == 9
    assert merged["topic_detail"] == {"id": 9}
    assert merged["mission_id"] == 3
    assert merged["up_close_reply"] == 1
    assert merged["dtime"] == 10**12

    past = json.loads(
        _merge_add_v3_payload(
            json.dumps({"dtime": 123}),
            {"title": "T", "desc": "D", "copyright": 1, "dtime": 0},
            explicit_tid=False,
        )
    )
    assert "dtime" not in past


def test_merge_add_v3_cover43_and_existing_tid():
    raw = json.dumps({"tid": 5, "cover43": "old", "videos": [{"title": "x"}]})
    form = {
        "title": "T",
        "desc": "D",
        "copyright": 1,
        "human_type2": 2000,
        "topic_id": 9,
    }
    merged = json.loads(
        _merge_add_v3_payload(
            raw, form, explicit_tid=True, cover_url="new", force_cover=True
        )
    )
    assert merged["cover"] == "new"
    assert merged["cover43"] == "new"
    assert merged["human_type2"] == 2000
    assert merged["tid"] == 5
    assert merged["topic_id"] == 9
    assert "topic_detail" not in merged
    assert "mission_id" not in merged
    assert merged["videos"] == [{"title": "T"}]


def test_merge_add_v3_keeps_existing_tid_without_explicit_section():
    merged = json.loads(
        _merge_add_v3_payload(
            json.dumps({"tid": 21}),
            {"title": "T", "desc": "D", "copyright": 1, "tid": 0},
            explicit_tid=False,
        )
    )
    assert merged["tid"] == 21
    assert merged["copyright"] == 1


def test_instagram_validate_files(tmp_path):
    assert _validate_files("image", []) == ([], "没有可用的本地媒体文件（路径不存在）")

    images = []
    for index in range(11):
        path = tmp_path / f"{index}.jpg"
        path.write_bytes(b"x")
        images.append(str(path))
    paths, error = _validate_files("image", images)
    assert paths == []
    assert "最多支持 10" in error

    bad = tmp_path / "a.txt"
    bad.write_bytes(b"x")
    paths, error = _validate_files("image", [str(bad)])
    assert "不支持的媒体文件格式" in error

    image = tmp_path / "a.jpg"
    image.write_bytes(b"x")
    paths, error = _validate_files("video", [str(image)])
    assert "视频发布需要视频文件" in error

    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    paths, error = _validate_files("video", [str(video)])
    assert error == ""
    assert paths == [video.resolve()]


def test_instagram_prepare_video_and_cover(monkeypatch, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-bytes")

    monkeypatch.setattr(
        ig_pure,
        "video_cover_and_meta",
        lambda path: (
            b"cover",
            {"video": {"width": 1080, "height": 1920, "duration": 12500}},
        ),
    )
    payload, cover, duration, width, height = _prepare_video_and_cover(video)
    assert payload == b"video-bytes"
    assert cover == b"cover"
    assert duration == 12.5
    assert (width, height) == (1080, 1920)


def test_instagram_prepare_video_fallback(monkeypatch, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-bytes")

    def _raise(path):
        raise MediaToolError("no ffmpeg")

    monkeypatch.setattr(ig_pure, "video_cover_and_meta", _raise)
    monkeypatch.setattr(ig_pure, "_fallback_jpeg_cover", lambda w, h: b"fallback")

    payload, cover, duration, width, height = _prepare_video_and_cover(video)
    assert payload == b"video-bytes"
    assert cover == b"fallback"
    assert duration == 5.0
    assert (width, height) == (720, 1280)
