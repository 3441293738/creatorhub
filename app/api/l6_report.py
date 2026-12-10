"""L6 three-surface reports backed by the same local SQLite snapshot."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.db import get_session
from app.services.l6_snapshot import build_l6_snapshot, render_daily_markdown, render_l6_html

router = APIRouter()


@router.get("/api/l6/report/snapshot")
def l6_snapshot(window_days: int = Query(7, ge=1, le=365), region: Literal["all", "cn", "en"] = "all"):
    with get_session() as session:
        return build_l6_snapshot(session, window_days=window_days, region=region)


@router.get("/api/l6/report/render")
def l6_render(format: Literal["dashboard_html", "daily_md", "daily_html"] = "dashboard_html", window_days: int = Query(7, ge=1, le=365), region: Literal["all", "cn", "en"] = "all"):
    with get_session() as session:
        snapshot = build_l6_snapshot(session, window_days=window_days, region=region)
    if format == "daily_md":
        return PlainTextResponse(render_daily_markdown(snapshot), media_type="text/markdown; charset=utf-8")
    return HTMLResponse(render_l6_html(snapshot, daily=format == "daily_html"))
