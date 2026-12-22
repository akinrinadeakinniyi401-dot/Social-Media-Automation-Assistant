import uuid
from html import escape
from aiogram import Router, F, BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton,
    BotCommand, BotCommandScopeChat)
from .config import env, DATA, PLANS
from .core import make_state, plan_of, set_plan, take_video
from .db import Session, User, Account, UserToken, InstagramGrant, Audit
from .meta import login_url, config_id, confirm, get, ConnectError
from .core import decrypt
from .media import watermark, render

router = Router()
router.message.filter(F.chat.type == "private")

class Form(StatesGroup):
    brand = State()

class Register(BaseMiddleware):
    async def __call__(self, handler, event, data):
        tg = data["event_from_user"]
        with Session() as db:
            u = db.get(User, tg.id) or User(id=tg.id)
            u.username = tg.username or ""
            db.add(u); db.commit()
            if u.banned:
                return
        return await handler(event, data)

router.message.outer_middleware(Register())
router.callback_query.outer_middleware(Register())

def is_admin(uid): return str(uid) == env("ADMIN_TELEGRAM_ID")

def kb(*rows, pairs=False):
    """Each button is (label, callback_data or https URL)."""
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=t, **({"url": d} if d.startswith("https://") else {"callback_data": d})) for t, d in group] for group in (rows if pairs else [[x] for row in rows for x in row])])

HOME = [("⬅️ Back to Menu", "menu")]
PAID = {"fb", "ig", "video", "brand"}

def screen(uid, key):
    with Session() as db:
        u = db.get(User, uid)
        plan = plan_of(u)
        accs = db.query(Account).filter_by(user_id=uid).all()
        if key in PAID and plan == "FREE":
            return ("🔒 <b>Premium feature</b>\n\nUpgrade to PRO or BUSINESS to use this.",
                    kb([("💎 View plans", "sub")], HOME))
        if key == "menu":
            rows = [[("📊 Dashboard", "dash"), ("💎 Subscription", "sub")],
                    [("📘 Facebook", "fb"), ("📸 Instagram", "ig")],
                    [("🎬 Video Editor", "video"), ("🎨 Branding", "brand")],
                    [("❓ Help", "help")] + ([("🛠 Admin Panel", "admin")] if is_admin(uid) else [])]
            return ("✨ <b>Naija Pulse</b>\nYour social media studio.\n\n📊 <b>Dashboard</b>: your plan and usage\n💎 <b>Subscription</b>: view and request plans\n📘 <b>Facebook</b>: connect your Pages\n📸 <b>Instagram</b>: connect your accounts\n🎬 <b>Video Editor</b>: brand a video\n🎨 <b>Branding</b>: set your watermark\n❓ <b>Help</b>: how it works", kb(*rows, pairs=True))
        if key == "dash":
            fb = sum(a.platform == "facebook" for a in accs)
            expiry = u.expires.strftime("%d %b %Y") if plan != "FREE" else "No active subscription"
            return (f"📊 <b>Dashboard</b>\n\n👤 {escape('@' + u.username if u.username else str(uid))}\n"
                    f"💎 Plan: <b>{plan}</b>\n📅 Expiry: {expiry}\n\n"
                    f"📘 Facebook Pages: {fb}\n📸 Instagram accounts: {len(accs) - fb}\n"
                    f"🔗 Account slots: {len(accs)} of {PLANS[plan][0]}\n"
                    f"🎬 Videos this month: {u.videos if u.videos else 0} of {PLANS[plan][1]}\n"
                    f"🎨 Brand: {escape(u.brand or 'Not set')}", kb([("🔄 Refresh", "dash")], HOME))
        if key in ("fb", "ig"):
            platform, title = ("facebook", "Facebook") if key == "fb" else ("instagram", "Instagram")
            mine = [a for a in accs if a.platform == platform]
            listing = "\n".join(f"{'✅' if a.status == 'connected' else '⚠️'} {escape(a.name)} ({a.status})" for a in mine) or "Nothing connected yet."
            ready = config_id(platform)
            if not ready: listing += "\n\n⚠️ This connection is not set up yet. Contact the admin."
            rows = [[(f"➕ Connect {title}", login_url(make_state(uid, platform), platform))]] if ready else []
            rows += [[(f"🔍 Check {a.name[:30]}", f"check:{a.id}")] for a in mine]
            rows += [[(f"❌ Disconnect {a.name[:30]}", f"disc:{a.id}")] for a in mine]
            return (f"🔗 <b>{title} accounts</b>\n\n{listing}\n\n<i>The connect link expires in 10 minutes.</i>",
                    kb(*rows, HOME))
        if key == "video":
            return ("🎬 <b>Video Editor</b>\n\nSend a video here (up to 20 MB, first 3 minutes used). "
                    "You get back a 9:16 copy with your watermark and balanced audio.", kb(HOME))
        if key == "brand":
            return (f"🎨 <b>Branding</b>\n\nWatermark name: <b>{escape(u.brand or 'Not set')}</b>",
                    kb([("✏️ Set brand name", "setbrand")], HOME))
        if key == "sub":
            lines = "\n\n".join(f"<b>{p}</b> · {escape(env('PRICE_' + p, 'Price on request'))}\n"
                f"{PLANS[p][0]} accounts, {PLANS[p][1]} videos per month" for p in ("PRO", "BUSINESS"))
            return (f"💎 <b>Subscription</b>\nYour plan: <b>{plan}</b>\n\n{lines}",
                    kb([("Request PRO", "req:PRO"), ("Request BUSINESS", "req:BUSINESS")], HOME))
        return (f"❓ <b>Help</b>\n\nUse the menu buttons. After subscribing, connect your accounts "
                f"or send a video.\n\nYour Telegram ID: <code>{uid}</code>", kb(HOME))

def admin_screen(parts):
    back = [("⬅️ Admin Panel", "admin")]
    with Session() as db:
        users = db.query(User).order_by(User.id).all()
        def label(u): return f"{'🚫 ' if u.banned else ''}{u.username or u.id} · {plan_of(u)}"
        action = parts[0]
        if action == "admin":
            counts = "\n".join(f"{p}: {sum(plan_of(u) == p for u in users)}" for p in PLANS)
            return (f"🛠 <b>Admin Panel</b>\n\nTotal users: {len(users)}\n{counts}\n"
                    f"Pending requests: {sum(bool(u.requested) for u in users)}",
                    kb([("⏳ Pending", "a:pending"), ("👥 Users", "a:users:0")], HOME))
        if action == "pending":
            rows = [[(f"{u.username or u.id} → {u.requested}", f"a:user:{u.id}")] for u in users if u.requested][:20]
            return ("⏳ <b>Pending requests</b>" + ("" if rows else "\n\nNone."), kb(*rows, back))
        if action == "users":
            page = int(parts[1])
            rows = [[(label(u), f"a:user:{u.id}")] for u in users[page * 8:page * 8 + 8]]
            nav = ([("◀️ Previous", f"a:users:{page - 1}")] if page else []) + (
                [("Next ▶️", f"a:users:{page + 1}")] if len(users) > (page + 1) * 8 else [])
            return ("👥 <b>Users</b>", kb(*rows, *([nav] if nav else []), back))
        u = db.get(User, int(parts[1]))
        i = u.id
        expiry = u.expires.strftime("%d %b %Y") if u.expires else "none"
        return (f"👤 <b>{escape(label(u))}</b>\nID: <code>{i}</code>\nExpiry: {expiry}\nRequested: {u.requested or 'nothing'}",
                kb([("✅ PRO 30 days", f"a:set:{i}:PRO"), ("✅ BUSINESS 30 days", f"a:set:{i}:BUSINESS")],
                   [("⬇️ Set FREE", f"a:set:{i}:FREE"), ("✖️ Reject request", f"a:rej:{i}")],
                   [("♻️ Unban", f"a:unban:{i}") if u.banned else ("🚫 Ban", f"a:ban:{i}")], back))

def admin_act(parts):
    action, uid = parts[0], int(parts[1])
    with Session() as db:
        u = db.get(User, uid)
        if action == "set": set_plan(u, parts[2])
        elif action == "rej": u.requested = ""
        else: u.banned = action == "ban"
        db.add(Audit(action=":".join(parts))); db.commit()
    return {"set": f"Your plan is now {parts[-1]}.", "rej": "Your upgrade request was declined."}.get(action)

async def setup(bot):
    base = [BotCommand(command="start", description="Open the main menu")]
    await bot.set_my_commands(base)
    try:
        await bot.set_my_commands(base + [BotCommand(command="admin", description="Admin panel")],
                                  scope=BotCommandScopeChat(chat_id=int(env("ADMIN_TELEGRAM_ID"))))
    except (TelegramAPIError, ValueError):
        pass  # admin has not started the bot yet, or the ID is missing

async def send(m, view):
    await m.answer(view[0], reply_markup=view[1], parse_mode="HTML")

@router.message(Command("start", "menu", "help"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    await send(m, screen(m.from_user.id, "menu"))

@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    if not is_admin(m.from_user.id):
        return await m.answer(f"Admin only. Your ID is {m.from_user.id}.")
    await send(m, admin_screen(["admin"]))

@router.callback_query()
async def click(q: CallbackQuery, state: FSMContext):
    uid, data = q.from_user.id, q.data
    await state.clear()
    notice, note = None, None
    if data == "admin" or data.startswith("a:"):
        if not is_admin(uid):
            return await q.answer("Admin only", show_alert=True)
        parts = data.split(":")[1:] or ["admin"]
        if parts[0] in ("set", "rej", "ban", "unban"):
            note = (int(parts[1]), admin_act(parts))
            notice, parts = "Saved", ["user", parts[1]]
        view = admin_screen(parts)
    elif data.startswith("req:"):
        plan = data[4:]
        if plan not in ("PRO", "BUSINESS"): return await q.answer()
        with Session() as db:
            u = db.get(User, uid)
            new = u.requested != plan
            u.requested = plan; db.commit()
        if new:
            note = (int(env("ADMIN_TELEGRAM_ID")), f"New {plan} request from {uid}. Open /admin > Pending.")
        notice, view = "Request sent to the admin", screen(uid, "sub")
    elif data.startswith("disc:"):
        with Session() as db:
            a = db.query(Account).filter_by(id=int(data[5:]), user_id=uid).first()
            platform = a.platform if a else "facebook"
            if a:
                if platform == "instagram":
                    db.query(InstagramGrant).filter_by(user_id=uid, external_id=a.external_id).delete()
                db.delete(a); db.flush()
                if not db.query(Account).filter_by(user_id=uid, platform=platform).count():
                    db.query(UserToken).filter_by(user_id=uid, platform=platform).delete()
                db.commit()
        notice, view = "Disconnected", screen(uid, "fb" if platform == "facebook" else "ig")
    elif data.startswith("pick:"):
        _, platform, ext = data.split(":")
        try:
            with Session() as db:
                await confirm(db, uid, platform, ext)
            notice = "Connected and verified"
        except ConnectError as e:
            notice = str(e)[:190]
        view = screen(uid, "fb" if platform == "facebook" else "ig")
    elif data.startswith("check:"):
        with Session() as db:
            a = db.query(Account).filter_by(id=int(data[6:]), user_id=uid).first()
            platform = a.platform if a else "facebook"
            if a:
                try:
                    await get(a.external_id, fields="id", access_token=decrypt(a.token))
                    a.status, notice = "connected", "Connection is working"
                except ConnectError:
                    a.status, notice = "reconnect needed", "Please reconnect this account"
                db.commit()
        view = screen(uid, "fb" if platform == "facebook" else "ig")
    elif data == "setbrand" and screen(uid, "brand")[0].startswith("🎨"):
        await state.set_state(Form.brand)
        view = ("✏️ Type your brand name (up to 40 characters).", kb(HOME))
    else:
        view = screen(uid, "brand" if data == "setbrand" else data)
    await q.answer(notice)
    try:
        await q.message.edit_text(view[0], reply_markup=view[1], parse_mode="HTML")
    except TelegramAPIError:
        pass  # unchanged message
    if note and note[1]:
        try: await q.bot.send_message(*note)
        except TelegramAPIError: pass

@router.message(Form.brand, F.text)
async def save_brand(m: Message, state: FSMContext):
    with Session() as db:
        u = db.get(User, m.from_user.id)
        if plan_of(u) != "FREE":
            u.brand = m.text.strip()[:40]; db.commit()
    await state.clear()
    await send(m, screen(m.from_user.id, "brand"))

@router.message(F.video)
async def video(m: Message):
    v, uid = m.video, m.from_user.id
    with Session() as db:
        if plan_of(db.get(User, uid)) == "FREE":
            return await send(m, screen(uid, "video"))
    if (v.file_size or 0) > 20 * 1024 * 1024:
        return await m.answer("Maximum size is 20 MB.", reply_markup=kb(HOME))
    folder = DATA / "users" / str(uid)
    folder.mkdir(parents=True, exist_ok=True)
    with Session() as db:
        u = db.get(User, uid)
        used = sum(f.stat().st_size for f in folder.iterdir())
        if used + (v.file_size or 0) > PLANS[plan_of(u)][2] * 1024 * 1024:
            return await m.answer("Storage limit reached.", reply_markup=kb(HOME))
        if not take_video(u):
            return await m.answer("Monthly video limit reached.", reply_markup=kb(HOME))
        brand = u.brand or u.username or "Naija Pulse"
        db.commit()
    key = uuid.uuid4().hex
    src, out, logo = folder / f"{key}.mp4", folder / f"{key}_out.mp4", folder / "logo.png"
    await m.answer("⏳ Processing your video...", reply_markup=kb(HOME))
    try:
        await m.bot.download(v, destination=src)
        watermark(brand, logo)
        await render(src, logo, out)
        await m.answer_video(FSInputFile(out), caption="✅ Your branded video", reply_markup=kb(HOME))
    except Exception:
        with Session() as db:
            db.get(User, uid).videos -= 1; db.commit()
        await m.answer("Processing failed. Your quota was not charged.", reply_markup=kb(HOME))
    finally:
        out.unlink(missing_ok=True)

@router.message()
async def other(m: Message):
    await send(m, screen(m.from_user.id, "menu"))
