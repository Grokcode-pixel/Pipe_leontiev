"""Логика подписок, общая для ЮKassa и Telegram Stars."""

import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Payment, Subscription, utcnow
from app.services import plans

log = logging.getLogger(__name__)


async def latest_subscription(session: AsyncSession, user_id: int, provider: str | None = None) -> Subscription | None:
    q = select(Subscription).where(Subscription.user_id == user_id)
    if provider:
        q = q.where(Subscription.provider == provider)
    res = await session.execute(q.order_by(Subscription.expires_at.desc()).limit(1))
    return res.scalar_one_or_none()


async def activate(
    session: AsyncSession,
    user_id: int,
    plan: str,
    provider: str,
    *,
    payment_method_id: str | None = None,
    stars_charge_id: str | None = None,
    until: datetime | None = None,
    auto_renew: bool = True,
) -> Subscription:
    """Начать или продлить подписку. Продление считается от текущей даты окончания, если она в будущем."""
    now = utcnow()
    days = plans()[plan].days
    sub = await latest_subscription(session, user_id, provider)
    if sub is not None and sub.status in ("active", "canceled"):
        # Продлеваем ту же запись (даже если срок истёк минуты назад) — иначе старая запись
        # с сохранённой картой осталась бы «активной» и могла бы списать повторно
        base = max(sub.expires_at, now)
        sub.plan = plan
    else:
        base = now
        sub = Subscription(user_id=user_id, provider=provider, plan=plan, started_at=now, expires_at=now)
        session.add(sub)
    sub.expires_at = until if until is not None else base + timedelta(days=days)
    sub.status = "active"
    sub.auto_renew = auto_renew
    sub.canceled_at = None
    sub.renewal_notified_at = None
    sub.renewal_failures = 0
    if payment_method_id:
        sub.payment_method_id = payment_method_id
    if not auto_renew:
        sub.payment_method_id = None
    if stars_charge_id:
        sub.stars_charge_id = stars_charge_id
    await session.flush()
    return sub


async def cancel(session: AsyncSession, user_id: int) -> Subscription | None:
    """Отменить автопродление (376-ФЗ: без переписки с поддержкой). Доступ сохраняется до конца оплаченного срока.
    Сохранённый способ оплаты удаляем сразу."""
    res = await session.execute(
        select(Subscription).where(Subscription.user_id == user_id, Subscription.status == "active")
    )
    subs = res.scalars().all()
    now = utcnow()
    for sub in subs:
        sub.status = "canceled"
        sub.auto_renew = False
        sub.payment_method_id = None
        sub.receipt_email = None
        sub.canceled_at = now
    await session.flush()
    return subs[0] if subs else None


async def record_payment(
    session: AsyncSession,
    *,
    user_id: int,
    provider: str,
    external_id: str,
    plan: str,
    amount: float,
    currency: str,
    kind: str = "initial",
    status: str = "pending",
) -> Payment:
    res = await session.execute(
        select(Payment).where(Payment.provider == provider, Payment.external_id == external_id)
    )
    payment = res.scalar_one_or_none()
    if payment is None:
        payment = Payment(
            user_id=user_id,
            provider=provider,
            external_id=external_id,
            plan=plan,
            amount=amount,
            currency=currency,
            kind=kind,
            status=status,
        )
        session.add(payment)
        await session.flush()
    return payment
