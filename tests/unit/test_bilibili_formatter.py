from datetime import datetime, timezone

import pytest

from app.platforms.bilibili.formatter import (
    _to_unix_seconds,
    bili_commit_request,
    bili_part_receipt,
    bili_part_request,
    bili_post_create_request,
    bili_req_upload_id_request,
    bili_upload_url,
    build_bili_form_from_task,
    common_to_bili,
    format_bili_form,
    has_comment,
    play_source_percent,
    validate_bili_form,
)

pytestmark = pytest.mark.unit


def test_common_to_bili_maps_and_truncates():
    out = common_to_bili(
        {
            "title": "T" * 100,
            "desc": "D" * 300,
            "tags": [f"t{i}" for i in range(12)],
            "cover": "cover.jpg",
            "timing": {"type": 1},
            "comment": "first",
        }
    )
    assert len(out["title"]) == 80
    assert len(out["desc"]) == 250
    assert len(out["bili_tags"]) == 10
    assert out["bili_cover"] == "cover.jpg"
    assert out["bili_comment"] == "first"
    assert common_to_bili(None) == {}


def test_has_comment_variants():
    assert has_comment("hi") is True
    assert has_comment("  ") is False
    assert has_comment({"content": "hi"}) is True
    assert has_comment({"contentList": ["", "hi"]}) is True
    assert has_comment({"contentList": []}) is False
    assert has_comment(None) is False


@pytest.mark.parametrize(
    "form, message",
    [
        ({}, "必须设置标题"),
        ({"title": "T" * 81}, "最多 80"),
        ({"title": "T", "desc": "D" * 251}, "简介最多 250"),
        ({"title": "T", "copyright": 2, "bili_tags": ["a"]}, "转载来源"),
        (
            {"title": "T", "copyright": 2, "source": "S" * 201, "bili_tags": ["a"]},
            "转载来源最多 200",
        ),
        ({"title": "T", "copyright": 2, "source": "S"}, "至少填写一个标签"),
        (
            {"title": "T", "copyright": 1, "bili_tags": [f"t{i}" for i in range(11)]},
            "不能超过10个",
        ),
        ({"title": "T", "copyright": 1, "bili_tags": ["a" * 21]}, "单个标签最多20字"),
        ({"title": "T", "bili_tags": ["a"], "dynamic": "d" * 234}, "粉丝动态最多 233"),
    ],
)
def test_validate_bili_form_errors(form, message):
    with pytest.raises(ValueError, match=message):
        validate_bili_form(form)


def test_validate_bili_form_accepts_topic_without_tags():
    validate_bili_form(
        {
            "title": "T",
            "copyright": 1,
            "bili_tags": [],
            "bili_topic": {"topic_name": "活动"},
        }
    )
    with pytest.raises(ValueError, match="标签话题合计"):
        validate_bili_form(
            {
                "title": "T",
                "copyright": 1,
                "bili_tags": [f"t{i}" for i in range(10)],
                "bili_topic": {"topic_name": "活动"},
            }
        )


def test_to_unix_seconds_variants():
    assert _to_unix_seconds(100) == 100
    assert _to_unix_seconds(1_700_000_000_000) == 1_700_000_000
    assert _to_unix_seconds(datetime(2026, 1, 1, tzinfo=timezone.utc)) == 1767225600
    assert _to_unix_seconds("2026-01-01T00:00:00Z") == 1767225600
    with pytest.raises(ValueError):
        _to_unix_seconds("")


def test_format_bili_form_requires_timing():
    with pytest.raises(ValueError, match="bili_timing"):
        format_bili_form({"title": "T"})


def test_format_bili_form_core_fields_and_flags():
    form = {
        "title": "标题",
        "desc": "简介",
        "copyright": 1,
        "bili_tags": ["a", "b"],
        "bili_no_reprint": True,
        "bili_open_elec": True,
        "bili_section": {"id": 21},
        "bili_sound_setting": ["dolby", "lossless_music"],
        "bili_interact": ["up_close_reply", "up_selection_reply", "up_close_danmu"],
        "bili_timing": {"type": 1},
        "bili_comment": {"content": "首评"},
    }
    out = format_bili_form(form)
    data = out["formData"]

    assert out["title"] == "标题"
    assert out["desc"] == "简介"
    assert out["commentStatus"] == 0
    assert data["human_type2"] == 21
    assert data["tag"] == "a,b"
    assert data["no_reprint"] == 1
    assert data["recreate"] == -1
    assert data["open_elec"] == 1
    assert data["dolby"] == 1
    assert data["lossless_music"] == 1
    assert data["up_close_danmu"] is True
    assert data["up_close_reply"] is True
    assert data["up_selection_reply"] is False


def test_format_bili_form_topic_and_schedule():
    form = {
        "title": "T",
        "desc": "D",
        "copyright": 1,
        "bili_tags": ["a"],
        "bili_topic": {
            "topic_name": "活动",
            "source": "src",
            "topic_id": 9,
            "mission_id": 3,
        },
        "bili_timing": {"type": 2, "time": 100},
    }
    out = format_bili_form(form, offset_time=lambda value: value + 10)
    data = out["formData"]

    assert data["tag"] == "活动,a"
    assert data["topic_detail"] == {"from_source": "src", "from_topic_id": 9}
    assert data["mission_id"] == 3
    assert data["topic_id"] == 9
    assert data["dtime"] == 110


def test_format_bili_form_reprint_ignores_topic():
    form = {
        "title": "T",
        "desc": "D",
        "copyright": 2,
        "source": "来源",
        "bili_tags": ["a"],
        "bili_topic": {"topic_name": "活动"},
        "bili_timing": {"type": 1},
    }
    data = format_bili_form(form)["formData"]
    assert data["tag"] == "a"
    assert "topic_detail" not in data
    assert data["source"] == "来源"


def test_build_bili_form_from_task():
    form = build_bili_form_from_task(
        title="",
        desc="第一行\n第二行",
        tags=["#a", "b"],
        schedule_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        bili_options={
            "copyright": 2,
            "source": "来源",
            "tid": 21,
            "up_close_danmu": True,
            "up_selection_reply": True,
            "dolby": True,
            "recreate": "yes",
            "creation_statement_id": "3",
            "watermark": True,
            "cover": "cover.jpg",
            "dynamic": "d" * 300,
        },
    )

    assert form["title"] == "第一行"
    assert form["bili_tags"] == ["a", "b"]
    assert form["copyright"] == 2
    assert form["source"] == "来源"
    assert form["bili_section"] == {"id": "21", "name": ""}
    assert form["bili_interact"] == ["up_close_danmu", "up_selection_reply"]
    assert form["bili_sound_setting"] == ["dolby"]
    assert form["bili_recreate"] is True
    assert form["creation_statement_id"] == 3
    assert form["watermark"] == {"state": 1}
    assert form["bili_cover"] == "cover.jpg"
    assert form["bili_timing"]["type"] == 2
    assert len(form["dynamic"]) == 233


def test_build_bili_form_falls_back_to_title_tag():
    form = build_bili_form_from_task(title="我的视频", bili_options={})
    assert form["bili_tags"] == ["我的视频"]

    invalid = build_bili_form_from_task(
        title="T", bili_options={"creation_statement_id": "bad"}
    )
    assert "creation_statement_id" not in invalid


def test_play_source_percent_groups():
    assert play_source_percent(None) == []
    assert play_source_percent({"pc": 0}) == []

    out = play_source_percent(
        {"pc": 50, "android": 30, "ios": 10, "h5": 10}
    )
    values = {item["name"]: item["value"] for item in out}
    assert values["PC"] == 50.0
    assert values["移动端"] == 40.0
    assert values["H5及小程序"] == 10.0
    assert values["其它"] == 0.0


def test_upos_request_helpers():
    node = {
        "endpoint": "//up.example.com",
        "upos_uri": "upos://bucket/path/file.bin",
        "uploadUrl": "https://up.example.com/upload",
        "auth": "auth-token",
        "upload_id": "upload-1",
        "chunk_size": 100,
    }
    assert bili_upload_url(node) == "https://up.example.com/bucket/path/file.bin"

    req = bili_req_upload_id_request(node, {"extra": 1})
    assert req["url"] == node["uploadUrl"]
    assert req["options"]["params"] == {"uploads": "", "output": "json", "extra": 1}
    assert req["options"]["headers"]["x-upos-auth"] == "auth-token"

    part = bili_part_request(node=node, part_number=2, data=b"x" * 100, total=250)
    params = part["options"]["params"]
    assert params["partNumber"] == 2
    assert params["chunk"] == 1
    assert params["chunks"] == 3
    assert params["start"] == 100
    assert params["end"] == 200
    assert params["total"] == 250

    assert bili_part_receipt(3) == {"eTag": "etag", "partNumber": 3}

    commit = bili_commit_request(node, {"x": 1}, b"data")
    assert commit["options"]["params"] == {
        "output": "json",
        "uploadId": "upload-1",
        "x": 1,
    }
    assert commit["options"]["data"] == b"data"

    create = bili_post_create_request({"title": "T"}, csrf="csrf", now_ms=123)
    assert create["url"].endswith("/x/vu/web/add/v3")
    assert create["options"]["params"] == {"t": 123, "csrf": "csrf"}
    assert create["options"]["data"] == {"title": "T"}
