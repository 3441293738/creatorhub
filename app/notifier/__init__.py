"""消息通知推送模块（支持 飞书 / 钉钉 / 企业微信 / Bark / Telegram）。

每个渠道 config 字段:
  feishu:   {"webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/xxx",
             "secret": "签名密钥"(可选), "keyword": "自定义关键词"(可选),
             "msg_type": "interactive|text|post"(默认 interactive),
             "header_color": "auto|blue|green|orange|red|..."(可选),
             "at_all": false(可选)}
  dingtalk: {"webhook": "https://oapi.dingtalk.com/robot/send?access_token=xxx",
             "secret": "加签密钥"(可选), "keyword": "关键词"(可选),
             "msg_type": "markdown|text"(可选), "at_all": false(可选),
             "at_mobiles": "13800000000,..."(可选)}
  wecom:    {"webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx",
             "msg_type": "markdown|text"(默认 markdown), "at_all": false(可选),
             "at_mobiles": "13800000000,..."(可选),
             "mentioned_list": "userid1,userid2"(可选)}
  bark:     {"key": "设备key", "server": "https://api.day.app"(可选),
             "group": "CreatorHub"(可选), "level": "active|timeSensitive|passive|critical"(可选),
             "sound": ""(可选), "icon": ""(可选), "url": ""(可选)}
  telegram: {"bot_token": "xxx", "chat_id": "xxx", "api_base": "https://api.telegram.org"(可选),
             "message_thread_id": ""(可选), "disable_notification": false(可选),
             "proxy": "http://127.0.0.1:7890"(可选)}
"""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
import hashlib
import hmac
import html
import logging
import re
import time
import urllib.parse
from typing import Any, Dict, List, Tuple

import httpx
from sqlmodel import select

from app.notification_config import (
    EVENT_LABELS,
    channel_accepts_event,
    parse_config,
    redact_detail,
)

log = logging.getLogger("creatorhub.notifier")

TIMEOUT = 12.0
MAX_LOG_ROWS = 300
_TRANSIENT_EXC = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.ReadError,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+")

_FEISHU_ERR_HINTS = {
    19021: "签名校验失败，请检查飞书加签密钥与本机系统时间",
    19022: "当前出口 IP 不在飞书机器人 IP 白名单中",
    19024: "消息未命中飞书机器人自定义关键词",
    19001: "Webhook 地址或参数无效",
    9499: "Webhook 地址无效或请求格式错误",
    11232: "触发飞书机器人限频，请稍后重试",
}

_WECOM_ERR_HINTS = {
    93000: "Webhook 地址或 key 无效，请检查是否复制完整",
    45009: "触发企业微信机器人频率限制（每分钟最多 20 条），请稍后重试",
    45011: "触发企业微信机器人频率限制，请稍后重试",
    45033: "触发企业微信机器人并发频率限制，请稍后重试",
    40058: "消息参数无效或内容超出企业微信长度限制",
    45002: "消息内容超出企业微信长度限制",
    60020: "当前出口 IP 不在企业微信白名单中",
}


class _RetryableStatusError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _ensure_keyword(keyword: str, title: str, text: str) -> str:
    kw = (keyword or "").strip()
    if not kw:
        return title
    if kw in (title or "") or kw in (text or ""):
        return title
    return f"[{kw}] {title}".strip()


def _extract_url(url: str, text: str) -> str:
    direct = (url or "").strip()
    if direct.startswith(("http://", "https://")):
        return direct
    body = (text or "").strip()
    if body.startswith(("http://", "https://")) and "\n" not in body and " " not in body:
        return body.rstrip(".,;:!?)】）》」'\"")
    match = _URL_RE.search(body)
    return match.group(0).rstrip(".,;:!?)】）》」'\"") if match else ""


def _feishu_template_color(cfg_color: str, event_type: str, level: str) -> str:
    chosen = (cfg_color or "auto").strip().lower()
    if chosen and chosen != "auto":
        return chosen
    if level == "error" or event_type in {"account_invalid", "publish_fail"}:
        return "red"
    if level == "warn" or event_type in {"work_health", "work_growth"}:
        return "orange"
    if level == "success" or event_type in {"publish_ok", "test"}:
        return "green"
    if event_type in {"new_comment", "new_danmaku"}:
        return "turquoise"
    return "blue"


def _local_clock_str() -> str:
    return (datetime.utcnow() + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")


def _parse_csv_tokens(raw: Any) -> list[str]:
    if not raw:
        return []
    items = raw if isinstance(raw, list) else str(raw).replace("，", ",").split(",")
    out: list[str] = []
    for item in items:
        val = str(item or "").strip()
        if val and val not in out:
            out.append(val)
    return out


def _truncate_utf8(text: str, max_bytes: int, suffix: str = "\n…（内容过长已截断）") -> str:
    raw = str(text or "")
    encoded = raw.encode("utf-8")
    if len(encoded) <= max_bytes:
        return raw
    suffix_bytes = suffix.encode("utf-8")
    budget = max(0, max_bytes - len(suffix_bytes))
    if budget == 0:
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    return encoded[:budget].decode("utf-8", errors="ignore").rstrip() + suffix


def _wecom_accent_color(event_type: str, level: str) -> str:
    if level in {"error", "warn"} or event_type in {"account_invalid", "publish_fail", "work_health", "work_growth"}:
        return "warning"
    if level == "success" or event_type in {"publish_ok", "test"}:
        return "info"
    return ""


def _md_escape_inline(s: str) -> str:
    out = s.replace("\\", "\\\\")
    for ch in ("*", "_", "`", "~"):
        out = out.replace(ch, f"\\{ch}")
    return out


def _format_rich_markdown(text: str, *, hard_breaks: bool = False) -> str:
    """将结构化通知正文增强为飞书 lark_md / 钉钉 markdown（仅加粗 ▸ 条目标题，防止 # 误判标题）。"""
    out_lines: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.rstrip()
        if not line:
            out_lines.append("")
            continue
        if line.startswith("▸ "):
            rest = line[2:]
            if " · " in rest:
                lead, tail = rest.split(" · ", 1)
                formatted = f"**▸ {_md_escape_inline(lead)}** · {tail}"
            else:
                formatted = f"**▸ {_md_escape_inline(rest)}**"
        elif line.startswith("#"):
            formatted = "\\" + line
        else:
            formatted = line
        out_lines.append(formatted)
    if not hard_breaks:
        return "\n".join(out_lines)
    rendered: list[str] = []
    for idx, line in enumerate(out_lines):
        if line == "":
            rendered.append("")
        else:
            next_is_text = idx + 1 < len(out_lines) and out_lines[idx + 1] != ""
            rendered.append(f"{line}  " if next_is_text else line)
    return "\n".join(rendered)


def _format_telegram_html(text: str) -> str:
    """将结构化通知正文转为安全的 Telegram HTML（加粗 ▸ 条目标题）。"""
    out_lines: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.rstrip()
        if not line:
            out_lines.append("")
            continue
        if line.startswith("▸ "):
            rest = line[2:]
            if " · " in rest:
                lead, tail = rest.split(" · ", 1)
                out_lines.append(f"<b>▸ {html.escape(lead)}</b> · {html.escape(tail)}")
            else:
                out_lines.append(f"<b>▸ {html.escape(rest)}</b>")
        else:
            out_lines.append(html.escape(line))
    return "\n".join(out_lines)


async def _send_feishu(
    cfg: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    webhook = (cfg.get("webhook") or "").strip()
    if not webhook:
        return False, "缺少飞书 webhook"
    secret = (cfg.get("secret") or "").strip()
    keyword = (cfg.get("keyword") or "").strip()
    msg_type = (cfg.get("msg_type") or "interactive").strip().lower()
    if msg_type not in {"interactive", "text", "post"}:
        msg_type = "interactive"
    at_all = _as_bool(cfg.get("at_all"))
    final_title = _ensure_keyword(keyword, title or "CreatorHub 通知", text)
    link_url = _extract_url(url, text)
    event_label = EVENT_LABELS.get(event_type, "系统通知")

    if msg_type == "text":
        prefix = '<at user_id="all">所有人</at>\n' if at_all else ""
        content_text = f"{prefix}{final_title}\n\n{text}".strip() if text else f"{prefix}{final_title}".strip()
        if link_url and link_url not in content_text:
            content_text += f"\n\n{link_url}"
        payload: dict[str, Any] = {
            "msg_type": "text",
            "content": {"text": content_text},
        }
    elif msg_type == "post":
        paragraphs: list[list[dict[str, str]]] = []
        if at_all:
            paragraphs.append([{"tag": "at", "user_id": "all", "user_name": "所有人"}])
        prev_blank = True
        for line in (text or "").splitlines():
            stripped = line.strip()
            if stripped:
                paragraphs.append([{"tag": "text", "text": stripped}])
                prev_blank = False
            elif not prev_blank:
                paragraphs.append([{"tag": "text", "text": ""}])
                prev_blank = True
        while paragraphs and paragraphs[-1] == [{"tag": "text", "text": ""}]:
            paragraphs.pop()
        if not paragraphs:
            paragraphs.append([{"tag": "text", "text": final_title}])
        if link_url and link_url not in (text or ""):
            paragraphs.append([{"tag": "a", "text": "查看详情", "href": link_url}])
        paragraphs.append([{"tag": "text", "text": f"来源：CreatorHub · {event_label} · {_local_clock_str()}"}])
        payload = {
            "msg_type": "post",
            "content": {
                "post": {
                    "zh_cn": {
                        "title": final_title,
                        "content": paragraphs,
                    }
                }
            },
        }
    else:
        body_md = _format_rich_markdown((text or "").strip()) or final_title
        if at_all:
            body_md = f"<at id=all></at>\n{body_md}"
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": body_md,
                },
            }
        ]
        if link_url:
            elements.append({
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "查看详情"},
                        "type": "primary",
                        "url": link_url,
                    }
                ],
            })
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": f"CreatorHub · {event_label} · {_local_clock_str()}",
                }
            ],
        })
        payload = {
            "msg_type": "interactive",
            "card": {
                "config": {"wide_screen_mode": True},
                "header": {
                    "title": {"tag": "plain_text", "content": final_title},
                    "template": _feishu_template_color(
                        str(cfg.get("header_color") or "auto"), event_type, level
                    ),
                },
                "elements": elements,
            },
        }

    if secret:
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        payload["timestamp"] = ts
        payload["sign"] = base64.b64encode(hmac_code).decode("utf-8")

    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
        r = await c.post(webhook, json=payload)
        if r.status_code >= 500:
            raise _RetryableStatusError(r.status_code, f"HTTP {r.status_code} {r.text[:160]}")
        try:
            data = r.json()
        except Exception:
            return False, f"HTTP {r.status_code} {r.text[:160]}"
        code = data.get("code", data.get("StatusCode", -1))
        ok = r.status_code == 200 and code == 0
        if ok:
            return True, "飞书推送成功"
        raw_msg = data.get("msg") or data.get("StatusMessage") or r.text[:120]
        hint = _FEISHU_ERR_HINTS.get(code, "")
        detail = f"code={code} {hint or raw_msg}".strip()
        return False, detail


async def _send_bark(
    cfg: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    key = (cfg.get("key") or "").strip()
    if not key:
        return False, "缺少 bark key"
    server = (cfg.get("server") or "https://api.day.app").strip().rstrip("/")
    group = (cfg.get("group") or "CreatorHub").strip()
    payload: dict[str, Any] = {
        "title": title or "CreatorHub 通知",
        "body": text or title or "通知",
        "group": group,
    }
    bark_level = (cfg.get("level") or "").strip()
    if not bark_level and (level == "error" or event_type in {"account_invalid", "publish_fail"}):
        bark_level = "timeSensitive"
    if bark_level:
        payload["level"] = bark_level
    if cfg.get("sound"):
        payload["sound"] = str(cfg["sound"]).strip()
    if cfg.get("icon"):
        payload["icon"] = str(cfg["icon"]).strip()
    target_url = _extract_url(url or str(cfg.get("url") or ""), "")
    if target_url:
        payload["url"] = target_url

    endpoint = f"{server}/{urllib.parse.quote(key, safe='')}"
    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
        r = await c.post(endpoint, json=payload)
        if r.status_code >= 500:
            raise _RetryableStatusError(r.status_code, f"HTTP {r.status_code} {r.text[:120]}")
        try:
            data = r.json()
            code = data.get("code", 200 if r.status_code == 200 else r.status_code)
            ok = r.status_code == 200 and code == 200
            if ok:
                return True, "Bark 推送成功"
            return False, f"HTTP {r.status_code} {data.get('message') or r.text[:120]}"
        except Exception:
            return (r.status_code == 200), f"HTTP {r.status_code}"


def _append_query_params(url: str, extra: dict[str, str]) -> str:
    parsed = urllib.parse.urlsplit(url)
    params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    params.extend(extra.items())
    return urllib.parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        urllib.parse.urlencode(params),
        parsed.fragment,
    ))


async def _send_dingtalk(
    cfg: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    webhook = (cfg.get("webhook") or "").strip()
    if not webhook:
        return False, "缺少 webhook"
    secret = (cfg.get("secret") or "").strip()
    keyword = (cfg.get("keyword") or "").strip()
    msg_type = (cfg.get("msg_type") or "text").strip().lower()
    at_all = _as_bool(cfg.get("at_all"))
    raw_mobiles = cfg.get("at_mobiles") or ""
    if isinstance(raw_mobiles, list):
        at_mobiles = [str(m).strip() for m in raw_mobiles if str(m).strip()]
    else:
        at_mobiles = [m.strip() for m in str(raw_mobiles).replace("，", ",").split(",") if m.strip()]

    if secret:
        ts = str(round(time.time() * 1000))
        sign = base64.b64encode(
            hmac.new(secret.encode("utf-8"), f"{ts}\n{secret}".encode("utf-8"), hashlib.sha256).digest()
        ).decode("utf-8")
        webhook = _append_query_params(webhook, {"timestamp": ts, "sign": sign})

    final_title = _ensure_keyword(keyword, title or "CreatorHub 通知", text)
    link_url = _extract_url(url, text)
    at_payload: dict[str, Any] = {"isAtAll": at_all}
    if at_mobiles:
        at_payload["atMobiles"] = at_mobiles

    if msg_type == "markdown":
        lines = [f"### {final_title}"]
        if text:
            lines.append("")
            lines.append(_format_rich_markdown(text, hard_breaks=True))
        if link_url and link_url not in (text or ""):
            lines.append(f"\n[查看详情]({link_url})")
        if at_mobiles:
            lines.append("\n" + " ".join(f"@{m}" for m in at_mobiles))
        payload: dict[str, Any] = {
            "msgtype": "markdown",
            "markdown": {
                "title": final_title,
                "text": "\n".join(lines),
            },
            "at": at_payload,
        }
    else:
        content = f"{final_title}\n\n{text}".strip() if text else final_title
        if link_url and link_url not in content:
            content += f"\n\n{link_url}"
        payload = {
            "msgtype": "text",
            "text": {"content": content},
            "at": at_payload,
        }

    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
        r = await c.post(webhook, json=payload)
        if r.status_code >= 500:
            raise _RetryableStatusError(r.status_code, f"HTTP {r.status_code} {r.text[:160]}")
        try:
            data = r.json()
            errcode = data.get("errcode", -1)
            ok = r.status_code == 200 and errcode == 0
            if ok:
                return True, "钉钉推送成功"
            errmsg = data.get("errmsg") or r.text[:120]
            if errcode == 310000:
                return False, f"errcode=310000 钉钉安全校验失败（请检查加签密钥或关键词）：{errmsg}"
            return False, f"errcode={errcode} {errmsg}"
        except Exception:
            return False, f"HTTP {r.status_code} {r.text[:120]}"


async def _send_telegram(
    cfg: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    token = (cfg.get("bot_token") or "").strip()
    chat_id = (cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        return False, "缺少 bot_token / chat_id"
    api = (cfg.get("api_base") or "https://api.telegram.org").strip().rstrip("/")
    proxy = (cfg.get("proxy") or "").strip() or None
    link_url = _extract_url(url, text)

    html_parts = [f"<b>{html.escape(title or 'CreatorHub 通知')}</b>"]
    if text:
        html_parts.append(_format_telegram_html(text))
    if link_url and link_url not in (text or ""):
        safe_url = html.escape(link_url, quote=True)
        html_parts.append(f'<a href="{safe_url}">查看详情</a>')
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": "\n\n".join(html_parts),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if cfg.get("message_thread_id") not in (None, ""):
        try:
            payload["message_thread_id"] = int(str(cfg["message_thread_id"]).strip())
        except ValueError:
            pass
    if _as_bool(cfg.get("disable_notification")):
        payload["disable_notification"] = True

    client_kwargs: dict[str, Any] = {"timeout": TIMEOUT, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as c:
        r = await c.post(f"{api}/bot{token}/sendMessage", json=payload)
        if r.status_code >= 500:
            raise _RetryableStatusError(r.status_code, f"HTTP {r.status_code} {r.text[:120]}")
        try:
            data = r.json()
            if r.status_code == 200 and data.get("ok") is True:
                return True, "Telegram 推送成功"
            return False, f"HTTP {r.status_code} {data.get('description') or r.text[:120]}"
        except Exception:
            return (r.status_code == 200), f"HTTP {r.status_code} {r.text[:80]}"


async def _send_wecom(
    cfg: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    webhook = (cfg.get("webhook") or "").strip()
    if not webhook:
        return False, "缺少企业微信 webhook"
    msg_type = (cfg.get("msg_type") or "markdown").strip().lower()
    if msg_type not in {"markdown", "text"}:
        msg_type = "markdown"
    at_all = _as_bool(cfg.get("at_all"))
    at_mobiles = _parse_csv_tokens(cfg.get("at_mobiles"))
    mentioned_list = _parse_csv_tokens(cfg.get("mentioned_list"))
    final_title = (title or "CreatorHub 通知").strip()
    link_url = _extract_url(url, text)
    event_label = EVENT_LABELS.get(event_type, "系统通知")
    needs_at_ping = False

    if msg_type == "text":
        content = f"{final_title}\n\n{text}".strip() if text else final_title
        if link_url and link_url not in content:
            content += f"\n\n{link_url}"
        content = _truncate_utf8(content, 2048)
        text_body: dict[str, Any] = {"content": content}
        final_mentioned = list(mentioned_list)
        final_mobiles = list(at_mobiles)
        if at_all and "@all" not in final_mentioned and "@all" not in final_mobiles:
            final_mentioned.append("@all")
        if final_mentioned:
            text_body["mentioned_list"] = final_mentioned
        if final_mobiles:
            text_body["mentioned_mobile_list"] = final_mobiles
        payload: dict[str, Any] = {
            "msgtype": "text",
            "text": text_body,
        }
    else:
        accent = _wecom_accent_color(event_type, level)
        header = f'### <font color="{accent}">{final_title}</font>' if accent else f"### {final_title}"
        body_md = _format_rich_markdown((text or "").strip(), hard_breaks=False)
        tail_parts: list[str] = []
        if link_url and link_url not in (text or ""):
            tail_parts.append(f"[查看详情]({link_url})")
        inline_users = [u for u in mentioned_list if u != "@all"]
        if inline_users:
            tail_parts.append(" ".join(f"<@{u}>" for u in inline_users))
        tail_parts.append(f'<font color="comment">CreatorHub · {event_label} · {_local_clock_str()}</font>')
        tail_block = "\n\n".join(tail_parts)

        if body_md:
            overhead = len((header + "\n\n\n\n" + tail_block).encode("utf-8"))
            body_budget = max(256, 4096 - overhead)
            body_md = _truncate_utf8(body_md, body_budget)
            md_content = f"{header}\n\n{body_md}\n\n{tail_block}"
        else:
            md_content = f"{header}\n\n{tail_block}"
        md_content = _truncate_utf8(md_content, 4096)
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": md_content},
        }
        needs_at_ping = at_all or bool(at_mobiles) or ("@all" in mentioned_list)

    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
        r = await c.post(webhook, json=payload)
        if r.status_code >= 500:
            raise _RetryableStatusError(r.status_code, f"HTTP {r.status_code} {r.text[:160]}")
        try:
            data = r.json()
        except Exception:
            return False, f"HTTP {r.status_code} {r.text[:160]}"
        errcode = data.get("errcode", -1)
        ok = r.status_code == 200 and errcode == 0
        if not ok:
            raw_msg = data.get("errmsg") or r.text[:120]
            hint = _WECOM_ERR_HINTS.get(errcode, "")
            return False, f"errcode={errcode} {hint or raw_msg}".strip()

        if needs_at_ping:
            ping_body: dict[str, Any] = {"content": _truncate_utf8(f"提醒：{final_title}", 2048)}
            if at_all or "@all" in mentioned_list:
                ping_body["mentioned_list"] = ["@all"]
            if at_mobiles:
                ping_body["mentioned_mobile_list"] = list(at_mobiles)
            try:
                pr = await c.post(webhook, json={"msgtype": "text", "text": ping_body})
                pdata = pr.json() if pr.content else {}
                pcode = pdata.get("errcode", -1)
                if pr.status_code != 200 or pcode != 0:
                    pmsg = _WECOM_ERR_HINTS.get(pcode) or pdata.get("errmsg") or f"HTTP {pr.status_code}"
                    return True, f"企业微信推送成功（@提醒未送达：errcode={pcode} {pmsg}）"
            except Exception as exc:
                return True, f"企业微信推送成功（@提醒未送达：{type(exc).__name__}）"

        return True, "企业微信推送成功"


_SENDERS = {
    "feishu": _send_feishu,
    "dingtalk": _send_dingtalk,
    "wecom": _send_wecom,
    "bark": _send_bark,
    "telegram": _send_telegram,
}
CHANNEL_TYPES = tuple(_SENDERS.keys())


async def send_one(
    ch_type: str,
    config: dict,
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> Tuple[bool, str]:
    fn = _SENDERS.get(ch_type)
    if not fn:
        return False, f"未知渠道类型: {ch_type}"
    last_err = ""
    for attempt in range(2):
        try:
            return await fn(config, title, text, event_type=event_type, level=level, url=url)
        except _RetryableStatusError as exc:
            last_err = exc.detail
            if attempt == 0:
                await asyncio.sleep(0.8)
                continue
            return False, last_err
        except _TRANSIENT_EXC as exc:
            last_err = f"网络异常：{type(exc).__name__}"
            if attempt == 0:
                await asyncio.sleep(0.8)
                continue
            return False, last_err
        except Exception as exc:
            return False, repr(exc)
    return False, last_err or "推送失败"


async def notify_all(
    channels: List[dict],
    title: str,
    text: str,
    *,
    event_type: str = "general",
    level: str = "info",
    url: str = "",
) -> List[dict]:
    """channels: [{id?, name?, type, config(dict)} ...]。并发发送，单个失败不影响其它。"""
    if not channels:
        return []

    async def _run_one(ch: dict) -> dict:
        ch_type = ch["type"]
        cfg = ch.get("config") or {}
        started = time.perf_counter()
        ok, detail = await send_one(
            ch_type,
            cfg,
            title,
            text,
            event_type=event_type,
            level=level,
            url=url,
        )
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        safe_detail = redact_detail(ch_type, cfg, detail)
        if not ok:
            log.warning(
                "通知渠道推送失败 [%s/%s] event=%s: %s",
                ch_type,
                ch.get("name") or ch.get("id") or "-",
                event_type,
                safe_detail,
            )
        return {
            "channel_id": ch.get("id"),
            "channel_name": ch.get("name") or ch_type,
            "channel_type": ch_type,
            "ok": ok,
            "detail": safe_detail,
            "latency_ms": latency_ms,
        }

    return list(await asyncio.gather(*(_run_one(ch) for ch in channels)))


def record_delivery(
    *,
    channel_id: int | None,
    channel_name: str,
    channel_type: str,
    event_type: str,
    title: str,
    text: str,
    ok: bool,
    detail: str,
    latency_ms: int,
    update_channel: bool = True,
) -> None:
    """持久化通知投递结果并刷新渠道最近推送状态（自动裁剪历史记录）。"""
    from app.db import get_session
    from app.models import NotificationChannel, NotificationDeliveryLog

    now = datetime.utcnow()
    preview = (text or "").strip().replace("\r\n", "\n")[:500]
    safe_detail = str(detail or "")[:500]
    try:
        with get_session() as s:
            if update_channel and channel_id is not None:
                row = s.get(NotificationChannel, channel_id)
                if row is not None:
                    row.last_status = "ok" if ok else "failed"
                    row.last_error = "" if ok else safe_detail[:300]
                    row.last_sent_at = now
                    s.add(row)
            s.add(NotificationDeliveryLog(
                channel_id=channel_id,
                channel_name=(channel_name or channel_type)[:120],
                channel_type=channel_type[:40],
                event_type=(event_type or "general")[:40],
                title=(title or "")[:200],
                body_preview=preview,
                ok=bool(ok),
                detail=safe_detail,
                latency_ms=max(0, int(latency_ms or 0)),
                created_at=now,
            ))
            s.commit()

            # 自动裁剪保留最新 MAX_LOG_ROWS 条记录
            overflow = s.exec(
                select(NotificationDeliveryLog.id)
                .order_by(NotificationDeliveryLog.id.desc())
                .offset(MAX_LOG_ROWS)
                .limit(100)
            ).all()
            if overflow:
                for old_id in overflow:
                    stale = s.get(NotificationDeliveryLog, old_id)
                    if stale is not None:
                        s.delete(stale)
                s.commit()
    except Exception as exc:
        log.debug("写入通知投递日志失败: %s", exc)


_NOTIFY_TO_WEBHOOK_EVENT = {
    "new_work": "monitor.new_work",
    "new_comment": "monitor.new_comment",
    "new_danmaku": "monitor.new_danmaku",
    "publish_ok": "publish.completed",
    "publish_fail": "publish.failed",
    "account_invalid": "account.invalid",
    "work_health": "work.health_alert",
    "work_growth": "work.growth_alert",
}


async def broadcast_notification(
    event_type: str,
    title: str,
    text: str,
    *,
    level: str = "info",
    url: str = "",
    channel_ids: List[int] | None = None,
    webhook_payload: dict | None = None,
) -> List[dict]:
    """查询启用且订阅了该事件的通知渠道，并发推送并记录健康状态与历史；同步桥接已订阅的 Webhook 事件。

    当 ``channel_ids`` 非空时，定向推送给指定且已启用的通知渠道（用于监控任务级渠道绑定）。
    """
    from app.db import get_session
    from app.event_center import emit_event
    from app.models import NotificationChannel

    webhook_event = _NOTIFY_TO_WEBHOOK_EVENT.get(event_type)
    if webhook_event:
        try:
            payload = {
                "event": event_type,
                "title": title,
                "text": text,
                "level": level,
                "url": url,
            }
            if isinstance(webhook_payload, dict) and webhook_payload:
                payload.update(webhook_payload)
            emit_event(
                webhook_event,
                payload,
                aggregate_type="notification",
                aggregate_id=event_type,
                only_if_subscribed=True,
            )
        except Exception as exc:
            log.debug("桥接 Webhook 事件失败: %s", exc)

    wanted_ids = {
        int(cid)
        for cid in (channel_ids or [])
        if isinstance(cid, (int, str)) and str(cid).strip().isdigit() and int(cid) > 0
    }
    with get_session() as s:
        rows = s.exec(
            select(NotificationChannel).where(NotificationChannel.enabled == True)  # noqa: E712
        ).all()
        if wanted_ids:
            selected = [c for c in rows if c.id in wanted_ids]
        else:
            selected = [c for c in rows if channel_accepts_event(c.events, event_type)]
        targets = [
            {
                "id": c.id,
                "name": c.name or c.type,
                "type": c.type,
                "config": parse_config(c.config),
            }
            for c in selected
        ]
    if not targets:
        return []

    results = await notify_all(targets, title, text, event_type=event_type, level=level, url=url)
    for item in results:
        record_delivery(
            channel_id=item.get("channel_id"),
            channel_name=str(item.get("channel_name") or ""),
            channel_type=str(item.get("channel_type") or ""),
            event_type=event_type,
            title=title,
            text=text,
            ok=bool(item.get("ok")),
            detail=str(item.get("detail") or ""),
            latency_ms=int(item.get("latency_ms") or 0),
        )
    return results
