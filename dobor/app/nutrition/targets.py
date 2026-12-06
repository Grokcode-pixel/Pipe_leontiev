"""Расчёт персональных ориентиров на день.

Это бытовые ориентиры для здоровых взрослых, а не назначение. Логика:
- белок: 1,2–1,6 г на кг «опорного» веса (целевой вес, но не меньше веса при ИМТ 22),
  чтобы при сниженном аппетите сохранять мышцы;
- вода: 30 мл на кг текущего веса, в пределах 1,5–3 л;
- клетчатка: 25 г (женщины) / 30 г (мужчины);
- калории: коридор. Нижняя граница — безопасный минимум (1200 / 1500 ккал),
  ниже которого приложение предупреждает «слишком мало еды». Верхняя — по режиму.
"""

from dataclasses import asdict, dataclass

ACTIVITY_FACTORS = {"low": 1.3, "moderate": 1.5, "high": 1.7}
GOAL_MODES = ("lose", "maintain", "protein")
MIN_AGE = 18
MAX_AGE = 100
MIN_BMI = 18.5
KCAL_FLOOR = {"f": 1200, "m": 1500}


class ProfileError(ValueError):
    """Параметры, с которыми сервис не может безопасно работать."""


@dataclass(frozen=True)
class Profile:
    sex: str  # f / m
    age: int
    height_cm: float
    weight_kg: float
    target_weight_kg: float
    activity: str = "low"
    goal_mode: str = "lose"


@dataclass(frozen=True)
class Targets:
    protein_g: int
    protein_min_g: int
    water_ml: int
    fiber_g: int
    kcal_min: int
    kcal_max: int
    bmr: int
    tdee: int
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        d = asdict(self)
        d["notes"] = list(self.notes)
        return d


def bmi(weight_kg: float, height_cm: float) -> float:
    h = height_cm / 100
    return weight_kg / (h * h)


def weight_for_bmi(target_bmi: float, height_cm: float) -> float:
    h = height_cm / 100
    return target_bmi * h * h


def validate(p: Profile) -> None:
    if p.sex not in ("f", "m"):
        raise ProfileError("Укажите пол")
    if p.goal_mode not in GOAL_MODES:
        raise ProfileError("Неизвестный режим")
    if p.activity not in ACTIVITY_FACTORS:
        raise ProfileError("Неизвестный уровень активности")
    if p.age < MIN_AGE:
        raise ProfileError("Сервис предназначен только для взрослых (18+)")
    if p.age > MAX_AGE:
        raise ProfileError("Проверьте возраст")
    if not 120 <= p.height_cm <= 230:
        raise ProfileError("Проверьте рост: от 120 до 230 см")
    if not 35 <= p.weight_kg <= 350:
        raise ProfileError("Проверьте вес: от 35 до 350 кг")
    if not 35 <= p.target_weight_kg <= 350:
        raise ProfileError("Проверьте желаемый вес: от 35 до 350 кг")
    min_target = weight_for_bmi(MIN_BMI, p.height_cm)
    if p.target_weight_kg < min_target:
        raise ProfileError(
            f"При вашем росте мы не ставим цель ниже {min_target:.0f} кг: "
            "это ниже нормы (ИМТ 18,5). Обсудите цель с врачом."
        )


def mifflin_st_jeor(p: Profile) -> float:
    base = 10 * p.weight_kg + 6.25 * p.height_cm - 5 * p.age
    return base + (5 if p.sex == "m" else -161)


def _round_to(x: float, step: int) -> int:
    return int(round(x / step) * step)


def calculate(p: Profile) -> Targets:
    validate(p)
    notes: list[str] = []

    bmr = mifflin_st_jeor(p)
    tdee = bmr * ACTIVITY_FACTORS[p.activity]

    # Опорный вес для белка: целевой, но не ниже веса при ИМТ 22 и не выше текущего
    ref = max(p.target_weight_kg, weight_for_bmi(22, p.height_cm))
    ref = min(ref, p.weight_kg)
    protein = min(max(ref * 1.4, 60), 160)
    protein_min = min(max(ref * 1.2, 50), 140)

    water = min(max(p.weight_kg * 30, 1500), 3000)
    fiber = 30 if p.sex == "m" else 25

    floor = KCAL_FLOOR[p.sex]
    if p.goal_mode == "lose":
        kcal_max = tdee - 300
    else:  # maintain / protein — без дефицита
        kcal_max = tdee
    kcal_max = max(kcal_max, floor + 300)
    kcal_min = floor

    if p.weight_kg < weight_for_bmi(MIN_BMI, p.height_cm):
        notes.append("Ваш вес ниже нормы. Сервис не помогает снижать вес в такой ситуации — обратитесь к врачу.")
    if p.goal_mode == "lose" and p.target_weight_kg >= p.weight_kg:
        notes.append("Желаемый вес не меньше текущего — мы будем ориентироваться на удержание.")

    return Targets(
        protein_g=_round_to(protein, 5),
        protein_min_g=_round_to(protein_min, 5),
        water_ml=_round_to(water, 100),
        fiber_g=fiber,
        kcal_min=_round_to(kcal_min, 50),
        kcal_max=_round_to(kcal_max, 50),
        bmr=round(bmr),
        tdee=round(tdee),
        notes=tuple(notes),
    )
