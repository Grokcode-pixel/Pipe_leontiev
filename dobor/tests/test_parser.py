import pytest

from app.nutrition.parser import parse, recompute


def names(text):
    return [(i.food_id, round(i.grams), i.assumed) for i in parse(text).items]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2 яйца, творог 150 г и полстакана кефира", [("egg", 110, False), ("cottage5", 150, False), ("kefir", 100, False)]),
        ("гречка с курицей", [("buckwheat", 150, True), ("chicken_breast", 120, True)]),
        ("150г творога 5%", [("cottage5", 150, False)]),
        ("творог 0% 200", [("cottage0", 200, False)]),
        ("пол банки тунца", [("tuna", 70, False)]),
        ("яйца 3 штуки", [("egg", 165, False)]),
        ("200 мл молока", [("milk", 200, False)]),
        ("1,5 стакана кефира", [("kefir", 300, False)]),
        ("кофе с молоком и 2 печеньки", [("coffee_milk", 250, True), ("cookies", 30, False)]),
        ("сметана 2 ст.л.", [("sour_cream", 30, False)]),
        ("чай с сахаром 2 ч.л.", [("tea", 250, True), ("sugar", 10, False)]),
        ("макароны по-флотски", [("pasta_navy", 250, True)]),
        ("вчера вечером съел 3 сырника", [("syrniki", 180, False)]),
    ],
)
def test_parse(text, expected):
    assert names(text) == expected


def test_unknown_words_reported_and_quantity_not_stolen():
    r = parse("абракадабра 2 штуки и яблоко")
    assert [i.food_id for i in r.items] == ["apple"]
    assert r.items[0].grams == 180
    assert r.unknown == ["абракадабра"]


def test_totals():
    r = parse("творог 0% 100 г")
    assert r.totals()["protein"] == pytest.approx(16.7)


def test_recompute_uses_db_values_not_client():
    item = {"food_id": "cottage0", "grams": 200, "per100": {"protein": 99}, "protein": 999}
    out = recompute(item)
    assert out["protein"] == pytest.approx(33.4)


def test_recompute_clamps_ai_values():
    out = recompute({"food_id": None, "name": "Странное", "grams": 100, "per100": {"kcal": 5000, "protein": 500}})
    assert out["kcal"] == 900
    assert out["protein"] == 100
