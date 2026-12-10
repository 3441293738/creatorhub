import httpx
import pytest
from fastapi import FastAPI

from app.api.pages import router


app = FastAPI()
app.include_router(router)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_index_serves_workbench_html():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "<html" in response.text.lower()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_index_desktop_mode_and_asset_versioning(tmp_path, monkeypatch):
    from app.api import pages

    (tmp_path / "index.html").write_text(
        '<html data-guide-base="https://3441293738.github.io/creatorhub/guide/">'
        '<script src="/static/app.js"></script></html>',
        encoding="utf-8",
    )
    (tmp_path / "app.js").write_text("//", encoding="utf-8")
    monkeypatch.setattr(pages.app_runtime, "WEB_DIR", tmp_path)
    monkeypatch.setenv("CREATORHUB_DESKTOP", "1")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert 'data-guide-base="/guide/"' in response.text
    assert "/static/app.js?v=" in response.text
