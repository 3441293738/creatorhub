"""BitBrowser (比特浏览器) Local API client and Patchright CDP session backend."""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import httpx

from .backends import BITBROWSER_BACKEND, BrowserBackendUnavailableError
from .identity import Identity

_log = logging.getLogger("creatorhub.browser.bitbrowser")


class BitBrowserError(RuntimeError):
    """Raised when BitBrowser Local API rejects or fails a request."""


class BitBrowserUnavailableError(BrowserBackendUnavailableError):
    """Raised when BitBrowser Local API is unreachable or misconfigured."""


@dataclass
class BitBrowserCdpSession:
    browser: Any
    context: Any
    profile_id: str
    profile_name: str
    ws_url: str
    started_by_us: bool = False
    last_used: float = 0.0


def _normalize_profile_row(item: dict[str, Any]) -> dict[str, Any]:
    seq = item.get("seq")
    proxy_type = str(item.get("proxyType") or "").strip()
    host = str(item.get("host") or "").strip()
    port = str(item.get("port") or "").strip()
    last_ip = str(item.get("lastIp") or item.get("ip") or "").strip()
    country = str(item.get("country") or item.get("lastCountry") or "").strip()
    province = str(item.get("province") or item.get("lastProvince") or "").strip()
    city = str(item.get("city") or item.get("lastCity") or "").strip()
    region_parts: list[str] = []
    for part in (country, province, city):
        if part and part not in region_parts:
            region_parts.append(part)
    region_label = " · ".join(region_parts)
    proxy_label = ""
    if proxy_type and proxy_type.lower() not in {"noproxy", "none", "direct"}:
        endpoint = f"{host}:{port}" if host and port else host
        proxy_label = f"{proxy_type} {endpoint}".strip()
    return {
        "profile_id": str(item.get("id") or "").strip(),
        "serial_number": ("" if seq is None else str(seq).strip()),
        "name": str(item.get("name") or "").strip(),
        "group_id": str(item.get("groupId") or "").strip(),
        "group_name": str(item.get("groupName") or "").strip(),
        "remark": str(item.get("remark") or "").strip(),
        "username": str(item.get("userName") or "").strip(),
        "proxy_type": proxy_type,
        "proxy_label": proxy_label,
        "ip": last_ip or host,
        "ip_country": region_label,
        "created_time": str(item.get("createdAt") or item.get("createdTime") or "").strip(),
    }


def _extract_cdp_endpoint(data: dict[str, Any] | None) -> str:
    if not isinstance(data, dict):
        return ""
    ws = str(data.get("ws") or "").strip()
    if ws:
        return ws
    http_addr = str(data.get("http") or "").strip()
    if http_addr:
        if "://" in http_addr:
            return http_addr
        return f"http://{http_addr}"
    port = str(data.get("port") or "").strip()
    if port.isdigit():
        return f"http://127.0.0.1:{port}"
    return ""


class BitBrowserClient:
    """Async client for BitBrowser Local API (default http://127.0.0.1:54345).

    Always sets ``trust_env=False`` so local Clash/system HTTP proxies never
    hijack loopback requests to BitBrowser, and uses POST + JSON with optional
    ``x-api-key`` header.
    """

    def __init__(
        self,
        api_url: str = "http://127.0.0.1:54345",
        *,
        api_key: str = "",
        timeout: float = 30.0,
        open_timeout: float = 180.0,
        min_interval: float = 0.25,
    ):
        self.api_url = str(api_url or "http://127.0.0.1:54345").strip().rstrip("/")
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
            headers["x-api-key"] = self.api_key
        return headers

    async def _post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        retry_rate_limit: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.api_url}{path}"
        body = payload if payload is not None else {}
        req_timeout = self.timeout if timeout is None else max(3.0, float(timeout))
        for attempt in range(2 if retry_rate_limit else 1):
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
                        resp = await client.post(
                            url,
                            json=body,
                            headers=self._headers(),
                        )
                except httpx.ConnectError as exc:
                    raise BitBrowserUnavailableError(
                        f"无法连接比特浏览器本地接口（{self.api_url}），请确认比特浏览器客户端已启动并登录"
                    ) from exc
                except httpx.TimeoutException as exc:
                    if path == "/browser/open":
                        raise BitBrowserUnavailableError(
                            f"比特浏览器打开窗口超时（已等待 {int(req_timeout)} 秒）。"
                            "若首次使用新内核正在下载/解压或窗口代理检测较慢，请在比特浏览器客户端确认窗口就绪后重试"
                        ) from exc
                    raise BitBrowserUnavailableError(
                        f"连接比特浏览器本地接口超时（{self.api_url}）"
                    ) from exc
                except httpx.HTTPError as exc:
                    raise BitBrowserUnavailableError(
                        f"访问比特浏览器本地接口失败：{type(exc).__name__}"
                    ) from exc

            if resp.status_code in {401, 403}:
                raise BitBrowserError("比特浏览器 API Key（x-api-key）鉴权失败，请检查密钥设置")
            if resp.status_code >= 500:
                raise BitBrowserError(f"比特浏览器本地接口返回 HTTP {resp.status_code}")
            try:
                data = resp.json()
            except ValueError as exc:
                raise BitBrowserError(
                    f"比特浏览器接口返回了非 JSON 响应（HTTP {resp.status_code}）"
                ) from exc
            if not isinstance(data, dict):
                raise BitBrowserError("比特浏览器接口返回格式异常")

            if data.get("success") is True:
                return data
            msg = str(data.get("msg") or "").strip()
            lower_msg = msg.lower()
            if (
                retry_rate_limit
                and attempt == 0
                and ("频繁" in msg or "频率" in msg or "too many" in lower_msg or "rate" in lower_msg)
            ):
                await asyncio.sleep(0.8)
                continue
            if "api-key" in lower_msg or "apikey" in lower_msg or "token" in lower_msg or "密钥" in msg:
                raise BitBrowserError(f"比特浏览器接口鉴权失败：{msg or '请检查 x-api-key'}")
            raise BitBrowserError(msg or "比特浏览器本地接口调用失败")
        raise BitBrowserError("比特浏览器本地接口请求频率受限，请稍后重试")

    async def status(self) -> dict[str, Any]:
        """Verify BitBrowser Local API reachability without opening any window."""
        try:
            payload = await self._post("/health", {}, retry_rate_limit=False)
            return {
                "ok": True,
                "api_url": self.api_url,
                "message": str(payload.get("msg") or "比特浏览器 Local API 已就绪"),
            }
        except BitBrowserUnavailableError:
            raise
        except BitBrowserError:
            # Older builds may not expose /health; fall back to a 1-row list probe.
            payload = await self._post("/browser/list", {"page": 0, "pageSize": 1})
            return {
                "ok": True,
                "api_url": self.api_url,
                "message": str(payload.get("msg") or "比特浏览器 Local API 已就绪"),
            }

    async def list_profiles(
        self,
        *,
        page: int = 1,
        page_size: int = 100,
        group_id: str = "",
        search: str = "",
    ) -> list[dict[str, Any]]:
        # BitBrowser /browser/list uses 0-indexed page numbers.
        req_body: dict[str, Any] = {
            "page": max(0, int(page) - 1),
            "pageSize": max(1, min(100, int(page_size))),
        }
        if str(group_id or "").strip():
            req_body["groupId"] = str(group_id).strip()
        payload = await self._post("/browser/list", req_body)
        data = payload.get("data")
        raw_list = data.get("list") if isinstance(data, dict) else []
        rows = [
            _normalize_profile_row(item)
            for item in (raw_list or [])
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        ]
        needle = str(search or "").strip().lower()
        if needle:
            rows = [
                row for row in rows
                if any(
                    needle in str(row.get(field) or "").lower()
                    for field in ("name", "profile_id", "serial_number", "remark", "group_name", "ip", "ip_country")
                )
            ]
        return rows

    async def is_profile_alive(self, profile_id: str) -> bool:
        pid = str(profile_id or "").strip()
        if not pid:
            return False
        for path in ("/browser/pids/alive", "/browser/pids"):
            try:
                payload = await self._post(
                    path, {"ids": [pid]}, retry_rate_limit=False, timeout=10.0,
                )
                data = payload.get("data")
                if isinstance(data, dict):
                    val = data.get(pid)
                    return bool(val and str(val).strip() not in {"0", "false", "False"})
                return False
            except BitBrowserUnavailableError:
                raise
            except BitBrowserError:
                continue
        return False

    async def open_profile(self, profile_id: str, *, queue: bool = True) -> dict[str, Any]:
        pid = str(profile_id or "").strip()
        if not pid:
            raise BitBrowserError("比特浏览器窗口 ID 不能为空")
        payload = await self._post(
            "/browser/open",
            {
                "id": pid,
                "queue": bool(queue),
                "args": [],
            },
            timeout=self.open_timeout,
        )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        ws = _extract_cdp_endpoint(data)
        if not ws:
            raise BitBrowserError(f"比特浏览器已响应打开窗口 {pid}，但未返回有效的 CDP 调试地址")
        return {
            "ws": ws,
            "http": str(data.get("http") or "").strip(),
            "pid": data.get("pid"),
        }

    async def close_profile(self, profile_id: str) -> None:
        pid = str(profile_id or "").strip()
        if not pid:
            return
        await self._post("/browser/close", {"id": pid}, retry_rate_limit=True)


class BitBrowserCdpBackend:
    """Manage Patchright CDP connections against BitBrowser-owned browser profiles."""

    name = BITBROWSER_BACKEND
    label = "比特浏览器"

    def __init__(
        self,
        playwright: Any,
        *,
        api_url: str = "http://127.0.0.1:54345",
        api_key: str = "",
        close_on_idle: bool = True,
    ):
        self.playwright = playwright
        self.close_on_idle = bool(close_on_idle)
        self.client = BitBrowserClient(api_url=api_url, api_key=api_key)

    def configure(
        self,
        *,
        api_url: str,
        api_key: str = "",
        close_on_idle: bool = True,
    ) -> None:
        self.close_on_idle = bool(close_on_idle)
        self.client = BitBrowserClient(api_url=api_url, api_key=api_key)

    async def open(self, identity: Identity) -> BitBrowserCdpSession:
        if self.playwright is None:
            raise BitBrowserUnavailableError("浏览器管理器尚未启动")
        profile_id = str(getattr(identity, "external_profile_id", "") or "").strip()
        profile_name = str(getattr(identity, "external_profile_name", "") or "").strip()
        if not profile_id:
            raise BitBrowserError("该账号尚未绑定比特浏览器窗口 ID")

        already_alive = False
        with suppress(BitBrowserError):
            already_alive = await self.client.is_profile_alive(profile_id)

        _log.info(
            "正在请求比特浏览器打开窗口 profile_id=%s name=%s already_alive=%s",
            profile_id,
            profile_name or "-",
            already_alive,
        )
        try:
            opened = await self.client.open_profile(profile_id, queue=True)
        except BitBrowserUnavailableError:
            # 首次解压内核或代理测速刚好在超时边缘完成时，若进程已存活则补拉一次实时 CDP 地址。
            became_alive = False
            with suppress(Exception):
                became_alive = await self.client.is_profile_alive(profile_id)
            if not became_alive:
                raise
            opened = await self.client.open_profile(profile_id, queue=True)
        ws_url = str(opened["ws"])
        started_by_us = not already_alive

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
            raise BitBrowserError(
                f"连接比特浏览器窗口 {profile_name or profile_id} 的 CDP 端口失败：{type(last_cdp_exc).__name__ if last_cdp_exc else 'UnknownError'}"
            ) from last_cdp_exc

        contexts = list(getattr(browser, "contexts", ()) or ())
        if not contexts:
            with suppress(Exception):
                await browser.close()
            raise BitBrowserError(f"比特浏览器窗口 {profile_name or profile_id} 未提供默认浏览器上下文")

        _log.info(
            "已接入比特浏览器窗口 profile_id=%s name=%s started_by_us=%s",
            profile_id,
            profile_name or "-",
            started_by_us,
        )
        return BitBrowserCdpSession(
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
        session: BitBrowserCdpSession,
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
