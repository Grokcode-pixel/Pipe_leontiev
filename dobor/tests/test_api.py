from datetime import timedelta

import pytest

from app import db
from app.models import User, utcnow
from tests.conftest import ONBOARDING


async def test_requires_onboarding(client):
    r = await client.get("/api/me")
    assert r.status_code == 200
    assert r.json()["onboarded"] is False
    assert (await client.get("/api/day")).status_code == 409


async def test_onboarding_requires_consents(client):
    r = await client.post("/api/onboarding", json={**ONBOARDING, "consent_personal_data": False})
    assert r.status_code == 422


async def test_onboarding_rejects_minor(client):
    r = await client.post("/api/onboarding", json={**ONBOARDING, "age": 15})
    assert r.status_code == 422
    assert "18" in r.json()["detail"]


async def test_onboarding_sets_targets_and_trial(onboarded):
    assert onboarded["onboarded"]
    assert onboarded["targets"]["protein_g"] > 60
    assert onboarded["access"]["trial_active"]
    assert onboarded["access"]["has_access"]


async def test_food_flow(client, onboarded):
    parsed = (await client.post("/api/food/parse", json={"text": "2 яйца и творог 0% 150 г"})).json()
    assert [i["food_id"] for i in parsed["items"]] == ["egg", "cottage0"]

    # клиент пытается подделать белок — сервер пересчитывает по базе
    items = parsed["items"]
    items[0]["protein"] = 500
    r = await client.post("/api/food", json={"items": items, "text": "2 яйца и творог", "source": "text"})
    assert r.status_code == 200
    day = r.json()["day"]
    assert day["totals"]["protein"] == pytest.approx(14.0 + 25.1, abs=0.2)
    entry_id = day["foods"][0]["id"]

    # правка граммов
    items[1]["grams"] = 300
    day = (await client.put(f"/api/food/{entry_id}", json={"items": items})).json()
    assert day["totals"]["protein"] == pytest.approx(14.0 + 50.1, abs=0.2)

    # вода и самочувствие
    day = (await client.post("/api/water", json={"ml": 250})).json()
    assert day["totals"]["water_ml"] == 250
    day = (await client.delete("/api/water/last")).json()
    assert day["totals"]["water_ml"] == 0
    r = await client.post("/api/body", json={"weight_kg": 91.4, "energy": 4, "comfort": 3})
    assert r.json()["weight_kg"] == 91.4

    # удаление
    day = (await client.delete(f"/api/food/{entry_id}")).json()
    assert day["foods"] == []


async def test_other_user_cannot_touch_entry(client, onboarded):
    parsed = (await client.post("/api/food/parse", json={"text": "яблоко"})).json()
    entry = (await client.post("/api/food", json={"items": parsed["items"]})).json()["entry"]
    await client.post("/api/onboarding", json=ONBOARDING, headers={"X-Dev-User-Id": "99"})
    r = await client.delete(f"/api/food/{entry['id']}", headers={"X-Dev-User-Id": "99"})
    assert r.status_code == 404


async def test_sos_respects_restrictions(client, onboarded):
    data = (await client.get("/api/sos")).json()
    assert data["protein_left"] > 0
    ids = [o["food_id"] for o in data["options"]]
    assert "tuna" not in ids and "shrimp" not in ids  # пользователь не ест рыбу


async def test_paywall_after_trial(client, onboarded):
    async with db.sessionmaker()() as s:
        user = await s.get(User, 42)
        user.trial_ends_at = utcnow() - timedelta(hours=1)
        await s.commit()
    r = await client.post("/api/food/parse", json={"text": "яблоко"})
    assert r.status_code == 402
    # просмотр дневника и вода остаются доступны
    assert (await client.get("/api/day")).status_code == 200
    assert (await client.post("/api/water", json={"ml": 250})).status_code == 200


async def test_progress_and_report(client, onboarded):
    parsed = (await client.post("/api/food/parse", json={"text": "курица 200 г"})).json()
    await client.post("/api/food", json={"items": parsed["items"]})
    p = (await client.get("/api/progress")).json()
    assert p["weights"][0]["weight"] == 92
    assert p["daily"][0]["protein"] == pytest.approx(59.6)
    html = (await client.get("/api/report")).text
    assert "Куриная грудка 200 г" in html


async def test_delete_all_data(client, onboarded):
    assert (await client.delete("/api/me")).status_code == 200
    me = (await client.get("/api/me")).json()
    assert me["onboarded"] is False


async def test_checkout_without_providers(client, onboarded):
    r = await client.post("/api/subscription/checkout", json={"plan": "month", "provider": "yookassa"})
    assert r.status_code == 503


async def test_index_and_legal(client):
    assert "Добор" in (await client.get("/")).text
    assert "ОФЕРТА" in (await client.get("/legal/offer")).text
    assert (await client.get("/legal/../app")).status_code == 404
