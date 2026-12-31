"""Write-only notification credentials with explicit keep/replace/clear semantics,
per-channel config validation, event subscriptions, and safe summary helpers.
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, urlsplit

from fastapi import HTTPException

MASK = "********"

NOTIFICATION_EVENTS: tuple[dict[str, str], ...] = (
    {"key": "new_work", "label": "主页新作品", "desc": "主页监控发现新作品时提醒"},
    {"key": "new_comment", "label": "新评论提醒", "desc": "评论监控捕获到新评论时提醒"},
    {"key": "new_danmaku", "label": "新弹幕提醒", "desc": "弹幕监控捕获到新弹幕时提醒"},
    {"key": "publish_ok", "label": "发布成功 / 存草稿", "desc": "发布完成或暂存平台草稿箱时提醒"},
    {"key": "publish_fail", "label": "发布失败 / 待确认", "desc": "发布任务失败或结果需人工核对时告警"},
    {"key": "account_invalid", "label": "账号登录失效", "desc": "检测到账号登录态失效时立即告警"},
    {"key": "work_health", "label": "作品异常 / 0播告警", "desc": "检测到作品违规、限流或持续 0 播时告警"},
    {"key": "work_growth", "label": "作品增长预警", "desc": "监控作品播放量、点赞量达到目标或增长激增时预警"},
)

NOTIFICATION_EVENT_KEYS: frozenset[str] = frozenset(item["key"] for item in NOTIFICATION_EVENTS)

EVENT_LABELS: dict[str, str] = {
    **{item["key"]: item["label"] for item in NOTIFICATION_EVENTS},
    "test": "测试通知",
    "general": "系统通知",
}

_PUBLIC: dict[str, set[str]] = {
    "bark": {"server", "group", "level", "sound", "icon", "url"},
    "dingtalk": {"keyword", "msg_type", "at_all", "at_mobiles"},
    "telegram": {"chat_id", "api_base", "message_thread_id", "disable_notification", "parse_mode", "proxy"},
    "feishu": {"keyword", "msg_type", "at_all", "header_color"},
    "wecom": {"msg_type", "at_all", "at_mobiles", "mentioned_list"},
}

_URL_CRED_CHECK_KEYS = {"server", "api_base", "icon", "url"}
_FEISHU_COLORS = {
    "", "auto", "blue", "wathet", "turquoise", "green", "yellow",
    "orange", "red", "carmine", "violet", "purple", "indigo", "grey",
}
_BARK_LEVELS = {"", "active", "timeSensitive", "passive", "critical"}
_DINGTALK_MSG_TYPES = {"", "text", "markdown"}
_FEISHU_MSG_TYPES = {"", "interactive", "text", "post"}
_WECOM_MSG_TYPES = {"", "markdown", "text"}

_PLACEHOLDER_VALUES = {
    "你的Bark设备key",
    "加签密钥(可选)",
    "关键词(可选)",
    "123:abc",
    "你的chat_id",
    "https://oapi.dingtalk.com/robot/send?access_token=xxx",
    "https://open.feishu.cn/open-apis/bot/v2/hook/xxx",
    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx",
}


def parse_config(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def parse_events(raw: str | list | None) -> list[str]:
    if raw is None or raw == "":
        return ["*"]
    if isinstance(raw, list):
        items = raw
    else:
        try:
            items = json.loads(raw)
        except (ValueError, TypeError):
            return ["*"]
    if not isinstance(items, list):
        return ["*"]
    cleaned: list[str] = []
    for item in items:
        key = str(item or "").strip()
        if key == "*":
            return ["*"]
        if key in NOTIFICATION_EVENT_KEYS and key not in cleaned:
            cleaned.append(key)
    return cleaned or ["*"]


def normalize_events(raw: Any) -> list[str]:
    if raw is None:
        return ["*"]
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.replace("，", ",").split(",") if part.strip()]
    if not isinstance(raw, list):
        raise HTTPException(422, "订阅事件格式无效")
    cleaned: list[str] = []
    for item in raw:
        key = str(item or "").strip()
        if not key:
            continue
        if key == "*":
            return ["*"]
        if key not in NOTIFICATION_EVENT_KEYS:
            raise HTTPException(422, f"未知通知事件类型：{key}")
        if key not in cleaned:
            cleaned.append(key)
    return cleaned or ["*"]


def channel_accepts_event(raw_events: str | list | None, event_type: str) -> bool:
    if not event_type or event_type in {"test", "general"}:
        return True
    subscribed = parse_events(raw_events)
    return "*" in subscribed or event_type in subscribed


def sensitive(kind: str, key: str, value: Any) -> bool:
    if key not in _PUBLIC.get(kind, set()):
        return True
    # A malformed/extended public field can itself contain a credential object.
    if value is not None and not isinstance(value, (str, int, float, bool)):
        return True
    if key == "proxy":
        try:
            url = urlsplit(str(value or ""))
            return bool(url.username or url.password)
        except ValueError:
            return True
    if key in _URL_CRED_CHECK_KEYS:
        try:
            url = urlsplit(str(value or ""))
            return bool(url.username or url.password or url.query or url.fragment)
        except ValueError:
            return True
    return False


def redact_config(kind: str, config: dict) -> dict:
    return {
        key: MASK if value not in (None, "") and sensitive(kind, key, value) else value
        for key, value in config.items()
    }


def merge_config(old: dict, submitted: dict) -> dict:
    # Omitted keys and the mask preserve the newest stored value, including
    # concurrent credential changes made after the edit dialog was opened.
    merged = dict(old)
    for key, value in submitted.items():
        if value == MASK:
            if key not in old or old[key] in (None, ""):
                raise HTTPException(422, f"{key} 尚未配置，请填写真实值")
        else:
            merged[key] = value  # Empty string / null explicitly clears it.
    return merged


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _validate_http_url(value: str, label: str, *, allow_socks: bool = False) -> str:
    text = value.strip()
    if not text:
        return ""
    if len(text) > 2000:
        raise HTTPException(422, f"{label}长度超出限制")
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise HTTPException(422, f"{label}格式无效") from exc
    allowed = {"http", "https", "socks5", "socks5h"} if allow_socks else {"http", "https"}
    if parsed.scheme.lower() not in allowed or not parsed.hostname:
        scheme_hint = "HTTP(S) 或 SOCKS5" if allow_socks else "HTTP(S)"
        raise HTTPException(422, f"{label}必须是完整的 {scheme_hint} 地址")
    if not allow_socks and (parsed.username or parsed.password):
        raise HTTPException(422, f"{label}不能包含内嵌账号密码")
    return text


def validate_channel_config(kind: str, config: dict) -> dict:
    if not isinstance(config, dict):
        raise HTTPException(422, "渠道配置必须是 JSON 对象")

    cleaned: dict[str, Any] = {}
    for raw_key, raw_val in config.items():
        key = str(raw_key or "").strip()
        if not key or raw_val is None:
            continue
        if isinstance(raw_val, str):
            val = raw_val.strip()
            if val in _PLACEHOLDER_VALUES:
                raise HTTPException(422, f"请将占位示例「{val}」替换为真实配置后再保存")
            if val != "":
                cleaned[key] = val
        elif isinstance(raw_val, (bool, int, float)):
            cleaned[key] = raw_val
        else:
            cleaned[key] = raw_val

    if kind == "bark":
        key_val = str(cleaned.get("key") or "").strip()
        if not key_val:
            raise HTTPException(422, "请填写 Bark 设备 Key")
        cleaned["key"] = key_val
        if cleaned.get("server"):
            cleaned["server"] = _validate_http_url(str(cleaned["server"]), "Bark 服务器地址").rstrip("/")
        if cleaned.get("icon"):
            cleaned["icon"] = _validate_http_url(str(cleaned["icon"]), "Bark 图标地址")
        if cleaned.get("url"):
            cleaned["url"] = _validate_http_url(str(cleaned["url"]), "Bark 跳转链接")
        level = str(cleaned.get("level") or "").strip()
        if level not in _BARK_LEVELS:
            raise HTTPException(422, "Bark 提醒级别无效（可选 active / timeSensitive / passive / critical）")
        if level:
            cleaned["level"] = level
        if cleaned.get("group"):
            cleaned["group"] = str(cleaned["group"]).strip()[:64]
        if cleaned.get("sound"):
            cleaned["sound"] = str(cleaned["sound"]).strip()[:64]

    elif kind == "dingtalk":
        webhook = _validate_http_url(str(cleaned.get("webhook") or ""), "钉钉 Webhook 地址")
        if not webhook:
            raise HTTPException(422, "请填写钉钉机器人 Webhook 地址")
        cleaned["webhook"] = webhook
        msg_type = str(cleaned.get("msg_type") or "").strip().lower()
        if msg_type not in _DINGTALK_MSG_TYPES:
            raise HTTPException(422, "钉钉消息格式须为 text 或 markdown")
        if msg_type:
            cleaned["msg_type"] = msg_type
        if "at_all" in cleaned:
            cleaned["at_all"] = _as_bool(cleaned["at_all"])
        if cleaned.get("at_mobiles"):
            raw_mobiles = cleaned["at_mobiles"]
            if isinstance(raw_mobiles, list):
                cleaned["at_mobiles"] = ",".join(str(x).strip() for x in raw_mobiles if str(x).strip())
            else:
                cleaned["at_mobiles"] = str(raw_mobiles).replace("，", ",").strip()

    elif kind == "telegram":
        token = str(cleaned.get("bot_token") or "").strip()
        chat_id = str(cleaned.get("chat_id") or "").strip()
        if not token:
            raise HTTPException(422, "请填写 Telegram Bot Token")
        if not chat_id:
            raise HTTPException(422, "请填写 Telegram Chat ID")
        cleaned["bot_token"] = token
        cleaned["chat_id"] = chat_id
        if cleaned.get("api_base"):
            cleaned["api_base"] = _validate_http_url(str(cleaned["api_base"]), "Telegram API 地址").rstrip("/")
        if cleaned.get("proxy"):
            cleaned["proxy"] = _validate_http_url(str(cleaned["proxy"]), "Telegram 代理地址", allow_socks=True)
        if cleaned.get("message_thread_id") not in (None, ""):
            tid = str(cleaned["message_thread_id"]).strip()
            if not tid.lstrip("-").isdigit():
                raise HTTPException(422, "Telegram 话题 Thread ID 须为整数")
            cleaned["message_thread_id"] = tid
        if "disable_notification" in cleaned:
            cleaned["disable_notification"] = _as_bool(cleaned["disable_notification"])

    elif kind == "feishu":
        webhook = _validate_http_url(str(cleaned.get("webhook") or ""), "飞书 Webhook 地址")
        if not webhook:
            raise HTTPException(422, "请填写飞书自定义机器人 Webhook 地址")
        cleaned["webhook"] = webhook
        msg_type = str(cleaned.get("msg_type") or "").strip().lower()
        if msg_type not in _FEISHU_MSG_TYPES:
            raise HTTPException(422, "飞书消息样式须为 interactive、text 或 post")
        if msg_type:
            cleaned["msg_type"] = msg_type
        header_color = str(cleaned.get("header_color") or "").strip().lower()
        if header_color not in _FEISHU_COLORS:
            raise HTTPException(422, "飞书卡片主题色无效")
        if header_color:
            cleaned["header_color"] = header_color
        if "at_all" in cleaned:
            cleaned["at_all"] = _as_bool(cleaned["at_all"])

    elif kind == "wecom":
        webhook = _validate_http_url(str(cleaned.get("webhook") or ""), "企业微信 Webhook 地址")
        if not webhook:
            raise HTTPException(422, "请填写企业微信群机器人 Webhook 地址")
        cleaned["webhook"] = webhook
        msg_type = str(cleaned.get("msg_type") or "").strip().lower()
        if msg_type not in _WECOM_MSG_TYPES:
            raise HTTPException(422, "企业微信消息格式须为 markdown 或 text")
        if msg_type:
            cleaned["msg_type"] = msg_type
        if "at_all" in cleaned:
            cleaned["at_all"] = _as_bool(cleaned["at_all"])
        for list_key in ("at_mobiles", "mentioned_list"):
            if cleaned.get(list_key):
                raw_items = cleaned[list_key]
                if isinstance(raw_items, list):
                    cleaned[list_key] = ",".join(str(x).strip() for x in raw_items if str(x).strip())
                else:
                    cleaned[list_key] = ",".join(
                        part.strip()
                        for part in str(raw_items).replace("，", ",").split(",")
                        if part.strip()
                    )

    return cleaned


def config_summary_tags(kind: str, config: dict) -> list[str]:
    """Generate non-sensitive summary badges for UI display."""
    tags: list[str] = []
    if kind == "feishu":
        style_map = {"interactive": "交互卡片", "post": "富文本", "text": "纯文本"}
        tags.append(style_map.get(str(config.get("msg_type") or "interactive"), "交互卡片"))
        if config.get("secret"):
            tags.append("签名校验")
        if config.get("keyword"):
            tags.append(f"关键词: {str(config['keyword'])[:12]}")
        if _as_bool(config.get("at_all")):
            tags.append("@所有人")
        webhook = str(config.get("webhook") or "")
        if "larksuite.com" in webhook:
            tags.append("Lark 国际版")
    elif kind == "dingtalk":
        tags.append("Markdown" if config.get("msg_type") == "markdown" else "纯文本")
        if config.get("secret"):
            tags.append("加签")
        if config.get("keyword"):
            tags.append(f"关键词: {str(config['keyword'])[:12]}")
        if _as_bool(config.get("at_all")):
            tags.append("@所有人")
    elif kind == "wecom":
        tags.append("纯文本" if config.get("msg_type") == "text" else "Markdown")
        if _as_bool(config.get("at_all")):
            tags.append("@所有人")
        if config.get("at_mobiles") or config.get("mentioned_list"):
            tags.append("@指定成员")
    elif kind == "bark":
        group = str(config.get("group") or "CreatorHub").strip()
        tags.append(f"分组: {group[:16]}")
        level_map = {"timeSensitive": "时效通知", "passive": "静默", "critical": "重要警告"}
        lvl = level_map.get(str(config.get("level") or ""))
        if lvl:
            tags.append(lvl)
        if config.get("server") and "api.day.app" not in str(config.get("server")):
            tags.append("自建服务")
    elif kind == "telegram":
        if config.get("chat_id"):
            cid = str(config["chat_id"])
            tags.append(f"Chat {cid[:14]}")
        if config.get("message_thread_id"):
            tags.append(f"Topic #{config['message_thread_id']}")
        if config.get("proxy"):
            tags.append("代理通道")
        if _as_bool(config.get("disable_notification")):
            tags.append("静音")
    return tags


def redact_detail(kind: str, config: dict, detail: str) -> str:
    result = str(detail or "")
    hidden: list[str] = []
    for key, value in config.items():
        if value not in (None, "") and sensitive(kind, key, value):
            raw = str(value)
            hidden.extend([raw, quote(raw, safe=""), quote_plus(raw)])
            # An HTTP client error may echo only the token within a webhook URL.
            if isinstance(value, str) and "://" in value:
                try:
                    url = urlsplit(value)
                    hidden.extend(v for _, v in parse_qsl(url.query) if v)
                    hidden.extend(v for v in [url.username, url.password] if v)
                    # Also hide path tokens such as Feishu /bot/v2/hook/<token>.
                    segments = [seg for seg in (url.path or "").split("/") if seg]
                    if segments and len(segments[-1]) >= 8:
                        hidden.append(segments[-1])
                except ValueError:
                    pass
    for value in sorted(set(hidden), key=len, reverse=True):
        result = result.replace(value, MASK)
    return result[:800]
