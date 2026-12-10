import httpx
import pytest
from fastapi import FastAPI

from app.local_access import LocalAccessMiddleware, loopback


app = FastAPI()


@app.get("/api/ping")
async def ping():
    return {"ok": True}


wrapped = LocalAccessMiddleware(app)


async def call(
    client_host: str,
    *,
    base_url: str = "http://127.0.0.1:8000",
    headers: dict | None = None,
):
    transport = httpx.ASGITransport(app=wrapped, client=(client_host, 50000))
    async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
        return await client.get("/api/ping", headers=headers or {})


@pytest.mark.unit
@pytest.mark.parametrize(
    "host, expected",
    [
        ("127.0.0.1", True),
        ("localhost", True),
        ("::1", True),
        ("::ffff:127.0.0.1", True),
        ("192.168.1.10", False),
        ("example.com", False),
        ("", False),
    ],
)
def test_loopback(host, expected):
    assert loopback(host) is expected


@pytest.mark.unit
@pytest.mark.asyncio
async def test_non_loopback_client_rejected():
    resp = await call("203.0.113.9")
    assert resp.status_code == 403
    assert "仅供本机使用" in resp.json()["detail"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_non_loopback_host_rejected():
    resp = await call("127.0.0.1", base_url="http://example.com:8000")
    assert resp.status_code == 403


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_host_port_rejected():
    messages: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/ping",
        "raw_path": b"/api/ping",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1:bad")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    await wrapped(scope, receive, send)

    assert messages[0]["status"] == 403
    body = b"".join(
        message.get("body", b"")
        for message in messages
        if message["type"] == "http.response.body"
    )
    assert "仅供本机使用" in body.decode()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_non_http_scope_passthrough():
    seen = {}

    async def inner(scope, receive, send):
        seen["type"] = scope["type"]

    async def receive():
        return {}

    async def send(message):
        pass

    await LocalAccessMiddleware(inner)({"type": "lifespan", "path": "/"}, receive, send)
    assert seen["type"] == "lifespan"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_origin_header_rejected():
    resp = await call("127.0.0.1", headers={"origin": "http://[bad"})
    assert resp.status_code == 403


@pytest.mark.unit
@pytest.mark.asyncio
async def test_static_response_keeps_default_cache_headers():
    static_app = FastAPI()

    @static_app.get("/static/x")
    async def static_x():
        return {"ok": True}

    transport = httpx.ASGITransport(
        app=LocalAccessMiddleware(static_app), client=("127.0.0.1", 50000)
    )
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        resp = await client.get("/static/x")
    assert resp.status_code == 200
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers.get("cache-control") != "no-store"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cross_site_api_rejected():
    resp = await call("127.0.0.1", headers={"sec-fetch-site": "cross-site"})
    assert resp.status_code == 403
    assert "同源" in resp.json()["detail"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cross_origin_header_rejected():
    resp = await call("127.0.0.1", headers={"origin": "http://evil.example"})
    assert resp.status_code == 403


@pytest.mark.unit
@pytest.mark.asyncio
async def test_same_origin_allowed_and_security_headers():
    resp = await call(
        "127.0.0.1",
        headers={
            "sec-fetch-site": "same-origin",
            "origin": "http://127.0.0.1:8000",
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "no-store"
