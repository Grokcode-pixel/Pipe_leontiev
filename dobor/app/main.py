"""Точка входа: API мини-приложения, вебхуки, бот и фоновые задачи в одном процессе.

Запуск: uvicorn app.main:app --host 0.0.0.0 --port 8000
"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram import Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.types import Update
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app import db, scheduler
from app.api.routes import router as api_router
from app.bot import handlers, notify, onboarding, stars
from app.config import get_settings
from app.payments import yookassa

log = logging.getLogger("dobor")
ROOT = Path(__file__).resolve().parents[1]
WEBAPP_DIR = ROOT / "webapp"
LEGAL_DIR = ROOT / "legal"


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(stars.router)
    dp.include_router(onboarding.router)
    dp.include_router(handlers.router)
    return dp


async def _start_bot(bot, dp: Dispatcher) -> None:
    """Подключить бота к Telegram. Если сети нет (домашний компьютер, сбой) — пробуем снова каждые 30 секунд."""
    s = get_settings()
    while True:
        try:
            me = await bot.get_me()
            await handlers.setup_bot(bot)
            if s.use_webhook:
                await bot.set_webhook(
                    s.public_url.rstrip("/") + "/tg/webhook",
                    secret_token=s.webhook_secret or None,
                    allowed_updates=dp.resolve_used_update_types(),
                )
            else:
                await bot.delete_webhook(drop_pending_updates=False)
            break
        except TelegramUnauthorizedError:
            log.error("Telegram не принял токен бота. Проверьте BOT_TOKEN в файле .env (или удалите .env и запустите снова)")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("Нет связи с Telegram (%s). Повторю через 30 секунд…", exc)
            await asyncio.sleep(30)
    mode = "мини-приложение + чат" if notify.webapp_enabled() else "только чат (без мини-приложения)"
    log.info("Бот запущен: https://t.me/%s — режим: %s", me.username, mode)
    if not s.use_webhook:
        await dp.start_polling(bot, handle_signals=False)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if s.dev_mode:
        log.warning("DEV_MODE включён: вход без Telegram. Не используйте на боевом сервере!")
    db.init_engine(s.database_url)
    await db.create_tables()

    stop = asyncio.Event()
    tasks: list[asyncio.Task] = []
    dp = build_dispatcher()
    app.state.dp = dp
    bot = notify.get_bot()
    if bot is not None:
        tasks.append(asyncio.create_task(_start_bot(bot, dp)))
    else:
        log.warning("BOT_TOKEN не задан: бот выключен, работает только API")
    tasks.append(asyncio.create_task(scheduler.loop(stop)))

    yield

    stop.set()
    if bot is not None and not s.use_webhook:
        with contextlib.suppress(Exception):
            await dp.stop_polling()
    for t in tasks:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await t
    if bot is not None:
        await bot.session.close()
    await db.dispose()


app = FastAPI(title="Добор", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(api_router)


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/tg/webhook")
async def telegram_webhook(request: Request):
    s = get_settings()
    if s.webhook_secret and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != s.webhook_secret:
        raise HTTPException(403)
    bot = notify.get_bot()
    if bot is None:
        raise HTTPException(503)
    update = Update.model_validate(await request.json(), context={"bot": bot})
    await request.app.state.dp.feed_update(bot, update)
    return {"ok": True}


@app.post("/yookassa/webhook")
async def yookassa_webhook(request: Request):
    """Уведомления ЮKassa. Статус платежа перепроверяется запросом к API, поэтому подделать оплату нельзя."""
    if not get_settings().yookassa_enabled:
        raise HTTPException(404)
    body = await request.json()
    async with db.sessionmaker()() as session:
        try:
            await yookassa.handle_notification(session, body)
            await session.commit()
        except yookassa.YooKassaError as exc:
            await session.rollback()
            log.warning("YooKassa webhook error: %s", exc)
            raise HTTPException(502) from exc  # ЮKassa повторит уведомление позже
    return {"ok": True}


@app.get("/pay/return", response_class=HTMLResponse)
async def pay_return():
    return HTMLResponse(
        """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Оплата</title>
<style>body{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;display:flex;min-height:90vh;
align-items:center;justify-content:center;text-align:center;padding:24px;color:#1d1d1f}</style></head>
<body><div><h2>Спасибо! Оплата обрабатывается</h2>
<p>Вернитесь в Telegram — доступ откроется в течение минуты.</p></div></body></html>"""
    )


@app.get("/legal/{name}", response_class=HTMLResponse)
async def legal(name: str):
    allowed = {"offer", "privacy", "consent", "autopay"}
    if name not in allowed:
        raise HTTPException(404)
    path = LEGAL_DIR / f"{name}.md"
    if not path.exists():
        raise HTTPException(404)
    import html

    text = html.escape(path.read_text(encoding="utf-8"))
    return HTMLResponse(
        '<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Документ</title>'
        "<style>body{font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:760px;margin:0 auto;"
        "padding:20px;line-height:1.5;color:#1d1d1f}pre{white-space:pre-wrap;font-family:inherit}</style></head>"
        f"<body><pre>{text}</pre></body></html>"
    )


@app.get("/")
async def index():
    return FileResponse(WEBAPP_DIR / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=WEBAPP_DIR), name="static")
