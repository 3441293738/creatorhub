import pytest

from app.config import load_config


@pytest.mark.unit
def test_load_config_defaults_when_missing(tmp_path):
    cfg = load_config(str(tmp_path / "missing.yaml"))
    assert cfg.server.host == "127.0.0.1"
    assert cfg.server.port == 8000
    assert cfg.engine.xhs_read_mode == "api"


@pytest.mark.unit
def test_load_config_normalizes_invalid_modes(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "engine:\n"
        "  xhs_read_mode: bogus\n"
        "  tiktok_read_mode: bogus\n"
        "  channels_read_mode: bogus\n"
        "  channels_proxy_port: 80\n",
        encoding="utf-8",
    )
    cfg = load_config(str(path))
    assert cfg.engine.xhs_read_mode == "api"
    assert cfg.engine.tiktok_read_mode == "native"
    assert cfg.engine.channels_read_mode == "auto"
    assert cfg.engine.channels_proxy_port == 2023


@pytest.mark.unit
def test_load_config_handles_edge_options(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(
        "engine:\n"
        "  xhs_browser_mode: playwright\n"
        "  xhs_cdp_idle_seconds: 5\n"
        "  browser_backend: weird\n"
        "  fingerprint_chromium_platform: weird\n"
        "  channels_cdp_endpoint: http://127.0.0.1:1\n"
        "  channels_cdp_endpoint_file: /tmp/creatorhub-cdp\n"
        "risk_control:\n"
        "  enabled: true\n"
        "logging: not-a-dict\n"
        "proxies:\n"
        "  - ' '\n"
        "  - http://127.0.0.1:8080\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CREATORHUB_LOG_LEVEL", "verbose")
    monkeypatch.setenv("CREATORHUB_LOG_DIR", str(tmp_path / "logs"))
    cfg = load_config(str(path))
    assert cfg.engine.xhs_browser_mode == "patchright"
    assert cfg.engine.xhs_cdp_idle_seconds == 5
    assert cfg.engine.browser_backend == "local"
    assert cfg.engine.fingerprint_chromium_platform == "auto"
    assert cfg.risk_control.write_limits_enabled is True
    assert cfg.logging.level == "info"
    assert cfg.logging.dir == str(tmp_path / "logs")
    assert cfg.proxies == ["http://127.0.0.1:8080"]


@pytest.mark.unit
def test_load_config_reads_server_and_ignores_unknown_fields(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "server:\n  host: 0.0.0.0\n  port: 9000\n"
        "engine:\n  unknown_key: 1\n",
        encoding="utf-8",
    )
    cfg = load_config(str(path))
    assert cfg.server.host == "0.0.0.0"
    assert cfg.server.port == 9000
