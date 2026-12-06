"""ЮKassa: первый платёж с сохранением способа оплаты, автопродление и обработка уведомлений.

Документация API: https://yookassa.ru/developers/api
- Аутентификация: HTTP Basic (shopId:секретный ключ).
- Каждый POST — с заголовком Idempotence-Key (повтор с тем же ключом не создаёт второй платёж).
- Уведомления (вебхуки) не подписаны, поэтому статус платежа ВСЕГДА перепроверяем запросом к API.
"""

import logging
import uuid
from datetime import timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Payment, Subscription, utcnow
from app.payments import subscriptions
from app.services import plans

log = logging.getLogger(__name__)

API_URL = "https://api.yookassa.ru/v3"
MAX_RENEWAL_FAILURES = 3


class YooKassaError(RuntimeError):
    pass


class YooKassaClient:
    def __init__(self, shop_id: str, secret_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self._auth = (shop_id, secret_key)
        self._transport = transport

    async def _request(self, method: str, path: str, json: dict | None = None, idem_key: str | None = None) -> dict:
        headers = {"Idempotence-Key": idem_key} if idem_key else {}
        try:
            async with httpx.AsyncClient(auth=self._auth, timeout=30, transport=self._transport) as client:
                resp = await client.request(method, API_URL + path, json=json, headers=headers)
        except httpx.HTTPError as exc:
            raise YooKassaError(f"ЮKassa недоступна: {exc}") from exc
        if resp.status_code >= 400:
            raise YooKassaError(f"ЮKassa вернула {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def create_payment(self, body: dict, idem_key: str) -> dict:
        return await self._request("POST", "/payments", body, idem_key)

    async def get_payment(self, payment_id: str) -> dict:
        return await self._request("GET", f"/payments/{payment_id}")


_client: YooKassaClient | None = None


def client() -> YooKassaClient:
    global _client
    s = get_settings()
    if not s.yookassa_enabled:
        raise YooKassaError("ЮKassa не подключена")
    if _client is None:
        _client = YooKassaClient(s.yookassa_shop_id, s.yookassa_secret_key)
    return _client


def set_client(c: YooKassaClient | None) -> None:
    """Для тестов: подменить клиента."""
    global _client
    _client = c


def _payment_body(
    user_id: int, plan_code: str, kind: str, *, save_method: bool, method_id: str | None, email: str | None = None
) -> dict:
    s = get_settings()
    plan = plans()[plan_code]
    amount = {"value": f"{plan.price_rub:.2f}", "currency": "RUB"}
    description = f"{s.app_name}: подписка на {plan.title}"
    body: dict = {
        "amount": amount,
        "capture": True,
        "description": description[:128],
        "metadata": {"user_id": str(user_id), "plan": plan_code, "kind": kind},
    }
    if method_id:
        body["payment_method_id"] = method_id
    else:
        body["confirmation"] = {"type": "redirect", "return_url": f"{s.public_url.rstrip('/')}/pay/return"}
        if save_method:
            body["save_payment_method"] = True
    if s.yookassa_send_receipt:
        if not email:
            raise YooKassaError("Укажите email — на него придёт чек")
        body["receipt"] = {
            "customer": {"email": email},
            "items": [
                {
                    "description": description[:128],
                    "quantity": "1.00",
                    "amount": amount,
                    "vat_code": s.yookassa_vat_code,
                    "payment_mode": "full_payment",
                    "payment_subject": "service",
                }
            ],
        }
    return body


async def start_checkout(
    session: AsyncSession, user_id: int, plan_code: str, autopay: bool, email: str | None = None
) -> str:
    """Создать первый платёж. Возвращает ссылку на страницу оплаты ЮKassa."""
    if plan_code not in plans():
        raise YooKassaError("Неизвестный тариф")
    body = _payment_body(user_id, plan_code, "initial", save_method=autopay, method_id=None, email=email)
    data = await client().create_payment(body, idem_key=str(uuid.uuid4()))
    await subscriptions.record_payment(
        session,
        user_id=user_id,
        provider="yookassa",
        external_id=data["id"],
        plan=plan_code,
        amount=plans()[plan_code].price_rub,
        currency="RUB",
        kind="initial",
        status=data.get("status", "pending"),
    )
    url = (data.get("confirmation") or {}).get("confirmation_url")
    if not url:
        raise YooKassaError("ЮKassa не вернула ссылку на оплату")
    return url


async def process_payment(session: AsyncSession, payment_id: str) -> Payment | None:
    """Обработать платёж по его ID: проверить статус в ЮKassa и выдать доступ. Идемпотентно."""
    data = await client().get_payment(payment_id)
    res = await session.execute(
        select(Payment).where(Payment.provider == "yookassa", Payment.external_id == payment_id)
    )
    payment = res.scalar_one_or_none()
    meta = data.get("metadata") or {}
    if payment is None:
        # Платёж, о котором мы не знаем (например, создан до сбоя базы) — восстанавливаем по metadata
        try:
            user_id = int(meta["user_id"])
            plan = meta["plan"]
        except (KeyError, ValueError):
            log.warning("YooKassa payment %s without metadata", payment_id)
            return None
        if plan not in plans():
            return None
        payment = await subscriptions.record_payment(
            session,
            user_id=user_id,
            provider="yookassa",
            external_id=payment_id,
            plan=plan,
            amount=float(data["amount"]["value"]),
            currency="RUB",
            kind=meta.get("kind", "initial"),
        )
    status = data.get("status", "pending")
    payment.status = status
    if payment.processed:
        return payment
    if status == "succeeded":
        method = data.get("payment_method") or {}
        method_id = method.get("id") if method.get("saved") else None
        sub = await subscriptions.latest_subscription(session, payment.user_id, "yookassa")
        if payment.kind == "renewal" and sub is not None:
            method_id = method_id or sub.payment_method_id
        receipt = (data.get("receipt") or {}).get("customer") or {}
        sub = await subscriptions.activate(
            session,
            payment.user_id,
            payment.plan,
            "yookassa",
            payment_method_id=method_id,
            auto_renew=bool(method_id),
        )
        if receipt.get("email") and method_id:
            sub.receipt_email = receipt["email"]
        payment.processed = True
    elif status == "canceled":
        payment.processed = True
        if payment.kind == "renewal":
            sub = await subscriptions.latest_subscription(session, payment.user_id, "yookassa")
            if sub is not None:
                sub.renewal_failures += 1
                if sub.renewal_failures >= MAX_RENEWAL_FAILURES:
                    sub.status = "expired"
                    sub.auto_renew = False
                    sub.payment_method_id = None
    await session.flush()
    return payment


async def handle_notification(session: AsyncSession, body: dict) -> None:
    obj = body.get("object") or {}
    event = body.get("event", "")
    if event.startswith("payment.") and obj.get("id"):
        await process_payment(session, str(obj["id"]))


async def charge_renewal(session: AsyncSession, sub: Subscription) -> Payment | None:
    """Автосписание за следующий период. Ключ идемпотентности привязан к периоду — двойного списания не будет."""
    if not (sub.auto_renew and sub.payment_method_id and sub.status == "active"):
        return None
    if sub.expires_at > utcnow() + timedelta(minutes=10):
        return None  # период ещё не закончился (например, уже продлили)
    # Не чаще одной попытки в сутки и не создаём новый платёж, пока предыдущий в обработке
    recent = (
        await session.execute(
            select(Payment).where(
                Payment.user_id == sub.user_id,
                Payment.provider == "yookassa",
                Payment.kind == "renewal",
                Payment.created_at > utcnow() - timedelta(hours=20),
            )
        )
    ).scalars().all()
    if any(p.status in ("pending", "waiting_for_capture", "canceled") for p in recent):
        return None
    idem = f"renew-{sub.id}-{sub.expires_at:%Y%m%d%H%M}-{sub.renewal_failures}"
    body = _payment_body(
        sub.user_id, sub.plan, "renewal", save_method=False, method_id=sub.payment_method_id, email=sub.receipt_email
    )
    data = await client().create_payment(body, idem_key=idem)
    payment = await subscriptions.record_payment(
        session,
        user_id=sub.user_id,
        provider="yookassa",
        external_id=data["id"],
        plan=sub.plan,
        amount=plans()[sub.plan].price_rub,
        currency="RUB",
        kind="renewal",
        status=data.get("status", "pending"),
    )
    if data.get("status") in ("succeeded", "canceled"):
        await process_payment(session, data["id"])
    return payment


async def due_for_renewal(session: AsyncSession) -> list[Subscription]:
    res = await session.execute(
        select(Subscription).where(
            Subscription.provider == "yookassa",
            Subscription.status == "active",
            Subscription.auto_renew.is_(True),
            Subscription.payment_method_id.is_not(None),
            Subscription.expires_at <= utcnow() + timedelta(minutes=10),
        )
    )
    return list(res.scalars().all())


async def due_for_notice(session: AsyncSession) -> list[Subscription]:
    s = get_settings()
    res = await session.execute(
        select(Subscription).where(
            Subscription.provider == "yookassa",
            Subscription.status == "active",
            Subscription.auto_renew.is_(True),
            Subscription.payment_method_id.is_not(None),
            Subscription.renewal_notified_at.is_(None),
            Subscription.expires_at <= utcnow() + timedelta(hours=s.renewal_notice_hours),
        )
    )
    return list(res.scalars().all())
