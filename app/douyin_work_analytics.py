"""逐页同步本账号抖音作品分析，沿用引擎的读操作风控。"""
from __future__ import annotations

from functools import partial
from urllib.parse import quote

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlmodel import select

from .browser.douyin_auth import CREATOR_LOGIN_ERROR
from .browser.douyin_work_analytics import capture_work_analytics_page
from .db import get_session
from .models import AccountWork, DouyinAccount
from .platforms.douyin.work_analytics import parse_work_analytics, recent_item_ids, responses_for_work, successful
from .risk import OperationKind
from .work_analytics_store import save_creator_analytics, save_work_analytics


class WorkAnalyticsSyncRequest(BaseModel):
    item_ids: list[str] | None = Field(default=None, min_length=1)
    recent: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def one_selection(self):
        if self.item_ids is not None and self.recent is not None:
            raise ValueError("item_ids 和 recent 只能选一项")
        return self


def _sync_target(account_id: int, selection: WorkAnalyticsSyncRequest, engine, browser):
    with get_session() as session:
        account = session.get(DouyinAccount, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        if account.platform != "douyin":
            raise HTTPException(400, "作品分析仅支持抖音账号")
        if account.status == "invalid":
            raise HTTPException(400, CREATOR_LOGIN_ERROR)
        if engine._proxy_bad(account):
            raise HTTPException(400, "账号代理不可用")
        identity = browser.identity_for(account)
        if selection.recent is not None:
            return identity, []
        query = (select(AccountWork.item_id).distinct()
                 .where(AccountWork.account_id == account_id, AccountWork.platform == "douyin")
                 .order_by(AccountWork.create_time.desc(), AccountWork.id.desc()))
        if selection.item_ids is not None:
            query = query.where(AccountWork.item_id.in_(selection.item_ids))
        ids = session.exec(query).all()
        if selection.item_ids is not None and (unknown := set(selection.item_ids) - set(ids)):
            raise HTTPException(400, f"作品不在本账号的作品列表中: {', '.join(sorted(unknown))}")
        if not ids:
            raise HTTPException(400, "请先同步本账号作品")
        return identity, ids


def _deferred_result(result: dict, error: str) -> dict:
    return {**result, "skipped": True, "reason": error.split(":", 1)[1]}


async def _sync_details(page, read, account_id, item_ids, detail_url, initial):
    result = _sync_counts()
    for item_id in item_ids:
        url = detail_url.replace("{item_id}", quote(item_id, safe=""))
        responses, error = await read(
            partial(capture_work_analytics_page, page, url, item_id), wait_for_pacing=True)
        if error.startswith("risk_deferred:"):
            return _deferred_result(result, error)
        if error:
            raise HTTPException(400, error)
        work_responses = responses_for_work(responses + initial, item_id)
        metrics = parse_work_analytics(work_responses, item_id)
        if not metrics:
            result["missing_item_ids"].append(item_id)
            continue
        if not any(response["page"] == "detail" and successful(response) for response in work_responses):
            result["list_only_item_ids"].append(item_id)
        result["added"] += save_work_analytics(account_id, item_id, metrics, work_responses)
        result["fetched"] += 1
    if not result["fetched"]:
        raise HTTPException(400, "未拦截到作品分析数据，请检查创作者中心作品分析页 URL")
    return result


def _sync_counts() -> dict:
    return {"ok": True, "fetched": 0, "added": 0,
            "missing_item_ids": [], "list_only_item_ids": []}


async def sync_work_analytics(account_id: int, selection: WorkAnalyticsSyncRequest,
                              engine, browser, config) -> dict:
    if engine is None or browser is None:
        raise HTTPException(503, "引擎或浏览器未就绪")
    identity, item_ids = _sync_target(account_id, selection, engine, browser)
    detail_url = config.creator_work_analytics_detail_url
    if "{item_id}" not in detail_url:
        raise HTTPException(400, "作品分析详情页 URL 必须包含 {item_id}")
    read = partial(engine.guarded_read_pair, account_id, OperationKind.READ_HEAVY,
                   f"account-work-analytics:{account_id}", empty_result=[])
    page = None

    async def fetch_list():
        nonlocal page
        page = await browser.new_page(identity, config.block_media_resources)
        return await capture_work_analytics_page(page, config.creator_work_analytics_url)

    try:
        # 同步是用户主动发起的，遇到操作节奏就等到可用，而不是整次跳过
        initial, error = await read(fetch_list, wait_for_pacing=True)
        if error.startswith("risk_deferred:"):
            return _deferred_result(_sync_counts(), error)
        if error:
            raise HTTPException(400, error)
        if initial:
            save_creator_analytics(account_id, initial)
        if selection.recent is not None:
            item_ids = recent_item_ids(initial, selection.recent)
        return await _sync_details(page, read, account_id, item_ids, detail_url, initial)
    finally:
        if page is not None:
            await page.close()
