import json

import pytest

from app.platforms.bilibili.publish_pure import _resolve_creation_statement_id
from app.platforms.channels.publish_pure import (
    _norm_label,
    _parse_channels_post_create,
)
from app.platforms.douyin.publish_pure import (
    _fix_latin1_utf8,
    _parse_create_payload,
    _parse_passport_decision,
)
from app.platforms.kuaishou.publish_pure import (
    _is_kuaishou_draft_path,
    _is_kuaishou_submit_path,
    _published_work_url,
)
from app.platforms.rednote.publish_pure import (
    _looks_like_any_visibility_label,
    _matches_visibility_group,
    _publish_url,
    _rednote_api_privacy_type,
)
from app.platforms.xhs.publish_pure import _api_privacy_type, _result_url

pytestmark = pytest.mark.unit


def test_douyin_create_payload_variants():
    assert _parse_create_payload({"status_code": 0, "item_id": "123"}) == (
        True, "123", ""
    )
    assert _parse_create_payload({"status_code": "0", "aweme": {"aweme_id": "456"}}) == (
        True, "456", ""
    )
    assert _parse_create_payload({"status_msg": "视频已发布", "postId": "789"}) == (
        True, "789", ""
    )
    assert _parse_create_payload({"status_code": 5, "status_msg": "被限流"}) == (
        False, "", "被限流"
    )
    assert _parse_create_payload({"status_code": 5}) == (False, "", "status_code=5")
    assert _parse_create_payload(None) == (False, "", "")


def test_douyin_passport_decision_and_latin1_fix():
    assert _fix_latin1_utf8("caf\u00c3\u00a9") == "café"
    assert _parse_passport_decision({}) == ""

    decision = {
        "common_params": {
            "copywriting": json.dumps({"title": "安全提示", "desc": "请完成验证"})
        },
        "verify_way_name_list": "mobile_sms_verify,qr_code_verify",
    }
    hint = _parse_passport_decision(
        {"X-TT-Verify-Passport-Decision": json.dumps(decision)}
    )
    assert "安全提示：请完成验证" in hint
    assert "短信验证、扫码验证" in hint

    assert _parse_passport_decision({"x-tt-verify-passport-decision": "not-json"}) == (
        "需要安全验证"
    )


def test_channels_label_and_post_create():
    assert _norm_label("  Hello\u3000World  ") == "hello world"

    assert _parse_channels_post_create({"errCode": 0, "exportId": "e1"}) == (
        True, "e1", ""
    )
    assert _parse_channels_post_create({"data": {"exportId": "e2"}}) == (
        True, "e2", ""
    )
    assert _parse_channels_post_create({"errCode": 7, "errMsg": "失败"}) == (
        False, "", "失败"
    )
    assert _parse_channels_post_create(
        {"baseResp": {"errcode": 8, "errmsg": "基础失败"}}
    ) == (False, "", "基础失败")
    assert _parse_channels_post_create("bad") == (False, "", "")


def test_kuaishou_work_url_and_paths():
    assert _published_work_url({"photoId": "abc12345"}) == (
        "https://www.kuaishou.com/short-video/abc12345"
    )
    assert _published_work_url({"data": {"work_id": "work-123456"}}) == (
        "https://www.kuaishou.com/short-video/work-123456"
    )
    assert _published_work_url({"photoId": "12345678"}) == ""
    assert _published_work_url({"other": "none"}) == ""

    assert _is_kuaishou_draft_path("/rest/cp/works/draft/save") is True
    assert _is_kuaishou_draft_path("/rest/cp/works/submit") is False
    assert _is_kuaishou_draft_path("/other/draft/save") is False

    assert _is_kuaishou_submit_path("/rest/cp/works/publish/submit") is True
    assert _is_kuaishou_submit_path("/rest/cp/works/v2/video/pc/submit") is True
    assert _is_kuaishou_submit_path("/rest/cp/works/upload/pre") is False
    assert _is_kuaishou_submit_path("/other/submit") is False


def test_channels_post_create_empty_payload():
    from app.platforms.channels.publish_pure import _parse_channels_post_create

    assert _parse_channels_post_create({}) == (False, "", "")


def test_rednote_visibility_label_detection():
    from app.platforms.rednote.publish_pure import _looks_like_any_visibility_label

    assert _looks_like_any_visibility_label("公开可见\n更多") is True
    assert _looks_like_any_visibility_label("") is False


def test_kuaishou_work_url_nested_list():
    assert _published_work_url([{"x": {"workId": "abcd1234"}}]) == (
        "https://www.kuaishou.com/short-video/abcd1234"
    )
    assert _published_work_url([{"x": 1}]) == ""


def test_rednote_url_visibility_and_privacy():
    assert "target=video" in _publish_url("video")
    assert "target=image" in _publish_url("image")

    assert _matches_visibility_group("公开可见", "public") is True
    assert _matches_visibility_group("好友可见", "friends") is True
    assert _matches_visibility_group("随便看看", "public") is False
    assert _matches_visibility_group("", "public") is False

    assert _looks_like_any_visibility_label("Private") is True
    assert _looks_like_any_visibility_label("公开\n更多") is True
    assert _looks_like_any_visibility_label("hello") is False

    assert _rednote_api_privacy_type("public") == 0
    assert _rednote_api_privacy_type("private") == 1
    with pytest.raises(ValueError):
        _rednote_api_privacy_type("friends")


def test_xhs_result_url_and_privacy():
    assert _result_url({"data": {"id": "n1"}}) == (
        "https://www.xiaohongshu.com/explore/n1"
    )
    assert _result_url({"data": {"note_id": "n2"}}) == (
        "https://www.xiaohongshu.com/explore/n2"
    )
    assert _result_url({}) == ""

    assert _api_privacy_type("public") == 0
    assert _api_privacy_type("private") == 1
    with pytest.raises(ValueError):
        _api_privacy_type("friends")


def test_bilibili_creation_statement_resolution():
    assert _resolve_creation_statement_id({}, 2) == -2
    assert _resolve_creation_statement_id({"creation_statement_id": 3}, 1) == 3
    assert _resolve_creation_statement_id({"creation_statement_id": 99}, 1) == -1
    assert _resolve_creation_statement_id({"declaration_index": 0}, 1) == -1
    assert _resolve_creation_statement_id({"declaration_index": 2}, 1) == 4
    assert _resolve_creation_statement_id({"statement": -2}, 1) == -2
    assert _resolve_creation_statement_id({"declaration_index": "bad"}, 1) == -1
    assert _resolve_creation_statement_id({"creation_statement_id": "bad"}, 1) == -1
