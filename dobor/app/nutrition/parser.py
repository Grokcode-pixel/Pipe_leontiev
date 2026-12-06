"""Разбор свободного текста о еде без ИИ: «2 яйца, творог 150 г и полстакана кефира».

Алгоритм: текст → токены → леммы (pymorphy3). Идём слева направо, ищем самое длинное
совпадение с синонимами из базы. Количество (число + единица) берём перед продуктом
или сразу после него. Если количества нет — берём стандартную порцию и помечаем,
что граммы стоит проверить.
"""

import re
from dataclasses import dataclass, field

from app.nutrition.foods import Food, FoodDB, db, lemma, normalize, tokenize

WORD_NUMBERS = {
    "один": 1, "одна": 1, "одно": 1, "раз": 1,
    "два": 2, "две": 2, "пара": 2, "пару": 2, "парочка": 2,
    "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
    "пол": 0.5, "половина": 0.5, "половинка": 0.5, "треть": 0.33, "четверть": 0.25,
    "полтора": 1.5, "полторы": 1.5, "несколько": 2, "немного": 0.5, "чуть": 0.5,
}

# Единицы: лемма → (тип, граммов на единицу). Тип "portion" — стандартная порция продукта.
UNITS: dict[str, tuple[str, float]] = {
    "г": ("g", 1), "гр": ("g", 1), "грамм": ("g", 1), "грамма": ("g", 1), "граммов": ("g", 1),
    "кг": ("g", 1000), "килограмм": ("g", 1000),
    "мл": ("g", 1), "миллилитр": ("g", 1), "л": ("g", 1000), "литр": ("g", 1000),
    "шт": ("portion", 1), "штука": ("portion", 1), "штучка": ("portion", 1),
    "порция": ("portion", 1), "кусок": ("portion", 1), "кусочек": ("portion", 1),
    "ломтик": ("portion", 1), "долька": ("portion", 1), "пластинка": ("portion", 1),
    "ложка": ("g", 15), "ст": ("g", 15), "чайный": ("tsp", 5), "ч": ("tsp", 5), "ложечка": ("g", 5),
    "стакан": ("g", 200), "стаканчик": ("g", 150), "кружка": ("g", 250), "чашка": ("g", 200),
    "тарелка": ("g", 300), "миска": ("g", 300), "пиала": ("g", 250),
    "банка": ("can", 140), "банк": ("can", 140), "баночка": ("portion", 1), "бутылка": ("g", 500), "бутылочка": ("portion", 1),
    "горсть": ("g", 30), "горсточка": ("g", 20), "пачка": ("g", 180), "упаковка": ("g", 180),
    "бокал": ("g", 150), "рюмка": ("g", 50), "лист": ("portion", 1),
}

STOP_WORDS = {
    "и", "с", "со", "на", "в", "во", "из", "под", "без", "а", "еще", "ещё", "плюс", "потом", "немножко",
    "я", "съесть", "съел", "съела", "выпить", "выпил", "выпила", "поесть", "поел", "поела", "есть",
    "завтрак", "обед", "ужин", "перекус", "полдник", "утро", "день", "вечер", "сегодня", "на", "мой",
    "был", "быть", "небольшой", "маленький", "большой", "свой", "это", "вот", "примерно", "около",
    "где", "то", "по", "к", "у", "о", "за", "до", "типа", "вроде", "ну", "так", "весь", "сам",
    "вчера", "утром", "днем", "вечером", "ночью", "сейчас", "только", "что", "как", "тоже", "также",
}

POL_PREFIX = re.compile(r"^пол(?:-)?([а-я]+)$")


@dataclass
class ParsedItem:
    food_id: str | None
    name: str
    grams: float
    per100: dict
    assumed: bool = False  # граммы взяты по умолчанию — стоит проверить
    source: str = "db"  # db / ai

    def totals(self) -> dict:
        k = self.grams / 100
        return {key: round(val * k, 1) for key, val in self.per100.items()}

    def as_dict(self) -> dict:
        return {
            "food_id": self.food_id,
            "name": self.name,
            "grams": round(self.grams),
            "per100": self.per100,
            "assumed": self.assumed,
            "source": self.source,
            **self.totals(),
        }


@dataclass
class ParseResult:
    items: list[ParsedItem] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    def totals(self) -> dict:
        return sum_items([i.as_dict() for i in self.items])


def sum_items(items: list[dict]) -> dict:
    keys = ("kcal", "protein", "fat", "carbs", "fiber")
    return {k: round(sum(float(i.get(k, 0) or 0) for i in items), 1) for k in keys}


def item_from_food(food: Food, grams: float, assumed: bool = False) -> ParsedItem:
    return ParsedItem(food.id, food.name, grams, food.per100(), assumed)


def recompute(item: dict, foods: FoodDB | None = None) -> dict:
    """Пересчитать КБЖУ элемента по граммам (после правки пользователем). Значения на 100 г берём из базы."""
    foods = foods or db()
    grams = max(0.0, min(float(item.get("grams") or 0), 5000.0))
    food = foods.get(item.get("food_id") or "")
    if food:
        parsed = item_from_food(food, grams)
    else:
        per100_raw = item.get("per100") or {}
        per100 = {
            k: max(0.0, min(float(per100_raw.get(k) or 0), 900.0 if k == "kcal" else 100.0))
            for k in ("kcal", "protein", "fat", "carbs", "fiber")
        }
        name = str(item.get("name") or "Продукт")[:80]
        parsed = ParsedItem(None, name, grams, per100, source=str(item.get("source") or "ai"))
    parsed.assumed = bool(item.get("assumed")) and grams == float(item.get("grams") or 0)
    return parsed.as_dict()


def _number(tok: str) -> float | None:
    if tok[0].isdigit():
        try:
            return float(tok)
        except ValueError:
            return None
    return WORD_NUMBERS.get(tok)


@dataclass
class _Qty:
    number: float | None = None
    unit: tuple[str, float] | None = None
    used: bool = False

    @property
    def empty(self) -> bool:
        return self.number is None and self.unit is None

    def grams(self, food: Food) -> float:
        n = self.number if self.number is not None else 1
        if self.unit is None:
            # «творог 150» — голое большое число трактуем как граммы, маленькое — как штуки
            if self.number is not None and self.number >= 20:
                return self.number
            return n * food.portion_g
        kind, value = self.unit
        if kind == "portion":
            return n * food.portion_g
        if kind == "can":
            return n * max(food.portion_g, value)
        return n * value


def _read_quantity(tokens: list[str], lem: list[str], i: int) -> tuple[_Qty, int]:
    """Прочитать количество начиная с i: «150 г», «2», «полстакана», «2 ст ложки». Возвращает (qty, сколько токенов)."""
    q = _Qty()
    j = i
    if j < len(tokens):
        m = POL_PREFIX.match(tokens[j])
        if m and lemma(m.group(1)) in UNITS:
            q.number = 0.5
            q.unit = UNITS[lemma(m.group(1))]
            return q, 1
        num = _number(tokens[j])
        if num is not None and not tokens[j].endswith("%"):
            q.number = num
            j += 1
    if j < len(tokens):
        unit_lemma = lem[j]
        if unit_lemma in ("чайный", "ч") and j + 1 < len(tokens) and lem[j + 1] in ("ложка", "л"):
            q.unit = UNITS["чайный"]
            j += 2
        elif (unit_lemma in ("ст", "столовый") or tokens[j].startswith("столов")) and j + 1 < len(tokens) and lem[j + 1] in ("ложка", "л"):
            q.unit = UNITS["ложка"]
            j += 2
        elif unit_lemma in UNITS and unit_lemma not in ("ч", "ст", "чайный"):
            q.unit = UNITS[unit_lemma]
            j += 1
        elif tokens[j] in UNITS and tokens[j] not in ("ч", "ст"):
            q.unit = UNITS[tokens[j]]
            j += 1
    return q, j - i


def parse(text: str, foods: FoodDB | None = None) -> ParseResult:
    foods = foods or db()
    result = ParseResult()
    # Разделяем на фрагменты по запятым, точкам с запятой и переводам строк — количество не «перетекает» между ними
    norm = normalize(text)
    norm = re.sub(r"\bст\.\s?л\.?", " столовая ложка ", norm)
    norm = re.sub(r"\bч\.\s?л\.?", " чайная ложка ", norm)
    for chunk in re.split(r"[;\n]|,(?!\d)|\.(?!\d)|\s\+\s", norm):
        tokens = tokenize(chunk)
        if not tokens:
            continue
        lem = [lemma(t) for t in tokens]
        pending = _Qty()
        last_item: ParsedItem | None = None
        last_food: Food | None = None
        last_qty: _Qty | None = None
        unknown_words: list[str] = []
        prev_unknown = False  # количество сразу после нераспознанного слова относится к нему, а не к следующему продукту
        i = 0
        while i < len(tokens):
            match = foods.match_at(lem, i)
            if match:
                food, n = match
                qty = pending if not pending.empty else None
                pending = _Qty()
                i += n
                if qty is None:
                    after, used = _read_quantity(tokens, lem, i)
                    # «творог 150 г» — количество после продукта, но не если за ним следует другой продукт с числом
                    if not after.empty and (after.unit is not None or foods.match_at(lem, i + used) is None):
                        qty = after
                        i += used
                assumed = qty is None
                grams = (qty or _Qty()).grams(food)
                last_item = item_from_food(food, grams, assumed)
                last_food, last_qty = food, qty
                result.items.append(last_item)
                prev_unknown = False
                continue
            qty, used = _read_quantity(tokens, lem, i)
            if used:
                if prev_unknown:
                    pass
                elif pending.empty:
                    pending = qty
                elif pending.unit is None and qty.unit is not None and qty.number is None:
                    pending.unit = qty.unit
                i += used
                continue
            tok = tokens[i]
            if lem[i] in STOP_WORDS or tok in STOP_WORDS:
                prev_unknown = False
            elif not tok.endswith("%") and len(tok) > 1:
                unknown_words.append(tok)
                prev_unknown = True
            i += 1
        # «яйца 2 штуки» и подобное уже обработано; висящее количество в конце фрагмента
        # относим к последнему продукту, если у него не было своего
        if not pending.empty and last_item is not None and last_qty is None and last_food is not None:
            last_item.grams = pending.grams(last_food)
            last_item.assumed = False
        if unknown_words:
            result.unknown.append(" ".join(unknown_words))
    return result
