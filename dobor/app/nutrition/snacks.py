"""Кнопка «Не лезет еда»: маленькие порции, которые дают много белка в малом объёме.

Значения берутся из базы продуктов, поэтому всегда совпадают с дневником.
"""

from dataclasses import dataclass

from app.nutrition.foods import FoodDB, db

# (id продукта, граммы, как назвать порцию, лёгкое ли для желудка, напиток ли)
SNACKS: list[tuple[str, float, str, bool, bool]] = [
    ("protein_drink", 250, "бутылочка высокобелкового напитка (250 мл)", True, True),
    ("skyr", 140, "баночка скира", True, False),
    ("greek_yogurt", 140, "баночка греческого йогурта", True, False),
    ("protein_pudding", 125, "протеиновый пудинг", True, False),
    ("protein_powder", 30, "протеиновый коктейль: 1 мерная ложка на воде или молоке", True, True),
    ("cottage0", 100, "100 г обезжиренного творога", True, False),
    ("cottage_grain", 150, "баночка зернёного творога", True, False),
    ("egg", 110, "2 варёных яйца", True, False),
    ("egg_white", 99, "омлет из 3 белков", True, False),
    ("tuna", 70, "полбанки тунца в собственном соку", False, False),
    ("chicken_breast", 80, "80 г куриной грудки", False, False),
    ("turkey", 80, "80 г индейки", False, False),
    ("shrimp", 80, "80 г креветок", False, False),
    ("salmon_salted", 50, "2 ломтика слабосолёной рыбы", False, False),
    ("white_fish", 120, "кусочек белой рыбы на пару", True, False),
    ("cheese", 30, "30 г твёрдого сыра", False, False),
    ("adyghe", 50, "50 г адыгейского сыра", True, False),
    ("tofu", 100, "100 г тофу", True, False),
    ("kefir1", 250, "стакан кефира 1%", True, True),
    ("broth", 250, "чашка тёплого бульона", True, True),
    ("hummus", 50, "2 ложки хумуса с огурцом", False, False),
]

# Ограничение пользователя → теги продуктов, которые исключаем
RESTRICTION_TAGS = {
    "dairy": {"dairy"},
    "lactose": {"lactose"},
    "fish": {"fish"},
    "eggs": {"eggs"},
    "gluten": {"gluten"},
    "meat": {"meat"},
    "pork": {"pork"},
    "nuts": {"nuts"},
    "soy": {"soy"},
}

RESTRICTION_LABELS = {
    "dairy": "Без молочного",
    "lactose": "Без лактозы",
    "fish": "Без рыбы и морепродуктов",
    "eggs": "Без яиц",
    "gluten": "Без глютена",
    "meat": "Без мяса и птицы",
    "pork": "Без свинины",
    "nuts": "Без орехов",
    "soy": "Без сои",
}


@dataclass(frozen=True)
class Snack:
    food_id: str
    title: str
    grams: float
    protein: float
    kcal: float
    gentle: bool
    drink: bool

    def as_dict(self) -> dict:
        return {
            "food_id": self.food_id,
            "title": self.title,
            "grams": self.grams,
            "protein": round(self.protein, 1),
            "kcal": round(self.kcal),
            "gentle": self.gentle,
            "drink": self.drink,
        }


def excluded_tags(restrictions: list[str]) -> set[str]:
    tags: set[str] = set()
    for r in restrictions:
        tags |= RESTRICTION_TAGS.get(r, set())
    return tags


def all_snacks(foods: FoodDB | None = None) -> list[Snack]:
    foods = foods or db()
    out = []
    for food_id, grams, title, gentle, drink in SNACKS:
        food = foods.get(food_id)
        if food is None:
            continue
        k = grams / 100
        out.append(Snack(food_id, title, grams, food.protein * k, food.kcal * k, gentle, drink))
    return out


def suggest(
    remaining_protein: float,
    restrictions: list[str],
    gentle_only: bool = False,
    limit: int = 5,
    foods: FoodDB | None = None,
) -> list[Snack]:
    """Подобрать варианты. Сначала самые «плотные» по белку, с разнообразием, ближе к остатку."""
    foods = foods or db()
    banned = excluded_tags(restrictions)
    options = []
    for s in all_snacks(foods):
        food = foods.get(s.food_id)
        if food is None or food.tags & banned:
            continue
        if gentle_only and not s.gentle:
            continue
        if s.protein < 5:
            # бульон оставляем только для «лёгкого» режима: белка мало, но он помогает, когда не хочется есть
            if not gentle_only:
                continue
        options.append(s)
    target = max(remaining_protein, 10)
    # Белок на 100 ккал — главный критерий; бонус за то, что порция не превышает остаток
    options.sort(key=lambda s: (-(s.protein / max(s.kcal, 1)) - (0.05 if s.protein <= target + 5 else 0)))
    picked: list[Snack] = []
    have_drink = False
    for s in options:
        if s.drink and have_drink:
            continue
        picked.append(s)
        have_drink = have_drink or s.drink
        if len(picked) >= limit:
            break
    return picked
