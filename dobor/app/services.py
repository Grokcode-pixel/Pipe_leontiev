"""Бизнес-логика, общая для бота и мини-приложения."""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import provider as ai
from app.config import get_settings
from app.models import (
    BodyLog,
    ConsentLog,
    FoodLog,
    Payment,
    ReminderLog,
    Subscription,
    User,
    WaterLog,
    utcnow,
)
from app.nutrition import parser, targets
from app.nutrition.snacks import RESTRICTION_TAGS

log = logging.getLogger(__name__)


# ---------- Тарифы ----------


@dataclass(frozen=True)
class Plan:
    code: str
    title: str
    days: int
    price_rub: int


def plans() -> dict[str, Plan]:
    s = get_settings()
    return {
        "month": Plan("month", "1 месяц", 30, s.price_month_rub),
        "quarter": Plan("quarter", "3 месяца", 91, s.price_quarter_rub),
        "year": Plan("year", "12 месяцев", 365, s.price_year_rub),
    }


# ---------- Время пользователя ----------


def local_now(user: User, now: datetime | None = None) -> datetime:
    return (now or utcnow()) + timedelta(minutes=user.tz_offset_min or 0)


def local_date(user: User, now: datetime | None = None) -> str:
    return local_now(user, now).date().isoformat()


# ---------- Пользователь и доступ ----------


async def get_or_create_user(session: AsyncSession, tg_id: int) -> User:
    user = await session.get(User, tg_id)
    if user is None:
        user = User(tg_id=tg_id)
        session.add(user)
        await session.flush()
    return user


async def current_subscription(session: AsyncSession, user_id: int) -> Subscription | None:
    """Подписка, дающая доступ сейчас (в том числе отменённая, но ещё не истёкшая)."""
    res = await session.execute(
        select(Subscription)
        .where(
            Subscription.user_id == user_id,
            Subscription.status.in_(("active", "canceled")),
            Subscription.expires_at > utcnow(),
        )
        .order_by(Subscription.expires_at.desc())
        .limit(1)
    )
    return res.scalar_one_or_none()


async def access_info(session: AsyncSession, user: User) -> dict:
    now = utcnow()
    trial_active = bool(user.trial_ends_at and user.trial_ends_at > now)
    sub = await current_subscription(session, user.tg_id)
    sub_info = None
    if sub:
        sub_info = {
            "plan": sub.plan,
            "provider": sub.provider,
            "expires_at": sub.expires_at.isoformat() + "Z",
            "auto_renew": sub.auto_renew and sub.status == "active",
            "status": sub.status,
        }
    return {
        "has_access": trial_active or sub is not None,
        "trial_active": trial_active,
        "trial_ends_at": user.trial_ends_at.isoformat() + "Z" if user.trial_ends_at else None,
        "subscription": sub_info,
    }


async def has_access(session: AsyncSession, user: User) -> bool:
    return (await access_info(session, user))["has_access"]


# ---------- Профиль и онбординг ----------


def apply_profile(user: User, data: dict) -> targets.Targets:
    """Проверить и сохранить профиль, пересчитать цели. Бросает targets.ProfileError."""
    profile = targets.Profile(
        sex=data["sex"],
        age=int(data["age"]),
        height_cm=float(data["height_cm"]),
        weight_kg=float(data["weight_kg"]),
        target_weight_kg=float(data["target_weight_kg"]),
        activity=data.get("activity") or "low",
        goal_mode=data.get("goal_mode") or "lose",
    )
    t = targets.calculate(profile)
    user.sex = profile.sex
    user.age = profile.age
    user.height_cm = profile.height_cm
    if user.start_weight_kg is None or data.get("reset_start_weight"):
        user.start_weight_kg = profile.weight_kg
    user.target_weight_kg = profile.target_weight_kg
    user.activity = profile.activity
    user.goal_mode = profile.goal_mode
    restrictions = [r for r in data.get("restrictions") or [] if r in RESTRICTION_TAGS]
    user.restrictions = restrictions
    user.protein_g = t.protein_g
    user.protein_min_g = t.protein_min_g
    user.water_ml = t.water_ml
    user.fiber_g = t.fiber_g
    user.kcal_min = t.kcal_min
    user.kcal_max = t.kcal_max
    return t


def targets_dict(user: User) -> dict:
    return {
        "protein_g": user.protein_g,
        "protein_min_g": user.protein_min_g,
        "water_ml": user.water_ml,
        "fiber_g": user.fiber_g,
        "kcal_min": user.kcal_min,
        "kcal_max": user.kcal_max,
    }


async def complete_onboarding(session: AsyncSession, user: User, data: dict) -> targets.Targets:
    s = get_settings()
    if not (data.get("consent_offer") and data.get("consent_personal_data")):
        raise targets.ProfileError("Чтобы продолжить, нужно принять условия и дать согласие на обработку данных")
    if "tz_offset_min" in data and data["tz_offset_min"] is not None:
        user.tz_offset_min = max(-720, min(840, int(data["tz_offset_min"])))
    t = apply_profile(user, {**data, "reset_start_weight": True})
    now = utcnow()
    session.add(ConsentLog(user_id=user.tg_id, kind="offer", version=s.offer_version))
    session.add(ConsentLog(user_id=user.tg_id, kind="personal_data", version=s.privacy_version))
    first_time = user.onboarded_at is None
    user.onboarded_at = user.onboarded_at or now
    if first_time and user.trial_ends_at is None:
        user.trial_ends_at = now + timedelta(days=s.trial_days)
    await save_body(session, user, local_date(user), weight_kg=float(data["weight_kg"]))
    return t


# ---------- Еда ----------


async def analyze_text(text: str) -> dict:
    """Разобрать текст: сначала своя база, при нераспознанных словах — ИИ (если подключён)."""
    result = parser.parse(text)
    items = [i.as_dict() for i in result.items]
    unknown = result.unknown
    used_ai = False
    s = get_settings()
    if (unknown or not items) and s.ai_enabled:
        try:
            ai_items = await ai.parse_text(text)
        except ai.AIError:
            ai_items = []
        if ai_items:
            items = [i.as_dict() for i in ai_items]
            unknown = []
            used_ai = True
    return {"items": items, "unknown": unknown, "used_ai": used_ai, "totals": parser.sum_items(items)}


async def analyze_photo(image: bytes, caption: str = "") -> dict:
    ai_items = await ai.parse_photo(image, caption)
    items = [i.as_dict() for i in ai_items]
    return {"items": items, "unknown": [], "used_ai": True, "totals": parser.sum_items(items)}


def clean_items(items: list[dict]) -> list[dict]:
    """Пересчитать присланные клиентом элементы по нашей базе (клиенту не доверяем)."""
    out = []
    for raw in items[:30]:
        if not isinstance(raw, dict):
            continue
        item = parser.recompute(raw)
        if item["grams"] > 0:
            out.append(item)
    return out


def _apply_items(entry: FoodLog, items: list[dict]) -> None:
    totals = parser.sum_items(items)
    entry.items_json = json.dumps(items, ensure_ascii=False)
    entry.kcal = totals["kcal"]
    entry.protein = totals["protein"]
    entry.fat = totals["fat"]
    entry.carbs = totals["carbs"]
    entry.fiber = totals["fiber"]


async def save_food(session: AsyncSession, user: User, items: list[dict], text: str = "", source: str = "text") -> FoodLog:
    items = clean_items(items)
    if not items:
        raise ValueError("Нечего сохранить")
    entry = FoodLog(
        user_id=user.tg_id,
        local_date=local_date(user),
        source=source if source in ("text", "voice", "photo", "manual") else "text",
        text=text[:500],
    )
    _apply_items(entry, items)
    session.add(entry)
    await session.flush()
    return entry


async def get_food(session: AsyncSession, user: User, log_id: int) -> FoodLog | None:
    entry = await session.get(FoodLog, log_id)
    if entry is None or entry.user_id != user.tg_id:
        return None
    return entry


async def update_food(session: AsyncSession, user: User, log_id: int, items: list[dict]) -> FoodLog | None:
    entry = await get_food(session, user, log_id)
    if entry is None:
        return None
    items = clean_items(items)
    if not items:
        await session.delete(entry)
        return None
    _apply_items(entry, items)
    return entry


async def delete_food(session: AsyncSession, user: User, log_id: int) -> bool:
    entry = await get_food(session, user, log_id)
    if entry is None:
        return False
    await session.delete(entry)
    return True


def food_dict(entry: FoodLog, user: User) -> dict:
    t = entry.logged_at + timedelta(minutes=user.tz_offset_min or 0)
    return {
        "id": entry.id,
        "time": t.strftime("%H:%M"),
        "date": entry.local_date,
        "source": entry.source,
        "text": entry.text,
        "items": entry.items,
        "kcal": round(entry.kcal),
        "protein": round(entry.protein, 1),
        "fat": round(entry.fat, 1),
        "carbs": round(entry.carbs, 1),
        "fiber": round(entry.fiber, 1),
    }


# ---------- Вода и тело ----------


async def add_water(session: AsyncSession, user: User, ml: int) -> None:
    ml = max(50, min(int(ml), 2000))
    session.add(WaterLog(user_id=user.tg_id, local_date=local_date(user), ml=ml))
    await session.flush()


async def undo_water(session: AsyncSession, user: User) -> bool:
    res = await session.execute(
        select(WaterLog)
        .where(WaterLog.user_id == user.tg_id, WaterLog.local_date == local_date(user))
        .order_by(WaterLog.id.desc())
        .limit(1)
    )
    entry = res.scalar_one_or_none()
    if entry is None:
        return False
    await session.delete(entry)
    return True


async def save_body(
    session: AsyncSession,
    user: User,
    date: str,
    weight_kg: float | None = None,
    waist_cm: float | None = None,
    energy: int | None = None,
    comfort: int | None = None,
) -> BodyLog:
    res = await session.execute(select(BodyLog).where(BodyLog.user_id == user.tg_id, BodyLog.local_date == date))
    entry = res.scalar_one_or_none()
    if entry is None:
        entry = BodyLog(user_id=user.tg_id, local_date=date)
        session.add(entry)
    if weight_kg is not None:
        if not 30 <= weight_kg <= 350:
            raise ValueError("Проверьте вес")
        entry.weight_kg = round(weight_kg, 1)
    if waist_cm is not None:
        if not 40 <= waist_cm <= 250:
            raise ValueError("Проверьте обхват талии")
        entry.waist_cm = round(waist_cm, 1)
    if energy is not None:
        entry.energy = max(1, min(5, int(energy)))
    if comfort is not None:
        entry.comfort = max(1, min(5, int(comfort)))
    await session.flush()
    return entry


# ---------- Сводка за день и прогресс ----------


async def day_summary(session: AsyncSession, user: User, date: str | None = None) -> dict:
    date = date or local_date(user)
    foods = (
        await session.execute(
            select(FoodLog).where(FoodLog.user_id == user.tg_id, FoodLog.local_date == date).order_by(FoodLog.logged_at)
        )
    ).scalars().all()
    water = (
        await session.execute(
            select(func.coalesce(func.sum(WaterLog.ml), 0)).where(
                WaterLog.user_id == user.tg_id, WaterLog.local_date == date
            )
        )
    ).scalar_one()
    body = (
        await session.execute(select(BodyLog).where(BodyLog.user_id == user.tg_id, BodyLog.local_date == date))
    ).scalar_one_or_none()
    totals = {
        "kcal": round(sum(f.kcal for f in foods)),
        "protein": round(sum(f.protein for f in foods), 1),
        "fat": round(sum(f.fat for f in foods), 1),
        "carbs": round(sum(f.carbs for f in foods), 1),
        "fiber": round(sum(f.fiber for f in foods), 1),
        "water_ml": int(water or 0),
    }
    t = targets_dict(user)
    warnings: list[str] = []
    is_today = date == local_date(user)
    hour = local_now(user).hour
    if t["kcal_min"] and (not is_today or hour >= 18) and foods and totals["kcal"] < t["kcal_min"] * 0.6:
        warnings.append(
            "Сегодня очень мало еды. Даже без аппетита организму нужна энергия: попробуйте маленькую "
            "белковую порцию или тёплый напиток с молоком."
        )
    if t["kcal_max"] and totals["kcal"] > t["kcal_max"] * 1.3:
        warnings.append("Сегодня калорий больше обычного — это нормально. Завтра просто продолжаем.")
    remaining = max(0.0, (t["protein_g"] or 0) - totals["protein"])
    return {
        "date": date,
        "is_today": is_today,
        "targets": t,
        "totals": totals,
        "protein_left": round(remaining, 1),
        "foods": [food_dict(f, user) for f in foods],
        "body": body_dict(body) if body else None,
        "warnings": warnings,
    }


def body_dict(b: BodyLog) -> dict:
    return {
        "date": b.local_date,
        "weight_kg": b.weight_kg,
        "waist_cm": b.waist_cm,
        "energy": b.energy,
        "comfort": b.comfort,
    }


async def progress(session: AsyncSession, user: User, days: int = 60) -> dict:
    days = max(7, min(days, 365))
    since = (local_now(user) - timedelta(days=days - 1)).date().isoformat()
    bodies = (
        await session.execute(
            select(BodyLog)
            .where(BodyLog.user_id == user.tg_id, BodyLog.local_date >= since)
            .order_by(BodyLog.local_date)
        )
    ).scalars().all()
    rows = (
        await session.execute(
            select(FoodLog.local_date, func.sum(FoodLog.protein), func.sum(FoodLog.kcal), func.sum(FoodLog.fiber))
            .where(FoodLog.user_id == user.tg_id, FoodLog.local_date >= since)
            .group_by(FoodLog.local_date)
            .order_by(FoodLog.local_date)
        )
    ).all()
    weights = [(b.local_date, b.weight_kg) for b in bodies if b.weight_kg]
    series = []
    for idx, (d, w) in enumerate(weights):
        dt = datetime.fromisoformat(d)
        window = [ww for dd, ww in weights[: idx + 1] if (dt - datetime.fromisoformat(dd)).days < 7]
        series.append({"date": d, "weight": w, "avg7": round(sum(window) / len(window), 1)})
    protein_target = user.protein_g or 0
    daily = [
        {"date": d, "protein": round(p or 0, 1), "kcal": round(k or 0), "fiber": round(f or 0, 1)} for d, p, k, f in rows
    ]
    days_hit = sum(1 for r in daily if protein_target and r["protein"] >= (user.protein_min_g or protein_target))
    return {
        "weights": series,
        "body": [body_dict(b) for b in bodies],
        "daily": daily,
        "start_weight_kg": user.start_weight_kg,
        "target_weight_kg": user.target_weight_kg,
        "protein_days_hit": days_hit,
        "days_logged": len(daily),
    }


# ---------- Удаление данных ----------


async def delete_all_data(session: AsyncSession, user_id: int) -> None:
    """Полное удаление данных пользователя (право по 152-ФЗ). Платёжные записи удаляем тоже:
    фискальные данные хранятся у платёжного провайдера и в чеках."""
    for model in (FoodLog, WaterLog, BodyLog, ConsentLog, ReminderLog, Payment, Subscription):
        await session.execute(delete(model).where(model.user_id == user_id))
    await session.execute(delete(User).where(User.tg_id == user_id))


# ---------- Тексты для бота ----------


def bar(value: float, target: float, width: int = 10) -> str:
    if not target:
        return ""
    filled = max(0, min(width, round(width * value / target)))
    return "▰" * filled + "▱" * (width - filled)


def format_day_short(summary: dict) -> str:
    t, tot = summary["targets"], summary["totals"]
    lines = [
        f"🥚 Белок: {tot['protein']:g} / {t['protein_g']} г  {bar(tot['protein'], t['protein_g'] or 1)}",
        f"💧 Вода: {tot['water_ml'] / 1000:.1f} / {(t['water_ml'] or 0) / 1000:.1f} л",
        f"🌾 Клетчатка: {tot['fiber']:g} / {t['fiber_g']} г",
        f"🔥 Калории: {tot['kcal']} (ориентир {t['kcal_min']}–{t['kcal_max']})",
    ]
    if summary["protein_left"] > 0:
        lines.append(f"\nДо цели по белку осталось {summary['protein_left']:g} г.")
    else:
        lines.append("\nЦель по белку на сегодня выполнена 🎉")
    return "\n".join(lines)


def format_items(items: list[dict]) -> str:
    lines = []
    for it in items:
        mark = " (проверьте граммы)" if it.get("assumed") else ""
        lines.append(f"• {it['name']} — {it['grams']} г: белок {it['protein']:g} г, {round(it['kcal'])} ккал{mark}")
    return "\n".join(lines)
