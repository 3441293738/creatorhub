"""Optional stdio MCP bridge calling local allowlisted CreatorHub read & opt-in action endpoints.

Start CreatorHub and enable MCP queries first. Optional write tools require explicitly
enabling `mcp_write_enabled` in CreatorHub's AI Assistant advanced settings.
Run in a separate Python environment with requirements-mcp.txt; this module never imports
app.main, opens the database, starts a browser, or invokes a paid model directly.
"""
from __future__ import annotations

import asyncio
import json
import os
from ipaddress import ip_address
from urllib.parse import urlsplit

import httpx

ALLOWED_READ_TOOLS = frozenset({
    "list_accounts",
    "list_tasks",
    "get_task",
    "get_metrics",
    "get_risk_events",
    "list_media_transcripts",
    "get_media_transcript",
    "search_media_hub",
    "list_copywriting_presets",
    "list_feed_works",
    "list_growth_alerts",
    "list_local_images",
    "inspect_local_image",
})
ALLOWED_WRITE_TOOLS = frozenset({
    "create_publish",
    "create_matrix_publish",
    "create_collection",
    "create_monitor",
    "create_comment_watch",
    "create_danmaku_watch",
    "create_feed_task",
    "create_growth_watch",
    "create_share_download",
    "create_transcript",
})
ALLOWED_TOOLS = ALLOWED_READ_TOOLS | ALLOWED_WRITE_TOOLS


def validate_base(value: str) -> str:
    value = value.rstrip("/")
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    try:
        local = ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if (
        not local
        or parsed.scheme not in {"http", "https"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("CREATORHUB_URL 须为本机回环地址，不含路径或凭据")
    parsed.port  # Validate malformed ports before creating a client.
    return value


async def local_request(base: str, method: str, path: str, arguments=None):
    try:
        async with httpx.AsyncClient(
            base_url=validate_base(base),
            timeout=65,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.request(method, path, json=arguments)
        if response.status_code != 200:
            detail = ""
            try:
                body = response.json()
                if isinstance(body, dict) and isinstance(body.get("detail"), str):
                    detail = f"：{body['detail'][:240]}"
            except Exception:
                pass
            raise ValueError(
                f"CreatorHub 返回 HTTP {response.status_code}{detail}；请检查本地服务、MCP 开关与工具参数"
            )
        return response.json()
    except httpx.HTTPError as exc:
        raise ValueError("连接本地 CreatorHub 失败，请先启动工作台服务") from exc


def build_server(base: str):
    import mcp.types as types
    from mcp.server.lowlevel import Server

    base = validate_base(base)
    server = Server("creatorhub")

    @server.list_tools()
    async def list_tools():
        definitions = await local_request(base, "GET", "/api/agent/tools")
        tools = []
        for tool in definitions:
            name = tool.get("name", "")
            if name not in ALLOWED_TOOLS:
                continue
            is_write = name in ALLOWED_WRITE_TOOLS or bool(tool.get("write"))
            tools.append(
                types.Tool(
                    name=name,
                    description=tool["description"],
                    inputSchema=tool["inputSchema"],
                    annotations=types.ToolAnnotations(
                        readOnlyHint=not is_write,
                        destructiveHint=False,
                        idempotentHint=not is_write and not tool.get("external"),
                        openWorldHint=is_write or bool(tool.get("external")),
                    ),
                )
            )
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict):
        if name not in ALLOWED_TOOLS:
            raise ValueError("MCP 未开放此工具")
        result = await local_request(base, "POST", "/api/agent/tools/" + name, arguments or {})
        return [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    return server


async def serve():
    from mcp.server.stdio import stdio_server

    server = build_server(os.environ.get("CREATORHUB_URL") or os.environ.get("CREATORHUB_BASE_URL") or "http://127.0.0.1:8000")
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve())
