import json
from datetime import timedelta

import httpx
import pytest

from app import db
from app.models import Payment, Subscription, utcnow
from app.payments import subscriptions, yookassa
from sqlalchemy import select


class FakeYooKassa:
    """Имитация API ЮKassa: хранит платежи и отдаёт их по GET."""

    def __init__(self):
        self.payments: dict[str, dict] = {}
        self.idem: dict[str, str] = {}
        self.next_status = "pending"

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"].startswith("Basic ")
        if request.method == "POST":
            key = request.headers["idempotence-key"]
            if key in self.idem:
                return httpx.Response(200, json=self.payments[self.idem[key]])
            body = json.loads(request.content)
            pid = f"pay-{len(self.payments) + 1}"
            data = {
                "id": pid,
                "status": self.next_status if "payment_method_id" in body else "pending",
                "amount": body["amount"],
                "metadata": body["metadata"],
                "confirmation": {"type": "redirect", "confirmation_url": f"https://yoomoney.test/{pid}"},
                "payment_method": {"id": body.get("payment_method_id", f"pm-{pid}"), "saved": False},
                "_save": body.get("save_payment_method", False),
            }
            self.payments[pid] = data
            self.idem[key] = pid
            return httpx.Response(200, json=data)
        pid = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=self.payments[pid])

    def succeed(self, pid: str):
        p = self.payments[pid]
        p["status"] = "succeeded"
        p["payment_method"]["saved"] = bool(p["_save"])


@pytest.fixture
def fake_kassa(monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "123")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "secret")
    from app.config import get_settings

    get_settings.cache_clear()
    fake = FakeYooKassa()
    yookassa.set_client(yookassa.YooKassaClient("123", "secret", transport=httpx.MockTransport(fake.handler)))
    yield fake
    yookassa.set_client(None)


async def active_sub(user_id=42):
    async with db.sessionmaker()() as s:
        return await subscriptions.latest_subscription(s, user_id)


async def test_checkout_and_webhook(client, onboarded, fake_kassa):
    r = await client.post(
        "/api/subscription/checkout", json={"plan": "quarter", "provider": "yookassa", "autopay_consent": True}
    )
    assert r.status_code == 200, r.text
    assert r.json()["url"] == "https://yoomoney.test/pay-1"

    # Поддельное уведомление «succeeded» не сработает: статус перепроверяется в API
    await client.post("/yookassa/webhook", json={"event": "payment.succeeded", "object": {"id": "pay-1"}})
    assert await active_sub() is None

    fake_kassa.succeed("pay-1")
    for _ in range(2):  # повторное уведомление не продлевает второй раз
        r = await client.post("/yookassa/webhook", json={"event": "payment.succeeded", "object": {"id": "pay-1"}})
        assert r.status_code == 200
    sub = await active_sub()
    assert sub.plan == "quarter" and sub.auto_renew and sub.payment_method_id == "pm-pay-1"
    assert timedelta(days=90) < sub.expires_at - utcnow() <= timedelta(days=91)

    me = (await client.get("/api/me")).json()
    assert me["access"]["subscription"]["auto_renew"] is True

    # Отмена: способ оплаты отвязан, доступ остаётся
    r = await client.post("/api/subscription/cancel")
    assert r.json()["canceled"]
    sub = await active_sub()
    assert sub.status == "canceled" and sub.payment_method_id is None
    assert (await client.get("/api/me")).json()["access"]["has_access"]


async def test_no_autopay_without_consent(client, onboarded, fake_kassa):
    await client.post("/api/subscription/checkout", json={"plan": "month", "provider": "yookassa"})
    fake_kassa.succeed("pay-1")
    await client.post("/yookassa/webhook", json={"event": "payment.succeeded", "object": {"id": "pay-1"}})
    sub = await active_sub()
    assert sub.auto_renew is False and sub.payment_method_id is None


async def test_renewal_success_and_failure(client, onboarded, fake_kassa):
    await client.post("/api/subscription/checkout", json={"plan": "month", "provider": "yookassa", "autopay_consent": True})
    fake_kassa.succeed("pay-1")
    await client.post("/yookassa/webhook", json={"event": "payment.succeeded", "object": {"id": "pay-1"}})

    async with db.sessionmaker()() as s:
        sub = await subscriptions.latest_subscription(s, 42)
        sub.expires_at = utcnow() - timedelta(minutes=1)
        await s.commit()

    fake_kassa.next_status = "succeeded"
    async with db.sessionmaker()() as s:
        due = await yookassa.due_for_renewal(s)
        assert len(due) == 1
        await yookassa.charge_renewal(s, due[0])
        await yookassa.charge_renewal(s, due[0])  # повторный вызов не создаёт второе списание
        await s.commit()
        payments = (await s.execute(select(Payment).where(Payment.kind == "renewal"))).scalars().all()
        assert len(payments) == 1
    sub = await active_sub()
    assert sub.expires_at > utcnow() + timedelta(days=29)

    # Неуспешное продление увеличивает счётчик ошибок
    async with db.sessionmaker()() as s:
        sub = await subscriptions.latest_subscription(s, 42)
        sub.expires_at = utcnow() - timedelta(hours=2)  # другой период — другой ключ идемпотентности
        await s.execute(Payment.__table__.delete())  # «прошли сутки» — убираем недавние попытки
        await s.commit()
    fake_kassa.next_status = "canceled"
    async with db.sessionmaker()() as s:
        sub = (await yookassa.due_for_renewal(s))[0]
        await yookassa.charge_renewal(s, sub)
        await s.commit()
    sub = await active_sub()
    assert sub.renewal_failures == 1 and sub.status == "active"


async def test_renewal_notice_selection(client, onboarded, fake_kassa):
    async with db.sessionmaker()() as s:
        await subscriptions.activate(s, 42, "month", "yookassa", payment_method_id="pm-x")
        sub = await subscriptions.latest_subscription(s, 42)
        sub.expires_at = utcnow() + timedelta(hours=10)
        await s.commit()
        assert len(await yookassa.due_for_notice(s)) == 1
        sub.renewal_notified_at = utcnow()
        await s.commit()
        assert await yookassa.due_for_notice(s) == []
