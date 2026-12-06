from app.nutrition import snacks


def test_restrictions_respected():
    opts = snacks.suggest(40, ["dairy", "eggs"], limit=10)
    from app.nutrition.foods import db

    for o in opts:
        assert not (db().get(o.food_id).tags & {"dairy", "eggs"})
    assert opts


def test_gentle_only():
    opts = snacks.suggest(30, [], gentle_only=True, limit=10)
    assert all(o.gentle for o in opts)


def test_at_most_one_drink_and_sorted_by_density():
    opts = snacks.suggest(30, [], limit=5)
    assert sum(o.drink for o in opts) <= 1
    dens = [o.protein / o.kcal for o in opts]
    assert dens[0] >= dens[-1]
