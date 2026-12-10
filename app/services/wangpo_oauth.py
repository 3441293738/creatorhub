"""王婆 X OAuth2 无密桥接；各槽位独立，token 仅存在于调用栈内存。"""
from __future__ import annotations

from datetime import datetime
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path

import httpx
from sqlalchemy import or_
from sqlmodel import select

from app.db import get_session
from app.models import DouyinAccount, MatrixGroup

DEFAULT_OAUTH_ACCOUNT = "default"
OAUTH_ACCOUNTS = ("default", "x-en")
OAUTH_ALIASES = {
    "default": "X 中文主号 (default)",
    "x-en": "X 英文区专号 (x-en)",
}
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


def oauth_state_json(oauth_account: str = DEFAULT_OAUTH_ACCOUNT) -> str:
    return json.dumps({
        "managed_by": "wangpo-oauth2",
        "oauth_account": str(oauth_account or DEFAULT_OAUTH_ACCOUNT).strip() or DEFAULT_OAUTH_ACCOUNT,
    }, ensure_ascii=False)


OAUTH_STATE_JSON = oauth_state_json()


def _state_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def extract_oauth_account(*values, default: str = DEFAULT_OAUTH_ACCOUNT) -> str:
    for value in values:
        account = _state_dict(value).get("oauth_account")
        if isinstance(account, str) and account.strip():
            return account.strip()
    return str(default or DEFAULT_OAUTH_ACCOUNT).strip() or DEFAULT_OAUTH_ACCOUNT


def configured_oauth_accounts() -> tuple[str, ...]:
    raw = os.environ.get("WANGPO_OAUTH_ACCOUNTS", "")
    candidates = raw.replace(",", " ").split() if raw.strip() else OAUTH_ACCOUNTS
    return tuple(dict.fromkeys(account for value in candidates if (account := value.strip())))


def is_wangpo_oauth_state(*values) -> bool:
    return any(_state_dict(value).get("managed_by") == "wangpo-oauth2" for value in values)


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
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    raise OAuthSyncError("oauth_module_unavailable")


def _keychain_store(auth):
    try:
        return auth.KeychainStore()
    except TypeError:
        return auth.KeychainStore("wangpo-autopilot")


async def _has_stored_token(oauth_account: str, auth, store) -> bool:
    try:
        present = auth.has_stored_token(oauth_account, keychain=store)
        if inspect.isawaitable(present):
            present = await present
    except Exception as exc:
        raise OAuthSyncError("oauth_keychain_unavailable") from exc
    return bool(present)


async def _valid_access_token(oauth_account: str = DEFAULT_OAUTH_ACCOUNT) -> str:
    oauth_account = extract_oauth_account({"oauth_account": oauth_account})
    auth = _load_wangpo_auth()
    store = _keychain_store(auth)
    if not await _has_stored_token(oauth_account, auth, store):
        raise OAuthAuthError("oauth_token_missing")
    try:
        result = auth.ensure_valid_token(account=oauth_account, keychain=store)
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:
        raise OAuthAuthError("oauth_reauthorization_required") from exc
    token = result.get("access_token") if isinstance(result, dict) else getattr(result, "access_token", result)
    if not isinstance(token, str) or not token.strip():
        raise OAuthAuthError("oauth_token_missing")
    return token.strip()


async def fetch_x_public_profile(oauth_account: str = DEFAULT_OAUTH_ACCOUNT) -> dict:
    token = await _valid_access_token(oauth_account)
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
    except (TypeError, ValueError, AttributeError) as exc:
        raise OAuthSyncError("oauth_response_invalid") from exc
    if not isinstance(user, dict) or not all(user.get(key) for key in ("id", "username", "name")):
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


def upsert_x_public_profile(user: dict, oauth_account: str = DEFAULT_OAUTH_ACCOUNT) -> DouyinAccount:
    oauth_account = extract_oauth_account({"oauth_account": oauth_account})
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
        if not (account.alias or "").strip():
            account.alias = OAUTH_ALIASES.get(oauth_account, f"X ({oauth_account})")
        if not account.group_name:
            account.group_name = OAUTH_GROUP
        account.oauth_slot = oauth_account
        account.region = "cn" if oauth_account == DEFAULT_OAUTH_ACCOUNT else "en"
        account.region_locked = True
        account.cookie = ""
        account.storage_state = oauth_state_json(oauth_account)
        account.creator_storage_state = account.storage_state
        account.status = "active"
        account.last_active_at = now
        account.last_keepalive_at = now
        account.last_cookie_refresh_at = now
        account.keepalive_note = f"X OAuth2 官方直连有效 ({oauth_account})"
        session.add(account)
        session.commit()
        session.refresh(account)
        return account


def _sync_result(account: DouyinAccount, oauth_account: str) -> dict:
    return {
        "ok": True,
        "account_id": account.id,
        "nickname": account.nickname,
        "douyin_id": account.douyin_id,
        "group_name": account.group_name,
        "login_type": "oauth2",
        "oauth_account": oauth_account,
    }


async def sync_x_account(account: str | None = None) -> dict:
    slots = (extract_oauth_account({"oauth_account": account}),) if account is not None else configured_oauth_accounts()
    auth = _load_wangpo_auth()
    store = _keychain_store(auth)
    synced: list[dict] = []
    skipped: list[str] = []
    failures: list[dict] = []
    first_error: OAuthSyncError | None = None
    for oauth_account in slots:
        if not await _has_stored_token(oauth_account, auth, store):
            skipped.append(oauth_account)
            continue
        try:
            user = await fetch_x_public_profile(oauth_account)
            row = upsert_x_public_profile(user, oauth_account)
            synced.append(_sync_result(row, oauth_account))
        except OAuthSyncError as exc:
            if account is not None:
                raise
            first_error = first_error or exc
            failures.append({"oauth_account": oauth_account, "error": str(exc)})
    if not synced:
        if account is not None:
            raise OAuthAuthError("oauth_token_missing")
        if first_error is not None:
            raise first_error
        return {"ok": False, "synced": [], "skipped": skipped}
    return {**synced[0], "synced": synced, "skipped": skipped, "errors": failures}


async def refresh_oauth_account(account_id: int) -> DouyinAccount:
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if not is_wangpo_oauth_account(account):
            raise OAuthSyncError("oauth_account_mismatch")
        oauth_account = extract_oauth_account(account.storage_state, account.creator_storage_state)
    user = await fetch_x_public_profile(oauth_account)
    return upsert_x_public_profile(user, oauth_account)


async def maybe_sync_x_account_at_startup() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("CI") or os.environ.get("WANGPOHUB_DISABLE_X_SYNC") == "1":
        return False
    try:
        result = await sync_x_account()
        return bool(result.get("synced"))
    except Exception:
        return False
