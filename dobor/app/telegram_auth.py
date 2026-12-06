"""Проверка подлинности данных мини-приложения Telegram (initData).

Алгоритм из документации Telegram (Validating data received via the Mini App):
secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
hash = hex(HMAC_SHA256(key=secret_key, msg=data_check_string)),
где data_check_string — все поля, кроме hash, отсортированные по ключу, в виде "key=value", через "\\n".
"""

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


class InitDataError(ValueError):
    pass


def sign(fields: dict[str, str], bot_token: str) -> str:
    """Подписать поля (используется в тестах и для отладки)."""
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()


def validate(init_data: str, bot_token: str, max_age: int = 24 * 3600, now: float | None = None) -> dict:
    """Проверить initData. Возвращает объект user из Telegram. Бросает InitDataError."""
    if not init_data or not bot_token:
        raise InitDataError("Нет данных авторизации")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    # Поле signature (если есть) участвует в проверке hash, поэтому удаляем только hash
    received = pairs.pop("hash", None)
    if not received:
        raise InitDataError("Нет подписи")
    expected = sign(pairs, bot_token)
    if not hmac.compare_digest(expected, received):
        raise InitDataError("Неверная подпись")
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise InitDataError("Неверная дата") from exc
    if max_age and (now or time.time()) - auth_date > max_age:
        raise InitDataError("Сессия устарела, откройте приложение заново")
    try:
        user = json.loads(pairs.get("user", "{}"))
    except ValueError as exc:
        raise InitDataError("Неверные данные пользователя") from exc
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        raise InitDataError("Нет пользователя")
    return user
