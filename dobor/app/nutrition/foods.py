"""База продуктов: загрузка из data/foods.csv и поиск по синонимам с учётом русской морфологии."""

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pymorphy3

DATA_FILE = Path(__file__).resolve().parents[2] / "data" / "foods.csv"

TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)?\s?%|\d+(?:[.,]\d+)?|[a-zа-я]+")


@dataclass(frozen=True)
class Food:
    id: str
    name: str
    kcal: float
    protein: float
    fat: float
    carbs: float
    fiber: float
    portion_g: float
    portion_name: str
    tags: frozenset[str]

    def per100(self) -> dict:
        return {
            "kcal": self.kcal,
            "protein": self.protein,
            "fat": self.fat,
            "carbs": self.carbs,
            "fiber": self.fiber,
        }


@lru_cache(maxsize=1)
def morph() -> pymorphy3.MorphAnalyzer:
    return pymorphy3.MorphAnalyzer()


def normalize(text: str) -> str:
    return text.lower().replace("ё", "е").replace("-", " ")


def tokenize(text: str) -> list[str]:
    return [t.replace(" ", "").replace(",", ".") for t in TOKEN_RE.findall(normalize(text))]


@lru_cache(maxsize=20000)
def lemma(word: str) -> str:
    if not word or not word[0].isalpha():
        return word
    return morph().parse(word)[0].normal_form.replace("ё", "е")


def lemmas(text: str) -> tuple[str, ...]:
    return tuple(lemma(t) for t in tokenize(text))


class FoodDB:
    def __init__(self, foods: list[Food], aliases: dict[tuple[str, ...], str]):
        self.foods = {f.id: f for f in foods}
        self.index = aliases
        self.max_len = max((len(k) for k in aliases), default=1)

    def get(self, food_id: str) -> Food | None:
        return self.foods.get(food_id)

    def match_at(self, lem: list[str], i: int) -> tuple[Food, int] | None:
        """Самое длинное совпадение синонима, начиная с позиции i. Возвращает (продукт, длина)."""
        for n in range(min(self.max_len, len(lem) - i), 0, -1):
            food_id = self.index.get(tuple(lem[i : i + n]))
            if food_id:
                return self.foods[food_id], n
        return None

    def find(self, name: str) -> Food | None:
        """Найти продукт по названию целиком (для ответов ИИ): сначала точное совпадение, затем лучшее частичное."""
        lem = list(lemmas(name))
        if not lem:
            return None
        exact = self.index.get(tuple(lem))
        if exact:
            return self.foods[exact]
        best: tuple[int, Food] | None = None
        for i in range(len(lem)):
            m = self.match_at(lem, i)
            if m and (best is None or m[1] > best[0]):
                best = (m[1], m[0])
        return best[1] if best else None

    def search(self, query: str, limit: int = 20) -> list[Food]:
        q = normalize(query).strip()
        if not q:
            return []
        q_lem = " ".join(lemmas(q))
        scored: list[tuple[int, str, Food]] = []
        for alias, food_id in self.index.items():
            alias_text = " ".join(alias)
            food = self.foods[food_id]
            if alias_text.startswith(q_lem) or normalize(food.name).startswith(q):
                score = 0
            elif q_lem in alias_text or q in normalize(food.name):
                score = 1
            else:
                continue
            scored.append((score, food.name, food))
        scored.sort(key=lambda s: (s[0], len(s[1])))
        seen: set[str] = set()
        result: list[Food] = []
        for _, _, food in scored:
            if food.id not in seen:
                seen.add(food.id)
                result.append(food)
            if len(result) >= limit:
                break
        return result


def load(path: Path = DATA_FILE) -> FoodDB:
    foods: list[Food] = []
    index: dict[tuple[str, ...], str] = {}
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter=";"):
            food = Food(
                id=row["id"],
                name=row["name"],
                kcal=float(row["kcal"]),
                protein=float(row["protein"]),
                fat=float(row["fat"]),
                carbs=float(row["carbs"]),
                fiber=float(row["fiber"]),
                portion_g=float(row["portion_g"]),
                portion_name=row["portion_name"],
                tags=frozenset(t for t in row["tags"].split(",") if t),
            )
            foods.append(food)
            for alias in [food.name, *row["aliases"].split("|")]:
                key = lemmas(alias)
                # Первый продукт, объявивший синоним, побеждает: порядок в CSV важен
                if key and key not in index:
                    index[key] = food.id
    return FoodDB(foods, index)


@lru_cache(maxsize=1)
def db() -> FoodDB:
    return load()
