"""Модели базы данных.

Принцип минимизации данных (152-ФЗ): не храним ФИО, телефон, email, диагнозы,
названия лекарств и дозировки. Пользователь идентифицируется только Telegram ID.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    """Текущее время UTC без tzinfo (единый формат для SQLite и PostgreSQL)."""
    return datetime.now(UTC).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    tg_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    onboarded_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Профиль
    goal_mode: Mapped[str | None] = mapped_column(String(20))  # lose / maintain / protein
    sex: Mapped[str | None] = mapped_column(String(1))  # f / m
    age: Mapped[int | None] = mapped_column(Integer)
    height_cm: Mapped[float | None] = mapped_column(Float)
    start_weight_kg: Mapped[float | None] = mapped_column(Float)
    target_weight_kg: Mapped[float | None] = mapped_column(Float)
    activity: Mapped[str | None] = mapped_column(String(20))  # low / moderate / high
    restrictions_json: Mapped[str] = mapped_column(Text, default="[]")
    tz_offset_min: Mapped[int] = mapped_column(Integer, default=180)  # минут к UTC, Москва = +180

    # Цели на день (пересчитываются при изменении профиля)
    protein_g: Mapped[int | None] = mapped_column(Integer)
    protein_min_g: Mapped[int | None] = mapped_column(Integer)
    water_ml: Mapped[int | None] = mapped_column(Integer)
    fiber_g: Mapped[int | None] = mapped_column(Integer)
    kcal_min: Mapped[int | None] = mapped_column(Integer)
    kcal_max: Mapped[int | None] = mapped_column(Integer)

    # Напоминания
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    protein_check_hour: Mapped[int] = mapped_column(Integer, default=16)
    evening_summary_hour: Mapped[int] = mapped_column(Integer, default=21)
    # Своё еженедельное напоминание (текст задаёт пользователь, мы его не анализируем)
    custom_reminder_text: Mapped[str | None] = mapped_column(String(120))
    custom_reminder_weekday: Mapped[int | None] = mapped_column(Integer)  # 0 = понедельник
    custom_reminder_hour: Mapped[int | None] = mapped_column(Integer)

    # Доступ
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    blocked_bot: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def restrictions(self) -> list[str]:
        try:
            value = json.loads(self.restrictions_json or "[]")
        except ValueError:
            return []
        return [str(v) for v in value] if isinstance(value, list) else []

    @restrictions.setter
    def restrictions(self, value: list[str]) -> None:
        self.restrictions_json = json.dumps(sorted(set(value)), ensure_ascii=False)


class ConsentLog(Base):
    """Журнал согласий: какой документ, какой версии и когда принят."""

    __tablename__ = "consent_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # offer / personal_data / autopay
    version: Mapped[str] = mapped_column(String(30))
    accepted: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FoodLog(Base):
    __tablename__ = "food_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    logged_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    local_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD в поясе пользователя
    source: Mapped[str] = mapped_column(String(10), default="text")  # text / voice / photo / manual
    text: Mapped[str] = mapped_column(Text, default="")
    items_json: Mapped[str] = mapped_column(Text, default="[]")
    kcal: Mapped[float] = mapped_column(Float, default=0)
    protein: Mapped[float] = mapped_column(Float, default=0)
    fat: Mapped[float] = mapped_column(Float, default=0)
    carbs: Mapped[float] = mapped_column(Float, default=0)
    fiber: Mapped[float] = mapped_column(Float, default=0)

    @property
    def items(self) -> list[dict]:
        try:
            return json.loads(self.items_json or "[]")
        except ValueError:
            return []


class WaterLog(Base):
    __tablename__ = "water_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    logged_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    local_date: Mapped[str] = mapped_column(String(10), index=True)
    ml: Mapped[int] = mapped_column(Integer)


class BodyLog(Base):
    """Вес, талия и самочувствие. Одна запись на день (последняя перезаписывает)."""

    __tablename__ = "body_logs"
    __table_args__ = (UniqueConstraint("user_id", "local_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    local_date: Mapped[str] = mapped_column(String(10))
    weight_kg: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)
    energy: Mapped[int | None] = mapped_column(Integer)  # 1–5
    comfort: Mapped[int | None] = mapped_column(Integer)  # 1–5, комфорт пищеварения
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20))  # yookassa / stars
    plan: Mapped[str] = mapped_column(String(20))  # month / quarter / year
    status: Mapped[str] = mapped_column(String(20), default="active")  # active / canceled / expired
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True)
    # ID сохранённого способа оплаты в ЮKassa (сами данные карты у нас не хранятся)
    payment_method_id: Mapped[str | None] = mapped_column(String(64))
    # Для Stars: ID платежа подписки, нужен для отмены через Bot API
    stars_charge_id: Mapped[str | None] = mapped_column(String(128))
    # Email для чеков автопродления — только если включены «Чеки от ЮKassa»; удаляется при отмене
    receipt_email: Mapped[str | None] = mapped_column(String(254))
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime)
    renewal_notified_at: Mapped[datetime | None] = mapped_column(DateTime)
    renewal_failures: Mapped[int] = mapped_column(Integer, default=0)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(128))
    plan: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20), default="initial")  # initial / renewal
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(5))  # RUB / XTR
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending / succeeded / canceled
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)


class ReminderLog(Base):
    """Какие напоминания уже отправлены, чтобы не слать повторно."""

    __tablename__ = "reminder_logs"
    __table_args__ = (UniqueConstraint("user_id", "kind", "local_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.tg_id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    local_date: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
