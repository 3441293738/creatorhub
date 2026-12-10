import pytest

from app.netfp import DEFAULT_IMPERSONATE, curl_proxy_url, impersonate_for_ua


@pytest.mark.unit
@pytest.mark.parametrize(
    "user_agent, expected",
    [
        ("Mozilla/5.0 Chrome/146.0.0.0", "chrome146"),
        ("Mozilla/5.0 Chrome/130.0.0.0", "chrome131"),
        ("Mozilla/5.0 Chrome/100.0.0.0", "chrome100"),
        ("Mozilla/5.0", DEFAULT_IMPERSONATE),
        ("", DEFAULT_IMPERSONATE),
    ],
)
def test_impersonate_for_ua(user_agent, expected):
    assert impersonate_for_ua(user_agent) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("", ""),
        ("1.2.3.4:8080", "http://1.2.3.4:8080"),
        ("http://1.2.3.4:8080", "http://1.2.3.4:8080"),
        ("socks5://1.2.3.4:1080", "socks5h://1.2.3.4:1080"),
    ],
)
def test_curl_proxy_url(raw, expected):
    assert curl_proxy_url(raw) == expected
