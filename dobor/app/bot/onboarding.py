"""Настройка профиля прямо в чате — для режима без мини-приложения (бот на домашнем компьютере, без HTTPS).

Шаги: согласия → цель → пол → возраст → рост → вес → желаемый вес → активность → ограничения.
"""

import logging
import re
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app import services
from app.db import sessionmaker
from app.nutrition import targets
from app.nutrition.snacks import RESTRICTION_LABELS

log = logging.getLogger(__name__)
router = Router(name="onboarding")
LEGAL_DIR = Path(__file__).resolve().parents[2] / "legal"

GOALS = [
    ("lose", "Снижаю вес, аппетит снижен"),
    ("maintain", "Удерживаю вес"),
    ("protein", "Просто добирать белок"),
]
ACTIVITY = [("low", "Низкая"), ("moderate", "Средняя"), ("high", "Высокая")]
DOCS = [
    ("offer.md", "Оферта"),
    ("privacy.md", "Политика обработки данных"),
    ("consent.md", "Согласие на обработку данных"),
]


class Setup(StatesGroup):
    consent = State()
    goal = State()
    sex = State()
    age = State()
    height = State()
    weight = State()
    target = State()
    activity = State()
    restrictions = State()


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows]
    )


def parse_number(text: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", text or "")
    return float(m.group().replace(",", ".")) if m else None


QUESTIONS = {
    "age": "Сколько вам полных лет? Напишите числом, например: 42",
    "height": "Ваш рост в сантиметрах? Например: 165",
    "weight": "Ваш вес сейчас, кг? Например: 92 или 92,5",
    "target": "Какой вес для вас желаемый, кг? Например: 75",
}
RANGES = {
    "age": (18, 100, "Сервис только для взрослых 18+. Если вам меньше 18 — пожалуйста, обсудите питание с врачом."),
    "height": (120, 230, "Проверьте рост: от 120 до 230 см."),
    "weight": (35, 350, "Проверьте вес: от 35 до 350 кг."),
    "target": (35, 350, "Проверьте желаемый вес: от 35 до 350 кг."),
}
NEXT = {"age": Setup.height, "height": Setup.weight, "weight": Setup.target}


async def begin(message: Message, state: FSMContext, *, repeat: bool = False) -> None:
    """Начать настройку. При повторной настройке согласия уже даны — сразу к цели."""
    await state.clear()
    if repeat:
        await state.update_data(consent=True)
        await _ask_goal(message, state)
        return
    await state.set_state(Setup.consent)
    await message.answer(
        "Перед началом: «Добор» — дневник питания, а не медицинская услуга. Не ставит диагнозов и не даёт "
        "советов по лечению и препаратам.\n\n"
        "Я сохраню ваши ответы (пол, возраст, рост, вес) и записи о еде, чтобы считать ориентиры. "
        "Удалить всё можно в любой момент командой /delete.\n\n"
        "Нажимая «Принимаю», вы подтверждаете, что вам 18+, принимаете условия оферты и даёте согласие "
        "на обработку персональных данных.",
        reply_markup=_kb([[("📄 Документы", "ob:docs")], [("✅ Принимаю", "ob:accept")]]),
    )


@router.callback_query(Setup.consent, F.data == "ob:docs")
async def on_docs(call: CallbackQuery) -> None:
    await call.answer()
    for filename, title in DOCS:
        path = LEGAL_DIR / filename
        if path.exists():
            await call.message.answer_document(
                BufferedInputFile(path.read_bytes(), filename=filename.replace(".md", ".txt")), caption=title
            )


@router.callback_query(Setup.consent, F.data == "ob:accept")
async def on_accept(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)
    await state.update_data(consent=True)
    await _ask_goal(call.message, state)


async def _ask_goal(message: Message, state: FSMContext) -> None:
    await state.set_state(Setup.goal)
    await message.answer("Какая у вас сейчас цель?", reply_markup=_kb([[(t, f"ob:goal:{c}")] for c, t in GOALS]))


@router.callback_query(Setup.goal, F.data.startswith("ob:goal:"))
async def on_goal(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.rsplit(":", 1)[1]
    if code not in dict(GOALS):
        await call.answer()
        return
    await call.answer()
    await call.message.edit_text(f"Цель: {dict(GOALS)[code]}")
    await state.update_data(goal_mode=code)
    await state.set_state(Setup.sex)
    await call.message.answer(
        "Пол — нужен для расчёта нормы:", reply_markup=_kb([[("Женский", "ob:sex:f"), ("Мужской", "ob:sex:m")]])
    )


@router.callback_query(Setup.sex, F.data.startswith("ob:sex:"))
async def on_sex(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.rsplit(":", 1)[1]
    if code not in ("f", "m"):
        await call.answer()
        return
    await call.answer()
    await call.message.edit_text("Пол: " + ("женский" if code == "f" else "мужской"))
    await state.update_data(sex=code)
    await state.set_state(Setup.age)
    await call.message.answer(QUESTIONS["age"])


@router.message(StateFilter(Setup.age, Setup.height, Setup.weight, Setup.target), F.text & ~F.text.startswith("/"))
async def on_number(message: Message, state: FSMContext) -> None:
    field = (await state.get_state()).split(":")[1]
    value = parse_number(message.text)
    if value is None:
        await message.answer("Не понял число 🙂 " + QUESTIONS[field])
        return
    low, high, error = RANGES[field]
    if field == "age" and value < low:
        await state.clear()
        await message.answer(error)
        return
    if not low <= value <= high:
        await message.answer("Проверьте возраст." if field == "age" else error)
        return
    await state.update_data(**{field: value})
    if field == "target":
        data = await state.get_data()
        min_target = targets.weight_for_bmi(targets.MIN_BMI, data["height"])
        if value < min_target:
            await message.answer(
                f"При вашем росте мы не ставим цель ниже {min_target:.0f} кг: это ниже нормы (ИМТ 18,5). "
                "Обсудите цель с врачом. Напишите другой желаемый вес:"
            )
            return
        await state.set_state(Setup.activity)
        await message.answer(
            "Ваша обычная активность (прогулки, спорт, работа на ногах)?",
            reply_markup=_kb([[(t, f"ob:act:{c}") for c, t in ACTIVITY]]),
        )
        return
    await state.set_state(NEXT[field])
    await message.answer(QUESTIONS[NEXT[field].state.split(":")[1]])


@router.callback_query(Setup.activity, F.data.startswith("ob:act:"))
async def on_activity(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.rsplit(":", 1)[1]
    if code not in dict(ACTIVITY):
        await call.answer()
        return
    await call.answer()
    await call.message.edit_text(f"Активность: {dict(ACTIVITY)[code].lower()}")
    await state.update_data(activity=code, restrictions=[])
    await state.set_state(Setup.restrictions)
    await call.message.answer(
        "Есть продукты, которые вы не едите? Отметьте и нажмите «Готово» (или сразу «Готово»).",
        reply_markup=_restrictions_kb([]),
    )


def _restrictions_kb(selected: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [(("✅ " if code in selected else "") + label, f"ob:r:{code}")] for code, label in RESTRICTION_LABELS.items()
    ]
    rows.append([("Готово ➡️", "ob:done")])
    return _kb(rows)


@router.callback_query(Setup.restrictions, F.data.startswith("ob:r:"))
async def on_restriction(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.split(":", 2)[2]
    data = await state.get_data()
    selected = list(data.get("restrictions") or [])
    if code in RESTRICTION_LABELS:
        selected = [r for r in selected if r != code] if code in selected else selected + [code]
        await state.update_data(restrictions=selected)
        await call.message.edit_reply_markup(reply_markup=_restrictions_kb(selected))
    await call.answer()


@router.callback_query(Setup.restrictions, F.data == "ob:done")
async def on_done(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)
    data = await state.get_data()
    profile = {
        "consent_offer": data.get("consent"),
        "consent_personal_data": data.get("consent"),
        "goal_mode": data["goal_mode"],
        "sex": data["sex"],
        "age": int(data["age"]),
        "height_cm": data["height"],
        "weight_kg": data["weight"],
        "target_weight_kg": data["target"],
        "activity": data["activity"],
        "restrictions": data.get("restrictions") or [],
    }
    try:
        async with sessionmaker()() as session:
            user = await services.get_or_create_user(session, call.from_user.id)
            first_time = user.onboarded_at is None
            if first_time:
                profile["tz_offset_min"] = 180  # Москва; меняется в мини-приложении
                t = await services.complete_onboarding(session, user, profile)
            else:
                t = services.apply_profile(user, profile)
                await services.save_body(session, user, services.local_date(user), weight_kg=profile["weight_kg"])
            trial_until = user.trial_ends_at
            await session.commit()
    except targets.ProfileError as exc:
        await state.set_state(Setup.age)
        await call.message.answer(f"{exc}\n\nДавайте проверим ответы ещё раз. " + QUESTIONS["age"])
        return
    await state.clear()
    text = [
        "Готово! Ваши ориентиры на день:",
        f"🥩 Белок: {t.protein_g} г (минимум {t.protein_min_g} г)",
        f"💧 Вода: {t.water_ml / 1000:.1f} л",
        f"🌾 Клетчатка: {t.fiber_g} г",
        f"🔥 Калории: {t.kcal_min}–{t.kcal_max} ккал — не ниже нижней границы",
    ]
    text += [f"ℹ️ {n}" for n in t.notes]
    if first_time and trial_until:
        text.append(f"\nБесплатный доступ до {trial_until:%d.%m.%Y}.")
    text.append(
        "\nТеперь просто пишите, что съели, например: «2 яйца и творог 150 г» или «кофе с молоком».\n"
        "Команды: /today — итог дня, /water — вода, /sos — чем добрать белок, /weight 91.5 — записать вес."
    )
    await call.message.answer("\n".join(text))


@router.message(StateFilter(Setup), Command("stop"))
async def stop_setup(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Настройку остановил. Начать заново — /setup")
