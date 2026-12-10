"""王婆 Autopilot 的只读 X 运营总览，不读取正文、凭据或会话字段。"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3

from fastapi import APIRouter, HTTPException

from app.services.wangpo_oauth import OAuthAuthError, OAuthSyncError, sync_x_account

router = APIRouter()

DEFAULT_DB_PATH = Path("/Users/zone/.local/share/wangpo-autopilot/wangpo.db")
TABLE_FIELDS = {
    "campaigns": (
        "id", "title", "name", "status", "state", "created_at", "updated_at",
    ),
    "variants": (
        "id", "campaign_id", "kind", "type", "format", "status", "state",
        "created_at", "updated_at",
    ),
    "delivery_targets": (
        "id", "campaign_id", "variant_id", "platform", "kind", "type", "format",
        "status", "state", "scheduled_at", "published_at", "created_at", "updated_at",
        "remote_id", "remote_url", "post_id", "article_id", "error_code", "error_kind",
    ),
    "post_metrics_snapshots": (
        "id", "delivery_target_id", "target_id", "post_id", "captured_at", "created_at",
        "likes", "replies", "reposts", "retweets", "quotes", "bookmarks", "impressions",
        "views", "engagements",
    ),
}
AMOUNT_FIELDS = ("amount_usd", "cost_usd", "spend_usd", "total_usd", "price_usd")
TIME_FIELDS = ("created_at", "timestamp", "created_on", "inserted_at")
STATUS_FIELDS = ("status", "state")


def _empty_overview() -> dict:
    stats = lambda: {"total": 0, "today": 0, "by_status": {}}
    return {
        "available": False,
        "campaigns": [],
        "variants": [],
        "targets": [],
        "spend_today_usd": 0.0,
        "spend_total_usd": 0.0,
        "metrics": [],
        "summary": {"campaigns": stats(), "variants": stats(), "targets": stats()},
    }


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _first(columns: set[str], candidates: tuple[str, ...]) -> str | None:
    return next((name for name in candidates if name in columns), None)


def _recent_rows(connection: sqlite3.Connection, table: str, limit: int) -> list[dict]:
    columns = _columns(connection, table)
    selected = [name for name in TABLE_FIELDS[table] if name in columns]
    if not selected:
        return []
    time_column = _first(columns, TIME_FIELDS + ("captured_at", "published_at"))
    order = f'"{time_column}" DESC' if time_column else ('"id" DESC' if "id" in columns else "rowid DESC")
    projection = ", ".join(f'"{name}"' for name in selected)
    rows = connection.execute(
        f'SELECT {projection} FROM "{table}" ORDER BY {order} LIMIT ?', (limit,)
    ).fetchall()
    return [dict(row) for row in rows]


def _day_expression(column: str) -> str:
    return (
        f'CASE WHEN typeof("{column}") IN (\'integer\', \'real\') '
        f'THEN date("{column}", \'unixepoch\', \'localtime\') '
        f'ELSE date("{column}", \'localtime\') END'
    )


def _stats(connection: sqlite3.Connection, table: str) -> dict:
    columns = _columns(connection, table)
    if not columns:
        return {"total": 0, "today": 0, "by_status": {}}
    total = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    time_column = _first(columns, TIME_FIELDS)
    today = 0
    if time_column:
        today = int(connection.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE {_day_expression(time_column)} = date(\'now\', \'localtime\')'
        ).fetchone()[0])
    by_status: dict[str, dict[str, int]] = {}
    status_column = _first(columns, STATUS_FIELDS)
    if status_column:
        rows = connection.execute(
            f'SELECT COALESCE("{status_column}", \'\'), COUNT(*) FROM "{table}" GROUP BY "{status_column}"'
        ).fetchall()
        for status, count in rows:
            by_status[str(status or "unknown")] = {"total": int(count), "today": 0}
        if time_column:
            rows = connection.execute(
                f'SELECT COALESCE("{status_column}", \'\'), COUNT(*) FROM "{table}" '
                f'WHERE {_day_expression(time_column)} = date(\'now\', \'localtime\') GROUP BY "{status_column}"'
            ).fetchall()
            for status, count in rows:
                by_status[str(status or "unknown")]["today"] = int(count)
    return {"total": total, "today": today, "by_status": by_status}


def _spend(connection: sqlite3.Connection, table: str = "api_spend_ledger") -> tuple[float, float]:
    columns = _columns(connection, table)
    amount_column = _first(columns, AMOUNT_FIELDS)
    if not amount_column:
        return 0.0, 0.0
    time_column = _first(columns, TIME_FIELDS)
    today_expression = _day_expression(time_column) if time_column else "''"
    row = connection.execute(
        f'SELECT COALESCE(SUM("{amount_column}"), 0.0), '
        f'COALESCE(SUM(CASE WHEN {today_expression} = date(\'now\', \'localtime\') '
        f'THEN "{amount_column}" ELSE 0.0 END), 0.0) FROM "{table}"'
    ).fetchone()
    return float(row[0]), float(row[1])


def _merged_overview(connection: sqlite3.Connection) -> dict:
    spend_total, spend_today = _spend(connection, "wp_api_spend_ledger")
    campaigns = [dict(row) for row in connection.execute(
        "SELECT id, title, status, region, content_format, created_at, updated_at "
        "FROM content_asset ORDER BY created_at DESC LIMIT 20"
    ).fetchall()]
    variants = [dict(row) for row in connection.execute(
        "SELECT id, asset_id AS campaign_id, platform AS kind, target_format AS format, "
        "status, region, created_at, updated_at FROM content_variant ORDER BY created_at DESC LIMIT 30"
    ).fetchall()]
    targets = [dict(row) for row in connection.execute(
        "SELECT j.id, j.variant_id, j.platform, j.execution_channel AS kind, "
        "j.state AS status, j.scheduled_at, j.published_at, j.created_at, j.updated_at, "
        "j.remote_post_id AS post_id, j.remote_url, j.region, j.account_id, "
        "a.douyin_id AS account_handle FROM dispatch_job j "
        "LEFT JOIN douyinaccount a ON a.id = j.account_id "
        "ORDER BY j.created_at DESC LIMIT 100"
    ).fetchall()]
    metrics = [dict(row) for row in connection.execute(
        "SELECT id, dispatch_job_id AS delivery_target_id, remote_post_id AS post_id, "
        "captured_at, likes, comments AS replies, shares AS reposts, saves AS bookmarks, "
        "impressions, region, content_format FROM work_metrics_snapshot "
        "ORDER BY captured_at DESC LIMIT 20"
    ).fetchall()]
    return {
        "available": True,
        "campaigns": campaigns,
        "variants": variants,
        "targets": targets,
        "spend_today_usd": spend_today,
        "spend_total_usd": spend_total,
        "metrics": metrics,
        "summary": {
            "campaigns": _stats(connection, "content_asset"),
            "variants": _stats(connection, "content_variant"),
            "targets": _stats(connection, "dispatch_job"),
        },
    }


@router.post("/api/wangpo/sync-x-account")
async def wangpo_sync_x_account() -> dict:
    try:
        return await sync_x_account()
    except OAuthAuthError as exc:
        raise HTTPException(401, "X OAuth2 授权已失效，请在 wangpo-autopilot 重新授权") from exc
    except OAuthSyncError as exc:
        raise HTTPException(503, f"X OAuth2 同步暂不可用：{exc}") from exc
    except Exception as exc:
        raise HTTPException(503, "X OAuth2 同步暂不可用，请稍后重试") from exc


@router.get("/api/wangpo/overview")
def wangpo_overview() -> dict:
    db_path = Path(os.environ.get("WANGPO_HUB_DB") or os.environ.get("WANGPO_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()
    if not db_path.is_file():
        return _empty_overview()
    connection = None
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        if os.environ.get("WANGPO_HUB_DB") or _columns(connection, "dispatch_job"):
            return _merged_overview(connection)
        present = {
            table for table in (*TABLE_FIELDS, "api_spend_ledger")
            if _columns(connection, table)
        }
        if not present:
            return _empty_overview()
        spend_total, spend_today = _spend(connection)
        return {
            "available": True,
            "campaigns": _recent_rows(connection, "campaigns", 20) if "campaigns" in present else [],
            "variants": _recent_rows(connection, "variants", 30) if "variants" in present else [],
            "targets": _recent_rows(connection, "delivery_targets", 100) if "delivery_targets" in present else [],
            "spend_today_usd": spend_today,
            "spend_total_usd": spend_total,
            "metrics": _recent_rows(connection, "post_metrics_snapshots", 20) if "post_metrics_snapshots" in present else [],
            "summary": {
                key: _stats(connection, table) if table in present else {"total": 0, "today": 0, "by_status": {}}
                for key, table in (("campaigns", "campaigns"), ("variants", "variants"), ("targets", "delivery_targets"))
            },
        }
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return _empty_overview()
    finally:
        if connection is not None:
            connection.close()
