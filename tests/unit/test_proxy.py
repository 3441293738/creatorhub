import pytest

from app.proxy import normalize_proxy


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1.2.3.4:8080", "http://1.2.3.4:8080"),
        ("http://1.2.3.4:8080", "http://1.2.3.4:8080"),
        ("socks5://user:pass@1.2.3.4:1080", "socks5://user:pass@1.2.3.4:1080"),
        ("https://u:p@h:443", "https://u:p@h:443"),
        ("", ""),
        ("bad input", "bad input"),
    ],
)
def test_normalize_proxy(raw, expected):
    assert normalize_proxy(raw) == expected
