"""Распознавание голосовых сообщений через Yandex SpeechKit (синхронный API v1).

Голосовые Telegram приходят в формате OGG/Opus — SpeechKit принимает его напрямую.
Ограничение синхронного API: до 30 секунд и 1 МБ.
"""

import logging

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

STT_URL = "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
MAX_BYTES = 1024 * 1024


class SpeechError(RuntimeError):
    pass


async def recognize(audio_ogg: bytes) -> str:
    s = get_settings()
    if not s.speech_enabled:
        raise SpeechError("Распознавание голоса не подключено — напишите, пожалуйста, текстом")
    if len(audio_ogg) > MAX_BYTES:
        raise SpeechError("Голосовое слишком длинное — запишите покороче (до 30 секунд)")
    params = {"lang": "ru-RU", "folderId": s.speechkit_folder_id, "format": "oggopus"}
    headers = {"Authorization": f"Api-Key {s.speechkit_api_key}"}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(STT_URL, params=params, headers=headers, content=audio_ogg)
            resp.raise_for_status()
            text = resp.json().get("result", "")
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("SpeechKit failed: %s", exc)
        raise SpeechError("Не получилось распознать голос — попробуйте ещё раз или напишите текстом") from exc
    if not text.strip():
        raise SpeechError("Не расслышал — попробуйте ещё раз или напишите текстом")
    return text.strip()
