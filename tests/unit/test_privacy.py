import pytest

from app.agent.privacy import redact, redact_stream


@pytest.mark.unit
def test_redacts_secret_keys_and_headers():
    out = redact(
        {
            "cookie": "sessionid=abc",
            "api_key": "sk-live-123",
            "message": "Authorization: Bearer sk-live-123",
        }
    )
    assert out["cookie"] == "[已脱敏]"
    assert out["api_key"] == "[已脱敏]"
    assert "sk-live-123" not in out["message"]
    assert "[已脱敏]" in out["message"]


@pytest.mark.unit
def test_strips_url_userinfo_and_query():
    out = redact("open https://user:pass@example.com/path?token=secret")
    assert "user:pass" not in out
    assert "token=secret" not in out
    assert "https://example.com/path" in out


@pytest.mark.unit
def test_redacts_explicit_secret_value():
    out = redact("request failed: abc123", secrets=("abc123",))
    assert "abc123" not in out


@pytest.mark.unit
def test_nested_structures_are_redacted():
    out = redact({"items": [{"access_token": "t0ken"}]})
    assert out["items"][0]["access_token"] == "[已脱敏]"


@pytest.mark.unit
def test_redact_stream_holds_secret_prefix():
    assert redact_stream("abcd", secrets=("abcdef",)) == ""
    assert redact_stream("done abcdef", secrets=("abcdef",)) == "done [已脱敏]"


@pytest.mark.unit
def test_redact_edge_types_and_urls():
    assert redact(123) == 123
    assert redact("x", secrets=("",)) == "x"
    assert redact("v", secrets=("v",)) == "[已脱敏]"
    assert redact("访问 http://[::1]:8080/a?x=1") == "访问 http://[::1]:8080/a"
    assert redact("ref http://h:bad/x") == "ref [地址已脱敏]"


@pytest.mark.unit
def test_redact_stream_edge_cases():
    assert redact_stream("see https://exa") == "see "
    assert redact_stream("x", secrets=("",)) == "x"
