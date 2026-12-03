"""创作者中心分析快照的 SQLite 读写。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import select

from .db import get_session
from .models import AccountCreatorAnalytics, AccountWork, AccountWorkAnalytics, DouyinAccount
from .platforms.douyin.work_analytics import AnalyticsResponse, parse_fans_portrait, parse_work_analytics
from .scheduling import utc_iso


_WORK_JSON = ("retention", "traffic_sources", "audience", "search_terms", "daily_trend")


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _fetched_at() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def save_work_analytics(account_id: int, item_id: str, responses: list[AnalyticsResponse]) -> int:
    metrics = parse_work_analytics(responses, item_id)
    for field in _WORK_JSON:
        if field in metrics:
            metrics[f"{field}_json"] = _dump(metrics.pop(field))
    row = AccountWorkAnalytics(account_id=account_id, item_id=item_id,
                               fetched_at=_fetched_at(), raw_json=_dump(responses), **metrics)
    values = row.model_dump(exclude={"id"})
    table = AccountWorkAnalytics.__table__
    with get_session() as session:
        added = session.execute(insert(table).values(**values)
                                .on_conflict_do_nothing(index_elements=["account_id", "item_id"]))
        if not added.rowcount:
            session.execute(table.update().where(
                table.c.account_id == account_id, table.c.item_id == item_id).values(**values))
        session.commit()
        return added.rowcount


def save_creator_analytics(account_id: int, responses: list[AnalyticsResponse]) -> None:
    portrait = next((portrait for response in reversed(responses)
                     if (portrait := parse_fans_portrait(response)) is not None), None)
    values = {
        "account_id": account_id,
        "fetched_at": _fetched_at(),
        "fans_portrait_json": _dump(portrait) if portrait is not None else None,
        "raw_json": _dump(responses),
    }
    with get_session() as session:
        session.execute(insert(AccountCreatorAnalytics.__table__).values(**values)
                        .on_conflict_do_update(index_elements=["account_id"], set_=values))
        session.commit()


def _snapshot_dict(row, fields) -> dict:
    result = row.model_dump(exclude={"id"})
    result["fetched_at"] = utc_iso(row.fetched_at)
    for field in (*fields, "raw"):
        value = result.pop(f"{field}_json")
        result[field] = json.loads(value) if value is not None else None
    return result


def get_work_analytics(work_id: int) -> dict:
    with get_session() as session:
        work = session.get(AccountWork, work_id)
        if work is None or work.platform != "douyin":
            raise HTTPException(404, "抖音作品不存在")
        row = session.exec(select(AccountWorkAnalytics).where(
            AccountWorkAnalytics.account_id == work.account_id,
            AccountWorkAnalytics.item_id == work.item_id)).first()
        if row is None:
            raise HTTPException(404, "作品分析尚未同步")
        return {**_snapshot_dict(row, _WORK_JSON), "work_id": work_id}


def list_work_analytics(account_id: int) -> dict:
    with get_session() as session:
        if session.get(DouyinAccount, account_id) is None:
            raise HTTPException(404, "账号不存在")
        works = session.exec(select(AccountWorkAnalytics, AccountWork.id)
                             .join(AccountWork, (AccountWork.account_id == AccountWorkAnalytics.account_id)
                                   & (AccountWork.item_id == AccountWorkAnalytics.item_id))
                             .where(AccountWorkAnalytics.account_id == account_id,
                                    AccountWork.platform == "douyin")
                             .order_by(AccountWork.create_time.desc(), AccountWork.id.desc())).all()
        account = session.get(AccountCreatorAnalytics, account_id)
        return {
            "works": [{**_snapshot_dict(row, _WORK_JSON), "work_id": work_id}
                      for row, work_id in works],
            "account_analytics": _snapshot_dict(account, ("fans_portrait",)) if account else None,
        }
