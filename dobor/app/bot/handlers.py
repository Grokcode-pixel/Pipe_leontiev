"""Обработчики Telegram-бота."""

import io
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

from app import report, safety, services
from app.ai import provider as ai
from app.ai import speech
from app.bot.notify import app_button, app_keyboard
from app.config import get_settings
from app.db import sessionmaker
from app.models import User
from app.nutrition import snacks
from app.payments import subscriptions

log = logging.getLogger(__name__)
router = Router(name="main")

HELP = (
    "Как пользоваться:\n"
    "• Просто напишите, что съели: «2 яйца и творог 150 г», «кофе с молоком».\n"
    "• Можно голосовым или фото тарелки (если включено).\n"
    "• /water — отметить воду, /sos — чем добрать белок, /today — итог дня.\n"
    "• /report — дневник за 30 дней файлом, /cancel — отменить автопродление.\n\n"
    "«Добор» — дневник питания, а не медицинская услуга. Вопросы о лечении и препаратах — к вашему врачу."
)


async def setup_bot(bot: Bot) -> None:
    """Меню команд и кнопка мини-приложения рядом с полем ввода."""
    s = get_settings()
    await bot.set_my_commands(
        [
            BotCommand(command="today", description="Итог дня"),
            BotCommand(command="sos", description="Не лезет еда — чем добрать белок"),
            BotCommand(command="water", description="Отметить воду"),
            BotCommand(command="report", description="Дневник за 30 дней файлом"),
            BotCommand(command="cancel", description="Отменить автопродление"),
            BotCommand(command="help", description="Помощь"),
        ]
    )
    if s.public_url.startswith("https://"):
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Добор", web_app=WebAppInfo(url=s.public_url)))


def entry_keyboard(log_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="↩️ Отменить", callback_data=f"undo:{log_id}"),
                app_button("✏️ Исправить", f"?edit={log_id}"),
            ],
            [
                InlineKeyboardButton(text="💧 +250 мл", callback_data="water:250"),
                InlineKeyboardButton(text="🆘 Чем добрать белок", callback_data="sos"),
            ],
        ]
    )


def water_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="+150 мл", callback_data="water:150"),
                InlineKeyboardButton(text="+250 мл", callback_data="water:250"),
                InlineKeyboardButton(text="+500 мл", callback_data="water:500"),
            ],
            [InlineKeyboardButton(text="↩️ Убрать последнюю", callback_data="water:undo")],
        ]
    )


async def _load_user(session, tg_id: int) -> User:
    user = await services.get_or_create_user(session, tg_id)
    user.blocked_bot = False
    return user


async def _require_ready(message: Message, session, user: User) -> bool:
    if not user.onboarded_at:
        await message.answer(
            "Сначала давайте за минуту настроим ваши ориентиры по белку и воде 👇", reply_markup=app_keyboard("Настроить")
        )
        return False
    if not await services.has_access(session, user):
        await message.answer(
            "Пробный период закончился. Чтобы продолжить вести дневник, оформите подписку — "
            "записи и история сохранены.",
            reply_markup=app_keyboard("Тарифы", "?screen=paywall"),
        )
        return False
    return True


# ---------- Команды ----------


@router.message(CommandStart())
async def start(message: Message) -> None:
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        await session.commit()
        onboarded = user.onboarded_at is not None
    if onboarded:
        await message.answer("С возвращением! Напишите, что съели, или откройте приложение.", reply_markup=app_keyboard())
        return
    await message.answer(
        "Привет! Я «Добор» — помогаю добирать белок, воду и клетчатку, когда аппетит снижен "
        "и «еда не лезет».\n\n"
        "Обычные счётчики учат есть меньше. Я помогаю не недоедать: сохранить мышцы, силы "
        "и результат.\n\n"
        "Настройка займёт минуту, первые 3 дня — бесплатно и без карты.",
        reply_markup=app_keyboard("Начать"),
    )


@router.message(Command("help"))
async def help_cmd(message: Message) -> None:
    await message.answer(HELP, reply_markup=app_keyboard())


@router.message(Command("today"))
async def today_cmd(message: Message) -> None:
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        if not user.onboarded_at:
            await message.answer("Сначала настроим ориентиры 👇", reply_markup=app_keyboard("Настроить"))
            return
        summary = await services.day_summary(session, user)
        await session.commit()
    text = services.format_day_short(summary)
    for w in summary["warnings"]:
        text += f"\n\n{w}"
    await message.answer(text, reply_markup=app_keyboard())


@router.message(Command("water"))
async def water_cmd(message: Message) -> None:
    await message.answer("Сколько воды отметить?", reply_markup=water_keyboard())


@router.message(Command("sos"))
async def sos_cmd(message: Message) -> None:
    await _send_sos(message.from_user.id, message)


@router.message(Command("report"))
async def report_cmd(message: Message) -> None:
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        if not await _require_ready(message, session, user):
            return
        content = await report.build(session, user, 30)
    from aiogram.types import BufferedInputFile

    await message.answer_document(
        BufferedInputFile(content.encode(), filename="dnevnik_30_dney.html"),
        caption="Дневник питания за 30 дней. Откройте файл в браузере — его можно распечатать или показать врачу.",
    )


async def _cancel_text(tg_id: int) -> str:
    async with sessionmaker()() as session:
        sub = await subscriptions.latest_subscription(session, tg_id, "stars")
        if sub and sub.stars_charge_id and sub.status == "active":
            from app.bot import stars

            await stars.cancel_stars_subscription(tg_id, sub.stars_charge_id)
        canceled = await subscriptions.cancel(session, tg_id)
        await session.commit()
    if canceled:
        return (
            f"Автопродление отключено, больше списаний не будет. Доступ сохранится до "
            f"{canceled.expires_at:%d.%m.%Y}. Сохранённая карта отвязана."
        )
    return "Активных подписок с автопродлением нет — списаний не будет."


@router.message(Command("cancel"))
async def cancel_cmd(message: Message) -> None:
    await message.answer(await _cancel_text(message.from_user.id))


# ---------- Ввод еды ----------


async def _log_text(message: Message, text: str, source: str) -> None:
    check = safety.check(text)
    if check.blocks_logging:
        await message.answer(check.message)
        return
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        if not await _require_ready(message, session, user):
            await session.commit()
            return
        result = await services.analyze_text(text)
        if not result["items"]:
            await session.commit()
            reply = "Не нашёл в сообщении еды 🤔 Напишите, например: «творог 150 г и чай»."
            if check.message:
                reply = check.message + "\n\n" + reply
            await message.answer(reply, reply_markup=app_keyboard("Добавить вручную", "?screen=add"))
            return
        entry = await services.save_food(session, user, result["items"], text, source)
        summary = await services.day_summary(session, user)
        await session.commit()
        entry_id, items = entry.id, entry.items
    parts = ["Записал:", services.format_items(items)]
    if result["unknown"]:
        parts.append(f"\nНе распознал: {', '.join(result['unknown'])} — можно добавить вручную в приложении.")
    parts.append("\n" + services.format_day_short(summary))
    if check.message:
        parts.append("\n" + check.message)
    await message.answer("\n".join(parts), reply_markup=entry_keyboard(entry_id))


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message) -> None:
    await _log_text(message, message.text, "text")


@router.message(F.voice)
async def on_voice(message: Message, bot: Bot) -> None:
    if message.voice.duration and message.voice.duration > 30:
        await message.answer("Голосовое длиннее 30 секунд — запишите покороче, пожалуйста.")
        return
    buf = io.BytesIO()
    await bot.download(message.voice, destination=buf)
    try:
        text = await speech.recognize(buf.getvalue())
    except speech.SpeechError as exc:
        await message.answer(str(exc))
        return
    await message.answer(f"🎙 «{text}»")
    await _log_text(message, text, "voice")


@router.message(F.photo)
async def on_photo(message: Message, bot: Bot) -> None:
    s = get_settings()
    if not s.vision_enabled:
        await message.answer("Распознавание фото пока не подключено. Напишите, пожалуйста, что на тарелке — текстом.")
        return
    caption = message.caption or ""
    if caption:
        check = safety.check(caption)
        if check.blocks_logging:
            await message.answer(check.message)
            return
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        if not await _require_ready(message, session, user):
            await session.commit()
            return
        await session.commit()
    buf = io.BytesIO()
    await bot.download(message.photo[-1], destination=buf)
    await message.answer("Смотрю на фото… 🔍")
    try:
        result = await services.analyze_photo(buf.getvalue(), caption)
    except ai.AIError as exc:
        await message.answer(f"{exc}. Напишите, пожалуйста, текстом.")
        return
    if not result["items"]:
        await message.answer("Не увидел на фото еды. Попробуйте при хорошем свете или напишите текстом.")
        return
    async with sessionmaker()() as session:
        user = await _load_user(session, message.from_user.id)
        entry = await services.save_food(session, user, result["items"], caption, "photo")
        summary = await services.day_summary(session, user)
        await session.commit()
        entry_id, items = entry.id, entry.items
    await message.answer(
        "На фото вижу:\n"
        + services.format_items(items)
        + "\n\n⚠️ По фото вес оценивается примерно — если что-то не так, нажмите «Исправить».\n\n"
        + services.format_day_short(summary),
        reply_markup=entry_keyboard(entry_id),
    )


# ---------- Кнопки ----------


@router.callback_query(F.data.startswith("undo:"))
async def on_undo(call: CallbackQuery) -> None:
    try:
        log_id = int(call.data.split(":", 1)[1])
    except ValueError:
        await call.answer()
        return
    async with sessionmaker()() as session:
        user = await _load_user(session, call.from_user.id)
        ok = await services.delete_food(session, user, log_id)
        await session.commit()
    await call.answer("Запись удалена" if ok else "Запись уже удалена")
    if ok and call.message:
        await call.message.edit_reply_markup(reply_markup=None)


@router.callback_query(F.data.startswith("water:"))
async def on_water(call: CallbackQuery) -> None:
    arg = call.data.split(":", 1)[1]
    async with sessionmaker()() as session:
        user = await _load_user(session, call.from_user.id)
        if not user.onboarded_at:
            await call.answer("Сначала настройте профиль в приложении", show_alert=True)
            return
        if arg == "undo":
            await services.undo_water(session, user)
        else:
            await services.add_water(session, user, int(arg))
        summary = await services.day_summary(session, user)
        await session.commit()
    t = summary["targets"]
    await call.answer(f"💧 {summary['totals']['water_ml'] / 1000:.2f} из {(t['water_ml'] or 0) / 1000:.1f} л")


@router.callback_query(F.data == "cancel_sub")
async def on_cancel_sub(call: CallbackQuery) -> None:
    await call.answer()
    await call.message.answer(await _cancel_text(call.from_user.id))


@router.callback_query(F.data == "sos")
async def on_sos(call: CallbackQuery) -> None:
    await call.answer()
    await _send_sos(call.from_user.id, call.message)


async def _send_sos(tg_id: int, message: Message) -> None:
    async with sessionmaker()() as session:
        user = await _load_user(session, tg_id)
        if not await _require_ready(message, session, user):
            await session.commit()
            return
        summary = await services.day_summary(session, user)
        options = snacks.suggest(summary["protein_left"], user.restrictions, gentle_only=False, limit=4)
        await session.commit()
    if summary["protein_left"] <= 0:
        head = "Цель по белку на сегодня уже выполнена 🎉 Если хочется перекусить — вот лёгкие варианты:"
    else:
        head = f"Осталось добрать {summary['protein_left']:g} г белка. Маленькие порции, которые легче съесть:"
    lines = [head] + [f"• {o.title} — {o.protein:.0f} г белка, {o.kcal:.0f} ккал" for o in options]
    lines.append("\nСовет: ешьте медленно, маленькими порциями, жидкое и мягкое часто даётся легче.")
    await message.answer("\n".join(lines), reply_markup=app_keyboard("Ещё варианты", "?screen=sos"))
