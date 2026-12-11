"""Instagram 协议纯逻辑补充单元测试：会话状态、请求头、编码与错误分类。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid

import pytest

from app.platforms.instagram import protocol as ig
from app.platforms.instagram.protocol import (
    ANDROID_DEVICE_UAS,
    BLOKS_VERSION_ID,
    IOS_LEGACY_KEY_TEXT,
    MOBILE_APP_ID,
    WEB_APP_ID,
    WEB_AJAX_ID,
    WEB_ASBD_ID,
    WWW_BASE,
    HashtagRankTokenCache,
    InstagramSessionState,
    RankTokenCache,
    SuspendedOp,
    build_mobile_headers,
    build_web_headers,
    classify_ig_payload_error,
    content_from_serialized_json,
    _align_android_ua_locale,
    _derive_ig_account_seed,
    form_encode,
    form_value_to_string,
    format_raw_client_time,
    full_mobile_user_agent,
    generate_comment_breadcrumb,
    generate_upload_id,
    get_priority,
    ig_comment_breadcrumb,
    ig_configure_content,
    ig_legacy_session_id,
    ig_legacy_stream_buffer,
    ig_thumbnail_wait_ms,
    ig_video_duration_values,
    ios_signature,
    is_valid_android_device_ua,
    large_signed_content,
    parse_android_device_ua,
    password_service_envelope,
    pick_android_device_ua,
    resolve_ig_timezone_geo,
    signed_dict_content,
    timezone_offset_seconds,
    totp_base32_decode_strict,
    totp_token_at,
    unique_time_id,
    unsigned_content,
)

pytestmark = pytest.mark.unit


def test_android_ua_validation_and_picking():
    assert is_valid_android_device_ua("") is False
    assert is_valid_android_device_ua(None) is False
    assert is_valid_android_device_ua("a; b; c") is False
    assert is_valid_android_device_ua(ANDROID_DEVICE_UAS[0]) is True

    assert pick_android_device_ua() == ANDROID_DEVICE_UAS[0]
    # 空 locale 时原样返回
    assert pick_android_device_ua("seed") == ANDROID_DEVICE_UAS[
        int.from_bytes(hashlib.sha256(b"seed").digest()[:4], "big") % len(ANDROID_DEVICE_UAS)
    ]
    aligned = pick_android_device_ua("seed", "zh-CN")
    assert aligned.endswith("; zh_CN")
    assert is_valid_android_device_ua(aligned) is True

    assert _align_android_ua_locale(ANDROID_DEVICE_UAS[0], "") == ANDROID_DEVICE_UAS[0]
    assert _align_android_ua_locale("bad", "en_US") == "bad"


@pytest.mark.parametrize(
    "kwargs, expected_country, expected_locale, expected_offset",
    [
        ({"timezone_id": "Asia/Tokyo"}, "JP", "ja_JP", 32400),
        ({"timezone_id": "Europe/London"}, "GB", "en_GB", None),
        ({"timezone_id": "US/Eastern"}, "US", "en_US", None),
        ({"timezone_id": "Pacific/Honolulu"}, "US", "en_US", -36000),
        ({"timezone_offset": -18000}, "US", "en_US", -18000),
        ({"timezone_offset": 28800}, "SG", "en_SG", 28800),
        ({"timezone_offset": 32400}, "JP", "ja_JP", 32400),
        ({"timezone_offset": 25200}, "TH", "th_TH", 25200),
        ({"timezone_offset": 0}, "GB", "en_GB", 0),
        ({"timezone_offset": 3600}, "GB", "en_GB", 3600),
        ({"timezone_offset": 7200}, "GB", "en_GB", 7200),
        ({}, "SG", "en_SG", 28800),
        ({"timezone_id": "Asia/Tokyo", "country_iso_code": "US"}, "JP", "ja_JP", 32400),
        ({"timezone_id": "Asia/Tokyo", "country_iso_code": "DE"}, "DE", "de_DE", 32400),
        ({"timezone_id": "Asia/Tokyo", "country_iso_code": "CN"}, "JP", "ja_JP", 32400),
        ({"timezone_id": "Asia/Tokyo", "locale": "en_US"}, "JP", "ja_JP", 32400),
        ({"timezone_id": "Asia/Tokyo", "locale": "fr-FR"}, "JP", "fr_FR", 32400),
        ({"timezone_id": "Asia/Tokyo", "locale": "zh-CN"}, "JP", "ja_JP", 32400),
    ],
)
def test_resolve_ig_timezone_geo(kwargs, expected_country, expected_locale, expected_offset):
    country, locale, offset = resolve_ig_timezone_geo(**kwargs)
    assert country == expected_country
    assert locale == expected_locale
    if expected_offset is not None:
        assert offset == expected_offset


def test_timezone_offset_none_branch(monkeypatch):
    class FakeDatetime:
        @classmethod
        def now(cls, tz=None):
            return cls()

        def utcoffset(self):
            return None

    monkeypatch.setattr(ig, "datetime", FakeDatetime)
    assert timezone_offset_seconds("UTC") == 28800


def test_derive_ig_account_seed_branches():
    assert _derive_ig_account_seed("explicit", {}) == "explicit"
    assert _derive_ig_account_seed("  spaced  ") == "spaced"

    from_uid = _derive_ig_account_seed("", {"ds_user_id": "42"})
    assert len(from_uid) == 32
    assert from_uid == _derive_ig_account_seed("", {"ds_user_id": "42"})

    # sessionid 非 URL 编码的数字前缀可作为 uid
    from_session = _derive_ig_account_seed("", {"sessionid": "42%3Asecret"})
    assert from_session == _derive_ig_account_seed("", ds_user_id="42")

    # 非数字前缀时整段 sessionid 作为种子材料
    from_raw_session = _derive_ig_account_seed("", {"sessionid": "abc:def"})
    assert from_raw_session != from_uid

    from_mid = _derive_ig_account_seed("", {"mid": "mid-1"})
    assert from_mid != _derive_ig_account_seed("", {})

    anonymous = _derive_ig_account_seed("")
    assert anonymous == _derive_ig_account_seed("", {})


def test_media_math_priority_and_ids(monkeypatch):
    monkeypatch.setattr(ig.random, "getrandbits", lambda n: 0)
    assert get_priority("https://x/feed/reels_tray/") == "0"
    assert get_priority("https://x/feed/timeline/") == "0"
    assert get_priority("https://x/api/v1/users") == "3"
    assert get_priority("https://x/other") == "6, i"
    assert get_priority("") == "6, i"

    assert form_value_to_string(None) == ""
    assert form_value_to_string(True) == "True"
    assert form_value_to_string(False) == "False"
    assert form_value_to_string(12) == "12"

    assert ig_video_duration_values(12.5) == {
        "rupload_upload_media_duration_ms": 12500,
        "metadata_DurationInMS": 12500,
    }
    assert ig_video_duration_values(0.0001)["rupload_upload_media_duration_ms"] == 1
    with pytest.raises(ValueError, match="finite nonnegative"):
        ig_video_duration_values(-1)
    with pytest.raises(ValueError, match="finite nonnegative"):
        ig_video_duration_values(float("inf"))

    assert ig_legacy_stream_buffer(10) == 3
    with pytest.raises(ValueError, match="nonnegative size"):
        ig_legacy_stream_buffer(True)
    with pytest.raises(ValueError, match="nonnegative size"):
        ig_legacy_stream_buffer(-1)

    assert ig_legacy_session_id("up").startswith("up-")
    assert ig_legacy_session_id("up").split("-", 1)[1] == hashlib.md5(
        b"up"
    ).hexdigest().upper()

    assert unique_time_id(1000, 0) == 1000 << 22
    assert unique_time_id(1000, 0x7FFFFFFF) == ((1000 << 22) | 0x3FFFFF) & 0x7FFFFFFFFFFFFFFF
    assert generate_upload_id(time_ms=123) == "123"
    assert generate_upload_id(use_new=True, time_ms=123) == str((123 << 22) // 10014)

    assert format_raw_client_time(1500) == "1.500"
    assert format_raw_client_time(0).count(".") == 1
    assert full_mobile_user_agent("bad").startswith("Instagram 305.0.0.34.110 Android (")
    assert parse_android_device_ua("bad")["android_release"] == "9"


def test_content_encoding_primitives():
    body = content_from_serialized_json('{"a":1}')
    assert body == b"signed_body=SIGNATURE.%7B%22a%22%3A1%7D"

    with_extra = content_from_serialized_json('{"a":1}', additional=[("x", "y z")])
    assert with_extra == b"signed_body=SIGNATURE.%7B%22a%22%3A1%7D&x=y+z"

    signed = signed_dict_content({"a": "é", "b": True})
    assert signed.startswith(b"signed_body=SIGNATURE.%7B")
    assert b"%C3%A9" in signed
    assert b"true" in signed

    assert large_signed_content('{"a":1}') == b'signed_body=SIGNATURE.{"a":1}'

    assert unsigned_content({"a": None, "b": True, "c": False, "d": 1}) == (
        b"a=&b=True&c=False&d=1"
    )
    assert unsigned_content([("x", "a b")]) == b"x=a+b"

    configure = ig_configure_content('{"x":"a b"}')
    assert configure == b"signed_body=SIGNATURE.%7B%22x%22%3A%22a%20b%22%7D"
    assert b"+" not in configure

    expected_sig = hmac.new(
        IOS_LEGACY_KEY_TEXT.encode("utf-8"), b"abc", hashlib.sha256
    ).hexdigest()
    assert ios_signature("abc") == expected_sig
    assert ios_signature("abc", "key") == hmac.new(
        b"key", b"abc", hashlib.sha256
    ).hexdigest()


def test_password_service_envelope():
    prefix = "p" * 30
    envelope = password_service_envelope("pw", prefix, "k1", "v1")

    text = "pw"
    for _ in range(5):
        text = base64.b64encode(text.encode("utf-8")).decode("ascii")
    assert envelope == {
        "ident": base64.b64encode((prefix + text).encode("utf-8")).decode("ascii"),
        "connection": "k1",
        "res": base64.b64encode(b"v1").decode("ascii"),
    }

    with pytest.raises(ValueError, match="30 characters"):
        password_service_envelope("pw", "short", "k", "v")


def test_thumbnail_wait_validation():
    assert ig_thumbnail_wait_ms(0) == 7000
    with pytest.raises(ValueError, match="nonnegative size"):
        ig_thumbnail_wait_ms(True)
    with pytest.raises(ValueError, match="nonnegative size"):
        ig_thumbnail_wait_ms(-1)
    with pytest.raises(ValueError, match="nonnegative size"):
        ig_thumbnail_wait_ms("10")


def test_breadcrumb_validation_and_generation(monkeypatch):
    with pytest.raises(ValueError, match="typing random"):
        ig_comment_breadcrumb("hi", 1, 100, 1, 0)
    with pytest.raises(ValueError, match="burst random"):
        ig_comment_breadcrumb("hi", 1, 900, 3, 0)
    with pytest.raises(ValueError, match="nonnegative metrics"):
        ig_comment_breadcrumb("hi", -1, 900, 1, 0)
    with pytest.raises(ValueError, match="nonnegative metrics"):
        ig_comment_breadcrumb("hi", 1, 900, 1, -1)

    monkeypatch.setattr(ig.random, "randrange", lambda a, b: a)
    generated = generate_comment_breadcrumb("hello world", now_ms=0)
    ticks = ig._EPOCH_100NS_OFFSET + 0
    assert generated == ig_comment_breadcrumb("hello world", 2, 800, 1, ticks)

    monkeypatch.setattr(ig.time, "time", lambda: 1.0)
    assert generate_comment_breadcrumb("x") == generate_comment_breadcrumb("x", now_ms=1000)


def test_totp_validation():
    assert totp_base32_decode_strict("") == b""
    with pytest.raises(ValueError, match="Invalid character"):
        totp_base32_decode_strict("ABC1")

    assert totp_token_at("JBSWY3DPEHPK3PXP") == totp_token_at("JBSW Y3DP EHPK 3PXP")
    for bad in (True, -1, "1", 1.5):
        with pytest.raises(ValueError, match="nonnegative integer"):
            totp_token_at("JBSWY3DPEHPK3PXP", bad)


def test_rank_token_cache_behaviour():
    guid_values = iter(["g1", "g2", "g3", "g4"])
    cache = RankTokenCache(guid_factory=lambda: next(guid_values))

    first = cache.get("u1", "v1", None)
    assert first == "g1"
    # 有 max_id 时复用已有 token
    assert cache.get("u1", "v1", "cursor") == "g1"
    # 首屏再次请求时重新生成
    assert cache.get("u1", "v1", None) == "g2"
    # ranked 使用独立键
    assert cache.get("u1", "v1", "cursor", ranked=True) == "g3"

    evict_cache = RankTokenCache(guid_factory=lambda: "fresh")
    evict_cache.tokens = {f"k{i}": "v" for i in range(201)}
    assert evict_cache.get("a", "b", None) == "fresh"
    assert "k0" not in evict_cache.tokens
    assert len(evict_cache.tokens) == 152


def test_hashtag_rank_token_cache_behaviour():
    guid_values = iter(["h1", "h2", "h3"])
    cache = HashtagRankTokenCache(guid_factory=lambda: next(guid_values))

    assert cache.get("u1", "cats", None) == "h1"
    assert cache.get("u1", "cats", "cursor") == "h1"
    assert cache.get("u1", "cats", "cursor", tab_name="top") == "h2"
    assert cache.get("u1", "cats", None) == "h3"

    evict_cache = HashtagRankTokenCache(guid_factory=lambda: "fresh")
    evict_cache.tokens = {f"k{i}": "v" for i in range(501)}
    assert evict_cache.get("a", "b", None) == "fresh"
    assert "k0" not in evict_cache.tokens
    assert len(evict_cache.tokens) == 452


def test_suspended_op_backoff(monkeypatch):
    monkeypatch.setattr(ig.time, "time", lambda: 1000.0)
    op = SuspendedOp(suspended_until=1010.0, last_seconds=20)
    op.suspend_more()
    assert op.consecutive_errors == 2
    assert op.last_seconds == 40
    assert op.suspended_until == 1040.0

    capped = SuspendedOp(suspended_until=0.0, last_seconds=3000)
    capped.suspend_more()
    assert capped.last_seconds == 3600
    assert capped.suspended_until == 4600.0


def test_session_state_defaults_and_properties():
    session = InstagramSessionState()
    assert len(session.seed) == 32
    assert session.country_iso_code == "SG"
    assert session.locale == "en_SG"
    assert session.timezone_offset == 28800
    assert is_valid_android_device_ua(session.android_device_ua) is True

    assert session.device_id.startswith("android-")
    assert session.android_device_id == session.device_id
    assert session.uuid == session.unique_id_ex
    assert session.phone_id == session.family_device_guid
    assert session.family_device_id == session.family_device_guid
    assert session.is_logged_in is False
    assert session.mobile_user_agent().startswith("Instagram 305.0.0.34.110 Android (")
    assert session.device_data()["manufacturer"]


def test_session_state_explicit_ids_and_ua_alignment():
    fixed = str(uuid.uuid4())
    session = InstagramSessionState(
        unique_id=fixed,
        unique_id_ex=fixed,
        family_device_guid=fixed,
        pigeon_session_id=fixed,
        attribution_id=fixed,
        client_session_id=fixed,
        explicit_device_id="explicit-device",
        android_device_ua=ANDROID_DEVICE_UAS[5],
        timezone_id="Asia/Tokyo",
        country_iso_code="JP",
        locale="ja_JP",
    )
    assert session.device_id == "explicit-device"
    assert session.android_device_ua.endswith("; ja_JP")
    assert session.timezone_offset == 32400

    custom_ua = "28/9; 420dpi; 1080x2042; maker; MODEL-X; custom; qcom; en_US"
    untouched = InstagramSessionState(seed="seed", android_device_ua=custom_ua)
    assert untouched.android_device_ua == custom_ua

    auth = InstagramSessionState(seed="seed", auth_sessionid="s")
    assert auth.is_logged_in is True


def test_session_state_from_storage_state():
    storage = json.dumps(
        {
            "cookies": [
                {"name": "sessionid", "value": "SESS", "domain": ".instagram.com"},
                {"name": "ds_user_id", "value": "42", "domain": ".instagram.com"},
                {"name": "mid", "value": "MID", "domain": ".instagram.com"},
                {"name": "foreign", "value": "x", "domain": ".example.com"},
            ]
        }
    )
    session = InstagramSessionState.from_storage_state(storage, timezone_id="Asia/Tokyo")
    assert session.auth_sessionid == "SESS"
    assert session.auth_ds_user_id == "42"
    assert session.auth_mid == "MID"
    assert len(session.seed) == 32
    assert session.country_iso_code == "JP"
    assert session.locale == "ja_JP"
    assert session.timezone_offset == 32400
    assert session.browser_cookies == {"sessionid": "SESS", "ds_user_id": "42", "mid": "MID"}

    explicit = InstagramSessionState.from_storage_state(None, account_seed="explicit")
    assert explicit.seed == "explicit"
    assert explicit.browser_cookies == {}


def test_import_browser_cookies_bridges_auth_fields():
    session = InstagramSessionState(seed="seed")
    session.import_browser_cookies({})
    assert session.browser_cookies == {}

    session.import_browser_cookies(
        {
            "sessionid": "S",
            "ds_user_id": "42",
            "mid": "M",
            "shbid": '"SB"',
            "shbts": '"TS"',
            "rur": '"RUR"',
            "csrftoken": "CSRF",
            "empty": None,
            "": "ignored",
        }
    )
    assert session.auth_sessionid == "S"
    assert session.auth_ds_user_id == "42"
    assert session.auth_mid == "M"
    assert session.shb_id == "SB"
    assert session.shb_ts == "TS"
    assert session.rur == "RUR"
    assert session.csrf_token == "CSRF"
    assert "empty" not in session.browser_cookies
    assert "" not in session.browser_cookies
    assert session.is_logged_in is True

    partial = InstagramSessionState(seed="seed")
    partial.import_browser_cookies({"sessionid": "S"})
    assert partial.auth_sessionid == "S"
    assert partial.auth_ds_user_id == ""
    assert partial.auth_mid == ""
    assert partial.shb_id == ""
    assert partial.shb_ts == ""
    assert partial.rur == ""
    assert partial.csrf_token == ""

    without_session = InstagramSessionState(seed="seed")
    without_session.import_browser_cookies({"ds_user_id": "9"})
    assert without_session.auth_sessionid == ""
    assert without_session.auth_ds_user_id == "9"


def test_authorization_cookie_variants():
    session = InstagramSessionState(seed="seed")
    assert session.authorization_cookie() is None

    session.auth_sessionid = "SESS"
    session.auth_ds_user_id = "42"
    raw = '{"ds_user_id":"42","sessionid":"SESS"}'
    expected = "Bearer IGT:2:" + base64.b64encode(raw.encode("utf-8")).decode("ascii")
    assert session.authorization_cookie() == expected

    session.auth_bearer = "Bearer IGT:2:token"
    assert session.authorization_cookie() == "Bearer IGT:2:token"

    session.auth_bearer = "token"
    assert session.authorization_cookie() == "Bearer IGT:2:token"


def test_update_from_response_headers():
    session = InstagramSessionState(seed="seed")
    session.update_from_response_headers({})
    assert session.auth_bearer == ""

    session.update_from_response_headers(
        {
            "IG-Set-Authorization": "Bearer IGT:2: token-a",
            "X-IG-Set-WWW-Claim": "1",
            "ig-set-ig-u-rur": "RUR",
            "ig-set-ig-u-ds-user-id": "123",
            "ig-set-ig-u-ig-direct-region-hint": "REGION",
            "ig-set-password-encryption-key-id": "KID",
            "ig-set-password-encryption-pub-key": "PUB",
            "ignored": None,
        }
    )
    assert session.auth_bearer == "token-a"
    assert session.claims == "1"
    assert session.rur == "RUR"
    assert session.auth_ds_user_id == "123"
    assert session.region_hint == "REGION"
    assert session.enc_key_id == "KID"
    assert session.enc_pub_key == "PUB"

    session.update_from_response_headers({"ig-set-authorization": "Bearer IGT:2:"})
    assert session.auth_bearer == "token-a"

    session.update_from_response_headers({"ig-set-authorization": "plain-bearer"})
    assert session.auth_bearer == "plain-bearer"

    session.update_from_response_headers({"ig-set-authorization": "ends:"})
    assert session.auth_bearer == "plain-bearer"

    session.update_from_response_headers({"ig-set-ig-u-ds-user-id": "abc"})
    assert session.auth_ds_user_id == "123"
    session.update_from_response_headers({"ig-set-ig-u-ds-user-id": "-1"})
    assert session.auth_ds_user_id == "123"


def test_bandwidth_data_cache(monkeypatch):
    session = InstagramSessionState(seed="seed")
    assert session.get_bandwidth_data(1) == {
        "SpeedKbps": "-1.000",
        "TotalBytes": "0",
        "TotalTimeMs": "0",
    }

    session.auth_sessionid = "SESS"
    values = iter([30000, 2000, 500])
    monkeypatch.setattr(ig.random, "randrange", lambda a, b: next(values))
    first = session.get_bandwidth_data(1000)
    assert first == {
        "SpeedKbps": "2000.000",
        "TotalBytes": "1000000",
        "TotalTimeMs": "500",
    }
    assert session.get_bandwidth_data(2000) is first

    values = iter([40000, 3000, 600])
    refreshed = session.get_bandwidth_data(32001)
    assert refreshed == {
        "SpeedKbps": "3000.000",
        "TotalBytes": "1800000",
        "TotalTimeMs": "600",
    }


def test_reset_transient_ids(monkeypatch):
    fixed = uuid.UUID("12345678-1234-4234-8234-123456789abc")
    monkeypatch.setattr(ig.uuid, "uuid4", lambda: fixed)
    session = InstagramSessionState(seed="seed")
    session.claims = "1"
    session.seq_id = 7
    session.auth_bearer = "token"
    old_pigeon = session.pigeon_session_id

    session.reset_transient_ids()

    assert session.pigeon_session_id == str(fixed) != old_pigeon
    assert session.attribution_id == str(fixed)
    assert session.client_session_id == str(fixed)
    assert session.claims == "0"
    assert session.seq_id == 0
    assert session.auth_bearer == ""


def test_suspend_and_check_operations(monkeypatch):
    session = InstagramSessionState(seed="seed")
    session.suspend_operation("")
    session.suspend_operation("Login")
    session.suspend_operation("Login", web=True)
    assert session.suspended_ops == {}
    assert session.web_suspended_ops == {}

    monkeypatch.setattr(ig.random, "randrange", lambda a, b: 20)
    monkeypatch.setattr(ig.time, "time", lambda: 1000.0)
    session.suspend_operation("Follow")
    entry = session.suspended_ops["Follow"]
    assert entry.last_seconds == 20
    assert entry.suspended_until == 1020.0
    assert entry.consecutive_errors == 1

    session.suspend_operation("Follow")
    assert entry.last_seconds == 40
    assert entry.consecutive_errors == 2
    assert entry.suspended_until == 1040.0

    session.suspend_operation("Follow", web=True)
    assert session.web_suspended_ops["Follow"].consecutive_errors == 1

    assert session.is_operation_suspended("") is False
    assert session.is_operation_suspended("Login") is False
    assert session.is_operation_suspended("Unknown") is False
    assert session.is_operation_suspended("Follow") is True
    assert session.is_operation_suspended("Follow", web=True) is True

    monkeypatch.setattr(ig.time, "time", lambda: 2000.0)
    assert session.is_operation_suspended("Follow") is False
    assert "Follow" not in session.suspended_ops
    assert session.is_operation_suspended("Follow", web=True) is False


def test_build_mobile_headers_full():
    session = InstagramSessionState(
        seed="seed",
        timezone_id="Asia/Tokyo",
        country_iso_code="JP",
        locale="ja_JP",
    )
    session.auth_sessionid = "SESS"
    session.auth_ds_user_id = "42"
    session.auth_mid = "MID"
    session.nav_chain = "IG:nav"
    session.region_hint = "RH"
    session.rur = "RUR"
    session.shb_id = "SB"
    session.shb_ts = "TS"

    headers = build_mobile_headers(
        session, "https://i.instagram.com/api/v1/users/", timestamp_ms=1500
    )
    assert list(headers) == sorted(headers)
    assert headers["Authorization"].startswith("Bearer IGT:2:")
    assert headers["User-Agent"].startswith("Instagram ")
    assert headers["X-Ig-App-Id"] == MOBILE_APP_ID
    assert headers["X-Ig-Device-Id"] == session.unique_id_ex
    assert headers["X-Ig-Family-Device-Id"] == session.family_device_guid
    assert headers["X-Ig-App-Startup-Country"] == "JP"
    assert headers["X-Ig-Android-Id"] == session.device_id
    assert headers["X-Ig-App-Locale"] == "ja_JP"
    assert headers["X-Ig-Device-Locale"] == "ja_JP"
    assert headers["X-Ig-Mapped-Locale"] == "ja_JP"
    assert headers["X-Ig-Nav-Chain"] == "IG:nav"
    assert headers["X-Ig-Timezone-Offset"] == "32400"
    assert headers["X-Pigeon-Session-Id"] == f"UFS-{session.pigeon_session_id}-0"
    assert headers["X-Pigeon-Rawclienttime"] == "1.500"
    assert headers["X-Bloks-Version-Id"] == BLOKS_VERSION_ID
    assert headers["X-Bloks-Is-Layout-Rtl"] == "false"
    assert headers["Accept"] == "*/*"
    assert headers["X-Mid"] == "MID"
    assert headers["Ig-Intended-User-Id"] == "42"
    assert headers["Ig-U-Ig-Direct-Region-Hint"] == "RH"
    assert headers["Ig-U-Rur"] == "RUR"
    assert headers["Ig-U-Ds-User-Id"] == "42"
    assert headers["Ig-U-Shbid"] == "SB"
    assert headers["Ig-U-Shbts"] == "TS"
    assert headers["Priority"] == "u=3"


def test_build_mobile_headers_variants():
    session = InstagramSessionState(seed="seed")
    session.auth_mid = ""
    session.nav_chain = "IG:nav"
    session.ignore_nav_chain = True

    post = build_mobile_headers(
        session, "https://i.instagram.com/api/v1/x", method="POST", timestamp_ms=1
    )
    assert "Accept" not in post
    assert "X-Ig-Nav-Chain" not in post
    assert "X-Mid" not in post
    assert "X-Ig-App-Startup-Country" not in post
    assert post["Ig-Intended-User-Id"] == "0"
    assert "Authorization" not in post

    web_url = build_mobile_headers(session, "https://www.instagram.com/foo", timestamp_ms=1)
    assert "X-Ig-Device-Id" not in web_url
    assert web_url["Priority"] == "u=6, i"

    external = build_mobile_headers(
        session,
        "https://i.instagram.com/api/v1/x",
        extra={"Z": "1", "A": "2", "N": None},
        is_external=True,
    )
    assert external == {"A": "2", "Z": "1"}

    overridden = build_mobile_headers(
        session,
        "https://i.instagram.com/api/v1/x",
        extra={"User-Agent": "custom-ua", "X-Custom": "v"},
        timestamp_ms=1,
    )
    assert overridden["User-Agent"] == "custom-ua"
    assert overridden["X-Custom"] == "v"

    kept_priority = build_mobile_headers(
        session,
        "https://www.instagram.com/foo",
        extra={"Priority": "u=1"},
        timestamp_ms=1,
    )
    assert kept_priority["Priority"] == "u=1"


def test_build_web_headers_variants():
    session = InstagramSessionState(seed="seed")
    session.locale = "en_US"
    session.web_user_agent = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
    )
    session.browser_cookies = {"a": "1", "b": ""}
    session.csrf_token = "CSRF"
    session.claims = "0"

    headers = build_web_headers(
        session,
        "https://www.instagram.com/api/graphql",
        referer="https://www.instagram.com/explore/",
    )
    assert headers["Accept-Language"] == "en-US,en;q=0.9"
    assert headers["Sec-Fetch-Site"] == "same-origin"
    assert headers["Sec-Fetch-Dest"] == "empty"
    assert headers["Sec-Fetch-Mode"] == "cors"
    assert headers["X-Ig-App-Id"] == WEB_APP_ID
    assert headers["X-Instagram-Ajax"] == WEB_AJAX_ID
    assert headers["X-Asbd-Id"] == WEB_ASBD_ID
    assert headers["X-Requested-With"] == "XMLHttpRequest"
    assert headers["User-Agent"] == session.web_user_agent
    assert '"Google Chrome";v="140"' in headers["sec-ch-ua"]
    assert headers["sec-ch-ua-platform"] == '"macOS"'
    assert headers["Referer"] == "https://www.instagram.com/explore/"
    assert "Origin" not in headers
    assert headers["Cookie"] == "a=1"
    assert headers["X-CSRFToken"] == "CSRF"
    assert headers["X-IG-WWW-Claim"] == "0"

    session.locale = "zh_CN"
    same_site = build_web_headers(session, "https://i.instagram.com/api/graphql", referer="")
    assert same_site["Accept-Language"] == "zh-CN,zh;q=0.9,en;q=0.8"
    assert same_site["Sec-Fetch-Site"] == "same-site"
    assert same_site["Origin"] == WWW_BASE
    assert "Referer" not in same_site

    session.web_user_agent = "Mozilla/5.0 (X11; Linux x86_64) Chrome/133.0 Edg/133.0"
    edge = build_web_headers(session, "https://www.instagram.com/api/graphql")
    assert '"Microsoft Edge";v="133"' in edge["sec-ch-ua"]
    assert edge["sec-ch-ua-platform"] == '"Linux"'

    session.web_user_agent = "Mozilla/5.0 (Linux; Android 14) Chrome/133.0"
    android = build_web_headers(session, "https://www.instagram.com/api/graphql")
    assert android["sec-ch-ua-platform"] == '"Windows"'

    session.web_user_agent = "UA-without-chrome"
    fallback = build_web_headers(
        session, "https://www.instagram.com/api/graphql", extra={"X-Extra": "1", "N": None}
    )
    assert '"Chromium";v="131"' in fallback["sec-ch-ua"]
    assert fallback["X-Extra"] == "1"
    assert "N" not in fallback

    session.web_user_agent = ""
    session.claims = ""
    session.csrf_token = ""
    session.browser_cookies = {}
    minimal = build_web_headers(session, "https://www.instagram.com/api/graphql")
    assert "User-Agent" not in minimal
    assert "sec-ch-ua" not in minimal
    assert "X-IG-WWW-Claim" not in minimal
    assert "X-CSRFToken" not in minimal
    assert "Cookie" not in minimal


def test_classify_ig_payload_error_non_mapping_and_fallbacks():
    assert classify_ig_payload_error(500, None) == "http_500"
    assert classify_ig_payload_error(400, "boom") == "http_400"
    assert classify_ig_payload_error(401, {}).startswith("logged_out:")
    assert classify_ig_payload_error(400, None, "media_not_found").startswith("not_found:")
    assert classify_ig_payload_error(400, None, "transcode_not_finished").startswith(
        "transcode_pending:"
    )
    assert classify_ig_payload_error(200, {"mark_user_overage": True}).startswith(
        "age_gated:"
    )
    assert classify_ig_payload_error(200, {"error_title": "rate_limit"}).startswith(
        "rate_limit:"
    )
    assert classify_ig_payload_error(
        200, {"feedback_title": "please wait a few minutes"}
    ).startswith("rate_limit:")
    assert classify_ig_payload_error(200, {"challenge": {"url": "x"}}).startswith(
        "verification_required:"
    )
    assert classify_ig_payload_error(
        401, {"message": "user_has_logged_out"}
    ).startswith("logged_out:")
