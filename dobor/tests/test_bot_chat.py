"""Режим «только чат» (без https): настройка профиля и основные команды прямо в Telegram."""

import itertools
from datetime import datetime

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, SendDocument, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app import db, services

TG_ID = 777
_ids = itertools.count(1)
_dp = None


def _dispatcher():
    """Роутеры aiogram можно подключить только к одному диспетчеру — создаём его один раз."""
    global _dp
    if _dp is None:
        from app.main import build_dispatcher

        _dp = build_dispatcher()
    return _dp


class FakeSession(BaseSession):
    """Вместо Telegram API: запоминаем отправленное и возвращаем правдоподобный ответ."""

    def __init__(self):
        super().__init__()
        self.sent: list[TelegramMethod] = []

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, (SendMessage, SendDocument)):
            return Message(
                message_id=next(_ids),
                date=datetime.now(),
                chat=Chat(id=TG_ID, type="private"),
                text=getattr(method, "text", None),
            )
        return True

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        yield b""

    def texts(self) -> list[str]:
        return [m.text for m in self.sent if isinstance(m, SendMessage)]

    def last_markup(self):
        for m in reversed(self.sent):
            if isinstance(m, SendMessage) and m.reply_markup is not None:
                return m.reply_markup
        return None


@pytest.fixture
async def chat(database, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "http://localhost:8000")
    monkeypatch.setenv("TRIAL_DAYS", "30")
    from app.config import get_settings

    get_settings.cache_clear()
    session = FakeSession()
    bot = Bot("42:TEST", session=session)
    dp = _dispatcher()
    user = User(id=TG_ID, is_bot=False, first_name="Тест")
    tg_chat = Chat(id=TG_ID, type="private")

    async def say(text: str) -> list[str]:
        before = len(session.texts())
        msg = Message(message_id=next(_ids), date=datetime.now(), chat=tg_chat, from_user=user, text=text)
        if text.startswith("/"):
            from aiogram.types import MessageEntity

            cmd = text.split()[0]
            msg = msg.model_copy(update={"entities": [MessageEntity(type="bot_command", offset=0, length=len(cmd))]})
        await dp.feed_update(bot, Update(update_id=next(_ids), message=msg))
        return session.texts()[before:]

    async def press(data: str) -> list[str]:
        before = len(session.texts())
        anchor = Message(message_id=next(_ids), date=datetime.now(), chat=tg_chat, from_user=user, text="…")
        call = CallbackQuery(id=str(next(_ids)), from_user=user, chat_instance="x", data=data, message=anchor)
        await dp.feed_update(bot, Update(update_id=next(_ids), callback_query=call))
        assert any(isinstance(m, AnswerCallbackQuery) for m in session.sent)
        return session.texts()[before:]

    class Chat_:
        pass

    c = Chat_()
    c.say, c.press, c.session = say, press, session
    return c


def _buttons(markup) -> list:
    return [b for row in markup.inline_keyboard for b in row]


async def _onboard(chat) -> list[str]:
    out = await chat.say("/start")
    assert any("Принимаю" in b.text for b in _buttons(chat.session.last_markup()))
    # Без https кнопок мини-приложения нет
    assert all(b.web_app is None for m in chat.session.sent if getattr(m, "reply_markup", None) for b in _buttons(m.reply_markup))
    await chat.press("ob:accept")
    await chat.press("ob:goal:lose")
    await chat.press("ob:sex:f")
    await chat.say("42")
    await chat.say("165 см")
    await chat.say("92,5")
    await chat.say("70")
    await chat.press("ob:act:low")
    await chat.press("ob:r:fish")
    return out + await chat.press("ob:done")


async def test_chat_onboarding_and_logging(chat):
    done = await _onboard(chat)
    assert "Готово" in done[-1] and "Белок" in done[-1]
    assert "30 дней" in chat.session.texts()[0]

    async with db.sessionmaker()() as session:
        user = await services.get_or_create_user(session, TG_ID)
        assert user.onboarded_at is not None and user.restrictions == ["fish"]
        assert user.start_weight_kg == 92.5 and user.trial_ends_at is not None

    out = await chat.say("2 яйца и творог 150 г")
    assert out and out[0].startswith("Записал")
    markup = chat.session.last_markup()
    assert all(b.web_app is None for b in _buttons(markup))

    out = await chat.say("/weight 91,8")
    assert "91.8" in out[0]
    out = await chat.say("/profile")
    assert "Белок" in out[0] and "рыб" in out[0]
    out = await chat.say("/today")
    assert "Белок" in out[0] or "белок" in out[0].lower()


async def test_age_under_18_stops(chat):
    await chat.say("/start")
    await chat.press("ob:accept")
    await chat.press("ob:goal:protein")
    await chat.press("ob:sex:m")
    out = await chat.say("16")
    assert "18+" in out[0]
    # Состояние сброшено: текст больше не считается ответом настройки
    out = await chat.say("творог")
    assert "настроим" in out[0]


async def test_target_below_bmi_reasked(chat):
    await chat.say("/start")
    await chat.press("ob:accept")
    await chat.press("ob:goal:lose")
    await chat.press("ob:sex:f")
    await chat.say("30")
    await chat.say("170")
    await chat.say("60")
    out = await chat.say("45")
    assert "ниже нормы" in out[0]
    out = await chat.say("58")
    assert "активность" in out[0]


async def test_bad_number_reasked(chat):
    await chat.say("/start")
    await chat.press("ob:accept")
    await chat.press("ob:goal:lose")
    await chat.press("ob:sex:f")
    out = await chat.say("сорок")
    assert "Не понял число" in out[0]


async def test_setup_again_and_delete(chat):
    await _onboard(chat)
    out = await chat.say("/setup")
    assert "Обновим" in out[0]
    await chat.press("ob:goal:maintain")
    await chat.press("ob:sex:f")
    for v in ("42", "165", "90", "72"):
        await chat.say(v)
    await chat.press("ob:act:moderate")
    out = await chat.press("ob:done")
    assert "Готово" in out[-1] and "Бесплатный доступ" not in out[-1]
    async with db.sessionmaker()() as session:
        user = await services.get_or_create_user(session, TG_ID)
        assert user.goal_mode == "maintain" and user.start_weight_kg == 92.5

    await chat.press("delete_all")
    async with db.sessionmaker()() as session:
        user = await services.get_or_create_user(session, TG_ID)
        assert user.onboarded_at is None
