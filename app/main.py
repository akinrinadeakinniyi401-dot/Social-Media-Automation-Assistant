import asyncio, html, logging
from contextlib import asynccontextmanager
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from .bot import router, setup, kb, HOME
from .config import env
from .core import use_state
from .db import Session
from .meta import fetch_accounts, save_accounts

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # URLs contain tokens

@asynccontextmanager
async def lifespan(app):
    app.state.bot = Bot(env("BOT_TOKEN"))
    await setup(app.state.bot)
    dp = Dispatcher(); dp.include_router(router)
    task = asyncio.create_task(dp.start_polling(app.state.bot, handle_signals=False))
    yield
    task.cancel()
    await app.state.bot.session.close()

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

@app.get("/health")
def health(): return {"ok": True}

@app.get("/oauth/meta/callback", response_class=HTMLResponse)
async def callback(code: str = "", state: str = ""):
    try:
        with Session() as db:
            uid, platform = use_state(db, state)
        pages, perms, expires, token = await fetch_accounts(code)
        with Session() as db:
            saved, skipped = save_accounts(db, uid, platform, pages, perms, expires, token)
    except Exception as e:
        logging.warning("OAuth failed: %s", type(e).__name__)
        return HTMLResponse("Connection failed. Open the bot and request a new link.", 400)
    text = "Connected:\n" + "\n".join(saved) if saved else "Nothing connected. Check your plan and that you selected an eligible account."
    if skipped: text += f"\n{skipped} skipped: plan account limit."
    await app.state.bot.send_message(uid, text, reply_markup=kb(HOME))
    return html.escape("Done. Return to Telegram.")
