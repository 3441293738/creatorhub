"""Credential-free growth accounting for the Hub and Autopilot projections."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PILLARS = ("audit", "build_in_public", "product")
GOAL_BASELINES = (
    ("30d-cn-baseline", "cn", 500, 50000, 1500, 30, 0.0, 0.0),
    ("30d-en-baseline", "en", 200, 25000, 500, 5, 145.0, 10.0),
)
DLP_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{3,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{4,}"),
    re.compile(r"ghp_[A-Za-z0-9]{4,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?:^|[\\/\s\"'])\.env(?:\b|$)"),
    re.compile(r"/Users/[^\s\"']*"),
)
PII_PATTERNS = (
    re.compile(r"(?i)\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b"),
    re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<![\w])\+\d[\d ()\-]{6,}\d(?!\d)"),
    re.compile(r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)"),
    re.compile(r"(?i)(?:buyer|customer|billing|shipping)[_ ]?(?:name|email|phone|address)|银行卡|账单地址|收货地址|真实姓名|手机号|邮箱"),
)
PUBLIC_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$")
PUBLIC_PRODUCT = re.compile(r"^[a-z][a-z0-9_\-]{0,63}$")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    current = (value or utc_now()).astimezone(timezone.utc)
    return current.strftime("%Y-%m-%dT%H:%M:%SZ")


def window_since(window_days: int, now: datetime | None = None) -> str:
    return iso((now or utc_now()) - timedelta(days=max(1, min(365, int(window_days)))))


def rows(conn, sql: str, params=()) -> list[dict]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def seed_growth_goals(conn) -> None:
    for label, region, followers, impressions, engagements, conversions, revenue, roi in GOAL_BASELINES:
        conn.execute("""
            INSERT INTO growth_goal(scope_kind, region, period_kind, period_label, window_days,
                followers_gain_target, impressions_target, engagements_target, conversions_target,
                revenue_usd_target, min_roi_target, active, created_at, updated_at)
            SELECT 'region', ?, 'monthly', ?, 30, ?, ?, ?, ?, ?, ?, 1, ?, ?
            WHERE NOT EXISTS (SELECT 1 FROM growth_goal WHERE period_label = ? AND active = 1)
        """, (region, label, followers, impressions, engagements, conversions, revenue, roi, iso(), iso(), label))
    conn.commit()


def add_utm(url: str, *, asset_uid: str, job_id: int, platform: str, region: str, content_format: str) -> str:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("仅允许公开的 http/https URL，且不得带 URL 凭据")
    if region not in {"cn", "en"} or not asset_uid or int(job_id) < 1:
        raise ValueError("asset_uid、有效的 job_id 与 cn/en 赛区不能为空")
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if not key.startswith("utm_")]
    query.extend((
        ("utm_source", f"{platform}_{region}"),
        ("utm_medium", content_format),
        ("utm_campaign", asset_uid[:8]),
        ("utm_content", f"job_{int(job_id)}"),
    ))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))


def utm_text(text: str, *, asset_uid: str, job_id: int, platform: str, region: str, content_format: str) -> str:
    def replace(match):
        return add_utm(match.group(0), asset_uid=asset_uid, job_id=job_id, platform=platform, region=region, content_format=content_format)
    return re.sub(r"https?://[^\s<>\]\)\"']+", replace, str(text or ""))


def conversion_privacy_error(payload: dict) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if any(pattern.search(text) for pattern in DLP_PATTERNS + PII_PATTERNS):
        return "PII_OR_DLP_BLOCKED"
    if not PUBLIC_PRODUCT.fullmatch(str(payload.get("product_code") or "")):
        return "INVALID_PRODUCT_CODE"
    reference = str(payload.get("external_ref") or "")
    if reference and not PUBLIC_REF.fullmatch(reference):
        return "EXTERNAL_REF_MUST_BE_PUBLIC_OR_REDACTED"
    return ""


def follower_gains(conn, since: str, now_iso: str) -> dict:
    history = {}
    if rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='accountstatsnapshot'"):
        for row in rows(conn, "SELECT id, account_id, follower_count, created_at AS captured_at FROM accountstatsnapshot WHERE follower_count > 0 AND created_at BETWEEN ? AND ?", (since, now_iso)):
            history.setdefault(int(row["account_id"]), []).append(row)
    for row in rows(conn, "SELECT id, account_id, follower_count, captured_at FROM work_metrics_snapshot WHERE follower_count > 0 AND captured_at BETWEEN ? AND ?", (since, now_iso)):
        history.setdefault(int(row["account_id"]), []).append(row)
    by_account = {}
    for account_id, items in history.items():
        items.sort(key=lambda item: (str(item["captured_at"]), int(item["id"])))
        by_account[account_id] = {
            "followers_gained": int(items[-1]["follower_count"]) - int(items[0]["follower_count"]) if len(items) > 1 else 0,
            "first_followers": int(items[0]["follower_count"]), "latest_followers": int(items[-1]["follower_count"]),
            "snapshots": len(items),
        }
    return by_account


def roi_shape(gross: float, refunds: float, net: float, spend: float) -> dict:
    gross, refunds, net, spend = round(gross, 2), round(abs(refunds), 2), round(net, 2), round(spend, 6)
    ratio = round(net / spend, 2) if spend > 0 else None
    display = f"{ratio:.2f}x" if ratio is not None else "∞ (自然流)" if net > 0 and spend == 0 else "0.00x"
    return {"gross_revenue_usd": gross, "refund_usd": refunds, "net_revenue_usd": net,
            "direct_spend_usd": spend, "roi_ratio": ratio, "roi_display": display}


def _roi(conn, since: str, now_iso: str, region: str = "all", account_id: int | None = None) -> dict:
    event_sql = "SELECT COALESCE(SUM(CASE WHEN event_kind = 'purchase' THEN gross_usd ELSE 0 END), 0) AS gross, COALESCE(SUM(CASE WHEN event_kind = 'refund' THEN ABS(net_usd) ELSE 0 END), 0) AS refunds, COALESCE(SUM(net_usd), 0) AS net FROM conversion_event WHERE occurred_at BETWEEN ? AND ?"
    spend_sql = "SELECT COALESCE(SUM(l.cost_usd), 0) AS spend FROM wp_api_spend_ledger l LEFT JOIN douyinaccount a ON a.id = l.account_id LEFT JOIN dispatch_job j ON j.id = l.dispatch_job_id WHERE l.status = 'succeeded' AND l.created_at BETWEEN ? AND ?"
    params = [since, now_iso]
    if region != "all":
        event_sql += " AND region = ?"
        spend_sql += " AND COALESCE(a.region, j.region, '') = ?"
        params.append(region)
    if account_id:
        event_sql += " AND account_id = ?"
        spend_sql += " AND l.account_id = ?"
        params.append(account_id)
    has_events = rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='conversion_event'")
    event = rows(conn, event_sql, tuple(params))[0] if has_events else {"gross": 0, "refunds": 0, "net": 0}
    spend = float(rows(conn, spend_sql, tuple(params))[0]["spend"] or 0)
    return roi_shape(float(event["gross"]), float(event["refunds"]), float(event["net"]), spend)


def _funnel(conn, since: str, now_iso: str, region: str = "all", account_id: int | None = None) -> dict:
    if not rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='conversion_event'"):
        return {"landing_click": 0, "trial_download": 0, "checkout_init": 0, "purchase": 0, "refund": 0}
    sql = "SELECT event_kind, COALESCE(SUM(quantity), 0) AS n FROM conversion_event WHERE occurred_at BETWEEN ? AND ?"
    params = [since, now_iso]
    if region != "all":
        sql += " AND region = ?"
        params.append(region)
    if account_id:
        sql += " AND account_id = ?"
        params.append(account_id)
    sql += " GROUP BY event_kind"
    counts = {row["event_kind"]: int(row["n"]) for row in rows(conn, sql, tuple(params))}
    return {"landing_click": counts.get("landing_click", 0), "trial_download": counts.get("trial_download", 0), "checkout_init": counts.get("checkout_init", 0), "purchase": counts.get("purchase", 0), "refund": counts.get("refund", 0)}


def _top_roi(conn, since: str, now_iso: str) -> list[dict]:
    if not rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='conversion_event'"):
        return []
    result = []
    for row in rows(conn, """
        SELECT e.asset_id, a.title, e.region, e.platform,
               SUM(CASE WHEN e.event_kind = 'purchase' THEN e.quantity ELSE 0 END) AS purchases,
               SUM(CASE WHEN e.event_kind = 'purchase' THEN e.gross_usd ELSE 0 END) AS gross,
               SUM(CASE WHEN e.event_kind = 'refund' THEN ABS(e.net_usd) ELSE 0 END) AS refunds,
               SUM(e.net_usd) AS net,
               (SELECT COALESCE(SUM(cost_usd), 0) FROM wp_api_spend_ledger l
                JOIN dispatch_job j ON j.id = l.dispatch_job_id
                WHERE j.asset_id = e.asset_id AND l.status = 'succeeded' AND l.created_at BETWEEN ? AND ?) AS spend
        FROM conversion_event e LEFT JOIN content_asset a ON a.id = e.asset_id
        WHERE e.occurred_at BETWEEN ? AND ? AND e.asset_id IS NOT NULL
        GROUP BY e.asset_id, a.title, e.region, e.platform ORDER BY net DESC LIMIT 20
    """, (since, now_iso, since, now_iso)):
        result.append({**row, **roi_shape(float(row["gross"]), float(row["refunds"]), float(row["net"]), float(row["spend"]))})
    return result


def _latest_metrics(conn, since: str) -> list[dict]:
    return rows(conn, """
        WITH ranked AS (
            SELECT m.*, ROW_NUMBER() OVER (PARTITION BY platform, account_id, remote_post_id ORDER BY captured_at DESC, id DESC) AS rn
            FROM work_metrics_snapshot m WHERE m.captured_at >= ?
        ) SELECT region, account_id, pillar, COALESCE(SUM(impressions), 0) AS impressions,
          COALESCE(SUM(likes + comments + shares + saves), 0) AS engagements, COUNT(*) AS posts
          FROM ranked WHERE rn = 1 GROUP BY region, account_id, pillar
    """, (since,))


def _goal_progress(conn, since: str, now_iso: str, region: str, gains: dict, metrics: list[dict], insights: dict) -> list[dict]:
    if not rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='growth_goal'"):
        return []
    output = []
    for goal in rows(conn, "SELECT * FROM growth_goal WHERE active = 1 ORDER BY region, id"):
        goal_region = goal["region"]
        if region != "all" and goal_region not in {region, "all"}:
            continue
        goal_since = window_since(goal["window_days"], datetime.fromisoformat(now_iso.replace("Z", "+00:00")))
        goal_gains = follower_gains(conn, goal_since, now_iso)
        goal_metrics = _latest_metrics(conn, goal_since)
        account_id = goal["account_id"] if goal["scope_kind"] == "account" else None
        if goal_region == "all":
            selected_metrics = goal_metrics
            account_ids = list(goal_gains)
        elif account_id:
            selected_metrics = [row for row in goal_metrics if row["account_id"] == account_id]
            account_ids = [account_id]
        else:
            selected_metrics = [row for row in goal_metrics if row["region"] == goal_region]
            account_ids = [row["id"] for row in rows(conn, "SELECT id, region FROM douyinaccount") if row["region"] == goal_region]
        roi = _roi(conn, goal_since, now_iso, goal_region, account_id)
        actual = {
            "followers_gained": sum(goal_gains.get(key, {}).get("followers_gained", 0) for key in account_ids),
            "impressions": sum(int(row["impressions"]) for row in selected_metrics),
            "engagements": sum(int(row["engagements"]) for row in selected_metrics),
            "conversions": _funnel(conn, goal_since, now_iso, goal_region, account_id)["purchase"],
            "net_revenue_usd": roi["net_revenue_usd"], "roi_ratio": roi["roi_ratio"],
        }
        targets = {"followers_gained": goal["followers_gain_target"], "impressions": goal["impressions_target"], "engagements": goal["engagements_target"], "conversions": goal["conversions_target"], "net_revenue_usd": goal["revenue_usd_target"], "roi_ratio": goal["min_roi_target"]}
        progress = {key: (round(actual[key] / target * 100, 1) if target > 0 and actual[key] is not None else None) for key, target in targets.items()}
        required = [value for value in progress.values() if value is not None]
        label = "CN 中区（30天冷启动）" if goal["period_label"] == "30d-cn-baseline" else "EN 英区（30天冷启动）" if goal["period_label"] == "30d-en-baseline" else goal["period_label"]
        output.append({**goal, "label": label, "actual": actual, "progress": progress,
                       "overall_status": "achieved" if required and all(value >= 100 for value in required) else "in_progress" if any((actual[key] or 0) > 0 for key in actual) else "not_started"})
    return output


def pillar_performance(conn, since: str, now_iso: str, gains: dict) -> dict:
    result = {region: {key: {"net_revenue_usd": 0.0, "conversions": 0, "attributed_followers": 0.0} for key in PILLARS} for region in ("cn", "en")}
    conversion_rows = rows(conn, """
        SELECT e.region, COALESCE(a.pillar, 'product') AS pillar, SUM(e.net_usd) AS net,
               SUM(CASE WHEN e.event_kind = 'purchase' THEN e.quantity ELSE 0 END) AS purchases
        FROM conversion_event e LEFT JOIN content_asset a ON a.id = e.asset_id
        WHERE e.occurred_at BETWEEN ? AND ? GROUP BY e.region, a.pillar
    """, (since, now_iso)) if rows(conn, "SELECT 1 AS found FROM sqlite_master WHERE type='table' AND name='conversion_event'") else []
    for row in conversion_rows:
        if row["region"] in result and row["pillar"] in result[row["region"]]:
            result[row["region"]][row["pillar"]]["net_revenue_usd"] = round(float(row["net"] or 0), 2)
            result[row["region"]][row["pillar"]]["conversions"] = int(row["purchases"] or 0)
    metrics = _latest_metrics(conn, since)
    for region in ("cn", "en"):
        accounts = {int(row["account_id"]): float(row["impressions"]) for row in metrics if row["region"] == region}
        gain = sum(gains.get(key, {}).get("followers_gained", 0) for key in accounts)
        total_impressions = sum(accounts.values())
        for pillar in PILLARS:
            share = sum(float(row["impressions"]) for row in metrics if row["region"] == region and row["pillar"] == pillar)
            if total_impressions:
                result[region][pillar]["attributed_followers"] = round(gain * share / total_impressions, 2)
    return result


def growth_snapshot(conn, *, window_days: int = 7, region: str = "all", now: datetime | None = None) -> dict:
    current = (now or utc_now()).astimezone(timezone.utc)
    now_iso = iso(current)
    since = window_since(window_days, current)
    gains = follower_gains(conn, since, now_iso)
    metrics = _latest_metrics(conn, since)
    by_region = {}
    for key in ("cn", "en"):
        account_ids = [int(row["id"]) for row in rows(conn, "SELECT id FROM douyinaccount WHERE region = ?", (key,))]
        by_region[key] = {
            "followers_gained": sum(gains.get(account_id, {}).get("followers_gained", 0) for account_id in account_ids),
            "roi_summary": _roi(conn, since, now_iso, key),
            "conversion_funnel": _funnel(conn, since, now_iso, key),
            "impressions": sum(int(row["impressions"]) for row in metrics if row["region"] == key),
            "engagements": sum(int(row["engagements"]) for row in metrics if row["region"] == key),
        }
    performance = pillar_performance(conn, since, now_iso, gains)
    return {
        "window_days": int(window_days), "since_iso": since, "generated_at": now_iso,
        "followers_gained": sum(item["followers_gained"] for item in by_region.values()),
        "followers_by_account": gains, "by_region": by_region,
        "roi_summary": _roi(conn, since, now_iso, region),
        "conversion_funnel": _funnel(conn, since, now_iso, region),
        "top_roi_works": _top_roi(conn, since, now_iso),
        "pillar_performance": performance,
        "follower_attribution": "按窗口内作品曝光分配的排期估算，不代表平台因果回报",
    }


def boost_mix(weights: dict, slots: dict, performance: dict, total_posts: int = 5) -> tuple[dict, dict]:
    if not any(float(item.get("net_revenue_usd", 0) or 0) != 0 or int(item.get("conversions", 0) or 0) for item in (performance or {}).values()):
        return weights, slots
    adjusted = {}
    for key in PILLARS:
        item = (performance or {}).get(key, {})
        business = max(0.0, float(item.get("net_revenue_usd", 0) or 0)) + max(0, int(item.get("conversions", 0) or 0))
        followers = max(0.0, float(item.get("attributed_followers", 0) or 0))
        adjusted[key] = float(weights.get(key, 0)) * (1.0 + min(0.20, business / 1000.0 + followers / 500.0))
    total = sum(adjusted.values()) or 1.0
    clipped = {key: max(0.10, min(0.60, value / total)) for key, value in adjusted.items()}
    rounded = {key: int(round(value / sum(clipped.values()) * 100)) for key, value in clipped.items()}
    if sum(rounded.values()) != 100:
        top = max(rounded, key=rounded.get)
        rounded[top] = max(0, rounded[top] + 100 - sum(rounded.values()))
    new_slots = {key: int(round(total_posts * rounded[key] / 100.0)) for key in PILLARS}
    while sum(new_slots.values()) < total_posts:
        new_slots[max(new_slots, key=new_slots.get)] += 1
    while sum(new_slots.values()) > total_posts:
        candidates = [key for key in PILLARS if new_slots[key] > 0]
        new_slots[min(candidates, key=new_slots.get)] -= 1
    return {key: rounded[key] / 100.0 for key in PILLARS}, new_slots


def contract(data: dict) -> dict:
    growth = data.get("growth", data)
    goals = growth.get("goals_progress", [])
    return {
        "followers_gained": int(growth.get("followers_gained", 0)),
        "by_region": {key: {"followers_gained": int(growth.get("by_region", {}).get(key, {}).get("followers_gained", 0)),
                            "roi_summary": growth.get("by_region", {}).get(key, {}).get("roi_summary", {})} for key in ("cn", "en")},
        "roi_summary": growth.get("roi_summary", {}),
        "conversion_funnel": growth.get("conversion_funnel", {}),
        "goals_progress": [{"id": item["id"], "period_label": item["period_label"], "actual": item["actual"], "progress": item["progress"]} for item in goals],
    }
