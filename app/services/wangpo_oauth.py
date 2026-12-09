"""王婆 X OAuth2 无密桥接；token 仅存在于调用栈内存，绝不落库或写日志。"""
from __future__ import annotations

from datetime import datetime
import importlib.util
import inspect
import json
import os
from pathlib import Path

import httpx
from sqlalchemy import or_
from sqlmodel import select

from app.db import get_session
from app.models import DouyinAccount, MatrixGroup

OAUTH_STATE_JSON = '{"managed_by":"wangpo-oauth2"}'
OAUTH_SERVICE = "wangpo-autopilot.x.oauth"
OAUTH_GROUP = "芝诺造物 Zeno"
X_ME_URL = "https://api.x.com/2/users/me?user.fields=public_metrics,profile_image_url,description"
AUTH_ROOTS = (
    Path("/Users/zone/.local/share/wangpo-autopilot"),
    Path("/Users/zone/Documents/CGK混打/wangpo-autopilot"),
)


class OAuthSyncError(RuntimeError):
    pass


class OAuthAuthError(OAuthSyncError):
    pass


def is_wangpo_oauth_state(*values) -> bool:
    for value in values:
        if isinstance(value, dict):
            if value.get("managed_by") == "wangpo-oauth2":
                return True
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            if json.loads(value).get("managed_by") == "wangpo-oauth2":
                return True
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
    return False


def is_wangpo_oauth_account(account) -> bool:
    return bool(
        account
        and getattr(account, "platform", "") == "twitter"
        and is_wangpo_oauth_state(
            getattr(account, "storage_state", ""),
            getattr(account, "creator_storage_state", ""),
        )
    )


def _load_wangpo_auth():
    for root in AUTH_ROOTS:
        path = root / "wangpo" / "auth.py"
        if not path.is_file():
            continue
        spec = importlib.util.spec_from_file_location("wangpo_autopilot_auth", path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    raise OAuthSyncError("oauth_module_unavailable")


async def _valid_access_token() -> str:
    auth = _load_wangpo_auth()
    try:
        store = auth.KeychainStore()
    except TypeError:
        store = auth.KeychainStore("wangpo-autopilot")
    result = store.ensure_valid_token(OAUTH_SERVICE)
    if inspect.isawaitable(result):
        result = await result
    token = result.get("access_token") if isinstance(result, dict) else result
    if not isinstance(token, str) or not token.strip():
        raise OAuthAuthError("oauth_token_missing")
    return token.strip()


async def fetch_x_public_profile() -> dict:
    token = await _valid_access_token()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                X_ME_URL,
                headers={"Authorization": f"Bearer {token}", "User-Agent": "WangpoHub/0.11.0"},
            )
    except httpx.HTTPError as exc:
        raise OAuthSyncError("oauth_request_failed") from exc
    if response.status_code in {401, 403}:
        raise OAuthAuthError("oauth_reauthorization_required")
    if response.status_code != 200:
        raise OAuthSyncError("oauth_request_failed")
    try:
        user = response.json().get("data") or {}
    except ValueError as exc:
        raise OAuthSyncError("oauth_response_invalid") from exc
    if not all(user.get(key) for key in ("id", "username", "name")):
        raise OAuthSyncError("oauth_response_invalid")
    metrics = user.get("public_metrics") or {}
    return {
        "uid": str(user["id"]),
        "douyin_id": str(user["username"]),
        "sec_uid": str(user["username"]),
        "nickname": str(user["name"]),
        "avatar": str(user.get("profile_image_url") or "").replace("_normal.", "_400x400."),
        "follower_count": int(metrics.get("followers_count") or 0),
        "following_count": int(metrics.get("following_count") or 0),
        "aweme_count": int(metrics.get("tweet_count") or 0),
    }


def upsert_x_public_profile(user: dict) -> DouyinAccount:
    now = datetime.utcnow()
    with get_session() as session:
        group = session.exec(select(MatrixGroup).where(MatrixGroup.name == OAUTH_GROUP)).first()
        if group is None:
            group = MatrixGroup(name=OAUTH_GROUP, color="cyan")
            session.add(group)
        account = session.exec(
            select(DouyinAccount).where(
                DouyinAccount.platform == "twitter",
                or_(
                    DouyinAccount.uid == user["uid"],
                    DouyinAccount.douyin_id == user["douyin_id"],
                ),
            )
        ).first()
        if account is None:
            account = DouyinAccount(platform="twitter", uid=user["uid"], douyin_id=user["douyin_id"])
        for field in ("uid", "douyin_id", "sec_uid", "nickname", "avatar", "follower_count", "following_count", "aweme_count"):
            setattr(account, field, user[field])
        if not account.group_name:
            account.group_name = OAUTH_GROUP
        account.cookie = ""
        account.storage_state = OAUTH_STATE_JSON
        account.creator_storage_state = OAUTH_STATE_JSON
        account.status = "active"
        account.last_active_at = now
        account.last_keepalive_at = now
        account.last_cookie_refresh_at = now
        account.keepalive_note = "X OAuth2 官方直连有效"
        session.add(account)
        session.commit()
        session.refresh(account)
        return account


async def sync_x_account() -> dict:
    user = await fetch_x_public_profile()
    account = upsert_x_public_profile(user)
    return {
        "ok": True,
        "account_id": account.id,
        "nickname": account.nickname,
        "douyin_id": account.douyin_id,
        "group_name": account.group_name,
        "login_type": "oauth2",
    }


async def refresh_oauth_account(account_id: int) -> DouyinAccount:
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if not is_wangpo_oauth_account(account):
            raise OAuthSyncError("oauth_account_mismatch")
    user = await fetch_x_public_profile()
    return upsert_x_public_profile(user)


async def maybe_sync_x_account_at_startup() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("CI") or os.environ.get("WANGPOHUB_DISABLE_X_SYNC") == "1":
        return False
    try:
        await sync_x_account()
        return True
    except Exception:
        return False
