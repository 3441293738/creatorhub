"""Unified platform-risk decisions shared by all account operations."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from enum import Enum
from functools import lru_cache
from typing import Any, Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func
from sqlmodel import select

from .browser.manager import normalize_proxy
from .db import get_session
from .models import (
    AccountActionTask,
    AccountRiskState,
    CommentTask,
    DouyinAccount,
    ProxyPool,
    PublishTask,
    RiskEvent,
)


log = logging.getLogger("creatorhub.risk")


@lru_cache(maxsize=128)
def _resolve_timezone(timezone_id: str) -> tzinfo:
    try:
        return ZoneInfo(timezone_id)
    except ZoneInfoNotFoundError:
        log.warning("Invalid account timezone %s; falling back to Asia/Shanghai", timezone_id)
        try:
            return ZoneInfo("Asia/Shanghai")
        except ZoneInfoNotFoundError:
            return timezone(timedelta(hours=8), name="Asia/Shanghai")


class OperationKind(str, Enum):
    READ_LIGHT = "read_light"
    READ_HEAVY = "read_heavy"
    DOWNLOAD = "download"
    PUBLISH = "publish"
    COMMENT = "comment"
    SOCIAL = "social"
    DM = "dm"
    LOGIN = "login"


class RiskCategory(str, Enum):
    SUCCESS = "success"
    RISK = "risk"
    AUTH = "auth"
    NETWORK = "network"
    BUSINESS = "business"


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str = ""
    next_allowed_at: Optional[datetime] = None
    signal: str = ""


@dataclass(frozen=True)
class FailureDecision:
    category: RiskCategory
    signal: str
    next_allowed_at: Optional[datetime] = None
    controlled: bool = True


def _utcnow() -> datetime:
    return datetime.utcnow()


def _kind_value(kind: OperationKind | str) -> str:
    return kind.value if isinstance(kind, OperationKind) else str(kind)


def network_key(proxy: str, exit_ip: str = "") -> str:
    """Return a non-secret stable key for a network exit (prefers verified exit IP)."""
    clean_ip = str(exit_ip or "").strip()
    if clean_ip:
        digest = hashlib.sha256(clean_ip.encode("utf-8")).hexdigest()
        return f"ip:{digest}"
    raw = normalize_proxy(str(proxy or "").strip())
    if not raw:
        return "direct"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"proxy:{digest}"


def is_browser_closed_error(error: object) -> bool:
    """Detect user-closed or terminated browser page/context errors."""
    if error is None:
        return False
    if type(error).__name__ == "TargetClosedError":
        return True
    text = str(error or "").strip().lower()
    if not text:
        return False
    return any(marker in text for marker in (
        "target page, context or browser has been closed",
        "browser has been closed",
        "context has been closed",
        "page has been closed",
        "targetclosederror",
    ))


_VERIFICATION_URL_HOSTS: dict[str, tuple[str, ...]] = {
    "douyin": ("douyin.com",),
    "xhs": ("xiaohongshu.com",),
    "rednote": ("rednote.com",),
    "kuaishou": ("kuaishou.com",),
    "shipinhao": ("weixin.qq.com",),
    "tiktok": ("tiktok.com",),
    "bilibili": ("bilibili.com",),
    "instagram": ("instagram.com",),
    "twitter": ("x.com", "twitter.com"),
    "facebook": ("facebook.com", "fb.watch", "fb.me", "fb.com"),
    "youtube": ("youtube.com", "youtu.be", "studio.youtube.com", "accounts.google.com"),
}
_EMBEDDED_URL_RE = re.compile(r"https?://[^\s'\"<>()\[\]{}]+", re.IGNORECASE)


def sanitize_verification_url(platform: str, url: str) -> str:
    """Validate and normalize a platform-scoped verification/trigger page URL."""
    raw = str(url or "").strip().rstrip(".,;:")
    if not raw or len(raw) > 1024:
        return ""
    pf = str(platform or "").strip().lower()
    allowed = _VERIFICATION_URL_HOSTS.get(pf)
    if not allowed:
        return ""
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").casefold()
    except (TypeError, ValueError):
        return ""
    if parsed.scheme not in {"http", "https"} or not host:
        return ""
    if not any(host == d or host.endswith("." + d) for d in allowed):
        return ""
    return raw


def extract_verification_url(
    error: object,
    platform: str = "",
    *,
    fallback_url: str = "",
) -> str:
    """Extract the most specific allowed verification or trigger page URL for a failure."""
    pf = str(platform or "").strip().lower()
    explicit = sanitize_verification_url(pf, str(getattr(error, "verification_url", "") or ""))
    if explicit:
        return explicit
    text = str(error or "")
    for match in _EMBEDDED_URL_RE.findall(text):
        cand = sanitize_verification_url(pf, match)
        if cand:
            return cand
    return sanitize_verification_url(pf, fallback_url)


def is_xhs_family_hard_risk(error: object) -> bool:
    """Detect explicit human verification / platform risk errors on XHS/Rednote.

    Hybrid read paths must NOT silently switch to browser fallback when one of
    these errors occurs, because re-hitting a CAPTCHA/risk-flagged session with
    automated browser navigation escalates account risk.
    """
    if error is None:
        return False
    sig = str(getattr(error, "signal", "") or "").strip().lower()
    code = getattr(error, "code", None)
    if sig in {
        "verification_required",
        "checkpoint_required",
        "challenge_required",
        "platform_risk",
    }:
        return True
    if code in {300011, 300012, 300013, 300015, 300031, -510001}:
        return True
    text = str(error or "").strip().lower()
    if not text:
        return False
    return any(marker in text for marker in (
        "verifytype", "verifyuuid", "redcaptcha", "captcha",
        "安全验证", "人机验证", "滑块", "验证码", "security verification",
        "human verification", "账号异常", "访问频次异常", "设备异常", "环境异常",
    ))


def classify_platform_error(
    error: object,
    status_code: int | None = None,
    payload: object = None,
) -> tuple[RiskCategory, str]:
    """Classify a platform result without retaining its response body."""
    explicit_category = getattr(error, "category", None)
    explicit_signal = str(getattr(error, "signal", "") or "")
    explicit_status = getattr(error, "status_code", None)
    if status_code is None and isinstance(explicit_status, int):
        status_code = explicit_status
    if explicit_category:
        if isinstance(explicit_category, RiskCategory):
            category = explicit_category
        else:
            try:
                category = RiskCategory(str(explicit_category))
            except ValueError:
                category = RiskCategory.BUSINESS
        return category, explicit_signal or category.value

    if is_browser_closed_error(error):
        return RiskCategory.BUSINESS, "browser_closed"

    if status_code in (403, 429, 461, 471):
        return RiskCategory.RISK, f"http_{status_code}"
    if status_code in (401,):
        return RiskCategory.AUTH, f"http_{status_code}"
    if status_code == 407:
        return RiskCategory.NETWORK, "proxy_auth"
    if status_code is not None and 500 <= status_code:
        return RiskCategory.NETWORK, f"http_{status_code}"
    if status_code is not None and 200 <= status_code < 300 \
            and payload in ("", b"", {}, []):
        return RiskCategory.RISK, "ambiguous_empty_response"
    if isinstance(error, (TimeoutError, ConnectionError)):
        return RiskCategory.NETWORK, "network_failure"

    text = str(error or "").strip().lower()
    # Browser interception failures used to include a list of possible causes,
    # for example "可能未登录/被风控/无结果".  Those messages are diagnostic
    # guesses, not evidence of an expired session.  Classifying them by a
    # substring such as "未登录" incorrectly invalidates a healthy account.
    if "未拦截到" in text and any(marker in text for marker in (
            "可能未登录", "或未登录", "未登录/", "可能登录态失效", "或登录态失效")):
        return RiskCategory.BUSINESS, "ambiguous_browser_result"
    auth_markers = (
        "登录态已失效", "登录态失效", "登录状态已失效", "登录状态失效",
        "登录已失效", "未登录", "logged_out", "login expired",
        "session expired", "cookie expired", "login_required",
        "http_401", "http 401",
    )
    if any(marker in text for marker in auth_markers):
        return RiskCategory.AUTH, "auth_expired"

    network_markers = (
        "proxyerror", "proxy error", "proxy_auth", "connection timeout",
        "connecttimeout", "readtimeout", "timed out", "dns", "tls",
        "connection reset", "connection refused", "connection aborted",
        "remotedisconnected", "connecterror", "could not resolve",
        "failed to connect", "networkerror", "network_error:", "network:",
        "nav_network_error", "网络请求失败",
        "err_http_response_code_failure", "err_socks_", "err_proxy_",
        "err_connection_", "err_empty_response", "err_timed_out",
        "err_http2_protocol_error", "net::err_",
    )
    if any(marker in text for marker in network_markers):
        return RiskCategory.NETWORK, "network_failure"

    risk_markers = (
        "风控", "频控", "访问频繁", "操作频繁", "环境异常", "验证码", "验证",
        "限流", "安全验证", "安全限制", "设备异常", "账号异常", "异常访问",
        "网络连接异常", "账号已停用", "账号已被停用",
        "已被冻结", "已被封禁", "限制只读", "疑似自动化", "不真实行为",
        "滑块", "人机验证",
        "risk", "captcha", "redcaptcha", "captcha-verify",
        "security verification", "human verification", "verifycenter",
        "website-login/captcha", "website-login/error",
        "rate limit", "rate_limit", "too frequent",
        "http 429", "http 403", "http 406", "http 461", "http 471",
        "http_406", "http_461", "http_471",
        "300011", "300012", "300013", "300015", "300031", "-510001",
        "status_code=8", "verification_required", "checkpoint_required",
        "challenge_required", "feedback_required", "accounts/suspended",
        "account_suspended", "account/suspended", "account/access",
        "user_is_suspended", "__coig_ufac",
        "inauthentic", "looks like it might be automated", "code_226", "code_326", "code_64",
    )
    if any(marker in text for marker in risk_markers):
        return RiskCategory.RISK, ("verification_required"
                                   if "verification_required" in text
                                   else "platform_risk")
    return RiskCategory.BUSINESS, "business_error"


class RiskController:
    """Persistent cross-feature limits plus in-process network serialization."""

    _WRITE_KINDS = {
        OperationKind.PUBLISH,
        OperationKind.COMMENT,
        OperationKind.SOCIAL,
        OperationKind.DM,
    }
    _CONSERVATIVE_LIMITS = {
        OperationKind.COMMENT: (600, 3, 10),
        OperationKind.SOCIAL: (900, 2, 8),
        OperationKind.DM: (900, 2, 8),
        OperationKind.PUBLISH: (7200, 1, 3),
    }
    _CONSERVATIVE_SHARED_WRITE_GAP = 300
    _CONSERVATIVE_COMBINED_ACTION_CAPS = (3, 10)

    def __init__(self, cfg):
        self.cfg = cfg
        self.policy = cfg.risk_control
        self._decision_lock = threading.RLock()
        self._network_locks: dict[str, asyncio.Semaphore] = {}
        self._network_lock_guard = threading.Lock()
        self._rng = random.SystemRandom()

    def _cooldown_active(self) -> bool:
        return bool(self.policy.enabled and getattr(self.policy, "cooldown_enabled", True))

    def _write_limits_active(self) -> bool:
        return bool(self.policy.enabled and getattr(self.policy, "write_limits_enabled", True))

    def _pacing_active(self) -> bool:
        return bool(self.policy.enabled and getattr(self.policy, "pacing_enabled", True))

    def _network_guard_active(self) -> bool:
        return bool(self.policy.enabled and getattr(self.policy, "network_guard_enabled", True))

    def _jitter_active(self) -> bool:
        return bool(self.policy.enabled and getattr(self.policy, "jitter_enabled", True))

    def active_modules(self) -> list[str]:
        """Return currently effective risk-control module keys."""
        modules: list[str] = []
        if self.policy.enabled:
            if self._cooldown_active():
                modules.append("cooldown")
            if self._write_limits_active():
                modules.append("write_limits")
            if self._pacing_active():
                modules.append("pacing")
            if bool(getattr(self.cfg.engine, "quiet_hours_enabled", False)):
                modules.append("quiet_hours")
            if self._network_guard_active():
                modules.append("network_guard")
            if self._jitter_active():
                modules.append("jitter")
        if bool(getattr(self.cfg.engine, "native_write_gate_enabled", False)):
            modules.append("native_write_gate")
        return modules

    def _record_pacing(self, state: AccountRiskState, kind: OperationKind,
                       now: datetime) -> None:
        """Sample deadlines once per completed attempt, never during polling.

        Counting failures too avoids bursts of unsuccessful platform requests.
        Persisting deadlines keeps rest periods intact across service restarts.
        """
        if kind in {OperationKind.LOGIN, OperationKind.DOWNLOAD}:
            return
        gap_min = max(0, int(self.policy.operation_gap_min_seconds))
        gap_max = max(gap_min, int(self.policy.operation_gap_max_seconds))
        if gap_max:
            proposed = now + timedelta(seconds=self._rng.uniform(gap_min, gap_max))
            state.operation_not_before = max(state.operation_not_before or proposed, proposed)
        rest_min = max(1, int(self.policy.session_rest_min_seconds))
        rest_max = max(rest_min, int(self.policy.session_rest_max_seconds))
        if ((state.last_operation_at and
             (now - state.last_operation_at).total_seconds() >= rest_min)
                or (state.session_rest_until and state.session_rest_until <= now)):
            state.session_operation_count = 0
            state.session_rest_until = None
        state.session_operation_count += 1
        limit = max(0, int(self.policy.session_operation_limit))
        if limit and state.session_operation_count >= limit:
            proposed = now + timedelta(seconds=self._rng.uniform(rest_min, rest_max))
            state.session_rest_until = max(state.session_rest_until or proposed, proposed)

    @staticmethod
    def _needs_manual_review(error: object, signal: str) -> bool:
        text = f"{signal} {error}".lower()
        return any(marker in text for marker in (
            "verification_required", "checkpoint_required", "challenge_required",
            "accounts/suspended", "account_suspended", "account/suspended", "account/access",
            "user_is_suspended", "__coig_ufac", "账号已被停用", "账号已停用", "账号异常",
            "安全限制", "已被冻结", "已被封禁", "限制只读", "疑似自动化", "不真实行为",
            "inauthentic", "looks like it might be automated", "code_226", "code_326", "code_64",
            "website-login/captcha", "website-login/error", "redcaptcha",
            "300011", "300012", "http 461", "http 471", "http_461", "http_471",
            "captcha", "人机验证", "安全验证", "二次验证", "滑块", "验证码", "设备验证",
            "verifycenter", "security verification", "human verification"))

    def update_policy(self, policy) -> None:
        """Apply a saved policy to subsequent decisions without restarting."""
        self.policy = policy
        # Semaphores encode the configured capacity at construction time.
        # Existing holders keep their own reference and release normally;
        # newly scheduled work receives semaphores with the new capacity.
        with self._network_lock_guard:
            self._network_locks.clear()

    @staticmethod
    def _account_id(account_or_id: DouyinAccount | int | None) -> int | None:
        if isinstance(account_or_id, int):
            return account_or_id
        return getattr(account_or_id, "id", None)

    def _load_account(self, session, account_or_id) -> DouyinAccount | None:
        if isinstance(account_or_id, DouyinAccount):
            account_id = account_or_id.id
            return session.get(DouyinAccount, account_id) if account_id else account_or_id
        account_id = self._account_id(account_or_id)
        return session.get(DouyinAccount, account_id) if account_id else None

    @staticmethod
    def _state(session, account_id: int) -> AccountRiskState:
        state = session.get(AccountRiskState, account_id)
        if state is None:
            state = AccountRiskState(account_id=account_id)
            session.add(state)
            session.flush()
        return state

    def _apply_network_group_circuit_breaker(
            self, session, account: DouyinAccount,
            *, now: datetime) -> datetime | None:
        """Pause accounts sharing an exit after distinct accounts hit risk."""
        threshold = max(0, int(getattr(
            self.policy, "network_group_risk_accounts", 0)))
        if threshold < 2:
            return None
        window = max(1, int(getattr(
            self.policy, "network_group_risk_window_seconds", 900)))
        key = network_key(account.proxy, getattr(account, "exit_ip", ""))
        recent_ids = set(session.exec(select(RiskEvent.account_id).where(
            RiskEvent.network_key == key,
            RiskEvent.outcome == RiskCategory.RISK.value,
            RiskEvent.occurred_at >= now - timedelta(seconds=window),
        )).all())
        affected_ids = {
            account_id for account_id in recent_ids
            if session.get(DouyinAccount, account_id) is not None
        }
        if len(affected_ids) < threshold:
            return None

        cooldown = max(1, int(getattr(
            self.policy, "network_group_cooldown_seconds", 7200)))
        until = now + timedelta(seconds=cooldown)
        reason = (
            f"共享网络出口在 {window} 秒内有 {len(affected_ids)} 个账号"
            "命中平台风险，已触发出口组熔断")
        for target in session.exec(select(DouyinAccount)).all():
            if network_key(target.proxy, getattr(target, "exit_ip", "")) != key:
                continue
            target_state = self._state(session, target.id)
            target_state.risk_level = max(1, target_state.risk_level)
            if target_state.cooldown_until is None \
                    or target_state.cooldown_until < until:
                target_state.cooldown_until = until
            if target_state.probe_only_until is None \
                    or target_state.probe_only_until < until:
                target_state.probe_only_until = until
            target_state.last_risk_at = now
            target_state.last_risk_reason = reason[:240]
            target_state.recovery_successes = 0
            target_state.last_recovery_at = None
            target_state.updated_at = now
            target.write_paused_until = until
            target.write_pause_reason = reason[:240]
            session.add(target_state)
            session.add(target)
        return until

    @staticmethod
    def _timezone(account: DouyinAccount) -> tzinfo:
        return _resolve_timezone(account.timezone_id or "Asia/Shanghai")

    def _local_day_start_utc(self, account: DouyinAccount, now: datetime) -> datetime:
        aware = now.replace(tzinfo=timezone.utc).astimezone(self._timezone(account))
        local_start = aware.replace(hour=0, minute=0, second=0, microsecond=0)
        return local_start.astimezone(timezone.utc).replace(tzinfo=None)

    @staticmethod
    def _circadian_offsets_seconds(account: DouyinAccount, local_date_str: str,
                                   jitter_minutes: int) -> tuple[int, int]:
        """按「账号 ID + 当地日期」确定性派生当日苏醒延后秒数与入睡提前秒数。
        同账号当天多次轮询保持稳定，不同账号、不同日期彼此错峰，彻底消除 08:00:00 齐发。"""
        max_sec = max(0, min(120, int(jitter_minutes or 0))) * 60
        if max_sec <= 0:
            return 0, 0
        seed_raw = f"circadian|{getattr(account, 'id', 0)}|{local_date_str}".encode("utf-8")
        digest = hashlib.sha256(seed_raw).digest()
        wake_delay = int.from_bytes(digest[:4], "big") % (max_sec + 1)
        sleep_shift = (int.from_bytes(digest[4:8], "big") % (max_sec + 1)) - (max_sec // 2)
        return wake_delay, sleep_shift

    def _in_active_window(self, account: DouyinAccount, now: datetime) -> bool:
        engine = self.cfg.engine
        if not self.policy.enabled or not engine.quiet_hours_enabled:
            return True
        start, end = int(engine.active_hours_start), int(engine.active_hours_end)
        if end <= start:
            return True
        local = now.replace(tzinfo=timezone.utc).astimezone(self._timezone(account))
        jitter_min = int(getattr(engine, "quiet_hours_wake_jitter_minutes", 0) or 0)
        wake_sec, sleep_sec = self._circadian_offsets_seconds(
            account, local.strftime("%Y-%m-%d"), jitter_min
        )
        sec_of_day = local.hour * 3600 + local.minute * 60 + local.second
        start_sec = max(0, min(86399, start * 3600 + wake_sec))
        if end <= 24:
            end_sec = max(start_sec + 600, min(86400, end * 3600 + sleep_sec))
            return start_sec <= sec_of_day < end_sec
        wrap_end_sec = max(0, min(86399, (end - 24) * 3600 + sleep_sec))
        return sec_of_day >= start_sec or sec_of_day < wrap_end_sec

    def _next_active_window_start_utc(self, account: DouyinAccount, now: datetime) -> datetime:
        engine = self.cfg.engine
        tz = self._timezone(account)
        local = now.replace(tzinfo=timezone.utc).astimezone(tz)
        jitter_min = int(getattr(engine, "quiet_hours_wake_jitter_minutes", 0) or 0)
        base_hour = max(0, min(23, int(engine.active_hours_start)))
        for day_offset in (0, 1):
            day = (local + timedelta(days=day_offset)).replace(
                hour=base_hour, minute=0, second=0, microsecond=0
            )
            wake_sec, _ = self._circadian_offsets_seconds(
                account, day.strftime("%Y-%m-%d"), jitter_min
            )
            candidate = day + timedelta(seconds=wake_sec)
            if candidate > local:
                return candidate.astimezone(timezone.utc).replace(tzinfo=None)
        fallback = (local + timedelta(days=1)).replace(
            hour=base_hour, minute=0, second=0, microsecond=0
        )
        return fallback.astimezone(timezone.utc).replace(tzinfo=None)

    def _limits(self, kind: OperationKind) -> tuple[int, int, int]:
        p = self.policy
        if kind == OperationKind.COMMENT:
            configured = (p.comment_min_gap_seconds, p.comment_hourly_cap,
                          p.comment_daily_cap)
            return self._effective_limits(kind, configured)
        if kind == OperationKind.SOCIAL:
            configured = (p.social_min_gap_seconds, p.social_hourly_cap,
                          p.social_daily_cap)
            return self._effective_limits(kind, configured)
        if kind == OperationKind.DM:
            configured = (p.dm_min_gap_seconds, p.dm_hourly_cap, p.dm_daily_cap)
            return self._effective_limits(kind, configured)
        if kind == OperationKind.PUBLISH:
            configured = (p.publish_min_gap_seconds, p.publish_hourly_cap,
                          p.publish_daily_cap)
            return self._effective_limits(kind, configured)
        if kind == OperationKind.READ_HEAVY:
            return p.read_heavy_gap_seconds, 0, 0
        if kind == OperationKind.READ_LIGHT:
            return p.read_light_gap_seconds, 0, 0
        return 0, 0, 0

    def _effective_limits(
        self, kind: OperationKind, configured: tuple[int, int, int],
    ) -> tuple[int, int, int]:
        if self._is_custom_mode():
            return configured
        hard_gap, hard_hourly, hard_daily = self._CONSERVATIVE_LIMITS[kind]
        gap, hourly, daily = configured
        return (
            max(hard_gap, max(0, gap)),
            min(hard_hourly, hourly) if hourly > 0 else hard_hourly,
            min(hard_daily, daily) if daily > 0 else hard_daily,
        )

    def _shared_write_gap(self) -> int:
        configured = max(0, self.policy.shared_write_gap_seconds)
        if self._is_custom_mode():
            return configured
        return max(self._CONSERVATIVE_SHARED_WRITE_GAP, configured)

    def _combined_action_caps(self) -> tuple[int, int]:
        hourly = self.policy.combined_action_hourly_cap
        daily = self.policy.combined_action_daily_cap
        if self._is_custom_mode():
            return hourly, daily
        hard_hourly, hard_daily = self._CONSERVATIVE_COMBINED_ACTION_CAPS
        return (
            min(hard_hourly, hourly) if hourly > 0 else hard_hourly,
            min(hard_daily, daily) if daily > 0 else hard_daily,
        )

    def _network_concurrency(self) -> int:
        if self._is_custom_mode():
            return max(1, self.policy.network_group_concurrency)
        return 1

    def _is_custom_mode(self) -> bool:
        return str(self.policy.mode or "").strip().lower() == "custom"

    @staticmethod
    def _latest_success(session, account_id: int, kinds: list[str]) -> datetime | None:
        row = session.exec(
            select(RiskEvent)
            .where(RiskEvent.account_id == account_id)
            .where(RiskEvent.outcome == RiskCategory.SUCCESS.value)
            .where(RiskEvent.operation_kind.in_(kinds))
            .order_by(RiskEvent.occurred_at.desc())
        ).first()
        latest = row.occurred_at if row else None
        legacy: list[datetime] = []
        if OperationKind.COMMENT.value in kinds:
            value = session.exec(select(CommentTask.done_at)
                                 .where(CommentTask.account_id == account_id)
                                 .where(CommentTask.status == "done")
                                 .order_by(CommentTask.done_at.desc())).first()
            if value:
                legacy.append(value)
        if OperationKind.PUBLISH.value in kinds:
            publish_completed_at = func.coalesce(
                PublishTask.done_at, PublishTask.created_at)
            value = session.exec(select(publish_completed_at)
                                 .where(PublishTask.account_id == account_id)
                                 .where(PublishTask.status == "done")
                                 .order_by(publish_completed_at.desc())).first()
            if value:
                legacy.append(value)
        if OperationKind.DM.value in kinds:
            value = session.exec(select(AccountActionTask.done_at)
                                 .where(AccountActionTask.account_id == account_id)
                                 .where(AccountActionTask.status == "done")
                                 .where(AccountActionTask.action == "send_dm")
                                 .order_by(AccountActionTask.done_at.desc())).first()
            if value:
                legacy.append(value)
        if OperationKind.SOCIAL.value in kinds:
            value = session.exec(select(AccountActionTask.done_at)
                                 .where(AccountActionTask.account_id == account_id)
                                 .where(AccountActionTask.status == "done")
                                 .where(AccountActionTask.action != "send_dm")
                                 .order_by(AccountActionTask.done_at.desc())).first()
            if value:
                legacy.append(value)
        return max(([latest] if latest else []) + legacy, default=None)

    @staticmethod
    def _count_successes(session, account_id: int, kinds: list[str], since: datetime) -> int:
        event_count = len(session.exec(
            select(RiskEvent.id)
            .where(RiskEvent.account_id == account_id)
            .where(RiskEvent.outcome == RiskCategory.SUCCESS.value)
            .where(RiskEvent.operation_kind.in_(kinds))
            .where(RiskEvent.occurred_at >= since)
        ).all())
        legacy_count = 0
        if OperationKind.COMMENT.value in kinds:
            legacy_count += len(session.exec(
                select(CommentTask.id)
                .where(CommentTask.account_id == account_id)
                .where(CommentTask.status == "done")
                .where(CommentTask.done_at >= since)).all())
        if OperationKind.PUBLISH.value in kinds:
            publish_completed_at = func.coalesce(
                PublishTask.done_at, PublishTask.created_at)
            legacy_count += len(session.exec(
                select(PublishTask.id)
                .where(PublishTask.account_id == account_id)
                .where(PublishTask.status == "done")
                .where(publish_completed_at >= since)).all())
        if OperationKind.DM.value in kinds:
            legacy_count += len(session.exec(
                select(AccountActionTask.id)
                .where(AccountActionTask.account_id == account_id)
                .where(AccountActionTask.status == "done")
                .where(AccountActionTask.action == "send_dm")
                .where(AccountActionTask.done_at >= since)).all())
        if OperationKind.SOCIAL.value in kinds:
            legacy_count += len(session.exec(
                select(AccountActionTask.id)
                .where(AccountActionTask.account_id == account_id)
                .where(AccountActionTask.status == "done")
                .where(AccountActionTask.action != "send_dm")
                .where(AccountActionTask.done_at >= since)).all())
        # New code writes both the legacy task row and a RiskEvent. ``max``
        # reconstructs upgrade-day history without double-counting new writes.
        return max(event_count, legacy_count)

    def preflight(
        self,
        account_or_id: DouyinAccount | int | None,
        kind: OperationKind,
        *,
        now: datetime | None = None,
        allow_invalid_probe: bool = False,
        interactive_read: bool = False,
    ) -> RiskDecision:
        account_id = self._account_id(account_or_id)
        if not account_id:
            return RiskDecision(True)
        now = now or _utcnow()
        # Explicit adjacent UI reads may skip the normal read cadence, never
        # platform challenges, backoff, cooldown, recovery or session rests.
        interactive_read = interactive_read and kind in {
            OperationKind.READ_LIGHT, OperationKind.READ_HEAVY}

        with self._decision_lock, get_session() as session:
            account = self._load_account(session, account_or_id)
            if account is None:
                return RiskDecision(False, "账号不存在", signal="account_missing")
            if account.status == "invalid" and kind != OperationKind.LOGIN:
                if not allow_invalid_probe:
                    return RiskDecision(
                        False,
                        "账号登录态已失效，等待重新登录",
                        signal="auth_required",
                    )
                # A manual profile refresh is the recovery probe for accounts
                # that were marked invalid by an inconclusive login check.
                # A real auth failure still gets a 15-minute retry gap.
                if self.policy.enabled:
                    latest_auth = session.exec(
                        select(RiskEvent)
                        .where(RiskEvent.account_id == account_id)
                        .where(RiskEvent.outcome == RiskCategory.AUTH.value)
                        .order_by(RiskEvent.occurred_at.desc())
                        .limit(1)
                    ).first()
                    if latest_auth is not None:
                        next_at = latest_auth.occurred_at + timedelta(minutes=15)
                        if next_at > now:
                            return RiskDecision(
                                False,
                                "登录态校验失败后需等待再探测",
                                next_at,
                                "auth_probe_gap",
                            )
            if not self.policy.enabled:
                return RiskDecision(True)
            if kind != OperationKind.LOGIN:
                from .profiles import resolve_pool_proxy_row
                raw_proxy = str(account.proxy or "").strip()
                if raw_proxy:
                    if account.proxy_status in {
                        "bad", "auth_error", "blocked", "disabled"
                    }:
                        return RiskDecision(
                            False,
                            "账号当前绑定的代理不可用或已停用（可修复节点、更换代理，或清除代理改用直连）",
                            now + timedelta(minutes=5),
                            "proxy_unavailable",
                        )
                    pool_row = (
                        session.get(ProxyPool, account.proxy_id)
                        if getattr(account, "proxy_id", None)
                        else resolve_pool_proxy_row(session, raw_proxy)
                    )
                    if pool_row is not None and (
                        not pool_row.enabled
                        or pool_row.status in {"bad", "auth_error", "blocked", "disabled"}
                    ):
                        return RiskDecision(
                            False,
                            "代理池中该节点已停用或检测异常（可启用/修复节点，或为账号清除代理改用直连）",
                            now + timedelta(minutes=5),
                            "proxy_unavailable",
                        )
            state = self._state(session, account_id)
            if self._cooldown_active():
                if state.manual_review_required and kind != OperationKind.LOGIN:
                    detail = str(getattr(state, "last_risk_reason", "") or "").strip()
                    reason = "平台要求人工验证；请在账号浏览器中处理后前往「风控中心」解除锁定"
                    if detail:
                        reason = f"{reason}（原记录：{detail[:160]}）"
                    return RiskDecision(
                        False, reason,
                        signal="manual_review_required")
                if state.retry_not_before and state.retry_not_before > now \
                        and kind != OperationKind.LOGIN:
                    return RiskDecision(False, "网络异常后等待再尝试",
                                        state.retry_not_before, "network_backoff")
                if state.cooldown_until and state.cooldown_until > now:
                    return RiskDecision(
                        False,
                        f"账号处于平台风险冷却期，截止 {state.cooldown_until.isoformat(timespec='seconds')}",
                        state.cooldown_until,
                        "cooldown",
                    )

                if state.risk_level > 0 and kind != OperationKind.READ_LIGHT:
                    next_at = state.probe_only_until or state.cooldown_until or now
                    return RiskDecision(
                        False,
                        "账号处于渐进恢复阶段，仅允许轻量状态探测",
                        next_at,
                        "probe_only",
                    )

                if state.risk_level > 0 and kind == OperationKind.READ_LIGHT \
                        and state.last_recovery_at:
                    next_probe = state.last_recovery_at + timedelta(
                        seconds=max(1, self.policy.recovery_probe_gap_seconds))
                    if next_probe > now:
                        return RiskDecision(False, "恢复探测间隔未到", next_probe, "probe_gap")

            quiet_kinds = set(self._WRITE_KINDS)
            if (
                bool(getattr(self.cfg.engine, "quiet_hours_include_reads", False))
                and not interactive_read
                and not allow_invalid_probe
            ):
                quiet_kinds.update({OperationKind.READ_LIGHT, OperationKind.READ_HEAVY})
            if kind in quiet_kinds and not self._in_active_window(account, now):
                next_at = self._next_active_window_start_utc(account, now)
                return RiskDecision(False, "当前处于夜间休眠时段", next_at, "quiet_hours")

            kind_value = kind.value
            if kind in {OperationKind.READ_LIGHT, OperationKind.READ_HEAVY}:
                if self._pacing_active() and not interactive_read:
                    gap, _, _ = self._limits(kind)
                    latest = self._latest_success(session, account_id, [kind_value])
                    if latest and gap > 0:
                        next_at = latest + timedelta(seconds=gap)
                        if next_at > now:
                            return RiskDecision(False, "尚未达到该操作最小间隔", next_at, "kind_gap")
            elif kind in self._WRITE_KINDS and self._write_limits_active():
                gap, hourly_cap, daily_cap = self._limits(kind)
                latest = self._latest_success(session, account_id, [kind_value])
                if latest and gap > 0:
                    next_at = latest + timedelta(seconds=gap)
                    if next_at > now:
                        return RiskDecision(False, "尚未达到该操作最小间隔", next_at, "kind_gap")

                shared_gap = self._shared_write_gap()
                if state.last_write_at and shared_gap > 0:
                    next_at = state.last_write_at + timedelta(seconds=shared_gap)
                    if next_at > now:
                        return RiskDecision(False, "尚未达到账号共享写操作间隔", next_at,
                                            "shared_write_gap")

                if hourly_cap > 0:
                    count = self._count_successes(
                        session, account_id, [kind_value], now - timedelta(hours=1))
                    if count >= hourly_cap:
                        return RiskDecision(False, "已达到账号每小时操作上限",
                                            now + timedelta(hours=1), "hourly_cap")
                if daily_cap > 0:
                    day_start = self._local_day_start_utc(account, now)
                    count = self._count_successes(session, account_id, [kind_value], day_start)
                    if count >= daily_cap:
                        local = now.replace(tzinfo=timezone.utc).astimezone(self._timezone(account))
                        next_local = (local + timedelta(days=1)).replace(
                            hour=0, minute=0, second=0, microsecond=0)
                        next_at = next_local.astimezone(timezone.utc).replace(tzinfo=None)
                        return RiskDecision(False, "已达到账号每日操作上限", next_at,
                                            "daily_cap")

                if kind in (OperationKind.SOCIAL, OperationKind.DM):
                    action_kinds = [OperationKind.SOCIAL.value, OperationKind.DM.value]
                    combined_hourly_cap, combined_daily_cap = self._combined_action_caps()
                    hour_count = self._count_successes(
                        session, account_id, action_kinds, now - timedelta(hours=1))
                    if combined_hourly_cap > 0 and hour_count >= combined_hourly_cap:
                        return RiskDecision(False, "已达到账号每小时账号动作总上限",
                                            now + timedelta(hours=1), "combined_hourly_cap")
                    day_count = self._count_successes(
                        session, account_id, action_kinds,
                        self._local_day_start_utc(account, now))
                    if combined_daily_cap > 0 and day_count >= combined_daily_cap:
                        local = now.replace(tzinfo=timezone.utc).astimezone(
                            self._timezone(account))
                        next_local = (local + timedelta(days=1)).replace(
                            hour=0, minute=0, second=0, microsecond=0)
                        next_at = next_local.astimezone(timezone.utc).replace(tzinfo=None)
                        return RiskDecision(False, "已达到账号每日账号动作总上限",
                                            next_at, "combined_daily_cap")
            if self._pacing_active() and kind not in {OperationKind.LOGIN, OperationKind.DOWNLOAD}:
                for deadline, message, signal in (
                    (state.session_rest_until, "账号连续操作后休息中", "session_rest"),
                    (state.operation_not_before, "账号操作节奏等待中", "operation_pacing"),
                ):
                    if interactive_read and signal == "operation_pacing":
                        continue
                    if deadline and deadline > now:
                        return RiskDecision(False, message, deadline, signal)
            session.commit()
        return RiskDecision(True)

    def record_success(
        self,
        account_or_id: DouyinAccount | int,
        kind: OperationKind,
        *,
        now: datetime | None = None,
    ) -> None:
        if not self.policy.enabled:
            return
        account_id = self._account_id(account_or_id)
        if not account_id:
            return
        now = now or _utcnow()
        with self._decision_lock, get_session() as session:
            account = self._load_account(session, account_or_id)
            if account is None:
                return
            state = self._state(session, account_id)
            if self._pacing_active():
                self._record_pacing(state, kind, now)
            state.last_operation_at = now
            state.updated_at = now
            state.consecutive_network_failures = 0
            state.network_failure_key = ""
            if kind in self._WRITE_KINDS:
                state.last_write_at = now
            if kind == OperationKind.READ_HEAVY:
                state.last_heavy_read_at = now
            if state.retry_not_before and state.retry_not_before <= now:
                state.retry_not_before = None
            if self._cooldown_active() and state.risk_level > 0 \
                    and kind == OperationKind.READ_LIGHT \
                    and not state.manual_review_required:
                gap = max(1, self.policy.recovery_probe_gap_seconds)
                if state.last_recovery_at is None \
                        or (now - state.last_recovery_at).total_seconds() >= gap:
                    state.recovery_successes += 1
                    state.last_recovery_at = now
                    if state.recovery_successes >= max(1, self.policy.recovery_successes):
                        state.risk_level = max(0, state.risk_level - 1)
                        state.consecutive_risk = state.risk_level
                        state.recovery_successes = 0
                        if state.risk_level == 0:
                            state.cooldown_until = None
                            state.probe_only_until = None
                            state.verification_url = ""
                            account.write_paused_until = None
                            account.write_pause_reason = ""
            session.add(RiskEvent(
                account_id=account_id,
                network_key=network_key(account.proxy, getattr(account, "exit_ip", "")),
                operation_kind=kind.value,
                outcome=RiskCategory.SUCCESS.value,
                occurred_at=now,
            ))
            session.add(state)
            session.add(account)
            session.commit()

    def record_failure(
        self,
        account_or_id: DouyinAccount | int,
        kind: OperationKind,
        error: object,
        *,
        status_code: int | None = None,
        payload: object = None,
        verification_url: str = "",
        now: datetime | None = None,
    ) -> FailureDecision:
        account_id = self._account_id(account_or_id)
        category, signal = classify_platform_error(error, status_code, payload)
        if not self.policy.enabled:
            return FailureDecision(category, signal, controlled=False)
        now = now or _utcnow()
        if not account_id:
            return FailureDecision(category, signal)

        next_at: datetime | None = None
        with self._decision_lock, get_session() as session:
            account = self._load_account(session, account_or_id)
            if account is None:
                return FailureDecision(category, signal)
            state = self._state(session, account_id)
            if self._pacing_active():
                self._record_pacing(state, kind, now)
            state.last_operation_at = now
            state.updated_at = now
            if category == RiskCategory.RISK:
                state.consecutive_network_failures = 0
                state.network_failure_key = ""
                if self._cooldown_active():
                    state.risk_level = min(4, max(1, state.risk_level + 1))
                    state.consecutive_risk += 1
                    state.recovery_successes = 0
                    state.last_recovery_at = None
                    steps = self.policy.cooldown_steps_seconds or [1800, 7200, 21600, 86400]
                    index = min(state.risk_level - 1, len(steps) - 1)
                    next_at = now + timedelta(seconds=max(1, int(steps[index])))
                    state.cooldown_until = next_at
                    state.probe_only_until = next_at
                    state.last_risk_at = now
                    state.last_risk_reason = str(error or signal).strip()[:240]
                    resolved_vurl = extract_verification_url(
                        error,
                        getattr(account, "platform", ""),
                        fallback_url=verification_url,
                    )
                    if resolved_vurl:
                        state.verification_url = resolved_vurl
                    if self._needs_manual_review(error, signal):
                        state.manual_review_required = True
                        state.manual_review_reason = (
                            "平台安全验证待处理；请点「去验证」在对应风控页面完成验证并关窗后，再人工解除暂停"
                            if state.verification_url
                            else "平台安全验证待处理；请在账号浏览器完成验证后人工解除暂停"
                        )
                    account.write_paused_until = next_at
                    account.write_pause_reason = state.last_risk_reason
            elif category == RiskCategory.NETWORK:
                if self._cooldown_active():
                    extra = (
                        self._rng.uniform(0, max(0, min(
                            300, int(self.policy.network_retry_jitter_seconds))))
                        if self._jitter_active() else 0.0
                    )
                    next_at = now + timedelta(seconds=300 + extra)
                    state.retry_not_before = max(state.retry_not_before or next_at, next_at)
                    next_at = state.retry_not_before
                proxy_failure = bool(account.proxy) and signal in {
                    "network_failure", "proxy_auth"}
                current_key = network_key(account.proxy) if proxy_failure else ""
                if not proxy_failure:
                    state.consecutive_network_failures = 0
                    state.network_failure_key = ""
                elif state.network_failure_key == current_key:
                    state.consecutive_network_failures += 1
                else:
                    state.network_failure_key = current_key
                    state.consecutive_network_failures = 1
                if proxy_failure and state.consecutive_network_failures >= 2:
                    unavailable_status = (
                        "auth_error" if signal == "proxy_auth" else "bad")
                    account.proxy_status = unavailable_status
                    account_proxy = normalize_proxy(account.proxy)
                    for proxy_row in session.exec(select(ProxyPool)).all():
                        if normalize_proxy(proxy_row.url) == account_proxy:
                            proxy_row.status = unavailable_status
                            proxy_row.last_checked_at = now
                            session.add(proxy_row)
            elif category == RiskCategory.AUTH:
                state.consecutive_network_failures = 0
                state.network_failure_key = ""
                account.status = "invalid"
                next_at = now + timedelta(minutes=15)
            else:
                state.consecutive_network_failures = 0
                state.network_failure_key = ""
            event = RiskEvent(
                account_id=account_id,
                network_key=network_key(account.proxy, getattr(account, "exit_ip", "")),
                operation_kind=kind.value,
                outcome=category.value,
                signal=signal,
                detail=str(error or signal).strip()[:240],
                occurred_at=now,
            )
            session.add(event)
            session.flush()
            if category == RiskCategory.RISK and self._network_guard_active():
                group_until = self._apply_network_group_circuit_breaker(
                    session, account, now=now)
                if group_until is not None \
                        and (next_at is None or group_until > next_at):
                    next_at = group_until
            session.add(state)
            session.add(account)
            session.commit()
        return FailureDecision(category, signal, next_at)

    def clear_account(self, account_id: int, *, reason: str = "人工检查完成",
                      actor: str = "local-ui") -> None:
        with self._decision_lock, get_session() as session:
            state = session.get(AccountRiskState, account_id)
            if state:
                state.manual_review_required = False
                state.manual_review_reason = ""
                state.verification_url = ""
                state.retry_not_before = None
                state.operation_not_before = None
                state.session_rest_until = None
                state.session_operation_count = 0
                state.risk_level = 0
                state.cooldown_until = None
                state.probe_only_until = None
                state.consecutive_risk = 0
                state.consecutive_network_failures = 0
                state.network_failure_key = ""
                state.recovery_successes = 0
                state.last_risk_reason = ""
                state.last_recovery_at = None
                state.updated_at = _utcnow()
                session.add(state)
            account = session.get(DouyinAccount, account_id)
            if account:
                account.write_paused_until = None
                account.write_pause_reason = ""
                session.add(account)
            session.add(RiskEvent(
                account_id=account_id,
                network_key=network_key(account.proxy) if account else "direct",
                operation_kind=OperationKind.READ_LIGHT.value,
                outcome="manual",
                signal="risk_cleared",
                detail=(f"{actor} 解除账号风控状态：{reason}".strip())[:240],
                occurred_at=_utcnow(),
            ))
            session.commit()

    def next_write_at(self, account_id: int) -> datetime | None:
        """Return the earliest known time any write may pass shared gates."""
        if not self.policy.enabled:
            return None
        with self._decision_lock, get_session() as session:
            state = session.get(AccountRiskState, account_id)
            if state is None:
                return None
            candidates: list[datetime] = []
            if self._cooldown_active():
                for value in (state.cooldown_until, state.retry_not_before):
                    if value is not None:
                        candidates.append(value)
            if self._pacing_active():
                for value in (state.operation_not_before, state.session_rest_until):
                    if value is not None:
                        candidates.append(value)
            if self._write_limits_active() and state.last_write_at is not None:
                shared_gap = self._shared_write_gap()
                if shared_gap > 0:
                    candidates.append(
                        state.last_write_at + timedelta(seconds=shared_gap))
            return max(candidates) if candidates else None

    def prune_events(self, *, now: datetime | None = None) -> int:
        cutoff = (now or _utcnow()) - timedelta(
            days=max(1, self.policy.event_retention_days))
        removed = 0
        with self._decision_lock, get_session() as session:
            rows = session.exec(select(RiskEvent).where(
                RiskEvent.occurred_at < cutoff)).all()
            for row in rows:
                session.delete(row)
                removed += 1
            session.commit()
        return removed

    @asynccontextmanager
    async def network_guard(self, account_or_id: DouyinAccount | int | None):
        if not self.policy.enabled or not self._network_guard_active():
            yield "disabled"
            return
        proxy = ""
        exit_ip = ""
        if not isinstance(account_or_id, (int, type(None))) \
                and hasattr(account_or_id, "proxy"):
            proxy = getattr(account_or_id, "proxy", "") or ""
            exit_ip = getattr(account_or_id, "exit_ip", "") or ""
        else:
            account_id = self._account_id(account_or_id)
            if account_id:
                with get_session() as session:
                    account = session.get(DouyinAccount, account_id)
                    proxy = account.proxy if account else ""
                    exit_ip = getattr(account, "exit_ip", "") if account else ""
        key = network_key(proxy, exit_ip)
        with self._network_lock_guard:
            sem = self._network_locks.get(key)
            if sem is None:
                sem = asyncio.Semaphore(self._network_concurrency())
                self._network_locks[key] = sem
        async with sem:
            yield key
