"""HTTP API мини-приложения. Авторизация — подпись Telegram (initData) в заголовке X-Telegram-Init-Data."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app import report, services, telegram_auth
from app.ai import provider as ai
from app.config import get_settings
from app.db import get_session
from app.models import ConsentLog, User
from app.nutrition import snacks, targets
from app.nutrition.foods import db as food_db
from app.payments import subscriptions, yookassa

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


# ---------- Авторизация ----------


async def current_user(request: Request, session: AsyncSession = Depends(get_session)) -> User:
    s = get_settings()
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if init_data and s.bot_token:
        try:
            tg_user = telegram_auth.validate(init_data, s.bot_token, s.init_data_ttl)
        except telegram_auth.InitDataError as exc:
            raise HTTPException(401, str(exc)) from exc
        tg_id = int(tg_user["id"])
    elif s.dev_mode:
        tg_id = int(request.headers.get("X-Dev-User-Id") or 1)
    else:
        raise HTTPException(401, "Откройте приложение из Telegram")
    user = await services.get_or_create_user(session, tg_id)
    await session.commit()
    return user


async def paid_user(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> User:
    if not user.onboarded_at:
        raise HTTPException(409, "Сначала заполните профиль")
    if not await services.has_access(session, user):
        raise HTTPException(402, "Пробный период закончился — оформите подписку, чтобы продолжить")
    return user


async def onboarded_user(user: User = Depends(current_user)) -> User:
    if not user.onboarded_at:
        raise HTTPException(409, "Сначала заполните профиль")
    return user


# ---------- Схемы ----------


class ProfileIn(BaseModel):
    goal_mode: Literal["lose", "maintain", "protein"] = "lose"
    sex: Literal["f", "m"]
    age: int = Field(ge=1, le=120)
    height_cm: float = Field(ge=50, le=260)
    weight_kg: float = Field(ge=20, le=400)
    target_weight_kg: float = Field(ge=20, le=400)
    activity: Literal["low", "moderate", "high"] = "low"
    restrictions: list[str] = []


class OnboardingIn(ProfileIn):
    consent_offer: bool
    consent_personal_data: bool
    tz_offset_min: int | None = None


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class FoodIn(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=30)
    text: str = ""
    source: Literal["text", "voice", "photo", "manual"] = "manual"


class ItemsIn(BaseModel):
    items: list[dict] = Field(max_length=30)


class WaterIn(BaseModel):
    ml: int = Field(ge=50, le=2000)


class BodyIn(BaseModel):
    date: str | None = None
    weight_kg: float | None = None
    waist_cm: float | None = None
    energy: int | None = Field(default=None, ge=1, le=5)
    comfort: int | None = Field(default=None, ge=1, le=5)


class RemindersIn(BaseModel):
    enabled: bool = True
    protein_check_hour: int = Field(default=16, ge=8, le=22)
    evening_summary_hour: int = Field(default=21, ge=12, le=23)
    custom_text: str | None = Field(default=None, max_length=120)
    custom_weekday: int | None = Field(default=None, ge=0, le=6)
    custom_hour: int | None = Field(default=None, ge=6, le=23)
    tz_offset_min: int | None = Field(default=None, ge=-720, le=840)


class CheckoutIn(BaseModel):
    plan: Literal["month", "quarter", "year"]
    provider: Literal["yookassa", "stars"]
    autopay_consent: bool = False
    email: str | None = Field(default=None, max_length=254)


# ---------- Профиль ----------


async def me_payload(session: AsyncSession, user: User) -> dict:
    s = get_settings()
    return {
        "id": user.tg_id,
        "onboarded": user.onboarded_at is not None,
        "profile": {
            "goal_mode": user.goal_mode,
            "sex": user.sex,
            "age": user.age,
            "height_cm": user.height_cm,
            "start_weight_kg": user.start_weight_kg,
            "target_weight_kg": user.target_weight_kg,
            "activity": user.activity,
            "restrictions": user.restrictions,
            "tz_offset_min": user.tz_offset_min,
        },
        "targets": services.targets_dict(user),
        "reminders": {
            "enabled": user.reminders_enabled,
            "protein_check_hour": user.protein_check_hour,
            "evening_summary_hour": user.evening_summary_hour,
            "custom_text": user.custom_reminder_text,
            "custom_weekday": user.custom_reminder_weekday,
            "custom_hour": user.custom_reminder_hour,
        },
        "access": await services.access_info(session, user),
        "plans": [
            {"code": p.code, "title": p.title, "price_rub": p.price_rub, "days": p.days} for p in services.plans().values()
        ],
        "payments": {
            "yookassa": s.yookassa_enabled,
            "stars": s.stars_enabled and bool(s.bot_token),
            "stars_price": s.price_month_stars,
            "receipt_email_required": s.yookassa_send_receipt,
        },
        "features": {"photo": s.vision_enabled, "voice": s.speech_enabled, "ai_text": s.ai_enabled},
        "restriction_labels": snacks.RESTRICTION_LABELS,
        "support": s.support_contact,
        "dev_mode": s.dev_mode,
    }


@router.get("/me")
async def me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return await me_payload(session, user)


@router.post("/targets/preview")
async def targets_preview(data: ProfileIn):
    """Расчёт без сохранения — для экрана онбординга."""
    try:
        t = targets.calculate(
            targets.Profile(
                sex=data.sex,
                age=data.age,
                height_cm=data.height_cm,
                weight_kg=data.weight_kg,
                target_weight_kg=data.target_weight_kg,
                activity=data.activity,
                goal_mode=data.goal_mode,
            )
        )
    except targets.ProfileError as exc:
        raise HTTPException(422, str(exc)) from exc
    return t.as_dict()


@router.post("/onboarding")
async def onboarding(
    data: OnboardingIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    try:
        t = await services.complete_onboarding(session, user, data.model_dump())
    except (targets.ProfileError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(422, str(exc)) from exc
    await session.commit()
    payload = await me_payload(session, user)
    payload["notes"] = list(t.notes)
    return payload


@router.put("/profile")
async def update_profile(
    data: ProfileIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)
):
    try:
        t = services.apply_profile(user, data.model_dump())
    except targets.ProfileError as exc:
        raise HTTPException(422, str(exc)) from exc
    await session.commit()
    payload = await me_payload(session, user)
    payload["notes"] = list(t.notes)
    return payload


@router.put("/reminders")
async def update_reminders(
    data: RemindersIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)
):
    user.reminders_enabled = data.enabled
    user.protein_check_hour = data.protein_check_hour
    user.evening_summary_hour = data.evening_summary_hour
    text = (data.custom_text or "").strip()
    user.custom_reminder_text = text or None
    user.custom_reminder_weekday = data.custom_weekday if text else None
    user.custom_reminder_hour = data.custom_hour if text else None
    if data.tz_offset_min is not None:
        user.tz_offset_min = data.tz_offset_min
    await session.commit()
    return await me_payload(session, user)


@router.delete("/me")
async def delete_me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """Удалить все данные. Активное автопродление отменяется."""
    sub = await subscriptions.latest_subscription(session, user.tg_id, "stars")
    if sub and sub.stars_charge_id and sub.status == "active":
        from app.bot import stars

        await stars.cancel_stars_subscription(user.tg_id, sub.stars_charge_id)
    await subscriptions.cancel(session, user.tg_id)
    await services.delete_all_data(session, user.tg_id)
    await session.commit()
    return {"ok": True}


# ---------- День, еда, вода, тело ----------


@router.get("/day")
async def day(
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    user: User = Depends(onboarded_user),
    session: AsyncSession = Depends(get_session),
):
    return await services.day_summary(session, user, date)


@router.post("/food/parse")
async def food_parse(data: TextIn, user: User = Depends(paid_user)):
    return await services.analyze_text(data.text)


@router.post("/food/photo")
async def food_photo(
    photo: UploadFile = File(...),
    caption: str = Form(default=""),
    user: User = Depends(paid_user),
):
    content = await photo.read()
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(413, "Фото слишком большое")
    try:
        return await services.analyze_photo(content, caption)
    except ai.AIError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/foods/search")
async def foods_search(q: str = Query(min_length=1, max_length=60), user: User = Depends(onboarded_user)):
    return [
        {
            "food_id": f.id,
            "name": f.name,
            "portion_g": f.portion_g,
            "portion_name": f.portion_name,
            "per100": f.per100(),
        }
        for f in food_db().search(q, limit=15)
    ]


@router.post("/food")
async def food_add(data: FoodIn, user: User = Depends(paid_user), session: AsyncSession = Depends(get_session)):
    try:
        entry = await services.save_food(session, user, data.items, data.text, data.source)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await session.commit()
    return {"entry": services.food_dict(entry, user), "day": await services.day_summary(session, user)}


@router.put("/food/{log_id}")
async def food_update(
    log_id: int, data: ItemsIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)
):
    entry = await services.get_food(session, user, log_id)
    if entry is None:
        raise HTTPException(404, "Запись не найдена")
    date = entry.local_date
    await services.update_food(session, user, log_id, data.items)
    await session.commit()
    return await services.day_summary(session, user, date)


@router.delete("/food/{log_id}")
async def food_delete(log_id: int, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)):
    entry = await services.get_food(session, user, log_id)
    if entry is None:
        raise HTTPException(404, "Запись не найдена")
    date = entry.local_date
    await services.delete_food(session, user, log_id)
    await session.commit()
    return await services.day_summary(session, user, date)


@router.post("/water")
async def water_add(data: WaterIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)):
    await services.add_water(session, user, data.ml)
    await session.commit()
    return await services.day_summary(session, user)


@router.delete("/water/last")
async def water_undo(user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)):
    await services.undo_water(session, user)
    await session.commit()
    return await services.day_summary(session, user)


@router.post("/body")
async def body_save(data: BodyIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)):
    date = data.date or services.local_date(user)
    if date > services.local_date(user):
        raise HTTPException(422, "Нельзя записать данные на будущую дату")
    try:
        entry = await services.save_body(session, user, date, data.weight_kg, data.waist_cm, data.energy, data.comfort)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await session.commit()
    return services.body_dict(entry)


@router.get("/progress")
async def progress(
    days: int = Query(default=60, ge=7, le=365),
    user: User = Depends(onboarded_user),
    session: AsyncSession = Depends(get_session),
):
    return await services.progress(session, user, days)


@router.get("/sos")
async def sos(
    gentle: bool = False, user: User = Depends(paid_user), session: AsyncSession = Depends(get_session)
):
    summary = await services.day_summary(session, user)
    options = snacks.suggest(summary["protein_left"], user.restrictions, gentle_only=gentle)
    return {"protein_left": summary["protein_left"], "options": [o.as_dict() for o in options]}


# ---------- Отчёт ----------


@router.get("/report", response_class=HTMLResponse)
async def report_html(
    days: int = Query(default=30, ge=7, le=90),
    user: User = Depends(paid_user),
    session: AsyncSession = Depends(get_session),
):
    return HTMLResponse(await report.build(session, user, days))


@router.post("/report/send")
async def report_send(
    days: int = Query(default=30, ge=7, le=90),
    user: User = Depends(paid_user),
    session: AsyncSession = Depends(get_session),
):
    from app.bot import notify

    content = await report.build(session, user, days)
    ok = await notify.send_document(user.tg_id, content.encode(), f"dnevnik_{days}_dney.html", "Ваш дневник питания")
    if not ok:
        raise HTTPException(503, "Не удалось отправить файл в Telegram")
    return {"ok": True}


# ---------- Подписка ----------


@router.post("/subscription/checkout")
async def checkout(data: CheckoutIn, user: User = Depends(onboarded_user), session: AsyncSession = Depends(get_session)):
    s = get_settings()
    if data.provider == "yookassa":
        if not s.yookassa_enabled:
            raise HTTPException(503, "Оплата картой пока не подключена")
        if data.autopay_consent:
            session.add(ConsentLog(user_id=user.tg_id, kind="autopay", version=s.offer_version))
        try:
            url = await yookassa.start_checkout(session, user.tg_id, data.plan, data.autopay_consent, data.email)
        except yookassa.YooKassaError as exc:
            await session.rollback()
            raise HTTPException(502, str(exc)) from exc
        await session.commit()
        return {"type": "redirect", "url": url}
    if not (s.stars_enabled and s.bot_token):
        raise HTTPException(503, "Оплата звёздами недоступна")
    if data.plan != "month":
        raise HTTPException(422, "Звёздами доступна только месячная подписка")
    from app.bot import stars

    link = await stars.create_subscription_link(user.tg_id)
    return {"type": "invoice", "url": link}


@router.post("/subscription/cancel")
async def cancel_subscription(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    sub = await subscriptions.latest_subscription(session, user.tg_id, "stars")
    if sub and sub.stars_charge_id and sub.status == "active":
        from app.bot import stars

        await stars.cancel_stars_subscription(user.tg_id, sub.stars_charge_id)
    canceled = await subscriptions.cancel(session, user.tg_id)
    await session.commit()
    return {"canceled": canceled is not None, "me": await me_payload(session, user)}
