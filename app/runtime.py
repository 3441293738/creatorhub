"""进程级应用运行时状态容器；供各路由与服务模块共享，避免反向导入 app.main。

Phase 2：配置、视频号桥接器与本地代理管理器改为首次访问时惰性创建，
``import app.runtime`` 不再读取 config.yaml、不再构造通道管理器，也不再拉起浏览器栈。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict
import asyncio
import threading

if TYPE_CHECKING:
    from app.browser.manager import BrowserManager
    from app.config import Config
    from app.engine import MonitorEngine
    from app.platforms.channels import ChannelsBridgeManager, ChannelsProxyManager


browser: BrowserManager | None = None
engine: MonitorEngine | None = None
im_receiver = None      # ImReceiverManager(私信实时接收)
login_tasks: Dict[str, dict] = {}
# 用户手动打开的账号浏览器窗口(account_id -> BrowserContext),留引用防 GC、便于复用/清理
open_browsers: Dict[int, Any] = {}
_file_manager_lock = threading.Lock()
_share_download_sem = asyncio.Semaphore(3)
_follow_sync_jobs: Dict[str, dict] = {}
_follow_sync_tasks: Dict[str, asyncio.Task] = {}
_share_download_jobs: Dict[str, dict] = {}
_share_download_tasks: Dict[str, asyncio.Task] = {}
_matrix_batch_jobs: Dict[str, dict] = {}
_matrix_batch_tasks: Dict[str, asyncio.Task] = {}
_transcript_tasks: Dict[str, asyncio.Task] = {}
_remix_tasks: Dict[str, asyncio.Task] = {}
_background_tasks: set[asyncio.Task] = set()
_webhook_delivery_task: asyncio.Task | None = None
WEB_DIR = Path(__file__).parent / "web"

_lazy_lock = threading.RLock()
_cfg: Config | None = None
_channels_bridge: ChannelsBridgeManager | None = None
_channels_proxy: ChannelsProxyManager | None = None


def get_cfg() -> Config:
    """返回进程级配置，首次调用时读取 config.yaml。"""
    global _cfg
    if _cfg is None:
        with _lazy_lock:
            if _cfg is None:
                from app.config import load_config
                _cfg = load_config()
    return _cfg


def get_channels_bridge() -> ChannelsBridgeManager:
    """返回视频号 WMPF 桥接管理器，首次访问时创建。"""
    global _channels_bridge
    if _channels_bridge is None:
        with _lazy_lock:
            if _channels_bridge is None:
                from app.platforms.channels import ChannelsBridgeManager
                data_dir = Path(get_cfg().db_path).resolve().parent
                _channels_bridge = ChannelsBridgeManager(data_dir)
    return _channels_bridge


def get_channels_proxy() -> ChannelsProxyManager:
    """返回视频号本地代理管理器，首次访问时创建并注册为活动实例。"""
    global _channels_proxy
    if _channels_proxy is None:
        with _lazy_lock:
            if _channels_proxy is None:
                from app.platforms.channels import (
                    ChannelsProxyManager,
                    set_active_proxy_manager,
                )
                data_dir = Path(get_cfg().db_path).resolve().parent
                _channels_proxy = ChannelsProxyManager(data_dir)
                set_active_proxy_manager(_channels_proxy)
    return _channels_proxy


def __getattr__(name: str) -> Any:
    if name == "cfg":
        return get_cfg()
    if name == "channels_bridge":
        return get_channels_bridge()
    if name == "channels_proxy":
        return get_channels_proxy()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), "cfg", "channels_bridge", "channels_proxy"})
