"""作品增长监控的平台指标能力表、增量/增速计算、防误报评估与历史数据裁剪。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
import math
import re
from typing import Any, Optional

from sqlalchemy import func
from sqlmodel import select

from app.db import get_session
from app.monitor_notify import (
    _clean_title_target,
    _format_meta_line,
    _trim_text,
    _with_title_prefix,
    normalize_notify_payload,
    parse_notify_payload_json,
)
from app.models import (
    AccountStatSnapshot,
    AccountWork,
    DouyinAccount,
    WorkGrowthAlertLog,
    WorkGrowthAlertState,
    WorkGrowthRule,
    WorkGrowthWatch,
    WorkMetricSnapshot,
    WorkTrackedItem,
)

SUPPORTED_PLATFORMS: tuple[str, ...] = (
    "douyin",
    "xhs",
    "rednote",
    "kuaishou",
    "shipinhao",
    "tiktok",
    "bilibili",
    "instagram",
    "twitter",
    "facebook",
    "youtube",
)

PLATFORM_LABELS: dict[str, str] = {
    "douyin": "抖音",
    "xhs": "小红书",
    "rednote": "海外小红书",
    "kuaishou": "快手",
    "shipinhao": "视频号",
    "tiktok": "TikTok",
    "bilibili": "哔哩哔哩",
    "instagram": "Instagram",
    "twitter": "Twitter (X)",
    "facebook": "Facebook",
    "youtube": "YouTube",
}

SCOPE_KINDS: tuple[str, ...] = ("account", "creator", "work")

METRIC_SPECS: tuple[dict[str, str], ...] = (
    {"key": "play_count", "label": "播放量 / 浏览量", "short": "播放", "unit": "次"},
    {"key": "like_count", "label": "点赞量", "short": "点赞", "unit": "赞"},
    {"key": "comment_count", "label": "评论数", "short": "评论", "unit": "条"},
    {"key": "collect_count", "label": "收藏数", "short": "收藏", "unit": "次"},
    {"key": "share_count", "label": "分享 / 转发数", "short": "分享", "unit": "次"},
)

METRIC_KEYS: tuple[str, ...] = tuple(item["key"] for item in METRIC_SPECS)
METRIC_LABEL_MAP: dict[str, str] = {item["key"]: item["label"] for item in METRIC_SPECS}
METRIC_SHORT_MAP: dict[str, str] = {item["key"]: item["short"] for item in METRIC_SPECS}

CONDITION_SPECS: tuple[dict[str, str], ...] = (
    {"key": "total", "label": "累计达到", "desc": "指标累计总量达到或超过设定值"},
    {"key": "window_delta", "label": "滑动窗口新增达到", "desc": "最近 N 分钟/小时内累计新增量达到设定值（不受调整采集频率影响）"},
    {"key": "rate_per_hour", "label": "每小时增速达到", "desc": "按真实时间差折算的每小时平均新增速度达到设定值（不受改频影响）"},
    {"key": "delta", "label": "单次新增达到", "desc": "相邻两次有效采集之间新增量达到设定值（跨超长断档自动跳过防误报）"},
)
CONDITION_KEYS: frozenset[str] = frozenset(item["key"] for item in CONDITION_SPECS)
CONDITION_LABEL_MAP: dict[str, str] = {item["key"]: item["label"] for item in CONDITION_SPECS}

# 视为异常/受限的作品状态关键词（与 health_probes 统一口径）
BAD_WORK_STATUS_KEYWORDS: tuple[str, ...] = (
    "违规", "删除", "下架", "不适宜", "限流", "私密", "仅自己", "审核不", "未通过", "申诉",
)
# 明确公开返回真实播放量（0 即真实 0 播）的平台
PLAY_ALWAYS_RELIABLE_PLATFORMS: frozenset[str] = frozenset({
    "bilibili", "tiktok", "kuaishou", "youtube", "twitter",
})
# 支持二期「深度补全完整指标」的 (platform, scope_kind) 映射说明
ENRICH_DETAIL_CAPS: dict[tuple[str, str], str] = {
    ("youtube", "account"): "逐条拉取视频详情补全精确点赞量与评论数（频道列表默认仅含播放量）",
    ("youtube", "creator"): "逐条拉取视频详情补全精确点赞量与评论数（频道列表默认仅含播放量）",
    ("bilibili", "creator"): "逐条拉取稿件详情补全精确点赞、收藏与转发数（UP主空间列表默认不含）",
    ("xhs", "account"): "尝试读取小红书创作平台「笔记管理」补全本账号观看数与审核状态",
}

# 平台 × 监控范围的实际指标可用性说明（前端据此灰显/提示，后端以真实接口返回值准）
# metric status: "supported" | "partial" | "unsupported"
PLATFORM_METRIC_CAPS: dict[str, dict[str, dict[str, Any]]] = {
    "douyin": {
        "account": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "抖音网页接口通常隐藏播放量；如已启用「抖音官方 CLI」或创作中心返回播放量，将自动记录播放数据，点赞/评论/收藏/分享稳定可用。",
        },
        "creator": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "抖音公开主页接口不暴露真实播放量，建议重点设置点赞、评论或收藏预警。",
        },
        "work": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "抖音单作品详情稳定返回点赞/评论/收藏/分享；若作品属于当前已启用官方 CLI 的本账号，可同步获取播放量。",
        },
    },
    "xhs": {
        "account": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "can_enrich": True,
            "enrich_note": "开启「深度补全」后将通过创作中心笔记管理补全本账号观看数与审核状态",
            "note": "小红书公开主页不暴露播放量；开启「深度补全」后可尝试从创作平台补全本账号观看数与审核状态，点赞/评论/收藏/分享稳定可用。",
        },
        "creator": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "partial",
            "collect_count": "partial",
            "share_count": "partial",
            "note": "小红书主页列表稳定提供点赞量（部分大数字可能为近似值）；不提供公开播放量。",
        },
        "work": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "小红书单笔记详情可获取点赞、评论、收藏与分享，不含播放量；链接需含有效 xsec_token 或已登录账号。",
        },
    },
    "rednote": {
        "account": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "海外小红书本账号创作中心接口可返回观看/互动数据（部分笔记以实际返回为准）。",
        },
        "creator": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "partial",
            "collect_count": "partial",
            "share_count": "partial",
            "note": "海外小红书主页公开列表稳定返回点赞数，无公开播放量。",
        },
        "work": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "海外小红书单笔记详情返回点赞、评论、收藏与分享。",
        },
    },
    "kuaishou": {
        "account": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "supported",
            "note": "快手作品同时返回播放量、点赞、评论与分享（大数字可能为“万”级近似值）。",
        },
        "creator": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "supported",
            "note": "快手主页作品支持播放量与点赞量监控（部分大数值按平台展示口径可能为近似值）。",
        },
        "work": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "partial",
            "note": "快手单作品链接支持播放量与点赞量采集。",
        },
    },
    "shipinhao": {
        "account": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "视频号本账号通过视频号助手可稳定获取播放/阅读量（readCount）、点赞、评论、收藏与转发。",
        },
        "creator": {
            "play_count": "unsupported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "partial",
            "share_count": "partial",
            "note": "监控他人视频号主页需已连接本机微信视频号通道；公开侧主要返回点赞、评论与收藏，不保证播放量。",
        },
        "work": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "partial",
            "share_count": "partial",
            "note": "视频号单作品需连接本机微信通道，或属于已登录本账号作品（本账号含播放量）。",
        },
    },
    "tiktok": {
        "account": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "TikTok 完整返回播放量、点赞、评论、收藏与转发 5 项精确指标。",
        },
        "creator": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "TikTok 创作者主页完整返回播放量、点赞、评论、收藏与转发。",
        },
        "work": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "partial",
            "share_count": "partial",
            "note": "TikTok 单条作品链接支持播放量与点赞量监控。",
        },
    },
    "bilibili": {
        "account": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "哔哩哔哩创作中心稿件列表完整返回精确播放量、点赞、评论、收藏与分享。",
        },
        "creator": {
            "play_count": "supported",
            "like_count": "partial",
            "comment_count": "supported",
            "collect_count": "partial",
            "share_count": "partial",
            "can_enrich": True,
            "enrich_note": "开启「深度补全」后将逐条读取稿件详情补全精确点赞、收藏与转发数",
            "note": "B 站 UP 主空间列表稳定返回精确播放量与评论数；开启「深度补全」可补齐最近作品的点赞、收藏与转发。",
        },
        "work": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "B 站单视频详情（BV/av）完整返回精确播放、点赞、评论、收藏与转发。",
        },
    },
    "instagram": {
        "account": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "note": "Instagram 视频/Reels 同时返回播放量与点赞量，纯图文帖无播放量。",
        },
        "creator": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "note": "Instagram 主页视频/Reels 返回播放量与点赞量，图文帖仅返回点赞与评论。",
        },
        "work": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "note": "Instagram 单帖/Reels 详情：视频/Reels 含播放与点赞，图文帖仅含点赞与评论。",
        },
    },
    "twitter": {
        "account": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "X (Twitter) 播放量口径为推文曝光量（views.count），同时返回点赞、回复、书签与转推。",
        },
        "creator": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "X (Twitter) 主页推文包含曝光量、点赞、回复、书签与转推。",
        },
        "work": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "supported",
            "share_count": "supported",
            "note": "X (Twitter) 单条推文完整返回曝光量与点赞等互动数据。",
        },
    },
    "facebook": {
        "account": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "supported",
            "note": "Facebook 视频/Reels 返回播放量与点赞/评论/分享，图文帖无播放量。",
        },
        "creator": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "supported",
            "note": "Facebook 主页/公共主页视频贴支持播放与点赞监控，普通文字/图文帖仅含互动指标。",
        },
        "work": {
            "play_count": "partial",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "supported",
            "note": "Facebook 单帖详情支持点赞/评论/分享，视频或 Reels 同步提取播放量。",
        },
    },
    "youtube": {
        "account": {
            "play_count": "supported",
            "like_count": "partial",
            "comment_count": "partial",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "can_enrich": True,
            "enrich_note": "开启「深度补全」后将逐条拉取视频详情补全精确点赞量与评论数",
            "note": "YouTube 频道列表稳定返回观看量；开启「深度补全」即可自动补全最近视频的精确点赞量与评论数。",
        },
        "creator": {
            "play_count": "supported",
            "like_count": "partial",
            "comment_count": "partial",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "can_enrich": True,
            "enrich_note": "开启「深度补全」后将逐条拉取视频详情补全精确点赞量与评论数",
            "note": "YouTube 频道列表默认仅含播放量；开启「深度补全」后可同时采集最近视频的精确点赞量与评论数。",
        },
        "work": {
            "play_count": "supported",
            "like_count": "supported",
            "comment_count": "supported",
            "collect_count": "unsupported",
            "share_count": "unsupported",
            "note": "YouTube 单条视频 / Shorts 链接详情同时返回观看量与点赞量。",
        },
    },
}

_APPROX_RE = re.compile(r"(万|亿|[kKmMbBwW]\+?$|\+$)")
_NUM_UNIT_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(亿|万|[kKmMbBwW])?")

# 异常归零熔断阈值：若上一次有效值 >= 该值，而本次突然返回 0，视为接口局部脱敏/降级，避免污染基线造成虚假暴涨
ANOMALOUS_ZERO_DROP_FLOOR = 50
# 相邻有效采样超过此倍数间隔（且 >= 4 小时），视为停机/暂停断档，跳过“单次新增”预警防误报
GAP_BREAK_MULTIPLIER = 3
GAP_BREAK_MIN_SECONDS = 14400
# 增速计算最小真实间隔，避免短时间连点手动刷新产生畸高每小时增速
MIN_RATE_INTERVAL_SECONDS = 15
# 自动清理保留策略
SNAPSHOT_RETENTION_DAYS = 90
ALERT_LOG_MAX_ROWS = 2000


@dataclass
class GrowthSample:
    """跨平台归一化后的单条作品实时采集样本。

    指标字段严格遵守：
    - ``None``：该平台或本次接口未提供该指标（不参与计算、不覆盖为 0）
    - ``int >= 0``：平台明确返回的有效非负数值
    """
    item_id: str
    title: str = ""
    author_name: str = ""
    cover_url: str = ""
    source_url: str = ""
    media_type: str = "video"
    publish_time: int = 0
    play_count: Optional[int] = None
    like_count: Optional[int] = None
    comment_count: Optional[int] = None
    collect_count: Optional[int] = None
    share_count: Optional[int] = None
    work_status: str = ""
    detail_enriched: bool = False
    approx_metrics: dict[str, bool] = field(default_factory=dict)
    source: str = ""


def parse_optional_metric(raw: Any) -> tuple[Optional[int], bool]:
    """解析原始指标值，返回 ``(value_or_none, is_approx)``。

    - ``None`` / 空字符串 / ``-`` / ``--`` / 非法文本 -> ``(None, False)``
    - 整数 / 浮点数 -> ``(max(0, int(val)), False)``
    - 含 ``万`` / ``亿`` / ``K`` / ``M`` / ``w`` 等缩放后缀 -> ``(value, True)``
    """
    if raw is None or isinstance(raw, bool):
        return None, False
    if isinstance(raw, int):
        return (raw if raw >= 0 else None), False
    if isinstance(raw, float):
        if not math.isfinite(raw) or raw < 0:
            return None, False
        return int(round(raw)), False
    text = str(raw).strip()
    if not text or text in {"-", "--", "—", "N/A", "null", "None", "隐藏", "已隐藏"}:
        return None, False
    cleaned = text.replace(",", "").replace(" ", "").replace("次播放", "").replace("次观看", "").replace("views", "").replace("view", "").strip()
    if not cleaned:
        return None, False
    is_approx = bool(_APPROX_RE.search(cleaned))
    match = _NUM_UNIT_RE.search(cleaned)
    if not match:
        return None, False
    try:
        num = float(match.group(1))
    except (TypeError, ValueError):
        return None, False
    unit = (match.group(2) or "").lower()
    mul = 1.0
    if unit in {"w", "万"}:
        mul = 10_000.0
        is_approx = True
    elif unit == "亿":
        mul = 100_000_000.0
        is_approx = True
    elif unit == "k":
        mul = 1_000.0
        is_approx = True
    elif unit == "m":
        mul = 1_000_000.0
        is_approx = True
    elif unit == "b":
        mul = 1_000_000_000.0
        is_approx = True
    val = int(round(num * mul))
    return (val if val >= 0 else None), is_approx


def format_count_zh(value: int | float | None) -> str:
    if value is None:
        return "—"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(num):
        return "—"
    sign = "-" if num < 0 else ""
    abs_n = abs(num)
    if abs_n >= 100_000_000:
        return f"{sign}{abs_n / 100_000_000:.2f}亿"
    if abs_n >= 10_000:
        return f"{sign}{abs_n / 10_000:.2f}万"
    if abs_n == int(abs_n):
        return f"{sign}{int(abs_n):,}"
    return f"{sign}{abs_n:,.1f}"


def format_window_zh(minutes: int) -> str:
    mins = max(1, int(minutes or 60))
    if mins % 1440 == 0:
        return f"{mins // 1440} 天"
    if mins % 60 == 0:
        return f"{mins // 60} 小时"
    return f"{mins} 分钟"


def describe_rule(
    metric: str,
    condition_type: str,
    threshold: float,
    name: str = "",
    *,
    window_minutes: int = 60,
) -> str:
    custom = (name or "").strip()
    if custom:
        return custom
    m_label = METRIC_SHORT_MAP.get(metric, metric)
    c_label = CONDITION_LABEL_MAP.get(condition_type, condition_type)
    th_text = format_count_zh(threshold)
    if condition_type == "rate_per_hour":
        return f"{m_label}{c_label} {th_text}/小时"
    if condition_type == "window_delta":
        return f"近 {format_window_zh(window_minutes)}{m_label}新增 ≥ {th_text}"
    return f"{m_label}{c_label} {th_text}"


def filter_samples_by_scope(
    samples: list[GrowthSample],
    *,
    scope_kind: str,
    recent_works: int,
    recent_days: int,
    now_ts: int | None = None,
) -> list[GrowthSample]:
    """按监控范围（最近天数、最新作品数量）去重并过滤样本。"""
    dedup: dict[str, GrowthSample] = {}
    for sample in samples:
        iid = str(sample.item_id or "").strip()
        if not iid:
            continue
        if iid not in dedup:
            dedup[iid] = sample
        else:
            # 若重复出现，合并非空指标
            cur = dedup[iid]
            for mk in METRIC_KEYS:
                if getattr(cur, mk) is None and getattr(sample, mk) is not None:
                    setattr(cur, mk, getattr(sample, mk))
                    if sample.approx_metrics.get(mk):
                        cur.approx_metrics[mk] = True
            if not cur.title and sample.title:
                cur.title = sample.title
            if not cur.cover_url and sample.cover_url:
                cur.cover_url = sample.cover_url
            if not cur.source_url and sample.source_url:
                cur.source_url = sample.source_url
            if not cur.publish_time and sample.publish_time:
                cur.publish_time = sample.publish_time
            if not cur.work_status and sample.work_status:
                cur.work_status = sample.work_status
            if sample.detail_enriched:
                cur.detail_enriched = True

    items = list(dedup.values())
    if scope_kind == "work":
        return items[:1]

    ref_ts = int(now_ts if now_ts is not None else datetime.utcnow().timestamp())
    if recent_days and recent_days > 0:
        cutoff = ref_ts - int(recent_days) * 86400
        # 若某平台条目缺失 publish_time（为 0），不误丢，仅过滤明确早于 cutoff 的作品
        items = [it for it in items if not it.publish_time or int(it.publish_time) >= cutoff]

    # 按发布时间倒序（缺失时间保留原序）
    if any(it.publish_time for it in items):
        items.sort(key=lambda it: int(it.publish_time or 0), reverse=True)

    cap = int(recent_works or 0)
    if cap > 0:
        items = items[: min(cap, 100)]
    else:
        items = items[:100]
    return items


def _metric_delta_attr(metric: str) -> str:
    return metric.replace("_count", "_delta")


def _metric_rate_attr(metric: str) -> str:
    return metric.replace("_count", "_rate_per_hour")


def _is_placeholder_watch_title(title: str | None, target_id_ref: str | None) -> bool:
    """判断任务标题是否仍为系统默认占位值（避免覆盖用户自定义标题）。"""
    cur_title = str(title or "").strip()
    if not cur_title:
        return True
    ref_id = str(target_id_ref or "").strip()
    if not ref_id:
        return False
    return (
        cur_title == ref_id
        or cur_title.endswith(f" {ref_id}")
        or (len(ref_id) >= 8 and cur_title.endswith(f" {ref_id[:12]}"))
    )


def evaluate_and_persist_samples(
    watch_id: int,
    samples: list[GrowthSample],
    *,
    now: datetime | None = None,
    source: str = "",
) -> dict[str, Any]:
    """落库有效快照、计算真实间隔增量/增速并评估预警规则。

    仅应在**采集成功且拿到有效样本**时调用；采集失败严禁调用本函数，以免写入虚假 0 值或破坏基线。
    返回 ``{saved, tracked, baseline_items, alerts, watch_snapshot}``。
    """
    now = now or datetime.utcnow()
    triggered_alerts: list[dict[str, Any]] = []
    saved_count = 0
    baseline_items = 0

    with get_session() as s:
        watch = s.get(WorkGrowthWatch, watch_id)
        if not watch:
            return {"ok": False, "error": "监控任务不存在", "saved": 0, "alerts": []}

        filtered = filter_samples_by_scope(
            samples,
            scope_kind=watch.scope_kind,
            recent_works=watch.recent_works,
            recent_days=watch.recent_days,
            now_ts=int(now.timestamp()),
        )
        rules = list(
            s.exec(
                select(WorkGrowthRule)
                .where(WorkGrowthRule.watch_id == watch_id, WorkGrowthRule.enabled == True)  # noqa: E712
                .order_by(WorkGrowthRule.id.asc())
            ).all()
        )
        existing_tracked = {
            row.item_id: row
            for row in s.exec(
                select(WorkTrackedItem).where(WorkTrackedItem.watch_id == watch_id)
            ).all()
        }
        existing_states = {
            (st.item_id, st.rule_id): st
            for st in s.exec(
                select(WorkGrowthAlertState).where(WorkGrowthAlertState.watch_id == watch_id)
            ).all()
        }

        seen_ids: set[str] = set()
        gap_threshold = max(
            int(watch.interval_seconds or 1800) * GAP_BREAK_MULTIPLIER,
            GAP_BREAK_MIN_SECONDS,
        )
        repeat_cooldown = max(0, int(watch.repeat_interval_seconds or 0))
        now_ts = int(now.timestamp())
        # 本批是否具备可靠播放量口径（避免对 Web 抖音 / 无阅读数的平台误报 0 播）
        batch_play_reliable = (
            watch.platform in PLAY_ALWAYS_RELIABLE_PLATFORMS
            or any(
                (sample.play_count is not None and int(sample.play_count) > 0)
                for sample in filtered
            )
            or any(
                (t.play_count is not None and int(t.play_count) > 0)
                for t in existing_tracked.values()
            )
        )
        zero_play_hours = max(0.5, float(getattr(watch, "zero_play_hours", 6.0) or 6.0))
        health_alert_on = bool(getattr(watch, "health_alert_enabled", False))
        # 本账号模式同步回写 AccountWork 的暂存清单
        own_work_sync_rows: list[tuple[WorkTrackedItem, GrowthSample]] = []

        for sample in filtered:
            iid = str(sample.item_id or "").strip()
            if not iid:
                continue
            seen_ids.add(iid)

            prev_snap = s.exec(
                select(WorkMetricSnapshot)
                .where(
                    WorkMetricSnapshot.watch_id == watch_id,
                    WorkMetricSnapshot.item_id == iid,
                )
                .order_by(WorkMetricSnapshot.captured_at.desc(), WorkMetricSnapshot.id.desc())
                .limit(1)
            ).first()

            is_baseline = prev_snap is None
            if is_baseline:
                baseline_items += 1
                interval_seconds = 0
                is_gap_break = False
            else:
                interval_seconds = max(0, int((now - prev_snap.captured_at).total_seconds()))
                is_gap_break = interval_seconds > gap_threshold

            # 1) 清洗指标 + 反常归零熔断保护
            cleaned_vals: dict[str, Optional[int]] = {}
            approx_map: dict[str, bool] = {}
            has_any_metric = False
            for mk in METRIC_KEYS:
                cur_val = getattr(sample, mk, None)
                if cur_val is not None:
                    cur_val = max(0, int(cur_val))
                    prev_val = getattr(prev_snap, mk, None) if prev_snap is not None else None
                    if (
                        prev_val is not None
                        and prev_val >= ANOMALOUS_ZERO_DROP_FLOOR
                        and cur_val == 0
                    ):
                        # 疑似接口局部字段脱敏或临时风控降级，本轮标记缺失，防止下次恢复后产生假暴涨
                        cur_val = None
                cleaned_vals[mk] = cur_val
                if cur_val is not None:
                    has_any_metric = True
                    if sample.approx_metrics.get(mk):
                        approx_map[mk] = True

            # 如果一条作品连一个可用数值指标都没拿到（例如残缺卡片），跳过写快照以防脏数据
            if not has_any_metric:
                continue

            # 2) 计算真实增量与每小时增速
            deltas: dict[str, Optional[int]] = {}
            rates: dict[str, Optional[float]] = {}
            hours = interval_seconds / 3600.0 if interval_seconds >= MIN_RATE_INTERVAL_SECONDS else 0.0
            for mk in METRIC_KEYS:
                cur_val = cleaned_vals[mk]
                prev_val = getattr(prev_snap, mk, None) if prev_snap is not None else None
                if is_baseline or cur_val is None or prev_val is None:
                    deltas[mk] = None
                    rates[mk] = None
                else:
                    delta_v = int(cur_val - prev_val)
                    deltas[mk] = delta_v
                    rates[mk] = round(delta_v / hours, 2) if hours > 0 else None

            # 3) 写入时序快照
            snap = WorkMetricSnapshot(
                watch_id=watch_id,
                platform=watch.platform,
                item_id=iid,
                play_count=cleaned_vals["play_count"],
                like_count=cleaned_vals["like_count"],
                comment_count=cleaned_vals["comment_count"],
                collect_count=cleaned_vals["collect_count"],
                share_count=cleaned_vals["share_count"],
                play_delta=deltas["play_count"],
                like_delta=deltas["like_count"],
                comment_delta=deltas["comment_count"],
                collect_delta=deltas["collect_count"],
                share_delta=deltas["share_count"],
                play_rate_per_hour=rates["play_count"],
                like_rate_per_hour=rates["like_count"],
                comment_rate_per_hour=rates["comment_count"],
                collect_rate_per_hour=rates["collect_count"],
                share_rate_per_hour=rates["share_count"],
                interval_seconds=interval_seconds,
                is_baseline=is_baseline,
                is_gap_break=is_gap_break,
                is_approx=bool(approx_map),
                source=(sample.source or source or "")[:32],
                captured_at=now,
            )
            s.add(snap)
            saved_count += 1

            # 4) 更新追踪作品档案
            tracked = existing_tracked.get(iid)
            if tracked is None:
                tracked = WorkTrackedItem(
                    watch_id=watch_id,
                    platform=watch.platform,
                    item_id=iid,
                    first_captured_at=now,
                )
                existing_tracked[iid] = tracked
            if sample.title:
                tracked.title = sample.title[:300]
            if sample.author_name:
                tracked.author_name = sample.author_name[:120]
            if sample.cover_url:
                tracked.cover_url = sample.cover_url[:1000]
            if sample.source_url:
                tracked.source_url = sample.source_url[:1000]
            if sample.media_type:
                tracked.media_type = sample.media_type[:20]
            if sample.publish_time:
                tracked.publish_time = int(sample.publish_time)
            # 仅更新本轮明确返回的非空指标，不把临时缺失覆盖为 None 丢掉历史展示（但快照仍严格记录 None）
            for mk in METRIC_KEYS:
                if cleaned_vals[mk] is not None:
                    setattr(tracked, mk, cleaned_vals[mk])
                setattr(tracked, _metric_delta_attr(mk), deltas[mk])
                setattr(tracked, _metric_rate_attr(mk), rates[mk])
            tracked.last_interval_seconds = interval_seconds
            tracked.last_gap_break = is_gap_break
            tracked.metrics_approx_json = json.dumps(approx_map, ensure_ascii=False)
            if sample.work_status:
                tracked.work_status = str(sample.work_status).strip()[:120]
            if sample.detail_enriched:
                tracked.detail_enriched = True
            tracked.snapshot_count = int(tracked.snapshot_count or 0) + 1
            tracked.last_captured_at = now
            tracked.active_in_scope = True
            s.add(tracked)
            if watch.scope_kind == "account" and watch.account_id:
                own_work_sync_rows.append((tracked, sample))

            # 自动回填占位任务标题（单作品回填作品标题；创作者主页回填真实博主昵称，不覆盖用户自定义名称）
            if _is_placeholder_watch_title(watch.title, watch.target_id_ref):
                if watch.scope_kind == "work" and sample.title and sample.title.strip():
                    watch.title = sample.title.strip()[:160]
                elif watch.scope_kind == "creator" and sample.author_name and sample.author_name.strip():
                    watch.title = sample.author_name.strip()[:160]
            if watch.scope_kind == "work" and sample.cover_url and not watch.avatar:
                watch.avatar = sample.cover_url[:1000]

            # 4.5) 二期：统一作品健康与持续 0 播限流预警（与旧 work_health 收口）
            if health_alert_on:
                work_title_h = (tracked.title or sample.title or iid)[:160]
                work_url_h = (tracked.source_url or sample.source_url or watch.target_url or "")[:1000]
                st_text = str(tracked.work_status or "").strip()
                if (
                    st_text
                    and any(kw in st_text for kw in BAD_WORK_STATUS_KEYWORDS)
                    and tracked.status_alerted != st_text
                ):
                    tracked.status_alerted = st_text
                    s.add(tracked)
                    r_label_h = f"作品状态异常（{st_text[:28]}）"
                    log_h = WorkGrowthAlertLog(
                        watch_id=watch_id,
                        rule_id=None,
                        platform=watch.platform,
                        item_id=iid,
                        work_title=work_title_h,
                        work_url=work_url_h,
                        rule_label=r_label_h,
                        metric="play_count",
                        condition_type="work_status",
                        threshold=0.0,
                        current_value=cleaned_vals.get("play_count"),
                        delta_value=None,
                        rate_per_hour=None,
                        notify_sent=False,
                        notify_detail="未开启通知" if not watch.notify_enabled else "待发送",
                        created_at=now,
                    )
                    s.add(log_h)
                    s.flush()
                    triggered_alerts.append({
                        "alert_log_id": log_h.id,
                        "watch_id": watch_id,
                        "rule_id": None,
                        "platform": watch.platform,
                        "item_id": iid,
                        "work_title": work_title_h,
                        "work_url": work_url_h,
                        "rule_label": r_label_h,
                        "metric": "play_count",
                        "metric_label": "播放",
                        "condition_type": "work_status",
                        "threshold": 0.0,
                        "current_value": cleaned_vals.get("play_count"),
                        "delta_value": None,
                        "rate_per_hour": None,
                        "interval_seconds": interval_seconds,
                        "is_approx": False,
                    })

                if (
                    batch_play_reliable
                    and tracked.publish_time
                    and cleaned_vals.get("play_count") == 0
                    and not tracked.zero_play_alerted
                ):
                    age_h = (now_ts - int(tracked.publish_time)) / 3600.0
                    if age_h >= zero_play_hours:
                        tracked.zero_play_alerted = True
                        s.add(tracked)
                        r_label_z = f"持续 0 播限流告警（已发布 {age_h:.1f} 小时）"
                        log_z = WorkGrowthAlertLog(
                            watch_id=watch_id,
                            rule_id=None,
                            platform=watch.platform,
                            item_id=iid,
                            work_title=work_title_h,
                            work_url=work_url_h,
                            rule_label=r_label_z,
                            metric="play_count",
                            condition_type="zero_play",
                            threshold=zero_play_hours,
                            current_value=0,
                            delta_value=0,
                            rate_per_hour=0.0,
                            notify_sent=False,
                            notify_detail="未开启通知" if not watch.notify_enabled else "待发送",
                            created_at=now,
                        )
                        s.add(log_z)
                        s.flush()
                        triggered_alerts.append({
                            "alert_log_id": log_z.id,
                            "watch_id": watch_id,
                            "rule_id": None,
                            "platform": watch.platform,
                            "item_id": iid,
                            "work_title": work_title_h,
                            "work_url": work_url_h,
                            "rule_label": r_label_z,
                            "metric": "play_count",
                            "metric_label": "播放",
                            "condition_type": "zero_play",
                            "threshold": zero_play_hours,
                            "current_value": 0,
                            "delta_value": 0,
                            "rate_per_hour": 0.0,
                            "interval_seconds": interval_seconds,
                            "is_approx": False,
                        })

            # 5) 评估全部启用规则
            for rule in rules:
                if rule.id is None:
                    continue
                mk = rule.metric
                if mk not in METRIC_KEYS:
                    continue
                cur_val = cleaned_vals.get(mk)
                delta_val = deltas.get(mk)
                rate_val = rates.get(mk)
                threshold = float(rule.threshold or 0.0)
                if threshold <= 0:
                    continue

                state = existing_states.get((iid, rule.id))
                if state is None:
                    state = WorkGrowthAlertState(
                        watch_id=watch_id,
                        item_id=iid,
                        rule_id=rule.id,
                    )
                    existing_states[(iid, rule.id)] = state

                hit = False
                observed_value: Optional[float] = None
                effective_delta_for_log = delta_val
                if rule.condition_type == "total":
                    if cur_val is None:
                        continue
                    observed_value = float(cur_val)
                    if cur_val >= threshold:
                        if is_baseline and not watch.alert_on_baseline:
                            # 老爆款首采建基线即已超阈：静默标记一次性里程碑已过，避免第 2 次采样误炸
                            if rule.once_per_work and not state.completed_once:
                                state.completed_once = True
                                state.last_value = observed_value
                                s.add(state)
                            continue
                        if rule.once_per_work and state.completed_once:
                            continue
                        hit = True
                elif rule.condition_type == "delta":
                    if is_baseline or is_gap_break or delta_val is None or delta_val <= 0:
                        continue
                    observed_value = float(delta_val)
                    if delta_val >= threshold:
                        hit = True
                elif rule.condition_type == "rate_per_hour":
                    if is_baseline or rate_val is None or rate_val <= 0 or interval_seconds < 60:
                        continue
                    observed_value = float(rate_val)
                    if rate_val >= threshold:
                        hit = True
                elif rule.condition_type == "window_delta":
                    if is_baseline or cur_val is None:
                        continue
                    win_mins = max(15, min(10080, int(getattr(rule, "window_minutes", 60) or 60)))
                    win_start = now - timedelta(minutes=win_mins)
                    # 取窗口内最早的一条历史有效快照；若窗口内仅有本条之前无点，尝试取窗口前 1.25x 内的最近锚点
                    anchor = s.exec(
                        select(WorkMetricSnapshot)
                        .where(
                            WorkMetricSnapshot.watch_id == watch_id,
                            WorkMetricSnapshot.item_id == iid,
                            WorkMetricSnapshot.captured_at >= win_start,
                            WorkMetricSnapshot.captured_at < now,
                        )
                        .order_by(WorkMetricSnapshot.captured_at.asc(), WorkMetricSnapshot.id.asc())
                        .limit(1)
                    ).first()
                    if anchor is None:
                        soft_start = now - timedelta(minutes=int(win_mins * 1.25))
                        anchor = s.exec(
                            select(WorkMetricSnapshot)
                            .where(
                                WorkMetricSnapshot.watch_id == watch_id,
                                WorkMetricSnapshot.item_id == iid,
                                WorkMetricSnapshot.captured_at >= soft_start,
                                WorkMetricSnapshot.captured_at < now,
                            )
                            .order_by(WorkMetricSnapshot.captured_at.desc(), WorkMetricSnapshot.id.desc())
                            .limit(1)
                        ).first()
                    if anchor is None:
                        continue
                    anchor_val = getattr(anchor, mk, None)
                    if anchor_val is None:
                        continue
                    win_delta = int(cur_val - int(anchor_val))
                    if win_delta <= 0:
                        continue
                    observed_value = float(win_delta)
                    effective_delta_for_log = win_delta
                    if win_delta >= threshold:
                        hit = True

                if not hit:
                    continue

                # 重复通知冷却校验
                if (
                    repeat_cooldown > 0
                    and state.last_triggered_at is not None
                    and (now - state.last_triggered_at).total_seconds() < repeat_cooldown
                ):
                    continue

                # 命中并记录状态
                state.last_triggered_at = now
                state.last_value = observed_value
                state.trigger_count = int(state.trigger_count or 0) + 1
                if rule.condition_type == "total" and rule.once_per_work:
                    state.completed_once = True
                s.add(state)

                r_label = describe_rule(
                    mk,
                    rule.condition_type,
                    threshold,
                    rule.name,
                    window_minutes=int(getattr(rule, "window_minutes", 60) or 60),
                )
                work_title = (tracked.title or sample.title or iid)[:160]
                work_url = (tracked.source_url or sample.source_url or watch.target_url or "")[:1000]
                log_row = WorkGrowthAlertLog(
                    watch_id=watch_id,
                    rule_id=rule.id,
                    platform=watch.platform,
                    item_id=iid,
                    work_title=work_title,
                    work_url=work_url,
                    rule_label=r_label,
                    metric=mk,
                    condition_type=rule.condition_type,
                    threshold=threshold,
                    current_value=cur_val,
                    delta_value=effective_delta_for_log,
                    rate_per_hour=rate_val,
                    notify_sent=False,
                    notify_detail="未开启通知" if not watch.notify_enabled else "待发送",
                    created_at=now,
                )
                s.add(log_row)
                s.flush()
                triggered_alerts.append({
                    "alert_log_id": log_row.id,
                    "watch_id": watch_id,
                    "rule_id": rule.id,
                    "platform": watch.platform,
                    "item_id": iid,
                    "work_title": work_title,
                    "work_url": work_url,
                    "rule_label": r_label,
                    "metric": mk,
                    "metric_label": METRIC_SHORT_MAP.get(mk, mk),
                    "condition_type": rule.condition_type,
                    "threshold": threshold,
                    "current_value": cur_val,
                    "delta_value": effective_delta_for_log,
                    "rate_per_hour": rate_val,
                    "interval_seconds": interval_seconds,
                    "is_approx": bool(approx_map.get(mk)),
                })

        # 将已移出当前范围的历史作品标记为非活跃（仍保留全部历史曲线与快照）
        for iid, tracked in existing_tracked.items():
            if iid not in seen_ids and tracked.active_in_scope:
                tracked.active_in_scope = False
                s.add(tracked)

        # 二期联动：本账号增长采集顺带刷新 AccountWork 与当日 AccountStatSnapshot，避免与作品健康重复抓取
        if own_work_sync_rows and watch.account_id:
            acc_id = int(watch.account_id)
            existing_aw = {
                row.item_id: row
                for row in s.exec(
                    select(AccountWork).where(AccountWork.account_id == acc_id)
                ).all()
            }
            for tracked, sample in own_work_sync_rows:
                aw_row = existing_aw.get(tracked.item_id)
                if aw_row is None:
                    aw_row = AccountWork(
                        platform=watch.platform,
                        account_id=acc_id,
                        item_id=tracked.item_id,
                        desc=tracked.title[:500],
                        media_type=tracked.media_type or "video",
                        cover_url=tracked.cover_url or "",
                        create_time=int(tracked.publish_time or 0),
                    )
                    existing_aw[tracked.item_id] = aw_row
                else:
                    if tracked.title:
                        aw_row.desc = tracked.title[:500]
                    if tracked.cover_url:
                        aw_row.cover_url = tracked.cover_url
                    if tracked.publish_time:
                        aw_row.create_time = int(tracked.publish_time)
                if tracked.play_count is not None:
                    aw_row.play_count = int(tracked.play_count)
                if tracked.like_count is not None:
                    aw_row.like_count = int(tracked.like_count)
                if tracked.comment_count is not None:
                    aw_row.comment_count = int(tracked.comment_count)
                if tracked.collect_count is not None:
                    aw_row.collect_count = int(tracked.collect_count)
                if tracked.share_count is not None:
                    aw_row.share_count = int(tracked.share_count)
                if tracked.work_status:
                    aw_row.status = tracked.work_status
                if tracked.zero_play_alerted:
                    aw_row.zero_play_alerted = True
                if tracked.status_alerted:
                    aw_row.status_alerted = tracked.status_alerted
                aw_row.fetched_at = now
                s.add(aw_row)

            # 更新当日账号快照汇总
            day_str = (now + timedelta(hours=8)).strftime("%Y-%m-%d")
            snap_day = s.exec(
                select(AccountStatSnapshot).where(
                    AccountStatSnapshot.account_id == acc_id,
                    AccountStatSnapshot.date == day_str,
                )
            ).first()
            acc_obj = s.get(DouyinAccount, acc_id)
            if snap_day is None:
                snap_day = AccountStatSnapshot(
                    platform=watch.platform,
                    account_id=acc_id,
                    date=day_str,
                )
            if acc_obj is not None:
                snap_day.follower_count = acc_obj.follower_count or snap_day.follower_count
                snap_day.aweme_count = max(acc_obj.aweme_count or 0, len(existing_aw), snap_day.aweme_count)
            snap_day.total_like = sum(int(w.like_count or 0) for w in existing_aw.values())
            snap_day.total_comment = sum(int(w.comment_count or 0) for w in existing_aw.values())
            snap_day.total_play = sum(int(w.play_count or 0) for w in existing_aw.values())
            s.add(snap_day)

        watch.tracked_work_count = len(seen_ids)
        watch.snapshot_count = int(watch.snapshot_count or 0) + saved_count
        watch.alert_count = int(watch.alert_count or 0) + len(triggered_alerts)
        watch.last_scan_at = now
        watch.last_success_at = now
        watch.last_error = ""
        watch.consecutive_failures = 0
        watch.updated_at = now
        s.add(watch)
        s.commit()

        channel_ids: list[int] = []
        try:
            parsed = json.loads(watch.notify_channel_ids_json or "[]")
            if isinstance(parsed, list):
                channel_ids = [int(x) for x in parsed if str(x).strip().isdigit() and int(x) > 0]
        except Exception:
            channel_ids = []

        try:
            watch_tags = json.loads(watch.tags or "[]")
            if not isinstance(watch_tags, list):
                watch_tags = []
        except Exception:
            watch_tags = []

        watch_snapshot = {
            "id": watch.id,
            "platform": watch.platform,
            "title": watch.alias or watch.title or watch.target_id_ref or f"任务 #{watch.id}",
            "alias": str(watch.alias or ""),
            "group_name": str(watch.group_name or ""),
            "tags": watch_tags,
            "notify_enabled": bool(watch.notify_enabled),
            "notify_channel_ids": channel_ids,
            "notify_payload": parse_notify_payload_json("growth", getattr(watch, "notify_payload_json", "{}")),
            "merge_notifications": bool(watch.merge_notifications),
        }

    return {
        "ok": True,
        "saved": saved_count,
        "tracked": len(seen_ids),
        "baseline_items": baseline_items,
        "alerts": triggered_alerts,
        "watch_snapshot": watch_snapshot,
    }


def record_growth_scan_failure(
    watch_id: int,
    error: str,
    *,
    now: datetime | None = None,
    count_failure: bool = True,
) -> None:
    """采集失败时只记录状态与错误信息，绝不写入脏快照、不触发任何预警。"""
    now = now or datetime.utcnow()
    with get_session() as s:
        watch = s.get(WorkGrowthWatch, watch_id)
        if not watch:
            return
        watch.last_scan_at = now
        watch.last_error = str(error or "采集未返回有效数据")[:400]
        if count_failure:
            watch.consecutive_failures = int(watch.consecutive_failures or 0) + 1
        watch.updated_at = now
        s.add(watch)
        s.commit()


def format_growth_alert_messages(
    watch_snapshot: dict[str, Any],
    alerts: list[dict[str, Any]],
) -> list[tuple[str, str, str, list[int]]]:
    """将命中的预警按监控配置的数据字段格式化为通知消息列表：[(title, text, url, alert_log_ids), ...]。"""
    if not alerts:
        return []
    cfg = normalize_notify_payload("growth", watch_snapshot.get("notify_payload"), strict=False)
    fields = set(cfg["fields"])
    max_items = int(cfg["max_items"])
    text_limit = int(cfg["text_limit"])
    title_prefix = str(cfg.get("title_prefix") or "")

    pf_label = PLATFORM_LABELS.get(watch_snapshot.get("platform", ""), watch_snapshot.get("platform", ""))
    pf_tag = f"[{pf_label}] " if "platform" in fields else ""
    watch_name = _trim_text(watch_snapshot.get("title") or "作品增长监控", 32) or "作品增长监控"
    merge = bool(watch_snapshot.get("merge_notifications", True))
    meta_line = _format_meta_line(watch_snapshot) if "monitor_meta" in fields else ""

    def _one_block(a: dict[str, Any]) -> str:
        cur_txt = format_count_zh(a.get("current_value"))
        approx_tag = "（约）" if a.get("is_approx") else ""
        metric_parts: list[str] = []
        if "current_value" in fields:
            metric_parts.append(f"当前 {cur_txt}{approx_tag}")
        if "delta_value" in fields and a.get("delta_value") is not None:
            dv = int(a["delta_value"])
            sign = "+" if dv >= 0 else ""
            metric_parts.append(f"本次 {sign}{format_count_zh(dv)}")
        if "rate_per_hour" in fields and a.get("rate_per_hour") is not None:
            metric_parts.append(f"增速 {format_count_zh(a['rate_per_hour'])}/小时")

        block_lines: list[str] = []
        title_s = _trim_text(a.get("work_title") or a.get("item_id") or "", text_limit) if "work_title" in fields else ""
        wid_s = str(a.get("item_id") or "").strip() if "work_id" in fields else ""
        rule_s = str(a.get("rule_label") or "").strip() if "rule_label" in fields else ""

        if title_s:
            block_lines.append(f"▸ {title_s}")
            sub_bits: list[str] = []
            if rule_s:
                sub_bits.append(f"命中 {rule_s}")
            if wid_s:
                sub_bits.append(f"ID {wid_s}")
            if sub_bits:
                block_lines.append(" · ".join(sub_bits))
        else:
            lead_bits: list[str] = []
            if wid_s:
                lead_bits.append(f"ID {wid_s}")
            if rule_s:
                lead_bits.append(f"命中 {rule_s}")
            fallback_lead = f"作品 {a.get('item_id') or ''}".strip()
            block_lines.append(f"▸ {' · '.join(lead_bits) or fallback_lead}")

        if metric_parts:
            block_lines.append(" · ".join(metric_parts))
        return "\n".join(block_lines)

    if merge and len(alerts) > 1:
        has_health = any(a.get("condition_type") in {"zero_play", "work_status"} for a in alerts)
        has_growth = any(a.get("condition_type") not in {"zero_play", "work_status"} for a in alerts)
        prefix = "⚠️📈" if (has_health and has_growth) else ("⚠️" if has_health else "📈")
        kind_title = "健康与增长预警" if (has_health and has_growth) else ("健康异常告警" if has_health else "增长预警")
        title = _with_title_prefix(f"{prefix} {pf_tag}{kind_title} · {len(alerts)} 项命中", title_prefix)
        header_lines: list[str] = []
        if "task_name" in fields:
            header_lines.append(f"任务：{watch_name}")
        if meta_line:
            header_lines.append(meta_line)
        sections: list[str] = []
        if header_lines:
            sections.append("\n".join(header_lines))
        for a in alerts[:max_items]:
            sections.append(_one_block(a))
        if len(alerts) > max_items:
            sections.append(f"… 另有 {len(alerts) - max_items} 项未展开（共 {len(alerts)} 项）")
        first_url = (
            next((str(a.get("work_url") or "") for a in alerts if a.get("work_url")), "")
            if "work_url" in fields else ""
        )
        ids = [int(a["alert_log_id"]) for a in alerts if a.get("alert_log_id")]
        return [(title, "\n\n".join(sections) or title, first_url, ids)]

    out: list[tuple[str, str, str, list[int]]] = []
    for a in alerts:
        work_t = _clean_title_target(a.get("work_title") or a.get("item_id") or "", max_len=min(22, text_limit))
        is_health = a.get("condition_type") in {"zero_play", "work_status"}
        icon_p = "⚠️" if is_health else "📈"
        title_tail = f"{a.get('rule_label')} · {work_t}" if work_t else str(a.get("rule_label") or "作品增长预警")
        title = _with_title_prefix(f"{icon_p} {pf_tag}{title_tail}", title_prefix)
        cur_txt = format_count_zh(a.get("current_value"))
        approx_tag = "（平台近似值）" if a.get("is_approx") else ""
        header_lines = []
        if "task_name" in fields:
            header_lines.append(f"任务：{watch_name}")
        if meta_line:
            header_lines.append(meta_line)
        if "work_title" in fields:
            header_lines.append(f"作品：{_trim_text(a.get('work_title') or a.get('item_id'), min(48, text_limit))}")
        if "work_id" in fields and a.get("item_id"):
            header_lines.append(f"ID：{a.get('item_id')}")
        if "rule_label" in fields:
            header_lines.append(f"规则：{a.get('rule_label')}")

        metric_lines: list[str] = []
        if "current_value" in fields:
            metric_lines.append(f"当前{a.get('metric_label')}：{cur_txt}{approx_tag}")
        if "delta_value" in fields and a.get("delta_value") is not None:
            dv = int(a["delta_value"])
            sign = "+" if dv >= 0 else ""
            mins = max(1, round(int(a.get("interval_seconds") or 0) / 60))
            metric_lines.append(f"本次新增：{sign}{format_count_zh(dv)}（约 {mins} 分钟）")
        if "rate_per_hour" in fields and a.get("rate_per_hour") is not None:
            metric_lines.append(f"当前增速：{format_count_zh(a['rate_per_hour'])} / 小时")

        sections = []
        if header_lines:
            sections.append("\n".join(header_lines))
        if metric_lines:
            sections.append("\n".join(metric_lines))
        url = str(a.get("work_url") or "") if "work_url" in fields else ""
        ids = [int(a["alert_log_id"])] if a.get("alert_log_id") else []
        out.append((title, "\n\n".join(sections) or title, url, ids))
    return out


def update_alert_log_delivery(alert_log_ids: list[int], *, sent: bool, detail: str) -> None:
    if not alert_log_ids:
        return
    with get_session() as s:
        for lid in alert_log_ids:
            row = s.get(WorkGrowthAlertLog, lid)
            if row is not None:
                row.notify_sent = bool(sent)
                row.notify_detail = str(detail or "")[:300]
                s.add(row)
        s.commit()


def prune_old_growth_data(*, now: datetime | None = None, retention_days: int = SNAPSHOT_RETENTION_DAYS) -> int:
    """每日清理超期历史快照与溢出预警日志，防止本地 SQLite 无限膨胀。

    每个 ``(watch_id, item_id)`` 至少保留最新 1 条快照作为有效基线，绝不破坏增量计算。
    """
    now = now or datetime.utcnow()
    cutoff = now - timedelta(days=max(7, int(retention_days or SNAPSHOT_RETENTION_DAYS)))
    removed = 0
    with get_session() as s:
        latest_sub = s.exec(
            select(
                WorkMetricSnapshot.watch_id,
                WorkMetricSnapshot.item_id,
                func.max(WorkMetricSnapshot.id).label("max_id"),
            )
            .group_by(WorkMetricSnapshot.watch_id, WorkMetricSnapshot.item_id)
        ).all()
        protected_ids = {int(row[2]) for row in latest_sub if row[2] is not None}
        stale_ids = list(
            s.exec(
                select(WorkMetricSnapshot.id)
                .where(WorkMetricSnapshot.captured_at < cutoff)
                .limit(2000)
            ).all()
        )
        for sid in stale_ids:
            if sid in protected_ids:
                continue
            row = s.get(WorkMetricSnapshot, sid)
            if row is not None:
                s.delete(row)
                removed += 1

        overflow_logs = list(
            s.exec(
                select(WorkGrowthAlertLog.id)
                .order_by(WorkGrowthAlertLog.id.desc())
                .offset(ALERT_LOG_MAX_ROWS)
                .limit(500)
            ).all()
        )
        for lid in overflow_logs:
            row = s.get(WorkGrowthAlertLog, lid)
            if row is not None:
                s.delete(row)
                removed += 1
        if removed:
            s.commit()
    return removed
