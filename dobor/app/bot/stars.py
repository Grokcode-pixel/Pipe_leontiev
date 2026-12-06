"""Подписка через Telegram Stars (месячная, автопродление делает Telegram).

Telegram требует, чтобы цифровые товары внутри ботов и мини-приложений продавались за Stars.
Счёт создаётся с subscription_period = 30 дней. Каждое продление приходит как successful_payment
с is_recurring=True и новой датой subscription_expiration_date.
"""

import logging
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import LabeledPrice, Message, PreCheckoutQuery

from app.bot.notify import get_bot
from app.config import get_settings
from app.db import sessionmaker
from app.payments import subscriptions

log = logging.getLogger(__name__)
router = Router(name="stars")

SUBSCRIPTION_PERIOD = 30 * 24 * 3600
PAYLOAD_PREFIX = "sub_month:"


async def create_subscription_link(user_id: int) -> str:
    s = get_settings()
    bot = get_bot()
    if bot is None:
        raise RuntimeError("Бот не настроен")
    return await bot.create_invoice_link(
        title=f"{s.app_name}: подписка на месяц",
        description="Дневник белка, воды и самочувствия, подсказки «чем добрать белок», напоминания и отчёт. "
        "Отменить можно в любой момент в настройках Telegram или в приложении.",
        payload=f"{PAYLOAD_PREFIX}{user_id}",
        currency="XTR",
        prices=[LabeledPrice(label="Подписка на 30 дней", amount=s.price_month_stars)],
        subscription_period=SUBSCRIPTION_PERIOD,
    )


async def cancel_stars_subscription(user_id: int, charge_id: str) -> bool:
    bot = get_bot()
    if bot is None:
        return False
    try:
        return await bot.edit_user_star_subscription(user_id, charge_id, is_canceled=True)
    except TelegramAPIError as exc:
        log.warning("Cannot cancel Stars subscription for %s: %s", user_id, exc)
        return False


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery) -> None:
    ok = query.invoice_payload == f"{PAYLOAD_PREFIX}{query.from_user.id}" and query.currency == "XTR"
    await query.answer(ok=ok, error_message=None if ok else "Счёт устарел. Откройте оплату заново в приложении.")


@router.message(F.successful_payment)
async def successful_payment(message: Message) -> None:
    p = message.successful_payment
    if p is None or p.currency != "XTR" or not p.invoice_payload.startswith(PAYLOAD_PREFIX):
        return
    user_id = message.from_user.id
    until = None
    if p.subscription_expiration_date:
        until = datetime.fromtimestamp(p.subscription_expiration_date, UTC).replace(tzinfo=None)
    async with sessionmaker()() as session:
        payment = await subscriptions.record_payment(
            session,
            user_id=user_id,
            provider="stars",
            external_id=p.telegram_payment_charge_id,
            plan="month",
            amount=p.total_amount,
            currency="XTR",
            kind="renewal" if p.is_recurring and not p.is_first_recurring else "initial",
            status="succeeded",
        )
        if not payment.processed:
            await subscriptions.activate(
                session, user_id, "month", "stars", stars_charge_id=p.telegram_payment_charge_id, until=until
            )
            payment.processed = True
        await session.commit()
    if not (p.is_recurring and not p.is_first_recurring):
        await message.answer(
            "Спасибо! Подписка оформлена ⭐️\nОтменить автопродление можно в профиле приложения "
            "или в настройках Telegram → Мои звёзды."
        )
