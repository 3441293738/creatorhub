import json

import pytest

from app.platforms.facebook.protocol import has_facebook_login_cookies
from app.platforms.instagram.extract import has_ig_login_cookies
from app.platforms.twitter.protocol import has_twitter_login_cookies
from app.platforms.youtube.protocol import has_youtube_login_cookies


def _state(**cookies):
    return {"cookies": [{"name": k, "value": v} for k, v in cookies.items()]}


@pytest.mark.contract
def test_youtube_requires_two_strong_cookies():
    assert has_youtube_login_cookies(_state(SID="sid", SAPISID="sapisid")) is True
    assert has_youtube_login_cookies(_state(SID="sid")) is False
    assert has_youtube_login_cookies(_state(SAPISID="sapisid")) is False


@pytest.mark.contract
def test_youtube_login_info_with_strong_cookie():
    assert has_youtube_login_cookies(_state(SID="sid", LOGIN_INFO="info")) is True
    assert has_youtube_login_cookies(_state(LOGIN_INFO="info")) is False


@pytest.mark.contract
def test_youtube_accepts_json_storage_state():
    payload = json.dumps(_state(SID="sid", SAPISID="sapisid"))
    assert has_youtube_login_cookies(payload) is True
    assert has_youtube_login_cookies("") is False


@pytest.mark.contract
def test_facebook_requires_numeric_c_user_and_xs():
    assert has_facebook_login_cookies(_state(c_user="10001", xs="token")) is True
    assert has_facebook_login_cookies(_state(c_user="abc", xs="token")) is False
    assert has_facebook_login_cookies(_state(c_user="10001")) is False


@pytest.mark.contract
def test_twitter_requires_auth_token():
    assert has_twitter_login_cookies(_state(auth_token="token")) is True
    assert has_twitter_login_cookies(_state(auth_token="")) is False
    assert has_twitter_login_cookies(None) is False


@pytest.mark.contract
def test_instagram_requires_sessionid():
    assert has_ig_login_cookies(_state(sessionid="session")) is True
    assert has_ig_login_cookies(_state(sessionid="")) is False
    assert has_ig_login_cookies({}) is False
