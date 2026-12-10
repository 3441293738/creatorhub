"""L5 RSI policy, local-only cycles and rendered operating playbook."""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from app.db import get_session
from app.local_access import local_request
from app.services.rsi_cycle_log import run_rsi_cycle
from app.services.rsi_policy import PolicyIn, policy_dict, rsi_state, upsert_policy

router = APIRouter()


def playbook_path() -> Path:
    repository_root = Path(__file__).resolve().parents[2]
    bundled = Path(getattr(sys, "_MEIPASS", repository_root)) / "RSI-PLAYBOOK.md"
    return bundled if bundled.is_file() else repository_root / "RSI-PLAYBOOK.md"


class CycleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_key: str = "wangpo-default"
    dry_run: bool = False


def _inline(value: str) -> str:
    escaped = html.escape(value)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)


def render_playbook(markdown: str) -> str:
    parts, paragraph, code, in_list = [], [], False, False
    def flush_paragraph():
        if paragraph:
            parts.append("<p>" + " ".join(_inline(item) for item in paragraph) + "</p>")
            paragraph.clear()
    def close_list():
        nonlocal in_list
        if in_list:
            parts.append("</ul>")
            in_list = False
    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            flush_paragraph(); close_list()
            parts.append("<pre><code>" if not code else "</code></pre>")
            code = not code
            continue
        if code:
            parts.append(html.escape(raw) + "\n")
            continue
        if not line:
            flush_paragraph(); close_list()
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", line)
        if heading:
            flush_paragraph(); close_list()
            level = len(heading.group(1)) + 1
            parts.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        elif line.startswith("- "):
            flush_paragraph()
            if not in_list:
                parts.append("<ul>"); in_list = True
            parts.append("<li>" + _inline(line[2:]) + "</li>")
        elif line.startswith("> "):
            flush_paragraph(); close_list()
            parts.append("<blockquote>" + _inline(line[2:]) + "</blockquote>")
        else:
            close_list(); paragraph.append(line)
    flush_paragraph(); close_list()
    if code:
        parts.append("</code></pre>")
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RSI Playbook</title><style>
body{max-width:920px;margin:40px auto;padding:0 24px;font:15px/1.75 system-ui,-apple-system,sans-serif;color:#20242c;background:#f6f7f9}main{padding:32px;background:#fff;border:1px solid #dde1e7;border-radius:16px}h1,h2,h3{line-height:1.3}h2{margin-top:32px;border-bottom:1px solid #e5e7eb;padding-bottom:8px}code{background:#f0f2f5;padding:2px 5px;border-radius:4px}pre{overflow:auto;padding:16px;background:#171a21;color:#e8ecf4;border-radius:10px}pre code{background:none;padding:0}blockquote{margin:16px 0;padding:8px 16px;border-left:4px solid #9a6a3b;background:#faf6ef}a{color:#76502d}</style></head><body><main>""" + "".join(parts) + "</main></body></html>"


@router.get("/api/l5/rsi/state")
def get_rsi_state():
    with get_session() as session:
        return rsi_state(session)


@router.post("/api/l5/rsi/cycle")
def trigger_rsi_cycle(body: CycleIn, request: Request):
    if not local_request(request):
        raise HTTPException(403, "RSI 周期仅限本机回环触发")
    with get_session() as session:
        try:
            return run_rsi_cycle(session, trigger_kind="manual", dry_run=body.dry_run)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/api/l5/rsi/policy")
def save_rsi_policy(body: PolicyIn, request: Request):
    if not local_request(request):
        raise HTTPException(403, "RSI 策略仅限本机回环修改")
    with get_session() as session:
        try:
            policy = upsert_policy(session, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True, "policy": policy_dict(policy)}


@router.get("/api/l5/rsi/playbook", response_class=HTMLResponse)
def get_rsi_playbook():
    path = playbook_path()
    if not path.is_file():
        raise HTTPException(404, "RSI-PLAYBOOK.md 不存在")
    return HTMLResponse(render_playbook(path.read_text(encoding="utf-8")))
