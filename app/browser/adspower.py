"""AdsPower Local API client and Patchright CDP session backend."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx

from .backends import ADSPOWER_BACKEND, BrowserBackendUnavailableError
from .identity import Identity

_log = logging.getLogger("creatorhub.browser.adspower")


class AdsPowerError(RuntimeError):
    """Raised when AdsPower Local API rejects or fails a request."""


class AdsPowerUnavailableError(BrowserBackendUnavailableError):
    """Raised when AdsPower Local API is unreachable or misconfigured."""


@dataclass
class AdsPowerCdpSession:
    browser: Any
    context: Any
    profile_id: str
    profile_name: str
    ws_url: str
    started_by_us: bool = False
    last_used: float = 0.0


def _normalize_profile_row(item: dict[str, Any]) -> dict[str, Any]:
    profile_id = str(item.get("user_id") or item.get("profile_id") or "").strip()
    serial = item.get("serial_number")
    if serial is None or str(serial).strip() == "":
        serial = item.get("profile_no")
    proxy_cfg = item.get("user_proxy_config")
    proxy_cfg = proxy_cfg if isinstance(proxy_cfg, dict) else {}
    proxy_soft = str(proxy_cfg.get("proxy_soft") or "").strip()
    proxy_type = str(proxy_cfg.get("proxy_type") or "").strip()
    host = str(proxy_cfg.get("proxy_host") or "").strip()
    port = str(proxy_cfg.get("proxy_port") or "").strip()
    ip = str(item.get("ip") or "").strip()
    ip_country_raw = str(item.get("ip_country") or "").strip()
    ip_country = (
        ip_country_raw.upper()
        if len(ip_country_raw) == 2 and ip_country_raw.isascii() and ip_country_raw.isalpha()
        else ip_country_raw
    )
    proxy_label = ""
    if proxy_soft.lower() not in {"no_proxy", "noproxy", "none", "direct"}:
        if proxy_type and proxy_type.lower() not in {"no_proxy", "noproxy", "none", "direct"}:
            endpoint = f"{host}:{port}" if host and port else host
            proxy_label = f"{proxy_type} {endpoint}".strip()
        elif host:
            endpoint = f"{host}:{port}" if port else host
            proxy_label = f"{proxy_soft} {endpoint}".strip() if proxy_soft and proxy_soft.lower() != "other" else endpoint
        elif proxy_soft and proxy_soft.lower() != "other":
            proxy_label = proxy_soft
    return {
        "profile_id": profile_id,
        "serial_number": ("" if serial is None else str(serial).strip()),
        "name": str(item.get("name") or "").strip(),
        "group_id": str(item.get("group_id") or "").strip(),
        "group_name": str(item.get("group_name") or "").strip(),
        "remark": str(item.get("remark") or "").strip(),
        "username": str(item.get("username") or "").strip(),
        "domain_name": str(item.get("domain_name") or item.get("platform") or "").strip(),
        "proxy_type": proxy_type,
        "proxy_label": proxy_label,
        "ip": ip or host,
        "ip_country": ip_country,
        "created_time": str(item.get("created_time") or "").strip(),
    }


def _is_firefox_kernel_payload(data: dict[str, Any] | None) -> bool:
    if not isinstance(data, dict):
        return False
    if str(data.get("marionette_port") or "").strip():
        return True
    webdriver = str(data.get("webdriver") or "").strip().lower()
    if "geckodriver" in webdriver or "flower_" in webdriver or "\\flower" in webdriver or "/flower" in webdriver:
        return True
    ws_obj = data.get("ws")
    ws_pup = str(ws_obj.get("puppeteer") or "").strip() if isinstance(ws_obj, dict) else str(ws_obj or "").strip()
    if ws_pup and "/devtools/" not in ws_pup.lower() and ws_pup.rstrip("/").lower().endswith("/session"):
        return True
    return False


def _extract_cdp_endpoint(data: dict[str, Any] | None) -> str:
    if not isinstance(data, dict):
        return ""
    ws_obj = data.get("ws")
    if isinstance(ws_obj, dict):
        pup = str(ws_obj.get("puppeteer") or "").strip()
        if pup:
            return pup
        sel = str(ws_obj.get("selenium") or "").strip()
        if sel:
            return sel if "://" in sel else f"http://{sel}"
    elif isinstance(ws_obj, str) and ws_obj.strip():
        return ws_obj.strip()
    http_addr = str(data.get("http") or "").strip()
    if http_addr:
        return http_addr if "://" in http_addr else f"http://{http_addr}"
    port = str(data.get("debug_port") or data.get("port") or "").strip()
    if port.isdigit():
        return f"http://127.0.0.1:{port}"
    return ""


class AdsPowerClient:
    """Async client for AdsPower Local API (default http://127.0.0.1:50325).

    Always sets ``trust_env=False`` so local Clash/system HTTP proxies never
    hijack loopback requests to AdsPower, sends ``Authorization: Bearer <key>``
    when configured, and paces requests to stay within AdsPower's Local API
    rate limits.
    """

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:50325",
        *,
        api_key: str = "",
        timeout: float = 30.0,
        open_timeout: float = 180.0,
        min_interval: float = 0.65,
    ):
        self.api_url = str(api_url or "http://127.0.0.1:50325").strip().rstrip("/")
        self.api_key = str(api_key or "").strip()
        self.timeout = max(3.0, float(timeout))
        self.open_timeout = max(self.timeout, float(open_timeout))
        self.min_interval = max(0.0, float(min_interval))
        self._pace_lock = asyncio.Lock()
        self._last_call = 0.0

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        retry_rate_limit: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.api_url}{path}"
        req_timeout = self.timeout if timeout is None else max(3.0, float(timeout))
        max_attempts = 3 if retry_rate_limit else 1
        backoff_waits = (1.1, 1.6, 2.2)
        for attempt in range(max_attempts):
            async with self._pace_lock:
                elapsed = time.monotonic() - self._last_call
                if self._last_call > 0 and elapsed < self.min_interval:
                    await asyncio.sleep(self.min_interval - elapsed)
                self._last_call = time.monotonic()
                try:
                    async with httpx.AsyncClient(
                        trust_env=False,
                        timeout=req_timeout,
                    ) as client:
                        resp = await client.request(
                            method.upper(),
                            url,
                            params=params,
                            json=json_body,
                            headers=self._headers(),
                        )
                except httpx.ConnectError as exc:
                    raise AdsPowerUnavailableError(
                        f"无法连接 AdsPower 本地接口（{self.api_url}），请确认 AdsPower 客户端已启动、登录并开启 Local API"
                    ) from exc
                except httpx.TimeoutException as exc:
                    if "/browser/start" in path or "/browser-profile/start" in path:
                        raise AdsPowerUnavailableError(
                            f"AdsPower 启动环境超时（已等待 {int(req_timeout)} 秒）。"
                            "若首次启动新内核正在下载/解压或环境代理检测较慢，请在 AdsPower 客户端确认环境就绪后重试"
                        ) from exc
                    raise AdsPowerUnavailableError(
                        f"连接 AdsPower 本地接口超时（{self.api_url}）"
                    ) from exc
                except httpx.HTTPError as exc:
                    raise AdsPowerUnavailableError(
                        f"访问 AdsPower 本地接口失败：{type(exc).__name__}"
                    ) from exc

            if resp.status_code in {401, 403}:
                raise AdsPowerError("AdsPower API Key 鉴权失败，请检查 API Key 设置")
            if resp.status_code >= 500:
                raise AdsPowerError(f"AdsPower 本地接口返回 HTTP {resp.status_code}")
            try:
                data = resp.json()
            except ValueError as exc:
                raise AdsPowerError(
                    f"AdsPower 接口返回了非 JSON 响应（HTTP {resp.status_code}）"
                ) from exc
            if not isinstance(data, dict):
                raise AdsPowerError("AdsPower 接口返回格式异常")

            if data.get("code") == 0:
                return data
            msg = str(data.get("msg") or "").strip()
            lower_msg = msg.lower()
            if (
                retry_rate_limit
                and attempt + 1 < max_attempts
                and (
                    "too many" in lower_msg
                    or "request per second" in lower_msg
                    or "rate" in lower_msg
                    or "频繁" in msg
                    or "频率" in msg
                )
            ):
                await asyncio.sleep(backoff_waits[min(attempt, len(backoff_waits) - 1)])
                continue
            if (
                "api-key" in lower_msg
                or "api key" in lower_msg
                or "apikey" in lower_msg
                or "mismatch" in lower_msg
                or "unauthorized" in lower_msg
                or "token" in lower_msg
                or "密钥" in msg
            ):
                raise AdsPowerError(
                    f"AdsPower API Key 校验失败（{msg or '请检查 API Key'}），请在 AdsPower 客户端「API」页面复制正确的 API Key"
                )
            if (
                "updating" in lower_msg
                or "waiting for download" in lower_msg
                or "downloading" in lower_msg
                or "正在下载" in msg
                or "正在更新" in msg
            ):
                raise AdsPowerError(
                    f"AdsPower 浏览器内核正在下载/更新中（{msg}），请在 AdsPower 客户端等待该 SunBrowser 内核下载完成后重试，或在环境编辑中切换为本机已下载的 SunBrowser 版本"
                )
            raise AdsPowerError(msg or "AdsPower 本地接口调用失败")
        raise AdsPowerError("AdsPower 本地接口请求频率受限，请稍后重试")

    async def status(self) -> dict[str, Any]:
        """Verify AdsPower Local API reachability and API Key authentication."""
        await self._request("GET", "/status", retry_rate_limit=False)
        # /status does not enforce Bearer API Key verification on newer builds;
        # follow up with a 1-row profile list probe to verify API Key validity.
        await self._request(
            "GET",
            "/api/v1/user/list",
            params={"page": 1, "page_size": 1},
            retry_rate_limit=True,
        )
        return {
            "ok": True,
            "api_url": self.api_url,
            "message": "AdsPower Local API 已就绪（接口与 API Key 验证通过）",
        }

    async def list_profiles(
        self,
        *,
        page: int = 1,
        page_size: int = 100,
        group_id: str = "",
        search: str = "",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "page_size": max(1, min(100, int(page_size))),
        }
        if str(group_id or "").strip():
            params["group_id"] = str(group_id).strip()
        payload = await self._request("GET", "/api/v1/user/list", params=params)
        data = payload.get("data")
        raw_list = data.get("list") if isinstance(data, dict) else []
        rows = [
            _normalize_profile_row(item)
            for item in (raw_list or [])
            if isinstance(item, dict)
            and str(item.get("user_id") or item.get("profile_id") or "").strip()
        ]
        needle = str(search or "").strip().lower()
        if needle:
            rows = [
                row for row in rows
                if any(
                    needle in str(row.get(field) or "").lower()
                    for field in (
                        "name",
                        "profile_id",
                        "serial_number",
                        "remark",
                        "group_name",
                        "ip",
                        "ip_country",
                        "proxy_label",
                        "domain_name",
                    )
                )
            ]
        return rows

    async def active_profile(self, profile_id: str) -> dict[str, Any]:
        pid = str(profile_id or "").strip()
        if not pid:
            return {"active": False, "ws": "", "is_firefox": False, "data": {}}
        payload = await self._request(
            "GET",
            "/api/v1/browser/active",
            params={"user_id": pid},
            retry_rate_limit=True,
            timeout=12.0,
        )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        is_active = str(data.get("status") or "").strip().lower() == "active"
        return {
            "active": is_active,
            "ws": _extract_cdp_endpoint(data) if is_active else "",
            "is_firefox": _is_firefox_kernel_payload(data) if is_active else False,
            "data": data,
        }

    async def is_profile_alive(self, profile_id: str) -> bool:
        info = await self.active_profile(profile_id)
        return bool(info["active"])

    async def open_profile(
        self,
        profile_id: str,
        *,
        ip_tab: bool = False,
        open_tabs: bool = False,
    ) -> dict[str, Any]:
        pid = str(profile_id or "").strip()
        if not pid:
            raise AdsPowerError("AdsPower 环境 ID 不能为空")
        params = {
            "user_id": pid,
            "ip_tab": "1" if ip_tab else "0",
            # AdsPower API: open_tabs=1 suppresses opening extra default/history tabs.
            "open_tabs": "0" if open_tabs else "1",
            "cdp_mask": "1",
        }
        payload = await self._request(
            "GET",
            "/api/v1/browser/start",
            params=params,
            retry_rate_limit=True,
            timeout=self.open_timeout,
        )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        is_firefox = _is_firefox_kernel_payload(data)
        ws = _extract_cdp_endpoint(data)
        if not ws and not is_firefox:
            raise AdsPowerError(f"AdsPower 已响应启动环境 {pid}，但未返回有效的 CDP 调试地址")
        return {
            "ws": ws,
            "debug_port": str(data.get("debug_port") or "").strip(),
            "webdriver": str(data.get("webdriver") or "").strip(),
            "is_firefox": is_firefox,
        }

    async def close_profile(self, profile_id: str) -> None:
        pid = str(profile_id or "").strip()
        if not pid:
            return
        await self._request(
            "GET",
            "/api/v1/browser/stop",
            params={"user_id": pid},
            retry_rate_limit=True,
        )


class AdsPowerCdpBackend:
    """Manage Patchright CDP connections against AdsPower-owned SunBrowser profiles."""

    name = ADSPOWER_BACKEND
    label = "AdsPower"

    def __init__(
        self,
        playwright: Any,
        *,
        api_url: str = "http://127.0.0.1:50325",
        api_key: str = "",
        close_on_idle: bool = True,
    ):
        self.playwright = playwright
        self.close_on_idle = bool(close_on_idle)
        self.client = AdsPowerClient(api_url=api_url, api_key=api_key)

    def configure(
        self,
        *,
        api_url: str,
        api_key: str = "",
        close_on_idle: bool = True,
    ) -> None:
        self.close_on_idle = bool(close_on_idle)
        self.client = AdsPowerClient(api_url=api_url, api_key=api_key)

    async def open(self, identity: Identity) -> AdsPowerCdpSession:
        if self.playwright is None:
            raise AdsPowerUnavailableError("浏览器管理器尚未启动")
        profile_id = str(getattr(identity, "external_profile_id", "") or "").strip()
        profile_name = str(getattr(identity, "external_profile_name", "") or "").strip()
        if not profile_id:
            raise AdsPowerError("该账号尚未绑定 AdsPower 环境 ID")

        active_info: dict[str, Any] = {"active": False, "ws": "", "is_firefox": False}
        with suppress(AdsPowerError):
            active_info = await self.client.active_profile(profile_id)
        already_alive = bool(active_info.get("active"))

        _log.info(
            "正在接入 AdsPower 环境 profile_id=%s name=%s already_alive=%s",
            profile_id,
            profile_name or "-",
            already_alive,
        )

        started_by_us = not already_alive
        if already_alive:
            if active_info.get("is_firefox"):
                raise AdsPowerError(
                    f"AdsPower 环境「{profile_name or profile_id}」使用的是 FlowerBrowser（Firefox 内核），"
                    "暂不支持 Chromium CDP 接管；请在 AdsPower 客户端中将该环境切换为 SunBrowser（Chrome 内核）后重试"
                )
            ws_url = str(active_info.get("ws") or "").strip()
            if not ws_url:
                opened = await self.client.open_profile(profile_id)
                if opened.get("is_firefox"):
                    raise AdsPowerError(
                        f"AdsPower 环境「{profile_name or profile_id}」使用的是 FlowerBrowser（Firefox 内核），"
                        "暂不支持 Chromium CDP 接管；请在 AdsPower 客户端中将该环境切换为 SunBrowser（Chrome 内核）后重试"
                    )
                ws_url = str(opened["ws"])
        else:
            try:
                opened = await self.client.open_profile(profile_id)
            except AdsPowerUnavailableError:
                # 首次下载/解压内核或代理测速刚好在超时边缘完成时，若环境已启动则直接补拉实时 CDP 地址。
                fallback_active: dict[str, Any] = {}
                with suppress(Exception):
                    fallback_active = await self.client.active_profile(profile_id)
                if not fallback_active.get("active"):
                    raise
                opened = {
                    "ws": str(fallback_active.get("ws") or ""),
                    "is_firefox": bool(fallback_active.get("is_firefox")),
                }
                if not opened["ws"] and not opened["is_firefox"]:
                    opened = await self.client.open_profile(profile_id)
            if opened.get("is_firefox"):
                with suppress(Exception):
                    await self.client.close_profile(profile_id)
                raise AdsPowerError(
                    f"AdsPower 环境「{profile_name or profile_id}」使用的是 FlowerBrowser（Firefox 内核），"
                    "暂不支持 Chromium CDP 接管；请在 AdsPower 客户端中将该环境切换为 SunBrowser（Chrome 内核）后重试"
                )
            ws_url = str(opened["ws"])

        browser = None
        last_cdp_exc: Exception | None = None
        for attempt in range(2):
            try:
                browser = await self.playwright.chromium.connect_over_cdp(
                    ws_url,
                    is_local=True,
                    no_defaults=True,
                )
                break
            except Exception as exc:
                last_cdp_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.8)
        if browser is None:
            if started_by_us:
                with suppress(Exception):
                    await self.client.close_profile(profile_id)
            raise AdsPowerError(
                f"连接 AdsPower 环境 {profile_name or profile_id} 的 CDP 端口失败：{type(last_cdp_exc).__name__ if last_cdp_exc else 'UnknownError'}"
            ) from last_cdp_exc

        contexts = list(getattr(browser, "contexts", ()) or ())
        if not contexts:
            with suppress(Exception):
                await browser.close()
            if started_by_us:
                with suppress(Exception):
                    await self.client.close_profile(profile_id)
            raise AdsPowerError(f"AdsPower 环境 {profile_name or profile_id} 未提供默认浏览器上下文")

        _log.info(
            "已接入 AdsPower 环境 profile_id=%s name=%s started_by_us=%s",
            profile_id,
            profile_name or "-",
            started_by_us,
        )
        return AdsPowerCdpSession(
            browser=browser,
            context=contexts[0],
            profile_id=profile_id,
            profile_name=profile_name,
            ws_url=ws_url,
            started_by_us=started_by_us,
            last_used=time.monotonic(),
        )

    async def close(
        self,
        session: AdsPowerCdpSession,
        *,
        force_stop: bool = False,
    ) -> None:
        # In Patchright/Playwright, close() on a connect_over_cdp Browser only
        # tears down the CDP client transport and does not kill the remote window.
        with suppress(Exception):
            await session.browser.close()
        if force_stop or (session.started_by_us and self.close_on_idle):
            with suppress(Exception):
                await self.client.close_profile(session.profile_id)
