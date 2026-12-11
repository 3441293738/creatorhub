"""FastAPI 业务路由注册表：按领域挂载全部子路由与 AI 助手路由。

Phase 3：路由模块改为在 ``register_routes()`` 内按需导入，
``import app.api`` 不再加载任何平台、引擎或浏览器实现。
"""
from __future__ import annotations

from fastapi import FastAPI, Request


async def _agent_create_collection(payload: dict, request: Request):
    from . import collections

    return await collections.create_keyword_collection(
        collections.KeywordCollectionIn(**payload), request=request
    )


async def _agent_create_monitor(payload: dict, request: Request):
    from . import monitors

    return await monitors.add_monitor(
        monitors.TargetIn(**payload), request=request
    )


def register_routes(app: FastAPI) -> None:
    """按业务域挂载全部 HTTP 路由，保持原有 URL 契约与执行语义不变。"""
    from ..agent.api import create_router as create_agent_router
    from . import (
        account_actions,
        account_browser,
        accounts,
        account_works,
        announcements,
        browser_runtimes,
        channels,
        collections,
        comments,
        comment_rules,
        community,
        contents,
        danmaku,
        diagnostics,
        douyin_cli,
        follows,
        growth_watches,
        login,
        matrix,
        messages,
        monitors,
        notifications,
        pages,
        platform_tools,
        progress,
        proxies,
        published_notes,
        publishing,
        remix,
        reports,
        risk_control,
        settings,
        share_downloads,
        task_queue,
        transcripts,
        workbench,
    )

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
            }
        )
    )
