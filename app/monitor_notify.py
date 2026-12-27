"""全平台监控任务统一通知渠道与通知内容数据配置（主页作品 / 评论 / 弹幕 / 作品增长）。"""
from __future__ import annotations

from datetime import datetime, timedelta
import html
import json
import re
from typing import Any
from urllib.parse import unquote, urlencode

from fastapi import HTTPException
from sqlmodel import select

from app.models import NotificationChannel


PLATFORM_LABELS: dict[str, str] = {
    "douyin": "抖音",
    "xhs": "小红书",
    "rednote": "海外小红书",
    "kuaishou": "快手",
    "shipinhao": "视频号",
    "tiktok": "TikTok",
    "bilibili": "哔哩哔哩",
    "instagram": "Instagram",
    "twitter": "X (Twitter)",
    "facebook": "Facebook",
    "youtube": "YouTube",
}


MONITOR_NOTIFY_SCHEMAS: dict[str, dict[str, Any]] = {
    "monitor": {
        "kind": "monitor",
        "label": "主页作品监控",
        "event_key": "new_work",
        "event_label": "主页新作品",
        "default_max_items": 6,
        "default_text_limit": 60,
        "fields": (
            {"key": "platform", "label": "平台标签", "desc": "标题显示平台名（如 [小红书]）", "default": True},
            {"key": "media_type", "label": "作品类型", "desc": "标注 [视频] 或 [图集]", "default": True},
            {"key": "work_desc", "label": "作品标题/文案", "desc": "作品描述正文摘要", "default": True},
            {"key": "work_id", "label": "作品 ID", "desc": "平台作品/笔记唯一编号", "default": False},
            {"key": "metrics", "label": "互动数据", "desc": "作品点赞数、评论数", "default": True},
            {"key": "publish_time", "label": "发布时间", "desc": "作品发布时间戳（北京时间）", "default": True},
            {"key": "duration", "label": "视频时长", "desc": "视频长度（秒/分秒）", "default": False},
            {"key": "work_url", "label": "作品直达链接", "desc": "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", "default": True},
            {"key": "monitor_meta", "label": "监控分组/标签", "desc": "附带管理别名、分组与标签信息", "default": False},
        ),
    },
    "comment": {
        "kind": "comment",
        "label": "评论监控",
        "event_key": "new_comment",
        "event_label": "新评论提醒",
        "default_max_items": 6,
        "default_text_limit": 60,
        "fields": (
            {"key": "platform", "label": "平台标签", "desc": "标题显示平台名（如 [小红书]）", "default": True},
            {"key": "work_desc", "label": "所属作品标题", "desc": "展示产生新评论的作品/笔记标题", "default": True},
            {"key": "work_id", "label": "所属作品 ID", "desc": "展示作品/笔记编号", "default": True},
            {"key": "user_nickname", "label": "评论人昵称", "desc": "发表评论的用户名称", "default": True},
            {"key": "user_url", "label": "评论人主页链接", "desc": "附带评论发表者的主页直达链接（平台支持时显示）", "default": False},
            {"key": "comment_text", "label": "评论正文", "desc": "新评论具体内容", "default": True},
            {"key": "ip_label", "label": "IP 属地", "desc": "平台返回的评论用户地区标签", "default": True},
            {"key": "like_count", "label": "评论点赞数", "desc": "该条评论当前获赞数", "default": False},
            {"key": "comment_time", "label": "评论时间", "desc": "评论发表时间", "default": True},
            {"key": "reply_tag", "label": "回复标识", "desc": "标注主评论或二级回复", "default": False},
            {"key": "work_url", "label": "作品直达链接", "desc": "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", "default": True},
            {"key": "monitor_meta", "label": "监控分组/标签", "desc": "附带管理别名、分组与标签信息", "default": False},
        ),
    },
    "danmaku": {
        "kind": "danmaku",
        "label": "弹幕监控",
        "event_key": "new_danmaku",
        "event_label": "新弹幕提醒",
        "default_max_items": 6,
        "default_text_limit": 60,
        "fields": (
            {"key": "platform", "label": "平台标签", "desc": "标题显示平台名（抖音 / 哔哩哔哩）", "default": True},
            {"key": "work_desc", "label": "所属视频标题", "desc": "产生新弹幕的视频标题", "default": True},
            {"key": "work_id", "label": "所属视频 ID", "desc": "视频 BV 号或作品 ID", "default": False},
            {"key": "video_time", "label": "视频时间点", "desc": "弹幕在播放进度条中的位置（如 01:25）", "default": True},
            {"key": "user_nickname", "label": "发送人昵称", "desc": "发送弹幕的用户名称", "default": True},
            {"key": "danmaku_text", "label": "弹幕正文", "desc": "弹幕内容", "default": True},
            {"key": "like_count", "label": "弹幕点赞数", "desc": "该条弹幕点赞数", "default": False},
            {"key": "send_time", "label": "发送时间", "desc": "弹幕发送时间戳", "default": False},
            {"key": "work_url", "label": "视频直达链接", "desc": "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", "default": True},
            {"key": "monitor_meta", "label": "监控分组/标签", "desc": "附带管理别名、分组与标签信息", "default": False},
        ),
    },
    "growth": {
        "kind": "growth",
        "label": "作品增长监控",
        "event_key": "work_growth",
        "event_label": "作品增长预警",
        "default_max_items": 12,
        "default_text_limit": 80,
        "fields": (
            {"key": "platform", "label": "平台标签", "desc": "标题显示平台名", "default": True},
            {"key": "task_name", "label": "监控任务名", "desc": "正文展示所属增长监控任务名", "default": True},
            {"key": "work_title", "label": "目标作品标题", "desc": "命中预警的作品标题", "default": True},
            {"key": "work_id", "label": "目标作品 ID", "desc": "作品唯一编号", "default": False},
            {"key": "rule_label", "label": "命中规则", "desc": "触发本次预警的规则条件", "default": True},
            {"key": "current_value", "label": "当前指标值", "desc": "作品当前播放/点赞/评论等数据", "default": True},
            {"key": "delta_value", "label": "本次新增增量", "desc": "相邻两次采集的变化量及间隔", "default": True},
            {"key": "rate_per_hour", "label": "增长速率", "desc": "每小时增长速度", "default": True},
            {"key": "work_url", "label": "作品直达链接", "desc": "附带渠道原生直达链接 /「查看详情」按钮（不重复拼接正文）", "default": True},
            {"key": "monitor_meta", "label": "监控分组/标签", "desc": "附带管理别名、分组与标签信息", "default": False},
        ),
    },
}


def export_monitor_notify_schemas() -> dict[str, dict[str, Any]]:
    """导出前端可直接渲染的全监控通知数据字段 Schema。"""
    out: dict[str, dict[str, Any]] = {}
    for kind, schema in MONITOR_NOTIFY_SCHEMAS.items():
        fields = [dict(f) for f in schema["fields"]]
        out[kind] = {
            "kind": schema["kind"],
            "label": schema["label"],
            "event_key": schema["event_key"],
            "event_label": schema["event_label"],
            "default_max_items": int(schema["default_max_items"]),
            "default_text_limit": int(schema["default_text_limit"]),
            "default_fields": [f["key"] for f in fields if f.get("default")],
            "fields": fields,
        }
    return out


def clean_channel_ids(raw_ids: Any) -> list[int]:
    out: list[int] = []
    if isinstance(raw_ids, str):
        raw_ids = [part.strip() for part in raw_ids.replace("，", ",").split(",") if part.strip()]
    if not isinstance(raw_ids, (list, tuple, set)):
        return out
    for cid in raw_ids:
        try:
            n = int(cid)
        except (TypeError, ValueError, OverflowError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


def parse_channel_ids_json(raw: str | None) -> list[int]:
    if not raw:
        return []
    try:
        vals = json.loads(raw)
        return clean_channel_ids(vals) if isinstance(vals, list) else []
    except Exception:
        return []


def dump_channel_ids(raw_ids: Any) -> str:
    return json.dumps(clean_channel_ids(raw_ids), ensure_ascii=False)


def default_notify_payload(kind: str) -> dict[str, Any]:
    schema = MONITOR_NOTIFY_SCHEMAS.get(kind) or MONITOR_NOTIFY_SCHEMAS["monitor"]
    return {
        "title_prefix": "",
        "max_items": int(schema["default_max_items"]),
        "text_limit": int(schema["default_text_limit"]),
        "fields": [f["key"] for f in schema["fields"] if f.get("default")],
    }


def normalize_notify_payload(
    kind: str,
    raw: Any,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """校验并规范化单条监控的通知内容数据配置。"""
    schema = MONITOR_NOTIFY_SCHEMAS.get(kind) or MONITOR_NOTIFY_SCHEMAS["monitor"]
    defaults = default_notify_payload(kind)
    valid_order = [f["key"] for f in schema["fields"]]
    valid_set = set(valid_order)

    if raw is None or raw == "":
        return defaults
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception as exc:
            if strict:
                raise HTTPException(400, "通知内容配置格式无效") from exc
            return defaults
    if not isinstance(raw, dict):
        if strict:
            raise HTTPException(400, "通知内容配置必须是对象")
        return defaults
    if not raw:
        return defaults

    title_prefix = " ".join(str(raw.get("title_prefix") or "").split()).strip()[:40]

    raw_max_items = raw.get("max_items", defaults["max_items"])
    try:
        max_items = int(raw_max_items)
    except (TypeError, ValueError) as exc:
        if strict:
            raise HTTPException(400, "单次推送展示条数须为整数") from exc
        max_items = defaults["max_items"]
    if strict and not 1 <= max_items <= 20:
        raise HTTPException(400, "单次推送展示条数须为 1~20")
    max_items = max(1, min(20, max_items))

    raw_text_limit = raw.get("text_limit", defaults["text_limit"])
    try:
        text_limit = int(raw_text_limit)
    except (TypeError, ValueError) as exc:
        if strict:
            raise HTTPException(400, "单条文案截断长度须为整数") from exc
        text_limit = defaults["text_limit"]
    if strict and not 20 <= text_limit <= 300:
        raise HTTPException(400, "单条文案截断长度须为 20~300 字")
    text_limit = max(20, min(300, text_limit))

    if "fields" in raw and raw.get("fields") is not None:
        raw_fields = raw.get("fields")
        if not isinstance(raw_fields, list):
            if strict:
                raise HTTPException(400, "通知内容字段须为列表")
            chosen_fields = list(defaults["fields"])
        else:
            picked = {str(x or "").strip() for x in raw_fields if str(x or "").strip() in valid_set}
            chosen_fields = [k for k in valid_order if k in picked]
            if not chosen_fields:
                if strict:
                    raise HTTPException(400, "请至少勾选一项通知内容数据字段")
                chosen_fields = list(defaults["fields"])
    else:
        chosen_fields = list(defaults["fields"])

    return {
        "title_prefix": title_prefix,
        "max_items": max_items,
        "text_limit": text_limit,
        "fields": chosen_fields,
    }


def parse_notify_payload_json(kind: str, raw: str | None) -> dict[str, Any]:
    return normalize_notify_payload(kind, raw, strict=False)


def dump_notify_payload(kind: str, raw: Any, *, strict: bool = True) -> str:
    return json.dumps(normalize_notify_payload(kind, raw, strict=strict), ensure_ascii=False)


def load_channels_map(session, channel_ids: list[int] | set[int]) -> dict[int, NotificationChannel]:
    ids = [int(cid) for cid in channel_ids if int(cid) > 0]
    if not ids:
        return {}
    rows = session.exec(
        select(NotificationChannel).where(NotificationChannel.id.in_(ids))
    ).all()
    return {int(row.id): row for row in rows if row.id is not None}


def bound_channel_summaries(
    channel_ids: list[int],
    channels_map: dict[int, NotificationChannel],
) -> list[dict[str, Any]]:
    return [
        {
            "id": cid,
            "name": (channels_map[cid].name or channels_map[cid].type),
            "type": channels_map[cid].type,
            "enabled": bool(channels_map[cid].enabled),
        }
        for cid in channel_ids
        if cid in channels_map
    ]


def _fmt_bj_time(ts: Any) -> str:
    try:
        val = int(ts or 0)
    except (TypeError, ValueError, OverflowError):
        return ""
    if val <= 0:
        return ""
    if val > 100_000_000_000:
        val //= 1000
    try:
        dt = datetime.utcfromtimestamp(val) + timedelta(hours=8)
        return dt.strftime("%m-%d %H:%M")
    except Exception:
        return ""


def _fmt_duration(seconds: Any) -> str:
    try:
        sec = int(seconds or 0)
    except (TypeError, ValueError, OverflowError):
        return ""
    if sec <= 0:
        return ""
    if sec > 86400:
        sec //= 1000
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _fmt_count(value: Any) -> str:
    try:
        n = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return "0"
    if abs(n) >= 100_000_000:
        s = f"{n / 100_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{s}亿"
    if abs(n) >= 10_000:
        s = f"{n / 10_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}万"
    return f"{n:,}" if abs(n) >= 1000 else str(n)


_TOPIC_TAG_RE = re.compile(r"\[话题\]#?")
_DANGLING_TOPIC_RE = re.compile(r"\[话[^\]]*$")
_HASHTAG_RE = re.compile(r"(?:^|\s)#[^\s#]+")
_HTML_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?(?:em|strong|b|i|span|a)\b[^>]*>", re.IGNORECASE)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]+")
_KS_MENTION_ID_RE = re.compile(r"(@[^\s@()（）]{1,40})\([O0-9A-Za-z_-]{5,}\)")
_TCO_URL_RE = re.compile(r"https?://t\.co/[A-Za-z0-9]+")
_TCO_TAIL_RE = re.compile(r"(?:\s*https?://t\.co/[A-Za-z0-9]+)+$")


def _clean_social_text(text: Any) -> str:
    """全 11 平台通用社媒文本清洗：HTML 实体、残余标签、零宽字符、小红书 [话题]#、快手 @ID 括号、X 尾部 t.co 媒体链等。"""
    s = str(text or "")
    if not s:
        return ""
    if "&" in s:
        s = html.unescape(s)
    if "<" in s:
        s = _HTML_BR_RE.sub(" ", s)
        s = _HTML_TAG_RE.sub("", s)
    s = _ZERO_WIDTH_RE.sub("", s)
    s = _TOPIC_TAG_RE.sub("", s)
    s = _DANGLING_TOPIC_RE.sub("", s)
    if "@" in s and "(" in s:
        s = _KS_MENTION_ID_RE.sub(r"\1", s)
    s = " ".join(s.split()).strip()
    if "t.co/" in s:
        cleaned = _TCO_TAIL_RE.sub("", s).strip()
        if cleaned:
            s = cleaned
    return s


def _trim_text(text: Any, limit: int) -> str:
    clean = _clean_social_text(text)
    if not clean:
        return ""
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip() + "…"


def _clean_title_target(
    raw: Any,
    *,
    work_desc: str = "",
    show_work_desc: bool = False,
    fallback: str = "",
    max_len: int = 18,
) -> str:
    """将全平台监控对象名清洗为适合手机推送标题的简短标签，避免长标题、原始链接或 #话题 串屏。"""
    s = _clean_social_text(raw)
    if not s or s.startswith(("http://", "https://")):
        alt = _clean_social_text(work_desc)
        s = alt if (alt and not alt.startswith(("http://", "https://"))) else ""
    if not s:
        return fallback
    s = _TCO_URL_RE.sub("", s).strip()
    if " · " in s:
        left, right = (part.strip() for part in s.split(" · ", 1))
        if left and show_work_desc and work_desc:
            clean_desc = _clean_social_text(work_desc)
            clean_right = _HASHTAG_RE.sub(" ", right).strip()
            if (
                not clean_right
                or clean_desc.startswith(clean_right[:10])
                or clean_right.startswith(clean_desc[:10])
                or len(right) >= 12
            ):
                s = left
    no_hash = " ".join(_HASHTAG_RE.sub(" ", s).split()).strip()
    if len(no_hash) >= 2:
        s = no_hash
    s = s.rstrip(" ·-—:：,，")
    if not s:
        return fallback
    if len(s) <= max_len:
        return s
    return s[: max(1, max_len - 1)].rstrip() + "…"


def _format_meta_line(meta: dict[str, Any]) -> str:
    parts: list[str] = []
    alias = str(meta.get("alias") or "").strip()
    group_name = str(meta.get("group_name") or "").strip()
    tags = meta.get("tags") or []
    if alias:
        parts.append(f"别名 {alias}")
    if group_name:
        parts.append(f"分组 {group_name}")
    if tags:
        shown = "、".join(str(t).strip() for t in tags[:5] if str(t).strip())
        if shown:
            parts.append(f"标签 {shown}")
    return f"归类：{' · '.join(parts)}" if parts else ""


def build_work_url(
    platform: str,
    work_id: str,
    *,
    source_url: str = "",
    xsec_token: str = "",
    xsec_source: str = "",
    author_unique_id: str = "",
    object_nonce_id: str = "",
) -> str:
    """为全部 11 个平台构造可点击的规范作品/笔记/视频直达链接。"""
    direct = str(source_url or "").strip()
    if direct.startswith(("http://", "https://")):
        return direct
    pf = str(platform or "").strip().lower()
    wid = str(work_id or "").strip()
    if not wid:
        return ""
    if wid.startswith(("http://", "https://")):
        return wid

    if pf == "xhs":
        base = f"https://www.xiaohongshu.com/explore/{wid}"
        tok = unquote(str(xsec_token or "").strip())
        if tok:
            q = urlencode({"xsec_token": tok, "xsec_source": str(xsec_source or "pc_feed")})
            return f"{base}?{q}"
        return base
    if pf == "rednote":
        base = f"https://www.rednote.com/zh/discovery/item/{wid}"
        tok = unquote(str(xsec_token or "").strip())
        if tok:
            q = urlencode({"xsec_token": tok, "xsec_source": str(xsec_source or "pc_feed")})
            return f"{base}?{q}"
        return base
    if pf == "douyin":
        return f"https://www.douyin.com/video/{wid}"
    if pf == "kuaishou":
        return f"https://www.kuaishou.com/short-video/{wid}"
    if pf == "shipinhao":
        nid = str(object_nonce_id or "").strip()
        if wid.isdecimal() and nid:
            return f"https://channels.weixin.qq.com/web/pages/feed?oid={wid}&nid={nid}"
        return ""
    if pf == "tiktok":
        handle = str(author_unique_id or "").strip().lstrip("@")
        if (
            handle
            and not handle.isdigit()
            and not handle.startswith(("MS4wLjAB", "http://", "https://"))
            and "/" not in handle
        ):
            return f"https://www.tiktok.com/@{handle}/video/{wid}"
        return f"https://www.tiktok.com/video/{wid}"
    if pf == "bilibili":
        if wid.isdigit() and len(wid) >= 15:
            return f"https://www.bilibili.com/opus/{wid}"
        return f"https://www.bilibili.com/video/{wid}"
    if pf == "instagram":
        return f"https://www.instagram.com/p/{wid}/"
    if pf == "twitter":
        handle = str(author_unique_id or "").strip().lstrip("@")
        if (
            handle
            and not handle.isdigit()
            and not handle.startswith(("http://", "https://"))
            and "/" not in handle
        ):
            return f"https://x.com/{handle}/status/{wid}"
        return f"https://x.com/i/web/status/{wid}"
    if pf == "facebook":
        return f"https://www.facebook.com/permalink.php?story_fbid={wid}"
    if pf == "youtube":
        return f"https://www.youtube.com/watch?v={wid}"
    return ""


def build_user_profile_url(platform: str, user_id: str) -> str:
    """为支持的平台构造评论发表者的公开主页直达链接；无法安全拼接时返回空串。"""
    uid = str(user_id or "").strip()
    if not uid:
        return ""
    if uid.startswith(("http://", "https://")):
        return uid
    pf = str(platform or "").strip().lower()
    if pf == "douyin":
        return f"https://www.douyin.com/user/{uid}"
    if pf == "xhs":
        return f"https://www.xiaohongshu.com/user/profile/{uid}"
    if pf == "rednote":
        return f"https://www.rednote.com/user/profile/{uid}"
    if pf == "kuaishou":
        return f"https://www.kuaishou.com/profile/{uid}"
    if pf == "bilibili":
        return f"https://space.bilibili.com/{uid}" if uid.isdigit() else ""
    if pf == "tiktok":
        handle = uid.lstrip("@")
        if handle and not handle.isdigit() and not handle.startswith("MS4wLjAB") and "/" not in handle:
            return f"https://www.tiktok.com/@{handle}"
        return ""
    if pf == "instagram":
        handle = uid.lstrip("@")
        if handle and not handle.isdigit() and "/" not in handle:
            return f"https://www.instagram.com/{handle}/"
        return ""
    if pf == "twitter":
        handle = uid.lstrip("@")
        if handle and not handle.isdigit() and "/" not in handle:
            return f"https://x.com/{handle}"
        return ""
    if pf == "youtube":
        if uid.startswith("UC") and "/" not in uid:
            return f"https://www.youtube.com/channel/{uid}"
        if uid.startswith("@") and "/" not in uid:
            return f"https://www.youtube.com/{uid}"
        return ""
    if pf == "facebook":
        if "/" in uid:
            return ""
        if uid.isdigit():
            return f"https://www.facebook.com/profile.php?id={uid}"
        return f"https://www.facebook.com/{uid.lstrip('@')}"
    return ""


def _with_title_prefix(base_title: str, prefix: str) -> str:
    clean = str(prefix or "").strip()
    if not clean:
        return base_title
    return f"【{clean}】{base_title}"


def format_new_work_notification(
    target_meta: dict[str, Any],
    awemes: list[Any],
    payload_cfg: dict[str, Any] | None = None,
    *,
    tokens_by_id: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    """按主页作品监控的通知配置格式化标题、正文、主直达链接与 Webhook 扩展数据。"""
    cfg = normalize_notify_payload("monitor", payload_cfg, strict=False)
    fields = set(cfg["fields"])
    max_items = int(cfg["max_items"])
    text_limit = int(cfg["text_limit"])

    platform = str(target_meta.get("platform") or "").strip().lower()
    if not platform and awemes:
        platform = str(getattr(awemes[0], "platform", "") or "douyin").strip().lower()
    pf_label = PLATFORM_LABELS.get(platform, platform or "平台")
    raw_target_name = str(target_meta.get("target_name") or target_meta.get("alias") or "创作者").strip()
    title_target = _clean_title_target(raw_target_name, fallback="创作者", max_len=18)

    pf_tag = f"[{pf_label}] " if "platform" in fields else ""
    title = _with_title_prefix(
        f"{pf_tag}新作品 +{len(awemes)} · {title_target}",
        cfg["title_prefix"],
    )

    header_lines: list[str] = []
    if "monitor_meta" in fields:
        meta_line = _format_meta_line(target_meta)
        if meta_line:
            header_lines.append(meta_line)

    token_map = tokens_by_id or {}
    primary_url = ""
    structured_items: list[dict[str, Any]] = []
    sec_uid_handle = str(target_meta.get("sec_uid") or "").strip()
    item_blocks: list[str] = []

    for aw in awemes[:max_items]:
        wid = str(getattr(aw, "aweme_id", "") or "").strip()
        tok, tok_src = token_map.get(wid, ("", ""))
        author_uid = str(getattr(aw, "author_unique_id", "") or "").strip() or (
            sec_uid_handle if platform in {"tiktok", "twitter"} else ""
        )
        work_url = build_work_url(
            platform or str(getattr(aw, "platform", "") or ""),
            wid,
            source_url=str(getattr(aw, "source_url", "") or ""),
            xsec_token=tok,
            xsec_source=tok_src or "pc_user",
            author_unique_id=author_uid,
            object_nonce_id=str(getattr(aw, "object_nonce_id", "") or ""),
        )
        if work_url and not primary_url:
            primary_url = work_url

        head_parts: list[str] = []
        if "media_type" in fields:
            mtype = str(getattr(aw, "media_type", "") or "video")
            head_parts.append("[图集]" if mtype == "images" else "[视频]")
        if "work_desc" in fields:
            desc_txt = _trim_text(getattr(aw, "desc", "") or wid, text_limit)
            if desc_txt:
                head_parts.append(desc_txt)

        meta_bits: list[str] = []
        if "metrics" in fields:
            likes = int(getattr(aw, "like_count", 0) or 0)
            comments = int(getattr(aw, "comment_count", 0) or 0)
            if likes or comments:
                meta_bits.append(f"赞 {_fmt_count(likes)}")
                meta_bits.append(f"评 {_fmt_count(comments)}")
        if "duration" in fields:
            dur = _fmt_duration(getattr(aw, "duration", 0))
            if dur:
                meta_bits.append(f"时长 {dur}")
        if "publish_time" in fields:
            pt = _fmt_bj_time(getattr(aw, "create_time", 0))
            if pt:
                meta_bits.append(pt)
        if "work_id" in fields and wid:
            meta_bits.append(f"ID {wid}")

        headline = " ".join(head_parts).strip()
        if headline and meta_bits:
            item_blocks.append(f"▸ {headline}\n{' · '.join(meta_bits)}")
        elif headline:
            item_blocks.append(f"▸ {headline}")
        elif meta_bits:
            item_blocks.append(f"▸ {' · '.join(meta_bits)}")
        else:
            item_blocks.append(f"▸ {wid or '新作品'}")

        structured_items.append({
            "aweme_id": wid,
            "desc": _clean_social_text(getattr(aw, "desc", "") or "")[:200],
            "media_type": str(getattr(aw, "media_type", "") or "video"),
            "like_count": int(getattr(aw, "like_count", 0) or 0),
            "comment_count": int(getattr(aw, "comment_count", 0) or 0),
            "create_time": int(getattr(aw, "create_time", 0) or 0),
            "url": work_url,
        })

    sections: list[str] = []
    if header_lines:
        sections.append("\n".join(header_lines))
    sections.extend(item_blocks)
    if len(awemes) > max_items:
        sections.append(f"… 另有 {len(awemes) - max_items} 个未展开（共 {len(awemes)} 个）")

    body = "\n\n".join(sections) or title
    effective_url = primary_url if "work_url" in fields else ""
    webhook_extra: dict[str, Any] = {
        "target_id": target_meta.get("target_id"),
        "platform": platform,
        "target_name": raw_target_name,
        "alias": str(target_meta.get("alias") or ""),
        "group_name": str(target_meta.get("group_name") or ""),
        "tags": list(target_meta.get("tags") or []),
        "new_count": len(awemes),
        "items": structured_items,
    }
    return title, body, effective_url, webhook_extra


def format_new_comment_notification(
    watch_meta: dict[str, Any],
    work_desc: str,
    comments: list[dict[str, Any]],
    payload_cfg: dict[str, Any] | None = None,
    *,
    aweme_id: str = "",
    xsec_token: str = "",
    author_unique_id: str = "",
    source_url: str = "",
) -> tuple[str, str, str, dict[str, Any]]:
    """按评论监控的通知配置格式化标题、正文、主直达链接与 Webhook 扩展数据。"""
    cfg = normalize_notify_payload("comment", payload_cfg, strict=False)
    fields = set(cfg["fields"])
    max_items = int(cfg["max_items"])
    text_limit = int(cfg["text_limit"])

    platform = str(watch_meta.get("platform") or "").strip().lower()
    pf_label = PLATFORM_LABELS.get(platform, platform or "平台")
    raw_target_name = str(watch_meta.get("target_name") or watch_meta.get("alias") or "评论监控").strip()
    title_target = _clean_title_target(
        raw_target_name,
        work_desc=work_desc,
        show_work_desc=("work_desc" in fields),
        fallback="评论监控",
        max_len=18,
    )

    pf_tag = f"[{pf_label}] " if "platform" in fields else ""
    title = _with_title_prefix(
        f"{pf_tag}新评论 +{len(comments)} · {title_target}",
        cfg["title_prefix"],
    )

    work_ids: list[str] = []
    primary_wid = str(aweme_id or "").strip()
    if primary_wid:
        work_ids.append(primary_wid)
    for c in comments or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("aweme_id") or "").strip()
        if cid and cid not in work_ids:
            work_ids.append(cid)

    eff_wid = work_ids[0] if work_ids else primary_wid
    eff_author = str(author_unique_id or "").strip() or (
        str(watch_meta.get("sec_uid") or "").strip()
        if platform in {"tiktok", "twitter"} else ""
    )
    eff_source_url = str(source_url or "").strip()
    if not eff_source_url and platform in {"facebook", "youtube"}:
        saved_sec = str(watch_meta.get("sec_uid") or "").strip()
        if saved_sec.startswith(("http://", "https://")):
            eff_source_url = saved_sec
    eff_xsec = str(xsec_token or watch_meta.get("xsec_token") or "").strip()

    work_url = build_work_url(
        platform,
        eff_wid,
        source_url=eff_source_url,
        xsec_token=eff_xsec,
        xsec_source="pc_feed",
        author_unique_id=eff_author,
        object_nonce_id=eff_xsec if platform == "shipinhao" else "",
    )

    header_lines: list[str] = []
    if "work_desc" in fields:
        head = _trim_text(work_desc, max(24, min(48, text_limit)))
        if head:
            header_lines.append(f"作品：{head}")
    if "work_id" in fields and work_ids:
        if len(work_ids) == 1:
            header_lines.append(f"ID：{work_ids[0]}")
        else:
            shown = "、".join(work_ids[:4])
            if len(work_ids) > 4:
                shown += f" 等 {len(work_ids)} 个"
            header_lines.append(f"ID：{shown}")
    if "monitor_meta" in fields:
        meta_line = _format_meta_line(watch_meta)
        if meta_line:
            header_lines.append(meta_line)

    multi_work = len(work_ids) > 1
    structured_items: list[dict[str, Any]] = []
    item_blocks: list[str] = []
    for c in (comments or [])[:max_items]:
        if not isinstance(c, dict):
            continue
        nick = _clean_social_text(c.get("user_nickname") or "用户") or "用户"
        user_sec_uid = str(c.get("user_sec_uid") or "").strip()
        user_url = build_user_profile_url(platform, user_sec_uid)
        content = _trim_text(c.get("text") or "", text_limit)
        cid = str(c.get("aweme_id") or eff_wid).strip()
        ip_label = str(c.get("ip_label") or "").strip()
        likes = int(c.get("like_count") or 0)
        ct = _fmt_bj_time(c.get("create_time") or 0)
        is_reply = bool(str(c.get("reply_to") or "").strip())

        lead_parts: list[str] = []
        if multi_work and "work_id" in fields and cid:
            lead_parts.append(f"[{cid}]")
        if "reply_tag" in fields:
            lead_parts.append("[回复]" if is_reply else "[主评]")
        if "user_nickname" in fields:
            lead_parts.append(nick)

        meta_bits: list[str] = []
        if lead_parts:
            meta_bits.append(" ".join(lead_parts))
        if "ip_label" in fields and ip_label:
            meta_bits.append(ip_label)
        if "like_count" in fields and likes > 0:
            meta_bits.append(f"赞 {_fmt_count(likes)}")
        if "comment_time" in fields and ct:
            meta_bits.append(ct)

        meta_head = " · ".join(meta_bits)
        has_text = "comment_text" in fields and bool(content)
        if meta_head and has_text:
            block = f"▸ {meta_head}\n{content}"
        elif has_text:
            block = f"▸ {content}"
        elif meta_head:
            block = f"▸ {meta_head}"
        else:
            block = "▸ 新评论"
        if "user_url" in fields and user_url:
            block = f"{block}\n主页：{user_url}"
        item_blocks.append(block)

        structured_items.append({
            "comment_id": str(c.get("comment_id") or ""),
            "aweme_id": cid,
            "user_nickname": nick,
            "user_sec_uid": user_sec_uid,
            "user_url": user_url,
            "text": _clean_social_text(c.get("text") or "")[:300],
            "ip_label": ip_label,
            "like_count": likes,
            "create_time": int(c.get("create_time") or 0),
            "is_reply": is_reply,
        })

    sections: list[str] = []
    if header_lines:
        sections.append("\n".join(header_lines))
    sections.extend(item_blocks)
    if len(comments or []) > max_items:
        sections.append(f"… 另有 {len(comments) - max_items} 条未展开（共 {len(comments)} 条）")

    body = "\n\n".join(sections) or title
    effective_url = work_url if "work_url" in fields else ""
    webhook_extra: dict[str, Any] = {
        "watch_id": watch_meta.get("watch_id"),
        "platform": platform,
        "target_name": raw_target_name,
        "alias": str(watch_meta.get("alias") or ""),
        "group_name": str(watch_meta.get("group_name") or ""),
        "tags": list(watch_meta.get("tags") or []),
        "work_desc": _clean_social_text(work_desc or ""),
        "aweme_id": eff_wid,
        "work_ids": work_ids,
        "work_url": work_url,
        "new_count": len(comments),
        "items": structured_items,
    }
    return title, body, effective_url, webhook_extra


def format_new_danmaku_notification(
    watch_meta: dict[str, Any],
    work_desc: str,
    danmakus: list[dict[str, Any]],
    payload_cfg: dict[str, Any] | None = None,
    *,
    aweme_id: str = "",
) -> tuple[str, str, str, dict[str, Any]]:
    """按弹幕监控的通知配置格式化标题、正文、视频直达链接与 Webhook 扩展数据。"""
    cfg = normalize_notify_payload("danmaku", payload_cfg, strict=False)
    fields = set(cfg["fields"])
    max_items = int(cfg["max_items"])
    text_limit = int(cfg["text_limit"])

    platform = str(watch_meta.get("platform") or "douyin").strip().lower()
    pf_label = PLATFORM_LABELS.get(platform, platform or "平台")
    raw_target_name = str(watch_meta.get("target_name") or watch_meta.get("alias") or "弹幕监控").strip()
    title_target = _clean_title_target(
        raw_target_name,
        work_desc=work_desc,
        show_work_desc=("work_desc" in fields),
        fallback="弹幕监控",
        max_len=18,
    )

    pf_tag = f"[{pf_label}] " if "platform" in fields else ""
    title = _with_title_prefix(
        f"{pf_tag}新弹幕 +{len(danmakus)} · {title_target}",
        cfg["title_prefix"],
    )

    eff_wid = str(aweme_id or "").strip()
    if not eff_wid:
        for item in danmakus or []:
            if isinstance(item, dict) and item.get("aweme_id"):
                eff_wid = str(item.get("aweme_id")).strip()
                break
    work_url = build_work_url(platform, eff_wid)

    header_lines: list[str] = []
    if "work_desc" in fields:
        head = _trim_text(work_desc, max(24, min(48, text_limit)))
        if head:
            header_lines.append(f"视频：{head}")
    if "work_id" in fields and eff_wid:
        header_lines.append(f"ID：{eff_wid}")
    if "monitor_meta" in fields:
        meta_line = _format_meta_line(watch_meta)
        if meta_line:
            header_lines.append(meta_line)

    structured_items: list[dict[str, Any]] = []
    item_blocks: list[str] = []
    for item in (danmakus or [])[:max_items]:
        if not isinstance(item, dict):
            continue
        point_sec = max(0, int(item.get("video_time_ms") or 0) // 1000)
        stamp = f"{point_sec // 60:02d}:{point_sec % 60:02d}"
        nick = _clean_social_text(item.get("user_nickname") or "用户") or "用户"
        text = _trim_text(item.get("text") or "", text_limit)
        likes = int(item.get("like_count") or 0)
        st = _fmt_bj_time(item.get("create_time") or 0)

        meta_bits: list[str] = []
        if "video_time" in fields:
            meta_bits.append(stamp)
        if "user_nickname" in fields:
            meta_bits.append(nick)
        if "like_count" in fields and likes > 0:
            meta_bits.append(f"赞 {_fmt_count(likes)}")
        if "send_time" in fields and st:
            meta_bits.append(st)

        meta_head = " · ".join(meta_bits)
        has_text = "danmaku_text" in fields and bool(text)
        if meta_head and has_text:
            item_blocks.append(f"▸ {meta_head}\n{text}")
        elif has_text:
            item_blocks.append(f"▸ {text}")
        elif meta_head:
            item_blocks.append(f"▸ {meta_head}")
        else:
            item_blocks.append("▸ 新弹幕")

        structured_items.append({
            "danmaku_id": str(item.get("danmaku_id") or ""),
            "aweme_id": str(item.get("aweme_id") or eff_wid),
            "video_time_ms": int(item.get("video_time_ms") or 0),
            "user_nickname": nick,
            "text": _clean_social_text(item.get("text") or "")[:300],
            "like_count": likes,
            "create_time": int(item.get("create_time") or 0),
        })

    sections: list[str] = []
    if header_lines:
        sections.append("\n".join(header_lines))
    sections.extend(item_blocks)
    if len(danmakus or []) > max_items:
        sections.append(f"… 另有 {len(danmakus) - max_items} 条未展开（共 {len(danmakus)} 条）")

    body = "\n\n".join(sections) or title
    effective_url = work_url if "work_url" in fields else ""
    webhook_extra: dict[str, Any] = {
        "watch_id": watch_meta.get("watch_id"),
        "platform": platform,
        "target_name": raw_target_name,
        "alias": str(watch_meta.get("alias") or ""),
        "group_name": str(watch_meta.get("group_name") or ""),
        "tags": list(watch_meta.get("tags") or []),
        "work_desc": _clean_social_text(work_desc or ""),
        "aweme_id": eff_wid,
        "work_url": work_url,
        "new_count": len(danmakus),
        "items": structured_items,
    }
    return title, body, effective_url, webhook_extra
