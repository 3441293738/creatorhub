"""Allowlisted, persistent runtime settings for the beginner-facing settings UI."""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import Config, EngineConfig
from .db import get_session
from .models import AppSetting


ENGINE_SETTINGS_KEY = "engine.runtime.v1"

# Concurrency semaphores are initialized once at engine startup, so edits to
# these fields persist immediately and take effect on next restart.
RESTART_REQUIRED_FIELDS = frozenset({
    "worker_pool_size",
    "scan_concurrency",
    "active_accounts",
})


class EngineSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    worker_pool_size: int | None = Field(None, ge=1, le=16)
    scan_concurrency: int | None = Field(None, ge=1, le=16)
    collection_concurrency: int | None = Field(None, ge=1, le=8)
    active_accounts: int | None = Field(None, ge=1, le=32)
    max_live_contexts: int | None = Field(None, ge=1, le=32)
    resident_browser_sessions: bool | None = None
    browser_session_idle_seconds: int | None = Field(None, ge=0, le=86400)
    browser_force_headed: bool | None = None

    xhs_read_mode: Literal["hybrid", "browser", "api"] | None = None
    xhs_publish_role_force_browser: bool | None = None
    rednote_read_mode: Literal["browser", "hybrid", "api"] | None = None
    douyin_read_mode: Literal["hybrid", "api", "browser"] | None = None
    tiktok_read_mode: Literal["auto", "native", "browser"] | None = None
    channels_read_mode: Literal["auto", "protocol", "browser"] | None = None
    bilibili_read_mode: Literal["hybrid", "api", "browser"] | None = None
    bilibili_write_mode: Literal["hybrid", "api", "browser"] | None = None
    instagram_read_mode: Literal["hybrid", "api", "browser"] | None = None
    instagram_write_mode: Literal["hybrid", "api", "browser"] | None = None
    twitter_read_mode: Literal["hybrid", "api", "browser"] | None = None
    twitter_publish_role_force_browser: bool | None = None
    twitter_write_mode: Literal["browser"] | None = None
    facebook_read_mode: Literal["hybrid", "api", "browser"] | None = None
    facebook_write_mode: Literal["browser"] | None = None
    youtube_read_mode: Literal["hybrid", "api", "browser"] | None = None
    youtube_write_mode: Literal["browser"] | None = None
    douyin_profile_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_followers_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_dm_sync_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_creator_danmaku_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_publish_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_write_mode: Literal["hybrid", "api", "browser"] | None = None
    douyin_keyword_gap_seconds: float | None = Field(None, ge=0, le=300)
    xhs_keyword_gap_seconds: float | None = Field(None, ge=0, le=300)
    block_media_resources: bool | None = None
    route_download_via_proxy: bool | None = None
    comment_browser_headed: bool | None = None
    monitor_initial_backfill_count: int | None = Field(None, ge=-1, le=1000)
    comment_recent_works: int | None = Field(None, ge=1, le=100)
    comment_recent_days: int | None = Field(None, ge=1, le=365)
    comment_max_scrolls: int | None = Field(None, ge=1, le=30)
    danmaku_recent_works: int | None = Field(None, ge=1, le=100)
    danmaku_recent_days: int | None = Field(None, ge=1, le=365)
    danmaku_max_scrolls: int | None = Field(None, ge=1, le=30)
    request_timeout_seconds: int | None = Field(None, ge=5, le=300)
    download_timeout_seconds: int | None = Field(None, ge=30, le=1800)
    publish_upload_timeout_seconds: int | None = Field(None, ge=120, le=3600)
    xhs_item_gap_seconds: float | None = Field(None, ge=0, le=120)
    xhs_request_jitter: float | None = Field(None, ge=0, le=1)
    xhs_publish_mode: Literal["browser", "api"] | None = None
    rednote_publish_mode: Literal["browser", "api"] | None = None
    xhs_comment_write_mode: Literal["browser", "api", "manual"] | None = None
    xhs_comment_review_before_publish: bool | None = None
    work_health_enabled: bool | None = None
    work_health_interval_seconds: int | None = Field(None, ge=600, le=86400)
    work_health_zero_play_hours: float | None = Field(None, ge=1, le=168)
    work_health_recent_days: int | None = Field(None, ge=1, le=90)
    work_health_stat_snapshots: bool | None = None

    # Additional hot-reloadable values from config.yaml.  Paths, credentials,
    # browser executable selection and other restart-only fields intentionally
    # remain outside this allowlist.
    scan_interval_seconds: int | None = Field(None, ge=1, le=86400)
    idle_keepalive_hours: float | None = Field(None, ge=0, le=168)
    keepalive_cookie_sync_enabled: bool | None = None
    bilibili_auto_cookie_refresh: bool | None = None
    shipinhao_keepalive_interval_seconds: int | None = Field(None, ge=0, le=86400)
    xhs_keepalive_interval_seconds: int | None = Field(None, ge=0, le=86400)
    twitter_keepalive_interval_seconds: int | None = Field(None, ge=0, le=86400)
    keepalive_notify_on_invalid: bool | None = None
    danmaku_probe_step_seconds: float | None = Field(None, ge=0.1, le=60)
    danmaku_max_probe_points: int | None = Field(None, ge=1, le=1000)
    danmaku_max_records_per_scan: int | None = Field(None, ge=0, le=100000)
    danmaku_max_records_total: int | None = Field(None, ge=0, le=1000000)
    xhs_dm_monitor_enabled: bool | None = None
    xhs_dm_poll_interval_seconds: int | None = Field(None, ge=30, le=86400)
    xhs_dm_realtime_enabled: bool | None = None
    xhs_dm_realtime_debounce_seconds: float | None = Field(None, ge=0.3, le=10)
    xhs_dm_fallback_interval_seconds: int | None = Field(None, ge=120, le=86400)
    xhs_dm_max_conversations_per_poll: int | None = Field(None, ge=1, le=10)
    xhs_dm_auto_reply_enabled: bool | None = None
    comment_daily_cap_per_account: int | None = Field(None, ge=0, le=100000)
    comment_min_gap_seconds: int | None = Field(None, ge=0, le=86400)
    comment_hourly_cap_per_account: int | None = Field(None, ge=0, le=10000)
    action_daily_cap_per_account: int | None = Field(None, ge=0, le=100000)
    action_hourly_cap_per_account: int | None = Field(None, ge=0, le=10000)
    action_min_gap_seconds: int | None = Field(None, ge=0, le=86400)
    verify_proxy_region: bool | None = None
    strict_proxy_required: bool | None = None
    forbid_same_platform_shared_proxy: bool | None = None
    quiet_hours_enabled: bool | None = None
    quiet_hours_include_reads: bool | None = None
    quiet_hours_wake_jitter_minutes: int | None = Field(None, ge=0, le=120)
    native_write_gate_enabled: bool | None = None
    native_write_require_system_chrome: bool | None = None
    native_write_require_verified_proxy: bool | None = None
    native_write_proxy_max_age_seconds: int | None = Field(None, ge=0, le=604800)

    @field_validator("*", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        # Missing fields mean "leave unchanged"; explicit null is not a reset.
        if value is None:
            raise ValueError("请填写有效值或使用推荐值")
        return value


def _validated_patch(payload: dict) -> dict:
    return EngineSettingsPatch.model_validate(payload).model_dump(exclude_unset=True)


def _read_patch(session) -> dict:
    row = session.get(AppSetting, ENGINE_SETTINGS_KEY)
    if row is None:
        return {}
    try:
        raw = json.loads(row.value)
        if isinstance(raw, dict):
            for key in ("douyin_publish_mode", "douyin_write_mode"):
                if raw.get(key) == "cli":
                    raw[key] = "browser"
        return _validated_patch(raw)
    except (ValueError, TypeError):
        # A malformed saved blob must not partially change startup state.
        return {}


def _export(cfg: Config, saved: dict) -> dict:
    defaults = EngineConfig()
    fields = EngineSettingsPatch.model_fields
    return {
        "values": {key: getattr(cfg.engine, key) for key in fields},
        "defaults": {key: getattr(defaults, key) for key in fields},
        "saved_fields": sorted(saved),
        "restart_required_fields": sorted(RESTART_REQUIRED_FIELDS),
        "apply_scope": "next_operation",
    }


def export_engine_settings(cfg: Config) -> dict:
    with get_session() as session:
        return _export(cfg, _read_patch(session))


def save_engine_settings(cfg: Config, payload: dict) -> dict:
    """Validate and persist one atomic patch BEFORE changing live config.

    Store only edited fields: config.yaml remains the base configuration for
    everything else. No credentials, paths or browser executable selections are
    accepted by this endpoint.
    """
    patch = _validated_patch(payload)
    if patch:
        with get_session() as session:
            merged = {**_read_patch(session), **patch}
            row = session.get(AppSetting, ENGINE_SETTINGS_KEY)
            if row is None:
                row = AppSetting(key=ENGINE_SETTINGS_KEY)
            row.value = json.dumps(merged, ensure_ascii=False, allow_nan=False)
            session.add(row)
            session.commit()
        for key, value in patch.items():
            setattr(cfg.engine, key, value)
        if "browser_session_idle_seconds" in patch:
            cfg.engine.xhs_cdp_idle_seconds = None
        return _export(cfg, merged)
    return export_engine_settings(cfg)


def load_persisted_engine_settings(cfg: Config) -> bool:
    with get_session() as session:
        patch = _read_patch(session)
    for key, value in patch.items():
        setattr(cfg.engine, key, value)
    if "browser_session_idle_seconds" in patch:
        cfg.engine.xhs_cdp_idle_seconds = None
    return bool(patch)
