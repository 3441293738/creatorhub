import pytest

from app.risk import RiskCategory, classify_platform_error, network_key


@pytest.mark.unit
@pytest.mark.parametrize(
    "status, expected",
    [
        (403, (RiskCategory.RISK, "http_403")),
        (429, (RiskCategory.RISK, "http_429")),
        (461, (RiskCategory.RISK, "http_461")),
        (471, (RiskCategory.RISK, "http_471")),
        (401, (RiskCategory.AUTH, "http_401")),
        (407, (RiskCategory.NETWORK, "proxy_auth")),
        (500, (RiskCategory.NETWORK, "http_500")),
        (503, (RiskCategory.NETWORK, "http_503")),
    ],
)
def test_classify_http_status(status, expected):
    assert classify_platform_error(None, status_code=status) == expected


@pytest.mark.unit
def test_empty_2xx_is_ambiguous_risk():
    assert classify_platform_error(None, status_code=200, payload="") == (
        RiskCategory.RISK,
        "ambiguous_empty_response",
    )


@pytest.mark.unit
def test_explicit_category_wins():
    class PlatformError(Exception):
        category = RiskCategory.AUTH
        signal = "logged_out"

    assert classify_platform_error(PlatformError()) == (
        RiskCategory.AUTH,
        "logged_out",
    )


@pytest.mark.unit
def test_timeout_is_network():
    assert classify_platform_error(TimeoutError()) == (
        RiskCategory.NETWORK,
        "network_failure",
    )


@pytest.mark.unit
def test_network_key_hides_secrets():
    key = network_key("http://user:pass@1.2.3.4:8080")
    assert key.startswith("proxy:")
    assert "user" not in key
    assert "pass" not in key
    assert "1.2.3.4" not in key
    assert key == network_key("http://user:pass@1.2.3.4:8080")
    assert network_key("", "203.0.113.9").startswith("ip:")
    assert network_key("") == "direct"
