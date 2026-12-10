import httpx
import pytest
from fastapi import FastAPI

from app.api.pages import router


app = FastAPI()
app.include_router(router)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_health_endpoint():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
