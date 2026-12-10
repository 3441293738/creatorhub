"""Persistent Local API configuration for AdsPower external fingerprint browser."""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

from .config import Config
from .db import get_session
from .models import AppSetting

ADSPOWER_SETTINGS_KEY = "browser.adspower.v1"
DEFAULT_ADSPOWER_API_URL = "http://127.0.0.1:50325"
ADSPOWER_REFERRAL_URL = "https://www.adspower.net/share/creatorhub"


def normalize_adspower_api_url(value: str) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return DEFAULT_ADSPOWER_API_URL
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("AdsPower 接口地址格式无效，请填写如 http://127.0.0.1:50325")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("AdsPower 接口端口无效") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("AdsPower 接口端口必须在 1–65535 之间")
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    netloc = f"{host}:{port}" if port is not None else host
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{netloc}{path}"


def _read_raw_adspower_settings() -> dict:
    try:
        with get_session() as session:
            row = session.get(AppSetting, ADSPOWER_SETTINGS_KEY)
            if row is None or not row.value:
                return {}
            data = json.loads(row.value)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_adspower_config(cfg: Config | None = None) -> dict:
    """Resolve effective AdsPower Local API config (DB > env > config.yaml)."""
    saved = _read_raw_adspower_settings()
    base_url = (
        str(saved.get("api_url") or "").strip()
        or os.environ.get("CREATORHUB_ADSPOWER_API_URL", "").strip()
        or (str(cfg.engine.adspower_api_url or "").strip() if cfg is not None else "")
        or DEFAULT_ADSPOWER_API_URL
    )
    try:
        api_url = normalize_adspower_api_url(base_url)
    except ValueError:
        api_url = DEFAULT_ADSPOWER_API_URL
    api_key = (
        str(saved.get("api_key") or "").strip()
        or os.environ.get("CREATORHUB_ADSPOWER_API_KEY", "").strip()
        or (str(cfg.engine.adspower_api_key or "").strip() if cfg is not None else "")
    )
    if "close_on_idle" in saved:
        close_on_idle = bool(saved.get("close_on_idle"))
    elif cfg is not None:
        close_on_idle = bool(getattr(cfg.engine, "adspower_close_on_idle", True))
    else:
        close_on_idle = True
    return {
        "api_url": api_url,
        "api_key": api_key,
        "close_on_idle": close_on_idle,
    }


def public_adspower_config(cfg: Config | None = None) -> dict:
    resolved = get_adspower_config(cfg)
    return {
        "api_url": resolved["api_url"],
        "api_key_set": bool(resolved["api_key"]),
        "close_on_idle": bool(resolved["close_on_idle"]),
        "referral_url": ADSPOWER_REFERRAL_URL,
    }


def save_adspower_config(
    *,
    api_url: str | None = None,
    api_key: str | None = None,
    clear_api_key: bool = False,
    close_on_idle: bool | None = None,
    cfg: Config | None = None,
) -> dict:
    current = get_adspower_config(cfg)
    next_url = (
        normalize_adspower_api_url(api_url)
        if api_url is not None
        else current["api_url"]
    )
    if clear_api_key:
        next_key = ""
    elif api_key is not None and str(api_key).strip():
        next_key = str(api_key).strip()
    else:
        next_key = current["api_key"]
    next_close = (
        bool(close_on_idle)
        if close_on_idle is not None
        else bool(current["close_on_idle"])
    )
    payload = {
        "api_url": next_url,
        "api_key": next_key,
        "close_on_idle": next_close,
    }
    with get_session() as session:
        row = session.get(AppSetting, ADSPOWER_SETTINGS_KEY)
        if row is None:
            row = AppSetting(key=ADSPOWER_SETTINGS_KEY)
        row.value = json.dumps(payload, ensure_ascii=False)
        session.add(row)
        session.commit()
    if cfg is not None:
        cfg.engine.adspower_api_url = next_url
        cfg.engine.adspower_api_key = next_key
        cfg.engine.adspower_close_on_idle = next_close
    return payload
