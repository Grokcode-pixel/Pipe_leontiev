from app import safety


def test_urgent_blocks():
    c = safety.check("сильная боль в животе и рвота")
    assert c.level == safety.URGENT and c.blocks_logging
    assert "103" in c.message


def test_mental_health():
    c = safety.check("хочу вызвать рвоту после еды")
    assert c.level == safety.MENTAL and c.blocks_logging


def test_medication_not_blocking():
    c = safety.check("какую дозу семавика колоть дальше")
    assert c.level == safety.MEDICATION and not c.blocks_logging


def test_mild():
    c = safety.check("суп, немного тошнит")
    assert c.level == safety.MILD and not c.blocks_logging


def test_plain_food_ok():
    assert safety.check("2 яйца и творог").level is None
    assert safety.check("нет аппетита, съела йогурт").level is None
