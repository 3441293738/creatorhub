"""多平台监控、发布与社交互动调度引擎核心编排器（生命周期、风控闸门与主调度循环）。"""
from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta
from typing import Optional
import asyncio
import json
import random
import time

from sqlalchemy import or_
from sqlmodel import select

from app.account_lifecycle import AccountUnavailableError
from app.browser import BrowserManager
from app.config import Config
from app.db import get_session
from app.engine.collection import KeywordCollector
from app.engine.dm_automation import XhsDmAutomation
from app.engine.downloader import Downloader
from app.engine.monitor_helpers import _AccountCheckBusy, _WRITE_SUBMIT_PREFIX, log
from app.models import AccountActionTask, CommentTask, CommentWatch, ContentRecord, DanmakuWatch, DouyinAccount, FeedWork, KeywordCollectionContent, KeywordCollectionJob, MonitorTarget, PublishTask
from app.operations import record_account_operation
from app.platforms.xhs import XhsApiError
from app.profiles import account_requires_dedicated_proxy, pick_ephemeral_proxy, resolve_pool_proxy_row
from app.progress_hub import progress_hub
from app.services.task_liveness import is_task_live
from app.services.task_rules import has_collection_session
from app.risk import OperationKind, RiskCategory, RiskController, classify_platform_error
from app.engine.action_jobs import ActionJobMixin
from app.engine.comment_rules_runner import CommentRuleRunnerMixin
from app.engine.comment_task_runner import CommentTaskRunnerMixin
from app.engine.comment_watches import CommentWatchMixin
from app.engine.comment_watches_ext import CommentWatchPlatformsMixin
from app.engine.danmaku_watches import DanmakuWatchMixin
from app.engine.download_jobs import MediaDownloadMixin
from app.engine.feed_downloads import FeedDownloadMixin
from app.engine.feed_watches import FeedWatchMixin
from app.engine.growth_watches import GrowthWatchMixin
from app.engine.health_probes import HealthProbeMixin
from app.engine.publish_jobs import PublishJobMixin
from app.engine.target_scans import TargetScanMixin
from app.engine.target_scans_notes import NoteTargetScanMixin
from app.engine.target_scans_social import SocialTargetScanMixin
from app.engine.work_sync import WorkSyncMixin


class MonitorEngine(
    HealthProbeMixin,
    TargetScanMixin,
    SocialTargetScanMixin,
    NoteTargetScanMixin,
    DanmakuWatchMixin,
    GrowthWatchMixin,
    FeedWatchMixin,
    FeedDownloadMixin,
    CommentWatchMixin,
    WorkSyncMixin,
    CommentWatchPlatformsMixin,
    PublishJobMixin,
    CommentRuleRunnerMixin,
    ActionJobMixin,
    CommentTaskRunnerMixin,
    MediaDownloadMixin,
):
    def __init__(self, cfg: Config, browser: BrowserManager):
        self.cfg = cfg
        self.browser = browser
        self.downloader = Downloader(
            cfg.engine.media_dir, cfg.engine.user_agent,
            cfg.engine.download_timeout_seconds,
        )
        self.keyword_collector = KeywordCollector(cfg, browser, self.downloader)
        self.dm_automation = XhsDmAutomation(cfg, browser)
        self.dm_automation.set_wake_callback(self._on_xhs_dm_wake)
        self._dm_poll_locks: dict[int, asyncio.Lock] = {}
        self._dm_event_sink = None
        self._sem = asyncio.Semaphore(cfg.engine.worker_pool_size)
        # 限制并发抓取的目标数(多个浏览器上下文并行,但不无限开)
        self._scan_sem = asyncio.Semaphore(max(1, cfg.engine.scan_concurrency))
        # 同一时刻最多并发活跃的账号数(错峰,降低"多号同时活跃"特征)
        self._active_sem = asyncio.Semaphore(max(1, cfg.engine.active_accounts))
        self._inflight: set = set()           # 正在抓取的目标,避免同目标并发
        self._publish_sem = asyncio.Semaphore(1)      # 有头浏览器发布串行(防止多窗抢焦点)
        self._api_publish_sem = asyncio.Semaphore(3)  # 纯 API 发布独立并发通道
        self._publishing: set[int] = set()
        self._publish_stages: dict[int, str] = {}
        self._publish_worker_task: Optional[asyncio.Task] = None
        self._commenting: set[int] = set()         # 正在执行的评论任务 id
        self._actioning: set[int] = set()           # 正在执行的写操作任务 id
        self._collection_tasks: dict[int, asyncio.Task] = {}  # 一次性关键词采集
        self._content_download_tasks: dict[int, asyncio.Task] = {}  # 监控作品媒体下载协程
        self._canceled_content_downloads: set[int] = set()          # 用户显式取消的单条监控下载 id
        self._last_acct_check = 0.0   # 最近一次巡检数据库到期账号的时间(monotonic)
        self._last_shipinhao_check = 0.0  # 兼容保留字段；各平台到期统一按持久化时间戳计算
        self._pending_account_checks: set[int] = set()
        self._keepalive_attempt_cooldown: dict[int, float] = {}
        self._bili_browser_refresh_at: dict[int, float] = {}
        self._geo_checked: dict = {}          # account_id -> 已校验过地区的代理(避免重复探测)
        self.risk = RiskController(cfg)
        self._last_risk_prune_day = None
        self._task: Optional[asyncio.Task] = None
        self._last_loop_tick_at: Optional[datetime] = None
        self._loop_tick_count: int = 0
        self._running = False

    async def _xhs_gap(self, seconds: float | None = None) -> None:
        base = max(0.0, float(
            self.cfg.engine.xhs_item_gap_seconds
            if seconds is None else seconds))
        if not base:
            return
        jitter = min(1.0, max(
            0.0, float(self.cfg.engine.xhs_request_jitter or 0.0)))
        await asyncio.sleep(base * random.uniform(1.0, 1.0 + jitter))

    def _xhs_browser_reads_enabled(self, identity_or_account=None) -> bool:
        if not callable(getattr(self.browser, "visible_page", None)):
            return False
        if self.cfg.engine.xhs_read_mode == "browser":
            return True
        if identity_or_account is not None:
            resolver = getattr(self.browser, "effective_browser_backend", None)
            if callable(resolver):
                try:
                    if resolver(identity_or_account) == "adspower":
                        return True
                except Exception:
                    pass
            elif str(getattr(identity_or_account, "browser_backend", "") or "").strip().lower() == "adspower":
                return True
            if (
                bool(getattr(self.cfg.engine, "xhs_publish_role_force_browser", True))
                and str(getattr(identity_or_account, "account_role", "") or "").strip().lower() == "publish"
            ):
                return True
        return False

    def _xhs_effective_read_mode(self, identity_or_account=None) -> str:
        """解析小红书实际读取模式(hybrid/api/browser)；发布主号与 AdsPower 账号强制走浏览器。"""
        if self._xhs_browser_reads_enabled(identity_or_account):
            return "browser"
        configured = str(getattr(self.cfg.engine, "xhs_read_mode", "hybrid") or "hybrid").strip().lower()
        if configured not in {"hybrid", "api", "browser"}:
            configured = "hybrid"
        if configured == "browser":
            return "browser" if callable(getattr(self.browser, "visible_page", None)) else "api"
        return configured

    def _rednote_effective_read_mode(self, identity_or_account=None) -> str:
        """解析海外小红书实际读取模式(hybrid/api/browser)；发布主号与 AdsPower 账号强制走浏览器。"""
        configured = str(getattr(self.cfg.engine, "rednote_read_mode", "hybrid") or "hybrid").strip().lower()
        if configured not in {"hybrid", "api", "browser"}:
            configured = "hybrid"
        if identity_or_account is not None and callable(getattr(self.browser, "visible_page", None)):
            resolver = getattr(self.browser, "effective_browser_backend", None)
            if callable(resolver):
                try:
                    if resolver(identity_or_account) == "adspower":
                        return "browser"
                except Exception:
                    pass
            elif str(getattr(identity_or_account, "browser_backend", "") or "").strip().lower() == "adspower":
                return "browser"
            if (
                bool(getattr(self.cfg.engine, "xhs_publish_role_force_browser", True))
                and str(getattr(identity_or_account, "account_role", "") or "").strip().lower() == "publish"
            ):
                return "browser"
        return configured

    def _twitter_effective_read_mode(self, identity_or_account=None) -> str:
        """解析 X (Twitter) 实际读取模式；发布主号与 AdsPower 账号默认走隔离浏览器，避免与裸 HTTP 混跑。"""
        configured = str(getattr(self.cfg.engine, "twitter_read_mode", "hybrid") or "hybrid").strip().lower()
        if configured not in {"hybrid", "api", "browser"}:
            configured = "hybrid"
        if identity_or_account is not None and self.browser is not None:
            resolver = getattr(self.browser, "effective_browser_backend", None)
            if callable(resolver):
                try:
                    if resolver(identity_or_account) == "adspower":
                        return "browser"
                except Exception:
                    pass
            elif str(getattr(identity_or_account, "browser_backend", "") or "").strip().lower() == "adspower":
                return "browser"
            if (
                bool(getattr(self.cfg.engine, "twitter_publish_role_force_browser", True))
                and str(getattr(identity_or_account, "account_role", "") or "").strip().lower() == "publish"
            ):
                return "browser"
        return configured

    def _direct_request_ua(self, identity_or_account) -> str:
        if identity_or_account is None:
            return self.cfg.engine.user_agent
        target = identity_or_account
        if not hasattr(target, "key"):
            builder = getattr(self.browser, "identity_for", None)
            if callable(builder):
                try:
                    target = builder(target)
                except Exception:
                    pass
        resolver = getattr(self.browser, "direct_request_user_agent", None)
        if callable(resolver):
            try:
                return resolver(target)
            except Exception:
                pass
        return str(getattr(target, "ua", "") or self.cfg.engine.user_agent)

    @staticmethod
    def _raise_severe_xhs_read_error(error) -> None:
        if not error:
            return
        category, signal = classify_platform_error(error)
        if signal == "browser_closed":
            if isinstance(error, BaseException):
                raise error
            raise RuntimeError(str(error))
        if category not in {
                RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
            return
        if isinstance(error, BaseException):
            raise error
        raise XhsApiError(
            str(error), category=category.value,
            signal=signal or "browser_read_error")

    @staticmethod
    def _raise_if_fatal_work_error(error) -> None:
        """在创作者多作品遍历循环中遇到账号级风控/登录失效/手动关窗时立即中止剩余作品。"""
        if not error or error in {"empty", "api_empty_comments", "api_empty_timeline"}:
            return
        category, signal = classify_platform_error(error)
        if category in {RiskCategory.RISK, RiskCategory.AUTH} or signal == "browser_closed":
            if isinstance(error, BaseException):
                raise error
            raise RuntimeError(str(error))

    def start(self):
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())
            log.info("监控引擎已启动")

    def recover_interrupted_tasks(self, *, now: datetime | None = None,
                                  delay_seconds: int = 300) -> int:
        """启动时立即回收；运行中仅回收连续两次巡检都没有协程认领的任务。"""
        previous = getattr(self, "_missing_owners", set())
        missing = set()
        recovered = []

        def abandoned(queue, row, status):
            if is_task_live(self, queue, row):
                return False
            created = row.first_seen_at if queue == "feed_downloads" else row.created_at
            key = (queue, row.id, status, created)
            if self._running and key not in previous:
                missing.add(key)
                return False
            return True

        with get_session() as s:
            for model, transient, queue, prefix in (
                    (CommentTask, "doing", "comments", "comment"),
                    (AccountActionTask, "doing", "actions", "action"),
                    (PublishTask, "publishing", "publishes", "publish")):
                rows = s.exec(select(model).where(model.status == transient)).all()
                for row in rows:
                    if not abandoned(queue, row, transient):
                        continue
                    # Not every platform adapter can durably signal the exact
                    # submit boundary. A missing marker is not proof of no
                    # submission, including for legacy API-mode writes.
                    row.status = "uncertain"
                    row.scheduled_at = None
                    if hasattr(row, "done_at"):
                        row.done_at = None
                    self._clear_row_block(row)
                    row.error = (
                        "服务重启/中断时任务正在执行，结果需到平台核对；"
                        "任务不会自动重试")
                    s.add(row)
                    recovered.append(f"{prefix}:{row.id}")
            for job in s.exec(
                    select(KeywordCollectionJob)
                    .where(KeywordCollectionJob.status == "running")).all():
                if is_task_live(self, "collections", job):
                    continue
                if job.cancel_requested:
                    job.status = "canceled"
                    job.current_step = "已取消"
                    job.finished_at = now or datetime.utcnow()
                else:
                    job.status = "pending"
                    job.current_step = "任务中断，等待继续"
                    job.started_at = None
                    job.finished_at = None
                s.add(job)
                recovered.append(f"collection:{job.id}")
            # 缺少原下载上下文时只保留记录，不把未知状态的下载重新送进自动重试。
            for model, queue, prefix in (
                    (ContentRecord, "monitor_downloads", "content"),
                    (KeywordCollectionContent, "collection_downloads", "collection"),
                    (FeedWork, "feed_downloads", "feed")):
                rows = s.exec(select(model).where(
                    model.download_status.in_(("pending", "downloading")))).all()
                for row in rows:
                    if not abandoned(queue, row, row.download_status):
                        continue
                    if model is ContentRecord:
                        row.download_status = "skipped"
                        row.next_retry_at = None
                        row.error = row.error or "下载已中断，可在作品记录中重新下载"
                    elif model is KeywordCollectionContent:
                        row.download_status = "failed"
                        row.error = row.error or "下载已中断，可重新下载"
                    else:
                        row.download_status = "failed"
                        row.download_error = row.download_error or "下载已中断，可重新下载"
                    recovered.append(f"download:{prefix}:{row.id}")
            if recovered:
                s.commit()
        self._missing_owners = missing
        for key in recovered:
            progress_hub.remove(key)
        return len(recovered)

    @staticmethod
    def _mark_write_submit(model, task_id: int, *, channel: str = "browser") -> None:
        """Durably mark the no-retry boundary before one click or API POST."""
        if channel not in {"browser", "api"}:
            raise ValueError("未知的提交通道")
        with get_session() as s:
            row = s.get(model, task_id)
            if row is None:
                raise RuntimeError("待提交任务已不存在")
            row.error = _WRITE_SUBMIT_PREFIX + channel
            s.add(row)
            s.commit()

    async def stop(self):
        self._running = False
        if self._task:
            task = self._task
            task.cancel()
            if task is not asyncio.current_task():
                await asyncio.gather(task, return_exceptions=True)
            self._task = None
        if self._publish_worker_task:
            pub_task = self._publish_worker_task
            pub_task.cancel()
            if pub_task is not asyncio.current_task():
                await asyncio.gather(pub_task, return_exceptions=True)
            self._publish_worker_task = None
        tasks = list(self._collection_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._collection_tasks.clear()
        dl_tasks = [
            t for t in self._content_download_tasks.values()
            if not t.done() and t is not asyncio.current_task()
        ]
        for t in dl_tasks:
            t.cancel()
        if dl_tasks:
            await asyncio.gather(*dl_tasks, return_exceptions=True)
        self._content_download_tasks.clear()
        col_dl_map = getattr(self.keyword_collector, "_collection_download_tasks", None) or {}
        col_dl_tasks = [
            t for t in col_dl_map.values()
            if not t.done() and t is not asyncio.current_task()
        ]
        for t in col_dl_tasks:
            t.cancel()
        if col_dl_tasks:
            await asyncio.gather(*col_dl_tasks, return_exceptions=True)
        if isinstance(col_dl_map, dict):
            col_dl_map.clear()
        feed_dl_map = getattr(self, "_feed_download_tasks", None) or {}
        feed_dl_tasks = [
            t for t in set(feed_dl_map.values())
            if not t.done() and t is not asyncio.current_task()
        ]
        for t in feed_dl_tasks:
            t.cancel()
        if feed_dl_tasks:
            await asyncio.gather(*feed_dl_tasks, return_exceptions=True)
        if isinstance(feed_dl_map, dict):
            feed_dl_map.clear()
        await self.dm_automation.stop()

    def set_dm_event_sink(self, sink) -> None:
        self._dm_event_sink = sink

    def _publish_dm_events(self, result: dict) -> None:
        if not callable(self._dm_event_sink):
            return
        for event in result.get("events") or []:
            try:
                self._dm_event_sink(int(event.get("account_id") or 0), event)
            except Exception:
                log.exception("publish XHS DM event failed")

    # ── 账号隔离调度 ──
    @staticmethod
    def _load_account(account_id):
        if not account_id:
            return None
        with get_session() as s:
            return s.get(DouyinAccount, account_id)

    @asynccontextmanager
    async def _operation_guard(self, account_id, kind: OperationKind,
                               fallback_key: str = "", operation_target=None,
                               skip_busy: bool = False,
                               use_scan_sem: bool = False):
        """Serialize by account profile first, then network exit, scan cap and global active limit.

        Acquiring the per-account Profile lock BEFORE `network_guard`, `_scan_sem`
        and `_active_sem` ensures that waiting on a single account with a
        manually-opened browser window never holds shared exit or concurrency
        semaphores hostage for other accounts.
        Acquiring `network_guard` BEFORE `_scan_sem` and `_active_sem` prevents
        multiple accounts sharing one exit (e.g. `"direct"` or a shared proxy)
        from occupying scan/active slots while queued behind that exit and
        starving accounts on independent proxies.
        """
        account = operation_target or self._load_account(account_id)
        key = f"acc:{account_id}" if account_id else (fallback_key or "anon")
        lock = self.browser.lock_for(key)
        if skip_busy and lock.locked():
            raise _AccountCheckBusy()
        scan_sem = getattr(self, "_scan_sem", None) if use_scan_sem else None
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(lock)
            await stack.enter_async_context(self.risk.network_guard(account))
            if scan_sem is not None:
                await stack.enter_async_context(scan_sem)
            await stack.enter_async_context(self._active_sem)
            if account_id and self._load_account(account_id) is None:
                raise AccountUnavailableError("绑定账号已删除，操作已停止")
            yield account

    def _fail_missing_account_task(self, model, task_id: int) -> dict:
        with get_session() as session:
            row = session.get(model, task_id)
            if row and row.status in {"pending", "failed"}:
                row.status = "failed"
                row.scheduled_at = None
                self._clear_row_block(row)
                row.error = "绑定账号已删除，请重新选择账号"
                session.add(row)
                session.commit()
        return {"ok": False, "error": "account_missing"}

    @asynccontextmanager
    async def operation_guard(self, account_id, kind: OperationKind,
                              fallback_key: str = "", operation_target=None):
        """Public unified gate for platform operations owned by API routes."""
        async with self._operation_guard(
                account_id, kind, fallback_key, operation_target) as account:
            yield account

    @asynccontextmanager
    async def _account_guard(self, account_id, fallback_key: str = ""):
        """Compatibility wrapper for read call sites not converted yet."""
        async with self._operation_guard(
                account_id, OperationKind.READ_LIGHT, fallback_key) as account:
            yield account

    async def _guarded_read_dict(self, account_id, kind: OperationKind,
                                 fallback_key: str, operation, *,
                                 interactive_read: bool = False,
                                 use_scan_sem: bool = False) -> dict:
        """Run one read through its budget and persist the logical outcome."""
        decision = self.risk.preflight(
            account_id, kind, interactive_read=interactive_read)
        if not decision.allowed:
            return {
                "ok": True,
                "skipped": True,
                "reason": decision.reason,
                "signal": decision.signal,
                "next_allowed_at": (
                    decision.next_allowed_at.isoformat()
                    if decision.next_allowed_at else None),
            }
        try:
            async with self._operation_guard(
                    account_id, kind, fallback_key=fallback_key,
                    use_scan_sem=use_scan_sem):
                decision = self.risk.preflight(
                    account_id, kind, interactive_read=interactive_read)
                if not decision.allowed:
                    return {
                        "ok": True,
                        "skipped": True,
                        "reason": decision.reason,
                        "signal": decision.signal,
                        "next_allowed_at": (
                            decision.next_allowed_at.isoformat()
                            if decision.next_allowed_at else None),
                    }
                result = await operation()
                error = result.get("error")
                if account_id:
                    if result.get("ok") and not result.get("skipped"):
                        self.risk.record_success(account_id, kind)
                        if hasattr(self, "_stamp_active"):
                            self._stamp_active(account_id)
                    elif error:
                        self.risk.record_failure(
                            account_id, kind, error,
                            verification_url=str(result.get("verification_url") or ""))
                if isinstance(error, BaseException):
                    result = dict(result)
                    result["error"] = str(error)
        except Exception as exc:
            if account_id:
                self.risk.record_failure(
                    account_id, kind, exc,
                    verification_url=str(getattr(exc, "verification_url", "") or ""))
            raise
        return result

    async def guarded_read_pair(self, account_id, kind: OperationKind,
                                fallback_key: str, operation, *, empty_result,
                                allow_invalid_probe: bool = False,
                                interactive_read: bool = False):
        """Budget a direct read returning ``(payload, error)``."""
        decision = self.risk.preflight(
            account_id, kind,
            allow_invalid_probe=allow_invalid_probe,
            interactive_read=interactive_read)
        if not decision.allowed:
            return empty_result, f"risk_deferred:{decision.reason}"
        try:
            async with self._operation_guard(
                    account_id, kind, fallback_key=fallback_key):
                decision = self.risk.preflight(
                    account_id, kind,
                    allow_invalid_probe=allow_invalid_probe,
                    interactive_read=interactive_read)
                if not decision.allowed:
                    return empty_result, f"risk_deferred:{decision.reason}"
                payload, error = await operation()
                if account_id and not str(error or "").startswith("risk_deferred:"):
                    if not error or error == "empty":
                        self.risk.record_success(account_id, kind)
                    else:
                        self.risk.record_failure(account_id, kind, error)
                if isinstance(error, BaseException):
                    error = str(error)
        except Exception as exc:
            if account_id:
                self.risk.record_failure(account_id, kind, exc)
            return empty_result, repr(exc)
        return payload, error

    async def guarded_interactive_read_pair(
            self, account_id, kind: OperationKind, fallback_key: str,
            operation, *, empty_result):
        """Keep adjacent UI reads responsive, but honor every hard risk hold."""
        return await self.guarded_read_pair(
            account_id, kind, fallback_key, operation,
            empty_result=empty_result, interactive_read=True)

    def _anon_identity_proxy(self, platform: str = "", *, session=None):
        """为未绑定账号的匿名公开抓取分配代理池出口与平台匹配的临时浏览器身份。"""
        proxy = ""
        try:
            if session is not None:
                proxy = pick_ephemeral_proxy(session, self.cfg, platform=platform)
            else:
                with get_session() as s:
                    proxy = pick_ephemeral_proxy(s, self.cfg, platform=platform)
        except Exception:
            proxy = ""
        anon_fn = getattr(self.browser, "anon_identity", None)
        if not callable(anon_fn):
            return None, proxy
        try:
            return anon_fn(proxy=proxy, platform=platform), proxy
        except TypeError:
            return anon_fn(), proxy

    def _identity_proxy(self, acc, *, platform: str = "", session=None):
        """由账号行构建 (Identity, proxy)。acc 为空则分配池代理匿名画像。"""
        if acc:
            ident_fn = getattr(self.browser, "identity_for", None)
            ident = ident_fn(acc) if callable(ident_fn) else None
            return ident, (acc.proxy or "")
        return self._anon_identity_proxy(platform, session=session)

    def _dl_proxy(self, proxy: str) -> str:
        """媒体下载实际使用的代理(受 route_download_via_proxy 开关控制)。"""
        return proxy if self.cfg.engine.route_download_via_proxy else ""

    def _proxy_bad(self, acc) -> bool:
        if not acc or not acc.proxy:
            return False
        if acc.proxy_status in {"bad", "auth_error", "blocked", "disabled"}:
            return True
        try:
            with get_session() as s:
                pool_row = resolve_pool_proxy_row(s, acc.proxy)
                if pool_row is not None and (
                    not pool_row.enabled
                    or pool_row.status in {"bad", "auth_error", "blocked", "disabled"}
                ):
                    return True
        except Exception:
            pass
        return False

    def _native_write_environment_error(
            self, acc, *, headed: bool = True,
            browser_mode: bool = True) -> str:
        """Run the BrowserManager's native-only hard gate when supported."""
        checker = getattr(self.browser, "native_write_gate_error", None)
        if not callable(checker) or acc is None:
            return ""
        return str(checker(
            acc, headed=headed, browser_mode=browser_mode) or "")

    @staticmethod
    def _blocked_signal(reason: str) -> str:
        text = str(reason or "")
        if "登录态" in text or "重新登录" in text:
            return "auth_required"
        if "代理" in text or "出口" in text:
            return "proxy_unavailable"
        if "非活跃时段" in text:
            return "quiet_hours"
        if "额度" in text or "上限" in text:
            return "quota"
        if "最小间隔" in text or "尚未达到" in text:
            return "operation_gap"
        if "渐进恢复" in text or "轻量状态探测" in text:
            return "probe_only"
        if "冷却" in text or "风控" in text or "验证" in text:
            return "cooldown"
        return "deferred"

    @staticmethod
    def _blocked_operation(row) -> str:
        if isinstance(row, PublishTask):
            return OperationKind.PUBLISH.value
        if isinstance(row, CommentTask):
            return OperationKind.COMMENT.value
        if isinstance(row, AccountActionTask):
            return (OperationKind.DM.value if row.action == "send_dm"
                    else OperationKind.SOCIAL.value)
        if isinstance(row, KeywordCollectionJob):
            return OperationKind.READ_HEAVY.value
        return ""

    @classmethod
    def _defer_row(cls, row, reason: str, next_at: datetime | None = None,
                   fallback_seconds: int = 300, signal: str = "") -> None:
        now = datetime.utcnow()
        proposed = next_at or (now + timedelta(seconds=max(1, fallback_seconds)))
        # User scheduling and policy deferral are independent deadlines.
        # Never replace an appointment with a retry/cooldown timestamp.
        row.status = "pending"
        row.error = str(reason or "平台操作已延后").strip()[:500]
        if hasattr(row, "blocked_reason"):
            row.blocked_reason = row.error
            row.blocked_signal = signal or cls._blocked_signal(row.error)
            row.blocked_operation = cls._blocked_operation(row)
            row.blocked_at = now
            row.next_allowed_at = max(row.next_allowed_at or proposed, proposed)

    @staticmethod
    def _task_due(row, now: datetime) -> bool:
        return all(value is None or value <= now for value in (
            row.scheduled_at, row.next_allowed_at))

    @staticmethod
    def _task_deferral(row) -> dict | None:
        if row.next_allowed_at and row.next_allowed_at > datetime.utcnow():
            return {"ok": False, "deferred": True,
                    "error": row.blocked_reason or row.error or "任务仍在等待执行间隔",
                    "next_allowed_at": row.next_allowed_at.isoformat() + "Z"}
        return None

    @staticmethod
    def _clear_row_block(row) -> None:
        for name, value in (
                ("blocked_reason", ""), ("blocked_signal", ""),
                ("blocked_operation", ""), ("blocked_at", None),
                ("next_allowed_at", None)):
            if hasattr(row, name):
                setattr(row, name, value)

    def _xhs_comment_write_mode(self) -> str:
        """Return the explicitly selected XHS comment write mode.

        Browser page writes are the default. Direct signed comment POSTs stay
        opt-in, while ``manual`` keeps the existing draft-only workflow.
        """
        mode = str(getattr(self.cfg.engine, "xhs_comment_write_mode", "browser")
                   or "browser").strip().lower()
        return mode if mode in {"browser", "api", "manual"} else "browser"

    def _xhs_publish_mode(self) -> str:
        """Use visible page publishing unless API compatibility is explicit."""
        mode = str(getattr(self.cfg.engine, "xhs_publish_mode", "browser")
                   or "browser").strip().lower()
        return mode if mode in {"browser", "api"} else "browser"

    def _rednote_publish_mode(self) -> str:
        """Use creator RPA unless experimental pure-API Rednote publishing is explicit."""
        mode = str(getattr(self.cfg.engine, "rednote_publish_mode", "browser")
                   or "browser").strip().lower()
        return mode if mode in {"browser", "api"} else "browser"

    def _douyin_write_mode(self) -> str:
        """Return the selected Douyin write transport.

        ``hybrid`` is API-first only for a positively rejected response.  A
        timeout or malformed/empty successful response is non-idempotent and
        therefore becomes an uncertain task instead of being submitted again
        through the page.
        """
        mode = str(getattr(self.cfg.engine, "douyin_write_mode", "browser")
                   or "browser").strip().lower()
        return mode if mode in {"browser", "api", "hybrid"} else "browser"

    def _write_pause_error(self, account_id) -> str:
        """Return a persisted account write pause, clearing an expired one."""
        if not self.risk.policy.enabled or not self.risk._cooldown_active():
            return ""
        if not account_id:
            return ""
        now = datetime.utcnow()
        with get_session() as s:
            acc = s.get(DouyinAccount, account_id)
            if not acc:
                return ""
            until = acc.write_paused_until
            if until and until > now:
                reason = (acc.write_pause_reason or "平台拒绝写操作").strip()
                return f"账号写操作已暂停至 {until.isoformat(timespec='seconds')}: {reason[:120]}"
            if until:
                acc.write_paused_until = None
                acc.write_pause_reason = ""
                s.add(acc)
                s.commit()
        return ""

    def _prune_risk_events_if_due(self, now: datetime | None = None) -> int:
        """Prune retained risk events once for each attempted UTC day."""
        now = now or datetime.utcnow()
        prune_day = now.date()
        if self._last_risk_prune_day is not None \
                and prune_day <= self._last_risk_prune_day:
            return 0
        self._last_risk_prune_day = prune_day
        try:
            return self.risk.prune_events(now=now)
        except Exception:
            log.exception("risk event pruning failed for %s", prune_day.isoformat())
            return 0

    async def _collect_idle_browser_sessions(self, now: float | None = None) -> int:
        """Reuse the main scheduler to close idle resident browser sessions."""
        collector = getattr(self.browser, "collect_idle_sessions", None)
        if not callable(collector):
            collector = getattr(self.browser, "collect_idle_cdp", None)
        if not callable(collector):
            return 0
        try:
            return int(await collector(now=now))
        except Exception:
            log.exception("idle browser session collection failed")
            return 0

    def _monitor_poll_seconds(self) -> int:
        """有启用的秒级监控时细化调度，不改变任务周期和账号限速。"""
        with get_session() as session:
            for model in (MonitorTarget, CommentWatch, DanmakuWatch):
                query = select(model.id).where(
                    model.enabled == True,  # noqa: E712
                    model.interval_seconds > 0,
                    model.interval_seconds % 60 != 0).limit(1)
                if session.exec(query).first() is not None:
                    return 1
            if self.cfg.engine.scan_interval_seconds > 0 and self.cfg.engine.scan_interval_seconds % 60:
                inherited = select(DanmakuWatch.id).where(
                    DanmakuWatch.enabled == True,  # noqa: E712
                    DanmakuWatch.interval_seconds == 0).limit(1)
                if session.exec(inherited).first() is not None:
                    return 1
        return 15

    async def _loop(self):
        # 一个采集源或维护步骤报错，不应让同一轮后面的平台和队列一直饿死。
        scans = (self._scan_once, self._scan_comment_watches, self._scan_danmaku_watches,
                 self._scan_growth_watches, self._scan_feed_tasks)
        maintenance = (
            self._retry_failed, self._process_risk_recovery, self._check_accounts,
            self._check_work_health, self._process_xhs_dm_automation, self._process_publish,
            self._process_comment_rules, self._process_comment_tasks,
            self._process_action_tasks, self._process_collection_jobs,
        )
        next_maintenance_at = 0.0
        next_recovery_at = time.monotonic() + 60
        while self._running:
            poll_seconds = 15
            self._last_loop_tick_at = datetime.utcnow()
            self._loop_tick_count += 1
            tick = time.monotonic()
            maintenance_due = tick >= next_maintenance_at
            if tick >= next_recovery_at:
                next_recovery_at = tick + 60
                try:
                    count = self.recover_interrupted_tasks()
                    if count:
                        log.warning("运行中回收 %d 条中断任务", count)
                except Exception:
                    log.exception("中断任务巡检失败")
            if maintenance_due:
                for prune in (self._prune_risk_events_if_due, self._prune_growth_data_if_due):
                    try:
                        prune(datetime.utcnow())
                    except Exception:
                        log.exception("维护步骤 %s 失败", prune.__name__)
                try:
                    await self._collect_idle_browser_sessions(time.time())
                except Exception:
                    log.exception("清理闲置浏览器失败")
            for step in (scans + maintenance if maintenance_due else scans):
                if not self._running:
                    return
                try:
                    await step()
                except Exception:
                    log.exception("调度步骤 %s 失败", step.__name__)
            if maintenance_due:
                next_maintenance_at = time.monotonic() + 15
            try:
                poll_seconds = self._monitor_poll_seconds()
            except Exception:
                log.exception("读取轮询间隔失败")
            await asyncio.sleep(poll_seconds)

    async def poll_xhs_dm_now(self, account_id: int, *, trigger: str = "manual") -> dict:
        with get_session() as session:
            account = session.get(DouyinAccount, account_id)
            if not account or account.platform != "xhs":
                return {"ok": False, "error": "小红书账号不存在"}

        lock = self._dm_poll_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            async def operation():
                result = await self.dm_automation.poll(account, trigger=trigger)
                return result, str(result.get("error") or "")

            if trigger in {"push", "reconnect"}:
                # Passive pushes justify one compact read, not bypassing a
                # challenge, network backoff, cooldown or session rest.
                result, error = await self.guarded_interactive_read_pair(
                    account_id, OperationKind.READ_LIGHT,
                    f"xhs-dm-{trigger}:{account_id}", operation, empty_result={})
            else:
                result, error = await self.guarded_read_pair(
                    account_id, OperationKind.READ_HEAVY, f"xhs-dm:{account_id}",
                    operation, empty_result={})
        if trigger != "push":
            self.dm_automation.postpone(account_id)
        if error.startswith("risk_deferred:"):
            return {"ok": True, "skipped": True,
                    "reason": error.split(":", 1)[-1]}
        if error and not result:
            return {"ok": False, "error": error}
        self._publish_dm_events(result)
        return result

    async def _on_xhs_dm_wake(self, account_id: int, reason: str) -> None:
        result = await self.poll_xhs_dm_now(account_id, trigger=reason)
        if not result.get("ok"):
            log.warning("XHS DM %s wake failed for account %s: %s",
                        reason, account_id, result.get("error"))

    async def _process_xhs_dm_automation(self) -> None:
        from app.services.login_sessions import has_active_open_browser

        enabled = bool(self.cfg.engine.xhs_dm_monitor_enabled
                       or self.cfg.engine.xhs_dm_auto_reply_enabled)
        if not enabled:
            return
        with get_session() as session:
            accounts = session.exec(select(DouyinAccount).where(
                DouyinAccount.platform == "xhs",
                DouyinAccount.status == "active",
            ).order_by(DouyinAccount.last_active_at.asc())).all()
        for account in accounts:
            account_id = int(account.id or 0)
            if not account_id:
                continue
            if await has_active_open_browser(account_id) or self.browser.lock_for(f"acc:{account_id}").locked():
                continue
            # A creator-center-only login has publishing cookies but no
            # consumer-web session.  Opening /chat for such a row can only show
            # the login dialog, and the 15-second scheduler used to keep trying
            # forever.  Leave it available for publishing, but do not bootstrap
            # a DM browser for it until the normal XHS login has been completed.
            if not (str(account.storage_state or "").strip()
                    or str(account.cookie or "").strip()):
                continue
            # poll() attaches the observer inside the unified account/risk
            # guard. Never open a page here before its periodic deadline.
            if not self.dm_automation.due(account_id):
                continue
            await self.poll_xhs_dm_now(account_id, trigger="scheduled")
            # Stagger accounts across engine ticks instead of synchronized polling.
            break

    def _collection_concurrency(self) -> int:
        return max(1, min(8, int(getattr(self.cfg.engine, "collection_concurrency", 2) or 2)))

    @staticmethod
    def _collection_title(job: KeywordCollectionJob) -> str:
        if job.source_type == "keyword":
            try:
                kws = json.loads(job.keywords or "[]")
                if isinstance(kws, list) and kws:
                    text = "、".join(str(x).strip() for x in kws[:3] if str(x).strip())
                    if len(kws) > 3:
                        text += f" 等 {len(kws)} 词"
                    if text:
                        return text
            except (TypeError, ValueError):
                pass
        return str(job.source_name or job.source_type or f"采集任务 #{job.id}")[:120]

    def _sync_collection_hub(
        self,
        job: KeywordCollectionJob,
        *,
        status: str | None = None,
        step: str | None = None,
        error: str = "",
        next_allowed_at: datetime | None = None,
        immediate: bool = False,
    ) -> None:
        raw_status = str(status or job.status or "pending").lower()
        manual_review = (
            str(job.blocked_signal or "") == "manual_review_required"
            or bool(
                job.blocked_reason
                and self.risk._needs_manual_review(
                    job.blocked_reason, job.blocked_signal or ""
                )
            )
        )
        if raw_status == "running":
            hub_status = "running"
        elif raw_status in {"done", "partial"}:
            hub_status = "completed"
        elif raw_status == "failed":
            hub_status = "failed"
        elif raw_status == "canceled":
            hub_status = "canceled"
        elif raw_status == "blocked" or (raw_status == "pending" and (job.blocked_reason or next_allowed_at or job.next_allowed_at)):
            hub_status = "waiting_user" if manual_review else "blocked"
        else:
            hub_status = "queued"

        kw_total = max(
            1,
            len(json.loads(job.keywords or "[]")) if job.source_type == "keyword" and job.keywords else 1,
        )
        kw_done = min(kw_total, max(0, int(job.processed_keyword_count or 0)))
        it_total = max(0, int(job.current_item_total or 0))
        it_idx = min(it_total, max(0, int(job.current_item_index or 0)))
        if hub_status == "completed":
            determinate = True
            pct: float | None = 100.0
        elif it_total > 0 or kw_done > 0:
            determinate = True
            frac = (0.15 + 0.85 * (it_idx / it_total)) if (it_total and kw_done < kw_total) else 0.0
            pct = round(min(99.5, (kw_done + frac) * 100.0 / kw_total), 1)
        else:
            determinate = False
            pct = None

        from app.services.collections import (
            _active_risk_verification_url,
            _collection_error_for_display,
            _collection_verify_url,
        )

        raw_err = str(error or (job.error.splitlines()[-1] if job.error else "") or "")
        needs_verify_action = bool(
            job.account_id
            and raw_status not in {"done", "canceled", "running"}
            and (
                manual_review
                or (
                    bool(raw_err)
                    and self.risk._needs_manual_review(
                        raw_err, job.blocked_signal or ""
                    )
                )
            )
        )
        action_req = None
        if needs_verify_action:
            saved_vurl = ""
            try:
                from app.models import AccountRiskState
                with get_session() as s:
                    rs = s.get(AccountRiskState, int(job.account_id))
                saved_vurl = _active_risk_verification_url(job.platform, rs)
            except Exception:
                saved_vurl = ""
            action_req = {
                "kind": "open_browser",
                "label": "打开验证页",
                "account_id": int(job.account_id),
                "url": _collection_verify_url(job, account_verification_url=saved_vurl),
            }
        display_err = (
            _collection_error_for_display(
                raw_err,
                manual_review_required=manual_review,
                has_account=bool(job.account_id),
            )
            if raw_err else ""
        )
        eff_next = next_allowed_at or job.next_allowed_at
        detail = f"已采 {int(job.content_count or 0)} 作品 / {int(job.comment_count or 0)} 评论"
        if job.current_keyword:
            detail = f"当前：{job.current_keyword} · {detail}"
        progress_hub.upsert(
            f"collection:{job.id}",
            immediate=immediate or hub_status in {"completed", "failed", "canceled", "waiting_user", "blocked"},
            category="collection",
            title=self._collection_title(job),
            platform=str(job.platform or ""),
            account_id=job.account_id,
            source_tab="collections",
            status=hub_status,
            phase=hub_status,
            phase_label=str(step or job.current_step or "等待执行"),
            detail=detail,
            error=display_err[:400],
            determinate=determinate,
            percent=pct,
            current=it_idx if it_total else kw_done,
            total=it_total if it_total else kw_total,
            unit="items",
            next_allowed_at=(eff_next.isoformat() + "Z") if eff_next else None,
            cancelable=hub_status in {"queued", "running", "blocked", "waiting_user"},
            action_required=action_req,
            metrics={
                "content_count": int(job.content_count or 0),
                "comment_count": int(job.comment_count or 0),
                "error_count": int(job.error_count or 0),
                "processed_keyword_count": kw_done,
                "total_keyword_count": kw_total,
                "current_item_index": it_idx,
                "current_item_total": it_total,
            },
            extra={"job_id": job.id, "current_keyword": job.current_keyword or ""},
        )

    def enqueue_collection_job(self, job_id: int) -> bool:
        """立即把关键词任务交给后台执行；允许按 collection_concurrency 并发执行不同账号任务。"""
        if job_id in self._collection_tasks:
            return False
        limit = self._collection_concurrency()
        if len(self._collection_tasks) >= limit:
            return False
        progress_hub.register_cancel(
            f"collection:{job_id}",
            lambda jid=job_id: self.cancel_collection_job(jid),
        )
        task = asyncio.create_task(self.run_collection_job(job_id))
        self._collection_tasks[job_id] = task

        def done(completed: asyncio.Task, jid: int = job_id):
            try:
                completed.exception()
            except (asyncio.CancelledError, Exception):
                pass
            if self._collection_tasks.get(jid) is not completed:
                return
            self._collection_tasks.pop(jid, None)
            progress_hub.unregister_cancel(f"collection:{jid}")
            if self._running and len(self._collection_tasks) < self._collection_concurrency():
                try:
                    asyncio.create_task(self._process_collection_jobs())
                except RuntimeError:
                    pass

        task.add_done_callback(done)
        return True

    async def cancel_collection_job(self, job_id: int, *, timeout: float = 2.0) -> bool:
        """立即中断执行中的采集协程（或清理孤立 running 记录），落库为已取消并释放队列槽位。"""
        task = self._collection_tasks.get(job_id)
        if task is not None and not task.done():
            # 从进度中心停止时也先提交取消意图，防止协程退出时按服务中断重新入队。
            with get_session() as s:
                job = s.get(KeywordCollectionJob, job_id)
                if job and job.status in {"pending", "running"}:
                    job.cancel_requested = True
                    s.commit()
            task.cancel()
            try:
                await asyncio.wait({task}, timeout=max(0.1, float(timeout)))
            except Exception:
                pass
        if task and not task.done():
            return False
        if job_id in self._collection_tasks and self._collection_tasks[job_id] is not task:
            return False
        self._collection_tasks.pop(job_id, None)
        progress_hub.unregister_cancel(f"collection:{job_id}")
        canceled_now = False
        canceled_job = None
        settled_content_ids: list[int] = []
        with get_session() as s:
            job = s.get(KeywordCollectionJob, job_id)
            if job and job.status in {"pending", "running"}:
                job.cancel_requested = True
                job.status = "canceled"
                job.current_step = "已取消"
                job.finished_at = job.finished_at or datetime.utcnow()
                s.add(job)
                for crow in s.exec(
                        select(KeywordCollectionContent)
                        .where(KeywordCollectionContent.job_id == job_id)
                        .where(KeywordCollectionContent.download_status.in_(("pending", "downloading")))).all():
                    crow.download_status = "skipped"
                    s.add(crow)
                    if crow.id is not None:
                        settled_content_ids.append(crow.id)
                s.commit()
                self._log_collection_operation(job, "canceled", "canceled", "用户取消任务")
                canceled_now = True
                canceled_job = job
            elif job and job.status == "canceled":
                for crow in s.exec(
                        select(KeywordCollectionContent)
                        .where(KeywordCollectionContent.job_id == job_id)
                        .where(KeywordCollectionContent.download_status.in_(("pending", "downloading")))).all():
                    crow.download_status = "skipped"
                    s.add(crow)
                    if crow.id is not None:
                        settled_content_ids.append(crow.id)
                if settled_content_ids:
                    s.commit()
                canceled_now = True
                canceled_job = job
        for cid in settled_content_ids:
            if hasattr(self.keyword_collector, "cancel_collection_download"):
                await self.keyword_collector.cancel_collection_download(cid, clear_error=False)
            else:
                progress_hub.remove(f"download:collection:{cid}")
        if canceled_job is not None:
            self._sync_collection_hub(canceled_job, status="canceled", step="已取消", immediate=True)
        if self._running and len(self._collection_tasks) < self._collection_concurrency():
            try:
                asyncio.create_task(self._process_collection_jobs())
            except RuntimeError:
                pass
        return canceled_now

    async def _process_collection_jobs(self) -> None:
        limit = self._collection_concurrency()
        active_job_ids = set(self._collection_tasks.keys())
        with get_session() as s:
            running_rows = s.exec(
                select(KeywordCollectionJob).where(KeywordCollectionJob.status == "running")
            ).all()
            # 仅把不在内存运行集合里的 running 记录视为异常退出的孤儿任务，避免并发采集时误重置。
            orphans = [row for row in running_rows if row.id not in active_job_ids]
            if orphans:
                now_utc = datetime.utcnow()
                for orphan in orphans:
                    if orphan.cancel_requested:
                        orphan.status = "canceled"
                        orphan.current_step = "已取消"
                        orphan.finished_at = orphan.finished_at or now_utc
                    else:
                        orphan.status = "pending"
                        orphan.current_step = "等待继续"
                        orphan.finished_at = None
                    s.add(orphan)
                s.commit()
            if len(self._collection_tasks) >= limit:
                return
            busy_accounts = {
                int(row.account_id)
                for row in running_rows
                if row.id in active_job_ids and row.account_id
            }
            if active_job_ids:
                for active_id in active_job_ids:
                    active_row = s.get(KeywordCollectionJob, active_id)
                    if active_row and active_row.account_id:
                        busy_accounts.add(int(active_row.account_id))
            jobs = s.exec(
                select(KeywordCollectionJob)
                .where(KeywordCollectionJob.status == "pending")
                .where(KeywordCollectionJob.cancel_requested == False)  # noqa:E712
                .where(or_(KeywordCollectionJob.next_allowed_at == None,  # noqa:E711
                           KeywordCollectionJob.next_allowed_at <= datetime.utcnow()))
                .order_by(KeywordCollectionJob.created_at)
            ).all()
        from app.services.login_sessions import has_active_open_browser

        for job in jobs:
            if len(self._collection_tasks) >= limit:
                break
            if job.id in self._collection_tasks:
                continue
            if job.account_id and int(job.account_id) in busy_accounts:
                continue
            if job.account_id and (
                await has_active_open_browser(job.account_id)
                or self.browser.lock_for(f"acc:{job.account_id}").locked()
            ):
                continue
            decision = self.risk.preflight(job.account_id, OperationKind.READ_HEAVY)
            if not decision.allowed and decision.signal != "account_missing":
                continue
            # A held account must not block later jobs on healthy accounts.
            if self.enqueue_collection_job(job.id):
                if job.account_id:
                    busy_accounts.add(int(job.account_id))

    async def run_collection_job(self, job_id: int) -> dict:
        """执行一个持久化关键词任务，并维护可恢复的状态机。"""
        started_clock = time.monotonic()
        with get_session() as s:
            job = s.get(KeywordCollectionJob, job_id)
            if not job:
                return {"ok": False, "error": "任务不存在"}
            if job.cancel_requested or job.status == "canceled":
                job.status = "canceled"
                job.current_step = "已取消"
                job.finished_at = datetime.utcnow()
                s.add(job); s.commit()
                self._log_collection_operation(job, "canceled", "canceled")
                return {"ok": True, "canceled": True}
            if job.status != "pending":
                return {"ok": False, "error": f"任务状态为 {job.status}，请先通过重试入口重新排队"}
            if job.next_allowed_at and job.next_allowed_at > datetime.utcnow():
                return {"ok": True, "deferred": True,
                        "reason": job.blocked_reason or "等待执行间隔",
                        "next_allowed_at": job.next_allowed_at.isoformat() + "Z"}
            requires_account = not (
                job.platform == "shipinhao"
                and job.source_type in {"keyword", "creator"}
            )
            account = s.get(DouyinAccount, job.account_id) if job.account_id else None
            if (
                account is not None
                and job.source_type in {"keyword", "creator"}
                and str(account.account_role or "hybrid").strip().lower() == "publish"
            ):
                job.status = "failed"
                job.current_step = "执行失败"
                job.error = "账号角色设为「发布主号 (publish)」，已拦截外部关键词/竞品采集"
                job.error_count += 1
                job.finished_at = datetime.utcnow()
                s.add(job); s.commit()
                self._log_collection_operation(job, "failed", "failed", job.error)
                return {"ok": False, "error": job.error}
            if requires_account and (
                not account or account.platform != job.platform
                or account.status != "active" or not has_collection_session(account)
            ):
                job.status = "failed"
                job.current_step = "执行失败"
                job.error = "所选账号不存在、登录态失效或平台不匹配"
                job.error_count += 1
                job.finished_at = datetime.utcnow()
                s.add(job); s.commit()
                self._log_collection_operation(job, "failed", "failed", job.error)
                return {"ok": False, "error": job.error}
            account_id = (
                account.id
                if (account is not None and account.platform == job.platform
                    and (requires_account or (account.status == "active" and account.storage_state)))
                else 0
            )

        decision = self.risk.preflight(account_id, OperationKind.READ_HEAVY)
        if not decision.allowed:
            with get_session() as s:
                job = s.get(KeywordCollectionJob, job_id)
                if job and job.status == "pending":
                    job.current_step = (
                        "等待人工验证（请点「打开验证页」处理，或在风控中心解除）"
                        if decision.signal == "manual_review_required"
                        else "等待账号读取冷却"
                    )
                    job.blocked_reason = decision.reason
                    job.blocked_signal = decision.signal or self._blocked_signal(
                        decision.reason)
                    job.blocked_operation = OperationKind.READ_HEAVY.value
                    job.blocked_at = datetime.utcnow()
                    job.next_allowed_at = decision.next_allowed_at
                    s.add(job); s.commit()
                    self._log_collection_operation(
                        job, "deferred", "blocked", decision.reason,
                        risk_signal=decision.signal)
                    self._sync_collection_hub(
                        job, status="blocked", step=job.current_step,
                        error=decision.reason, next_allowed_at=decision.next_allowed_at,
                        immediate=True)
            return {"ok": True, "deferred": True, "reason": decision.reason,
                    "signal": decision.signal,
                    "next_allowed_at": (decision.next_allowed_at.isoformat()
                                        if decision.next_allowed_at else None)}

        try:
            async with self._operation_guard(account_id, OperationKind.READ_HEAVY):
                decision = self.risk.preflight(account_id, OperationKind.READ_HEAVY)
                if not decision.allowed:
                    with get_session() as s:
                        job = s.get(KeywordCollectionJob, job_id)
                        if job and job.status == "pending":
                            job.current_step = (
                                "等待人工验证（请点「打开验证页」处理，或在风控中心解除）"
                                if decision.signal == "manual_review_required"
                                else "等待账号读取冷却"
                            )
                            job.blocked_reason = decision.reason
                            job.blocked_signal = decision.signal or self._blocked_signal(
                                decision.reason)
                            job.blocked_operation = OperationKind.READ_HEAVY.value
                            job.blocked_at = datetime.utcnow()
                            job.next_allowed_at = decision.next_allowed_at
                            s.add(job); s.commit()
                            self._log_collection_operation(
                                job, "deferred", "blocked", decision.reason,
                                risk_signal=decision.signal)
                            self._sync_collection_hub(
                                job, status="blocked", step=job.current_step,
                                error=decision.reason, next_allowed_at=decision.next_allowed_at,
                                immediate=True)
                    return {"ok": True, "deferred": True,
                            "reason": decision.reason, "signal": decision.signal,
                            "next_allowed_at": (decision.next_allowed_at.isoformat()
                                                if decision.next_allowed_at else None)}
                with get_session() as s:
                    job = s.get(KeywordCollectionJob, job_id)
                    if not job:
                        return {"ok": False, "error": "任务不存在"}
                    if (job.status != "pending" or job.cancel_requested
                            or (requires_account and int(job.account_id or 0) != account_id)):
                        return {"ok": False, "error": "任务状态已变化，停止执行"}
                    if job.next_allowed_at and job.next_allowed_at > datetime.utcnow():
                        return {"ok": True, "deferred": True,
                                "reason": job.blocked_reason or "等待执行间隔"}
                    account = s.get(DouyinAccount, account_id) if account_id else None
                    if requires_account and (
                            not account or account.platform != job.platform or account.status != "active"
                            or account.account_role == "publish" or not has_collection_session(account)):
                        job.status = "failed"
                        job.current_step = "账号状态已变化"
                        job.error = "请核对采集账号的登录和角色后续跑"
                        job.finished_at = datetime.utcnow()
                        s.commit()
                        return {"ok": False, "error": job.error}
                    job.status = "running"
                    job.current_step = "准备搜索"
                    self._clear_row_block(job)
                    if not job.processed_keyword_count:
                        job.error = ""
                        job.error_count = 0
                    job.started_at = job.started_at or datetime.utcnow()
                    job.finished_at = None
                    s.add(job); s.commit()
                    account = s.get(DouyinAccount, account_id) if account_id else None
                    self._log_collection_operation(job, "started", "running")
                    self._sync_collection_hub(job, status="running", step="准备搜索", immediate=True)
                result = await self.keyword_collector.run(job_id, account)

            with get_session() as s:
                job = s.get(KeywordCollectionJob, job_id)
                if not job:
                    return {"ok": False, "error": "任务不存在"}
                if job.status != "running":
                    return {"ok": False, "status": job.status, "error": "任务状态已变化"}
                if result.get("canceled") or job.cancel_requested:
                    job.status = "canceled"
                    job.current_step = "已取消"
                elif job.error_count and job.content_count:
                    job.status = "partial"
                    job.current_step = "完成，部分内容有错误"
                elif job.error_count and not job.content_count:
                    job.status = "failed"
                    job.current_step = "执行失败"
                else:
                    job.status = "done"
                    job.current_step = "已完成"
                job.finished_at = datetime.utcnow()
                s.add(job); s.commit()
                status = job.status
                job_error = job.error or ""
                log_job = job
            category, signal = classify_platform_error(job_error)
            if category == RiskCategory.AUTH and self._collection_login_changed(account):
                log.info("采集 #%s 使用的是旧登录信息，忽略过期的账号失效信号", job_id)
            elif job_error and category in {
                    RiskCategory.RISK, RiskCategory.AUTH, RiskCategory.NETWORK}:
                # 即使已经采到部分结果，验证码/登录态/网络异常也属于本次读取失败；
                # 不能再记 success，否则会立即放行下一次重读并覆盖风险信号。
                v_url = str(result.get("verification_url") or "").strip()
                failure = self.risk.record_failure(
                    account_id,
                    OperationKind.READ_HEAVY,
                    job_error,
                    verification_url=v_url,
                )
                if category == RiskCategory.RISK and self.risk._cooldown_active():
                    manual_hold = bool(
                        self.risk._cooldown_active()
                        and self.risk._needs_manual_review(job_error, signal)
                    )
                    with get_session() as s:
                        deferred_job = s.get(KeywordCollectionJob, job_id)
                        if deferred_job and deferred_job.status not in {"canceled", "done"}:
                            deferred_job.status = "pending"
                            deferred_job.current_step = (
                                "等待人工验证（请点「打开验证页」处理，或在风控中心解除）"
                                if manual_hold else "API 风控冷却，等待重试"
                            )
                            deferred_job.blocked_reason = job_error
                            deferred_job.blocked_signal = (
                                "manual_review_required" if manual_hold else signal
                            )
                            deferred_job.blocked_operation = OperationKind.READ_HEAVY.value
                            deferred_job.blocked_at = datetime.utcnow()
                            deferred_job.next_allowed_at = failure.next_allowed_at
                            deferred_job.finished_at = None
                            s.add(deferred_job); s.commit()
                            self._log_collection_operation(
                                deferred_job, "deferred", "pending", job_error,
                                risk_signal=signal,
                                duration_ms=int((time.monotonic() - started_clock) * 1000))
                            self._sync_collection_hub(
                                deferred_job,
                                status="blocked",
                                step=deferred_job.current_step,
                                error=job_error,
                                next_allowed_at=failure.next_allowed_at,
                                immediate=True,
                            )
                    return {
                        "ok": True, "deferred": True, "status": "pending",
                        "reason": job_error, "signal": signal,
                        "next_allowed_at": (failure.next_allowed_at.isoformat()
                                            if failure.next_allowed_at else None),
                        **result,
                    }
            elif status in {"done", "partial"}:
                self.risk.record_success(account_id, OperationKind.READ_HEAVY)
                self._stamp_active(account_id)
            else:
                self.risk.record_failure(account_id, OperationKind.READ_HEAVY,
                                         "关键词采集未取得结果")
            self._log_collection_operation(
                log_job, "completed" if status in {"done", "partial"} else "failed",
                status, job_error,
                duration_ms=int((time.monotonic() - started_clock) * 1000))
            self._sync_collection_hub(log_job, status=status, error=job_error, immediate=True)
            progress_hub.unregister_cancel(f"collection:{job_id}")
            return {"ok": status in {"done", "partial"}, "status": status, **result}
        except asyncio.CancelledError:
            with get_session() as s:
                job = s.get(KeywordCollectionJob, job_id)
                if job and job.status == "running":
                    if job.cancel_requested:
                        job.status = "canceled"
                        job.current_step = "已取消"
                        job.finished_at = datetime.utcnow()
                    else:
                        job.status = "pending"
                        job.current_step = "服务停止，等待恢复"
                    s.add(job); s.commit()
                    self._log_collection_operation(
                        job, "canceled" if job.status == "canceled" else "deferred",
                        job.status, job.current_step,
                        duration_ms=int((time.monotonic() - started_clock) * 1000))
                    self._sync_collection_hub(job, status=job.status, step=job.current_step, immediate=True)
            progress_hub.unregister_cancel(f"collection:{job_id}")
            raise
        except Exception as exc:
            if classify_platform_error(exc)[0] != RiskCategory.AUTH or not self._collection_login_changed(account):
                self.risk.record_failure(
                    account_id,
                    OperationKind.READ_HEAVY,
                    exc,
                    verification_url=str(getattr(exc, "verification_url", "") or ""),
                )
            with get_session() as s:
                job = s.get(KeywordCollectionJob, job_id)
                if job and job.status == "running" and not job.cancel_requested:
                    job.error_count += 1
                    job.error = (job.error + "\n" if job.error else "") + str(exc)[:500]
                    job.status = "partial" if job.content_count else "failed"
                    job.current_step = "异常中止"
                    job.finished_at = datetime.utcnow()
                    s.add(job); s.commit()
                    self._log_collection_operation(
                        job, "failed", job.status, str(exc),
                        duration_ms=int((time.monotonic() - started_clock) * 1000))
                    self._sync_collection_hub(job, status=job.status, step="异常中止", error=str(exc), immediate=True)
            progress_hub.unregister_cancel(f"collection:{job_id}")
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def _collection_login_changed(account):
        if not account:
            return False
        with get_session() as session:
            return session.exec(select(DouyinAccount.login_revision).where(
                DouyinAccount.id == account.id)).first() != account.login_revision

    @staticmethod
    def _log_collection_operation(job: KeywordCollectionJob, action: str,
                                  status: str, detail: str = "", *,
                                  risk_signal: str = "",
                                  duration_ms: int = 0) -> None:
        try:
            if job.source_type == "keyword":
                try:
                    target = "、".join(json.loads(job.keywords or "[]"))
                except (TypeError, ValueError):
                    target = job.keywords
            else:
                target = job.source_name or job.source_type
            record_account_operation(
                platform=job.platform, account_id=job.account_id,
                task_type="collection", task_id=job.id, action=action,
                status=status, target=target, channel="worker",
                risk_signal=risk_signal, detail=detail,
                duration_ms=duration_ms)
        except Exception:
            log.exception("record collection operation failed for job %s", job.id)
