import asyncio, logging, re
from contextlib import asynccontextmanager
from aiogram import Bot, Dispatcher
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse
from pathlib import Path
from .bot import router, setup, kb, HOME
from .config import env, DATA
from .core import box, use_state, StateUsed, fingerprint, why_rejected
from .db import Session
from .publish import scheduler
from .ai import router as ai_router
from .link import router as link_router
from .auto import router as auto_router, loop as auto_loop
from .meta import fetch, save_pending, ConnectError

class Redact(logging.Formatter):
    def format(self, record):
        return re.sub(r"(access_token|input_token|client_secret|fb_exchange_token|code|state)=[^&\s'\"]+",
                      r"\1=***", super().format(record))

logging.basicConfig(level=logging.INFO)
for h in logging.getLogger().handlers:
    h.setFormatter(Redact("%(levelname)s:%(name)s:%(message)s"))
logging.getLogger("httpx").setLevel(logging.WARNING)

@asynccontextmanager
async def lifespan(app):
    app.state.bot = Bot(env("BOT_TOKEN"))
    await setup(app.state.bot)
    dp = Dispatcher(); dp.include_router(link_router); dp.include_router(auto_router); dp.include_router(ai_router); dp.include_router(router)
    task = asyncio.create_task(dp.start_polling(app.state.bot, handle_signals=False))
    jobs = asyncio.create_task(scheduler(app.state.bot))
    auto = asyncio.create_task(auto_loop(app.state.bot))
    yield
    auto.cancel()
    jobs.cancel()
    task.cancel()
    await app.state.bot.session.close()

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

@app.get("/health")
def health(): return {"ok": True}

@app.get("/media/{token}")
def media(token: str):
    try:
        path = Path(box().decrypt(token.encode(), ttl=3600).decode()).resolve()
        if path.suffix == ".jpg" and path.is_relative_to(DATA.resolve()) and path.is_file():
            return FileResponse(path, media_type="image/jpeg")
    except Exception:
        pass
    return HTMLResponse("Not found", 404)

def page(text, status=200): return HTMLResponse(f"<h2>{text}</h2>", status)

@app.get("/oauth/meta/callback")
async def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    try:
        with Session() as db:
            uid, platform = use_state(db, state)
    except StateUsed:
        return page("This link was already used. Check Telegram.")
    except Exception:
        logging.exception("OAuth state rejected: reason=%s fp=%s length=%d has_code=%s params=%s agent=%s",
                          why_rejected(state), fingerprint(state), len(state), bool(code),
                          sorted(request.query_params.keys()), request.headers.get("user-agent", "")[:80])
        return page("Invalid or expired link. Start again in Telegram.", 400)
    try:
        if error or not code:
            raise ConnectError("Authorization was cancelled or refused.")
        result = await fetch(code, platform)
        with Session() as db:
            save_pending(db, uid, platform, result)
    except Exception as e:
        logging.exception("%s connection failed for user %s", platform, uid)
        reason = str(e) if isinstance(e, ConnectError) else "Unexpected error. Please try again."
        await app.state.bot.send_message(uid, f"❌ Not connected. {reason}", reply_markup=kb(HOME))
        return page("Not connected. See Telegram for the reason.", 400)
    rows = [[(f"✅ Connect {i['name'][:40]}", f"pick:{platform}:{i['id']}")] for i in result[0][:30]]
    await app.state.bot.send_message(uid, f"Choose the {platform.title()} account to connect:",
                                     reply_markup=kb(*rows, HOME))
    return page("Almost done. Return to Telegram and choose your account.")
