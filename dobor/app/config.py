"""Настройки приложения. Все значения читаются из переменных окружения или файла .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Общее ---
    app_name: str = "Добор"
    # Публичный адрес сервера (https), на нём открывается мини-приложение и живут вебхуки
    public_url: str = "http://localhost:8000"
    # Демо-режим: мини-приложение открывается в обычном браузере без Telegram.
    # НИКОГДА не включать на боевом сервере.
    dev_mode: bool = False
    database_url: str = "sqlite+aiosqlite:///./dobor.db"
    # Версии юридических документов: при изменении текста — поднять версию
    offer_version: str = "2026-12-06"
    privacy_version: str = "2026-12-06"
    support_contact: str = "@dobor_support"

    # --- Telegram ---
    bot_token: str = ""
    # Если задан — бот работает через вебхук на {public_url}/tg/webhook, иначе long polling
    use_webhook: bool = False
    webhook_secret: str = ""
    # Через сколько секунд initData мини-приложения считается устаревшей
    init_data_ttl: int = 24 * 3600

    # --- ИИ (любой OpenAI-совместимый API на серверах в РФ) ---
    ai_base_url: str = ""  # например https://llm.api.cloud.yandex.net/v1 или свой vLLM
    ai_api_key: str = ""
    ai_text_model: str = ""
    ai_vision_model: str = ""  # пусто — распознавание фото выключено
    ai_extra_headers: str = ""  # "Header: value; Header2: value2"
    ai_timeout: float = 40.0

    # --- Распознавание речи: Yandex SpeechKit ---
    speechkit_api_key: str = ""
    speechkit_folder_id: str = ""

    # --- Подписка ---
    trial_days: int = 3
    # Цены в рублях
    price_month_rub: int = 490
    price_quarter_rub: int = 1190
    price_year_rub: int = 2990
    # Telegram Stars: только месячная подписка (ограничение Telegram — 30 дней)
    stars_enabled: bool = True
    price_month_stars: int = 250

    # --- ЮKassa ---
    yookassa_shop_id: str = ""
    yookassa_secret_key: str = ""
    # Отправлять ли чек через «Чеки от ЮKassa» (для ИП). Самозанятый пробивает чек в «Мой налог»
    yookassa_send_receipt: bool = False
    yookassa_vat_code: int = 1  # 1 — без НДС
    # Предупреждать о списании за N часов
    renewal_notice_hours: int = 24

    @property
    def yookassa_enabled(self) -> bool:
        return bool(self.yookassa_shop_id and self.yookassa_secret_key)

    @property
    def ai_enabled(self) -> bool:
        return bool(self.ai_base_url and self.ai_text_model)

    @property
    def vision_enabled(self) -> bool:
        return bool(self.ai_base_url and self.ai_vision_model)

    @property
    def speech_enabled(self) -> bool:
        return bool(self.speechkit_api_key and self.speechkit_folder_id)


@lru_cache
def get_settings() -> Settings:
    return Settings()
