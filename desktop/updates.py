"""Quiet release discovery; downloads and installation always require user actions."""
import hashlib
import hmac
import html
import json
from pathlib import Path
import re
import shutil
import threading
import time
import urllib.error
from urllib.parse import quote, unquote, urljoin, urlsplit
import uuid
import xml.etree.ElementTree as ET
from desktop.update_download import DownloadCancelled, download_file
from desktop.update_manifest import (MAX_MANIFEST_SIZE, manifest_name, delta_name,
                                    parse_manifest, verify_tree)
from desktop.update_network import (UpdateHTTPError, UpdateNetworkError, mask_proxy_url,
                                    normalize_proxy_url, open_stream, request_url)
from desktop.update_policy import PROXY_MODES, UpdatePolicy
from desktop.platform_support import platform_tag

REPOSITORY = "3441293738/creatorhub"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
LATEST_WEB_URL = f"{RELEASES_URL}/latest"
ATOM_URL = f"{RELEASES_URL}.atom"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_INSTALLER_SIZE = 2 * 1024 ** 3
MAX_CHECKSUM_SIZE = 64 * 1024
MAX_ATOM_SIZE = 512 * 1024
MAX_LOG_BYTES = 256 * 1024
BUSY_STATES = {"checking", "downloading", "verifying", "preparing", "installing"}


def allowed_download_url(url):
    """Release assets may redirect to GitHub's HTTPS asset CDN, never arbitrary hosts."""
    parts = urlsplit(url)
    return (parts.scheme == "https" and not parts.username and not parts.password
            and parts.port in (None, 443) and not parts.fragment
            and (parts.hostname in {"release-assets.githubusercontent.com",
                                    "objects.githubusercontent.com",
                                    "github-releases.githubusercontent.com"}
                 or (parts.hostname == "github.com"
                     and parts.path.startswith(f"/{REPOSITORY}/releases/download/"))))


def open_asset(url, offset=0, *, proxy_mode="auto", proxy_url=""):
    if not allowed_download_url(url):
        raise ValueError("更新下载地址校验失败。")
    headers = {"User-Agent": "CreatorHub-Desktop-Updater", "Accept": "application/octet-stream",
               "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    return open_stream(
        url,
        headers=headers,
        connect_timeout=12.0,
        read_timeout=25.0,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
        allowed_redirect=allowed_download_url,
    )


def _parse_checksum_lines(raw):
    entries = {}
    duplicates = set()
    for line in raw.decode("utf-8-sig").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64})[ \t]+\*?(.+)", line)
        if not match:
            continue
        digest, name = match[1].lower(), match[2]
        if name in entries:
            duplicates.add(name)
        else:
            entries[name] = digest
    for name in duplicates:
        entries.pop(name, None)
    return entries


def checksum_for_release(info, *, proxy_mode="auto", proxy_url=""):
    """Trust only the matching HTTPS release's SHA256.txt or GitHub asset digest."""
    expected = info.get("asset_sha256")
    if info.get("checksum_url"):
        with open_asset(info["checksum_url"], proxy_mode=proxy_mode, proxy_url=proxy_url) as response:
            raw = response.read(MAX_CHECKSUM_SIZE + 1)
        if len(raw) > MAX_CHECKSUM_SIZE:
            raise ValueError("更新校验文件过大。")
        matches = []
        for line in raw.decode("utf-8-sig").splitlines():
            match = re.fullmatch(r"([a-fA-F0-9]{64})[ \t]+\*?(.+)", line)
            if match and match[2] == info["asset_name"]:
                matches.append(match[1].lower())
        if len(matches) != 1 or (expected and not hmac.compare_digest(expected, matches[0])):
            raise ValueError("安装包的 SHA-256 发布记录不匹配。")
        expected = matches[0]
    if not expected or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("此版本缺少完整的 SHA-256 校验信息，请前往发布页查看。")
    return expected


def numeric_version(value):
    if not isinstance(value, str) or not re.fullmatch(r"v?\d{1,8}\.\d{1,8}\.\d{1,8}(?:\.\d{1,8})?", value):
        return None
    parts = tuple(map(int, value.removeprefix("v").split(".")))
    return parts + (0,) * (4 - len(parts))


def release_asset(data, name, limit=MAX_INSTALLER_SIZE):
    url = f"{RELEASES_URL}/download/{quote(data['tag_name'], safe='')}/{name}"
    candidates = [a for a in data.get("assets", []) if isinstance(a, dict)
                  and a.get("name") == name and a.get("state") == "uploaded"
                  and a.get("browser_download_url") == url
                  and type(a.get("size")) is int and 0 < a["size"] <= limit]
    if len(candidates) != 1:
        return None
    asset = candidates[0]
    digest = asset.get("digest", "")
    return {"asset_name": name, "download_url": url, "size": asset["size"],
            "asset_sha256": digest[7:].lower() if isinstance(digest, str)
            and re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest) else None}


def fetch_manifest(info, *, proxy_mode="auto", proxy_url=""):
    asset = {**info["manifest_asset"], "checksum_url": info.get("checksum_url")}
    expected = checksum_for_release(asset, proxy_mode=proxy_mode, proxy_url=proxy_url)
    with open_asset(asset["download_url"], proxy_mode=proxy_mode, proxy_url=proxy_url) as response:
        raw = response.read(MAX_MANIFEST_SIZE + 1)
    if len(raw) != asset["size"] or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("增量更新清单校验失败。")
    return parse_manifest(raw, info["version"]), raw


def release_info(data, current):
    if not isinstance(data, dict):
        raise ValueError("Invalid release")
    tag = data.get("tag_name")
    latest = numeric_version(tag)
    if data.get("draft") or data.get("prerelease") or latest is None:
        raise ValueError("Not a supported stable release")
    version = tag.removeprefix("v")
    target = platform_tag()
    windows = target == "windows-x64"
    asset_name = f"CreatorHub-Setup-{version}-{target}.{'exe' if windows else 'dmg'}"
    download_url = f"{RELEASES_URL}/download/{quote(tag, safe='')}/{asset_name}"
    asset = next((a for a in data.get("assets", []) if isinstance(a, dict)
                  and a.get("name") == asset_name and a.get("state") == "uploaded"
                  and a.get("browser_download_url") == download_url
                  and type(a.get("size")) is int and 0 < a["size"] <= MAX_INSTALLER_SIZE), None)
    checksum_name = "SHA256.txt" if windows else f"SHA256-{target}.txt"
    checksum_url = f"{RELEASES_URL}/download/{quote(tag, safe='')}/{checksum_name}"
    checksum_asset = next((a for a in data.get("assets", []) if isinstance(a, dict)
                           and a.get("name") == checksum_name and a.get("state") == "uploaded"
                           and a.get("browser_download_url") == checksum_url
                           and type(a.get("size")) is int
                           and 0 < a["size"] <= MAX_CHECKSUM_SIZE), None)
    digest = asset.get("digest", "") if asset else ""
    asset_sha256 = digest[7:].lower() if isinstance(digest, str) and re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest) else None
    installed = numeric_version(current)
    status = "development" if installed is None else "available" if latest > installed else "current"
    messages = {"development": "当前为源码开发版，请按发布版本自行选择安装。",
                "available": "发现新版本，先看看这次更新了什么。",
                "current": "当前版本已是最新，或比最新正式版更新。"}
    if status == "available" and not asset:
        status = "unavailable"
        messages[status] = f"发现新版本，但 {target} 安装包尚未发布。"
    return {"status": status, "message": messages[status], "version": version,
            "tag": tag, "release_url": f"{RELEASES_URL}/tag/{quote(tag, safe='')}",
            "notes": str(data.get("body") or "维护者暂未填写更新说明。")[:50000],
            "published_at": str(data.get("published_at") or "")[:30],
            "asset_name": asset_name if asset else None,
            "download_url": download_url if asset else None,
            "size": asset["size"] if asset else None,
            "checksum_url": checksum_url if checksum_asset else None,
            "asset_sha256": asset_sha256,
            "verified_download": bool(asset and (checksum_asset or asset_sha256)),
            "download_kind": "full", "download_size": asset["size"] if asset else None,
            "manifest_asset": release_asset(data, manifest_name(version), MAX_MANIFEST_SIZE) if windows else None,
            "delta_asset": release_asset(data, delta_name(current.removeprefix('v'), version))
                           if windows and installed is not None and latest > installed else None}


def _html_to_plain_text(raw_html):
    text = re.sub(r"(?i)<br\s*/?>", "\n", raw_html)
    text = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "- ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _fetch_atom_metadata(tag, *, proxy_mode="auto", proxy_url=""):
    """Best-effort published_at and release notes from GitHub's official Atom feed."""
    try:
        _, _, body, _, _ = request_url(
            ATOM_URL,
            headers={"User-Agent": "CreatorHub-Desktop-Update-Checker", "Accept": "application/atom+xml"},
            max_bytes=MAX_ATOM_SIZE,
            connect_timeout=8.0,
            read_timeout=10.0,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
            allowed_redirect=lambda u: urlsplit(u).scheme == "https" and urlsplit(u).hostname == "github.com",
        )
        root = ET.fromstring(body)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        expected_suffix = f"/{REPOSITORY}/releases/tag/{quote(tag, safe='')}"
        for entry in root.findall("a:entry", ns):
            link = entry.find("a:link", ns)
            href = link.attrib.get("href", "") if link is not None else ""
            if not (href.endswith(expected_suffix) or href.endswith(f"/tag/{tag}")):
                continue
            updated = (entry.findtext("a:updated", default="", namespaces=ns) or "").strip()
            content = (entry.findtext("a:content", default="", namespaces=ns) or "").strip()
            return updated[:30], _html_to_plain_text(content)[:50000]
    except Exception:
        pass
    return "", ""


def _head_release_asset(tag, name, digest, limit, *, proxy_mode="auto", proxy_url=""):
    url = f"{RELEASES_URL}/download/{quote(tag, safe='')}/{name}"
    if not allowed_download_url(url):
        return None
    try:
        status, headers, _, _, _ = request_url(
            url,
            method="HEAD",
            headers={"User-Agent": "CreatorHub-Desktop-Update-Checker", "Accept-Encoding": "identity"},
            max_bytes=0,
            connect_timeout=10.0,
            read_timeout=15.0,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
            allowed_redirect=allowed_download_url,
        )
        if status != 200:
            return None
        raw_len = headers.get("content-length")
        size = int(raw_len) if raw_len and raw_len.isdigit() else 0
        if not 0 < size <= limit:
            return None
        item = {"name": name, "state": "uploaded", "browser_download_url": url, "size": size}
        if digest and re.fullmatch(r"[a-f0-9]{64}", digest):
            item["digest"] = f"sha256:{digest}"
        return item
    except (OSError, ValueError):
        return None


def _fetch_release_via_web(current, *, proxy_mode="auto", proxy_url="", trace=None):
    """Fallback release discovery via github.com when api.github.com fails or is rate-limited.

    Security contract matches the API path: only numeric tags from this exact
    GitHub repository are accepted, and downloadable assets must be verified by
    the same release's HTTPS SHA256 file plus strict redirect-allowlisted HEAD.
    """
    status, headers, body, _, meta = request_url(
        LATEST_WEB_URL,
        headers={"Accept": "application/json", "User-Agent": "CreatorHub-Desktop-Update-Checker"},
        max_bytes=256 * 1024,
        connect_timeout=10.0,
        read_timeout=15.0,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
        allowed_redirect=None,
        accept_redirects=True,
    )
    if trace is not None:
        trace.append({"source": "github-web", **meta})

    tag = None
    if status in {301, 302, 303, 307, 308}:
        location = urljoin(LATEST_WEB_URL, headers.get("location", ""))
        parts = urlsplit(location)
        if parts.scheme != "https" or parts.hostname != "github.com":
            raise ValueError("Invalid release redirect host")
        prefix = f"/{REPOSITORY}/releases/tag/"
        if parts.path.rstrip("/") == f"/{REPOSITORY}/releases":
            raise UpdateHTTPError(404, "No published releases")
        if not parts.path.startswith(prefix):
            raise ValueError("Invalid release redirect path")
        tag = unquote(parts.path[len(prefix):].strip("/"))
    elif status == 200:
        payload = json.loads(body)
        if isinstance(payload, dict):
            tag = payload.get("tag_name")
    latest = numeric_version(tag)
    if latest is None:
        raise ValueError("Not a supported stable release")

    version = tag.removeprefix("v")
    target = platform_tag()
    windows = target == "windows-x64"
    asset_name = f"CreatorHub-Setup-{version}-{target}.{'exe' if windows else 'dmg'}"
    checksum_name = "SHA256.txt" if windows else f"SHA256-{target}.txt"
    checksum_url = f"{RELEASES_URL}/download/{quote(tag, safe='')}/{checksum_name}"

    installed = numeric_version(current)
    assets = []
    checksum_entries = {}
    try:
        with open_asset(checksum_url, proxy_mode=proxy_mode, proxy_url=proxy_url) as resp:
            raw_checksum = resp.read(MAX_CHECKSUM_SIZE + 1)
        if 0 < len(raw_checksum) <= MAX_CHECKSUM_SIZE:
            checksum_entries = _parse_checksum_lines(raw_checksum)
            assets.append({
                "name": checksum_name,
                "state": "uploaded",
                "browser_download_url": checksum_url,
                "size": len(raw_checksum),
            })
    except (OSError, ValueError):
        pass

    installer = _head_release_asset(
        tag, asset_name, checksum_entries.get(asset_name), MAX_INSTALLER_SIZE,
        proxy_mode=proxy_mode, proxy_url=proxy_url,
    )
    if installer:
        assets.append(installer)
    if windows:
        m_name = manifest_name(version)
        if m_name in checksum_entries:
            m_asset = _head_release_asset(
                tag, m_name, checksum_entries.get(m_name), MAX_MANIFEST_SIZE,
                proxy_mode=proxy_mode, proxy_url=proxy_url,
            )
            if m_asset:
                assets.append(m_asset)
        if installed is not None and latest > installed:
            d_name = delta_name(current.removeprefix("v"), version)
            if d_name in checksum_entries:
                d_asset = _head_release_asset(
                    tag, d_name, checksum_entries.get(d_name), MAX_INSTALLER_SIZE,
                    proxy_mode=proxy_mode, proxy_url=proxy_url,
                )
                if d_asset:
                    assets.append(d_asset)

    published_at, notes = _fetch_atom_metadata(tag, proxy_mode=proxy_mode, proxy_url=proxy_url)
    data = {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "body": notes or "已通过 GitHub 发布页获取版本信息，完整更新说明可前往发布页查看。",
        "published_at": published_at,
        "assets": assets,
    }
    return release_info(data, current)


def fetch_release(current, *, proxy_mode="auto", proxy_url="", trace=None):
    api_error = None
    try:
        _, _, body, _, meta = request_url(
            API_URL,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "CreatorHub-Desktop-Update-Checker",
                "X-GitHub-Api-Version": "2026-03-10",
            },
            max_bytes=1024 * 1024,
            connect_timeout=10.0,
            read_timeout=15.0,
            proxy_mode=proxy_mode,
            proxy_url=proxy_url,
        )
        if trace is not None:
            trace.append({"source": "github-api", **meta})
        return release_info(json.loads(body), current)
    except UpdateHTTPError as exc:
        if trace is not None:
            trace.append({"source": "github-api", "http_status": exc.code, "attempts": exc.attempts})
        if exc.code == 404:
            raise
        api_error = exc
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise
        api_error = exc
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if trace is not None and isinstance(exc, UpdateNetworkError):
            trace.append({"source": "github-api", "error": exc.kind, "detail": str(exc), "attempts": exc.attempts})
        api_error = exc

    # Primary GitHub API failed (e.g. shared VPN IP rate-limit 403/429, API
    # route blocked, or timeout). Fall back to github.com/releases/latest using
    # the exact same TLS and SHA-256 verification rules.
    try:
        return _fetch_release_via_web(current, proxy_mode=proxy_mode, proxy_url=proxy_url, trace=trace)
    except (OSError, ValueError, TypeError, KeyError) as web_exc:
        if trace is not None and isinstance(web_exc, UpdateNetworkError):
            trace.append({"source": "github-web", "error": web_exc.kind, "detail": str(web_exc), "attempts": web_exc.attempts})
        if isinstance(api_error, (UpdateHTTPError, urllib.error.HTTPError)):
            raise api_error from None
        if isinstance(web_exc, UpdateNetworkError):
            combined = []
            if isinstance(api_error, UpdateNetworkError):
                combined.extend(api_error.attempts)
            combined.extend(web_exc.attempts)
            raise UpdateNetworkError(str(web_exc), kind=web_exc.kind, attempts=combined) from None
        raise api_error from None


def _friendly_check_error(exc):
    if isinstance(exc, (UpdateHTTPError, urllib.error.HTTPError)):
        if exc.code == 404:
            return {"status": "empty", "message": "暂未找到公开的正式版本，请稍后再检查。"}
        if exc.code in {403, 429}:
            return {"status": "error", "message": "GitHub 暂时限制了请求，请稍后重试，或前往发布页查看。"}
        return {"status": "error", "message": "更新服务暂时不可用，请稍后重试，或前往发布页查看。"}
    kind = getattr(exc, "kind", "network")
    if kind == "ssl":
        return {"status": "error", "message": "HTTPS 证书校验失败，请检查系统时间或代理软件证书设置后重试，或前往发布页查看。"}
    if kind == "proxy":
        return {"status": "error", "message": "无法连接到代理服务器，请确认代理软件已启动，或在下方调整更新代理设置后重试。"}
    if kind == "timeout":
        return {"status": "error", "message": "连接 GitHub 超时，请检查网络或代理设置后重试，或前往发布页查看。"}
    if kind == "dns":
        return {"status": "error", "message": "无法解析 GitHub 域名，请检查 DNS 或代理设置后重试，或前往发布页查看。"}
    return {"status": "error", "message": "检查未完成，请检查网络或代理设置后重试，或前往发布页查看。"}


class UpdateChecker:
    def __init__(self, current, cache_dir=None, install_dir=None, log_path=None):
        self.current = current
        self.lock = threading.RLock()
        self.worker = None
        self.cache_dir = Path(cache_dir).resolve() if cache_dir else None
        self.log_path = Path(log_path).resolve() if log_path else None
        self.cancel = threading.Event()
        self.artifact = None
        self.install_dir = Path(install_dir).resolve() if install_dir else None
        self.manifest = None
        self.force_full_version = None
        self.last_attempt = -float("inf")
        self.policy = UpdatePolicy(self.cache_dir / "preferences.json" if self.cache_dir else None)
        self.monitor_stop = threading.Event()
        self.monitor = None
        self.manual_notice = False
        self.last_diagnostic = {"source": "", "route": "", "error_kind": "", "error_detail": "", "attempts": []}
        self.result = {"status": "idle", "message": "只检查正式版更新，不会自动下载或安装。"}

    def _proxy_config(self):
        with self.lock:
            return self.policy.data.get("proxy_mode", "auto"), self.policy.data.get("proxy_url", "")

    def _write_log(self, action, payload):
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.is_file() and self.log_path.stat().st_size > MAX_LOG_BYTES:
                prev = self.log_path.with_name(self.log_path.stem + ".prev" + self.log_path.suffix)
                try:
                    self.log_path.replace(prev)
                except OSError:
                    pass
            record = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
                "action": action,
                **payload,
            }
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def diagnostic(self):
        with self.lock:
            return {
                "status": self.result.get("status"),
                "version": self.result.get("version"),
                "checked_at": self.result.get("checked_at"),
                "proxy_mode": self.policy.data.get("proxy_mode", "auto"),
                "proxy_url": mask_proxy_url(self.policy.data.get("proxy_url") or None)
                if self.policy.data.get("proxy_url") else "",
                **dict(self.last_diagnostic),
            }

    def state(self):
        with self.lock:
            status = self.result.get("status")
            notice = status in {"available", "downloaded", "download_error", "cancelled", "install_error"}
            if notice and not self.manual_notice:
                notice = not self.policy.suppressed(self.result.get("tag"), time.time())
            return {**self.result, "auto_check": self.policy.data["auto_check"],
                    "proxy_mode": self.policy.data.get("proxy_mode", "auto"),
                    "proxy_url": self.policy.data.get("proxy_url", ""),
                    "notification": bool(self.result.get("tag")) and (
                        notice or status in {"downloading", "verifying", "preparing", "installing"})}

    def configure(self, auto_check=None, *, proxy_mode=None, proxy_url=None):
        changes = {}
        reset_throttle = False
        if auto_check is not None:
            if type(auto_check) is not bool:
                raise ValueError("自动检查更新设置应为开或关。")
            changes["auto_check"] = auto_check
        with self.lock:
            if proxy_mode is not None or proxy_url is not None:
                mode = self.policy.data.get("proxy_mode", "auto") if proxy_mode is None else str(proxy_mode).strip().lower()
                if mode not in PROXY_MODES:
                    raise ValueError("更新代理模式无效。")
                raw_url = self.policy.data.get("proxy_url", "") if proxy_url is None else str(proxy_url).strip()
                if mode == "custom":
                    normalized = normalize_proxy_url(raw_url, strict=True)
                else:
                    normalized = normalize_proxy_url(raw_url) or "" if raw_url else ""
                changes["proxy_mode"] = mode
                changes["proxy_url"] = normalized
                reset_throttle = True
            if not changes:
                raise ValueError("没有需要更新的设置项。")
            self.policy.save(**changes)
            if reset_throttle:
                self.last_attempt = -float("inf")

    def dismiss(self, tag, *, skip=False):
        with self.lock:
            allowed = {"available"} if skip else {"available", "downloaded", "download_error", "cancelled", "install_error"}
            if not tag or tag != self.result.get("tag") or self.result.get("status") not in allowed:
                raise ValueError("版本状态已变化，请刷新后再试。")
            self.policy.dismiss(tag, time.time(), skip=skip)
            self.manual_notice = False

    def start_monitor(self):
        """Native packaged app only. Loading/reloading the UI never duplicates timers."""
        with self.lock:
            if (not self.install_dir or numeric_version(self.current) is None
                    or self.monitor_stop.is_set() or (self.monitor and self.monitor.is_alive())):
                return
            self.monitor = threading.Thread(target=self._monitor, daemon=True)
            self.monitor.start()

    def _monitor(self):
        if self.monitor_stop.wait(15):
            return
        while not self.monitor_stop.is_set():
            self.check(automatic=True)
            if self.monitor_stop.wait(60):
                return

    def stop_monitor(self):
        self.monitor_stop.set()
        if self.monitor and self.monitor is not threading.current_thread():
            self.monitor.join(timeout=2)

    def check(self, *, automatic=False):
        with self.lock:
            if automatic and (self.monitor_stop.is_set() or not self.install_dir
                    or numeric_version(self.current) is None or not self.policy.due(time.time())
                    or self.artifact
                    or self.result.get("status") not in {"idle", "current", "empty", "error", "available", "unavailable"}
                    or (self.worker and self.worker.is_alive()) or time.monotonic() - self.last_attempt < 5):
                return False
            if self.result.get("status") in BUSY_STATES - {"checking"}:
                raise ValueError("更新正在处理中，请等待完成或取消下载。")
            if self.artifact:
                raise ValueError("新版已经下载，请安装或稍后继续，无需重新检查。")
            if self.worker and self.worker.is_alive():
                return False
            if time.monotonic() - self.last_attempt < 5:
                raise ValueError("刚刚检查过，请稍等几秒再试。")
            self.last_attempt = time.monotonic()
            self.policy.save(last_check=time.time(), best_effort=True)
            self.manual_notice = not automatic
            self.artifact = None
            self.manifest = None
            self.result = {"status": "checking", "message": "正在连接 GitHub，检查正式版本…"}
            self.worker = threading.Thread(target=self.run, daemon=True)
            self.worker.start()
            return True

    def run(self):
        proxy_mode, proxy_url = self._proxy_config()
        trace = []
        diag = {"source": "", "route": "", "error_kind": "", "error_detail": "", "attempts": []}
        try:
            result = fetch_release(self.current, proxy_mode=proxy_mode, proxy_url=proxy_url, trace=trace)
            if trace:
                last = trace[-1]
                diag["source"] = last.get("source", "")
                diag["route"] = last.get("route", "")
                diag["attempts"] = [a for item in trace for a in item.get("attempts", [])][-8:]
            if (result.get("status") == "available" and self.install_dir
                    and result.get("manifest_asset") and result.get("delta_asset")
                    and self.force_full_version != result["version"]):
                try:
                    manifest, raw = fetch_manifest(result, proxy_mode=proxy_mode, proxy_url=proxy_url)
                    delta = manifest.get("delta")
                    asset = result["delta_asset"]
                    if (not delta or delta["from_version"] != self.current
                            or delta["asset_name"] != asset["asset_name"]
                            or delta["size"] != asset["size"] or delta["size"] >= result["size"]):
                        raise ValueError("Delta is not compatible or smaller")
                    if checksum_for_release({**asset, "checksum_url": result.get("checksum_url")},
                                            proxy_mode=proxy_mode, proxy_url=proxy_url) != delta["sha256"]:
                        raise ValueError("Delta release digest mismatch")
                    verify_tree(self.install_dir, delta["base_files"])
                    self.manifest = (manifest, raw)
                    result.update(download_kind="delta", download_size=delta["size"],
                                  reused_bytes=sum(f["size"] for f in manifest["files"]
                                      if f in delta["base_files"]),
                                  message="发现新版本，可增量更新：仅下载变化文件，未变化的依赖继续复用。")
                except (OSError, ValueError, TypeError, KeyError):
                    result["fallback_reason"] = "增量包不适用或本地文件有变化，将使用完整安装包。"
        except (UpdateHTTPError, urllib.error.HTTPError, OSError, ValueError, TypeError, KeyError) as exc:
            result = _friendly_check_error(exc)
            diag["error_kind"] = f"http_{exc.code}" if isinstance(exc, (UpdateHTTPError, urllib.error.HTTPError)) else getattr(exc, "kind", type(exc).__name__)
            diag["error_detail"] = str(exc)[:240]
            diag["attempts"] = [a for item in trace for a in item.get("attempts", [])][-8:]
            if not diag["attempts"] and isinstance(exc, UpdateNetworkError):
                diag["attempts"] = exc.attempts[-8:]
        self._write_log("check", {
            "status": result.get("status"),
            "version": result.get("version"),
            "proxy_mode": proxy_mode,
            "proxy": mask_proxy_url(proxy_url or None) if proxy_url else "",
            **diag,
        })
        with self.lock:
            self.last_diagnostic = diag
            self.result = {**result, "checked_at": time.time()}

    def download_url(self, tag):
        with self.lock:
            if self.result.get("tag") != tag or self.result.get("status") not in {"available", "development", "download_error", "cancelled", "downloaded", "install_error"} or not self.result.get("download_url"):
                raise ValueError("版本信息已变化或安装包尚未就绪，请重新检查更新。")
            return self.result["download_url"]

    def download(self, tag):
        with self.lock:
            self.download_url(tag)
            if not self.cache_dir or not self.result.get("verified_download"):
                raise ValueError("此版本缺少完整的 SHA-256 校验信息，请前往发布页查看。")
            if self.worker and self.worker.is_alive():
                raise ValueError("更新正在处理中，请稍候。")
            info = dict(self.result)
            self.manual_notice = True
            self.artifact = None
            self.cancel.clear()
            self.result.update(status="downloading", message="正在下载新版，当前任务继续运行。",
                               downloaded_bytes=0, progress=0)
            self.worker = threading.Thread(target=self._download, args=(info,), daemon=True)
            self.worker.start()

    def cancel_download(self):
        with self.lock:
            if self.result.get("status") in {"downloading", "verifying"}:
                self.cancel.set()
                self.result["message"] = "正在取消下载，当前任务不受影响。"

    def _download(self, info):
        stage = None
        proxy_mode, proxy_url = self._proxy_config()

        def asset_opener(url, offset=0):
            return open_asset(url, offset=offset, proxy_mode=proxy_mode, proxy_url=proxy_url)

        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            kind = info.get("download_kind", "full")
            manifest = None
            if kind == "delta" and self.manifest:
                try:
                    manifest, raw = self.manifest
                    verify_tree(self.install_dir, manifest["delta"]["base_files"], self._cancelled)
                    selected = {**info["delta_asset"], "sha256": manifest["delta"]["sha256"]}
                    package = download_file(selected, self.cache_dir / "downloads", self.cancel, self._progress, asset_opener)
                except (ValueError, KeyError):
                    kind, manifest = "full", None
                    self.force_full_version = info["version"]
                    with self.lock:
                        self.result.update(download_kind="full", download_size=info["size"],
                            fallback_reason="增量文件校验未通过，已切换完整安装包。")
            else:
                kind = "full"
            if kind == "full":
                selected = {**info, "sha256": checksum_for_release(info, proxy_mode=proxy_mode, proxy_url=proxy_url)}
                package = download_file(selected, self.cache_dir / "downloads", self.cancel, self._progress, asset_opener)
            self._cancelled()
            if shutil.disk_usage(self.cache_dir).free < selected["size"] + 64 * 1024 ** 2:
                raise ValueError("安装暂存目录空间不足；下载缓存已保留。")
            stage = self.cache_dir / ("update-" + uuid.uuid4().hex)
            stage.mkdir()
            with self.lock:
                self.result.update(status="verifying", message="下载完成，正在核对 SHA-256…")
            installer = stage / selected["asset_name"]
            shutil.copyfile(package, installer)
            artifact = {"installer": str(installer), "sha256": selected["sha256"],
                        "size": selected["size"], "version": info["version"], "tag": info["tag"], "kind": kind}
            if manifest:
                manifest_path = stage / manifest_name(info["version"])
                manifest_path.write_bytes(raw)
                artifact.update(manifest=str(manifest_path), manifest_sha256=hashlib.sha256(raw).hexdigest(),
                                from_version=manifest["delta"]["from_version"])
            self._write_log("download", {"status": "downloaded", "version": info["version"], "kind": kind, "proxy_mode": proxy_mode})
            with self.lock:
                self._cancelled()
                self.artifact = artifact
                self.result.update(status="downloaded", progress=100,
                                   message="新版已下载并通过 SHA-256 校验，确认后安装并重启。")
        except Exception as exc:
            # Only this attempt's two fixed files are removed; never touch user data.
            if stage is not None:
                for name in (info["asset_name"], (info.get("delta_asset") or {}).get("asset_name"), manifest_name(info["version"])):
                    if not name:
                        continue
                    try:
                        (stage / name).unlink(missing_ok=True)
                    except OSError:
                        pass
                try:
                    stage.rmdir()
                except OSError:
                    pass
            cancelled = isinstance(exc, DownloadCancelled)
            if not cancelled:
                self._write_log("download", {
                    "status": "download_error",
                    "version": info.get("version"),
                    "proxy_mode": proxy_mode,
                    "error_kind": getattr(exc, "kind", type(exc).__name__),
                    "error_detail": str(exc)[:240],
                })
            with self.lock:
                self.artifact = None
                self.result.update(status="cancelled" if cancelled else "download_error",
                    message="下载已取消，下载进度已保留，可继续下载；旧版和当前任务保持不变。" if cancelled else
                            str(exc) if isinstance(exc, ValueError) else
                            "下载未完成，已保留下载进度；检查网络、代理设置和磁盘空间后重试，旧版和当前任务保持不变。")

    def _cancelled(self):
        if self.cancel.is_set():
            raise DownloadCancelled()

    def _progress(self, downloaded, size, resumed):
        with self.lock:
            self.result.update(downloaded_bytes=downloaded, download_size=size, resumed_bytes=resumed,
                               progress=min(99, int(downloaded * 100 / size)))

    def begin_install(self, tag):
        with self.lock:
            if (self.result.get("status") not in {"downloaded", "install_error"}
                    or not self.artifact or self.artifact["tag"] != tag):
                raise ValueError("请先下载并校验当前版本，再确认安装。")
            self.result.update(status="preparing", message="正在准备安装并检查下载文件…")
            return dict(self.artifact)

    def install_status(self, status, message):
        with self.lock:
            self.result.update(status=status, message=message)
