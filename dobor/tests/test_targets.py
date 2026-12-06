import pytest

from app.nutrition.targets import Profile, ProfileError, calculate


def make(**kw):
    base = dict(sex="f", age=42, height_cm=165, weight_kg=92, target_weight_kg=70, activity="low", goal_mode="lose")
    base.update(kw)
    return Profile(**base)


def test_typical_woman():
    t = calculate(make())
    assert 80 <= t.protein_g <= 110  # 1,4 г/кг от опорного веса ~70 кг
    assert t.protein_min_g < t.protein_g
    assert t.kcal_min == 1200
    assert t.kcal_max > t.kcal_min
    assert 2500 <= t.water_ml <= 3000
    assert t.fiber_g == 25


def test_man_has_higher_floor_and_fiber():
    t = calculate(make(sex="m", height_cm=180, weight_kg=110, target_weight_kg=85))
    assert t.kcal_min == 1500
    assert t.fiber_g == 30


def test_rejects_minors():
    with pytest.raises(ProfileError, match="18"):
        calculate(make(age=16))


def test_rejects_underweight_goal():
    # 165 см: ИМТ 18,5 ≈ 50 кг
    with pytest.raises(ProfileError, match="ниже"):
        calculate(make(target_weight_kg=45))


def test_kcal_never_below_floor_plus_margin():
    t = calculate(make(age=80, height_cm=150, weight_kg=60, target_weight_kg=50))
    assert t.kcal_max >= t.kcal_min + 300


def test_maintain_has_no_deficit():
    lose = calculate(make(goal_mode="lose"))
    keep = calculate(make(goal_mode="maintain"))
    assert keep.kcal_max == pytest.approx(lose.kcal_max + 300, abs=50)


def test_goal_above_current_weight_noted():
    t = calculate(make(weight_kg=70, target_weight_kg=75))
    assert any("удержание" in n for n in t.notes)
