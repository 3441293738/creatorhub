"""Persistent settings for the official Douyin Open CLI (`douyin-open-cli`) channel."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import Config
from .db import get_session
from .engine_settings import save_engine_settings
from .models import AppSetting
from .platforms.douyin.open_cli import find_douyin_open_cli, validate_cli_binary_path

DOUYIN_CLI_SETTINGS_KEY = "douyin.open_cli.v1"

_BOOL_DEFAULTS: dict[str, bool] = {
    "douyin_open_cli_enabled": False,
    "douyin_open_cli_use_for_publish": True,
    "douyin_open_cli_use_for_comments_write": True,
    "douyin_open_cli_use_for_comments_read": True,
    "douyin_open_cli_use_for_transcript": True,
    "douyin_open_cli_use_for_account_works": True,
    "douyin_open_cli_use_for_search": True,
    "douyin_open_cli_use_for_health": True,
}
_STR_FIELDS = ("douyin_open_cli_path",)
_BOOL_FIELDS = tuple(_BOOL_DEFAULTS.keys())
_INT_FIELDS = ("douyin_open_cli_timeout_seconds",)
_PERSISTED_FIELDS = _STR_FIELDS + _BOOL_FIELDS + _INT_FIELDS


class DouyinOpenCliPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    enabled: bool | None = None
    binary_path: str | None = Field(default=None, max_length=512)
    use_for_publish: bool | None = None
    use_for_comments_write: bool | None = None
    use_for_comments_read: bool | None = None
    use_for_transcript: bool | None = None
    use_for_account_works: bool | None = None
    use_for_search: bool | None = None
    use_for_health: bool | None = None
    timeout_seconds: int | None = Field(default=None, ge=15, le=600)
    douyin_publish_mode: Literal["browser", "hybrid", "cli", "api"] | None = None
    douyin_write_mode: Literal["browser", "hybrid", "cli", "api"] | None = None

    @field_validator("binary_path", mode="before")
    @classmethod
    def _clean_binary_path(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("CLI 路径必须是文本")
        if any(ch in value for ch in ("\x00", "\r", "\n")):
            raise ValueError("CLI 路径不能包含换行或空字符")
        return value.strip()


def snapshot_douyin_cli_base_config(cfg: Config) -> dict[str, Any]:
    snapshot = getattr(cfg, "_douyin_cli_base_snapshot", None)
    if isinstance(snapshot, dict):
        return snapshot
    snap: dict[str, Any] = {
        "douyin_open_cli_path": str(getattr(cfg.engine, "douyin_open_cli_path", "") or "").strip(),
        "douyin_open_cli_timeout_seconds": int(getattr(cfg.engine, "douyin_open_cli_timeout_seconds", 120) or 120),
    }
    for key, default in _BOOL_DEFAULTS.items():
        snap[key] = bool(getattr(cfg.engine, key, default))
    setattr(cfg, "_douyin_cli_base_snapshot", snap)
    return snap


def _read_saved_dict(session) -> dict[str, Any]:
    row = session.get(AppSetting, DOUYIN_CLI_SETTINGS_KEY)
    if row is None or not row.value:
        return {}
    try:
        raw = json.loads(row.value)
    except (ValueError, TypeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key in _STR_FIELDS:
        val = raw.get(key)
        if isinstance(val, str) and not any(ch in val for ch in ("\x00", "\r", "\n")):
            out[key] = val.strip()
    for key in _BOOL_FIELDS:
        val = raw.get(key)
        if isinstance(val, bool):
            out[key] = val
    for key in _INT_FIELDS:
        val = raw.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and 15 <= val <= 600:
            out[key] = val
    return out


def export_douyin_cli_settings(cfg: Config, *, saved_fields: list[str] | None = None) -> dict[str, Any]:
    custom_path = str(getattr(cfg.engine, "douyin_open_cli_path", "") or "").strip()
    resolved_binary = find_douyin_open_cli(custom_path)
    if saved_fields is None:
        with get_session() as session:
            saved_fields = sorted(_read_saved_dict(session))
    return {
        "enabled": bool(getattr(cfg.engine, "douyin_open_cli_enabled", False)),
        "binary_path": custom_path,
        "resolved_binary_path": resolved_binary,
        "installed": bool(resolved_binary),
        "use_for_publish": bool(getattr(cfg.engine, "douyin_open_cli_use_for_publish", True)),
        "use_for_comments_write": bool(getattr(cfg.engine, "douyin_open_cli_use_for_comments_write", True)),
        "use_for_comments_read": bool(getattr(cfg.engine, "douyin_open_cli_use_for_comments_read", True)),
        "use_for_transcript": bool(getattr(cfg.engine, "douyin_open_cli_use_for_transcript", True)),
        "use_for_account_works": bool(getattr(cfg.engine, "douyin_open_cli_use_for_account_works", True)),
        "use_for_search": bool(getattr(cfg.engine, "douyin_open_cli_use_for_search", True)),
        "use_for_health": bool(getattr(cfg.engine, "douyin_open_cli_use_for_health", True)),
        "timeout_seconds": int(getattr(cfg.engine, "douyin_open_cli_timeout_seconds", 120) or 120),
        "douyin_publish_mode": str(getattr(cfg.engine, "douyin_publish_mode", "browser") or "browser"),
        "douyin_write_mode": str(getattr(cfg.engine, "douyin_write_mode", "browser") or "browser"),
        "saved_fields": saved_fields,
    }


def save_douyin_cli_settings(cfg: Config, payload: dict[str, Any] | DouyinOpenCliPatch) -> dict[str, Any]:
    snapshot_douyin_cli_base_config(cfg)
    patch = (
        payload
        if isinstance(payload, DouyinOpenCliPatch)
        else DouyinOpenCliPatch.model_validate(payload)
    )
    raw = patch.model_dump(exclude_unset=True)
    db_updates: dict[str, Any] = {}
    if "binary_path" in raw:
        cleaned = validate_cli_binary_path(raw["binary_path"] or "")
        db_updates["douyin_open_cli_path"] = cleaned
    if "enabled" in raw:
        db_updates["douyin_open_cli_enabled"] = bool(raw["enabled"])
    if "use_for_publish" in raw:
        db_updates["douyin_open_cli_use_for_publish"] = bool(raw["use_for_publish"])
    if "use_for_comments_write" in raw:
        db_updates["douyin_open_cli_use_for_comments_write"] = bool(raw["use_for_comments_write"])
    if "use_for_comments_read" in raw:
        db_updates["douyin_open_cli_use_for_comments_read"] = bool(raw["use_for_comments_read"])
    if "use_for_transcript" in raw:
        db_updates["douyin_open_cli_use_for_transcript"] = bool(raw["use_for_transcript"])
    if "use_for_account_works" in raw:
        db_updates["douyin_open_cli_use_for_account_works"] = bool(raw["use_for_account_works"])
    if "use_for_search" in raw:
        db_updates["douyin_open_cli_use_for_search"] = bool(raw["use_for_search"])
    if "use_for_health" in raw:
        db_updates["douyin_open_cli_use_for_health"] = bool(raw["use_for_health"])
    if "timeout_seconds" in raw:
        db_updates["douyin_open_cli_timeout_seconds"] = int(raw["timeout_seconds"])

    with get_session() as session:
        merged = {**_read_saved_dict(session), **db_updates}
        if db_updates:
            row = session.get(AppSetting, DOUYIN_CLI_SETTINGS_KEY)
            if row is None:
                row = AppSetting(key=DOUYIN_CLI_SETTINGS_KEY)
            row.value = json.dumps(merged, ensure_ascii=False, allow_nan=False)
            session.add(row)
            session.commit()

    for key, val in db_updates.items():
        setattr(cfg.engine, key, val)

    engine_patch: dict[str, Any] = {}
    if "douyin_publish_mode" in raw:
        engine_patch["douyin_publish_mode"] = raw["douyin_publish_mode"]
    if "douyin_write_mode" in raw:
        engine_patch["douyin_write_mode"] = raw["douyin_write_mode"]
    if engine_patch:
        save_engine_settings(cfg, engine_patch)

    return export_douyin_cli_settings(cfg, saved_fields=sorted(merged))


def reset_douyin_cli_settings(cfg: Config) -> dict[str, Any]:
    base = snapshot_douyin_cli_base_config(cfg)
    with get_session() as session:
        row = session.get(AppSetting, DOUYIN_CLI_SETTINGS_KEY)
        if row is not None:
            session.delete(row)
            session.commit()
    for key in _PERSISTED_FIELDS:
        if key in base:
            setattr(cfg.engine, key, base[key])
    return export_douyin_cli_settings(cfg, saved_fields=[])


def load_persisted_douyin_cli_settings(cfg: Config) -> dict[str, Any]:
    snapshot_douyin_cli_base_config(cfg)
    with get_session() as session:
        saved = _read_saved_dict(session)
    for key, val in saved.items():
        setattr(cfg.engine, key, val)
    return saved
