import base64
import hashlib
import json
import re
from uuid import UUID

import pytest

from app.platforms.facebook.protocol import (
    _is_facebook_cookie_domain,
    cookie_map_from_state as fb_cookie_map,
    extract_c_user_uid,
    extract_i_user_page_id,
    has_facebook_login_cookies,
    parse_members_count,
    validate_final_comment_text as fb_validate_comment,
)
from app.platforms.instagram.protocol import (
    _seeded_uuid,
    derive_device_id,
    form_encode,
    form_value_to_string,
    format_raw_client_time,
    full_mobile_user_agent,
    generate_upload_id,
    get_priority,
    ig_comment_breadcrumb,
    ig_legacy_session_id,
    ig_legacy_stream_buffer,
    ig_thumbnail_wait_ms,
    ig_video_duration_values,
    is_valid_android_device_ua,
    parse_android_device_ua,
    pick_android_device_ua,
    timezone_offset_seconds,
    totp_token_at,
    unique_time_id,
)
from app.platforms.tiktok.protocol import (
    classify_tiktok_api,
    protocol_summary,
    signed_request_evidence,
)
from app.platforms.twitter.protocol import (
    _is_twitter_cookie_domain,
    extract_twid_uid,
    format_retweet_result_str,
    has_twitter_login_cookies,
    parse_retweet_result_str,
    syndication_token,
    twitter_language_headers,
)
from app.platforms.douyin.protocol import (
    DEFAULT_PARAMS as DY_DEFAULT_PARAMS,
    _ua_client_params,
    cookie_from_state as dy_cookie_from_state,
)
from app.platforms.kuaishou.protocol import (
    extract_photo_id as ks_extract_photo_id,
    extract_profile_id as ks_extract_profile_id,
    find_short_link as ks_find_short_link,
    is_bare_ks_id,
    looks_like_photo as ks_looks_like_photo,
)
from app.platforms.facebook.protocol import classify_facebook_payload_error
from app.platforms.instagram.protocol import classify_ig_payload_error
from app.platforms.twitter.protocol import classify_twitter_payload_error
from app.platforms.channels.protocol import (
    ChannelsProtocolTransportError,
    choose_finder_target,
    is_finder_page_target,
    normalize_capabilities,
    sanitize_bridge_error,
    validate_loopback_url,
)
from app.platforms.xhs.protocol import (
    _CUSTOM_B64_DEC,
    _DEFAULT_CHROME_UA,
    _apply_set_cookie_to_map,
    _build_xs_common_with_b1,
    _coherent_direct_headers,
    _crc32_js_bytes,
    _crc32_js_int,
    _grease_brand_for_major,
    _parse_cookie_pairs,
    _x2_for_ua,
)
from app.platforms.rednote.protocol import _accept_language_for_locale
from app.platforms.tiktok.protocol import (
    _app_version as tk_app_version,
    _browser_platform as tk_browser_platform,
    _cookie_map as tk_cookie_map,
    _derive_tiktok_account_seed as tk_derive_seed,
    _device_id as tk_device_id,
    _is_tiktok_region_blocked_url as tk_region_blocked,
    _normalize_tiktok_geo as tk_normalize_geo,
    _os_name as tk_os_name,
    _page_from_referer as tk_page_from_referer,
    _sec_ch_platform as tk_sec_ch_platform,
    comment_pairs as tk_comment_pairs,
    comment_reply_pairs as tk_comment_reply_pairs,
    profile_works_pairs as tk_profile_works_pairs,
    search_pairs as tk_search_pairs,
)
from app.platforms.bilibili.protocol import (
    _bili_client_hints,
    _derive_bili_account_seed,
    _derive_bili_infoc_id,
    cookie_map_from_state as bili_cookie_map,
    cookie_str_from_state as bili_cookie_str,
    has_bili_login_cookies,
)
from app.platforms.youtube.protocol import (
    _is_forbidden_yt_cookie_name,
    _is_google_root_cookie_domain,
    _is_youtube_cookie_domain,
    build_innertube_headers,
    build_youtube_storage_state,
    classify_youtube_payload_error,
    compute_sapisidhash,
    cookie_map_from_state as yt_cookie_map,
    cookie_str_from_state as yt_cookie_str,
    has_youtube_login_cookies,
    normalize_yt_publish_options,
    parse_duration_seconds,
    parse_innertube_error,
    parse_youtube_count,
    parse_youtube_credential_input,
    validate_final_comment_text as yt_validate_comment,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1.2K", 1200),
        ("3M", 3_000_000),
        ("1.5B", 1_500_000_000),
        ("12万", 120_000),
        ("1.2亿", 120_000_000),
        ("1,234", 1234),
        ("12.345", 12345),
        (None, 0),
        (True, 0),
        (-5, 0),
        ("", 0),
    ],
)
def test_youtube_parse_count(text, expected):
    assert parse_youtube_count(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1:25", 85),
        ("01:02:03", 3723),
        ("125000", 125),
        ("125", 125),
        ("PT1M30S", 90),
        ("PT2H", 7200),
        ("bad", 0),
    ],
)
def test_youtube_parse_duration(text, expected):
    assert parse_duration_seconds(text) == expected


def test_youtube_comment_validation():
    assert yt_validate_comment("") == "评论文本不能为空"
    assert "未展开" in yt_validate_comment("{a|b}")
    assert "JSON 数组" in yt_validate_comment("[1,2]")
    assert yt_validate_comment("hello") == ""


def test_youtube_normalize_options():
    opts = normalize_yt_publish_options(
        json.dumps(
            {
                "post_kind": "shorts",
                "visibility": "unlisted",
                "tags": "a，b\nc",
                "playlists": ["p1"],
                "publish_as_private": True,
                "made_for_kids": True,
            }
        )
    )
    assert opts["post_kind"] == "shorts"
    assert opts["visibility"] == "private"
    assert opts["tags"] == ["a", "b", "c"]
    assert opts["playlists"] == ["p1"]
    assert opts["made_for_kids"] is True
    assert opts["allow_embedding"] is True

    defaults = normalize_yt_publish_options("not-json")
    assert defaults["post_kind"] == "video"
    assert defaults["visibility"] == "public"


def test_youtube_cookie_helpers():
    state = json.dumps(
        {
            "cookies": [
                {"name": "SID", "value": "1", "domain": ".youtube.com"},
                {"name": "SAPISID", "value": "2", "domain": ".youtube.com"},
            ]
        }
    )
    cmap = yt_cookie_map(state)
    assert cmap["SID"] == "1"
    assert "SID=1" in yt_cookie_str(state)
    assert has_youtube_login_cookies(state) is True
    assert has_youtube_login_cookies({}) is False

    assert _is_youtube_cookie_domain(".youtube.com") is True
    assert _is_youtube_cookie_domain(".google.com") is False
    assert _is_google_root_cookie_domain(".google.com") is True
    assert _is_google_root_cookie_domain(".www.google.com") is False
    assert _is_forbidden_yt_cookie_name("Path") is True
    assert _is_forbidden_yt_cookie_name("__Host-x") is True
    assert _is_forbidden_yt_cookie_name("SID") is False


def test_twitter_language_and_cookies():
    accept, client = twitter_language_headers("zh-CN")
    assert accept.startswith("zh-CN,zh;q=0.9")
    assert client == "zh-cn"
    assert twitter_language_headers("") == ("en-US,en;q=0.9", "en")

    assert has_twitter_login_cookies({"auth_token": "x"}) is True
    assert has_twitter_login_cookies({}) is False
    assert extract_twid_uid({"twid": "u=12345678"}) == "12345678"
    assert extract_twid_uid({"twid": "u%3D87654321"}) == "87654321"
    assert _is_twitter_cookie_domain(".x.com") is True
    assert _is_twitter_cookie_domain(".twitter.com") is True
    assert _is_twitter_cookie_domain(".example.com") is False


def test_twitter_syndication_and_retweet_roundtrip():
    token = syndication_token("1234567890")
    assert token and token != "0"
    assert syndication_token("abc") == "0"

    packed = format_retweet_result_str("1", "https://x.com/a/1", "alice", 3)
    parsed = parse_retweet_result_str(packed)
    assert parsed == {
        "tweet_id": "1",
        "tweet_url": "https://x.com/a/1",
        "target_account": "alice",
        "repin_count": 3,
    }
    partial = parse_retweet_result_str("1###url")
    assert partial["repin_count"] == 0


def test_instagram_device_identity():
    first = _seeded_uuid("seed", "purpose-a")
    second = _seeded_uuid("seed", "purpose-a")
    other = _seeded_uuid("seed", "purpose-b")
    assert first == second
    assert first != other
    UUID(first)

    device_id = derive_device_id(first)
    assert device_id.startswith("android-")
    assert len(device_id) == len("android-") + 16
    assert derive_device_id(first, "explicit") == "explicit"

    ua = pick_android_device_ua("seed", "en_US")
    assert ua.endswith("en_US")
    assert is_valid_android_device_ua(ua) is True
    assert is_valid_android_device_ua("bad") is False

    parsed = parse_android_device_ua(ua)
    assert parsed["manufacturer"]
    assert parsed["model"]
    assert parsed["android_version"]
    assert parsed["android_release"]
    assert full_mobile_user_agent(ua).startswith("Instagram ")


def test_instagram_time_and_encoding():
    assert timezone_offset_seconds("Asia/Shanghai") == 28800
    assert timezone_offset_seconds("Invalid/Zone") == 28800
    assert format_raw_client_time(1500) == "1.500"
    assert form_encode([("a", "b c"), ("x", None)]) == "a=b+c&x="

    assert form_value_to_string(True) == "True"
    assert form_value_to_string(False) == "False"
    assert form_value_to_string(None) == ""
    assert form_value_to_string(12) == "12"


def test_instagram_media_math():
    assert ig_video_duration_values(12.5) == {
        "rupload_upload_media_duration_ms": 12500,
        "metadata_DurationInMS": 12500,
    }
    with pytest.raises(ValueError):
        ig_video_duration_values(-1)

    assert ig_legacy_stream_buffer(10) == 3
    with pytest.raises(ValueError):
        ig_legacy_stream_buffer(True)

    assert ig_legacy_session_id("up").startswith("up-")
    assert ig_thumbnail_wait_ms(0) == 7000
    assert ig_thumbnail_wait_ms(10 * 1024 * 1024) == 20480

    assert unique_time_id(1000, 0) == 1000 << 22
    assert generate_upload_id(time_ms=123) == "123"
    assert generate_upload_id(use_new=True, time_ms=123)
    assert get_priority("https://x/feed/reels_tray/") == "0"
    assert get_priority("https://x/api/v1/") == "3"
    assert get_priority("https://x/other") == "6, i"


def test_instagram_breadcrumbs_and_totp():
    breadcrumb = ig_comment_breadcrumb("hi", 1, 900, 1, 0)
    assert breadcrumb.count("\n") == 2
    with pytest.raises(ValueError):
        ig_comment_breadcrumb("hi", 1, 100, 1, 0)

    token = totp_token_at("JBSWY3DPEHPK3PXP", 0)
    assert len(token) == 6
    assert token.isdigit()


def test_facebook_counts_and_cookies():
    assert parse_members_count("1.2K members") == 1200
    assert parse_members_count("3万") == 30000
    assert parse_members_count("") == 0
    assert "未展开" in fb_validate_comment("{a|b}")

    assert extract_c_user_uid({"c_user": "123"}) == "123"
    assert extract_c_user_uid({"c_user": "abc"}) == ""
    assert extract_i_user_page_id({"i_user": "456"}) == "456"

    assert has_facebook_login_cookies({"c_user": "123", "xs": "x"}) is True
    assert has_facebook_login_cookies({"c_user": "123"}) is False
    assert _is_facebook_cookie_domain(".facebook.com") is True

    state = json.dumps(
        {"cookies": [{"name": "c_user", "value": "42", "domain": ".facebook.com"}]}
    )
    assert fb_cookie_map(state)["c_user"] == "42"


def test_tiktok_protocol_evidence():
    assert classify_tiktok_api("https://www.tiktok.com/api/comment/list/?x=1") == (
        "comment_list"
    )
    assert classify_tiktok_api("https://www.tiktok.com/unknown") == ""

    evidence = signed_request_evidence(
        "https://www.tiktok.com/api/post/item_list/?msToken=abc&X-Bogus=123"
    )
    assert evidence["endpoint"] == "profile_works"
    assert evidence["fields"]["msToken"]["present"] is True
    assert evidence["fields"]["X-Bogus"]["length"] == 3
    assert evidence["signed"] is True

    summary = protocol_summary()
    assert summary["mode"] == "auto"
    assert "msToken" in summary["signature_fields"]


def test_bilibili_cookie_helpers():
    assert bili_cookie_map(None) == {}
    assert bili_cookie_map("") == {}
    assert bili_cookie_map("SESSDATA=abc; bili_jct=def; empty=") == {
        "SESSDATA": "abc",
        "bili_jct": "def",
        "empty": "",
    }
    assert bili_cookie_map("{not-json") == {}
    assert bili_cookie_map(123) == {}

    state = json.dumps(
        {
            "cookies": [
                {"name": "SESSDATA", "value": "1", "domain": ".bilibili.com"},
                {"name": "bili_jct", "value": "2", "domain": "bilibili.com"},
                {"name": "expired", "value": "x", "domain": ".bilibili.com", "expires": 1},
                {"name": "flagged", "value": "y", "domain": ".bilibili.com", "expires": True},
                {"name": "", "value": "z", "domain": ".bilibili.com"},
                {"name": "foreign", "value": "f", "domain": ".example.com"},
                "not-a-cookie",
            ]
        }
    )
    cmap = bili_cookie_map(state)
    assert cmap == {"SESSDATA": "1", "bili_jct": "2", "flagged": "y"}

    flat = bili_cookie_map({"SESSDATA": "3", "skip": None})
    assert flat == {"SESSDATA": "3"}

    assert bili_cookie_str({"SESSDATA": "a", "bili_jct": "b"}) == "SESSDATA=a; bili_jct=b"
    assert has_bili_login_cookies({"SESSDATA": "a", "bili_jct": "b"}) is True
    assert has_bili_login_cookies({"SESSDATA": "a"}) is False


def test_bilibili_identity_seed_and_hints():
    assert _derive_bili_account_seed("explicit", {}, "ua", None) == "explicit"

    seed_a = _derive_bili_account_seed("", {"DedeUserID": "42", "SESSDATA": "s1"}, "ua", None)
    seed_b = _derive_bili_account_seed("", {"DedeUserID": "42", "SESSDATA": "s2"}, "ua", None)
    assert seed_a == seed_b
    assert len(seed_a) == 32

    seed_ua = _derive_bili_account_seed("", {}, "ua-1", None)
    seed_proxy = _derive_bili_account_seed("", {}, "ua-1", "http://p:1")
    assert seed_ua != seed_proxy
    assert seed_ua == _derive_bili_account_seed("", {}, "ua-1", "")

    infoc = _derive_bili_infoc_id(seed_a, "buvid3")
    assert infoc == _derive_bili_infoc_id(seed_a, "buvid3")
    assert infoc != _derive_bili_infoc_id(seed_a, "_uuid")
    assert re.fullmatch(
        r"[0-9A-F]{8}-[0-9A-F]{4}-4[0-9A-F]{3}-[89AB][0-9A-F]{3}-[0-9A-F]{12}\d{5}infoc",
        infoc,
    )

    default_hints = _bili_client_hints("")
    assert 'Chrome";v="131"' in default_hints["sec-ch-ua"]
    assert default_hints["sec-ch-ua-platform"] == '"Windows"'

    edge = _bili_client_hints("Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/140.0 Edg/140.0")
    assert "Microsoft Edge" in edge["sec-ch-ua"]
    assert edge["sec-ch-ua-platform"] == '"macOS"'

    linux = _bili_client_hints("Mozilla/5.0 (X11; Linux x86_64) Chrome/133.0")
    assert linux["sec-ch-ua-platform"] == '"Linux"'

    android = _bili_client_hints("Mozilla/5.0 (Linux; Android 14) Chrome/133.0")
    assert android["sec-ch-ua-platform"] == '"Windows"'


@pytest.mark.parametrize(
    "status_code, final_url, body, expected",
    [
        (403, "https://www.youtube.com/oops?x=1", "", "verification_required:"),
        (403, "https://www.youtube.com/disabled/", "", "verification_required:"),
        (302, "https://accounts.google.com/signin/challenge/pwd", "", "verification_required:"),
        (302, "https://accounts.google.com/v3/signin/challenge/pwd", "", "verification_required:"),
        (302, "https://accounts.google.com/CookieMismatch", "", "logged_out:"),
        (302, "https://accounts.google.com/ServiceLogin?x=1", "", "logged_out:"),
        (302, "https://accounts.google.com/signin/v2", "", "logged_out:"),
        (200, "https://consent.youtube.com/m?x=1", "", "verification_required:"),
        (401, "", "", "logged_out:"),
        (429, "", "", "rate_limit:"),
        (200, "", "Too Many Requests", "rate_limit:"),
        (200, "", "unusual traffic from your computer network", "rate_limit:"),
        (404, "", "", "not_found:"),
        (500, "", "", "http_500"),
        (200, "", "", ""),
    ],
)
def test_youtube_payload_error_classification(status_code, final_url, body, expected):
    result = classify_youtube_payload_error(status_code, final_url, body)
    if expected:
        assert result.startswith(expected)
    else:
        assert result == ""


def test_youtube_innertube_headers_and_error():
    headers = build_innertube_headers()
    assert headers["X-YouTube-Client-Name"] == "1"
    assert headers["Content-Type"] == "application/json"
    assert headers["Origin"] == "https://www.youtube.com"
    assert "X-Goog-Visitor-Id" not in headers
    assert "Authorization" not in headers

    authed = build_innertube_headers(
        user_agent="UA",
        accept_language="zh-CN,zh;q=0.9",
        referer="https://www.youtube.com/feed/channels",
        client_version="2.20250115.01.00",
        visitor_data="visitor-1",
        auth="SAPISIDHASH 1_abc",
        origin="https://m.youtube.com",
    )
    assert authed["User-Agent"] == "UA"
    assert authed["Accept-Language"] == "zh-CN,zh;q=0.9"
    assert authed["Referer"] == "https://www.youtube.com/feed/channels"
    assert authed["X-Goog-Visitor-Id"] == "visitor-1"
    assert authed["Authorization"] == "SAPISIDHASH 1_abc"
    assert authed["X-Goog-AuthUser"] == "0"
    assert authed["X-Origin"] == "https://m.youtube.com"

    assert parse_innertube_error({}) == ""
    assert parse_innertube_error({"error": "plain"}) == ""
    assert parse_innertube_error({"error": {"code": 401}}) == "logged_out:innertube_error"
    assert parse_innertube_error({"error": {"code": 429, "message": "slow down"}}) == "rate_limit:slow down"
    assert parse_innertube_error({"error": {"code": 500, "status": "INTERNAL"}}) == "api_error:INTERNAL"
    assert parse_innertube_error({"error": {"code": "bad", "message": "m"}}) == "api_error:m"


def test_youtube_credential_parsing():
    cookies, hint = parse_youtube_credential_input("SID=1; SAPISID=2; Path=/; secure")
    assert cookies == {"SID": "1", "SAPISID": "2"}
    assert hint == ""

    array = json.dumps(
        [
            {"name": "SID", "value": "1", "domain": ".youtube.com"},
            {"name": "Path", "value": "/", "domain": ".youtube.com"},
            {"name": "SAPISID", "value": "2", "domain": ".google.com"},
            {"name": "OTHER", "value": "3", "domain": ".example.com"},
        ]
    )
    assert parse_youtube_credential_input(array)[0] == {"SID": "1", "SAPISID": "2"}

    state = json.dumps(
        {"cookies": [{"name": "SID", "value": "1", "domain": ".youtube.com"}]}
    )
    assert parse_youtube_credential_input(state)[0] == {"SID": "1"}

    flat = json.dumps({"SAPISID": "x", "empty": ""})
    assert parse_youtube_credential_input(flat)[0] == {"SAPISID": "x"}

    multi, label = parse_youtube_credential_input("alice----pass----SID=1; SAPISID=2")
    assert label == "alice"
    assert multi == {"SID": "1", "SAPISID": "2"}

    assert parse_youtube_credential_input("") == ({}, "")


def test_youtube_storage_state_and_sapisidhash():
    raw = build_youtube_storage_state({"SID": "1", "LOGIN_INFO": "x", "Path": "/"})
    items = json.loads(raw)["cookies"]
    domains = {(i["name"], i["domain"]) for i in items}
    assert ("SID", ".youtube.com") in domains
    assert ("SID", ".google.com") in domains
    assert ("LOGIN_INFO", ".youtube.com") in domains
    assert not any(i["name"] == "Path" for i in items)
    assert all(i["secure"] is True for i in items)

    assert compute_sapisidhash({}) == ""
    digest = compute_sapisidhash({"SAPISID": "s"}, origin="https://www.youtube.com", timestamp=0)
    assert digest.startswith("SAPISIDHASH 0_")
    full = compute_sapisidhash(
        {"SAPISID": "s", "__Secure-1PAPISID": "a", "__Secure-3PAPISID": "b"},
        origin="https://www.youtube.com",
        timestamp=0,
    )
    assert "SAPISID1PHASH 0_" in full
    assert "SAPISID3PHASH 0_" in full


def test_douyin_cookie_and_ua_params():
    state = json.dumps(
        {
            "cookies": [
                {"name": "sessionid", "value": "1", "domain": ".douyin.com"},
                {"name": "ttwid", "value": "2", "domain": ".bytedance.com"},
                {"name": "odin", "value": "3", "domain": ".amemv.com"},
                {"name": "local", "value": "4", "domain": ""},
                {"name": "skip-empty", "value": None, "domain": ".douyin.com"},
                {"name": "other", "value": "5", "domain": ".example.com"},
            ]
        }
    )
    assert dy_cookie_from_state(state) == "sessionid=1; ttwid=2; odin=3; local=4"
    assert dy_cookie_from_state("not-json") == ""
    assert dy_cookie_from_state("{}") == ""
    assert DY_DEFAULT_PARAMS["aid"] == "6383"

    win = _ua_client_params("Mozilla/5.0 (Windows NT 10.0; Win64) Chrome/131.0")
    assert win["os_name"] == "Windows"
    assert win["browser_platform"] == "Win32"
    assert win["browser_name"] == "Chrome"
    assert win["browser_version"] == "131.0.0.0"
    assert win["sec-ch-ua-platform"] == '"Windows"'

    edge = _ua_client_params("Mozilla/5.0 (Windows NT 10.0) Chrome/140.0 Edg/140.0")
    assert edge["browser_name"] == "Edge"
    assert edge["browser_version"] == "140.0.0.0"
    assert "Microsoft Edge" in edge["sec-ch-ua"]
    assert edge["engine_version"] == "140.0.0.0"

    mac = _ua_client_params("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0")
    assert mac["browser_platform"] == "MacIntel"
    assert mac["os_name"] == "Mac OS"
    assert mac["os_version"] == "10_15_7"
    assert mac["pc_libra_divert"] == "Mac"
    assert mac["sec-ch-ua-platform"] == '"macOS"'

    linux = _ua_client_params("Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0")
    assert linux["browser_platform"] == "Linux x86_64"
    assert linux["os_version"] == ""
    assert linux["pc_libra_divert"] == "Windows"

    android = _ua_client_params("Mozilla/5.0 (Linux; Android 14) Chrome/131.0")
    assert android["browser_platform"] == "Win32"

    unknown = _ua_client_params("")
    assert unknown["browser_version"] == "130.0.0.0"
    assert unknown["engine_version"] == "130.0.0.0"


def test_kuaishou_link_parsing():
    assert ks_extract_profile_id("https://www.kuaishou.com/profile/3xabcDEF123") == "3xabcDEF123"
    assert ks_extract_profile_id("https://www.kuaishou.com/short-video/3x1") is None
    assert ks_extract_photo_id("https://www.kuaishou.com/short-video/3x1") == "3x1"
    assert ks_extract_photo_id("https://www.kuaishou.com/photo/3x2") == "3x2"
    assert ks_extract_photo_id("https://www.kuaishou.com/video/3x3") == "3x3"
    assert ks_extract_photo_id("https://www.kuaishou.com/profile/3x1") is None

    assert ks_find_short_link("分享 https://v.kuaishou.com/abcDEF 看看") == (
        "https://v.kuaishou.com/abcDEF"
    )
    assert ks_find_short_link("none") == ""

    assert is_bare_ks_id("3xabcdefgh") is True
    assert is_bare_ks_id("3xabc") is False
    assert is_bare_ks_id("3xabcdefgh/extra") is False
    assert is_bare_ks_id("") is False

    assert ks_looks_like_photo("https://www.kuaishou.com/short-video/3x1") is True
    assert ks_looks_like_photo("https://www.kuaishou.com/profile/3x1") is False
    assert ks_looks_like_photo(
        "https://www.kuaishou.com/profile/3x1 https://www.kuaishou.com/short-video/3x2"
    ) is False


@pytest.mark.asyncio
async def test_kuaishou_resolve_without_network():
    from app.platforms.kuaishou.resolve import resolve_ks_photo_id, resolve_ks_user_id

    assert await resolve_ks_photo_id("https://www.kuaishou.com/short-video/3x1", "") == "3x1"
    assert await resolve_ks_user_id("https://www.kuaishou.com/profile/3x2", "") == "3x2"
    assert await resolve_ks_photo_id("3xabcdefgh", "") == "3xabcdefgh"
    assert await resolve_ks_user_id(
        "https://www.kuaishou.com/profile/3x2 https://www.kuaishou.com/short-video/3x1", ""
    ) == "3x2"
    assert await resolve_ks_photo_id("not a link", "") is None


def test_twitter_payload_error_classification():
    assert classify_twitter_payload_error(401, {}).startswith("logged_out:")
    assert classify_twitter_payload_error(400, {"errors": [{"code": 89}]}).startswith("logged_out:")
    assert classify_twitter_payload_error(200, {"errors": [{"code": 99, "message": "x"}]}).startswith(
        "logged_out:"
    )
    assert classify_twitter_payload_error(403, {"errors": [{"code": 226}]}).startswith(
        "verification_required:"
    )
    assert classify_twitter_payload_error(403, {"errors": [{"code": 326}]}).startswith(
        "verification_required:"
    )
    assert classify_twitter_payload_error(403, {"errors": [{"code": 64}]}).startswith(
        "verification_required:"
    )
    assert classify_twitter_payload_error(429, {}).startswith("rate_limit:")
    assert classify_twitter_payload_error(400, {"errors": [{"code": 88}]}).startswith("rate_limit:")
    assert classify_twitter_payload_error(403, {"errors": [{"code": 187}]}).startswith(
        "X 拒绝重复推文内容"
    )
    assert classify_twitter_payload_error(404, {}).startswith("not_found:")
    assert classify_twitter_payload_error(403, {}).startswith("api_forbidden:")
    assert classify_twitter_payload_error(200, {}) == "http_200"
    assert classify_twitter_payload_error(500, {"error": "boom"}) == "boom"


def test_instagram_payload_error_classification():
    assert classify_ig_payload_error(200, {"age_gated_info": {}}).startswith("age_gated:")
    assert classify_ig_payload_error(401, {}).startswith("logged_out:")
    assert classify_ig_payload_error(400, {"message": "checkpoint_required"}).startswith(
        "verification_required:"
    )
    assert classify_ig_payload_error(200, {"checkpoint_url": "https://x"}).startswith(
        "verification_required:"
    )
    assert classify_ig_payload_error(429, {}).startswith("rate_limit:")
    assert classify_ig_payload_error(200, {"spam": True}).startswith("rate_limit:")
    assert classify_ig_payload_error(404, {}).startswith("not_found:")
    assert classify_ig_payload_error(400, {"message": "transcode not finished"}).startswith(
        "transcode_pending:"
    )
    assert classify_ig_payload_error(500, {"message": "oops"}) == "oops"
    assert classify_ig_payload_error(500, {}) == "http_500"


def test_facebook_payload_error_classification():
    assert classify_facebook_payload_error(
        403, "https://www.facebook.com/checkpoint/"
    ).startswith("verification_required:")
    assert classify_facebook_payload_error(
        403, "https://www.facebook.com/disabled"
    ).startswith("verification_required:")
    assert classify_facebook_payload_error(
        302, "https://www.facebook.com/login/"
    ).startswith("logged_out:")
    assert classify_facebook_payload_error(
        200, "", '<input name="login"><input type="password">'
    ).startswith("logged_out:")
    assert classify_facebook_payload_error(401, "").startswith("logged_out:")
    assert classify_facebook_payload_error(429, "").startswith("rate_limit:")
    assert classify_facebook_payload_error(
        200, "", "You’re temporarily blocked"
    ).startswith("rate_limit:")
    assert classify_facebook_payload_error(404, "").startswith("not_found:")
    assert classify_facebook_payload_error(500, "") == "http_500"
    assert classify_facebook_payload_error(200, "") == ""


def test_tiktok_cookie_and_ua_helpers():
    state = json.dumps(
        {
            "cookies": [
                {"name": "sessionid", "value": "1", "domain": ".tiktok.com"},
                {"name": "ttwid", "value": "2", "domain": "www.tiktok.com"},
                {"name": "msToken", "value": "wild", "domain": ".tiktok.com"},
                {"name": "msToken", "value": "host", "domain": "www.tiktok.com"},
                {"name": "old", "value": "3", "domain": ".tiktok.com", "expires": 1},
                {"name": "foreign", "value": "4", "domain": ".example.com"},
                {"name": "", "value": "5", "domain": ".tiktok.com"},
            ]
        }
    )
    cmap = tk_cookie_map(state)
    assert cmap == {"sessionid": "1", "ttwid": "2", "msToken": "host"}
    assert tk_cookie_map(None) == {}
    assert tk_cookie_map("not-json") == {}

    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"
    assert tk_app_version(ua) == "5.0 (Windows)"
    assert tk_app_version("") == "5.0 (Windows)"
    assert tk_os_name("Mozilla/5.0 (Macintosh)") == "mac"
    assert tk_os_name("Mozilla/5.0 (X11; Linux x86_64)") == "linux"
    assert tk_os_name("Mozilla/5.0 (Linux; Android 14)") == "windows"
    assert tk_browser_platform("mac") == "MacIntel"
    assert tk_browser_platform("linux") == "Linux x86_64"
    assert tk_browser_platform("windows") == "Win32"
    assert tk_sec_ch_platform("mac") == '"macOS"'
    assert tk_sec_ch_platform("linux") == '"Linux"'
    assert tk_page_from_referer("") == "www.tiktok.com/"
    assert tk_page_from_referer("https://www.tiktok.com/@x/video/1?a=1") == (
        "www.tiktok.com/@x/video/1"
    )

    first = tk_device_id("seed")
    assert first == tk_device_id("seed")
    assert len(first) == 19 and first.isdigit() and first[0] != "0"

    assert tk_derive_seed("explicit", "dev", {}, "ua", None) == "explicit"
    assert tk_derive_seed("", "dev-1", {}, "ua", None) == "dev-1"
    derived = tk_derive_seed("", "creatorhub", {"sessionid": "s"}, "ua", None)
    assert derived == tk_derive_seed("", "", {"sessionid": "s"}, "ua", None)
    assert len(derived) == 32

    assert tk_region_blocked("https://www.tiktok.com/about?lang=en") is True
    assert tk_region_blocked("https://www.tiktok.com/@x/video/1") is False
    assert tk_region_blocked("https://example.com/about") is False
    assert tk_region_blocked("") is False


def test_tiktok_geo_and_query_pairs():
    assert tk_normalize_geo("en-US", "America/New_York", "US") == (
        "en-US",
        "America/New_York",
        "US",
        "en",
    )
    assert tk_normalize_geo("zh-CN", "Asia/Shanghai", "") == (
        "en-US",
        "America/New_York",
        "US",
        "en",
    )
    assert tk_normalize_geo("ja-JP", "Asia/Tokyo", "JP") == ("ja-JP", "Asia/Tokyo", "JP", "ja")
    assert tk_normalize_geo("zh-TW", "Asia/Taipei", "TW") == (
        "zh-TW",
        "Asia/Taipei",
        "TW",
        "zh-Hant",
    )

    pairs = dict(tk_search_pairs("cat", count=99, user_agent="UA"))
    assert pairs["keyword"] == "cat"
    assert pairs["count"] == "30"
    assert pairs["region"] == "US"
    assert pairs["device_id"] == tk_device_id("creatorhub")
    with pytest.raises(ValueError):
        tk_search_pairs("  ", count=1, user_agent="UA")

    comments = dict(tk_comment_pairs("123", count=99, user_agent="UA"))
    assert comments["aweme_id"] == "123"
    assert comments["count"] == "50"
    assert comments["from_page"] == "video"
    assert comments["current_region"] == "US"

    works = dict(tk_profile_works_pairs("sec-1", count=99, user_agent="UA"))
    assert works["secUid"] == "sec-1"
    assert works["count"] == "35"
    assert works["from_page"] == "user"


def test_tiktok_protocol_edge_branches():
    # 时区映射命中
    assert tk_normalize_geo("en-US", "Asia/Singapore", "") == (
        "en-US",
        "Asia/Singapore",
        "SG",
        "en",
    )
    # 未映射时区：由 locale 后缀推导地区
    assert tk_normalize_geo("de-DE", "Antarctica/Troll", "") == (
        "de-DE",
        "Antarctica/Troll",
        "DE",
        "de",
    )
    # locale 无两字母后缀、后缀为 CN 时均回落 US
    assert tk_normalize_geo("fr", "Antarctica/Troll", "") == (
        "fr",
        "Antarctica/Troll",
        "US",
        "fr",
    )
    assert tk_normalize_geo("xx-CN", "Antarctica/Troll", "") == (
        "xx-CN",
        "Antarctica/Troll",
        "US",
        "xx",
    )
    # 中文但非 CN/TW：应用语言走 zh-Hans
    assert tk_normalize_geo("zh-SG", "Asia/Singapore", "SG") == (
        "zh-SG",
        "Asia/Singapore",
        "SG",
        "zh-Hans",
    )

    # Cookie 排序：非法条目、无过期、过期字段异常、同优先级取后者
    state = json.dumps(
        {
            "cookies": [
                "bad",
                {"name": "zero", "value": "0", "domain": ".tiktok.com", "expires": 0},
                {"name": "broken", "value": "b", "domain": ".tiktok.com", "expires": "bad"},
                {"name": "future", "value": "f", "domain": ".tiktok.com", "expires": 4102444800},
                {"name": "dup", "value": "host", "domain": "www.tiktok.com", "expires": 4102444800},
                {"name": "dup", "value": "wild", "domain": ".tiktok.com", "expires": 4102444800},
            ]
        }
    )
    assert tk_cookie_map(state) == {
        "zero": "0",
        "broken": "b",
        "future": "f",
        "dup": "host",
    }

    assert tk_sec_ch_platform("windows") == '"Windows"'
    assert tk_page_from_referer("http://[::1") == "www.tiktok.com/"
    assert tk_region_blocked("http://[::1") is False

    replies = dict(tk_comment_reply_pairs("123", "c-9", count=5, user_agent="UA"))
    assert replies["item_id"] == "123"
    assert replies["comment_id"] == "c-9"
    assert replies["cursor"] == "0"
    assert replies["count"] == "5"
    assert replies["current_region"] == "US"
    assert "aweme_id" not in replies


def test_channels_bridge_protocol():
    err = ChannelsProtocolTransportError("boom https://x.y/z?sig=1 pass_ticket=abc")
    text = sanitize_bridge_error(err)
    assert "https://" not in text
    assert "abc" not in text
    assert sanitize_bridge_error(ValueError("plain")) == "plain"

    assert normalize_capabilities({"a": 1, " ": 2}) == {"a": True}
    assert normalize_capabilities(["x", " y ", ""]) == {"x": True, "y": True}
    assert normalize_capabilities(None) == {}

    assert (
        validate_loopback_url("http://127.0.0.1:9222", schemes=("http",))
        == "http://127.0.0.1:9222"
    )
    with pytest.raises(ChannelsProtocolTransportError):
        validate_loopback_url("", schemes=("http",))
    with pytest.raises(ChannelsProtocolTransportError):
        validate_loopback_url("http://10.0.0.1:1", schemes=("http",))
    with pytest.raises(ChannelsProtocolTransportError):
        validate_loopback_url("ftp://127.0.0.1:1", schemes=("http",))
    with pytest.raises(ChannelsProtocolTransportError):
        validate_loopback_url("http://u:p@127.0.0.1:1", schemes=("http",))

    page = {
        "type": "page",
        "url": "https://channels.weixin.qq.com/web/pages/feed?x=1",
        "id": "t1",
    }
    assert is_finder_page_target(page) is True
    assert is_finder_page_target(
        {"type": "page", "url": "https://channels.weixin.qq.com/platform/bridge"}
    ) is True
    assert is_finder_page_target(
        {"type": "other", "url": "https://channels.weixin.qq.com/web/pages/feed"}
    ) is False
    assert is_finder_page_target(
        {"type": "page", "url": "https://example.com/web/pages/feed"}
    ) is False
    assert is_finder_page_target({"type": "page", "url": "http://[::1"}) is False

    assert choose_finder_target([page])["id"] == "t1"
    home = {"type": "page", "url": "https://channels.weixin.qq.com/web/pages/home", "id": "h"}
    feed = {"type": "page", "url": "https://channels.weixin.qq.com/web/pages/feed", "id": "f"}
    assert choose_finder_target([home, feed])["id"] == "f"
    assert choose_finder_target([home, feed], target_id="h")["id"] == "h"
    with pytest.raises(ChannelsProtocolTransportError):
        choose_finder_target([])
    with pytest.raises(ChannelsProtocolTransportError):
        choose_finder_target("bad")


def _decode_xhs_common(value: str) -> dict:
    std = value.translate(_CUSTOM_B64_DEC)
    std += "=" * ((4 - len(std) % 4) % 4)
    return json.loads(base64.b64decode(std).decode("utf-8"))


def test_xhs_cookie_and_crc_helpers():
    assert _parse_cookie_pairs("a1=abc; web_session=xyz; broken; =empty") == {
        "a1": "abc",
        "web_session": "xyz",
    }
    assert _parse_cookie_pairs("") == {}

    jar: dict[str, str] = {}
    assert _apply_set_cookie_to_map(jar, "a1=abc; Path=/; HttpOnly") is True
    assert jar == {"a1": "abc"}
    assert _apply_set_cookie_to_map(jar, "a1=abc; Path=/") is False
    assert _apply_set_cookie_to_map(jar, "a1=; Max-Age=0") is True
    assert jar == {}
    assert _apply_set_cookie_to_map(jar, "broken") is False
    assert _apply_set_cookie_to_map(jar, "=v") is False

    assert _crc32_js_int("") == _crc32_js_bytes(b"") == -306674912
    assert _crc32_js_int("abc") == _crc32_js_bytes(b"abc")

    assert _x2_for_ua("Mozilla/5.0 (Macintosh)") == "Mac OS"
    assert _x2_for_ua("Mozilla/5.0 (X11; Linux x86_64)") == "Linux"
    assert _x2_for_ua("Mozilla/5.0 (Windows NT 10.0)") == "Windows"
    assert _x2_for_ua("Mozilla/5.0 (Linux; Android 14)") == "Windows"

    assert _grease_brand_for_major(99) == '"Not(A:Brand";v="99"'
    assert _grease_brand_for_major(146) == '"Not:A-Brand";v="24"'


def test_xhs_xs_common_and_headers():
    common = _build_xs_common_with_b1("a1=AAA; web_session=x", "B1", x2="Mac OS", sign_count=3)
    obj = _decode_xhs_common(common)
    assert obj["x2"] == "Mac OS"
    assert obj["x5"] == "AAA"
    assert obj["x8"] == "B1"
    assert obj["x9"] == _crc32_js_int("B1")
    assert obj["x10"] == 3

    base = _decode_xhs_common(common)
    base.update({"x6": 10, "x7": "old"})
    raw = json.dumps(base, separators=(",", ":"))
    b64 = base64.b64encode(raw.encode()).decode().translate(
        str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
                      "ZmserbBoHQtNP+wOcza/LpngG8yJq42KWYj0DSfdikx3VT16IlUAFM97hECvuRX5")
    )
    merged = _decode_xhs_common(
        _build_xs_common_with_b1("a1=AAA", "B1", base_xs_common=b64, xs="newSig", xt="10")
    )
    assert merged["x7"] == "newSig"
    expect = _crc32_js_bytes(bytes.fromhex(hashlib.md5(b"10newSigB1").hexdigest()))
    assert merged["x9"] == expect

    headers = _coherent_direct_headers("UA Chrome/120.0.0.0", "chrome131")
    assert "Chrome/131.0.0.0" in headers["user-agent"]
    assert 'v="131"' in headers["sec-ch-ua"]
    assert headers["sec-ch-ua-platform"] == '"Windows"'

    edge = _coherent_direct_headers(
        "Mozilla/5.0 (Macintosh) Chrome/120.0.0.0 Edg/120.0.0.0", "chrome140"
    )
    assert "Edg/140.0.0.0" in edge["user-agent"]
    assert "Microsoft Edge" in edge["sec-ch-ua"]
    assert edge["sec-ch-ua-platform"] == '"macOS"'

    fallback = _coherent_direct_headers("", "")
    assert fallback["user-agent"] == _DEFAULT_CHROME_UA


def test_rednote_accept_language():
    assert _accept_language_for_locale("") == "en-US,en;q=0.9,zh-CN;q=0.8"
    assert _accept_language_for_locale("zh-CN") == "en-US,en;q=0.9,zh-CN;q=0.8"
    assert _accept_language_for_locale("en-US") == "en-US,en;q=0.9,en;q=0.8"
    assert _accept_language_for_locale("ja-JP") == "ja-JP,ja;q=0.9,en;q=0.8"
    assert _accept_language_for_locale("fr") == "fr,en;q=0.9"
