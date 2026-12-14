"""FastAPI 业务路由注册表：按领域挂载全部子路由与 AI 助手路由。"""
from __future__ import annotations

from fastapi import FastAPI, Request

from ..agent.api import create_router as create_agent_router
from ..services.collections import KeywordCollectionIn
from . import login
from . import contents
from . import workbench
from . import matrix
from . import channels
from . import douyin_cli
from . import accounts
from . import progress
from . import task_queue
from . import risk_control
from . import browser_runtimes
from . import account_works
from . import follows
from . import messages
from . import account_actions
from . import account_browser
from . import proxies
from . import settings
from . import diagnostics
from . import share_downloads
from . import platform_tools
from . import collections
from . import feed_collections
from . import monitors
from . import growth_watches
from . import reports
from . import comments
from . import danmaku
from . import publishing
from . import published_notes
from . import comment_rules
from . import community
from . import notifications
from . import announcements
from . import transcripts
from . import remix
from . import pages


async def _agent_create_collection(payload: dict, request: Request):
    return await collections.create_keyword_collection(
        KeywordCollectionIn(**payload), request=request
    )


async def _agent_create_monitor(payload: dict, request: Request):
    return await monitors.add_monitor(
        monitors.TargetIn(**payload), request=request
    )


async def _agent_create_comment_watch(payload: dict, _request: Request):
    return await comments.add_watch(comments.WatchIn(**payload))


async def _agent_create_danmaku_watch(payload: dict, _request: Request):
    return await danmaku.add_danmaku_watch(danmaku.DanmakuWatchIn(**payload))


async def _agent_create_feed_task(payload: dict, _request: Request):
    return await feed_collections.create_feed_task(feed_collections.FeedTaskCreateIn(**payload))


async def _agent_create_growth_watch(payload: dict, _request: Request):
    result = await growth_watches.create_growth_watch(growth_watches.GrowthWatchCreate(**payload))
    return {**result, "id": result["item"]["id"]}


async def _agent_create_share_download(payload: dict, _request: Request):
    result = await share_downloads.create_share_download_job(share_downloads.ShareDownloadIn(**payload))
    return {**result, "id": result["job_id"]}


async def _agent_create_transcript(payload: dict, _request: Request):
    res = await transcripts.extract_transcript_endpoint(transcripts.ExtractRequestIn(**payload))
    tr = res.get("transcript") if isinstance(res, dict) else None
    if isinstance(tr, dict):
        return {
            **res,
            "id": tr.get("id"),
            "platform": tr.get("platform", ""),
            "status": tr.get("status", "queued"),
        }
    return res


async def _agent_create_publish(payload: dict, request: Request):
    return await publishing.add_publish(publishing.PublishIn(**payload), request=request)


async def _agent_create_matrix_publish(payload: dict, request: Request):
    res = await matrix.create_matrix_batch_publish(matrix.MatrixBatchPublishIn(**payload, require_all=True), request=request)
    tasks = res.get("tasks") or []
    ids = [str(item.get("id")) for item in tasks if isinstance(item, dict) and item.get("id") is not None]
    return {
        **res,
        "id": ",".join(ids) if ids else "batch",
        "platform": tasks[0].get("platform", "") if len(tasks) == 1 else "",
        "status": tasks[0].get("status", "created") if len(tasks) == 1 else "created",
    }


def _agent_publish_check(step):
    if step.kind == "create_publish":
        return publishing.preflight_single(publishing.PublishIn(**step.payload()))
    return matrix.preflight_matrix(matrix.MatrixBatchPublishIn(**step.payload()))


def register_routes(app: FastAPI) -> None:
    """按业务域挂载全部 HTTP 路由，保持原有 URL 契约与执行语义不变。"""
    app.include_router(login.router)
    app.include_router(contents.router)
    app.include_router(workbench.router)
    app.include_router(matrix.router)
    app.include_router(channels.router)
    app.include_router(douyin_cli.router)
    app.include_router(accounts.router)
    app.include_router(progress.router)
    app.include_router(task_queue.router)
    app.include_router(risk_control.router)
    app.include_router(browser_runtimes.router)
    app.include_router(account_works.router)
    app.include_router(follows.router)
    app.include_router(messages.router)
    app.include_router(account_actions.router)
    app.include_router(account_browser.router)
    app.include_router(proxies.router)
    app.include_router(settings.router)
    app.include_router(diagnostics.router)
    app.include_router(share_downloads.router)
    app.include_router(platform_tools.router)
    app.include_router(collections.router)
    app.include_router(feed_collections.router)
    app.include_router(monitors.router)
    app.include_router(growth_watches.router)
    app.include_router(reports.router)
    app.include_router(comments.router)
    app.include_router(danmaku.router)
    app.include_router(publishing.router)
    app.include_router(published_notes.router)
    app.include_router(comment_rules.router)
    app.include_router(community.router)
    app.include_router(notifications.router)
    app.include_router(announcements.router)
    app.include_router(transcripts.router)
    app.include_router(remix.router)
    app.include_router(pages.router)
    app.include_router(
        create_agent_router(
            {
                "create_collection": _agent_create_collection,
                "create_monitor": _agent_create_monitor,
                "create_comment_watch": _agent_create_comment_watch,
                "create_danmaku_watch": _agent_create_danmaku_watch,
                "create_feed_task": _agent_create_feed_task,
                "create_growth_watch": _agent_create_growth_watch,
                "create_share_download": _agent_create_share_download,
                "create_transcript": _agent_create_transcript,
                "create_publish": _agent_create_publish,
                "create_matrix_publish": _agent_create_matrix_publish,
            },
            publish_check=_agent_publish_check,
        )
    )
