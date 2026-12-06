"""ИИ-разбор еды через OpenAI-совместимый API.

Подходит для: Yandex AI Studio (OpenAI-совместимый эндпоинт), собственного vLLM/Ollama
с моделью Qwen2.5-VL на сервере в РФ, GigaChat через прокси-совместимость.

Конфиденциальность: в запрос уходит ТОЛЬКО текст или фото еды. Никаких Telegram ID,
веса, возраста и других данных пользователя. Провайдер должен обрабатывать данные в РФ.
"""

import base64
import json
import logging
import re

import httpx

from app.config import get_settings
from app.nutrition.foods import db
from app.nutrition.parser import ParsedItem, item_from_food

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты помогаешь вести дневник питания. Определи продукты и блюда и оцени вес каждой порции в граммах.
Верни ТОЛЬКО JSON без пояснений в формате:
{"items": [{"name": "гречка", "grams": 150, "kcal_100": 101, "protein_100": 3.8, "fat_100": 1.0, "carbs_100": 20, "fiber_100": 2.7}]}
Правила:
- name — простое русское название продукта или блюда (как в таблице калорийности), без брендов;
- grams — вес съеденной порции в граммах (для напитков — миллилитры);
- *_100 — пищевая ценность на 100 г готового продукта;
- соусы, масло, сахар — отдельными строками, если они заметны;
- если еды нет — верни {"items": []}.
Не давай советов и не добавляй текст вне JSON."""

JSON_RE = re.compile(r"\{.*\}", re.S)


class AIError(RuntimeError):
    pass


def _headers() -> dict:
    s = get_settings()
    headers = {"Authorization": f"Bearer {s.ai_api_key}"} if s.ai_api_key else {}
    for part in s.ai_extra_headers.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            headers[k.strip()] = v.strip()
    return headers


async def _chat(model: str, messages: list[dict]) -> str:
    s = get_settings()
    url = s.ai_base_url.rstrip("/") + "/chat/completions"
    payload = {"model": model, "messages": messages, "temperature": 0.1, "max_tokens": 800}
    try:
        async with httpx.AsyncClient(timeout=s.ai_timeout) as client:
            resp = await client.post(url, json=payload, headers=_headers())
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"] or ""
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
        log.warning("AI request failed: %s", exc)
        raise AIError("Сервис распознавания временно недоступен") from exc


def _num(value, lo: float, hi: float) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(lo, min(hi, x))


def items_from_ai_json(content: str) -> list[ParsedItem]:
    """Превратить ответ ИИ в элементы дневника. Если продукт есть в нашей базе — берём её значения."""
    m = JSON_RE.search(content)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    raw_items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        return []
    foods = db()
    items: list[ParsedItem] = []
    for raw in raw_items[:15]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()[:80]
        grams = _num(raw.get("grams"), 0, 3000)
        if not name or grams <= 0:
            continue
        food = foods.find(name)
        if food is not None:
            item = item_from_food(food, grams)
        else:
            per100 = {
                "kcal": _num(raw.get("kcal_100"), 0, 900),
                "protein": _num(raw.get("protein_100"), 0, 100),
                "fat": _num(raw.get("fat_100"), 0, 100),
                "carbs": _num(raw.get("carbs_100"), 0, 100),
                "fiber": _num(raw.get("fiber_100"), 0, 100),
            }
            item = ParsedItem(None, name[:1].upper() + name[1:], grams, per100, source="ai")
        item.source = "ai"
        items.append(item)
    return items


async def parse_text(text: str) -> list[ParsedItem]:
    s = get_settings()
    if not s.ai_enabled:
        raise AIError("ИИ не подключён")
    content = await _chat(
        s.ai_text_model,
        [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text[:1000]}],
    )
    return items_from_ai_json(content)


async def parse_photo(image: bytes, caption: str = "", mime: str = "image/jpeg") -> list[ParsedItem]:
    s = get_settings()
    if not s.vision_enabled:
        raise AIError("Распознавание фото не подключено")
    b64 = base64.b64encode(image).decode()
    user_content: list[dict] = [
        {"type": "text", "text": "Что за еда на фото и сколько её?" + (f" Подсказка: {caption[:300]}" if caption else "")},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ]
    content = await _chat(
        s.ai_vision_model,
        [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_content}],
    )
    return items_from_ai_json(content)
