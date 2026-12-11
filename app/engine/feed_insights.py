"""首页个性化推荐流「选题洞察 / 多账号画像对比 / 黑马识别」纯本地零风控分析引擎。

仅基于已入库的 FeedWork、FeedDiscovery、DouyinAccount、MatrixGroup、WorkGrowthWatch 计算，
不发起任何外部平台网络请求，零额外账号风控开销。
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
import math
import re
import time
from typing import Any

from sqlmodel import select

from app.db import get_session
from app.engine.feed_fetch import FEED_PLATFORM_SPECS
from app.models import (
    DouyinAccount,
    FeedDiscovery,
    FeedWork,
    MatrixGroup,
    WorkGrowthWatch,
)
from app.services import thumb_cache
from app.scheduling import utc_iso

_HASHTAG_RE = re.compile(
    r"#([^\s#@\[\]【】()（）,，。!！?？;；、\"'“”‘’|/\\]{2,24})"
)
_BRACKET_TERM_RE = re.compile(r"[《【「]([^《》【】「」\n]{2,14})[》】」]")
_LATIN_WORD_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9._+-]{1,20})\b")
_CJK_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]{2,12}")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_MENTION_RE = re.compile(r"@[^\s#@,，。!！?？;；]+")

_STOPWORDS: frozenset[str] = frozenset({
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那", "和", "与", "或",
    "就", "都", "也", "还", "很", "太", "真", "好", "多", "大", "小", "来", "去", "到", "上", "下",
    "我们", "你们", "他们", "大家", "自己", "这个", "那个", "一个", "一些", "什么", "怎么", "为什么",
    "今天", "昨天", "明天", "现在", "时候", "时间", "地方", "东西", "事情", "问题", "方法", "感觉",
    "真的", "其实", "就是", "还是", "但是", "因为", "所以", "如果", "可以", "应该", "需要", "已经",
    "没有", "不是", "不会", "不能", "不要", "知道", "觉得", "看到", "发现", "分享", "推荐", "日常",
    "生活", "记录", "视频", "抖音", "小红书", "快手", "视频号", "哔哩哔哩", "关注", "点赞", "收藏",
    "评论", "转发", "一起", "一下", "非常", "特别", "完全", "直接", "开始", "最后", "结果", "居然",
    "竟然", "没想到", "原来", "竟然", "终于", "必须", "一定", "绝对", "可能", "大概", "差不多",
    "有人", "很多人", "所有人", "每个人", "到底", "究竟", "如何", "怎样", "哪些", "哪里", "多少",
    "http", "https", "www", "com", "cn", "net", "org", "douyin", "xhs", "tiktok", "video", "shorts",
    "reels", "fyp", "foryou", "viral", "trending", "the", "and", "for", "with", "this", "that", "from",
    "your", "you", "are", "was", "have", "not", "but", "all", "can", "just", "how", "what", "why",
})


def _clean_hashtag(raw: str) -> str:
    term = str(raw or "").strip().strip(".,!?;:，。！？；：·~-_")
    if len(term) < 2 or len(term) > 24:
        return ""
    if term.isdigit():
        return ""
    if term.lower() in _STOPWORDS:
        return ""
    return term


def extract_hashtags(text: str) -> list[str]:
    if not text:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for m in _HASHTAG_RE.finditer(text):
        cleaned = _clean_hashtag(m.group(1))
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def extract_keywords(text: str, *, exclude_lower: set[str] | None = None) -> list[str]:
    """从标题正文提取非标签高信号关键词（含英文专业词、书名号/方括号短语及高信息量中文词块）。"""
    if not text:
        return []
    excl = exclude_lower or set()
    seen: set[str] = set()
    out: list[str] = []

    def _add(term: str) -> None:
        t = str(term or "").strip().strip(".,!?;:，。！？；：·~-_")
        if len(t) < 2 or len(t) > 18:
            return
        if t.isdigit():
            return
        low = t.lower()
        if low in _STOPWORDS or low in excl or low in seen:
            return
        seen.add(low)
        out.append(t)

    # 先剥离 URL、@提及 与 #话题
    body = _URL_RE.sub(" ", text)
    body = _HASHTAG_RE.sub(" ", body)
    body = _MENTION_RE.sub(" ", body)

    # 1. 书名号 / 方括号主题短语（如《给你机会了》、【AI实测】）
    for m in _BRACKET_TERM_RE.finditer(body):
        phrase = m.group(1).strip()
        if 2 <= len(phrase) <= 10:
            _add(phrase)

    # 2. 英文/科技/模型/品牌词（如 OpenCode, Qoder, GPT, AI, iPhone）
    for m in _LATIN_WORD_RE.finditer(body):
        w = m.group(1)
        if len(w) >= 2 and not w.isdigit():
            _add(w)

    # 3. 简洁自包含中文词块（仅保留 2~5 字独立短语，避免对长句硬截断产生残词）
    for m in _CJK_CHUNK_RE.finditer(body):
        chunk = m.group(0).strip("的了是在我你他她它这那就都也还很太真好来去到上下把被给让和与")
        if 2 <= len(chunk) <= 5:
            _add(chunk)

    return out[:10]


def work_signal_summary(work: FeedWork, now_ts: float) -> dict[str, Any]:
    """计算单条作品的发布时效、互动结构比、黑马分与可解释信号标签。"""
    likes = max(0, int(work.like_count or 0))
    comments = max(0, int(work.comment_count or 0))
    collects = max(0, int(work.collect_count or 0))
    has_collect = work.collect_count is not None
    has_comment = work.comment_count is not None
    dist_accs = max(1, int(work.distinct_account_count or 1))
    pub_ts = int(work.publish_time or 0)

    age_hours: float | None = None
    if pub_ts > 0 and now_ts >= pub_ts:
        age_hours = max(0.5, (now_ts - pub_ts) / 3600.0)

    collect_ratio = (collects / likes) if (has_collect and likes >= 50) else 0.0
    comment_ratio = (comments / likes) if (has_comment and likes >= 50) else 0.0

    is_fresh_24h = age_hours is not None and age_hours <= 24.0
    is_fresh_72h = age_hours is not None and age_hours <= 72.0
    is_high_collect = has_collect and likes >= 50 and collects >= 20 and collect_ratio >= 0.15
    is_high_discuss = has_comment and likes >= 50 and comments >= 20 and comment_ratio >= 0.025
    is_multi = dist_accs >= 2

    signals: list[dict[str, str]] = []
    if is_multi:
        signals.append({"key": "multi", "label": f"{dist_accs} 号共现", "tone": "acc"})
    if is_fresh_24h and likes >= 300:
        signals.append({"key": "fresh_24h", "label": "24h 新发爆款", "tone": "ok"})
    elif is_fresh_72h:
        signals.append({"key": "fresh_72h", "label": "72h 新发", "tone": "ok"})
    if is_high_collect:
        signals.append({"key": "high_collect", "label": "高收藏干货", "tone": "info"})
    if is_high_discuss:
        signals.append({"key": "high_discuss", "label": "高评论热议", "tone": "warn"})
    if likes >= 50_000:
        signals.append({"key": "mega_like", "label": "头部高赞", "tone": "acc"})

    # 透明黑马潜力分（0~100）：综合赞量对数 × 新鲜度系数 + 收藏/评论结构加成 + 多号共现加成
    like_base = math.log10(likes + 10.0) * 14.0  # 100->28, 1w->56, 10w->70
    if is_fresh_24h:
        fresh_mul = 1.28
    elif is_fresh_72h:
        fresh_mul = 1.15
    elif age_hours is not None and age_hours <= 168.0:
        fresh_mul = 1.04
    elif age_hours is not None and age_hours > 720.0:
        fresh_mul = 0.86
    else:
        fresh_mul = 0.96

    bonus = 0.0
    if is_multi:
        bonus += min(22.0, 12.0 + (dist_accs - 2) * 5.0)
    if is_high_collect:
        bonus += min(10.0, collect_ratio * 28.0)
    if is_high_discuss:
        bonus += min(8.0, comment_ratio * 120.0)

    score = round(min(99.0, max(5.0, like_base * fresh_mul + bonus)), 1)
    return {
        "age_hours": round(age_hours, 1) if age_hours is not None else None,
        "collect_ratio": round(collect_ratio, 4),
        "comment_ratio": round(comment_ratio, 4),
        "is_fresh_72h": is_fresh_72h,
        "is_high_collect": is_high_collect,
        "is_high_discuss": is_high_discuss,
        "is_multi": is_multi,
        "breakout_score": score,
        "signals": signals,
    }


def _duration_bucket_key(work: FeedWork) -> str:
    if work.media_type in {"images", "text"}:
        return "images_text"
    dur = int(work.duration or 0)
    if dur <= 0:
        return "unknown"
    if dur <= 15:
        return "0_15s"
    if dur <= 60:
        return "15_60s"
    if dur <= 180:
        return "1_3m"
    return "3m_plus"


_DURATION_LABELS = [
    ("0_15s", "15 秒内短平快"),
    ("15_60s", "15 ~ 60 秒黄金段"),
    ("1_3m", "1 ~ 3 分钟中视频"),
    ("3m_plus", "3 分钟以上深度"),
    ("images_text", "图文 / 纯文本"),
]


def compute_feed_insights(
    *,
    platform: str = "",
    account_id: int | None = None,
    group_name: str = "",
    days: int = 0,
    sort_topics: str = "score",
    limit_topics: int = 24,
    limit_breakouts: int = 12,
) -> dict[str, Any]:
    """计算全维度首页推荐流选题洞察、高潜黑马与多账号画像对照数据。"""
    pf = str(platform or "").strip().lower()
    grp_filter = str(group_name or "").strip()
    days_int = max(0, min(365, int(days or 0)))
    now_dt = datetime.utcnow()
    now_ts = time.time()
    cutoff_dt = (now_dt - timedelta(days=days_int)) if days_int > 0 else None

    with get_session() as s:
        accounts = s.exec(select(DouyinAccount)).all()
        acc_by_id: dict[int, DouyinAccount] = {
            int(a.id): a for a in accounts if a.id is not None
        }
        groups = s.exec(select(MatrixGroup).order_by(MatrixGroup.sort_order.asc(), MatrixGroup.id.asc())).all()
        group_color_map: dict[str, str] = {
            str(g.name): str(g.color or "blue") for g in groups if g.name
        }

        # 收集可用人设分组下拉项
        all_group_names: list[str] = []
        seen_grp: set[str] = set()
        for g in groups:
            gn = str(g.name or "").strip()
            if gn and gn not in seen_grp:
                seen_grp.add(gn)
                all_group_names.append(gn)
        for a in accounts:
            gn = str(a.group_name or "").strip()
            if gn and gn not in seen_grp:
                seen_grp.add(gn)
                all_group_names.append(gn)

        # 读取发现记录（用于准确归属账号与分组）
        disc_filters: list[Any] = []
        if pf in FEED_PLATFORM_SPECS:
            disc_filters.append(FeedDiscovery.platform == pf)
        if cutoff_dt is not None:
            disc_filters.append(FeedDiscovery.discovered_at >= cutoff_dt)
        if account_id is not None and int(account_id) >= 0:
            disc_filters.append(FeedDiscovery.account_id == int(account_id))
        if grp_filter:
            if grp_filter == "__ungrouped__":
                allowed_aids = [
                    aid for aid, a in acc_by_id.items() if not str(a.group_name or "").strip()
                ]
                allowed_aids.append(0)
            else:
                allowed_aids = [
                    aid for aid, a in acc_by_id.items() if str(a.group_name or "").strip() == grp_filter
                ]
            if not allowed_aids:
                return _empty_insights_payload(all_group_names, group_color_map)
            disc_filters.append(FeedDiscovery.account_id.in_(allowed_aids))

        discs = s.exec(
            select(FeedDiscovery)
            .where(*disc_filters)
            .order_by(FeedDiscovery.discovered_at.desc())
            .limit(8000)
        ).all()

        work_ids = sorted({int(d.work_id) for d in discs if d.work_id})
        if not work_ids:
            return _empty_insights_payload(all_group_names, group_color_map)

        works = s.exec(select(FeedWork).where(FeedWork.id.in_(work_ids))).all()
        work_by_id: dict[int, FeedWork] = {int(w.id): w for w in works if w.id is not None}

        # 批量查询已加入「作品增长监控」的单作品任务
        item_ids = list({str(w.item_id) for w in works if w.item_id})
        tracked_watch_map: dict[tuple[str, str], int] = {}
        if item_ids:
            watches = s.exec(
                select(WorkGrowthWatch)
                .where(WorkGrowthWatch.scope_kind == "work")
                .where(WorkGrowthWatch.target_id_ref.in_(item_ids))
            ).all()
            for gw in watches:
                if gw.id is not None and gw.target_id_ref:
                    tracked_watch_map[(str(gw.platform), str(gw.target_id_ref))] = int(gw.id)

    # ── 聚合计算 ──
    work_signals: dict[int, dict[str, Any]] = {}
    work_hashtags: dict[int, list[str]] = {}
    work_keywords: dict[int, list[str]] = {}

    # 发现记录映射到账号集合（当前筛选窗内）
    work_acc_keys: dict[int, set[tuple[str, int]]] = defaultdict(set)
    acc_work_sets: dict[tuple[str, int], set[int]] = defaultdict(set)
    acc_disc_counts: Counter[tuple[str, int]] = Counter()
    acc_labels: dict[tuple[str, int], str] = {}

    for d in discs:
        wid = int(d.work_id or 0)
        if wid not in work_by_id:
            continue
        akey = (str(d.platform), int(d.account_id or 0))
        work_acc_keys[wid].add(akey)
        acc_work_sets[akey].add(wid)
        acc_disc_counts[akey] += 1
        if akey not in acc_labels:
            acc = acc_by_id.get(akey[1])
            if acc is not None:
                acc_labels[akey] = acc.alias or acc.nickname or acc.douyin_id or f"账号 #{acc.id}"
            else:
                acc_labels[akey] = d.account_label or ("本机微信通道" if akey[0] == "shipinhao" else f"账号 #{akey[1]}")

    fresh_72h_cnt = 0
    high_collect_cnt = 0
    high_discuss_cnt = 0
    multi_acc_cnt = 0
    total_likes = 0
    liked_works = 0

    for wid, w in work_by_id.items():
        sig = work_signal_summary(w, now_ts)
        work_signals[wid] = sig
        if sig["is_fresh_72h"]:
            fresh_72h_cnt += 1
        if sig["is_high_collect"]:
            high_collect_cnt += 1
        if sig["is_high_discuss"]:
            high_discuss_cnt += 1
        if int(w.distinct_account_count or 1) >= 2 or len(work_acc_keys.get(wid, ())) >= 2:
            multi_acc_cnt += 1
        if w.like_count is not None:
            total_likes += int(w.like_count)
            liked_works += 1

        tags = extract_hashtags(w.desc or "")
        work_hashtags[wid] = tags
        work_keywords[wid] = extract_keywords(w.desc or "", exclude_lower={t.lower() for t in tags})

    # ── 1. 话题 & 关键词效率榜 ──
    term_stats: dict[tuple[str, str], dict[str, Any]] = {}

    def _record_term(kind: str, term: str, wid: int, w: FeedWork) -> None:
        key = (kind, term.lower())
        entry = term_stats.get(key)
        if entry is None:
            entry = {
                "term": term,
                "kind": kind,
                "work_ids": [],
                "accounts": set(),
                "platforms": set(),
                "likes": [],
                "comments": [],
                "collects": [],
                "collect_ratios": [],
                "cooccur_count": 0,
                "fresh_count": 0,
            }
            term_stats[key] = entry
        if wid in entry["work_ids"]:
            return
        entry["work_ids"].append(wid)
        entry["platforms"].add(w.platform)
        for ak in work_acc_keys.get(wid, ()):
            entry["accounts"].add(ak)
        if w.like_count is not None:
            entry["likes"].append(int(w.like_count))
        if w.comment_count is not None:
            entry["comments"].append(int(w.comment_count))
        if w.collect_count is not None:
            entry["collects"].append(int(w.collect_count))
        sig = work_signals[wid]
        if sig["collect_ratio"] > 0:
            entry["collect_ratios"].append(sig["collect_ratio"])
        if sig["is_multi"] or len(work_acc_keys.get(wid, ())) >= 2:
            entry["cooccur_count"] += 1
        if sig["is_fresh_72h"]:
            entry["fresh_count"] += 1

    for wid, w in work_by_id.items():
        for tag in work_hashtags[wid]:
            _record_term("hashtag", tag, wid, w)
        for kw in work_keywords[wid]:
            _record_term("keyword", kw, wid, w)

    topic_rows: list[dict[str, Any]] = []
    for entry in term_stats.values():
        wcnt = len(entry["work_ids"])
        avg_likes = int(round(sum(entry["likes"]) / len(entry["likes"]))) if entry["likes"] else 0
        max_likes = max(entry["likes"]) if entry["likes"] else 0
        avg_comments = int(round(sum(entry["comments"]) / len(entry["comments"]))) if entry["comments"] else 0
        avg_collects = int(round(sum(entry["collects"]) / len(entry["collects"]))) if entry["collects"] else 0
        avg_cratio = (
            round(sum(entry["collect_ratios"]) / len(entry["collect_ratios"]), 4)
            if entry["collect_ratios"] else 0.0
        )
        cooccur_rate = round(entry["cooccur_count"] / max(1, wcnt), 3)
        # 效率分（0~100）：赞量均值对数 + 样本频次对数 + 共现加权 + 新发加权
        heat_score = round(
            min(
                99.9,
                math.log10(avg_likes + 10.0) * 12.5
                + math.log2(wcnt + 1.0) * 8.5
                + entry["cooccur_count"] * 9.0
                + entry["fresh_count"] * 3.5
                + (3.0 if entry["kind"] == "hashtag" else 0.0),
            ),
            1,
        )
        topic_rows.append({
            "term": entry["term"],
            "display_term": f"#{entry['term']}" if entry["kind"] == "hashtag" else entry["term"],
            "kind": entry["kind"],
            "work_count": wcnt,
            "account_count": len(entry["accounts"]),
            "cooccur_count": entry["cooccur_count"],
            "cooccur_rate": cooccur_rate,
            "fresh_count": entry["fresh_count"],
            "avg_likes": avg_likes,
            "max_likes": max_likes,
            "avg_comments": avg_comments,
            "avg_collects": avg_collects,
            "avg_collect_ratio": avg_cratio,
            "heat_score": heat_score,
            "platforms": sorted(entry["platforms"]),
            "sample_work_ids": entry["work_ids"][:4],
        })

    sort_key_map = {
        "avg_likes": lambda r: (r["avg_likes"], r["work_count"], r["heat_score"]),
        "work_count": lambda r: (r["work_count"], r["avg_likes"], r["heat_score"]),
        "collect_ratio": lambda r: (r["avg_collect_ratio"], r["avg_likes"], r["work_count"]),
        "cooccur": lambda r: (r["cooccur_count"], r["account_count"], r["avg_likes"]),
    }
    sorter = sort_key_map.get(sort_topics, lambda r: (r["heat_score"], r["avg_likes"], r["work_count"]))
    topic_rows.sort(key=sorter, reverse=True)

    hashtags_top = [r for r in topic_rows if r["kind"] == "hashtag"][:limit_topics]
    keywords_top = [r for r in topic_rows if r["kind"] == "keyword"][:limit_topics]
    combined_top = topic_rows[:limit_topics]

    # ── 2. 高潜黑马 & 爆款信号榜 ──
    breakout_candidates: list[dict[str, Any]] = []
    for wid, w in work_by_id.items():
        sig = work_signals[wid]
        has_cover = bool(thumb_cache.find_work_local_cover(w.local_path, w.item_id) or w.cover_url)
        gw_id = tracked_watch_map.get((str(w.platform), str(w.item_id)))
        breakout_candidates.append({
            "id": wid,
            "platform": w.platform,
            "platform_label": FEED_PLATFORM_SPECS.get(w.platform, {}).get("label", w.platform),
            "item_id": w.item_id,
            "desc": w.desc or w.item_id,
            "author_name": w.author_name or "未知作者",
            "cover_url": f"/api/feed-works/{wid}/cover" if has_cover else "",
            "source_url": w.source_url or "",
            "media_type": w.media_type,
            "duration": int(w.duration or 0),
            "publish_time": int(w.publish_time or 0),
            "like_count": w.like_count,
            "comment_count": w.comment_count,
            "collect_count": w.collect_count,
            "play_count": w.play_count if (w.play_count or 0) > 0 else None,
            "distinct_account_count": max(int(w.distinct_account_count or 1), len(work_acc_keys.get(wid, ()))),
            "discovery_count": int(w.discovery_count or 1),
            "download_status": w.download_status,
            "breakout_score": sig["breakout_score"],
            "age_hours": sig["age_hours"],
            "collect_ratio": sig["collect_ratio"],
            "comment_ratio": sig["comment_ratio"],
            "signals": sig["signals"],
            "hashtags": work_hashtags[wid][:4],
            "tracked_growth_watch_id": gw_id,
            "last_seen_at": utc_iso(w.last_seen_at),
        })
    breakout_candidates.sort(
        key=lambda item: (item["breakout_score"], int(item["like_count"] or 0)),
        reverse=True,
    )

    # ── 3. 多账号推流画像与画像漂移体检 ──
    account_profiles: list[dict[str, Any]] = []
    group_agg: dict[str, dict[str, Any]] = {}

    for akey, wset in acc_work_sets.items():
        apf, aid = akey
        acc = acc_by_id.get(aid)
        gname = str(acc.group_name or "").strip() if acc is not None else ""
        role = str(acc.account_role or "hybrid").strip().lower() if acc is not None else "passive"
        likes_list = sorted(
            int(work_by_id[wid].like_count)
            for wid in wset
            if work_by_id[wid].like_count is not None
        )
        durs = [int(work_by_id[wid].duration or 0) for wid in wset if int(work_by_id[wid].duration or 0) > 0]
        fresh_cnt = sum(1 for wid in wset if work_signals[wid]["is_fresh_72h"])
        shared_cnt = sum(1 for wid in wset if len(work_acc_keys.get(wid, ())) >= 2)
        tag_counter: Counter[str] = Counter()
        kw_counter: Counter[str] = Counter()
        for wid in wset:
            for t in work_hashtags[wid]:
                tag_counter[t] += 1
            for k in work_keywords[wid]:
                kw_counter[k] += 1

        top_tags = [{"term": t, "count": c} for t, c in tag_counter.most_common(6)]
        top_kws = [{"term": k, "count": c} for k, c in kw_counter.most_common(6)]
        top3_hits = sum(c for _, c in tag_counter.most_common(3))
        total_tag_hits = sum(tag_counter.values())
        focus_pct = round(min(100.0, (top3_hits / total_tag_hits) * 100.0), 1) if total_tag_hits > 0 else 0.0
        if len(wset) < 6:
            focus_label = "样本积累中"
        elif focus_pct >= 42.0:
            focus_label = "垂类聚焦"
        elif focus_pct >= 22.0:
            focus_label = "均衡泛垂"
        else:
            focus_label = "泛流量发散"

        med_likes = likes_list[len(likes_list) // 2] if likes_list else 0
        avg_likes_acc = int(round(sum(likes_list) / len(likes_list))) if likes_list else 0
        avg_dur_acc = int(round(sum(durs) / len(durs))) if durs else 0

        account_profiles.append({
            "account_id": aid,
            "platform": apf,
            "platform_label": FEED_PLATFORM_SPECS.get(apf, {}).get("label", apf),
            "account_label": acc_labels.get(akey, f"账号 #{aid}"),
            "account_role": role,
            "group_name": gname,
            "group_color": group_color_map.get(gname, "blue") if gname else "",
            "work_count": len(wset),
            "discovery_count": int(acc_disc_counts[akey]),
            "unique_work_count": len(wset) - shared_cnt,
            "shared_work_count": shared_cnt,
            "cooccur_rate": round(shared_cnt / max(1, len(wset)), 3),
            "avg_likes": avg_likes_acc,
            "median_likes": med_likes,
            "avg_duration": avg_dur_acc,
            "fresh_72h_pct": round(fresh_cnt * 100.0 / max(1, len(wset)), 1),
            "focus_pct": focus_pct,
            "focus_label": focus_label,
            "top_hashtags": top_tags,
            "top_keywords": top_kws,
        })

        # 按人设分组聚合
        gkey = gname or "未分组"
        gentry = group_agg.setdefault(gkey, {
            "group_name": gkey,
            "raw_group_name": gname or "__ungrouped__",
            "color": group_color_map.get(gname, "blue") if gname else "slate",
            "accounts": 0,
            "work_ids": set(),
            "tag_counter": Counter(),
        })
        gentry["accounts"] += 1
        gentry["work_ids"].update(wset)
        gentry["tag_counter"].update(tag_counter)

    account_profiles.sort(key=lambda r: (r["work_count"], r["avg_likes"]), reverse=True)

    # ── 4. 账号间两两推流重合矩阵 ──
    overlap_pairs: list[dict[str, Any]] = []
    acc_keys_sorted = sorted(acc_work_sets.keys(), key=lambda k: len(acc_work_sets[k]), reverse=True)
    for i in range(len(acc_keys_sorted)):
        for j in range(i + 1, len(acc_keys_sorted)):
            ka, kb = acc_keys_sorted[i], acc_keys_sorted[j]
            sa, sb = acc_work_sets[ka], acc_work_sets[kb]
            shared = len(sa & sb)
            if shared <= 0:
                continue
            union = len(sa | sb)
            ga = str(acc_by_id[ka[1]].group_name or "").strip() if ka[1] in acc_by_id else ""
            gb = str(acc_by_id[kb[1]].group_name or "").strip() if kb[1] in acc_by_id else ""
            overlap_pairs.append({
                "account_a_id": ka[1],
                "account_a_label": acc_labels.get(ka, f"账号 #{ka[1]}"),
                "platform_a": ka[0],
                "account_b_id": kb[1],
                "account_b_label": acc_labels.get(kb, f"账号 #{kb[1]}"),
                "platform_b": kb[0],
                "shared_works": shared,
                "jaccard_pct": round(shared * 100.0 / max(1, union), 1),
                "same_group": bool(ga and ga == gb),
                "group_label": ga if (ga and ga == gb) else ("跨分组破圈" if (ga or gb) else "跨账号共现"),
                "cross_platform": ka[0] != kb[0],
            })
    overlap_pairs.sort(key=lambda r: (r["shared_works"], r["jaccard_pct"]), reverse=True)

    # ── 5. 分组/人设对比摘要 ──
    group_profiles: list[dict[str, Any]] = []
    for gentry in group_agg.values():
        wids_g = gentry["work_ids"]
        glikes = [int(work_by_id[wid].like_count) for wid in wids_g if work_by_id[wid].like_count is not None]
        g_multi = sum(1 for wid in wids_g if len(work_acc_keys.get(wid, ())) >= 2)
        group_profiles.append({
            "group_name": gentry["group_name"],
            "raw_group_name": gentry["raw_group_name"],
            "color": gentry["color"],
            "account_count": gentry["accounts"],
            "work_count": len(wids_g),
            "avg_likes": int(round(sum(glikes) / len(glikes))) if glikes else 0,
            "cooccur_works": g_multi,
            "top_hashtags": [{"term": t, "count": c} for t, c in gentry["tag_counter"].most_common(5)],
        })
    group_profiles.sort(key=lambda r: (r["work_count"], r["avg_likes"]), reverse=True)

    # ── 6. 时长与体裁流量分布 ──
    bucket_works: dict[str, list[FeedWork]] = defaultdict(list)
    for w in work_by_id.values():
        bkey = _duration_bucket_key(w)
        if bkey != "unknown":
            bucket_works[bkey].append(w)
    total_bucketed = sum(len(v) for v in bucket_works.values())
    duration_buckets: list[dict[str, Any]] = []
    for bkey, blabel in _DURATION_LABELS:
        rows_b = bucket_works.get(bkey, [])
        blikes = [int(w.like_count) for w in rows_b if w.like_count is not None]
        duration_buckets.append({
            "key": bkey,
            "label": blabel,
            "work_count": len(rows_b),
            "share_pct": round(len(rows_b) * 100.0 / max(1, total_bucketed), 1) if total_bucketed else 0.0,
            "avg_likes": int(round(sum(blikes) / len(blikes))) if blikes else 0,
        })

    return {
        "summary": {
            "work_total": len(work_by_id),
            "discovery_total": len(discs),
            "account_count": len(account_profiles),
            "multi_account_works": multi_acc_cnt,
            "fresh_72h_works": fresh_72h_cnt,
            "high_collect_works": high_collect_cnt,
            "high_discuss_works": high_discuss_cnt,
            "avg_likes": int(round(total_likes / liked_works)) if liked_works else 0,
        },
        "available_groups": [
            {"name": gn, "color": group_color_map.get(gn, "blue")} for gn in all_group_names
        ],
        "topics": combined_top,
        "hashtags": hashtags_top,
        "keywords": keywords_top,
        "breakouts": breakout_candidates[:limit_breakouts],
        "account_profiles": account_profiles,
        "group_profiles": group_profiles,
        "overlap_pairs": overlap_pairs[:20],
        "duration_buckets": duration_buckets,
    }


def _empty_insights_payload(
    all_group_names: list[str],
    group_color_map: dict[str, str],
) -> dict[str, Any]:
    return {
        "summary": {
            "work_total": 0,
            "discovery_total": 0,
            "account_count": 0,
            "multi_account_works": 0,
            "fresh_72h_works": 0,
            "high_collect_works": 0,
            "high_discuss_works": 0,
            "avg_likes": 0,
        },
        "available_groups": [
            {"name": gn, "color": group_color_map.get(gn, "blue")} for gn in all_group_names
        ],
        "topics": [],
        "hashtags": [],
        "keywords": [],
        "breakouts": [],
        "account_profiles": [],
        "group_profiles": [],
        "overlap_pairs": [],
        "duration_buckets": [
            {"key": k, "label": lbl, "work_count": 0, "share_pct": 0.0, "avg_likes": 0}
            for k, lbl in _DURATION_LABELS
        ],
    }
