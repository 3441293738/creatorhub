"""逐词执行账号重读并保存抖音指数快照。"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import partial
from typing import Annotated
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import select

from .browser.douyin_index import (
    INDEX_HOST, INDEX_LOGIN_MESSAGE, INDEX_LOGIN_REQUIRED, capture_douyin_index, is_index_url,
)
from .db import get_session
from .models import DouyinAccount, DouyinIndexSnapshot
from .platforms.douyin.index import parse_douyin_index
from .risk import OperationKind
from .scheduling import utc_iso


IndexKeyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class DouyinIndexQuery(BaseModel):
    account_id: int
    keywords: list[IndexKeyword] = Field(min_length=1, max_length=10)


def _index_identity(account_id, engine, browser):
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        if account.platform != "douyin" or account.status == "invalid":
            raise HTTPException(400, "请选择有效的抖音登录账号")
        if engine._proxy_bad(account):
            raise HTTPException(400, "账号代理不可用")
        return browser.identity_for(account)


def _snapshot_dict(row: DouyinIndexSnapshot) -> dict:
    result = row.model_dump(exclude={"id", "raw_json"})
    return {**result, "queried_at": utc_iso(row.queried_at), "raw": row.raw_json}


def _save_snapshot(account_id: int, keyword: str, responses: list[dict]) -> dict:
    now = datetime.now(timezone.utc)
    query_day = now.astimezone(ZoneInfo("Asia/Shanghai")).date()
    row = DouyinIndexSnapshot(account_id=account_id, keyword=keyword, raw_json=responses,
                              queried_at=now.replace(tzinfo=None),
                              **parse_douyin_index(responses, keyword, query_day))
    with get_session() as session:
        session.add(row)
        session.commit()
        session.refresh(row)
        return _snapshot_dict(row)


def latest_douyin_index(keyword: str) -> dict:
    with get_session() as session:
        row = session.exec(select(DouyinIndexSnapshot).where(DouyinIndexSnapshot.keyword == keyword)
                           .order_by(DouyinIndexSnapshot.queried_at.desc(),
                                     DouyinIndexSnapshot.id.desc()).limit(1)).first()
        if row is None:
            raise HTTPException(404, "该关键词尚无抖音指数查询结果")
        return _snapshot_dict(row)


async def query_douyin_index(body: DouyinIndexQuery, engine, browser, config) -> dict:
    if engine is None or browser is None:
        raise HTTPException(503, "引擎或浏览器未就绪")
    template = config.douyin_index_url
    if "{keyword}" not in template or not is_index_url(template):
        raise HTTPException(400, f"指数页 URL 必须使用 https://{INDEX_HOST} 并包含 {{keyword}}")
    identity = _index_identity(body.account_id, engine, browser)
    results = []
    for keyword in body.keywords:
        url = template.replace("{keyword}", quote(keyword, safe=""))
        capture = partial(capture_douyin_index, browser, identity, url, config.block_media_resources)
        responses, error = await engine.guarded_read_pair(
            body.account_id, OperationKind.READ_HEAVY, f"douyin-index:{body.account_id}",
            capture, empty_result=[], wait_for_pacing=bool(results))
        # 指数站单独登录，不能让风控把它当作抖音主站 Cookie 失效。
        if error == INDEX_LOGIN_REQUIRED:
            raise HTTPException(400, INDEX_LOGIN_MESSAGE)
        if error:
            raise HTTPException(400, error)
        results.append(_save_snapshot(body.account_id, keyword, responses))
    return {"results": results}
