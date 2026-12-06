from datetime import timedelta

from app import db, scheduler
from app.models import User, utcnow


async def set_hour(user_id: int, hour: int):
    """Подобрать часовой пояс так, чтобы у пользователя сейчас был нужный час."""
    now = utcnow()
    async with db.sessionmaker()() as s:
        user = await s.get(User, user_id)
        user.tz_offset_min = ((hour - now.hour) % 24) * 60
        await s.commit()


async def reminders(user_id=42):
    async with db.sessionmaker()() as s:
        user = await s.get(User, user_id)
        out = await scheduler.user_reminders(s, user)
        await s.commit()
    return out


async def test_protein_reminder_once(client, onboarded):
    await set_hour(42, 16)
    msgs = await reminders()
    assert len(msgs) == 1 and "белка" in msgs[0][0]
    assert await reminders() == []  # повторно не шлём


async def test_no_protein_reminder_if_enough(client, onboarded):
    parsed = (await client.post("/api/food/parse", json={"text": "курица 300 г"})).json()
    await client.post("/api/food", json={"items": parsed["items"]})
    await set_hour(42, 16)
    assert await reminders() == []


async def test_evening_summary(client, onboarded):
    await set_hour(42, 21)
    msgs = await reminders()
    assert len(msgs) == 1 and "записей нет" in msgs[0][0]


async def test_trial_end_message_once(client, onboarded):
    async with db.sessionmaker()() as s:
        user = await s.get(User, 42)
        user.trial_ends_at = utcnow() - timedelta(hours=1)
        await s.commit()
    await set_hour(42, 16)
    msgs = await reminders()
    assert len(msgs) == 1 and "Пробный период" in msgs[0][0]
    assert await reminders() == []
