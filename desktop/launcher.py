"""Windows desktop entry point. Source mode uses the same isolated user data.

The frozen executable also hosts --serve child mode; it never
attempts to run `sys.executable -m ...` as if a frozen bootloader were Python.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import urllib.request
import webbrowser
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def resources() -> Path:
    return Path(getattr(sys, "_MEIPASS", ROOT))


def user_directory() -> Path:
    override = os.environ.get("CREATORHUB_DESKTOP_HOME")
    if override:
        return Path(override).expanduser().resolve()
    from desktop.platform_support import default_home
    return default_home()


def version() -> str:
    path = resources() / "desktop-version.txt"
    return path.read_text(encoding="utf-8").strip() if path.exists() else "source"


def prepare_home(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    for name in ("logs", "backups", "runtime"):
        (home / name).mkdir(exist_ok=True)
    config = home / "config.yaml"
    if not config.exists():
        shutil.copy2(resources() / "config.example.yaml", config)


def snapshot(home: Path) -> Path:
    """Offline pre-upgrade config/database snapshot; media/Profile stay in place."""
    import yaml
    config = home / "config.yaml"
    raw = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    db = Path((raw.get("storage") or {}).get("db_path", "data/creatorhub.db"))
    if not db.is_absolute():
        db = home / db
    filename = home / "backups" / f"settings-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.zip"
    with zipfile.ZipFile(filename, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(config, "config.yaml")
        if db.is_file():
            temp = home / "runtime" / f"snapshot-{uuid.uuid4().hex}.db"
            try:
                with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(temp)) as destination:
                    source.backup(destination)
                archive.write(temp, "database.db")
            finally:
                temp.unlink(missing_ok=True)
        archive.writestr("README.txt", "配置与数据库快照，不包含媒体和账号 Profile。\n恢复时停止服务，将 database.db 放回 config.yaml 中 storage.db_path 对应位置。\n完整迁移请另行备份整个 user-data 及自定义目录。\n")
    return filename


class InstanceLock:
    def __init__(self, home: Path, name="desktop.lock"):
        self.file = (home / "runtime" / name).open("a+b")
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                self.file.close()
                raise RuntimeError("本地服务仍在使用此数据目录，请等待旧服务退出后重试。" if name == "service.lock" else "启动管理器已经打开，请检查任务栏或系统托盘。")
        else:
            import fcntl
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def close(self):
        self.file.close()


def bind_local_port(preferred: int = 8000) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind(("127.0.0.1", preferred))
    except OSError:
        sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    return sock


def child_command(*args: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


def utf8_child_environment(**overrides: str) -> dict[str, str]:
    """Return a deterministic Unicode environment for Python child processes."""
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    env.update(overrides)
    return env


def open_service_stdio_log(home: Path):
    """Rotate at most one previous child stdio log so logs/ never grows unbounded."""
    logs_dir = home / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    current = logs_dir / "service-stdio.log"
    previous = logs_dir / "service-stdio.prev.log"
    if current.is_file():
        try:
            current.replace(previous)
        except OSError:
            pass
    return current.open("w", encoding="utf-8", errors="backslashreplace")


def configure_process_streams(home: Path) -> None:
    """Make frozen and redirected output independent of the Windows code page."""
    if sys.stdout is None or sys.stderr is None:
        (home / "logs").mkdir(parents=True, exist_ok=True)
        stream = (home / "logs" / f"process-{os.getpid()}.log").open(
            "a", encoding="utf-8", errors="backslashreplace", buffering=1
        )
        sys.stdout = sys.stderr = stream

    configured = set()
    for stream in (sys.stdout, sys.stderr):
        if id(stream) in configured:
            continue
        configured.add(id(stream))
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (OSError, ValueError):
                # Some embedded/test streams cannot be reconfigured. They remain
                # usable, while real TextIOWrapper streams are forced to UTF-8.
                pass


def serve(home: Path, session: str, install_browser: bool, parent_pid=0) -> int:
    from desktop.lifecycle import watch_parent
    service_lock = InstanceLock(home, "service.lock")
    close_watcher = watch_parent(parent_pid, home / "runtime" / f"{session}.stop")
    try:
        return _serve(home, session, install_browser)
    finally:
        close_watcher()
        service_lock.close()


def _serve(home: Path, session: str, install_browser: bool) -> int:
    os.chdir(home)
    os.environ["CREATORHUB_CONFIG_PATH"] = str(home / "config.yaml")
    os.environ.setdefault("CREATORHUB_LOG_DIR", str(home / "logs"))
    os.environ.pop("DY_CONFIG_PATH", None)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(home / "browsers")
    docs = resources() / "desktop-guide"
    if docs.is_dir():
        os.environ["CREATORHUB_DESKTOP"] = "1"
    else:
        os.environ.pop("CREATORHUB_DESKTOP", None)
    # Opening the workbench must not wait for a browser download. BrowserManager
    # prepares Chromium only when a compatible local browser is actually needed.
    os.environ["CREATORHUB_BROWSER_AUTO_INSTALL"] = "1" if install_browser else "0"
    from fastapi.staticfiles import StaticFiles
    from app.main import app
    import uvicorn

    docs = resources() / "desktop-guide"
    if docs.exists():
        app.mount("/guide", StaticFiles(directory=str(docs), html=True), name="desktop-guide")

    @app.get("/_desktop/ready", include_in_schema=False)
    async def desktop_ready():
        return {"session": session}

    sock = bind_local_port()
    port = sock.getsockname()[1]
    state = home / "runtime" / f"{session}.json"
    temp = state.with_suffix(".tmp")
    temp.write_text(json.dumps({"port": port}), encoding="utf-8")
    temp.replace(state)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, workers=1, access_log=False, log_config=None))
    stop = home / "runtime" / f"{session}.stop"
    def watch_stop():
        while not server.should_exit:
            if stop.exists():
                server.should_exit = True
                return
            time.sleep(.25)
    threading.Thread(target=watch_stop, daemon=True).start()
    try:
        server.run(sockets=[sock])
    finally:
        server.should_exit = True
        sock.close()
        state.unlink(missing_ok=True)
        stop.unlink(missing_ok=True)
    return 0


def update_health_check() -> int:
    """Import/resource readiness only; never start services or migrate user data."""
    import tempfile
    previous = Path.cwd()
    if sys.argv and sys.argv[0]:
        sys.argv[0] = str(Path(sys.argv[0]).resolve())
    with tempfile.TemporaryDirectory(prefix="creatorhub-health-") as temp:
        try:
            os.chdir(temp)
            os.environ["CREATORHUB_CONFIG_PATH"] = str(Path(temp) / "absent.yaml")
            import app as app_pkg
            from app.main import app, WEB_DIR
            from app.platforms._upload_wait import UploadProgressTracker, attach_upload_activity_monitor
            from app.platforms.douyin import (
                DouyinClient,
                DouyinOpenCliClient,
                is_cli_meta_stale,
                pick_authorized_cli_client,
                publish as douyin_publish,
            )
            from app.platforms.tiktok import TikTokNativeClient
            from app.platforms.bilibili import BilibiliClient, publish_bilibili, receive_bili_broadcast
            from app.platforms.rednote import RednoteApiClient, publish_rednote_browser
            from app.platforms.instagram import InstagramClient, publish_instagram
            from app.platforms.twitter import TwitterClient, publish_twitter
            from app.platforms.facebook import FacebookClient, publish_facebook
            from app.platforms.youtube import YouTubeClient, publish_youtube
            from app.platforms.youtube import publish as youtube_publish
            from app.browser import (
                channels_fetcher,
                login_platforms as browser_login_platforms,
                login_xhs as browser_login_xhs,
                storage_state as browser_storage_state,
                tiktok_fetcher,
                youtube_actions,
                youtube_fetcher,
            )
            from app.browser.backends import ADSPOWER_BACKEND, fingerprint_runtime_compat
            from app.browser.adspower import AdsPowerCdpBackend, AdsPowerClient
            from app.browser.identity import webrtc_disable_script
            from app.browser.ks_fetcher import fetch_ks_creator_profile
            from app.browser.login_common import _goto_login_page
            from app.browser.manager import BrowserManager, format_browser_launch_error, is_browser_launch_closed_error
            from app.engine import (
                collection as engine_collection,
                collection_comments as engine_collection_comments,
                collection_discover as engine_collection_discover,
                comment_watches as engine_comment_watches,
                comment_watches_ext as engine_comment_watches_ext,
                download_jobs as engine_download_jobs,
                feed_downloads as engine_feed_downloads,
                feed_fetch as engine_feed_fetch,
                feed_insights as engine_feed_insights,
                feed_watches as engine_feed_watches,
                growth_eval as engine_growth_eval,
                growth_fetch as engine_growth_fetch,
                growth_watches as engine_growth_watches,
                health_probes as engine_health_probes,
                monitor as engine_monitor,
                target_scans as engine_target_scans,
                target_scans_social as engine_target_scans_social,
            )
            from app.platforms.channels import (
                CHANNELS_LINK_TYPES,
                CHANNELS_MARK_TAGS,
                fetch_channels_publish_meta,
                normalize_channels_options,
                open_or_focus_wechat,
                publish as channels_publish,
                validate_channels_options,
            )
            from app.platforms.channels.local_ca import LocalCaManager
            from app.platforms.channels.system_proxy import _sanitize_previous_for_self_chain
            from app.platforms.xhs import (
                browser_writes as xhs_browser_writes,
                comments as xhs_comments,
                creator_api as xhs_creator_api,
                creator_sign as xhs_creator_sign,
                responses as xhs_responses,
            )
            from app.browser.human_interaction import HumanInteractionEngine
            from app.browser import xhs_interaction as browser_xhs_interaction
            from app.services import (
                collections as collections_service,
                download_paths as download_paths_service,
                lifecycle as lifecycle_service,
                link_convert as link_convert_service,
                login_sessions,
                media_library as media_library_service,
                publish_rules as publish_rules_service,
                session_keepalive,
                task_liveness as task_liveness_service,
                task_rules as task_rules_service,
                thumb_cache,
            )
            from app import (
                ai_copywriting,
                announcements as app_announcements,
                adspower_settings,
                douyin_cli_settings,
                event_center,
                media_tools,
                models as app_models,
                monitor_notify as app_monitor_notify,
                notification_config,
                notifier as app_notifier,
                pacing,
                reporting,
                risk,
                risk_admin,
                transport_matrix as app_transport_matrix,
                windowing,
            )
            from app.progress_hub import progress_hub
            from app.logging_setup import RequestLoggingMiddleware, configure_logging, read_log_tail
            from app.diagnostics import build_diagnostic_summary, build_diagnostic_zip, collect_recent_issues
            from app.transcript import (
                analyzer as transcript_analyzer,
                asr as transcript_asr,
                config as transcript_config,
                export as transcript_export,
                media_prep as transcript_media_prep,
                pipeline as transcript_pipeline,
            )
            from app.agent import (
                api as agent_api,
                mcp_server as agent_mcp_server,
                media as agent_media,
                tools as agent_tools,
                workflows as agent_workflows,
            )
            from app.api import (
                account_browser as api_account_browser,
                account_works as api_account_works,
                announcements as api_announcements,
                browser_runtimes as api_browser_runtimes,
                comments as api_comments,
                diagnostics as api_diagnostics,
                douyin_cli as api_douyin_cli,
                feed_collections as api_feed_collections,
                growth_watches as api_growth_watches,
                matrix as api_matrix,
                messages as api_messages,
                monitors as api_monitors,
                notifications as api_notifications,
                pages as api_pages,
                platform_tools as api_platform_tools,
                progress as api_progress,
                publishing as api_publishing,
                risk_control as api_risk_control,
                settings as api_settings,
                share_downloads as api_share_downloads,
                task_queue as api_task_queue,
                transcripts as api_transcripts,
                workbench as api_workbench,
            )
            from desktop.controller import Controller
            from desktop.installer_assets import render_brand_icon
            from desktop.update_network import build_ssl_context
            from desktop.web_shell import SHELL_ASSET_TYPES, ShellServer
            import certifi
            import httpx
            import socksio
            import websockets.asyncio.client
            import yt_dlp
            from yt_dlp_ejs.yt import solver as yt_dlp_ejs_solver
            from patchright._impl._driver import compute_driver_executable
            from imageio_ffmpeg import get_ffmpeg_exe
            import webview
            channels_js = Path(app_pkg.__file__).parent / "platforms" / "channels" / "js"
            assert app and UploadProgressTracker and attach_upload_activity_monitor and DouyinClient and DouyinOpenCliClient and pick_authorized_cli_client and is_cli_meta_stale and TikTokNativeClient and LocalCaManager and open_or_focus_wechat and BilibiliClient and receive_bili_broadcast and publish_bilibili and RednoteApiClient and publish_rednote_browser
            assert douyin_cli_settings.export_douyin_cli_settings and api_douyin_cli.router
            assert InstagramClient and publish_instagram
            assert TwitterClient and publish_twitter
            assert FacebookClient and publish_facebook
            assert YouTubeClient and YouTubeClient._update_ytcfg and publish_youtube and youtube_publish._switch_channel_on_page and youtube_fetcher and youtube_fetcher.switch_youtube_active_channel and youtube_actions and api_platform_tools.switch_youtube_channel
            assert channels_fetcher.fetch_channels_works and channels_fetcher.fetch_channels_self_profile and tiktok_fetcher.fetch_tiktok_profile_works
            assert HumanInteractionEngine and browser_storage_state.capture_context_storage_state and thumb_cache and session_keepalive and ai_copywriting and pacing.PagePacer and reporting._clean_xml_text and risk.classify_platform_error and risk.is_browser_closed_error and risk.sanitize_verification_url and risk.extract_verification_url and risk.is_xhs_family_hard_risk and "verification_url" in app_models.AccountRiskState.model_fields and risk_admin and progress_hub and progress_hub.update_if_exists and progress_hub.remove_by_account
            assert fingerprint_runtime_compat("150.0.7871.186").get("auto_disable_spoofing") == ("canvas",)
            assert ADSPOWER_BACKEND == "adspower" and AdsPowerClient and AdsPowerCdpBackend and adspower_settings.get_adspower_config and adspower_settings.public_adspower_config
            assert webrtc_disable_script and windowing.send_window_to_back and windowing.restore_windows_to_back and windowing._match_background_handles and fetch_ks_creator_profile and _goto_login_page and _sanitize_previous_for_self_chain and media_tools.prepared_cover_file and media_tools.cover_to_data_uri
            assert BrowserManager.active_headed_context_summary and BrowserManager.close_idle_platform_contexts and format_browser_launch_error and is_browser_launch_closed_error and engine_health_probes.HealthProbeMixin._keepalive_failure_backoff_until and engine_health_probes.HealthProbeMixin._effective_keepalive_interval_seconds and engine_health_probes.HealthProbeMixin._account_keepalive_due and collections_service._active_risk_verification_url and collections_service._collection_verify_url and collections_service._collection_content_url and collections_service._collection_comment_ordering and collections_service._collection_comment_query and engine_collection.KeywordCollector._xhs_read_mode and engine_collection.KeywordCollector._xhs_browser_reads_enabled and engine_collection.KeywordCollector._remember_verification_url and engine_collection.KeywordCollector._clear_verification_url and engine_collection.KeywordCollector._load_completed_works and engine_collection_discover.CollectionDiscoverMixin._discover_xhs_source and engine_collection_discover.CollectionDiscoverMixin._materialize_xhs_source and engine_collection_discover.CollectionDiscoverMixin._discover_rednote_source
            assert engine_monitor.MonitorEngine._raise_if_fatal_work_error and engine_target_scans.TargetScanMixin._target_trigger_url and engine_comment_watches_ext.CommentWatchPlatformsMixin.clear_xhs_family_api_cooldown and engine_comment_watches_ext.CommentWatchPlatformsMixin._xhs_family_api_in_cooldown and api_account_browser.open_account_browser and api_account_browser._platform_url_allowed and api_risk_control._account_risk_view and api_risk_control.clear_account_risk and api_pages.favicon_ico and api_pages.favicon_svg
            assert engine_download_jobs.MediaDownloadMixin.cancel_content_download and engine_download_jobs._collect_comment_work_ids and engine_download_jobs._format_comment_notification_body and engine_collection_comments.CollectionCommentsMixin.cancel_collection_download and engine_target_scans_social.SocialTargetScanMixin._enrich_youtube_awemes and engine_target_scans_social.SocialTargetScanMixin._persist_social_records and engine_comment_watches.is_placeholder_watch_title and engine_comment_watches.format_douyin_video_watch_meta and engine_comment_watches.douyin_video_author_payload and engine_comment_watches.preserve_comment_cursors and engine_comment_watches._merge_seen_ids and engine_comment_watches.CommentWatchMixin._load_work_known_and_watermark and engine_comment_watches.CommentWatchMixin._record_work_cursor and app_models.CommentWatchWorkCursor
            assert login_sessions.has_active_open_browser and login_sessions.close_open_browser_for_account and lifecycle_service._detach_proactor_server and lifecycle_service._install_win32_proactor_disconnect_fix
            assert api_browser_runtimes.get_adspower_browser_config and api_browser_runtimes.list_adspower_profiles and api_browser_runtimes.import_account_from_adspower and api_task_queue.batch_delete_tasks and api_task_queue.task_queue_clear_stats and api_task_queue.clear_task_queue and api_task_queue._failure_help and api_account_works.list_work_comments and api_monitors.batch_add_monitors and api_monitors.batch_update_monitors and api_comments.batch_add_watches and api_comments.batch_update_watches and api_comments.clear_comments
            assert CHANNELS_LINK_TYPES and CHANNELS_MARK_TAGS and normalize_channels_options and validate_channels_options and fetch_channels_publish_meta and api_platform_tools.get_channels_publish_meta and channels_publish._find_visible_component_dialog and channels_publish._search_drama and channels_publish._select_drama_in_dialog
            assert douyin_publish._is_upload_busy and douyin_publish._is_media_ready and douyin_publish._button_is_clickable and douyin_publish._is_publish_redirect_url and HumanInteractionEngine.scroll_to_locator and HumanInteractionEngine._point_hits_locator
            assert xhs_comments.collect_note_comments and xhs_creator_sign.deterministic_b1_fields and xhs_creator_sign.next_account_sign_count and xhs_creator_sign.account_session_loadts and xhs_creator_api.XhsCreatorApi.personal_info and xhs_creator_api.XhsCreatorApi.note_count and xhs_creator_api.parse_creator_user and xhs_responses.check_http_status and xhs_responses.extract_risk_headers and xhs_responses.build_xhs_family_captcha_url and xhs_responses.parse_response and browser_login_xhs._collect_xhs_creator_stats and browser_login_xhs._probe_xhs_creator_page and browser_xhs_interaction.iter_typing_units and browser_xhs_interaction.utf16_len and browser_xhs_interaction.truncate_utf16 and browser_xhs_interaction.XhsInteractionPolicy.dismiss_guide_popovers and xhs_browser_writes.normalize_xhs_title and xhs_browser_writes.normalize_xhs_body and xhs_browser_writes._confirm_draft_leave_modal and browser_login_platforms._is_adspower_identity and browser_login_platforms._acquire_login_page and browser_login_platforms._ks_login_modal_visible
            assert link_convert_service.XHS_FAMILY_PLATFORMS and link_convert_service.is_convertible_platform_pair and link_convert_service.parse_xhs_family_url and link_convert_service.convert_xhs_family_url_sync and link_convert_service.expand_xhs_family_short_url and link_convert_service.convert_single_link and link_convert_service.convert_links_batch and api_share_downloads.convert_links_endpoint and api_share_downloads.detect_target_input
            assert download_paths_service.normalize_user_dir_input and download_paths_service.inspect_download_dir and download_paths_service.ensure_writable_download_dir and download_paths_service.pick_folder_dialog and download_paths_service.picker_supported and api_settings.inspect_download_dir_endpoint and api_settings.pick_download_dir_endpoint and api_settings.open_download_dir_endpoint
            assert media_library_service.list_library and media_library_service.resolve_refs and media_library_service.verify_selection and media_library_service.warn_reused_media and publish_rules_service.VISIBILITIES and publish_rules_service.check_visibility and task_liveness_service.is_task_live and task_rules_service.login_attention and task_rules_service.validate_monitor_input and api_publishing.browse_library and api_publishing.preflight_single and api_matrix.preflight_matrix and app_transport_matrix.resolve_transport
            assert "feishu" in app_notifier.CHANNEL_TYPES and app_notifier.record_delivery and app_notifier.send_one and app_notifier._format_rich_markdown and app_notifier._format_telegram_html and notification_config.NOTIFICATION_EVENTS and any(item.get("key") == "work_growth" for item in notification_config.NOTIFICATION_EVENTS) and notification_config.validate_channel_config and notification_config.config_summary_tags and event_center.WEBHOOK_EVENTS and any(item.get("key") == "work.growth_alert" for item in event_center.WEBHOOK_EVENTS) and event_center.merge_and_validate_headers and event_center.test_webhook_subscription
            assert app_monitor_notify.MONITOR_NOTIFY_SCHEMAS and len(app_monitor_notify.MONITOR_NOTIFY_SCHEMAS) == 4 and app_monitor_notify.export_monitor_notify_schemas and app_monitor_notify.parse_channel_ids_json and app_monitor_notify.dump_channel_ids and app_monitor_notify.parse_notify_payload_json and app_monitor_notify.dump_notify_payload and app_monitor_notify.normalize_notify_payload and app_monitor_notify.build_work_url and app_monitor_notify.build_user_profile_url and app_monitor_notify.format_new_work_notification and app_monitor_notify.format_new_comment_notification and app_monitor_notify.format_new_danmaku_notification
            assert api_notifications.notification_meta and api_notifications.list_notification_history and api_notifications.webhook_meta and api_notifications.webhook_stats and api_notifications.test_draft_webhook and app_models.NotificationDeliveryLog
            assert api_progress._register_progress_stream and api_progress._MAX_PROGRESS_STREAMS_PER_CLIENT >= 2 and api_messages._register_dm_stream and api_messages._MAX_DM_STREAMS_PER_CLIENT >= 2 and api_workbench.nav_badges
            assert api_feed_collections.router and engine_feed_fetch.FEED_PLATFORM_SPECS and len(engine_feed_fetch.FEED_PLATFORM_SPECS) == 11 and engine_feed_watches.ingest_feed_items and engine_feed_downloads.FeedDownloadMixin and engine_feed_insights.compute_feed_insights and engine_feed_insights.work_signal_summary and reporting.build_feed_works_report and app_models.FeedCollectionTask and app_models.FeedWork and app_models.FeedDiscovery
            assert api_growth_watches.router and api_growth_watches.get_growth_capabilities and api_growth_watches.list_growth_watches and api_growth_watches.get_growth_health_summary and api_growth_watches.compare_work_growth_trends and api_growth_watches.export_growth_watch_xlsx and engine_growth_eval.SUPPORTED_PLATFORMS and len(engine_growth_eval.SUPPORTED_PLATFORMS) == 11 and engine_growth_eval.evaluate_and_persist_samples and engine_growth_eval.format_growth_alert_messages and engine_growth_fetch.fetch_growth_samples and engine_growth_watches.GrowthWatchMixin and reporting.build_growth_watch_report and reporting.build_growth_overview_report and app_models.GrowthWatchIdReservation and app_models.WorkGrowthWatch and app_models.WorkGrowthRule and app_models.WorkTrackedItem and app_models.WorkMetricSnapshot and app_models.WorkGrowthAlertState and app_models.WorkGrowthAlertLog
            assert configure_logging and read_log_tail and RequestLoggingMiddleware._extract_error_detail and build_diagnostic_summary and build_diagnostic_zip and collect_recent_issues and api_diagnostics and api_announcements.router and app_announcements.build_announcements_response and app_announcements.BUNDLED_ANNOUNCEMENTS_PATH.is_file() and api_matrix and api_matrix.delete_media_hub_items and api_progress and api_transcripts and api_transcripts.cleanup_transcript_local_files
            assert transcript_config.public_transcript_settings and transcript_config.classify_model_id and transcript_media_prep.probe_media_streams and transcript_asr.test_asr_connection and transcript_asr.test_multimodal_audio_connection and transcript_analyzer.analyze_transcript and transcript_export.build_transcripts_workbook and transcript_pipeline.recover_interrupted_transcripts
            assert agent_api.create_router and agent_media.clean_local_path_token and agent_media.register_preview_token and agent_media.resolve_preview_token and agent_media.resolve_user_attachments and agent_media.extract_media_paths_from_text and agent_workflows.ACTION_TOOL_SPECS and agent_workflows.preflight_plan and agent_workflows.apply_plan and agent_tools.list_media_transcripts and agent_tools.get_media_transcript and "list_media_transcripts" in agent_mcp_server.ALLOWED_TOOLS
            assert websockets.asyncio.client and Controller and ShellServer and SHELL_ASSET_TYPES.get("app.css") and webview
            assert httpx and socksio and Path(certifi.where()).is_file() and build_ssl_context().cert_store_stats().get("x509_ca", 0) > 0
            assert yt_dlp and yt_dlp_ejs_solver.core() and yt_dlp_ejs_solver.lib()
            assert render_brand_icon(32).size == (32, 32)
            for web_asset in ("index.html", "app.js", "appearance.js", "appearance.css", "engine-settings.js", "workbench.js", "workbench.css", "agent.css", "favicon.svg", "favicon.ico"):
                assert (WEB_DIR / web_asset).is_file(), web_asset
            assert (channels_js / "finder_proxy_bridge.js").is_file()
            assert (channels_js / "finder_native_protocol.js").is_file()
            assert (channels_js / "finder_protocol_browser_bootstrap.js").is_file()
            for name in ("desktop/web/app.js", "desktop/web/app.css", "desktop/web/index.html", "config.example.yaml", "LICENSE"):
                assert (resources() / name).is_file(), name
            assert all(Path(path).is_file() for path in compute_driver_executable())
            assert Path(get_ffmpeg_exe()).is_file()
            verify_shared_runtimes()
            return 0
        finally:
            os.chdir(previous)


def verify_shared_runtimes():
    """Offline packaging gate: JS signing dependencies and video decode work."""
    if not getattr(sys, "frozen", False):
        return
    from app.runtime_tools import find_node, find_ffmpeg
    from app.media_tools import video_cover_and_meta
    from app.processes import child_options
    import tempfile
    node = find_node()
    assert node
    # An absolute module directory avoids relying on the caller's PATH/CWD.
    module = str(resources() / "node_modules" / "crypto-js")
    subprocess.run([node, "-e", "if (!require(process.argv[1]).SHA256) process.exit(1)", module],
                   check=True, timeout=15, **child_options())
    from app.platforms.xhs import creator_sign
    try:
        assert creator_sign.available(), "Bundled Node signing runtime check failed"
        assert creator_sign._ctx("xhs_rap.js").eval("1 + 1") == 2
        assert creator_sign._ctx("xhs_rap.js").eval("'中文运行环境'") == "中文运行环境"
    finally:
        creator_sign.close_signers()
    with tempfile.TemporaryDirectory(prefix="creatorhub-media-check-") as directory:
        path = Path(directory) / "sample.mp4"
        subprocess.run([find_ffmpeg(), "-nostdin", "-y", "-f", "lavfi", "-i",
                        "color=c=blue:s=160x90:r=25:d=1", "-c:v", "libx264", str(path)],
                       check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       **child_options())
        cover, meta = video_cover_and_meta(path)
        assert cover.startswith(b"\xff\xd8") and meta["video"]["width"] == 160


def recover_interrupted_update(home):
    from desktop.update_delta import read_journal
    try:
        journal = read_journal(home)
    except ValueError:
        raise RuntimeError("上次更新记录已损坏，请使用完整安装包修复。用户数据与更新备份保留。") from None
    if not journal or journal.get("phase") in {"committed", "rolled_back"}:
        return False
    from desktop.update_helper import clean_environment
    helper = home / "runtime/updates" / journal["attempt"] / "CreatorHubUpdater.exe"
    ready = home / "runtime/update-recovery-ready.json"
    ready.unlink(missing_ok=True)
    (home / "runtime/update-recovery-cancel").unlink(missing_ok=True)
    child = subprocess.Popen([str(helper), "--recover-home", str(home), "--parent-pid", str(os.getpid())],
                             cwd=home, env=clean_environment(), creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if child.poll() is not None:
            break
        if ready.is_file() and ready.stat().st_size < 1024:
            ready_data = json.loads(ready.read_text(encoding="utf-8"))
            if isinstance(ready_data, dict) and ready_data.get("pid") == os.getpid():
                return True
        time.sleep(.1)
    (home / "runtime/update-recovery-cancel").touch()
    raise RuntimeError("上次更新中断，请使用完整安装包修复。用户数据与更新备份保留。")


class Launcher:
    def __init__(self, home: Path):
        import tkinter as tk
        self.home, self.events = home, queue.Queue()
        self.process = None
        self.session = None
        self.url = None
        self.busy = False
        self.closing = False
        self.tray = None
        self.launch_done = threading.Event()
        self.launch_done.set()
        self.lock = InstanceLock(home)
        self.root = tk.Tk()
        from desktop.ui import LauncherView
        self.view = LauncherView(self, version())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.poll)

    def start(self):
        if self.closing or self.busy or (self.process and self.process.poll() is None):
            return
        self.busy = True
        self.launch_done.clear()
        self.start_button.configure(state="disabled")
        self.view.phase("starting")
        self.progress.start()
        self.status.set("正在准备运行环境…")
        self.events.put(("detail", "首次下载可能需要数分钟；失败后可点“启动 / 重试”。"))
        threading.Thread(target=self.launch_worker, daemon=True).start()

    def launch_worker(self):
        try:
            marker = self.home / "runtime" / "last-version.txt"
            current = version()
            if marker.exists() and marker.read_text(encoding="utf-8") != current:
                self.events.put(("status", "升级前备份配置与数据库…"))
                snapshot(self.home)
            self.session = uuid.uuid4().hex
            if self.closing:
                return
            self.events.put(("status", "正在启动；如缺少浏览器组件，将自动下载…"))
            with open_service_stdio_log(self.home) as output:
                env = utf8_child_environment(
                    CREATORHUB_DESKTOP_HOME=str(self.home),
                    CREATORHUB_LOG_DIR=str(self.home / "logs"),
                )
                self.process = subprocess.Popen(child_command("--serve", "--session", self.session, "--parent-pid", str(os.getpid())),
                    cwd=self.home, env=env, stdout=output, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            started = time.monotonic()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            while self.process.poll() is None:
                if self.closing:
                    return
                state = self.home / "runtime" / f"{self.session}.json"
                if state.exists():
                    port = json.loads(state.read_text(encoding="utf-8"))["port"]
                    url = f"http://127.0.0.1:{port}"
                    try:
                        with opener.open(url + "/_desktop/ready", timeout=1) as response:
                            ready = json.load(response).get("session") == self.session
                        if ready:
                            marker.write_text(current, encoding="utf-8")
                            self.events.put(("ready", url))
                            return
                    except (OSError, ValueError):
                        pass
                if time.monotonic() - started > 120:
                    self.events.put(("detail", "仍在准备。下载受网络影响，可查看数据目录下 logs；停止并退出后可重试。"))
                time.sleep(.5)
            self.events.put(("error", f"启动未完成（退出码 {self.process.returncode}）。请检查网络，并查看 logs 中本次 desktop / process 日志；日志可能含私人数据，不要直接公开。"))
        except Exception as exc:
            self.events.put(("error", f"启动失败：{exc}"))
        finally:
            self.launch_done.set()

    def poll(self):
        try:
            while True:
                event, value = self.events.get_nowait()
                if event == "status":
                    self.status.set(value)
                elif event == "detail":
                    self.detail.set(value)
                elif event == "ready":
                    if self.closing:
                        continue
                    self.url, self.busy = value, False
                    self.progress.stop()
                    self.view.phase("ready", value)
                    self.status.set("工作台已就绪")
                    self.detail.set("关闭网页不会停止任务。退出时点击“停止并退出”。")
                    self.open_button.configure(state="normal")
                    self.open_panel()
                elif event == "error":
                    self.busy = False
                    self.progress.stop()
                    self.view.phase("error")
                    self.status.set("启动遇到了问题")
                    self.detail.set(value)
                    self.start_button.configure(state="normal")
                elif event == "show":
                    self.root.deiconify()
                    self.root.lift()
                elif event == "exit":
                    self.close()
                elif event == "stopped":
                    if self.tray:
                        self.tray.stop()
                    self.lock.close()
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        if self.url and self.process and self.process.poll() is not None and not self.closing:
            self.url = None
            self.open_button.configure(state="disabled")
            self.events.put(("error", "本地服务已停止。查看 logs 中的错误后，可点击启动 / 重试。"))
        self.root.after(150, self.poll)

    def open_data(self):
        from tkinter import messagebox
        try:
            from desktop.platform_support import open_folder
            open_folder(self.home)
        except OSError as exc:
            messagebox.showerror("打开目录失败", str(exc))

    def open_panel(self):
        if self.url:
            webbrowser.open(self.url)

    def open_guide(self):
        if self.url and (resources() / "desktop-guide").exists():
            webbrowser.open(self.url + "/guide/")
        else:
            webbrowser.open("https://3441293738.github.io/creatorhub/guide/")

    def hide(self):
        from tkinter import messagebox
        try:
            if not self.tray:
                import pystray
                from desktop.ui import brand_image
                icon = brand_image()
                self.tray = pystray.Icon("CreatorHub", icon, "CreatorHub 正在本地运行", menu=pystray.Menu(
                    pystray.MenuItem("打开管理器", lambda: self.events.put(("show", None)), default=True),
                    pystray.MenuItem("停止并退出", lambda: self.events.put(("exit", None)))))
                self.tray.run_detached()
            self.root.withdraw()
        except Exception as exc:
            messagebox.showinfo("托盘未就绪", f"请使用任务栏最小化；启动窗口仍保留。\n{exc}")

    def diagnostics(self):
        from tkinter import filedialog, messagebox
        import platform
        from app.logging_setup import read_log_tail
        path = filedialog.asksaveasfilename(title="导出脱敏诊断摘要", defaultextension=".json", initialfile="creatorhub-diagnostics.json")
        if path:
            logs_dir = self.home / "logs"
            data = {
                "app_version": version(),
                "os": platform.system(),
                "os_release": platform.release(),
                "arch": platform.machine(),
                "python": platform.python_version(),
                "frozen": bool(getattr(sys, "frozen", False)),
                "service_running": bool(self.process and self.process.poll() is None),
                "exit_code": self.process.poll() if self.process else None,
                "error_log_tail": read_log_tail(logs_dir / "error.log", max_lines=80, max_bytes=32768, for_export=True),
                "app_log_tail": read_log_tail(logs_dir / "app.log", max_lines=80, max_bytes=32768, for_export=True),
                "stdio_log_tail": read_log_tail(logs_dir / "service-stdio.log", max_lines=60, max_bytes=24576, for_export=True),
            }
            try:
                Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                messagebox.showinfo("已导出", "脱敏诊断摘要已保存（已自动剔除账号凭据、密钥与本机路径）。")
            except OSError as exc:
                messagebox.showerror("保存失败", str(exc))

    def close(self):
        from tkinter import messagebox
        if self.closing:
            return
        if not messagebox.askyesno("停止并退出", "退出会停止本地任务。确定停止服务并退出？"):
            return
        self.closing = True
        self.view.phase("stopping")
        self.status.set("正在停止本地服务…")
        self.progress.start()
        threading.Thread(target=self.stop_worker, daemon=True).start()

    def stop_worker(self):
        # Wait for a concurrent pre-start backup/spawn to finish before closing.
        self.launch_done.wait()
        if self.process and self.process.poll() is None:
            (self.home / "runtime" / f"{self.session}.stop").touch()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                # Only terminate our owned child tree, never all Python/Chrome.
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                                   creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
                else:
                    self.process.terminate()
                self.process.wait()
        self.events.put(("stopped", None))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--session", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--update-health-check", action="store_true")
    parser.add_argument("--skip-browser-install", action="store_true")
    parser.add_argument("--legacy-ui", action="store_true", help="Use the legacy emergency window")
    parser.add_argument("--no-autostart", action="store_true")
    args = parser.parse_args()
    if args.update_health_check:
        return update_health_check()
    home = user_directory()
    prepare_home(home)
    if os.name == "nt" and getattr(sys, "frozen", False) and recover_interrupted_update(home):
        return 0
    if args.serve:
        if not args.session or any(c not in "0123456789abcdef" for c in args.session):
            raise ValueError("Invalid desktop session")
        return serve(home, args.session, not args.skip_browser_install, args.parent_pid)
    try:
        if args.legacy_ui:
            ui = Launcher(home)
            ui.root.mainloop()
        else:
            from desktop.web_shell import run_desktop
            # Older installed updaters restart without CLI flags. Honor their
            # result/pending markers before Controller consumes the result.
            update_restart = any((home / "runtime" / name).exists()
                                 for name in ("update-result.json", "update-pending.json"))
            run_desktop(home, autostart=not args.no_autostart and not update_restart,
                        install_browser=not args.skip_browser_install)
    except Exception as exc:
        from tkinter import messagebox
        messagebox.showerror("CreatorHub 启动提示", str(exc))
        return 1
    return 0


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    configure_process_streams(user_directory())
    try:
        result = main()
    except Exception:
        import traceback
        traceback.print_exc()
        result = 1
    raise SystemExit(result)
