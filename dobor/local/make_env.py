"""Создать файл .env для запуска бота на своём компьютере (режим «только чат», без сервера и HTTPS)."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")


def main() -> int:
    if ENV.exists():
        return 0
    print()
    print("Первый запуск. Нужен токен бота от @BotFather (строка вида 123456789:AAE...).")
    print("Он сохранится только в файле .env на этом компьютере.")
    while True:
        try:
            token = input("Вставьте токен и нажмите Enter: ").strip().strip('"').strip("'")
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if TOKEN_RE.match(token):
            break
        print("Похоже, это не токен. Скопируйте его из сообщения @BotFather целиком и попробуйте ещё раз.")
    ENV.write_text(
        "\n".join(
            [
                "# Запуск на своём компьютере: бот работает прямо в чате, без мини-приложения",
                f"BOT_TOKEN={token}",
                "PUBLIC_URL=http://localhost:8000",
                "USE_WEBHOOK=false",
                "DEV_MODE=false",
                "DATABASE_URL=sqlite+aiosqlite:///./dobor.db",
                "# Бета-тест: 30 дней бесплатно, оплата выключена",
                "TRIAL_DAYS=30",
                "STARS_ENABLED=false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print("Настройки сохранены в файл .env")
    return 0


if __name__ == "__main__":
    sys.exit(main())
