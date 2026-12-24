"""媒体并发下载器。
优化:
1. 改用 curl_cffi 浏览器 BoringSSL TLS/HTTP2 握手指纹(impersonate_for_ua)替代纯 httpx OpenSSL 指纹；
2. 强制 trust_env=False 隔离宿主机 HTTP_PROXY/NO_PROXY 环境变量；
3. 同一作品多个媒体并发下载、按 Content-Length 校验完整性、失败退避重试。
"""
from __future__ import annotations

import asyncio
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, List, Mapping, Tuple
from weakref import WeakValueDictionary

from curl_cffi.requests import AsyncSession

from ..netfp import impersonate_for_ua
from ..platforms.douyin.extract import Aweme, safe_title
from ..progress_hub import run_in_media_pool


class Downloader:
    def __init__(self, media_dir: str, user_agent: str, timeout: float = 120.0,
                 per_post_concurrency: int = 4):
        self.media_dir = Path(media_dir)
        self.ua = user_agent
        self.timeout = timeout
        self._media_sem = asyncio.Semaphore(per_post_concurrency)
        self._file_locks: WeakValueDictionary[Path, asyncio.Lock] = WeakValueDictionary()

    def _target_dir(self, author: str, base_dir: str = "") -> Path:
        raw = str(base_dir or "").strip()
        if raw:
            try:
                from ..services.download_paths import normalize_user_dir_input
                cleaned, _ = normalize_user_dir_input(raw)
                root = Path(cleaned).expanduser() if cleaned else self.media_dir
            except ValueError:
                root = Path(raw).expanduser()
        else:
            root = self.media_dir
        d = root / safe_title(author or "unknown")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _safe_id(aweme_id: str) -> str:
        raw_id = str(aweme_id or "").strip()
        if len(raw_id) > 64:
            import hashlib
            return f"{raw_id[:16]}_{hashlib.md5(raw_id.encode('utf-8')).hexdigest()[:12]}"
        return raw_id

    def _filename(self, aweme: Aweme, m, title: str) -> str:
        raw_id = self._safe_id(aweme.aweme_id)
        if aweme.media_type == "images" or len(getattr(aweme, "medias", ()) or ()) > 1:
            return f"{raw_id}_{title}_{m.index}.{m.ext}"
        return f"{raw_id}_{title}.{m.ext}"

    async def download_aweme(self, aweme: Aweme, base_dir: str = "",
                             proxy: str = "", *,
                             user_agent: str = "",
                             cookies: Mapping[str, str] | None = None,
                             referer: str = "",
                             save_cover: bool | None = None,
                             on_progress: Callable[[dict[str, Any]], None] | None = None) -> Tuple[bool, str, str]:
        """下载一条作品的全部媒体(并发)，可选通过 on_progress 回传字节/速率/合流/解密实时进度。"""
        from ..netfp import curl_proxy_url
        if save_cover is None:
            try:
                from ..settings import get_setting
                raw_cov = str(get_setting("download_cover", "true") or "true").strip().lower()
                effective_save_cover = raw_cov not in {"0", "false", "no", "off"}
            except Exception:
                effective_save_cover = True
        else:
            effective_save_cover = bool(save_cover)
        norm_proxy = curl_proxy_url(proxy) or None
        out_dir = self._target_dir(aweme.author_name, base_dir)
        title = (safe_title(aweme.desc)
                 if str(aweme.desc or "").strip() else aweme.aweme_id)
        _pf = getattr(aweme, "platform", "douyin")
        platform_referer = (
            "https://www.xiaohongshu.com/" if _pf == "xhs" else
            "https://www.rednote.com/" if _pf == "rednote" else
            "https://www.kuaishou.com/" if _pf == "kuaishou" else
            "https://www.tiktok.com/" if _pf == "tiktok" else
            "https://channels.weixin.qq.com/" if _pf == "shipinhao" else
            "https://www.bilibili.com/" if _pf == "bilibili" else
            "https://www.instagram.com/" if _pf == "instagram" else
            "https://x.com/" if _pf == "twitter" else
            "https://www.facebook.com/" if _pf == "facebook" else
            "https://www.youtube.com/" if _pf == "youtube" else
            "https://www.douyin.com/"
        )
        effective_ua = str(user_agent or self.ua)
        headers = {
            "User-Agent": effective_ua,
            "Referer": str(referer or platform_referer),
        }
        impersonate = impersonate_for_ua(effective_ua)
        total_items = max(1, len(getattr(aweme, "medias", ()) or ()))
        item_progress: dict[int, dict[str, Any]] = {}

        def _emit_aggregate(idx: int, update: dict[str, Any]) -> None:
            if on_progress is None:
                return
            entry = item_progress.setdefault(idx, {"written": 0, "total": 0, "speed_bps": 0.0, "phase": "downloading", "phase_label": "正在下载媒体"})
            entry.update(update)
            sum_written = sum(int(v.get("written") or 0) for v in item_progress.values())
            sum_total = sum(int(v.get("total") or 0) for v in item_progress.values())
            sum_speed = sum(float(v.get("speed_bps") or 0.0) for v in item_progress.values())
            eta = None
            if sum_total > sum_written and sum_speed > 0:
                eta = max(1, int((sum_total - sum_written) / sum_speed))
            elif total_items == 1 and entry.get("eta_seconds") is not None:
                eta = int(entry["eta_seconds"])
            payload: dict[str, Any] = {
                "phase": entry.get("phase") or "downloading",
                "phase_label": entry.get("phase_label") or "正在下载媒体",
                "downloaded_bytes": sum_written,
                "total_bytes": sum_total if len(item_progress) >= total_items or total_items == 1 else 0,
                "speed_bps": sum_speed if sum_speed > 0 else None,
                "eta_seconds": eta,
                "media_count": total_items,
            }
            if total_items == 1 and entry.get("percent") is not None:
                payload["percent"] = float(entry["percent"])
            try:
                on_progress(payload)
            except Exception:
                pass

        try:
            async with AsyncSession(
                timeout=self.timeout,
                allow_redirects=True,
                headers=headers,
                proxy=norm_proxy,
                cookies=dict(cookies or {}),
                impersonate=impersonate,
                trust_env=False,
            ) as cli:
                async def fetch(m):
                    m_idx = int(getattr(m, "index", 0) or 0)
                    fpath = out_dir / self._filename(aweme, m, title)
                    lock = self._file_locks.setdefault(fpath.resolve(), asyncio.Lock())
                    async with lock:
                        if fpath.exists() and fpath.stat().st_size > 0:
                            sz = fpath.stat().st_size
                            _emit_aggregate(m_idx, {"written": sz, "total": sz, "speed_bps": 0.0, "phase": "done", "phase_label": "已存在本地文件"})
                            return str(fpath), ""
                        if (
                            _pf == "youtube"
                            and m.kind == "video"
                            and any(h in str(m.url or "").lower() for h in ("youtube.com/", "youtu.be/"))
                        ):
                            async with self._media_sem:
                                yt_err = await run_in_media_pool(
                                    self._download_youtube_ytdlp,
                                    m.url,
                                    fpath,
                                    proxy=str(proxy or ""),
                                    user_agent=effective_ua,
                                    cookies=cookies,
                                    quality=str(getattr(aweme, "quality_label", "") or "highest"),
                                    on_progress=(lambda upd, i=m_idx: _emit_aggregate(i, upd)) if on_progress else None,
                                )
                            return (str(fpath), "") if not yt_err else ("", yt_err)
                        decode_key = str(getattr(m, "decode_key", "") or "").strip()
                        if decode_key and decode_key != "0" and m.kind == "video":
                            from ..platforms.channels.decrypt import (
                                ChannelsDecryptError,
                                decrypt_channels_video_file,
                            )
                            enc_path = fpath.with_suffix(fpath.suffix + ".enc")
                            async with self._media_sem:
                                err = await self._download_one(
                                    cli, m.url, enc_path,
                                    on_progress=(lambda upd, i=m_idx: _emit_aggregate(i, upd)) if on_progress else None,
                                )
                            if err:
                                return "", err
                            _emit_aggregate(m_idx, {"phase": "decrypting", "phase_label": "正在解密视频号媒体", "speed_bps": 0.0})
                            try:
                                await run_in_media_pool(
                                    decrypt_channels_video_file,
                                    enc_path,
                                    fpath,
                                    decode_key,
                                    overwrite=True,
                                    validate_mp4=True,
                                )
                            except (ChannelsDecryptError, Exception) as dec_exc:
                                fpath.unlink(missing_ok=True)
                                return "", f"视频号媒体解密失败({dec_exc})"
                            finally:
                                enc_path.unlink(missing_ok=True)
                            return str(fpath), ""
                        audio_url = str(getattr(m, "audio_url", "") or "").strip()
                        if audio_url and m.kind == "video":
                            v_tmp = fpath.with_suffix(".video.m4s")
                            a_tmp = fpath.with_suffix(".audio.m4s")
                            mux_tmp = fpath.with_suffix(".mux.mp4")
                            try:
                                async with self._media_sem:
                                    v_err, a_err = await asyncio.gather(
                                        self._download_one(
                                            cli, m.url, v_tmp,
                                            on_progress=(lambda upd, i=m_idx * 2: _emit_aggregate(i, upd)) if on_progress else None,
                                        ),
                                        self._download_one(
                                            cli, audio_url, a_tmp,
                                            on_progress=(lambda upd, i=m_idx * 2 + 1: _emit_aggregate(i, upd)) if on_progress else None,
                                        ),
                                    )
                                if v_err or a_err:
                                    return "", v_err or a_err
                                _emit_aggregate(m_idx * 2, {"phase": "muxing", "phase_label": "正在 FFmpeg 无损合流", "speed_bps": 0.0})
                                mux_err = await run_in_media_pool(
                                    self._mux_dash_streams, v_tmp, a_tmp, mux_tmp
                                )
                                if mux_err:
                                    return "", mux_err
                                mux_tmp.replace(fpath)
                                return str(fpath), ""
                            finally:
                                v_tmp.unlink(missing_ok=True)
                                a_tmp.unlink(missing_ok=True)
                                mux_tmp.unlink(missing_ok=True)
                        async with self._media_sem:
                            backup_urls = list(getattr(m, "backup_urls", None) or ())
                            cb = (lambda upd, i=m_idx: _emit_aggregate(i, upd)) if on_progress else None
                            if backup_urls:
                                err = await self._download_one(
                                    cli, m.url, fpath, backup_urls=backup_urls, on_progress=cb,
                                )
                            else:
                                err = await self._download_one(cli, m.url, fpath, on_progress=cb)
                        return (str(fpath), "") if not err else ("", err)

                async def fetch_cover() -> None:
                    if not effective_save_cover:
                        return
                    cover_u = str(getattr(aweme, "cover", "") or "").strip()
                    if not cover_u or any(getattr(m, "kind", "") == "image" for m in (aweme.medias or ())):
                        return
                    cover_dest = out_dir / f"{self._safe_id(aweme.aweme_id)}_{title}.cover.jpg"
                    if cover_dest.exists() and cover_dest.stat().st_size > 0:
                        return
                    try:
                        async with self._media_sem:
                            await self._download_one(cli, cover_u, cover_dest)
                    except Exception:
                        pass

                results, _ = await asyncio.gather(
                    asyncio.gather(*(fetch(m) for m in aweme.medias)),
                    fetch_cover(),
                )
        except Exception as e:
            return False, "", str(e)

        saved = [p for p, err in results if p]
        errs = [err for p, err in results if err]
        if errs:
            return False, "", "; ".join(errs[:2])
        if not saved:
            return False, "", "无可下载媒体"
        return True, saved[0] if len(saved) == 1 else str(out_dir), ""

    @staticmethod
    def _upgrade_cdn_https(url: str) -> str:
        raw = str(url or "").strip()
        if not raw.lower().startswith("http://"):
            return raw
        from urllib.parse import urlsplit, urlunsplit

        try:
            parts = urlsplit(raw)
            host = (parts.hostname or "").lower()
            if host.endswith((".rednotecdn.com", ".xhscdn.com")):
                netloc = host if parts.port in (None, 80) else f"{host}:{parts.port}"
                return urlunsplit(("https", netloc, parts.path, parts.query, parts.fragment))
        except ValueError:
            pass
        return raw

    async def _download_one(
        self,
        cli: Any,
        url: str,
        fpath: Path,
        *,
        backup_urls: List[str] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> str:
        """带断点续传与备用 CDN 回退的下载(同时兼容 curl_cffi stream 与 httpx stream)。"""
        candidates: List[str] = []
        from ..services.thumb_cache import xhs_unsigned_cdn_urls
        for raw_u in [url, *(backup_urls or [])]:
            upgraded = self._upgrade_cdn_https(raw_u)
            if not upgraded:
                continue
            mirrors, is_expired = xhs_unsigned_cdn_urls(upgraded)
            ordered = [*mirrors, upgraded] if (mirrors and is_expired) else [upgraded, *mirrors]
            for cand_u in ordered:
                if cand_u and cand_u not in candidates:
                    candidates.append(cand_u)
        if not candidates:
            return "下载失败(空链接)"

        tmp = fpath.with_suffix(fpath.suffix + ".part")
        last = "未知错误"
        force_fresh_conn = False
        for cand_idx, target_url in enumerate(candidates):
            if cand_idx > 0:
                tmp.unlink(missing_ok=True)
            for attempt in range(3):
                try:
                    resume = tmp.stat().st_size if tmp.exists() else 0
                    # Range offsets and length checks are only meaningful
                    # for the identity representation.
                    headers = {"Accept-Encoding": "identity"}
                    if resume:
                        headers["Range"] = f"bytes={resume}-"
                    if force_fresh_conn:
                        headers["Connection"] = "close"
                    async with cli.stream("GET", target_url, headers=headers) as r:
                        if r.status_code == 416:
                            # Only a .part whose size exactly matches the
                            # advertised total is a finished download; a stale
                            # or oversized partial must never be promoted.
                            total_416 = self._range_total(r)
                            if resume and total_416 == resume:
                                tmp.replace(fpath)
                                return ""
                            tmp.unlink(missing_ok=True)
                            last = "HTTP 416"
                            continue
                        if r.status_code not in (200, 206):
                            last = f"HTTP {r.status_code}"
                            if r.status_code in (502, 503, 504):
                                force_fresh_conn = True
                            await asyncio.sleep((attempt + 1) * random.uniform(0.85, 1.35))
                            continue

                        encoding = self._header(r, "content-encoding").lower()
                        if r.status_code == 206 and encoding not in {"", "identity"}:
                            tmp.unlink(missing_ok=True)
                            last = "206 响应使用了内容编码，无法安全续传"
                            force_fresh_conn = True
                            continue
                        if r.status_code == 206:
                            # A 206 is only usable when its Content-Range
                            # starts exactly where the .part file ends (0 for
                            # a fresh download). Otherwise appending/saving
                            # the slice silently corrupts the media file.
                            parsed_range = self._parse_content_range(r)
                            if parsed_range is None or parsed_range[0] != resume:
                                tmp.unlink(missing_ok=True)
                                last = "206 字节范围与本地断点不一致"
                                force_fresh_conn = True
                                continue
                            range_start, range_end, total = parsed_range
                            declared = self._header_int(r, "content-length")
                            if declared is not None and declared != range_end - range_start + 1:
                                tmp.unlink(missing_ok=True)
                                last = "206 Content-Length 与字节范围不符"
                                force_fresh_conn = True
                                continue
                        else:
                            # A compressed 200 body is decoded by the HTTP
                            # client, so Content-Length no longer describes
                            # the bytes written; do not compare against it.
                            total = (0 if encoding not in {"", "identity"}
                                     else self._expected_total(r, False))
                        force_fresh_conn = False
                        resuming = (r.status_code == 206 and resume > 0)
                        mode = "ab" if resuming else "wb"
                        written = resume if resuming else 0
                        aiter = (
                            r.aiter_content(chunk_size=64 * 1024)
                            if hasattr(r, "aiter_content")
                            else r.aiter_bytes(64 * 1024)
                        )
                        started_at = time.monotonic()
                        last_emit = started_at
                        written_since_start = 0
                        if on_progress is not None:
                            on_progress({"written": written, "total": total, "speed_bps": 0.0, "phase": "downloading", "phase_label": "正在下载媒体"})
                        with open(tmp, mode) as f:
                            async for chunk in aiter:
                                if chunk:
                                    f.write(chunk)
                                    nbytes = len(chunk)
                                    written += nbytes
                                    written_since_start += nbytes
                                    if on_progress is not None:
                                        now_m = time.monotonic()
                                        if (now_m - last_emit) >= 0.18:
                                            dt = max(0.05, now_m - started_at)
                                            on_progress({
                                                "written": written,
                                                "total": total,
                                                "speed_bps": written_since_start / dt,
                                                "phase": "downloading",
                                                "phase_label": "正在下载媒体",
                                            })
                                            last_emit = now_m
                        if not written:
                            last = "上游返回空文件"
                            force_fresh_conn = True
                            await asyncio.sleep((attempt + 1) * random.uniform(0.85, 1.35))
                            continue
                        if total and written != total:
                            last = f"长度不符 {written}/{total}"
                            if written > total:
                                # Oversized bytes cannot be resumed into a
                                # valid file; start over on the next attempt.
                                tmp.unlink(missing_ok=True)
                            force_fresh_conn = True
                            await asyncio.sleep((attempt + 1) * random.uniform(0.85, 1.35))
                            continue
                        if on_progress is not None:
                            on_progress({"written": written, "total": total or written, "speed_bps": 0.0, "phase": "done", "phase_label": "下载完成"})
                        tmp.replace(fpath)
                        return ""
                except Exception as e:
                    last = repr(e)
                    force_fresh_conn = True
                    await asyncio.sleep((attempt + 1) * random.uniform(0.85, 1.35))
        return f"下载失败({last}): {candidates[0][:80]}"

    @staticmethod
    def _header(r, name: str) -> str:
        headers = getattr(r, "headers", None) or {}
        value = headers.get(name)
        if value is None:
            value = headers.get(name.title(), "")
        return str(value or "").strip()

    @classmethod
    def _header_int(cls, r, name: str) -> int | None:
        raw = cls._header(r, name)
        return int(raw) if raw.isdigit() else None

    @classmethod
    def _parse_content_range(cls, r) -> tuple[int, int, int] | None:
        """Parse ``Content-Range: bytes start-end/total`` strictly."""
        match = re.fullmatch(
            r"bytes ([0-9]{1,20})-([0-9]{1,20})/([0-9]{1,20})",
            cls._header(r, "content-range"),
            re.IGNORECASE,
        )
        if not match:
            return None
        start, end, total = (int(part) for part in match.groups())
        if end < start or end >= total:
            return None
        return start, end, total

    @classmethod
    def _range_total(cls, r) -> int:
        """Total from a 416 ``Content-Range: bytes */total`` header."""
        match = re.fullmatch(
            r"bytes \*/([0-9]{1,20})",
            cls._header(r, "content-range"),
            re.IGNORECASE,
        )
        return int(match.group(1)) if match else 0

    @classmethod
    def _expected_total(cls, r, resuming: bool) -> int:
        if resuming:
            parsed = cls._parse_content_range(r)
            return parsed[2] if parsed else 0
        return cls._header_int(r, "content-length") or 0

    @staticmethod
    def _download_youtube_ytdlp(
        url: str,
        fpath: Path,
        *,
        proxy: str = "",
        user_agent: str = "",
        cookies: Mapping[str, str] | None = None,
        quality: str = "highest",
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> str:
        """通过 yt-dlp + 内置 FFmpeg 下载并无损封装 YouTube 高清音视频流。"""
        import shutil
        import tempfile
        from ..netfp import curl_proxy_url
        from ..runtime_tools import find_ffmpeg, find_node

        try:
            import yt_dlp
        except Exception as exc:
            return f"缺少 yt-dlp 组件，无法下载 YouTube 视频: {exc}"

        tmp_dir = Path(tempfile.mkdtemp(prefix="ch_yt_dl_"))
        try:
            # 严禁将 YouTube 账号登录 Cookie 交给 yt-dlp(Python OpenSSL TLS 栈)：
            # 一方面避免账号会话 TLS 指纹突变，另一方面 YouTube 对无 PO Token 的带 Cookie web 请求会直接返回 "The page needs to be reloaded"
            ff = find_ffmpeg()
            node = find_node()
            q = str(quality or "highest").strip().lower()
            if ff:
                # 优先选择直连 HTTP(S) DASH 音视频流，规避 f616 等上百片 HLS(m3u8) 流拖慢下载；不可用时平滑回退
                if q == "lowest":
                    fmt = (
                        "worstvideo[ext=mp4][protocol^=http]+worstaudio[ext=m4a][protocol^=http]/"
                        "worstvideo[ext=mp4]+worstaudio[ext=m4a]/worst[ext=mp4]/worst"
                    )
                elif q.isdigit():
                    fmt = (
                        f"bestvideo[height<={q}][ext=mp4][protocol^=http]+bestaudio[ext=m4a][protocol^=http]/"
                        f"bestvideo[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
                        f"best[height<={q}][ext=mp4]/best[height<={q}]/best"
                    )
                else:
                    fmt = (
                        "bestvideo[ext=mp4][protocol^=http]+bestaudio[ext=m4a][protocol^=http]/"
                        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
                    )
            else:
                # 环境中无 FFmpeg 时必须选择单流音视频封装格式，避免 yt-dlp 合并报错
                if q == "lowest":
                    fmt = "worst[ext=mp4][acodec!=none][vcodec!=none]/worst[acodec!=none][vcodec!=none]/worst[ext=mp4]/worst"
                elif q.isdigit():
                    fmt = f"best[height<={q}][ext=mp4][acodec!=none][vcodec!=none]/best[height<={q}][acodec!=none][vcodec!=none]/best[ext=mp4]/best"
                else:
                    fmt = "best[ext=mp4][acodec!=none][vcodec!=none]/best[acodec!=none][vcodec!=none]/best[ext=mp4]/best"

            out_tpl = str(tmp_dir / "video.%(ext)s")
            base_opts: dict[str, Any] = {
                "format": fmt,
                "outtmpl": out_tpl,
                "quiet": True,
                "no_warnings": True,
                "no_color": True,
                "noprogress": True,
                "noplaylist": True,
                "retries": 3,
                "fragment_retries": 3,
                "continuedl": True,
                "concurrent_fragment_downloads": 4,
                "socket_timeout": 30,
                # 显式传入空字符串防止无代理时隐式读取宿主机环境变量代理；socks5 自动转为 socks5h
                "proxy": curl_proxy_url(proxy) if proxy else "",
            }
            if on_progress is not None:
                def _yt_hook(d: dict[str, Any]) -> None:
                    st = str(d.get("status") or "")
                    dl = int(d.get("downloaded_bytes") or 0)
                    tot = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                    spd = float(d.get("speed") or 0.0)
                    raw_eta = d.get("eta")
                    eta_sec = int(raw_eta) if raw_eta is not None and float(raw_eta) >= 0 else None
                    frag_idx = int(d.get("fragment_index") or 0)
                    frag_cnt = int(d.get("fragment_count") or 0)
                    info_d = d.get("info_dict") if isinstance(d.get("info_dict"), dict) else {}
                    vcodec = str(info_d.get("vcodec") or "")
                    acodec = str(info_d.get("acodec") or "")
                    if vcodec and vcodec != "none" and acodec == "none":
                        stream_kind = "视频流"
                    elif acodec and acodec != "none" and vcodec == "none":
                        stream_kind = "音频流"
                    else:
                        stream_kind = "媒体流"
                    pct: float | None = None
                    if tot > 0:
                        pct = round(min(99.5, (dl * 100.0) / tot), 1)
                    elif frag_cnt > 0 and frag_idx > 0:
                        pct = round(min(99.5, (frag_idx * 100.0) / frag_cnt), 1)
                        if dl > 0:
                            tot = max(dl, int(dl * frag_cnt / frag_idx))
                    frag_note = f" ({frag_idx}/{frag_cnt}片)" if frag_cnt > 1 and frag_idx > 0 else ""
                    if st == "downloading":
                        upd: dict[str, Any] = {
                            "written": dl,
                            "total": tot,
                            "speed_bps": spd,
                            "eta_seconds": eta_sec,
                            "phase": "downloading",
                            "phase_label": f"正在下载 YouTube {stream_kind}{frag_note}",
                        }
                        if pct is not None:
                            upd["percent"] = pct
                        on_progress(upd)
                    elif st == "finished":
                        on_progress({
                            "written": dl or tot,
                            "total": tot or dl,
                            "speed_bps": 0.0,
                            "eta_seconds": None,
                            "phase": "muxing",
                            "phase_label": f"YouTube {stream_kind}已下载，准备合流",
                        })
                def _yt_pp_hook(d: dict[str, Any]) -> None:
                    if d.get("status") == "started":
                        on_progress({
                            "phase": "muxing",
                            "phase_label": "正在 FFmpeg 无损合流",
                            "speed_bps": 0.0,
                            "eta_seconds": None,
                        })
                base_opts["progress_hooks"] = [_yt_hook]
                base_opts["postprocessor_hooks"] = [_yt_pp_hook]
                on_progress({
                    "written": 0,
                    "total": 0,
                    "speed_bps": 0.0,
                    "eta_seconds": None,
                    "phase": "downloading",
                    "phase_label": "正在解析 YouTube 媒体流",
                })
            if ff:
                # imageio-ffmpeg 可执行文件名通常带版本后缀（如 ffmpeg-win-x86_64-v7.1.exe），
                # 必须传完整文件路径而非父目录，否则 yt-dlp 只认目录里的 ffmpeg.exe。
                base_opts["ffmpeg_location"] = str(ff)
                base_opts["merge_output_format"] = "mp4"
            if node:
                base_opts["js_runtimes"] = {"node": {"path": str(node)}}

            # 依次尝试：
            # 1) 默认客户端（无 PO Token 限制的视频 / Shorts 可直接拿到高清 DASH 并由 FFmpeg 无损合流）；
            # 2) android 客户端单流封装（规避 YouTube 对 android_vr/DASH 无 PO Token 返回 403 Forbidden）；
            # 3) android_vr + tv + ios 兜底。
            # 注意不覆写 http_headers["User-Agent"]，避免桌面 UA 破坏移动端 Innertube 客户端校验。
            android_opts = {
                **base_opts,
                "format": "best[ext=mp4][acodec!=none][vcodec!=none]/best[ext=mp4]/best",
                "extractor_args": {"youtube": {"player_client": ["android"]}},
            }
            android_opts.pop("merge_output_format", None)
            attempts = [
                base_opts,
                android_opts,
                {**base_opts, "extractor_args": {"youtube": {"player_client": ["android_vr", "tv", "ios"]}}},
            ]
            last_exc: Exception | None = None
            for attempt_opts in attempts:
                for leftover in list(tmp_dir.iterdir()):
                    try:
                        if leftover.is_dir():
                            shutil.rmtree(leftover, ignore_errors=True)
                        else:
                            leftover.unlink(missing_ok=True)
                    except OSError:
                        pass
                try:
                    with yt_dlp.YoutubeDL(attempt_opts) as ydl:
                        ydl.download([url])
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
            if last_exc is not None:
                clean_msg = re.sub(r"\x1b\[[0-9;]*m", "", str(last_exc)).strip()
                return f"YouTube 视频下载失败: {clean_msg}"

            candidates = [
                p for p in tmp_dir.iterdir()
                if p.is_file() and p.name.startswith("video.") and p.suffix.lower() not in {".part", ".ytdl", ".txt"}
            ]
            if not candidates:
                return "yt-dlp 未生成可保存的视频文件"
            best_file = max(candidates, key=lambda p: p.stat().st_size)
            if best_file.stat().st_size <= 0:
                return "yt-dlp 生成的视频文件为空"
            fpath.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(best_file), str(fpath))
            return ""
        except Exception as exc:
            clean_msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
            return f"YouTube 视频下载失败: {clean_msg}"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    @staticmethod
    def _mux_dash_streams(video_path: Path, audio_path: Path, out_path: Path) -> str:
        """用内置 FFmpeg 无损重封装 B 站 DASH 音视频分离流为单文件 MP4。"""
        import os
        import subprocess
        from ..runtime_tools import find_ffmpeg

        exe = find_ffmpeg()
        if not exe:
            return "缺少内置 FFmpeg 组件，无法合并 B 站 DASH 音视频流"
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        cmd = [
            exe, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(video_path),
            "-i", str(audio_path),
            "-c", "copy",
            "-movflags", "+faststart",
            "-y", str(out_path),
        ]
        try:
            res = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=120,
                **flags,
            )
        except subprocess.TimeoutExpired:
            return "FFmpeg 合并 DASH 音视频流超时"
        except Exception as exc:
            return f"FFmpeg 合并异常({exc})"
        if res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            detail = (res.stderr or b"").decode("utf-8", errors="replace").strip()[:160]
            return f"FFmpeg 合并失败({detail or res.returncode})"
        return ""
