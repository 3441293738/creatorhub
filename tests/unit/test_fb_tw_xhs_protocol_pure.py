"""Facebook / X(Twitter) / 小红书 协议层纯函数测试：Cookie 解析、存储态、请求头、TOTP 与错误分类。"""
from __future__ import annotations

import base64
import hashlib
import json

import pytest

from app.platforms.facebook import protocol as fb
from app.platforms.twitter import protocol as tw
from app.platforms.xhs import protocol as xhs

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- #
# Facebook
# --------------------------------------------------------------------------- #
def test_fb_cookie_domain_and_merge_items():
    assert fb._is_facebook_cookie_domain("") is True
    assert fb._is_facebook_cookie_domain(None) is True
    assert fb._is_facebook_cookie_domain(".FB.com") is True
    assert fb._is_facebook_cookie_domain(".messenger.com") is True
    assert fb._is_facebook_cookie_domain(".example.com") is False

    items = [
        "junk",
        {"name": "c_user", "value": "42", "domain": ""},
        {"name": "datr", "value": "d", "domain": ".facebook.com"},
        {"name": "i_user", "value": "99", "domain": ".messenger.com"},
        {"name": "xs", "value": "x", "domain": ".example.com"},
        {"name": "", "value": "v", "domain": ".facebook.com"},
        {"name": "empty", "value": "", "domain": ".facebook.com"},
    ]
    cookies, hint = fb.parse_facebook_credential_input(json.dumps(items))
    assert cookies == {"i_user": "99", "c_user": "42", "datr": "d"}
    assert hint == "42"


def test_fb_credential_empty_and_invalid_json():
    assert fb.parse_facebook_credential_input("") == ({}, "")
    assert fb.parse_facebook_credential_input(None) == ({}, "")
    assert fb.parse_facebook_credential_input("   ") == ({}, "")

    # 以 `{` 开头但不是合法 JSON：走异常分支后按普通文本兜底
    assert fb.parse_facebook_credential_input("{not json") == ({}, "")
    # Mapping 但 cookies 不是 list、扁平项也无有效值：继续按文本解析
    assert fb.parse_facebook_credential_input(json.dumps({"cookies": {"nested": "x"}})) == (
        {},
        "",
    )
    # 纯文本且无 `=`：不进入 Cookie 键值解析
    assert fb.parse_facebook_credential_input("just some text") == ({}, "")


def test_fb_credential_json_mapping_variants():
    storage = {
        "cookies": [
            {"name": "c_user", "value": "1234", "domain": ".facebook.com"},
            {"name": "xs", "value": "tok", "domain": ".facebook.com"},
        ],
        "origins": [],
    }
    cookies, hint = fb.parse_facebook_credential_input(json.dumps(storage))
    assert cookies == {"c_user": "1234", "xs": "tok"}
    assert hint == "1234"

    flat = json.dumps({"c_user": 5678, "xs": "t2", "drop": None, "skip": ""})
    cookies, hint = fb.parse_facebook_credential_input(flat)
    assert cookies == {"c_user": "5678", "xs": "t2"}
    assert hint == "5678"


def test_fb_credential_cookie_header_and_multifield():
    cookies, hint = fb.parse_facebook_credential_input(
        'c_user=100012345; xs="abc"; datr=d; bad-name!==x'
    )
    assert cookies == {"c_user": "100012345", "xs": "abc", "datr": "d"}
    assert hint == "100012345"

    prefixed, _ = fb.parse_facebook_credential_input("Cookie: c_user=100012345; xs=abc")
    assert prefixed == {"c_user": "100012345", "xs": "abc"}

    multi, hint = fb.parse_facebook_credential_input(
        "alice----pass----c_user=100012345; xs=abc"
    )
    assert multi == {"c_user": "100012345", "xs": "abc"}
    assert hint == "alice"

    piped, hint = fb.parse_facebook_credential_input(
        "uid123|pass|c_user=100012345; xs=abc"
    )
    assert piped["c_user"] == "100012345"
    assert hint == "uid123"

    # 首段含 `=` 时不用它做 hint，回落到 c_user
    _, hint = fb.parse_facebook_credential_input("c_user=100012345; xs=abc|junk")
    assert hint == "100012345"

    # 多字段中没有同时含 c_user= 与 xs= 的段：cookie_seg 保持整体
    cookies, _ = fb.parse_facebook_credential_input("alice----c_user=1234")
    assert cookies["c_user"] == "1234"

    # i_user 已从 Cookie 解析出时不再走正则兜底
    cookies, _ = fb.parse_facebook_credential_input("c_user=1234; xs=x; i_user=5678")
    assert cookies == {"c_user": "1234", "xs": "x", "i_user": "5678"}


def test_fb_credential_regex_fallback():
    text = "name c_user = 1234 and xs = tok123 and i_user = 5678"
    cookies, hint = fb.parse_facebook_credential_input(text)
    assert cookies == {"c_user": "1234", "xs": "tok123", "i_user": "5678"}
    assert hint == "1234"


def test_fb_storage_state_and_page_switch_cookie(monkeypatch):
    monkeypatch.setattr(fb.time, "time", lambda: 1000)
    raw = fb.build_facebook_storage_state(
        {"c_user": "42", "xs": "s", "datr": "d", "": "", "empty": "", "  ": "x"}
    )
    items = json.loads(raw)["cookies"]
    assert {i["name"] for i in items} == {"c_user", "xs", "datr"}
    assert all(i["domain"] == ".facebook.com" for i in items)
    assert all(i["path"] == "/" for i in items)
    assert all(i["expires"] == 1000 + 365 * 86400 for i in items)
    assert all(i["secure"] is True and i["sameSite"] == "None" for i in items)
    http_only = {i["name"]: i["httpOnly"] for i in items}
    assert http_only == {"c_user": False, "xs": True, "datr": True}

    page = fb.build_page_switch_cookie(" 789 ")
    assert page == {
        "name": "i_user",
        "value": "789",
        "domain": ".facebook.com",
        "path": "/",
        "expires": 1000 + 30 * 86400,
        "httpOnly": False,
        "secure": True,
        "sameSite": "None",
    }


def test_fb_cookie_map_and_cookie_str():
    assert fb.cookie_map_from_state(None) == {}
    assert fb.cookie_map_from_state("") == {}
    assert fb.cookie_map_from_state(123) == {}
    assert fb.cookie_map_from_state("c_user=42; xs=s") == {"c_user": "42", "xs": "s"}

    assert fb.cookie_map_from_state(
        {"cookies": [{"name": "c_user", "value": "42", "domain": ".facebook.com"}]}
    ) == {"c_user": "42"}
    assert fb.cookie_map_from_state(
        {"c_user": "42", "xs": "s", "n": 3, "drop": None}
    ) == {"c_user": "42", "xs": "s", "n": "3"}

    assert fb.cookie_str_from_state({"c_user": "42", "xs": "s", "empty": ""}) == (
        "c_user=42; xs=s"
    )
    assert fb.cookie_str_from_state(None) == ""


def test_fb_web_headers_default_and_variants():
    headers = fb.build_facebook_web_headers({"c_user": "42", "xs": "s"})
    assert headers["User-Agent"] == fb.DEFAULT_FACEBOOK_UA
    assert headers["sec-ch-ua"] == (
        '"Chromium";v="131", "Google Chrome";v="131", "Not?A_Brand";v="99"'
    )
    assert headers["sec-ch-ua-platform"] == '"Windows"'
    assert headers["Cookie"] == "c_user=42; xs=s"
    assert headers["Accept-Language"] == "en-US,en;q=0.9"
    assert headers["Referer"] == "https://www.facebook.com/"
    assert headers["Sec-Fetch-Dest"] == "document"
    assert headers["viewport-width"] == "1920"
    assert headers["dpr"] == "1"

    edge = fb.build_facebook_web_headers(
        {},
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/140.0.0.0 Edg/140.0.0.0",
        referer="",
        accept_language="",
        include_cookie=False,
    )
    assert edge["sec-ch-ua-platform"] == '"macOS"'
    assert '"140"' in edge["sec-ch-ua"]
    assert "Microsoft Edge" in edge["sec-ch-ua"]
    assert "Cookie" not in edge
    assert edge["Referer"] == "https://www.facebook.com/"
    assert edge["Accept-Language"] == "en-US,en;q=0.9"

    linux = fb.build_facebook_web_headers(
        {}, user_agent="Mozilla/5.0 (X11; Linux x86_64) Chrome/133.0"
    )
    assert linux["sec-ch-ua-platform"] == '"Linux"'
    android = fb.build_facebook_web_headers(
        {}, user_agent="Mozilla/5.0 (Linux; Android 14) Chrome/133.0"
    )
    assert android["sec-ch-ua-platform"] == '"Windows"'

    # 无 Chrome 版本 + Cookie 为空：使用默认 major 且不写入 Cookie
    fallback = fb.build_facebook_web_headers({"c_user": ""}, user_agent="NoChrome")
    assert '"131"' in fallback["sec-ch-ua"]
    assert "Cookie" not in fallback


def test_fb_totp_members_and_comment_validation():
    assert (
        fb.compute_totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", timestamp=59, digits=8)
        == "94287082"
    )
    assert (
        fb.compute_totp("gezd gnbv-gy3t qojq gezd gnbv gy3t qojq", timestamp=59)
        == "287082"
    )
    with pytest.raises(ValueError, match="empty TOTP secret"):
        fb.compute_totp("   ")

    assert fb.parse_members_count("") == 0
    assert fb.parse_members_count(None) == 0
    assert fb.parse_members_count("3万") == 30000
    assert fb.parse_members_count("3M") == 3_000_000
    assert fb.parse_members_count("1B") == 1_000_000_000
    assert fb.parse_members_count("1.2亿") == 120_000_000
    assert fb.parse_members_count("12.345") == 12345
    assert fb.parse_members_count("1,234") == 1234
    # 第二个 token 未超过当前最大值，覆盖 `val > best` 为假的分支
    assert fb.parse_members_count("1.2K 100") == 1200

    assert fb.validate_final_comment_text("") == "评论文本不能为空"
    assert fb.validate_final_comment_text(None) == "评论文本不能为空"
    assert "未展开" in fb.validate_final_comment_text("{a|b}")
    assert "JSON 数组" in fb.validate_final_comment_text("[1,2]")
    assert fb.validate_final_comment_text("[oops]") == ""
    assert fb.validate_final_comment_text("hello") == ""


def test_fb_login_helpers():
    assert fb.has_facebook_login_cookies({"c_user": "42", "xs": "s"}) is True
    assert fb.has_facebook_login_cookies({"c_user": "42"}) is False
    assert fb.has_facebook_login_cookies({"c_user": "abc", "xs": "s"}) is False
    assert fb.has_facebook_login_cookies(None) is False

    assert fb.extract_c_user_uid({"c_user": " 42 "}) == "42"
    assert fb.extract_c_user_uid({"c_user": "abc"}) == ""
    assert fb.extract_c_user_uid(None) == ""
    assert fb.extract_i_user_page_id({"i_user": "99"}) == "99"
    assert fb.extract_i_user_page_id({"i_user": "x"}) == ""
    assert fb.extract_i_user_page_id(None) == ""


@pytest.mark.parametrize(
    "status_code, final_url, body, expected",
    [
        (403, "https://www.facebook.com/checkpoint/", "", "verification_required:"),
        (403, "https://www.facebook.com/recover/initiate", "", "verification_required:"),
        (403, "https://www.facebook.com/login/identify", "", "verification_required:"),
        (403, "https://www.facebook.com/suspended", "", "verification_required:"),
        (302, "https://www.facebook.com/login/", "", "logged_out:"),
        (200, "", '<input name="login"><input type="password">', "logged_out:"),
        (401, "", "", "logged_out:"),
        (429, "", "", "rate_limit:"),
        (200, "", "temporarily blocked", "rate_limit:"),
        (200, "", "You’re temporarily blocked", "rate_limit:"),
        (404, "", "", "not_found:"),
        (500, "", "", "http_500"),
        (200, "", "", ""),
    ],
)
def test_fb_payload_error_classification(status_code, final_url, body, expected):
    result = fb.classify_facebook_payload_error(status_code, final_url, body)
    if expected:
        assert result.startswith(expected)
    else:
        assert result == ""


# --------------------------------------------------------------------------- #
# X (Twitter)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "locale, accept_lang, client_lang",
    [
        ("", "en-US,en;q=0.9", "en"),
        ("en", "en-US,en;q=0.9", "en"),
        ("en-US", "en-US,en;q=0.9", "en"),
        ("en_GB", "en-GB,en;q=0.9", "en"),
        ("ja-JP", "ja-JP,ja;q=0.9,en-US;q=0.8,en;q=0.7", "ja"),
        ("ja", "ja,en;q=0.8", "ja"),
        ("zh-CN", "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7", "zh-cn"),
        ("zh-TW", "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7", "zh-tw"),
        ("zh_HK", "zh-HK,zh;q=0.9,en-US;q=0.8,en;q=0.7", "zh-tw"),
    ],
)
def test_tw_language_headers(locale, accept_lang, client_lang):
    assert tw.twitter_language_headers(locale) == (accept_lang, client_lang)


def test_tw_cookie_domain_and_merge_items():
    assert tw._is_twitter_cookie_domain("") is True
    assert tw._is_twitter_cookie_domain(".x.com") is True
    assert tw._is_twitter_cookie_domain(".twitter.com") is True
    assert tw._is_twitter_cookie_domain(".example.com") is False

    items = [
        "junk",
        {"name": "auth_token", "value": "legacy", "domain": ".twitter.com"},
        {"name": "auth_token", "value": "xval", "domain": ".x.com"},
        {"name": "ct0", "value": "c", "domain": ""},
        {"name": "drop", "value": "d", "domain": ".example.com"},
        {"name": "", "value": "v", "domain": ".x.com"},
        {"name": "empty", "value": "", "domain": ".x.com"},
    ]
    cookies, hint = tw.parse_twitter_credential_input(json.dumps(items))
    assert cookies == {"auth_token": "xval", "ct0": "c"}
    assert hint == ""


def test_tw_credential_empty_and_invalid_json():
    assert tw.parse_twitter_credential_input("") == ({}, "")
    assert tw.parse_twitter_credential_input(None) == ({}, "")
    assert tw.parse_twitter_credential_input("{bad json") == ({}, "")
    assert tw.parse_twitter_credential_input(json.dumps({"cookies": {"nested": "x"}})) == (
        {},
        "",
    )
    assert tw.parse_twitter_credential_input("just some text") == ({}, "")


def test_tw_credential_json_and_cookie_header():
    storage = json.dumps(
        {
            "cookies": [
                {"name": "auth_token", "value": "t1", "domain": ".x.com"},
                {"name": "ct0", "value": "c1", "domain": ".x.com"},
            ]
        }
    )
    assert tw.parse_twitter_credential_input(storage)[0] == {
        "auth_token": "t1",
        "ct0": "c1",
    }

    flat = json.dumps({"auth_token": "t2", "n": 3, "drop": None, "skip": ""})
    assert tw.parse_twitter_credential_input(flat)[0] == {"auth_token": "t2", "n": "3"}

    prefixed, hint = tw.parse_twitter_credential_input(
        'Cookie: auth_token="abc"; ct0=def'
    )
    assert prefixed == {"auth_token": "abc", "ct0": "def"}
    assert hint == ""

    # Cookie 串里有无 `=` 的碎片：跳过该片段
    assert tw.parse_twitter_credential_input("auth_token=abc; broken") == (
        {"auth_token": "abc"},
        "",
    )


def test_tw_credential_token_and_hints():
    raw_token = "0123456789abcdef0123456789abcdef01234567"
    cookies, hint = tw.parse_twitter_credential_input(raw_token)
    assert cookies == {"auth_token": raw_token}
    assert hint == ""

    ct0_val = "a" * 32
    cookies, _ = tw.parse_twitter_credential_input(f"ct0: {ct0_val}")
    assert cookies == {"ct0": ct0_val}

    assert tw.parse_twitter_credential_input("username: alice") == ({}, "alice")
    # 标签后跟保留字且无可用分隔符：不产生 hint
    assert tw.parse_twitter_credential_input("screen_name token") == ({}, "")

    multi, hint = tw.parse_twitter_credential_input(
        f"alice----pass----{raw_token}"
    )
    assert multi == {"auth_token": raw_token}
    assert hint == "alice"

    colon, hint = tw.parse_twitter_credential_input(f"bob:pass:{raw_token}")
    assert colon == {"auth_token": raw_token}
    assert hint == "bob"


def test_tw_storage_state(monkeypatch):
    monkeypatch.setattr(tw.time, "time", lambda: 2000)
    raw = tw.build_twitter_storage_state(
        {"auth_token": "a", "ct0": "c", "kdt": "k", "": "", "empty": "", " ": "z"}
    )
    items = json.loads(raw)["cookies"]
    assert len(items) == 6
    by = {(i["name"], i["domain"]): i for i in items}
    assert set(by) == {
        ("auth_token", ".x.com"),
        ("auth_token", ".twitter.com"),
        ("ct0", ".x.com"),
        ("ct0", ".twitter.com"),
        ("kdt", ".x.com"),
        ("kdt", ".twitter.com"),
    }
    assert by[("ct0", ".x.com")]["sameSite"] == "Lax"
    assert by[("ct0", ".x.com")]["httpOnly"] is False
    assert by[("auth_token", ".x.com")]["httpOnly"] is True
    assert by[("kdt", ".twitter.com")]["httpOnly"] is True
    assert by[("auth_token", ".x.com")]["sameSite"] == "None"
    assert all(i["expires"] == 2000 + 365 * 86400 for i in items)
    assert all(i["secure"] is True for i in items)


def test_tw_cookie_map_and_cookie_str():
    assert tw.cookie_map_from_state(None) == {}
    assert tw.cookie_map_from_state("") == {}
    assert tw.cookie_map_from_state(123) == {}
    assert tw.cookie_map_from_state("auth_token=abc") == {"auth_token": "abc"}
    assert tw.cookie_map_from_state(
        {"cookies": [{"name": "auth_token", "value": "t", "domain": ".x.com"}]}
    ) == {"auth_token": "t"}
    assert tw.cookie_map_from_state(
        {"auth_token": "t", "n": 3, "drop": None}
    ) == {"auth_token": "t", "n": "3"}
    assert tw.cookie_str_from_state({"auth_token": "t", "ct0": "c"}) == (
        "auth_token=t; ct0=c"
    )
    assert tw.cookie_str_from_state(None) == ""


def test_tw_extract_twid_uid_empty():
    assert tw.extract_twid_uid({}) == ""
    assert tw.extract_twid_uid({"twid": "  "}) == ""
    assert tw.extract_twid_uid({"twid": "no-uid"}) == ""

    assert tw.has_twitter_login_cookies({"auth_token": "t"}) is True
    assert tw.has_twitter_login_cookies({"ct0": "c"}) is False
    assert tw.has_twitter_login_cookies(None) is False


def test_tw_web_headers_default_and_variants():
    headers = tw.build_twitter_web_headers({"auth_token": "a", "ct0": "c"})
    assert headers["User-Agent"] == tw.DEFAULT_TWITTER_UA
    assert headers["Authorization"] == f"Bearer {tw.TWITTER_WEB_BEARER_DECODED}"
    assert headers["x-csrf-token"] == "c"
    assert headers["x-twitter-auth-type"] == "OAuth2Session"
    assert headers["Cookie"] == "auth_token=a; ct0=c"
    assert headers["Accept-Language"] == "en-US,en;q=0.9"
    assert headers["x-twitter-client-language"] == "en"
    assert headers["Referer"] == "https://x.com/"
    assert headers["Origin"] == "https://x.com"
    assert headers["sec-ch-ua"] == (
        '"Chromium";v="146", "Google Chrome";v="146", "Not?A_Brand";v="99"'
    )
    assert headers["sec-ch-ua-platform"] == '"Windows"'

    minimal = tw.build_twitter_web_headers({})
    assert "x-csrf-token" not in minimal
    assert "x-twitter-auth-type" not in minimal
    assert "Cookie" not in minimal

    edge = tw.build_twitter_web_headers(
        {"ct0": "c"},
        user_agent="Mozilla/5.0 (Macintosh) Chrome/140.0.0.0 Edg/140.0.0.0",
        locale="ja-JP",
        referer="",
    )
    assert edge["sec-ch-ua-platform"] == '"macOS"'
    assert '"140"' in edge["sec-ch-ua"]
    assert "Microsoft Edge" in edge["sec-ch-ua"]
    assert edge["x-twitter-client-language"] == "ja"
    assert edge["Accept-Language"].startswith("ja-JP")
    assert edge["Referer"] == "https://x.com/"

    linux = tw.build_twitter_web_headers(
        {}, user_agent="Mozilla/5.0 (X11; Linux x86_64) Chrome/133.0"
    )
    assert linux["sec-ch-ua-platform"] == '"Linux"'
    android = tw.build_twitter_web_headers(
        {}, user_agent="Mozilla/5.0 (Linux; Android 14) Chrome/133.0"
    )
    assert android["sec-ch-ua-platform"] == '"Windows"'

    fallback = tw.build_twitter_web_headers({}, user_agent="NoChrome 1.0")
    assert '"146"' in fallback["sec-ch-ua"]


def test_tw_syndication_totp_and_retweet():
    assert tw.syndication_token("1234567890") == "6iio5bzbw"
    assert tw.syndication_token("400000000000000") == "198lnpq3h9dc2"
    assert tw.syndication_token("0000000") == "0"
    assert tw.syndication_token("abc") == "0"
    assert tw.syndication_token("") == "0"

    assert (
        tw.compute_totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", timestamp=59, digits=8)
        == "94287082"
    )
    assert (
        tw.compute_totp("gezd gnbv-gy3t qojq gezd gnbv gy3t qojq", timestamp=59)
        == "287082"
    )
    with pytest.raises(ValueError, match="empty TOTP secret"):
        tw.compute_totp("")

    packed = tw.format_retweet_result_str("1", "https://x.com/a/1", "alice", 3)
    assert packed == "1###https://x.com/a/1###alice###3"
    bad = tw.parse_retweet_result_str("1###url###acct###notint")
    assert bad == {
        "tweet_id": "1",
        "tweet_url": "url",
        "target_account": "acct",
        "repin_count": 0,
    }
    assert tw.parse_retweet_result_str("") == {
        "tweet_id": "",
        "tweet_url": "",
        "target_account": "",
        "repin_count": 0,
    }


def test_tw_payload_error_edge_branches():
    # errors 列表中的非 Mapping 元素被跳过，后续合法错误码生效
    assert tw.classify_twitter_payload_error(
        400, {"errors": ["bad", {"code": 89}]}
    ).startswith("logged_out:")

    # 有 message 无 code：仅拼接消息
    assert tw.classify_twitter_payload_error(
        200, {"errors": [{"message": "plain message"}]}
    ) == "plain message"

    # code 非数字：int() 失败被忽略，仍返回 message
    assert tw.classify_twitter_payload_error(
        200, {"errors": [{"code": "abc", "message": "still here"}]}
    ) == "still here"

    # errors 不是 list 且 error 不是 str：使用 fallback_text
    assert tw.classify_twitter_payload_error(
        200, {"errors": "oops", "error": 5}, "  fallback text  "
    ) == "fallback text"

    # errors 缺失但 error 是字符串：直接作为消息
    assert tw.classify_twitter_payload_error(200, {"error": "boom"}) == "boom"

    # 非 Mapping payload 且无 fallback
    assert tw.classify_twitter_payload_error(500, "boom") == "http_500"


@pytest.mark.parametrize(
    "status_code, payload, expected",
    [
        (401, {}, "logged_out:"),
        (400, {"errors": [{"code": 32}]}, "logged_out:"),
        (403, {"errors": [{"code": 226}]}, "verification_required:"),
        (403, {"errors": [{"message": "looks like it might be automated"}]}, "verification_required:"),
        (403, {"errors": [{"code": 326}]}, "verification_required:"),
        (403, {"errors": [{"message": "account locked"}]}, "verification_required:"),
        (403, {"errors": [{"code": 64}]}, "verification_required:"),
        (403, {"errors": [{"message": "account suspended"}]}, "verification_required:"),
        (429, {}, "rate_limit:"),
        (400, {"errors": [{"code": 88}]}, "rate_limit:"),
        (400, {"errors": [{"code": 344}]}, "rate_limit:"),
        (400, {"errors": [{"message": "rate limit exceeded"}]}, "rate_limit:"),
        (403, {"errors": [{"code": 187}]}, "X 拒绝重复推文内容"),
        (403, {"errors": [{"message": "status is a duplicate"}]}, "X 拒绝重复推文内容"),
        (404, {}, "not_found:"),
        (400, {"errors": [{"code": 34}]}, "not_found:"),
        (400, {"errors": [{"message": "not found"}]}, "not_found:"),
        (403, {}, "api_forbidden:"),
        (200, {}, "http_200"),
    ],
)
def test_tw_payload_error_classification_branches(status_code, payload, expected):
    assert tw.classify_twitter_payload_error(status_code, payload).startswith(expected)


# --------------------------------------------------------------------------- #
# 小红书 (XHS)
# --------------------------------------------------------------------------- #
def _xhs_encode(obj) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii").translate(xhs._CUSTOM_B64_TRANS)


def _xhs_decode(value: str) -> dict:
    std = value.translate(xhs._CUSTOM_B64_DEC)
    std += "=" * ((4 - len(std) % 4) % 4)
    return json.loads(base64.b64decode(std.encode("ascii")).decode("utf-8"))


def test_xhs_common_default_without_a1_and_b1():
    # 无 a1、无 b1：跳过 x5/x8 覆盖分支，走默认结构
    obj = _xhs_decode(xhs._build_xs_common_with_b1("", ""))
    assert obj["x5"] == ""
    assert obj["x8"] == ""
    assert obj["x2"] == "Windows"
    assert obj["x9"] == xhs._crc32_js_int("")
    assert obj["x3"] == "xhs-pc-web"
    assert obj["x10"] == 0

    # 有 b1 无 a1：仅覆盖 x8
    only_b1 = _xhs_decode(xhs._build_xs_common_with_b1("web_session=x", "B1"))
    assert only_b1["x5"] == ""
    assert only_b1["x8"] == "B1"
    assert only_b1["x9"] == xhs._crc32_js_int("B1")


def test_xhs_common_base_decode_non_dict_and_error():
    # base 解码结果不是 dict：回落默认结构
    list_b64 = _xhs_encode([1, 2, 3])
    obj = _xhs_decode(
        xhs._build_xs_common_with_b1("a1=A", "B", base_xs_common=list_b64)
    )
    assert obj["x5"] == "A"
    assert obj["x8"] == "B"

    # base 无法解码：异常被吞掉，回落默认结构
    broken = _xhs_decode(
        xhs._build_xs_common_with_b1("a1=A", "B", base_xs_common="!!!")
    )
    assert broken["x5"] == "A"
    assert broken["x8"] == "B"
    assert broken["x9"] == xhs._crc32_js_int("B")


def test_xhs_common_dsl_pair_and_overrides():
    base = _xhs_encode(
        {
            "s0": 5,
            "s1": "",
            "x0": "1",
            "x1": "4.3.5",
            "x2": "old",
            "x3": "xhs-pc-web",
            "x4": "4.86.0",
            "x5": "old-a1",
            "x6": "",
            "x7": "",
            "x8": "old-b1",
            "x9": 1,
            "x10": 2,
            "x11": "normal",
        }
    )
    obj = _xhs_decode(
        xhs._build_xs_common_with_b1(
            "a1=NEW",
            "B2",
            base_xs_common=base,
            x2="Mac OS",
            sign_count=7,
            dsl_pair="d1=1,d2=2",
        )
    )
    assert obj["x2"] == "Mac OS"
    assert obj["x5"] == "NEW"
    assert obj["x8"] == "B2"
    assert obj["x10"] == 7
    assert obj["x12"] == "d1=1,d2=2"
    # x6 为空，走纯 b1 的 CRC 分支
    assert obj["x9"] == xhs._crc32_js_int("B2")


def test_xhs_coherent_headers_zero_major():
    headers = xhs._coherent_direct_headers(
        "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0.0.0", "chrome0"
    )
    assert headers["user-agent"] == "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0.0.0"
    assert headers["sec-ch-ua"] == (
        '"Chromium";v="0", "Google Chrome";v="0", "Not;A=Brand";v="99"'
    )
    assert headers["sec-ch-ua-platform"] == '"Windows"'
    assert headers["sec-ch-ua-mobile"] == "?0"


def test_xhs_cookie_helpers_crc_and_platform():
    assert xhs._parse_cookie_pairs("a1=abc; web_session=xyz; broken; =empty") == {
        "a1": "abc",
        "web_session": "xyz",
    }
    assert xhs._parse_cookie_pairs("") == {}

    jar: dict[str, str] = {}
    assert xhs._apply_set_cookie_to_map(jar, "a1=abc; Path=/; HttpOnly") is True
    assert jar == {"a1": "abc"}
    assert xhs._apply_set_cookie_to_map(jar, "a1=abc; Path=/") is False
    assert xhs._apply_set_cookie_to_map(jar, "a1=; Max-Age=0") is True
    assert jar == {}
    assert xhs._apply_set_cookie_to_map(jar, "broken") is False
    assert xhs._apply_set_cookie_to_map(jar, "=v") is False
    # 清理不存在的 key 返回 False
    assert xhs._apply_set_cookie_to_map(jar, "missing=; Max-Age=0") is False

    assert xhs._crc32_js_int("") == xhs._crc32_js_bytes(b"") == -306674912
    assert xhs._crc32_js_int("abc") == xhs._crc32_js_bytes(b"abc")

    assert xhs._x2_for_ua("Mozilla/5.0 (Macintosh)") == "Mac OS"
    assert xhs._x2_for_ua("Mozilla/5.0 (X11; Linux x86_64)") == "Linux"
    assert xhs._x2_for_ua("Mozilla/5.0 (Windows NT 10.0)") == "Windows"
    assert xhs._x2_for_ua("Mozilla/5.0 (Linux; Android 14)") == "Windows"

    assert xhs._grease_brand_for_major(99) == '"Not(A:Brand";v="99"'
    assert xhs._grease_brand_for_major(146) == '"Not:A-Brand";v="24"'


def test_xhs_common_md5_sign_branch():
    base = _xhs_encode(
        {
            "s0": 5,
            "s1": "",
            "x0": "1",
            "x1": "4.3.5",
            "x2": "Windows",
            "x3": "xhs-pc-web",
            "x4": "4.86.0",
            "x5": "old-a1",
            "x6": 10,
            "x7": "old-sig",
            "x8": "old-b1",
            "x9": 1,
            "x10": 2,
            "x11": "normal",
        }
    )
    obj = _xhs_decode(
        xhs._build_xs_common_with_b1(
            "a1=NEW", "B1", base_xs_common=base, xt="10", xs="new-sig"
        )
    )
    assert obj["x6"] == 10
    assert obj["x7"] == "new-sig"
    # x6/x7 均存在：x9 走 md5 + CRC32(bytes) 分支
    assert obj["x9"] == xhs._crc32_js_bytes(bytes.fromhex(hashlib.md5(b"10new-sigB1").hexdigest()))


def test_xhs_coherent_headers_rewrites_ua_and_edge():
    headers = xhs._coherent_direct_headers(
        "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/120.0.0.0 Edg/120.0.0.0",
        "chrome140",
    )
    assert "Chrome/140.0.0.0" in headers["user-agent"]
    assert "Edg/140.0.0.0" in headers["user-agent"]
    assert "Microsoft Edge" in headers["sec-ch-ua"]
    assert headers["sec-ch-ua-platform"] == '"macOS"'
