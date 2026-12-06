"""Фоновые задачи: напоминания, предупреждение перед списанием, автопродление подписок.

Запускается внутри приложения как фоновая asyncio-задача и проверяет всё раз в несколько минут.
Повторная отправка исключена: перед отправкой «занимаем» запись в reminder_logs (уникальный ключ).
"""

import asyncio
import logging
from datetime import timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import services
from app.bot import notify
from app.db import sessionmaker
from app.models import ReminderLog, Subscription, User, utcnow
from app.nutrition import snacks
from app.payments import yookassa

log = logging.getLogger(__name__)

TICK_SECONDS = 300
WINDOW_HOURS = 2  # если сервер был недоступен, напоминание всё равно уйдёт в течение 2 часов


async def _claim(session: AsyncSession, user_id: int, kind: str, date: str) -> bool:
    """Отметить, что напоминание отправляется. False — уже было."""
    try:
        async with session.begin_nested():
            session.add(ReminderLog(user_id=user_id, kind=kind, local_date=date))
        return True
    except IntegrityError:
        return False


def _in_window(hour: int, start: int | None) -> bool:
    return start is not None and start <= hour < start + WINDOW_HOURS


async def user_reminders(session: AsyncSession, user: User) -> list[tuple[str, InlineKeyboardMarkup | None]]:
    """Вернуть сообщения, которые нужно отправить пользователю сейчас (и отметить их как отправленные)."""
    out: list[tuple[str, InlineKeyboardMarkup | None]] = []
    now_local = services.local_now(user)
    date, hour = now_local.date().isoformat(), now_local.hour
    access = await services.access_info(session, user)

    if not access["has_access"]:
        if user.trial_ends_at and await _claim(session, user.tg_id, "trial_end", "once"):
            out.append(
                (
                    "Пробные 3 дня закончились. Надеемся, «Добор» помог не забывать про белок и воду 💛\n"
                    "Чтобы продолжить, выберите тариф — вся история сохранена.",
                    notify.app_keyboard("Тарифы", "?screen=paywall"),
                )
            )
        return out

    if _in_window(hour, user.protein_check_hour) and await _claim(session, user.tg_id, "protein", date):
        summary = await services.day_summary(session, user, date)
        target = summary["targets"]["protein_g"] or 0
        if target and summary["totals"]["protein"] < target * 0.4:
            options = snacks.suggest(summary["protein_left"], user.restrictions, limit=2)
            ideas = "\n".join(f"• {o.title} — {o.protein:.0f} г белка" for o in options)
            out.append(
                (
                    f"Как вы? Пока набралось {summary['totals']['protein']:g} г белка из {target} г.\n"
                    f"Если аппетита нет, подойдут маленькие порции:\n{ideas}",
                    InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(text="🆘 Ещё варианты", callback_data="sos")]]
                    ),
                )
            )

    if _in_window(hour, user.evening_summary_hour) and await _claim(session, user.tg_id, "evening", date):
        summary = await services.day_summary(session, user, date)
        if summary["foods"]:
            text = "Итог дня:\n" + services.format_day_short(summary)
            if summary["protein_left"] > 0:
                text += "\n\nДаже частичный результат — это хорошо. Завтра продолжим 💪"
        else:
            text = (
                "Сегодня записей нет — ничего страшного. Если что-то ели, просто напишите это одним сообщением, "
                "например: «йогурт, суп и курица с гречкой»."
            )
        out.append((text, notify.app_keyboard()))

    if (
        user.custom_reminder_text
        and user.custom_reminder_weekday == now_local.weekday()
        and _in_window(hour, user.custom_reminder_hour)
        and await _claim(session, user.tg_id, "custom", date)
    ):
        out.append((f"🔔 Ваше напоминание: {user.custom_reminder_text}", None))
    return out


async def run_reminders() -> int:
    sent = 0
    async with sessionmaker()() as session:
        users = (
            await session.execute(
                select(User).where(
                    User.onboarded_at.is_not(None), User.reminders_enabled.is_(True), User.blocked_bot.is_(False)
                )
            )
        ).scalars().all()
        for user in users:
            try:
                messages = await user_reminders(session, user)
                await session.commit()
            except Exception:  # одна ошибка не должна останавливать рассылку остальным
                log.exception("Reminders failed for %s", user.tg_id)
                await session.rollback()
                continue
            for text, markup in messages:
                if await notify.send_message(user.tg_id, text, markup):
                    sent += 1
    return sent


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отменить автопродление", callback_data="cancel_sub")]]
    )


async def run_billing() -> None:
    if not yookassa.get_settings().yookassa_enabled:
        return
    plans = services.plans()
    async with sessionmaker()() as session:
        for sub in await yookassa.due_for_notice(session):
            sub.renewal_notified_at = utcnow()
            await session.commit()
            plan = plans[sub.plan]
            user = await session.get(User, sub.user_id)
            local = sub.expires_at + timedelta(minutes=user.tz_offset_min if user else 180)
            await notify.send_message(
                sub.user_id,
                f"Напоминаем: {local:%d.%m.%Y в %H:%M} подписка продлится на {plan.title}, "
                f"с карты спишется {plan.price_rub} ₽.\nЕсли не хотите продлевать — отмените, "
                f"доступ останется до конца оплаченного срока.",
                cancel_keyboard(),
            )
        for sub in await yookassa.due_for_renewal(session):
            try:
                await yookassa.charge_renewal(session, sub)
                await session.commit()
            except yookassa.YooKassaError:
                log.exception("Renewal failed for subscription %s", sub.id)
                await session.rollback()
        # Подписки, которые не продлились, переводим в «истекшие» (доступ и так определяется датой)
        stale = (
            await session.execute(
                select(Subscription).where(
                    Subscription.status.in_(("active", "canceled")),
                    Subscription.expires_at < utcnow() - timedelta(days=3),
                )
            )
        ).scalars().all()
        for sub in stale:
            sub.status = "expired"
            sub.payment_method_id = None
            sub.receipt_email = None
        await session.commit()


async def loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await run_billing()
            await run_reminders()
        except Exception:
            log.exception("Scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
        except TimeoutError:
            pass
