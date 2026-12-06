import os

import pytest

os.environ.update(
    {
        "DEV_MODE": "true",
        "BOT_TOKEN": "",
        "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
        "YOOKASSA_SHOP_ID": "",
        "YOOKASSA_SECRET_KEY": "",
        "AI_BASE_URL": "",
        "PUBLIC_URL": "https://dobor.test",
    }
)

from app import db  # noqa: E402
from app.config import get_settings  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_settings(monkeypatch):
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def database(tmp_path):
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    await db.create_tables()
    yield db
    await db.dispose()


@pytest.fixture
async def client(database):
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers={"X-Dev-User-Id": "42"}) as c:
        yield c


ONBOARDING = {
    "consent_offer": True,
    "consent_personal_data": True,
    "goal_mode": "lose",
    "sex": "f",
    "age": 42,
    "height_cm": 165,
    "weight_kg": 92,
    "target_weight_kg": 70,
    "activity": "low",
    "restrictions": ["fish"],
    "tz_offset_min": 180,
}


@pytest.fixture
async def onboarded(client):
    r = await client.post("/api/onboarding", json=ONBOARDING)
    assert r.status_code == 200, r.text
    return r.json()
