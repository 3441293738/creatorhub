import httpx
import pytest


@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
@pytest.mark.e2e
async def test_index_page_opens():
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    body = response.text
    assert "<html" in body.lower()
    assert "/static/app.js" in body
    cache_control = response.headers.get("cache-control", "")
    assert "no-store" in cache_control or "no-cache" in cache_control


@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
@pytest.mark.e2e
async def test_static_assets_open():
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        index = await client.get("/static/index.html")
        script = await client.get("/static/app.js")
        styles = await client.get("/static/appearance.css")

    assert index.status_code == 200
    assert "text/html" in index.headers["content-type"]
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert styles.status_code == 200
    assert "css" in styles.headers["content-type"]


@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
@pytest.mark.e2e
async def test_unknown_page_returns_404():
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/definitely-not-a-page")

    assert response.status_code == 404


@pytest.mark.filterwarnings("ignore:datetime.datetime.utcnow:DeprecationWarning")
@pytest.mark.e2e
async def test_desktop_mode_rewrites_guide_base(monkeypatch):
    monkeypatch.setenv("CREATORHUB_DESKTOP", "1")
    from app.main import create_app

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert 'data-guide-base="/guide/"' in response.text
