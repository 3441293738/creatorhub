"""平台账号列表、环境指纹配置、浏览器后端切换、资料刷新与删号生命周期接口。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import asyncio
import hashlib
import json
import logging
import os
import shutil
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import select

from app import runtime as app_runtime
from app.account_lifecycle import active_account_task, retire_account_tasks
from app.browser.backends import ACCOUNT_BROWSER_BACKENDS, LOCAL_BACKEND, fingerprint_seed_u32
from app.browser.identity import resolve_effective_fingerprint_traits
from app.browser.ip_fingerprint import derive_ip_fingerprint
from app.db import get_session
from app.logging_setup import sanitize_log_text
from app.models import AccountRiskState, AccountWork, DouyinAccount, FollowEdge, MonitorTarget
from app.platforms.douyin.open_cli import cleanup_account_cli_auth, read_account_cli_meta
from app.progress_hub import progress_hub
from app.risk import OperationKind, RiskController
from app.services import account_profiles as account_profiles_service
from app.services import browser_runtimes as browser_runtimes_service
from app.services import login_flows as login_flows_service
from app.services import login_sessions as login_sessions_service
from app.services import proxies as proxies_service
from app.services.session_keepalive import inspect_session_expiry
from app.services.task_rules import has_collection_session, has_monitor_session, has_publish_session
from app.transport_matrix import resolve_transport

router = APIRouter()
_log = logging.getLogger("creatorhub.accounts")


def _parse_account_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        items = json.loads(raw)
        if isinstance(items, list):
            return [str(x).strip() for x in items if str(x).strip()][:12]
    except Exception:
        pass
    return [x.strip() for x in str(raw).split(",") if x.strip()][:12]


def _clean_account_tags(items: list[str] | str | None) -> list[str]:
    if items is None:
        return []
    raw_list = items if isinstance(items, list) else str(items).replace("，", ",").split(",")
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_list:
        val = str(item or "").strip()[:24]
        key = val.lower()
        if not val or key in seen:
            continue
        seen.add(key)
        out.append(val)
        if len(out) >= 12:
            break
    return out


class AccountMetaUpdateIn(BaseModel):
    alias: str | None = None
    group_name: str | None = None
    tags: list[str] | str | None = None
    account_role: str | None = None
    pinned: bool | None = None
    sort_order: int | None = None


@router.put("/api/accounts/{account_id}/meta")
async def update_account_meta(account_id: int, body: AccountMetaUpdateIn):
    """更新单个账号的矩阵分组、备注别名、标签、角色定位与置顶状态。"""
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        if body.alias is not None:
            acc.alias = str(body.alias).strip()[:60]
        if body.group_name is not None:
            acc.group_name = str(body.group_name).strip()[:40]
        if body.tags is not None:
            acc.tags = json.dumps(_clean_account_tags(body.tags), ensure_ascii=False)
        if body.account_role is not None:
            role = str(body.account_role).strip().lower()
            if role not in {"publish", "crawler", "hybrid"}:
                raise HTTPException(400, "账号角色须为 publish、crawler 或 hybrid")
            acc.account_role = role
        if body.pinned is not None:
            acc.pinned = bool(body.pinned)
        if body.sort_order is not None:
            acc.sort_order = int(body.sort_order)
        s.add(acc)
        s.commit()
        s.refresh(acc)
        return {
            "ok": True,
            "id": acc.id,
            "alias": acc.alias,
            "group_name": acc.group_name,
            "tags": _parse_account_tags(acc.tags),
            "account_role": acc.account_role or "hybrid",
            "pinned": bool(acc.pinned),
            "sort_order": int(acc.sort_order or 0),
        }


@router.get("/api/accounts")
async def list_accounts(platform: str | None = None):
    from app.browser.manager import normalize_proxy
    from app.profiles import inspect_account_proxy_risk

    risk_controller = app_runtime.engine.risk if app_runtime.engine else RiskController(app_runtime.cfg)
    with get_session() as s:
        all_accounts = s.exec(select(DouyinAccount)).all()
        profile_keys: dict[int, str] = {}
        profile_counts: dict[str, int] = {}
        same_pf_proxy_counts: dict[tuple[str, str], int] = {}
        same_pf_exit_counts: dict[tuple[str, str], int] = {}
        total_proxy_counts: dict[str, int] = {}
        for account in all_accounts:
            np = normalize_proxy(account.proxy) if account.proxy else ""
            if np:
                total_proxy_counts[np] = total_proxy_counts.get(np, 0) + 1
                same_pf_proxy_counts[(account.platform, np)] = same_pf_proxy_counts.get((account.platform, np), 0) + 1
            ex_ip = str(account.exit_ip or "").strip()
            if ex_ip:
                same_pf_exit_counts[(account.platform, ex_ip)] = same_pf_exit_counts.get((account.platform, ex_ip), 0) + 1
            if not account.id or not account.profile_dir:
                continue
            normalized = os.path.normcase(str(
                Path(account.profile_dir).expanduser().resolve()))
            profile_keys[account.id] = normalized
            profile_counts[normalized] = profile_counts.get(normalized, 0) + 1
        q = select(DouyinAccount)
        if platform and platform != "all":
            q = q.where(DouyinAccount.platform == platform)
        accs = sorted(
            s.exec(q).all(),
            key=lambda item: (not bool(item.pinned), int(item.sort_order or 0), item.id or 0),
        )
        acc_ids = [a.id for a in accs if a.id is not None]
        fan_counts: dict[int, int] = {}
        following_counts: dict[int, int] = {}
        work_counts: dict[int, int] = {}
        if acc_ids:
            for aid, direction, cnt in s.exec(
                select(FollowEdge.account_id, FollowEdge.direction, func.count(FollowEdge.id))
                .where(FollowEdge.account_id.in_(acc_ids))
                .group_by(FollowEdge.account_id, FollowEdge.direction)
            ).all():
                if direction == "fan":
                    fan_counts[int(aid)] = int(cnt or 0)
                elif direction == "following":
                    following_counts[int(aid)] = int(cnt or 0)
            for aid, cnt in s.exec(
                select(AccountWork.account_id, func.count(AccountWork.id))
                .where(AccountWork.account_id.in_(acc_ids))
                .group_by(AccountWork.account_id)
            ).all():
                work_counts[int(aid)] = int(cnt or 0)
        data_dir = Path(app_runtime.cfg.db_path).expanduser().resolve().parent
        out = []
        for a in accs:
            cli_meta = read_account_cli_meta(data_dir, a.id) if (a.platform == "douyin" and a.id) else {}
            profile_key = profile_keys.get(a.id or 0, "")
            risk_state = s.get(AccountRiskState, a.id) if a.id else None
            next_write_at = risk_controller.next_write_at(a.id) if a.id else None
            used = len(s.exec(select(MonitorTarget.id)
                              .where(MonitorTarget.account_id == a.id)).all())
            environment = None
            environment_check = None
            if app_runtime.browser is not None:
                try:
                    account_identity = app_runtime.browser.identity_for(a)
                    environment = app_runtime.browser.environment_snapshot(
                        account_identity, headless=False)
                    check_status = getattr(
                        app_runtime.browser, "environment_check_status", None)
                    if callable(check_status):
                        environment_check = check_status(account_identity)
                except Exception:
                    environment = None
                    environment_check = None
            has_creator = has_publish_session(a)
            has_read_login = has_collection_session(a)
            out.append({
                "id": a.id, "platform": a.platform, "nickname": a.nickname, "status": a.status,
                "login_revision": a.login_revision,
                "alias": a.alias or "",
                "group_name": a.group_name or "",
                "tags": _parse_account_tags(a.tags),
                "account_role": a.account_role or "hybrid",
                "pinned": bool(a.pinned),
                "sort_order": int(a.sort_order or 0),
                "sec_uid": a.sec_uid, "douyin_id": a.douyin_id, "avatar": a.avatar,
                "follower_count": int(a.follower_count or 0) or fan_counts.get(a.id or 0, 0),
                "following_count": int(a.following_count or 0) or following_counts.get(a.id or 0, 0),
                "aweme_count": max(int(a.aweme_count or 0), work_counts.get(a.id or 0, 0)),
                "total_favorited": a.total_favorited,
                "gender": a.gender,
                "has_creator": has_creator,
                "has_read_login": has_read_login,
                "has_publish_session": has_creator,
                "has_monitor_session": has_monitor_session(a),
                "open_cli_authorized": bool(cli_meta.get("logged_in")),
                "open_cli_open_id": str(cli_meta.get("open_id") or ""),
                "open_cli_capabilities": dict(cli_meta.get("capabilities") or {}),
                "kind": "creator" if has_creator else "fetch",
                "has_storage": has_read_login,
                "login_type": "cookie" if a.cookie else "scan",
                "monitor_count": used,
                # 风控隔离画像与非阻断风险提醒
                "proxy_id": a.proxy_id,
                "require_proxy": False,
                "proxy": proxies_service._mask_proxy(a.proxy),
                "proxy_status": a.proxy_status,
                "has_proxy": bool(a.proxy),
                "shared_proxy": bool(
                    (a.proxy and same_pf_proxy_counts.get((a.platform, normalize_proxy(a.proxy)), 0) > 1)
                    or (a.exit_ip and same_pf_exit_counts.get((a.platform, str(a.exit_ip).strip()), 0) > 1)
                ),
                "shared_proxy_count": max(
                    same_pf_proxy_counts.get((a.platform, normalize_proxy(a.proxy)), 0) if a.proxy else 0,
                    same_pf_exit_counts.get((a.platform, str(a.exit_ip).strip()), 0) if a.exit_ip else 0,
                ),
                "cross_platform_shared_proxy": bool(
                    a.proxy
                    and total_proxy_counts.get(normalize_proxy(a.proxy), 0) > 1
                    and same_pf_proxy_counts.get((a.platform, normalize_proxy(a.proxy)), 0) <= 1
                ),
                "proxy_warnings": (
                    []
                    if str(a.browser_backend or "").strip().lower() == "adspower"
                    else inspect_account_proxy_risk(
                        s,
                        platform=a.platform,
                        proxy_url=a.proxy or "",
                        exclude_account_id=a.id,
                        candidate_exit_ip=a.exit_ip or "",
                    )
                ),
                "exit_ip": a.exit_ip,
                "exit_country": a.exit_country,
                "exit_asn": a.exit_asn,
                "exit_timezone": a.exit_timezone,
                "exit_checked_at": (a.exit_checked_at.isoformat()
                                    if a.exit_checked_at else None),
                "write_paused_until": (a.write_paused_until.isoformat()
                                        if a.write_paused_until else None),
                "write_pause_reason": a.write_pause_reason,
                "identity_mode": a.identity_mode,
                "browser_backend": a.browser_backend,
                "browser_runtime_id": a.browser_runtime_id,
                "external_profile_id": a.external_profile_id or "",
                "external_profile_name": a.external_profile_name or "",
                "fingerprint_id": (a.fp_seed or "")[:12],
                "fingerprint_ip": a.fp_source_ip,
                "fingerprint_country": a.fp_country,
                "fingerprint_region": a.fp_region,
                "fingerprint_city": a.fp_city,
                "fingerprint_timezone": a.timezone_id,
                "fingerprint_locale": a.locale,
                "fingerprint_generated_at": (
                    a.fp_generated_at.isoformat() if a.fp_generated_at else None),
                "fingerprint_ip_matches_exit": bool(
                    a.fp_source_ip and a.exit_ip and a.fp_source_ip == a.exit_ip),
                "risk_level": risk_state.risk_level if risk_state else 0,
                "risk_cooldown_until": (
                    risk_state.cooldown_until.isoformat()
                    if risk_state and risk_state.cooldown_until else None),
                "risk_signal": risk_state.last_risk_reason if risk_state else "",
                "next_write_at": (next_write_at.isoformat()
                                  if next_write_at else None),
                "ua": a.ua,
                "profile_dir": a.profile_dir,
                "profile_isolated": bool(
                    profile_key and profile_counts.get(profile_key) == 1),
                "profile_isolation_id": (
                    hashlib.sha256(profile_key.encode("utf-8")).hexdigest()[:10]
                    if profile_key else ""),
                "environment": environment,
                "environment_check": environment_check,
                "last_active_at": (a.last_active_at.isoformat() if a.last_active_at else None),
                "last_keepalive_at": (a.last_keepalive_at.isoformat() if a.last_keepalive_at else None),
                "last_cookie_refresh_at": (
                    a.last_cookie_refresh_at.isoformat() if a.last_cookie_refresh_at else None),
                "keepalive_note": a.keepalive_note or "",
                "session_health": inspect_session_expiry(
                    a.platform, a.storage_state, a.creator_storage_state),
                "created_at": a.created_at.isoformat() if a.created_at else None,
            })
        return out


@router.get("/api/accounts/{account_id}/environment")
async def account_browser_environment(account_id: int):
    """Return redacted browser-backend diagnostics for one account."""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        identity = app_runtime.browser.identity_for(account)
    return app_runtime.browser.environment_snapshot(identity, headless=False)


def _account_fingerprint_payload(account: DouyinAccount) -> dict:
    effective_traits = {}
    effective_ua = account.ua or ""
    compat_auto_disabled: list[str] = []
    compat_note = ""
    compat_warnings: list[str] = []
    if app_runtime.browser is not None:
        try:
            ident = app_runtime.browser.identity_for(account)
            effective_traits = resolve_effective_fingerprint_traits(ident)
            effective_ua = app_runtime.browser.direct_request_user_agent(ident)
            snap = app_runtime.browser.environment_snapshot(ident, headless=False)
            compat_auto_disabled = list(
                snap.get("compat_auto_disable_spoofing") or [])
            compat_note = str(snap.get("compat_note") or "")
            compat_warnings = list(snap.get("compat_warnings") or [])
        except Exception:
            effective_traits = {}
    user_disabled = [
        value for value in account.fp_disable_spoofing.split(",") if value
    ]
    effective_disabled = list(dict.fromkeys([*user_disabled, *compat_auto_disabled]))
    return {
        "account_id": account.id,
        "fingerprint_id": (account.fp_seed or "")[:12],
        "seed": account.fp_seed,
        "engine_seed": fingerprint_seed_u32(account.fp_seed),
        "source_ip": account.fp_source_ip,
        "country": account.fp_country,
        "region": account.fp_region,
        "city": account.fp_city,
        "timezone": account.timezone_id,
        "locale": account.locale,
        "accept_languages": account.fp_accept_languages,
        "viewport": f"{account.viewport_w}x{account.viewport_h}",
        "viewport_w": account.viewport_w,
        "viewport_h": account.viewport_h,
        "geo": ({"latitude": account.geo_lat, "longitude": account.geo_lon}
                if account.geo_lat or account.geo_lon else None),
        "geo_lat": account.geo_lat,
        "geo_lon": account.geo_lon,
        "platform": account.fp_platform,
        "platform_version": account.fp_platform_version,
        "brand": account.fp_brand,
        "brand_version": account.fp_brand_version,
        "hardware_concurrency": account.fp_hardware_concurrency,
        "effective_platform": effective_traits.get("platform", account.fp_platform),
        "effective_platform_version": effective_traits.get(
            "platform_version", account.fp_platform_version),
        "effective_brand": effective_traits.get("brand", account.fp_brand),
        "effective_hardware_concurrency": effective_traits.get(
            "hardware_concurrency", account.fp_hardware_concurrency),
        "effective_ua": effective_ua,
        "gpu_vendor": account.fp_gpu_vendor,
        "gpu_renderer": account.fp_gpu_renderer,
        "disable_spoofing": user_disabled,
        "effective_disable_spoofing": effective_disabled,
        "compat_auto_disable_spoofing": compat_auto_disabled,
        "compat_note": compat_note,
        "compat_warnings": compat_warnings,
        "language_mode": account.fp_language_mode,
        "timezone_mode": account.fp_timezone_mode,
        "viewport_mode": account.fp_viewport_mode,
        "location_mode": account.fp_location_mode,
        "geolocation_permission": account.fp_geolocation_permission,
        "webrtc_mode": account.fp_webrtc_mode,
        "extra_args": account.fp_extra_args,
        "actual_ua": effective_ua or account.ua,
        "generated_at": (account.fp_generated_at.isoformat()
                         if account.fp_generated_at else None),
        "browser_backend": account.browser_backend,
        "browser_runtime_id": account.browser_runtime_id,
        "external_profile_id": account.external_profile_id or "",
        "external_profile_name": account.external_profile_name or "",
        "exit_ip": account.exit_ip,
        "ip_matches_exit": bool(
            account.fp_source_ip and account.exit_ip
            and account.fp_source_ip == account.exit_ip),
    }


@router.get("/api/accounts/{account_id}/fingerprint")
async def account_fingerprint(account_id: int):
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        return _account_fingerprint_payload(account)


@router.put("/api/accounts/{account_id}/fingerprint")
async def update_account_fingerprint(
        account_id: int, body: proxies_service.AccountFingerprintUpdateIn):
    fields = proxies_service._validate_fingerprint_update(body)
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        for name, value in fields.items():
            setattr(account, name, value)
        account.fp_generated_at = datetime.utcnow()
        session.add(account)
        session.commit()
        session.refresh(account)
        payload = _account_fingerprint_payload(account)
    lease = app_runtime.open_browsers.pop(account_id, None)
    if lease is not None:
        try:
            await lease.close()
        except Exception:
            pass
    if app_runtime.browser is not None:
        await app_runtime.browser.close_context(account_id)
    return {"ok": True, "fingerprint": payload}


@router.post("/api/accounts/{account_id}/fingerprint/from-ip")
async def generate_account_fingerprint_from_ip(account_id: int):
    """Probe the current egress and persist a stable, locality-aligned device."""
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        proxy = account.proxy or ""
        fallback = {
            "ip": account.exit_ip,
            "country": account.exit_country or account.fp_country,
            "region": account.fp_region,
            "city": account.fp_city,
            "timezone": account.exit_timezone or account.timezone_id,
            "lat": account.geo_lat,
            "lon": account.geo_lon,
        }

    geo = await proxies_service._proxy_geo(proxy)
    if not geo or not geo.get("ip"):
        geo = fallback if fallback.get("ip") else None
    if not geo:
        raise HTTPException(400, "未取得当前出口 IP，请先确认代理可用后重试")

    try:
        fields = derive_ip_fingerprint(
            account_id,
            geo.get("ip", ""),
            country=geo.get("country", ""),
            region=geo.get("region", ""),
            city=geo.get("city", ""),
            timezone_id=geo.get("timezone", ""),
            latitude=geo.get("lat") or 0.0,
            longitude=geo.get("lon") or 0.0,
            fallback_timezone=fallback.get("timezone") or "Asia/Shanghai",
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        account.fp_seed = fields["fp_seed"]
        account.fp_source_ip = fields["source_ip"]
        account.fp_country = fields["country"]
        account.fp_region = fields["region"]
        account.fp_city = fields["city"]
        account.fp_generated_at = datetime.utcnow()
        account.timezone_id = fields["timezone_id"]
        account.locale = fields["locale"]
        account.viewport_w = fields["viewport_w"]
        account.viewport_h = fields["viewport_h"]
        account.geo_lat = fields["geo_lat"]
        account.geo_lon = fields["geo_lon"]
        # “按 IP 自动生成”同时恢复内核的种子派生值；之后仍可在编辑器逐项覆盖。
        account.fp_platform = ""
        account.fp_platform_version = ""
        account.fp_brand = ""
        account.fp_brand_version = ""
        account.fp_hardware_concurrency = 0
        account.fp_gpu_vendor = ""
        account.fp_gpu_renderer = ""
        account.fp_accept_languages = ""
        account.fp_disable_spoofing = ""
        account.fp_language_mode = "auto"
        account.fp_timezone_mode = "auto"
        account.fp_viewport_mode = "auto"
        account.fp_location_mode = "auto"
        account.fp_geolocation_permission = "allow"
        account.fp_webrtc_mode = "conceal"
        account.fp_extra_args = ""
        session.add(account)
        session.commit()
        session.refresh(account)
        payload = _account_fingerprint_payload(account)

    # A running context was created with the old engine seed/timezone.  Release
    # both user-opened and background contexts before returning the new device.
    lease = app_runtime.open_browsers.pop(account_id, None)
    if lease is not None:
        try:
            await lease.close()
        except Exception:
            pass
    if app_runtime.browser is not None:
        await app_runtime.browser.close_context(account_id)
    return {"ok": True, "fingerprint": payload}


class AccountBrowserBackendIn(BaseModel):
    browser_backend: str
    browser_runtime_id: str = ""
    external_profile_id: str = ""
    external_profile_name: str = ""


@router.put("/api/accounts/{account_id}/browser-backend")
async def set_account_browser_backend(
        account_id: int, body: AccountBrowserBackendIn):
    """Select an account runtime and close any context using the old one."""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    requested = str(body.browser_backend or "").strip().lower()
    runtime_id = str(body.browser_runtime_id or "").strip()
    external_profile_id = str(body.external_profile_id or "").strip()
    external_profile_name = str(body.external_profile_name or "").strip()[:120]
    if requested not in ACCOUNT_BROWSER_BACKENDS:
        raise HTTPException(400, "浏览器后端取值无效")
    if requested == "adspower" and not external_profile_id:
        raise HTTPException(400, "切换至 AdsPower 时必须选择或填写一个 AdsPower 环境 ID")
    status = browser_runtimes_service._browser_backend_status(requested, runtime_id)
    if not status["available"]:
        raise HTTPException(
            400, f"浏览器后端不可用:{status['detail']}")

    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        if requested == "adspower":
            conflict = session.exec(
                select(DouyinAccount).where(
                    DouyinAccount.id != account_id,
                    DouyinAccount.platform == account.platform,
                    DouyinAccount.browser_backend == "adspower",
                    DouyinAccount.external_profile_id == external_profile_id,
                )
            ).first()
            if conflict is not None:
                raise HTTPException(
                    409,
                    f"AdsPower 环境 {external_profile_name or external_profile_id} 已绑定给同平台账号「{conflict.nickname or conflict.id}」，请为每个同平台账号使用独立环境防关联",
                )

    # A user-held headed context owns the same profile and must be released
    # before switching its runtime executable.
    lease = app_runtime.open_browsers.pop(account_id, None)
    if lease is not None:
        try:
            await lease.close()
        except Exception:
            pass

    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:  # pragma: no cover - guarded above; handles races
            raise HTTPException(404, "账号不存在")
        account.browser_backend = requested
        account.browser_runtime_id = (
            runtime_id if requested == "fingerprint_chromium" else "")
        account.external_profile_id = (
            external_profile_id if requested == "adspower" else "")
        account.external_profile_name = (
            external_profile_name if requested == "adspower" else "")
        session.add(account)
        session.commit()
        session.refresh(account)
        identity = app_runtime.browser.identity_for(account)

    await app_runtime.browser.close_context(account_id)
    environment = app_runtime.browser.environment_snapshot(identity, headless=False)
    return {
        "ok": True,
        "browser_backend": requested,
        "browser_runtime_id": identity.browser_runtime_id,
        "external_profile_id": identity.external_profile_id,
        "external_profile_name": identity.external_profile_name,
        "effective_backend": status["name"],
        "environment": environment,
    }


@router.delete("/api/accounts/{account_id}")
async def del_account(account_id: int):
    pdir = ""
    shared_profile = False
    runtime_cleanup_error = ""
    counts = {"canceled_tasks": 0, "disabled_rules": 0, "disabled_monitors": 0}
    if any(state.get("account_id") == account_id
           and state.get("status") in login_sessions_service._ACTIVE_LOGIN_STATUSES
           for state in app_runtime.login_tasks.values()):
        raise HTTPException(409, "该账号正在登录，请先完成或关闭登录窗口")
    lock_for = getattr(app_runtime.browser, "lock_for", None)
    lock = lock_for(f"acc:{account_id}") if callable(lock_for) else asyncio.Lock()
    if lock.locked():
        raise HTTPException(409, "该账号有操作正在执行，请等待完成后删除")
    async with lock:
        with get_session() as s:
            acc = s.get(DouyinAccount, account_id)
            if acc:
                active = active_account_task(s, account_id)
                if active:
                    raise HTTPException(409, active)
                pdir = acc.profile_dir or ""
                if pdir:
                    key = os.path.normcase(str(Path(pdir).expanduser().resolve()))
                    shared_profile = any(
                        other.profile_dir and os.path.normcase(str(
                            Path(other.profile_dir).expanduser().resolve())) == key
                        for other in s.exec(select(DouyinAccount).where(
                            DouyinAccount.id != account_id)).all())
                counts = retire_account_tasks(s, account_id)
                risk_state = s.get(AccountRiskState, account_id)
                if risk_state:
                    s.delete(risk_state)
                # Keep task/content history and RiskEvent audit records. The
                # independent ID reservation prevents reassignment to new users.
                s.delete(acc)
                s.commit()
        progress_hub.remove_by_account(account_id)
        for manager in (getattr(app_runtime.engine, "dm_automation", None), app_runtime.im_receiver):
            stop_account = getattr(manager, "stop_account", None)
            if callable(stop_account):
                try:
                    await stop_account(account_id)
                except Exception:
                    runtime_cleanup_error = "账号已删除；后台监听清理失败，已保留 Profile，请重启服务后清理"
        await browser_runtimes_service._close_runtime_accounts([account_id])
    # 删号同时清理其持久 profile(释放磁盘);代理回到池里(占用计数自然下降)
    profile_removed = False
    profile_cleanup_error = runtime_cleanup_error
    if pdir:
        root = Path(app_runtime.cfg.engine.profiles_dir).expanduser().resolve()
        candidate = Path(pdir).expanduser().resolve()
        try:
            candidate.relative_to(root)
            managed = candidate != root
        except ValueError:
            managed = False
        if runtime_cleanup_error:
            pass
        elif shared_profile:
            profile_cleanup_error = "其他账号仍使用此 Profile，已保留目录"
        elif managed:
            try:
                if candidate.exists():
                    shutil.rmtree(candidate)
                profile_removed = True
            except OSError as exc:
                profile_cleanup_error = str(exc)[:240]
        else:
            profile_cleanup_error = "Profile 不在受管目录内，已跳过磁盘清理"
    # 删号同时清理其抖音官方 CLI 独占凭据目录
    try:
        cleanup_account_cli_auth(Path(app_runtime.cfg.db_path).expanduser().resolve().parent, account_id)
    except Exception:
        pass
    return {
        "ok": True,
        "profile_removed": profile_removed,
        "profile_cleanup_error": profile_cleanup_error,
        **counts,
    }


_BG_ACCOUNT_REFRESHES: set[int] = set()


@router.post("/api/accounts/{account_id}/refresh-profile")
async def refresh_account_profile(account_id: int, async_mode: bool = False):
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        acc_label = str(acc.nickname or acc.douyin_id or f"账号 #{account_id}")
        state = acc.storage_state or acc.creator_storage_state
        login_revision = acc.login_revision
        platform = acc.platform
        creator_state = acc.creator_storage_state or ""
        profile_transport = (resolve_transport(
            app_runtime.cfg, "douyin", "account_profile", acc)
            if platform == "douyin" else None)
    if (await login_sessions_service.has_active_open_browser(account_id)
            and (profile_transport is None or profile_transport["opens_browser"])):
        return {
            "ok": True,
            "skipped": True,
            "reason": "该账号浏览器窗口仍开着，请先关闭窗口再刷新资料",
            "blocked_by": "open_browser",
        }
    if not state:
        raise HTTPException(400, "该账号无浏览器登录态(Cookie 粘贴账号可能不含完整态),无法拉取资料")

    async def _execute_refresh() -> dict:
        async def _refresh_profile():
            return await account_profiles_service._enrich_account_profile(
                account_id, state, detailed=True, expected_revision=login_revision)

        res, outcome = await account_profiles_service._run_account_read(
            account_id, OperationKind.READ_LIGHT,
            f"refresh-profile:{account_id}", _refresh_profile,
            empty_result={"ok": True}, allow_invalid_probe=True)
        if isinstance(outcome, dict):
            return outcome
        if res == "invalid":
            raise HTTPException(400, "登录态已失效,请点「重新登录」")
        if res != "ok":
            raw_detail = sanitize_log_text(str(outcome or "")).strip()
            _log.warning(
                "刷新账号资料失败 account=%s platform=%s res=%s err=%s",
                account_id, platform, res, raw_detail or "unknown",
            )
            short_detail = raw_detail[:240] if raw_detail else "未返回有效账号资料"
            raise HTTPException(
                400,
                f"未能获取账号资料：{short_detail}（详细诊断日志见 logs/app.log）",
            )
        with get_session() as s:
            acc_row = s.get(DouyinAccount, account_id)
            if not acc_row:
                raise HTTPException(404, "账号不存在")
            has_read_login = bool(acc_row and has_collection_session(acc_row))
            has_creator_login = bool(acc_row and has_publish_session(acc_row))
            return {"ok": True, "nickname": acc_row.nickname, "platform": acc_row.platform,
                    "douyin_id": acc_row.douyin_id, "sec_uid": acc_row.sec_uid,
                    "status": acc_row.status,
                    "login_scope": ("creator" if platform in ("xhs", "rednote", "kuaishou") and creator_state and not has_read_login
                                      else "read"),
                    "has_read_login": has_read_login,
                    "has_creator": has_creator_login,
                    "has_publish_session": has_creator_login,
                    "has_monitor_session": has_monitor_session(acc_row),
                    "last_keepalive_at": (acc_row.last_keepalive_at.isoformat() if acc_row.last_keepalive_at else None),
                    "last_cookie_refresh_at": (
                        acc_row.last_cookie_refresh_at.isoformat() if acc_row.last_cookie_refresh_at else None),
                    "keepalive_note": acc_row.keepalive_note or "",
                    "session_health": inspect_session_expiry(
                        acc_row.platform, acc_row.storage_state, acc_row.creator_storage_state)}

    if not async_mode:
        return await _execute_refresh()

    task_key = f"account_refresh:{account_id}"
    if account_id in _BG_ACCOUNT_REFRESHES:
        return {
            "ok": True,
            "queued": True,
            "async": True,
            "already_running": True,
            "task_key": task_key,
        }
    _BG_ACCOUNT_REFRESHES.add(account_id)
    title = f"刷新账号资料 · {acc_label}"[:120]
    progress_hub.upsert(
        task_key,
        immediate=True,
        category="account_probe",
        title=title,
        platform=str(platform or ""),
        account_id=account_id,
        source_tab="accounts",
        status="running",
        phase="probing",
        phase_label="正在后台校验登录态并拉取账号资料…",
        determinate=False,
        percent=None,
        cancelable=False,
        extra={"account_id": account_id, "kind": "account_refresh"},
    )

    async def _runner():
        try:
            res = await _execute_refresh()
            if res.get("skipped"):
                reason = str(res.get("reason") or "账号当前不可探测")
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="account_probe",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="accounts",
                    status="skipped",
                    phase="deferred",
                    phase_label="刷新已暂缓",
                    error=reason[:400],
                    determinate=False,
                    percent=None,
                    cancelable=False,
                    extra={"account_id": account_id, "kind": "account_refresh", "result": res},
                )
            else:
                nick = str(res.get("nickname") or acc_label)
                progress_hub.upsert(
                    task_key,
                    immediate=True,
                    category="account_probe",
                    title=title,
                    platform=str(platform or ""),
                    account_id=account_id,
                    source_tab="accounts",
                    status="completed",
                    phase="done",
                    phase_label=f"资料已更新 · {nick}",
                    error="",
                    determinate=True,
                    percent=100.0,
                    cancelable=False,
                    extra={"account_id": account_id, "kind": "account_refresh", "result": res},
                )
            progress_hub.emit_event("matrix.account_updated", {"account_id": account_id})
        except asyncio.CancelledError:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="account_probe",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="accounts",
                status="canceled",
                phase="canceled",
                phase_label="已取消",
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"account_id": account_id, "kind": "account_refresh"},
            )
            raise
        except HTTPException as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="account_probe",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="accounts",
                status="failed",
                phase="failed",
                phase_label="资料刷新失败",
                error=str(exc.detail or "资料刷新失败")[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"account_id": account_id, "kind": "account_refresh"},
            )
            progress_hub.emit_event("matrix.account_updated", {"account_id": account_id})
        except Exception as exc:
            progress_hub.upsert(
                task_key,
                immediate=True,
                category="account_probe",
                title=title,
                platform=str(platform or ""),
                account_id=account_id,
                source_tab="accounts",
                status="failed",
                phase="failed",
                phase_label="资料刷新失败",
                error=str(exc)[:400],
                determinate=False,
                percent=None,
                cancelable=False,
                extra={"account_id": account_id, "kind": "account_refresh"},
            )
            progress_hub.emit_event("matrix.account_updated", {"account_id": account_id})
        finally:
            _BG_ACCOUNT_REFRESHES.discard(account_id)

    bg_task = asyncio.create_task(_runner())
    app_runtime._background_tasks.add(bg_task)
    bg_task.add_done_callback(lambda t: app_runtime._background_tasks.discard(t))
    return {"ok": True, "queued": True, "async": True, "task_key": task_key}


class KeepaliveBatchIn(BaseModel):
    platform: str = "all"
    account_ids: list[int] | None = None


@router.post("/api/accounts/keepalive-all")
async def keepalive_all_accounts(body: KeepaliveBatchIn | None = None, platform: str = "all"):
    """将指定平台或全部有效账号加入后台保活队列，按风控错峰节律依次执行续期/同步。"""
    if app_runtime.engine is None:
        raise HTTPException(503, "监控引擎未就绪")
    eff_platform = (body.platform if body and body.platform else platform) or "all"
    account_ids = body.account_ids if body else None
    queued = app_runtime.engine.enqueue_keepalive_accounts(
        platform=eff_platform,
        account_ids=account_ids,
    )
    pending_total = len(getattr(app_runtime.engine, "_pending_account_checks", ()))
    return {
        "ok": True,
        "platform": eff_platform,
        "queued": queued,
        "pending_total": pending_total,
    }


@router.post("/api/accounts/{account_id}/keepalive")
async def keepalive_single_account(account_id: int):
    """立即对单个账号执行一次完整保活检查、官方续期（如 B 站）与最新 Cookie 落库同步。"""
    if app_runtime.engine is None:
        raise HTTPException(503, "监控引擎未就绪")
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        if not (acc.storage_state or acc.creator_storage_state):
            raise HTTPException(400, "该账号缺少持久化登录态，请先扫码登录")
        platform = acc.platform
    if await login_sessions_service.has_active_open_browser(account_id):
        return {
            "ok": True,
            "skipped": True,
            "reason": "该账号浏览器窗口正在人工使用，关闭后将自动保存登录态",
            "blocked_by": "open_browser",
            "platform": platform,
        }
    result = await app_runtime.engine.keepalive_account_now(account_id)
    if result.get("deferred"):
        return {
            "ok": True,
            "skipped": True,
            "reason": str(result.get("reason") or "账号当前繁忙或处于风控冷却期"),
            "next_allowed_at": (
                result["next_allowed_at"].isoformat()
                if hasattr(result.get("next_allowed_at"), "isoformat")
                else result.get("next_allowed_at")
            ),
            "platform": platform,
        }
    return {**result, "account_id": account_id, "platform": platform}


@router.post("/api/accounts/{account_id}/relogin/start")
async def relogin_start(account_id: int, scope: str = "auto"):
    """重新登录:更新原账号的登录态(账号是创作者号则走创作中心)。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        platform = acc.platform
        requested_scope = str(scope or "auto").strip().lower()
        if requested_scope not in {"auto", "read", "creator"}:
            raise HTTPException(400, "登录范围取值无效")
        if platform in ("xhs", "rednote", "kuaishou", "douyin"):
            if requested_scope != "auto":
                is_creator = requested_scope == "creator"
            elif platform == "xhs" and acc.xhs_read_expired != acc.xhs_creator_expired:
                is_creator = acc.xhs_creator_expired
            elif platform in ("xhs", "rednote", "kuaishou"):
                # 小红书、海外小红书与快手主站扫码均可同时支持读取与创作者中心发布，
                # 仅在账号完全没有主站态（纯创作者登录账号）时，auto 才回落到创作者中心登录。
                is_creator = bool(acc.creator_storage_state) and not bool(acc.storage_state)
            else:
                is_creator = bool(acc.creator_storage_state)
        else:
            # 其余平台均为单一会话登录，统一走主登录流程以同步更新 storage_state 与 creator_storage_state。
            is_creator = False

    reused = await login_sessions_service._reuse_or_reject_interactive_login(
        platform, is_creator, account_id)
    if reused is not None:
        reused["login_scope"] = "creator" if is_creator else "read"
        return reused

    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        # 重登会清空旧认证 Cookie；完成扫码校验前账号不应继续显示“正常”。
        # 小红书仅补创作者登录时保留主站 Cookie，若主站仍有效则无需将整个账号置为 invalid；
        # 走主站重登时会清空整个 Context 的 Cookie，因此主站与创作者态一并置为待重登。
        other_scope_available = (
            platform == "xhs" and is_creator and has_collection_session(acc)
        )
        if not other_scope_available:
            acc.status = "invalid"
        if platform == "xhs":
            if is_creator:
                acc.xhs_creator_expired = True
            else:
                acc.xhs_read_expired = True
                acc.xhs_creator_expired = True
        acc.login_revision += 1
        s.add(acc)
        s.commit()
    task_id = uuid.uuid4().hex
    app_runtime.login_tasks[task_id] = login_sessions_service._login_task_state(
        status="opening", platform=platform, creator=is_creator,
        account_id=account_id)
    asyncio.create_task(login_flows_service._run_login(task_id, creator=is_creator, account_id=account_id,
                                   platform=platform))
    return {"task_id": task_id, "status": "opening",
            "login_scope": "creator" if is_creator else "read",
            "hint": "已打开浏览器窗口,请扫码重新登录该账号"}
