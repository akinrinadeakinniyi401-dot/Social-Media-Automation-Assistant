import uuid
from aiogram import Router, F, BaseMiddleware
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from .config import env, DATA, PLANS
from .core import make_state, plan_of, set_plan, take_video
from .db import Session, User, Account, Audit
from .meta import login_url
from .media import watermark, render

router = Router()
router.message.filter(F.chat.type == "private")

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

def menu():
    return KB(inline_keyboard=[[B(text=t, callback_data=t.lower()) for t in row]
              for row in (("Dashboard", "Accounts"), ("Subscription", "Help"))])

def dashboard(uid):
    with Session() as db:
        u = db.get(User, uid)
        n = db.query(Account).filter_by(user_id=uid).count()
        plan = plan_of(u)
        used = u.videos
        return (f"@{u.username}\nPlan: {plan}\nExpiry: {u.expires.date() if plan != 'FREE' else 'none'}\n"
                f"Accounts: {n}/{PLANS[plan][0]}\nVideos: {used}/{PLANS[plan][1]} ({u.month or 'none yet'})\n"
                f"Brand: {u.brand or 'set with /branding Name'}")

def accounts(uid):
    with Session() as db:
        rows = db.query(Account).filter_by(user_id=uid).all()
        text = "\n".join(f"{a.id}. {a.platform}: {a.name} ({a.status})" for a in rows) or "No accounts yet."
    link = B(text="Connect Facebook / Instagram", url=login_url(make_state(uid)))
    return text + "\n\nRemove one: /disconnect ID", KB(inline_keyboard=[[link]])

HELP = ("Send a video (max 20 MB) to brand it.\n/branding Name\n/dashboard\n/accounts\n"
        "/subscription\n/upgrade_request PRO or BUSINESS")

@router.message(Command("start", "help"))
async def start(m: Message): await m.answer("Welcome to Naija Pulse.\n" + HELP, reply_markup=menu())

@router.message(Command("dashboard"))
async def dash(m: Message): await m.answer(dashboard(m.from_user.id), reply_markup=menu())

@router.message(Command("accounts"))
async def accs(m: Message):
    text, kb = accounts(m.from_user.id)
    await m.answer(text, reply_markup=kb)

@router.callback_query()
async def click(q: CallbackQuery):
    uid = q.from_user.id
    if q.data == "accounts":
        text, kb = accounts(uid)
    else:
        text, kb = (dashboard(uid) if q.data != "help" else HELP), menu()
    await q.answer()
    await q.bot.send_message(uid, text, reply_markup=kb)

@router.message(Command("disconnect"))
async def disconnect(m: Message, command: CommandObject):
    with Session() as db:
        n = 0
        if (command.args or "").isdigit():
            n = db.query(Account).filter_by(id=int(command.args), user_id=m.from_user.id).delete()
            db.commit()
    await m.answer("Disconnected." if n else "Account not found.")

@router.message(Command("branding"))
async def branding(m: Message, command: CommandObject):
    name = (command.args or "").strip()[:40]
    if not name:
        return await m.answer("Use: /branding Your Brand")
    with Session() as db:
        db.get(User, m.from_user.id).brand = name; db.commit()
    await m.answer("Brand saved.")

@router.message(Command("subscription"))
async def sub(m: Message):
    await m.answer(dashboard(m.from_user.id) + "\n\nUpgrade: /upgrade_request PRO or BUSINESS")

@router.message(Command("upgrade_request"))
async def request_upgrade(m: Message, command: CommandObject):
    plan = (command.args or "").upper()
    if plan not in ("PRO", "BUSINESS"):
        return await m.answer("Use: /upgrade_request PRO or BUSINESS")
    with Session() as db:
        db.get(User, m.from_user.id).requested = plan; db.commit()
    await m.bot.send_message(int(env("ADMIN_TELEGRAM_ID")),
        f"Request: {m.from_user.id} wants {plan}\n/approve {m.from_user.id} {plan} 30\n/reject {m.from_user.id}")
    await m.answer("Request sent.")

@router.message(Command("approve", "reject", "downgrade", "ban", "unban", "pending", "stats"))
async def admin(m: Message, command: CommandObject):
    if not is_admin(m.from_user.id):
        return await m.answer("Not allowed.")
    cmd, args = command.command, (command.args or "").split()
    with Session() as db:
        if cmd == "pending":
            rows = db.query(User).filter(User.requested != "").limit(30)
            return await m.answer("\n".join(f"{u.id} @{u.username} {u.requested}" for u in rows) or "None.")
        if cmd == "stats":
            us = db.query(User).all()
            counts = {p: sum(plan_of(u) == p for u in us) for p in PLANS}
            return await m.answer(f"Users: {len(us)}\n{counts}")
        u = db.get(User, int(args[0])) if args and args[0].isdigit() else None
        if not u:
            return await m.answer("Give a valid user ID.")
        try:
            if cmd == "approve": set_plan(u, args[1].upper(), int(args[2]) if len(args) > 2 else 30)
            elif cmd == "downgrade": set_plan(u, "FREE")
            elif cmd == "reject": u.requested = ""
            else: u.banned = cmd == "ban"
        except (ValueError, IndexError):
            return await m.answer("Use: /approve ID PRO 30")
        db.add(Audit(action=f"{cmd} {' '.join(args)}"[:300])); db.commit()
    await m.answer("Done.")

@router.message(F.video)
async def video(m: Message):
    v, uid = m.video, m.from_user.id
    if (v.file_size or 0) > 20 * 1024 * 1024:
        return await m.answer("Maximum size is 20 MB.")
    folder = DATA / "users" / str(uid)
    folder.mkdir(parents=True, exist_ok=True)
    with Session() as db:
        u = db.get(User, uid)
        used = sum(f.stat().st_size for f in folder.iterdir())
        if used + (v.file_size or 0) > PLANS[plan_of(u)][2] * 1024 * 1024:
            return await m.answer("Storage limit reached.")
        if not take_video(u):
            return await m.answer("Monthly video limit reached.")
        brand = u.brand or u.username or "Naija Pulse"
        db.commit()
    key = uuid.uuid4().hex
    src, out, logo = folder / f"{key}.mp4", folder / f"{key}_out.mp4", folder / "logo.png"
    await m.answer("Processing your video...")
    try:
        await m.bot.download(v, destination=src)
        watermark(brand, logo)
        await render(src, logo, out)
        await m.answer_video(FSInputFile(out))
    except Exception:
        with Session() as db:
            db.get(User, uid).videos -= 1; db.commit()
        await m.answer("Processing failed. Your quota was not charged.")
    finally:
        out.unlink(missing_ok=True)
