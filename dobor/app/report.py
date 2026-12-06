"""Отчёт о питании за период — HTML-файл, который пользователь сам может распечатать или показать врачу."""

import html
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BodyLog, FoodLog, User, WaterLog
from app.services import local_now


def _e(x) -> str:
    return html.escape(str(x))


async def build(session: AsyncSession, user: User, days: int = 30) -> str:
    days = max(7, min(days, 90))
    today = local_now(user).date()
    since = (today - timedelta(days=days - 1)).isoformat()
    foods = (
        await session.execute(
            select(FoodLog)
            .where(FoodLog.user_id == user.tg_id, FoodLog.local_date >= since)
            .order_by(FoodLog.local_date, FoodLog.logged_at)
        )
    ).scalars().all()
    waters = (
        await session.execute(select(WaterLog).where(WaterLog.user_id == user.tg_id, WaterLog.local_date >= since))
    ).scalars().all()
    bodies = (
        await session.execute(
            select(BodyLog).where(BodyLog.user_id == user.tg_id, BodyLog.local_date >= since).order_by(BodyLog.local_date)
        )
    ).scalars().all()

    by_day: dict[str, dict] = {}
    for f in foods:
        d = by_day.setdefault(f.local_date, {"kcal": 0, "protein": 0, "fiber": 0, "water": 0, "meals": []})
        d["kcal"] += f.kcal
        d["protein"] += f.protein
        d["fiber"] += f.fiber
        d["meals"].append(", ".join(f"{i.get('name')} {i.get('grams')} г" for i in f.items))
    for w in waters:
        by_day.setdefault(w.local_date, {"kcal": 0, "protein": 0, "fiber": 0, "water": 0, "meals": []})["water"] += w.ml
    body_by_day = {b.local_date: b for b in bodies}

    logged = [d for d in by_day.values() if d["meals"]]
    avg = lambda key: round(sum(d[key] for d in logged) / len(logged)) if logged else 0  # noqa: E731
    weights = [b.weight_kg for b in bodies if b.weight_kg]

    rows = []
    for date in sorted(set(by_day) | set(body_by_day)):
        d = by_day.get(date, {"kcal": 0, "protein": 0, "fiber": 0, "water": 0, "meals": []})
        b = body_by_day.get(date)
        rows.append(
            "<tr>"
            f"<td>{_e(date)}</td>"
            f"<td>{round(d['protein'])}</td><td>{round(d['kcal'])}</td><td>{round(d['fiber'])}</td>"
            f"<td>{d['water'] / 1000:.1f}</td>"
            f"<td>{_e(b.weight_kg) if b and b.weight_kg else ''}</td>"
            f"<td>{_e(b.waist_cm) if b and b.waist_cm else ''}</td>"
            f"<td>{_e(b.energy) if b and b.energy else ''}</td>"
            f"<td>{_e(b.comfort) if b and b.comfort else ''}</td>"
            f"<td class='meals'>{'<br>'.join(_e(m) for m in d['meals'])}</td>"
            "</tr>"
        )

    weight_line = ""
    if len(weights) >= 2:
        weight_line = f"<p>Вес: {weights[0]} → {weights[-1]} кг (изменение {weights[-1] - weights[0]:+.1f} кг)</p>"

    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Дневник питания за {days} дней</title>
<style>
body {{ font-family: -apple-system, Segoe UI, Roboto, Arial, sans-serif; margin: 24px; color: #1d1d1f; }}
h1 {{ font-size: 22px; margin-bottom: 4px; }}
.muted {{ color: #6b6b70; font-size: 13px; }}
.cards {{ display: flex; gap: 12px; flex-wrap: wrap; margin: 16px 0; }}
.card {{ border: 1px solid #ddd; border-radius: 10px; padding: 10px 14px; min-width: 130px; }}
.card b {{ display: block; font-size: 20px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #ddd; padding: 6px; text-align: left; vertical-align: top; }}
th {{ background: #f4f4f6; }}
td.meals {{ font-size: 12px; color: #444; }}
@media print {{ body {{ margin: 8mm; }} }}
</style></head><body>
<h1>Дневник питания: {_e(since)} — {_e(today.isoformat())}</h1>
<p class="muted">Сформировано сервисом «Добор» по записям пользователя. Это личный дневник, а не медицинский документ.
Значения калорий и белка — ориентировочные.</p>
<div class="cards">
<div class="card">Дней с записями<b>{len(logged)} из {days}</b></div>
<div class="card">Белок в среднем<b>{avg('protein')} г/день</b></div>
<div class="card">Калории в среднем<b>{avg('kcal')} ккал</b></div>
<div class="card">Клетчатка в среднем<b>{avg('fiber')} г</b></div>
</div>
{weight_line}
<p class="muted">Ориентиры пользователя: белок {user.protein_g} г, вода {(user.water_ml or 0) / 1000:.1f} л,
клетчатка {user.fiber_g} г, калории {user.kcal_min}–{user.kcal_max}. Самочувствие и комфорт — самооценка по шкале 1–5.</p>
<table>
<tr><th>Дата</th><th>Белок, г</th><th>Ккал</th><th>Клетч., г</th><th>Вода, л</th><th>Вес, кг</th><th>Талия, см</th>
<th>Энергия</th><th>Комфорт</th><th>Что ели</th></tr>
{''.join(rows) or '<tr><td colspan="10">Записей нет</td></tr>'}
</table>
</body></html>"""
