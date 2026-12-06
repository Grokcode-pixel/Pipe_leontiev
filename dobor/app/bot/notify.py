"""Единая точка отправки сообщений пользователю (бот может быть не настроен — тогда тихо пропускаем)."""

import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.config import get_settings

log = logging.getLogger(__name__)

_bot: Bot | None = None


def get_bot() -> Bot | None:
    global _bot
    s = get_settings()
    if not s.bot_token:
        return None
    if _bot is None:
        _bot = Bot(s.bot_token, default=DefaultBotProperties(parse_mode=None))
    return _bot


def set_bot(bot: Bot | None) -> None:
    global _bot
    _bot = bot


def webapp_enabled() -> bool:
    """Мини-приложение Telegram открывается только по https. Без него бот работает в режиме «только чат»."""
    return get_settings().public_url.startswith("https://")


def app_button(text: str = "Открыть Добор", path: str = "") -> InlineKeyboardButton | None:
    if not webapp_enabled():
        return None
    s = get_settings()
    return InlineKeyboardButton(text=text, web_app=WebAppInfo(url=s.public_url.rstrip("/") + "/" + path.lstrip("/")))


def app_keyboard(text: str = "Открыть Добор", path: str = "") -> InlineKeyboardMarkup | None:
    button = app_button(text, path)
    return InlineKeyboardMarkup(inline_keyboard=[[button]]) if button else None


def paywall_keyboard() -> InlineKeyboardMarkup | None:
    """Кнопка оформления подписки: экран тарифов в мини-приложении или, без него, оплата Stars прямо в чате."""
    if webapp_enabled():
        return app_keyboard("Тарифы", "?screen=paywall")
    if get_settings().stars_enabled:
        return InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="⭐ Оформить подписку", callback_data="buy_stars")]]
        )
    return None


async def send_message(tg_id: int, text: str, reply_markup=None) -> bool:
    """Отправить сообщение. Возвращает False, если пользователь заблокировал бота или бот не настроен."""
    bot = get_bot()
    if bot is None:
        log.info("Bot disabled, message to %s: %s", tg_id, text[:80])
        return False
    try:
        await bot.send_message(tg_id, text, reply_markup=reply_markup)
        return True
    except TelegramForbiddenError:
        await _mark_blocked(tg_id)
        return False
    except TelegramAPIError as exc:
        log.warning("send_message to %s failed: %s", tg_id, exc)
        return False


async def send_document(tg_id: int, content: bytes, filename: str, caption: str = "") -> bool:
    bot = get_bot()
    if bot is None:
        return False
    try:
        await bot.send_document(tg_id, BufferedInputFile(content, filename=filename), caption=caption)
        return True
    except TelegramForbiddenError:
        await _mark_blocked(tg_id)
        return False
    except TelegramAPIError as exc:
        log.warning("send_document to %s failed: %s", tg_id, exc)
        return False


async def _mark_blocked(tg_id: int) -> None:
    from app.db import sessionmaker
    from app.models import User

    async with sessionmaker()() as session:
        user = await session.get(User, tg_id)
        if user is not None:
            user.blocked_bot = True
            await session.commit()
