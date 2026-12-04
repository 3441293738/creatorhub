"""抖音官方开放 CLI (`douyin-open-cli`) 配置、官方安装、分账号扫码授权与连通性探测接口。"""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, ValidationError
from sqlmodel import select

from app import runtime as app_runtime
from app.db import get_session
from app.douyin_cli_settings import (
    DouyinOpenCliPatch,
    export_douyin_cli_settings,
    reset_douyin_cli_settings,
    save_douyin_cli_settings,
)
from app.models import DouyinAccount
from app.platforms.douyin.open_cli import (
    OFFICIAL_GUIDE_URL,
    OFFICIAL_NOTICE_URL,
    DouyinOpenCliClient,
    install_douyin_open_cli,
    is_cli_meta_stale,
    read_account_cli_meta,
)

router = APIRouter()


class DouyinCliAuthBeginIn(BaseModel):
    force: bool = False


class DouyinCliInstallIn(BaseModel):
    target_dir: str = ""
    enable_after_install: bool = True


def _data_dir() -> Path:
    return Path(app_runtime.cfg.db_path).expanduser().resolve().parent


def _client_for(account_id: int | None = None) -> DouyinOpenCliClient:
    eng = app_runtime.cfg.engine
    return DouyinOpenCliClient(
        binary_path=str(getattr(eng, "douyin_open_cli_path", "") or ""),
        data_dir=_data_dir(),
        account_id=account_id,
        timeout_seconds=float(getattr(eng, "douyin_open_cli_timeout_seconds", 120) or 120),
    )


def _require_douyin_account(account_id: int) -> dict[str, Any]:
    with get_session() as s:
        acc = s.get(DouyinAccount, account_id)
        if not acc:
            raise HTTPException(404, "账号不存在")
        if acc.platform != "douyin":
            raise HTTPException(400, "官方 CLI 仅适用于抖音账号")
        return {
            "id": int(acc.id),
            "nickname": acc.nickname or acc.alias or f"抖音账号 #{acc.id}",
            "alias": acc.alias or "",
            "status": acc.status or "",
            "douyin_id": acc.douyin_id or "",
            "avatar": acc.avatar or "",
        }


async def _status_payload(*, refresh_accounts: bool = False) -> dict[str, Any]:
    cfg_state = export_douyin_cli_settings(app_runtime.cfg)
    base_client = _client_for(None)
    version = ""
    version_error = ""
    if base_client.installed:
        ok, ver, err = await base_client.get_version()
        if ok:
            version = ver
        else:
            version_error = err

    data_dir = _data_dir()
    with get_session() as s:
        dy_accounts = s.exec(
            select(DouyinAccount)
            .where(DouyinAccount.platform == "douyin")
            .order_by(DouyinAccount.pinned.desc(), DouyinAccount.sort_order, DouyinAccount.id)
        ).all()
        acc_rows = [
            {
                "id": int(a.id),
                "nickname": a.nickname or "",
                "alias": a.alias or "",
                "display_name": (a.alias or "").strip() or (a.nickname or "").strip() or f"抖音账号 #{a.id}",
                "douyin_id": a.douyin_id or "",
                "avatar": a.avatar or "",
                "status": a.status or "",
                "account_role": a.account_role or "hybrid",
            }
            for a in dy_accounts
            if a.id is not None
        ]

    accounts_out: list[dict[str, Any]] = []
    authorized_count = 0
    for row in acc_rows:
        aid = row["id"]
        if refresh_accounts and base_client.installed:
            meta = await _client_for(aid).auth_status()
        else:
            meta = read_account_cli_meta(data_dir, aid)
            # Access Token 临近或已过期时自动静默刷新一次，避免 UI 停留在旧的「待自动续期」提示
            if base_client.installed and is_cli_meta_stale(meta):
                meta = await _client_for(aid).auth_status()
        logged_in = bool(meta.get("logged_in"))
        if logged_in:
            authorized_count += 1
        accounts_out.append({
            **row,
            "cli_logged_in": logged_in,
            "cli_credential_status": str(meta.get("credential_status") or ("active" if logged_in else "missing")),
            "cli_open_id": str(meta.get("open_id") or ""),
            "cli_expires_at": str(meta.get("expires_at") or ""),
            "cli_token_expired": bool(meta.get("token_expired")),
            "cli_capabilities": dict(meta.get("capabilities") or {}),
            "cli_checked_at": str(meta.get("checked_at") or ""),
        })

    return {
        "platform": "douyin",
        "installed": base_client.installed,
        "binary_path": base_client.binary_path,
        "version": version,
        "version_error": version_error,
        "supports_self_update": sys.platform != "win32",
        "guide_url": OFFICIAL_GUIDE_URL,
        "notice_url": OFFICIAL_NOTICE_URL,
        "config": cfg_state,
        "authorized_count": authorized_count,
        "accounts": accounts_out,
    }


@router.get("/api/douyin/open-cli/status")
async def douyin_open_cli_status(refresh: bool = False):
    """查询本机 douyin-open-cli 安装状态、当前配置与全部抖音账号授权摘要。"""
    return await _status_payload(refresh_accounts=refresh)


@router.put("/api/douyin/open-cli/config", openapi_extra={
    "requestBody": {"content": {"application/json": {
        "schema": DouyinOpenCliPatch.model_json_schema()}}}})
async def put_douyin_open_cli_config(body: Any = Body(...)):
    """保存抖音官方 CLI 开关、自定义路径与分场景启用配置。"""
    try:
        save_douyin_cli_settings(app_runtime.cfg, body)
    except ValidationError as exc:
        details = exc.errors(include_url=False, include_context=False, include_input=False)
        for detail in details:
            detail["loc"] = ["body", *detail["loc"]]
        raise HTTPException(422, details) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception:
        raise HTTPException(503, "抖音官方 CLI 配置尚未保存，请稍后重试") from None
    return await _status_payload(refresh_accounts=False)


@router.delete("/api/douyin/open-cli/config")
async def delete_douyin_open_cli_config():
    """恢复抖音官方 CLI 通道默认设置（不删除已授权账号凭据）。"""
    reset_douyin_cli_settings(app_runtime.cfg)
    return await _status_payload(refresh_accounts=False)


@router.post("/api/douyin/open-cli/install")
async def install_douyin_open_cli_api(body: DouyinCliInstallIn = Body(default_factory=DouyinCliInstallIn)):
    """从抖音开放平台官方发行源下载、校验 SHA-256 并安装 douyin-open-cli 二进制。"""
    try:
        result = await install_douyin_open_cli(target_dir=body.target_dir or "")
    except Exception as exc:
        raise HTTPException(502, f"安装官方 douyin-open-cli 失败：{exc}") from exc
    patch: dict[str, Any] = {"binary_path": result["binary_path"]}
    if body.enable_after_install:
        patch["enabled"] = True
        if str(getattr(app_runtime.cfg.engine, "douyin_publish_mode", "browser") or "browser").lower() == "browser":
            patch["douyin_publish_mode"] = "hybrid"
        if str(getattr(app_runtime.cfg.engine, "douyin_write_mode", "browser") or "browser").lower() == "browser":
            patch["douyin_write_mode"] = "hybrid"
    try:
        save_douyin_cli_settings(app_runtime.cfg, patch)
    except Exception:
        pass
    status = await _status_payload(refresh_accounts=False)
    return {**result, "status": status}


@router.get("/api/douyin/open-cli/accounts/{account_id}/status")
async def douyin_open_cli_account_status(account_id: int):
    """实时核对单个抖音账号的官方 CLI 授权状态与能力范围。"""
    acc_info = _require_douyin_account(account_id)
    st = await _client_for(account_id).auth_status()
    return {"account": acc_info, "auth": st}


@router.post("/api/douyin/open-cli/accounts/{account_id}/auth/begin")
async def douyin_open_cli_auth_begin(
    account_id: int,
    body: DouyinCliAuthBeginIn = Body(default_factory=DouyinCliAuthBeginIn),
):
    """发起（或复用）单个抖音账号的官方 CLI 扫码授权流程，返回二维码 Data URL。"""
    acc_info = _require_douyin_account(account_id)
    res = await _client_for(account_id).auth_login_begin(force=bool(body.force))
    if not res.get("ok"):
        raise HTTPException(400, str(res.get("error") or "发起官方 CLI 扫码授权失败"))
    return {"account": acc_info, **res}


@router.post("/api/douyin/open-cli/accounts/{account_id}/auth/complete")
async def douyin_open_cli_auth_complete(account_id: int):
    """串行检查一次当前待确认的官方 CLI 扫码授权状态。"""
    acc_info = _require_douyin_account(account_id)
    res = await _client_for(account_id).auth_login_complete()
    return {"account": acc_info, **res}


@router.post("/api/douyin/open-cli/accounts/{account_id}/auth/logout")
async def douyin_open_cli_auth_logout(account_id: int):
    """退出并清理该抖音账号独占的官方 CLI 凭据目录。"""
    acc_info = _require_douyin_account(account_id)
    res = await _client_for(account_id).auth_logout()
    return {"account": acc_info, **res}


@router.post("/api/douyin/open-cli/accounts/{account_id}/probe")
async def douyin_open_cli_account_probe(account_id: int):
    """对该账号执行只读连通探测（资料 + 作品列表 + 评论读取），返回逐项实测结果。"""
    acc_info = _require_douyin_account(account_id)
    cli = _client_for(account_id)
    st = await cli.auth_status()
    if not st.get("installed"):
        return {"ok": False, "account": acc_info, "auth": st, "checks": [], "error": "未检测到 douyin-open-cli"}
    if not st.get("logged_in"):
        return {"ok": False, "account": acc_info, "auth": st, "checks": [], "error": "该账号尚未完成官方 CLI 扫码授权"}

    checks: list[dict[str, Any]] = []
    profile, prof_err = await cli.fetch_self_profile()
    if profile and not prof_err:
        checks.append({
            "key": "profile",
            "label": "账号资料",
            "ok": True,
            "detail": f"{profile.get('nickname') or acc_info['nickname']} · {profile.get('follower_count', 0)} 粉丝 · {profile.get('aweme_count', 0)} 作品",
        })
    else:
        checks.append({
            "key": "profile",
            "label": "账号资料",
            "ok": False,
            "detail": prof_err or "读取失败",
        })

    works, works_err = await cli.fetch_own_videos(max_pages=1, count=5)
    if not works_err:
        checks.append({
            "key": "works",
            "label": "作品列表",
            "ok": True,
            "detail": f"抽检获取到 {len(works)} 条作品",
        })
    else:
        checks.append({
            "key": "works",
            "label": "作品列表",
            "ok": False,
            "detail": works_err,
        })

    sample_comment_err = ""
    if works:
        sample_vid = works[0]["item_id"]
        cmts, sample_comment_err = await cli.fetch_comments(sample_vid, max_pages=1, page_size=5, with_replies=False)
        checks.append({
            "key": "comments",
            "label": "作品评论",
            "ok": not sample_comment_err,
            "detail": f"可正常读取（抽检 {len(cmts)} 条）" if not sample_comment_err else sample_comment_err,
        })

    caps = st.get("capabilities") or {}
    has_write_and_search = bool(caps.get("publish") and caps.get("comment_write") and caps.get("search"))
    checks.append({
        "key": "write_scopes",
        "label": "投稿 / 评论 / 搜索授权",
        "ok": has_write_and_search,
        "detail": (
            "已授予投稿、评论写入与 V3 搜索权限"
            if has_write_and_search
            else "部分增强权限缺失，可点击重新授权补全"
        ),
    })

    return {
        "ok": bool(profile is not None and not prof_err and not works_err),
        "account": acc_info,
        "auth": st,
        "profile": profile,
        "profile_error": prof_err,
        "own_works_sample_count": len(works),
        "own_works_error": works_err,
        "checks": checks,
    }
