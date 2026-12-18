"""指纹浏览器内核管理、自动扫描、启动验证与后端列表接口。"""
from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from app import runtime as app_runtime
from app.adspower_settings import (
    get_adspower_config,
    normalize_adspower_api_url,
    public_adspower_config,
    save_adspower_config,
)
from app.browser.adspower import AdsPowerClient, AdsPowerError, AdsPowerUnavailableError
from app.browser.backends import ADSPOWER_BACKEND
from app.browser.identity import Identity, generate_identity_fields
from app.browser.runtime_catalog import discover_chromium_runtimes, runtime_metadata
from app.browser.storage_state import capture_context_storage_state
from app.db import get_session
from app.models import BrowserRuntime, DouyinAccount
from app.platforms.xhs import parse_self_user as parse_xhs_self_user
from app.profiles import allocate_profile_dir
from app.services import account_profiles as account_profiles_service
from app.services import browser_runtimes as browser_runtimes_service

router = APIRouter()


@router.get("/api/browser-backends")
async def list_browser_backends():
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    return app_runtime.browser.backend_catalog()


def _register_runtime_with_manager(runtime: BrowserRuntime | dict) -> None:
    if app_runtime.browser is None:
        return
    item = (browser_runtimes_service._browser_runtime_dict(runtime)
            if isinstance(runtime, BrowserRuntime) else runtime)
    app_runtime.browser.register_fingerprint_runtime(
        item["runtime_id"], item["executable_path"],
        allow_headless=bool(item.get("allow_headless", False)),
        platform=str(item.get("platform") or "auto"),
        version=str(item.get("version") or ""),
        label=str(item.get("name") or ""),
        enabled=bool(item.get("enabled", True)),
    )


def _upsert_browser_runtime(
        session, item: dict, *, name: str = "",
        platform: str = "auto", allow_headless: bool = False,
        enable_new: bool = True) -> tuple[BrowserRuntime, bool]:
    row = session.exec(select(BrowserRuntime).where(
        BrowserRuntime.runtime_id == item["runtime_id"])).first()
    if row is None:
        norm_target = os.path.normcase(
            str(Path(item["executable_path"]).expanduser().resolve()))
        for candidate in session.exec(select(BrowserRuntime)).all():
            cand_path = os.path.normcase(
                str(Path(candidate.executable_path).expanduser().resolve()))
            if cand_path == norm_target:
                row = candidate
                break
    created = row is None
    old_ver = "" if row is None else str(row.version or "")
    if row is None:
        row = BrowserRuntime(
            runtime_id=item["runtime_id"],
            enabled=enable_new,
            platform=platform,
            allow_headless=allow_headless,
        )
    auto_old_name = f"Fingerprint Chromium {old_ver}" if old_ver else ""
    if str(name or "").strip():
        row.name = str(name).strip()[:120]
    elif not row.name or row.name == auto_old_name:
        row.name = str(item["name"]).strip()[:120]
    row.version = item["version"]
    row.executable_path = item["executable_path"]
    row.file_sha256 = item["file_sha256"]
    row.platform = str(row.platform or platform or "auto")
    row.last_error = ""
    if not row.status:
        row.status = "unknown"
    session.add(row)
    session.commit()
    session.refresh(row)
    return row, created


def _runtime_account_ids(session, runtime_id: str, *, followers: bool = False) -> list[int]:
    rows = session.exec(select(DouyinAccount)).all()
    ids = []
    for account in rows:
        if account.id is None:
            continue
        selected = str(account.browser_runtime_id or "").strip()
        if selected == runtime_id or (followers and not selected):
            effective = (app_runtime.browser.effective_browser_backend(account)
                         if app_runtime.browser is not None else account.browser_backend)
            if effective == "fingerprint_chromium":
                ids.append(account.id)
    return ids


class BrowserRuntimeAddIn(BaseModel):
    executable_path: str
    name: str = ""
    platform: str = "auto"
    allow_headless: bool = False


class BrowserRuntimeScanIn(BaseModel):
    root: str = ""


class BrowserRuntimeUpdateIn(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    allow_headless: bool | None = None


@router.get("/api/browser-runtimes")
async def list_browser_runtimes():
    roots = browser_runtimes_service._browser_runtime_scan_roots()
    with get_session() as session:
        rows = session.exec(select(BrowserRuntime).order_by(
            BrowserRuntime.is_default.desc(), BrowserRuntime.id)).all()
        return {
            "root": roots[0] if roots else "",
            "scan_roots": roots,
            "default_runtime_id": next(
                (row.runtime_id for row in rows if row.is_default), ""),
            "runtimes": [browser_runtimes_service._browser_runtime_dict(row) for row in rows],
        }


@router.post("/api/browser-runtimes")
async def add_browser_runtime(body: BrowserRuntimeAddIn):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    platform = str(body.platform or "auto").strip().lower()
    if platform not in {"auto", "windows", "linux", "macos"}:
        raise HTTPException(400, "内核平台取值无效")
    try:
        item = runtime_metadata(body.executable_path)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    with get_session() as session:
        row, created = _upsert_browser_runtime(
            session, item, name=body.name, platform=platform,
            allow_headless=body.allow_headless)
        rows = session.exec(select(BrowserRuntime)).all()
        if not any(candidate.is_default for candidate in rows):
            row.is_default = True
            session.add(row)
            session.commit()
            session.refresh(row)
        payload = browser_runtimes_service._browser_runtime_dict(row)
    _register_runtime_with_manager(payload)
    if payload["is_default"]:
        app_runtime.browser.set_default_fingerprint_runtime(payload["runtime_id"])
    return {"ok": True, "created": created, "runtime": payload}


@router.post("/api/browser-runtimes/scan")
async def scan_browser_runtimes(body: BrowserRuntimeScanIn | None = None):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    requested_root = str(body.root if body else "").strip()
    roots = ([str(Path(requested_root).expanduser().resolve())]
             if requested_root else browser_runtimes_service._browser_runtime_scan_roots())
    if not roots:
        raise HTTPException(400, "请先配置内核目录或输入扫描目录")
    discovered_by_id: dict[str, dict] = {}
    errors = []
    for root in roots:
        try:
            for item in discover_chromium_runtimes(root):
                discovered_by_id[item["runtime_id"]] = item
        except (OSError, ValueError) as exc:
            errors.append(f"{root}: {exc}")
    if requested_root and errors:
        raise HTTPException(400, errors[0])
    discovered = list(discovered_by_id.values())
    payloads = []
    touched_ids: list[str] = []
    created_count = 0
    with get_session() as session:
        for item in discovered:
            row, created = _upsert_browser_runtime(
                session, item,
                platform=app_runtime.cfg.engine.fingerprint_chromium_platform,
                allow_headless=app_runtime.cfg.engine.fingerprint_chromium_allow_headless)
            payloads.append(browser_runtimes_service._browser_runtime_dict(row))
            touched_ids.append(row.runtime_id)
            created_count += int(created)
        rows = session.exec(select(BrowserRuntime).order_by(BrowserRuntime.id)).all()
        if rows and not any(row.is_default and row.enabled for row in rows):
            default = next((row for row in rows if row.enabled), None)
            if default is not None:
                for row in rows:
                    row.is_default = row.id == default.id
                    session.add(row)
                session.commit()
                payloads = [browser_runtimes_service._browser_runtime_dict(row) for row in session.exec(
                    select(BrowserRuntime).where(
                        BrowserRuntime.runtime_id.in_(touched_ids))).all()]
        default_id = next(
            (row.runtime_id for row in session.exec(select(BrowserRuntime)).all()
             if row.is_default and row.enabled), "")
    for payload in payloads:
        _register_runtime_with_manager(payload)
    if default_id:
        app_runtime.browser.set_default_fingerprint_runtime(default_id)
    return {
        "ok": True, "root": roots[0], "roots": roots,
        "found": len(discovered), "created": created_count,
        "runtimes": payloads, "errors": errors,
    }


@router.put("/api/browser-runtimes/{runtime_id}")
async def update_browser_runtime(runtime_id: str, body: BrowserRuntimeUpdateIn):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    old_default = ""
    close_ids: list[int] = []
    with get_session() as session:
        row = session.exec(select(BrowserRuntime).where(
            BrowserRuntime.runtime_id == runtime_id)).first()
        if row is None:
            raise HTTPException(404, "内核运行时不存在")
        old_default = next((candidate.runtime_id for candidate in session.exec(
            select(BrowserRuntime)).all() if candidate.is_default), "")
        if body.name is not None:
            row.name = str(body.name or "").strip()[:120] or row.name
        if body.allow_headless is not None:
            row.allow_headless = bool(body.allow_headless)
        if body.enabled is not None:
            row.enabled = bool(body.enabled)
        if body.is_default:
            row.enabled = True
            for candidate in session.exec(select(BrowserRuntime)).all():
                candidate.is_default = candidate.runtime_id == runtime_id
                session.add(candidate)
        elif not row.enabled and row.is_default:
            replacement = session.exec(select(BrowserRuntime).where(
                BrowserRuntime.runtime_id != runtime_id,
                BrowserRuntime.enabled == True).order_by(  # noqa: E712
                    BrowserRuntime.id)).first()
            row.is_default = False
            if replacement is not None:
                replacement.is_default = True
                session.add(replacement)
        session.add(row)
        session.commit()
        rows = session.exec(select(BrowserRuntime)).all()
        payload = browser_runtimes_service._browser_runtime_dict(session.exec(select(BrowserRuntime).where(
            BrowserRuntime.runtime_id == runtime_id)).first())
        default_id = next(
            (candidate.runtime_id for candidate in rows
             if candidate.is_default and candidate.enabled), "")
        close_ids = _runtime_account_ids(
            session, runtime_id,
            followers=(old_default == runtime_id or default_id == runtime_id))
    _register_runtime_with_manager(payload)
    if default_id:
        app_runtime.browser.set_default_fingerprint_runtime(default_id)
    elif app_runtime.browser.default_fingerprint_runtime_id == runtime_id:
        app_runtime.browser.clear_default_fingerprint_runtime()
    await browser_runtimes_service._close_runtime_accounts(close_ids)
    return {"ok": True, "runtime": payload,
            "default_runtime_id": default_id}


@router.post("/api/browser-runtimes/{runtime_id}/test")
async def test_browser_runtime(runtime_id: str):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    with get_session() as session:
        row = session.exec(select(BrowserRuntime).where(
            BrowserRuntime.runtime_id == runtime_id)).first()
        if row is None:
            raise HTTPException(404, "内核运行时不存在")
        payload = browser_runtimes_service._browser_runtime_dict(row)
    _register_runtime_with_manager(payload)
    checked_at = datetime.utcnow()
    try:
        result = await app_runtime.browser.probe_fingerprint_runtime(
            runtime_id, Path(app_runtime.cfg.engine.profiles_dir) / "_runtime_probes")
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"[:500]
        with get_session() as session:
            row = session.exec(select(BrowserRuntime).where(
                BrowserRuntime.runtime_id == runtime_id)).first()
            if row is not None:
                row.status = "bad"
                row.last_error = detail
                row.last_checked_at = checked_at
                session.add(row)
                session.commit()
        raise HTTPException(400, detail) from exc
    with get_session() as session:
        row = session.exec(select(BrowserRuntime).where(
            BrowserRuntime.runtime_id == runtime_id)).first()
        if row is not None:
            row.status = "ok"
            row.last_error = ""
            row.last_checked_at = checked_at
            session.add(row)
            session.commit()
    return result


@router.delete("/api/browser-runtimes/{runtime_id}")
async def delete_browser_runtime(runtime_id: str):
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    with get_session() as session:
        row = session.exec(select(BrowserRuntime).where(
            BrowserRuntime.runtime_id == runtime_id)).first()
        if row is None:
            raise HTTPException(404, "内核运行时不存在")
        bound = session.exec(select(DouyinAccount).where(
            DouyinAccount.browser_runtime_id == runtime_id)).all()
        if bound:
            raise HTTPException(
                409, f"仍有 {len(bound)} 个账号绑定此内核，请先切换账号环境")
        was_default = row.is_default
        session.delete(row)
        session.commit()
        replacement = session.exec(select(BrowserRuntime).where(
            BrowserRuntime.enabled == True).order_by(  # noqa: E712
                BrowserRuntime.id)).first()
        if was_default and replacement is not None:
            replacement.is_default = True
            session.add(replacement)
            session.commit()
        default_id = replacement.runtime_id if was_default and replacement else next(
            (candidate.runtime_id for candidate in session.exec(
                select(BrowserRuntime)).all() if candidate.is_default), "")
        follower_ids = _runtime_account_ids(
            session, runtime_id, followers=was_default)
    app_runtime.browser.unregister_fingerprint_runtime(runtime_id)
    if default_id:
        app_runtime.browser.set_default_fingerprint_runtime(default_id)
    await browser_runtimes_service._close_runtime_accounts(follower_ids)
    return {"ok": True, "default_runtime_id": default_id}


# ─────────────────── AdsPower 外部指纹浏览器接入 ───────────────────

_SUPPORTED_IMPORT_PLATFORMS = {
    "douyin": ("抖音账号", "https://www.douyin.com/"),
    "xhs": ("小红书账号", "https://www.xiaohongshu.com/"),
    "rednote": ("海外小红书账号", "https://www.rednote.com/zh"),
    "kuaishou": ("快手账号", "https://www.kuaishou.com/"),
    "shipinhao": ("视频号账号", "https://channels.weixin.qq.com/platform"),
    "tiktok": ("TikTok账号", "https://www.tiktok.com/"),
    "bilibili": ("哔哩哔哩账号", "https://www.bilibili.com/"),
    "instagram": ("Instagram账号", "https://www.instagram.com/"),
    "twitter": ("Twitter账号", "https://x.com/home"),
    "facebook": ("Facebook账号", "https://www.facebook.com/"),
    "youtube": ("YouTube账号", "https://www.youtube.com/"),
}

_XHS_CREATOR_COOKIE_NAMES = {
    "customerClientId",
    "galaxy_creator_session_id",
    "access-token-creator.xiaohongshu.com",
    "customer-sso-sid",
    "x-user-id-creator.xiaohongshu.com",
}


def _has_platform_auth_cookies(platform: str, cookies: list[dict]) -> tuple[bool, bool]:
    """Return (has_read_auth, has_creator_auth) from a captured Chromium cookie list."""
    by_name: dict[str, list[dict]] = {}
    for c in cookies or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if name and val:
            by_name.setdefault(name, []).append(c)

    def has_any(names: set[str], domain_suffix: str = "") -> bool:
        for name in names:
            for c in by_name.get(name, ()):
                if not domain_suffix:
                    return True
                dom = str(c.get("domain") or "").lstrip(".").lower()
                if dom == domain_suffix or dom.endswith("." + domain_suffix):
                    return True
        return False

    if platform == "xhs":
        return (
            has_any({"web_session"}, "xiaohongshu.com"),
            has_any(_XHS_CREATOR_COOKIE_NAMES, "xiaohongshu.com"),
        )
    if platform == "rednote":
        read_ok = has_any({"web_session"}, "rednote.com")
        return read_ok, read_ok
    if platform == "douyin":
        read_ok = has_any({"sessionid", "sessionid_ss", "sid_tt", "passport_auth_status"}, "douyin.com")
        return read_ok, False
    if platform == "kuaishou":
        read_ok = has_any({"passToken", "userId", "kuaishou.server.web_st"}, "kuaishou.com")
        return read_ok, read_ok
    if platform == "shipinhao":
        read_ok = has_any({"sessionid", "_finder_auth"}, "weixin.qq.com")
        return read_ok, read_ok
    if platform == "tiktok":
        return has_any({"sessionid", "sid_tt", "sessionid_ss"}, "tiktok.com"), False
    if platform == "bilibili":
        read_ok = has_any({"SESSDATA"}, "bilibili.com")
        return read_ok, read_ok
    if platform == "instagram":
        read_ok = has_any({"sessionid"}, "instagram.com")
        return read_ok, read_ok
    if platform == "twitter":
        read_ok = has_any({"auth_token"}, "x.com") or has_any({"auth_token"}, "twitter.com")
        return read_ok, read_ok
    if platform == "facebook":
        read_ok = has_any({"c_user"}, "facebook.com") and has_any({"xs"}, "facebook.com")
        return read_ok, read_ok
    if platform == "youtube":
        read_ok = (
            has_any({"SAPISID", "__Secure-3PAPISID"}, "youtube.com")
            or has_any({"SAPISID", "__Secure-3PAPISID"}, "google.com")
        ) and (
            has_any({"SID", "__Secure-3PSID", "HSID"}, "youtube.com")
            or has_any({"SID", "__Secure-3PSID", "HSID"}, "google.com")
        )
        return read_ok, False
    return False, False


class AdsPowerConfigIn(BaseModel):
    api_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    close_on_idle: bool | None = None


class AdsPowerTestIn(BaseModel):
    api_url: str | None = None
    api_key: str | None = None


class AdsPowerImportIn(BaseModel):
    profile_id: str
    profile_name: str = ""
    platform: str = "xhs"
    account_role: str = "publish"


@router.get("/api/external-browsers/adspower/config")
async def get_adspower_browser_config():
    return public_adspower_config(app_runtime.cfg)


@router.put("/api/external-browsers/adspower/config")
async def update_adspower_browser_config(body: AdsPowerConfigIn):
    try:
        saved = save_adspower_config(
            api_url=body.api_url,
            api_key=body.api_key,
            clear_api_key=body.clear_api_key,
            close_on_idle=body.close_on_idle,
            cfg=app_runtime.cfg,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if app_runtime.browser is not None and hasattr(app_runtime.browser, "configure_adspower"):
        app_runtime.browser.configure_adspower(
            api_url=saved["api_url"],
            api_key=saved["api_key"],
            close_on_idle=saved["close_on_idle"],
        )
    return {"ok": True, "config": public_adspower_config(app_runtime.cfg)}


@router.post("/api/external-browsers/adspower/test")
async def test_adspower_browser_connection(body: AdsPowerTestIn | None = None):
    current = get_adspower_config(app_runtime.cfg)
    try:
        api_url = (
            normalize_adspower_api_url(body.api_url)
            if (body and body.api_url is not None and body.api_url.strip())
            else current["api_url"]
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    api_key = (
        body.api_key.strip()
        if (body and body.api_key is not None and body.api_key.strip())
        else current["api_key"]
    )
    client = AdsPowerClient(api_url=api_url, api_key=api_key, timeout=10.0)
    try:
        result = await client.status()
    except (AdsPowerUnavailableError, AdsPowerError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return result


@router.get("/api/external-browsers/adspower/profiles")
async def list_adspower_profiles(
    page: int = 1,
    page_size: int = 100,
    group_id: str = "",
    search: str = "",
):
    cfg = get_adspower_config(app_runtime.cfg)
    client = AdsPowerClient(api_url=cfg["api_url"], api_key=cfg["api_key"])
    try:
        profiles = await client.list_profiles(
            page=page,
            page_size=page_size,
            group_id=group_id,
            search=search,
        )
    except (AdsPowerUnavailableError, AdsPowerError) as exc:
        raise HTTPException(400, str(exc)) from exc

    bound_by_pid: dict[str, list[dict]] = {}
    with get_session() as session:
        rows = session.exec(
            select(DouyinAccount).where(
                DouyinAccount.browser_backend == ADSPOWER_BACKEND,
                DouyinAccount.external_profile_id != "",
            )
        ).all()
        for acc in rows:
            pid = str(acc.external_profile_id or "").strip()
            if not pid:
                continue
            bound_by_pid.setdefault(pid, []).append({
                "id": acc.id,
                "platform": acc.platform,
                "nickname": acc.nickname or f"账号#{acc.id}",
            })
    for item in profiles:
        item["bound_accounts"] = bound_by_pid.get(item["profile_id"], [])
    return {
        "ok": True,
        "api_url": cfg["api_url"],
        "profiles": profiles,
    }


@router.post("/api/external-browsers/adspower/import-account")
async def import_account_from_adspower(body: AdsPowerImportIn):
    """直接接管 AdsPower 中已登录对应平台的环境并导入为 CreatorHub 账号（免二次扫码）。"""
    if app_runtime.browser is None:
        raise HTTPException(503, "浏览器未就绪")
    profile_id = str(body.profile_id or "").strip()
    profile_name = str(body.profile_name or "").strip()[:120]
    platform = str(body.platform or "xhs").strip().lower()
    account_role = str(body.account_role or "publish").strip().lower()
    if account_role not in {"publish", "crawler", "hybrid"}:
        account_role = "publish"
    if not profile_id:
        raise HTTPException(400, "请选择要导入的 AdsPower 环境")
    if platform not in _SUPPORTED_IMPORT_PLATFORMS:
        raise HTTPException(400, f"暂不支持导入平台：{platform}")

    with get_session() as session:
        conflict = session.exec(
            select(DouyinAccount).where(
                DouyinAccount.platform == platform,
                DouyinAccount.browser_backend == ADSPOWER_BACKEND,
                DouyinAccount.external_profile_id == profile_id,
            )
        ).first()
        if conflict is not None:
            raise HTTPException(
                409,
                f"AdsPower 环境「{profile_name or profile_id}」已导入为同平台账号「{conflict.nickname or conflict.id}」",
            )

    default_name, home_url = _SUPPORTED_IMPORT_PLATFORMS[platform]
    new_fields = generate_identity_fields(platform=platform)
    tmp_profile = allocate_profile_dir(app_runtime.cfg.engine.profiles_dir)
    identity = Identity(
        account_id=None,
        profile_dir=tmp_profile,
        identity_mode="native",
        browser_backend=ADSPOWER_BACKEND,
        external_profile_id=profile_id,
        external_profile_name=profile_name,
        platform=platform,
        account_role=account_role,
        ua="",
        viewport_w=new_fields["viewport_w"],
        viewport_h=new_fields["viewport_h"],
        timezone_id=new_fields["timezone_id"],
        locale=new_fields["locale"],
        fp_seed=new_fields["fp_seed"],
    )

    temp_key = identity.key
    probe_page = None
    observed_xhs: dict = {}
    xhs_verification_hit = False
    try:
        ctx = await app_runtime.browser.context_for(identity)
        state = await capture_context_storage_state(
            ctx,
            platform=platform,
            filter_cookies_by_platform=(platform == "rednote"),
        )
        cookies = list((state or {}).get("cookies") or [])
        has_read, has_creator = _has_platform_auth_cookies(platform, cookies)

        # 对小红书或尚未加载当前域 localStorage/Cookie 的环境，轻开一个探测标签验证非游客登录态
        if platform == "xhs" or (not has_read and not has_creator):
            probe_page = await ctx.new_page()
            if platform == "xhs":
                async def _on_resp(response):
                    try:
                        if "/api/sns/web/v2/user/me" not in str(response.url or ""):
                            return
                        if int(response.status) != 200:
                            return
                        payload = await response.json()
                        data = payload.get("data") if isinstance(payload, dict) else None
                        if isinstance(data, dict) and data.get("guest") is not True and (
                            data.get("user_id") or data.get("red_id")
                        ):
                            observed_xhs.update(data)
                    except Exception:
                        return
                probe_page.on("response", _on_resp)
            with suppress(Exception):
                await probe_page.goto(home_url, wait_until="domcontentloaded", timeout=30_000)
                await probe_page.wait_for_timeout(2500 if platform == "xhs" else 1500)
            if platform == "xhs":
                from app.browser.login_xhs import _is_xhs_security_verification_url, _xhs_page_identity
                if _is_xhs_security_verification_url(str(getattr(probe_page, "url", "") or "")):
                    xhs_verification_hit = True
                if not observed_xhs and not xhs_verification_hit:
                    with suppress(Exception):
                        ssr_user = await _xhs_page_identity(probe_page)
                        if ssr_user:
                            observed_xhs.update(ssr_user)
            state = await capture_context_storage_state(
                ctx,
                platform=platform,
                filter_cookies_by_platform=(platform == "rednote"),
            )
            cookies = list((state or {}).get("cookies") or [])
            has_read, has_creator = _has_platform_auth_cookies(platform, cookies)
    except (AdsPowerUnavailableError, AdsPowerError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"连接 AdsPower 环境读取登录态失败：{type(exc).__name__}: {exc}") from exc
    finally:
        if probe_page is not None:
            with suppress(Exception):
                if not probe_page.is_closed():
                    await probe_page.close()

    if platform == "xhs":
        if xhs_verification_hit:
            await app_runtime.browser.close_context(temp_key)
            raise HTTPException(
                400,
                "该 AdsPower 环境当前触发了小红书设备安全验证，请先在 AdsPower 客户端内打开环境完成人工验证后再导入",
            )
        authenticated = bool(observed_xhs) or has_creator
        if not authenticated:
            await app_runtime.browser.close_context(temp_key)
            raise HTTPException(
                400,
                "该 AdsPower 环境尚未登录小红书（或当前为游客态），请先在 AdsPower 环境内登录小红书后重试，或点击「扫码登录」并选择此 AdsPower 环境",
            )
    elif not has_read and not has_creator:
        await app_runtime.browser.close_context(temp_key)
        raise HTTPException(
            400,
            f"该 AdsPower 环境尚未登录目标平台（{default_name}），请先在 AdsPower 环境内完成登录后重试，或通过扫码登录流程绑定此环境",
        )

    state_json = json.dumps(state or {"cookies": [], "origins": []}, ensure_ascii=False)
    parsed_xhs = parse_xhs_self_user(observed_xhs) if observed_xhs else {}
    nickname = (
        parsed_xhs.get("nickname")
        or profile_name
        or f"{default_name}({profile_id})"
    )
    with get_session() as session:
        acc = DouyinAccount(
            platform=platform,
            nickname=nickname,
            sec_uid=parsed_xhs.get("sec_uid", ""),
            uid=parsed_xhs.get("uid", ""),
            douyin_id=parsed_xhs.get("douyin_id", ""),
            avatar=parsed_xhs.get("avatar", ""),
            follower_count=int(parsed_xhs.get("follower_count") or 0),
            aweme_count=int(parsed_xhs.get("aweme_count") or 0),
            storage_state=(state_json if (has_read or platform != "xhs" or observed_xhs) else ""),
            creator_storage_state=(
                state_json
                if (has_creator or platform in {"kuaishou", "shipinhao", "bilibili", "instagram", "twitter", "facebook", "rednote"})
                else ""
            ),
            status="active",
            profile_dir=tmp_profile,
            browser_backend=ADSPOWER_BACKEND,
            external_profile_id=profile_id,
            external_profile_name=profile_name,
            account_role=account_role,
            identity_mode="native",
            ua=identity.ua or "",
            viewport_w=new_fields["viewport_w"],
            viewport_h=new_fields["viewport_h"],
            timezone_id=new_fields["timezone_id"],
            locale=new_fields["locale"],
            fp_seed=new_fields["fp_seed"],
        )
        session.add(acc)
        session.commit()
        session.refresh(acc)
        acc_id = acc.id

    if acc_id is not None:
        await app_runtime.browser.rebind_context(temp_key, acc_id)
        if not parsed_xhs.get("sec_uid") and platform != "xhs":
            with suppress(Exception):
                await account_profiles_service._enrich_account_profile(acc_id, state_json)
        with get_session() as session:
            saved = session.get(DouyinAccount, acc_id)
            if saved is not None:
                nickname = saved.nickname or nickname

    return {
        "ok": True,
        "account": {
            "id": acc_id,
            "platform": platform,
            "nickname": nickname,
            "browser_backend": ADSPOWER_BACKEND,
            "external_profile_id": profile_id,
            "external_profile_name": profile_name,
            "account_role": account_role,
        },
    }
