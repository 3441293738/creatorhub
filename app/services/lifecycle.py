"""应用启动与优雅关闭生命周期编排（日志、数据库、浏览器、调度引擎、私信与代理通道）。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
import asyncio
import inspect
import logging
import socket
import sys

from fastapi import FastAPI

from app import runtime as app_runtime
from app.account_merge import (
    cleanup_merged_profiles,
    cleanup_orphan_profiles,
    reconcile_platform_accounts,
)
from app.adspower_settings import get_adspower_config
from app.browser import BrowserManager
from app.channels_settings import load_persisted_channels_settings
from app.douyin_cli_settings import load_persisted_douyin_cli_settings
from app.db import get_session, init_db
from app.engine import MonitorEngine
from app.engine_settings import load_persisted_engine_settings
from app.event_center import dispatch_pending
from app.logging_setup import configure_logging, shutdown_logging
from app.progress_hub import progress_hub
from app.platforms.channels import recover_stale_system_proxy
from app.profiles import migrate_identities, seed_proxy_pool
from app.risk_admin import load_persisted_risk_settings
from app.services import browser_runtimes as browser_runtimes_service
from app.services import login_sessions as login_sessions_service
from app.services import metadata as metadata_service
from app.services import share_downloads as share_downloads_service
from app.services import watch_records as watch_records_service

log = logging.getLogger("creatorhub.startup")


_SERVER_DETACH_TAKES_TRANSPORT: dict[type, bool] = {}


def _detach_proactor_server(server: object, transport: object) -> None:
    """兼容 CPython 3.10–3.12 (`_detach()`) 与 3.13+ (`_detach(transport)`) 签名。"""
    detach = getattr(server, "_detach", None)
    if not callable(detach):
        return
    server_cls = type(server)
    cacheable = hasattr(server_cls, "_detach")
    takes_transport = _SERVER_DETACH_TAKES_TRANSPORT.get(server_cls) if cacheable else None
    if takes_transport is None:
        try:
            params = inspect.signature(detach).parameters.values()
            takes_transport = any(
                param.kind
                in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.VAR_POSITIONAL,
                )
                for param in params
            )
        except (TypeError, ValueError):
            takes_transport = sys.version_info >= (3, 13)
        if cacheable:
            _SERVER_DETACH_TAKES_TRANSPORT[server_cls] = takes_transport
    if takes_transport:
        detach(transport)
    else:
        detach()


def _install_win32_proactor_disconnect_fix(loop: asyncio.AbstractEventLoop) -> None:
    """修复 Windows Proactor 传输层对端已断开时 shutdown() 抛 WinError 10054 的问题。

    CPython 3.10–3.13 的 `_ProactorBasePipeTransport._call_connection_lost` 未捕获
    `self._sock.shutdown()` 抛出的 `ConnectionResetError(10054)`，不仅会刷屏 ERROR 日志，
    还会跳过后续 `self._sock.close()` 与 `server._detach(...)`（CPython 3.14 才在标准库捕获
    `ConnectionError`/`ENOTCONN`）。同时 CPython 3.13 起 `Server._detach` 签名由无参变更为
    `_detach(transport)`，此处按目标方法签名自适应调用，仅在 Windows 上做幂等兼容处理。
    """
    if sys.platform != "win32":
        return

    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport

        if not getattr(_ProactorBasePipeTransport, "_creatorhub_safe_close_patched", False):
            def _safe_call_connection_lost(self, exc):  # type: ignore[no-untyped-def]
                if getattr(self, "_called_connection_lost", False):
                    return
                try:
                    if getattr(self, "_protocol", None) is not None:
                        self._protocol.connection_lost(exc)
                finally:
                    try:
                        sock = getattr(self, "_sock", None)
                        if sock is not None:
                            try:
                                if hasattr(sock, "shutdown") and sock.fileno() != -1:
                                    sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                # 对端已复位/关闭连接（如 WinError 10054/10053/10057），跳过 shutdown 并继续关闭句柄
                                pass
                            try:
                                sock.close()
                            except OSError:
                                pass
                        self._sock = None
                        server = getattr(self, "_server", None)
                        if server is not None:
                            _detach_proactor_server(server, self)
                    finally:
                        self._server = None
                        self._called_connection_lost = True

            _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost  # type: ignore[assignment]
            _ProactorBasePipeTransport._creatorhub_safe_close_patched = True  # type: ignore[attr-defined]
    except Exception:
        pass

    prev_handler = loop.get_exception_handler()
    if getattr(prev_handler, "_creatorhub_win32_disconnect_guard", False):
        return

    def _win32_disconnect_exception_handler(
        active_loop: asyncio.AbstractEventLoop,
        context: dict,
    ) -> None:
        exc = context.get("exception")
        winerror = getattr(exc, "winerror", None)
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) or winerror in {10053, 10054}:
            marker = f"{context.get('message') or ''} {context.get('handle') or ''}"
            if "_call_connection_lost" in marker or "_ProactorBasePipeTransport" in marker:
                return
        if prev_handler is not None:
            prev_handler(active_loop, context)
        else:
            active_loop.default_exception_handler(context)

    _win32_disconnect_exception_handler._creatorhub_win32_disconnect_guard = True  # type: ignore[attr-defined]
    loop.set_exception_handler(_win32_disconnect_exception_handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log_dir = configure_logging(app_runtime.cfg)
    startup_notes: list[str] = []
    loaded_overrides: list[str] = []

    try:
        running_loop = asyncio.get_running_loop()
        _install_win32_proactor_disconnect_fix(running_loop)
        progress_hub.bind_loop(running_loop)
        init_db(app_runtime.cfg.db_path)
        from app.agent.runtime import recover_interrupted, shutdown as shutdown_agent
        recover_interrupted()
        try:
            from app.transcript.pipeline import recover_interrupted_transcripts
            recovered_tr = recover_interrupted_transcripts()
            if recovered_tr:
                startup_notes.append(f"恢复中断文案提取={recovered_tr}")
        except Exception as e:
            log.warning("文案提取中断任务恢复跳过(不影响启动): %r", e)

        try:
            with get_session() as session:
                merged_accounts = reconcile_platform_accounts(session)
            if merged_accounts:
                cleanup_merged_profiles(merged_accounts, app_runtime.cfg.engine.profiles_dir)
                startup_notes.append(f"合并重复账号={len(merged_accounts)}")
            with get_session() as session:
                removed_orphans = cleanup_orphan_profiles(
                    session, app_runtime.cfg.engine.profiles_dir
                )
            if removed_orphans:
                startup_notes.append(f"清理残留目录={removed_orphans}")
        except Exception as e:
            log.warning("账号去重或残留目录清理失败(不影响启动): %r", e)

        if load_persisted_engine_settings(app_runtime.cfg):
            loaded_overrides.append("engine")
        if load_persisted_risk_settings(app_runtime.cfg):
            loaded_overrides.append("risk")

        app_runtime.channels_bridge.configure_data_dir(Path(app_runtime.cfg.db_path).resolve().parent)
        channels_proxy_dir = Path(app_runtime.cfg.db_path).resolve().parent
        app_runtime.channels_proxy.configure_data_dir(channels_proxy_dir)
        try:
            proxy_recovery = recover_stale_system_proxy(channels_proxy_dir)
            if proxy_recovery.get("recovered"):
                startup_notes.append("恢复残留系统代理")
        except Exception as e:
            log.warning("清理残留系统代理失败(不影响启动): %r", e)

        if load_persisted_channels_settings(app_runtime.cfg):
            loaded_overrides.append("channels")
        if load_persisted_douyin_cli_settings(app_runtime.cfg):
            loaded_overrides.append("douyin_open_cli")

        try:
            auto_proxy = await metadata_service.auto_start_persisted_channels_proxy(
                app_runtime.cfg, app_runtime.channels_proxy
            )
            if auto_proxy.get("started"):
                bound = auto_proxy.get("proxy", {}).get("proxy_port") or app_runtime.cfg.engine.channels_proxy_port
                startup_notes.append(f"视频号本地代理=127.0.0.1:{bound}")
        except Exception as e:
            log.warning("自动恢复视频号微信代理跳过(不影响启动): %r", e)

        try:
            repaired = watch_records_service._backfill_danmaku_records()
            if repaired:
                startup_notes.append(f"补齐弹幕={repaired}")
        except Exception as e:
            log.warning("弹幕存量字段补齐失败(不影响启动): %r", e)

        try:
            restored = share_downloads_service._backfill_share_download_history()
            if restored:
                startup_notes.append(f"补录下载历史={restored}")
        except Exception as e:
            log.warning("链接下载历史补录失败(不影响启动): %r", e)

        try:
            seeded = seed_proxy_pool(app_runtime.cfg)
            if seeded:
                startup_notes.append(f"导入代理池={seeded}")
        except Exception as e:
            log.warning("代理池导入失败(不影响启动): %r", e)

        try:
            migrated = migrate_identities(app_runtime.cfg)
            if migrated:
                startup_notes.append(f"补齐账号画像={migrated}")
        except Exception as e:
            log.warning("账号画像迁移失败(不影响启动): %r", e)

        try:
            runtime_specs = browser_runtimes_service._seed_browser_runtimes()
        except Exception as e:
            log.warning("浏览器内核目录导入失败(不影响启动): %r", e)
            runtime_specs = []

        default_runtime_id = next(
            (item["runtime_id"] for item in runtime_specs
             if item.get("is_default") and item.get("enabled")), ""
        )
        adspower_cfg = get_adspower_config(app_runtime.cfg)
        app_runtime.browser = BrowserManager(
            app_runtime.cfg.engine.user_agent, app_runtime.cfg.engine.profiles_dir,
            app_runtime.cfg.engine.max_live_contexts, native_ua_callback=login_sessions_service._persist_native_ua,
            xhs_browser_mode=app_runtime.cfg.engine.xhs_browser_mode,
            xhs_cdp_idle_seconds=app_runtime.cfg.engine.xhs_cdp_idle_seconds,
            resident_sessions=app_runtime.cfg.engine.resident_browser_sessions,
            session_idle_seconds=app_runtime.cfg.engine.browser_session_idle_seconds,
            native_write_gate_enabled=app_runtime.cfg.engine.native_write_gate_enabled,
            native_write_require_system_chrome=app_runtime.cfg.engine.native_write_require_system_chrome,
            native_write_require_verified_proxy=app_runtime.cfg.engine.native_write_require_verified_proxy,
            native_write_proxy_max_age_seconds=app_runtime.cfg.engine.native_write_proxy_max_age_seconds,
            browser_exit_probe_url=app_runtime.cfg.engine.browser_exit_probe_url,
            browser_backend=app_runtime.cfg.engine.browser_backend,
            force_headed=app_runtime.cfg.engine.browser_force_headed,
            fingerprint_chromium_path=(
                "" if runtime_specs else app_runtime.cfg.engine.fingerprint_chromium_path),
            fingerprint_chromium_allow_headless=(
                app_runtime.cfg.engine.fingerprint_chromium_allow_headless),
            fingerprint_chromium_platform=(
                app_runtime.cfg.engine.fingerprint_chromium_platform),
            fingerprint_chromium_runtimes=runtime_specs,
            fingerprint_default_runtime_id=default_runtime_id,
            adspower_api_url=adspower_cfg["api_url"],
            adspower_api_key=adspower_cfg["api_key"],
            adspower_close_on_idle=adspower_cfg["close_on_idle"],
            douyin_read_session_callback=login_sessions_service._persist_douyin_read_session,
        )
        await app_runtime.browser.start()
        app_runtime.engine = MonitorEngine(app_runtime.cfg, app_runtime.browser)
        startup_now = datetime.utcnow()
        pruned_risk_events = app_runtime.engine._prune_risk_events_if_due(startup_now)
        if pruned_risk_events:
            startup_notes.append(f"清理过期风控事件={pruned_risk_events}")
        recovered = app_runtime.engine.recover_interrupted_tasks()
        if recovered:
            log.warning("启动时检测到 %d 条上次中断的写/采集任务，已按安全边界标记待核对或待恢复", recovered)
        app_runtime.engine.start()
        app_runtime.channels_proxy.set_feed_capture_callback(
            app_runtime.engine.ingest_channels_passive_feed
        )

        from app.engine.im_receiver import ImReceiverManager
        app_runtime.im_receiver = ImReceiverManager(app_runtime.browser)
        publisher = getattr(app_runtime.im_receiver, "publish", None)
        if callable(publisher):
            app_runtime.engine.set_dm_event_sink(publisher)

        webhook_log = logging.getLogger("creatorhub.webhook")

        async def webhook_delivery_loop():
            while True:
                try:
                    await dispatch_pending(20)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    webhook_log.warning("事件投递循环异常: %r", exc)
                await asyncio.sleep(15)

        app_runtime._webhook_delivery_task = asyncio.create_task(webhook_delivery_loop())

        summary_parts = [
            f"backend={app_runtime.cfg.engine.browser_backend}",
            f"runtimes={len(runtime_specs)}",
        ]
        if loaded_overrides:
            summary_parts.append("persisted=" + ",".join(loaded_overrides))
        if startup_notes:
            summary_parts.append("actions=" + ";".join(startup_notes))
        log.info("服务初始化就绪 (%s) | logs=%s", " | ".join(summary_parts), log_dir)

        yield
    except Exception:
        log.exception("服务生命周期异常中止")
        raise
    finally:
        log.info("正在优雅停止本地服务与浏览器会话…")
        try:
            from app.agent.runtime import shutdown as shutdown_agent
            await shutdown_agent()
        except Exception:
            pass
        if app_runtime._webhook_delivery_task:
            app_runtime._webhook_delivery_task.cancel()
            await asyncio.gather(app_runtime._webhook_delivery_task, return_exceptions=True)
            app_runtime._webhook_delivery_task = None
        follow_tasks = [task for task in app_runtime._follow_sync_tasks.values()
                        if not task.done()]
        extra_tasks = [
            task
            for pool in (
                app_runtime._share_download_tasks.values(),
                app_runtime._matrix_batch_tasks.values(),
                app_runtime._transcript_tasks.values(),
                list(app_runtime._background_tasks),
            )
            for task in pool
            if not task.done()
        ]
        all_bg_tasks = [*follow_tasks, *extra_tasks]
        for task in all_bg_tasks:
            task.cancel()
        if all_bg_tasks:
            await asyncio.gather(*all_bg_tasks, return_exceptions=True)
        if app_runtime.im_receiver:
            await app_runtime.im_receiver.stop_all()
        if app_runtime.engine:
            await app_runtime.engine.stop()
        if app_runtime.browser:
            await app_runtime.browser.stop()
        await app_runtime.channels_bridge.stop()
        await app_runtime.channels_proxy.stop()
        progress_hub.shutdown()
        log.info("服务已安全退出")
        shutdown_logging()
