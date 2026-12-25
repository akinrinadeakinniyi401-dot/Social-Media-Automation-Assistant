import asyncio, logging, re, uuid
from pathlib import Path
from html import escape
from aiogram import Router, F, BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, CallbackQuery, FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton,
    BotCommand, BotCommandScopeChat)
from .config import env, DATA, PLANS
from .core import make_state, plan_of, set_plan, take_video
from .db import Session, User, Account, UserToken, InstagramGrant, Audit, Post, Article, AutoSetting
from .meta import login_url, config_id, confirm, get, ConnectError
from .core import decrypt
from .media import watermark, render, probe, prepare_image
from .posts import Edit, view as post_view, new_draft, attach, to_utc
from PIL import Image

router = Router()
log = logging.getLogger(__name__)
router.message.filter(F.chat.type == "private")

class Upload(StatesGroup):
    image = State()

class Form(StatesGroup):
    brand = State()
    logo = State()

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

def auto_label(db, uid):
    s = db.get(AutoSetting, uid)
    mode = "Off" if not s or not s.enabled or plan_of(db.get(User, uid)) == "FREE" else (
        "Needs approval" if s.approve else "Automatic")
    return f"🤖 Auto Post: {mode}"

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
                    [("🔥 Trending Now", "ai:trend"), (auto_label(db, uid), "auto:home")],
                    [("🔗 Video from Link", "link:start")],
                    [("📘 Facebook", "fb"), ("📸 Instagram", "ig")],
                    [("🎬 Video Editor", "video"), ("🎨 Branding", "brand")],
                    [("🗂 My Posts", "list"), ("✍️ AI Writer", "ai:home")],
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
                    "You get back a 9:16 copy with your watermark and balanced audio.\n\n"
                    "Optional message with the video: <code>trim 2-20</code> and/or <code>crop</code>.", kb(HOME))
        if key == "brand":
            return (f"🎨 <b>Branding</b>\n\nWatermark name: <b>{escape(u.brand or 'Not set')}</b>",
                    kb([("✏️ Set brand name", "setbrand")], [("🖼 Upload logo", "setlogo")], HOME))
        if key == "sub":
            lines = "\n\n".join(f"<b>{p}</b> · {escape(env('PRICE_' + p, 'Price on request'))}\n"
                f"{PLANS[p][0]} accounts, {PLANS[p][1]} videos per month" for p in ("PRO", "BUSINESS"))
            return (f"💎 <b>Subscription</b>\nYour plan: <b>{plan}</b>\n\n{lines}",
                    kb(*([[("Request PRO", "req:PRO"), ("Request BUSINESS", "req:BUSINESS")]] if plan == "FREE"
                         and not u.requested else []), HOME))
        return (f"❓ <b>Help</b>\n\nNews discovery includes data from the GDELT Project.\nUse the menu buttons. After subscribing, connect your accounts "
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
                   *([[("➕ Extend 30 days", f"a:ext:{i}:{plan_of(u)}")]] if plan_of(u) != "FREE" else []),
                   [("⬇️ Set FREE", f"a:set:{i}:FREE"), ("✖️ Reject request", f"a:rej:{i}")],
                   [("♻️ Unban", f"a:unban:{i}") if u.banned else ("🚫 Ban", f"a:ban:{i}")], back))

def admin_act(parts):
    action, uid = parts[0], int(parts[1])
    with Session() as db:
        u = db.get(User, uid)
        if action == "set" and parts[2] != "FREE" and plan_of(u) == parts[2]:
            return None  # repeat tap on approve must not add days
        if action in ("set", "ext"): set_plan(u, parts[2])
        elif action == "rej": u.requested = ""
        else: u.banned = action == "ban"
        db.add(Audit(action=":".join(parts))); db.commit()
    return {"set": f"Your plan is now {parts[-1]}.", "ext": f"Your {parts[-1]} plan was extended.", "rej": "Your upgrade request was declined."}.get(action)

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
        if parts[0] in ("set", "ext", "rej", "ban", "unban"):
            note = (int(parts[1]), admin_act(parts))
            notice, parts = "Saved", ["user", parts[1]]
        view = admin_screen(parts)
    elif data.startswith("req:"):
        plan = data[4:]
        if plan not in ("PRO", "BUSINESS"): return await q.answer()
        with Session() as db:
            u = db.get(User, uid)
            active, pending = plan_of(u), u.requested
            new = active == "FREE" and not pending
            if new: u.requested = plan; db.commit()
            until = u.expires.strftime("%d %b %Y") if active != "FREE" else ""
        if new:
            note = (int(env("ADMIN_TELEGRAM_ID")), f"New {plan} request from {uid}. Open /admin > Pending.")
        notice = (f"You already have {active} until {until}" if until else
                  "Request sent to the admin" if new else "You already have a pending request")
        view = screen(uid, "sub")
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
    elif data.startswith("attach:"):
        _, pid, kind = data.split(":")
        with Session() as db:
            p = db.query(Post).filter_by(id=int(pid), user_id=uid).first()
        if p and screen(uid, "video")[0].startswith("🎬"):
            await state.set_state(Upload.image if kind == "image" else None)
            await state.update_data(caption=p.caption, post=p.id)
            view = (f"Send the {'photo' if kind == 'image' else 'video (3 seconds or more)'} now.", kb(HOME))
        else:
            view = screen(uid, "video")
    elif data.startswith("show:"):
        with Session() as db:
            p = db.query(Post).filter_by(id=int(data[5:]), user_id=uid).first()
        if p and p.file and Path(p.file).exists():
            send_media = q.message.answer_photo if p.file.endswith(".jpg") else q.message.answer_video
            await send_media(FSInputFile(p.file))
        view = screen(uid, "menu") if not p else (post_view(uid, f"post:{p.id}")[0], kb(*post_view(uid, f"post:{p.id}")[1], HOME, pairs=True))
    elif data.split(":")[0] in ("list", "post", "to", "now", "del"):
        text, rows = post_view(uid, data)
        view = (text, kb(*rows, HOME, pairs=True))
    elif data.startswith(("cap:", "when:")) or data == "setlogo":
        if screen(uid, "video")[0].startswith("🔒"):
            view = screen(uid, "video")
        elif data == "setlogo":
            await state.set_state(Form.logo)
            view = ("🖼 Send your logo as a photo or PNG file.", kb(HOME))
        else:
            kind, pid = data.split(":")
            await state.set_state(Edit.caption if kind == "cap" else Edit.when)
            await state.update_data(post=pid)
            view = ("✏️ Type the caption." if kind == "cap" else
                    "🕒 Type date and time, e.g. <code>2026-12-25 18:30</code> (Lagos time).", kb(HOME))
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
        show = q.message.edit_text if q.message.text else q.message.answer
        await show(view[0], reply_markup=view[1], parse_mode="HTML")
    except TelegramAPIError as e:
        if "not modified" not in str(e): log.warning("Could not show %s: %s", data, e)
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

@router.message(Form.logo, F.photo | F.document)
async def save_logo(m: Message, state: FSMContext):
    with Session() as db:
        if plan_of(db.get(User, m.from_user.id)) == "FREE": return
    f = m.photo[-1] if m.photo else m.document
    folder = DATA / "users" / str(m.from_user.id); folder.mkdir(parents=True, exist_ok=True)
    raw = folder / "upload.tmp"
    try:
        if (f.file_size or 0) > 5 * 1024 * 1024: raise ValueError
        await m.bot.download(f, destination=raw)
        with Image.open(raw) as img:
            img = img.convert("RGBA"); img.thumbnail((300, 300)); img.save(folder / "logo_custom.png")
    except Exception:
        return await m.answer("Send an image under 5 MB.", reply_markup=kb(HOME))
    finally:
        raw.unlink(missing_ok=True)
    await state.clear()
    await m.answer("✅ Logo saved. It will be used on your next videos.", reply_markup=kb(HOME))

@router.message(Edit.caption, F.text)
@router.message(Edit.when, F.text)
async def edit_post(m: Message, state: FSMContext):
    uid, pid = m.from_user.id, int((await state.get_data())["post"])
    caption = await state.get_state() == Edit.caption.state
    try:
        due = None if caption else to_utc(m.text)
    except ValueError:
        return await m.answer("Use a future time like 2026-12-25 18:30.", reply_markup=kb(HOME))
    with Session() as db:
        p = db.query(Post).filter_by(id=pid, user_id=uid).first()
        if p and p.status in ("draft", "scheduled", "failed"):
            if caption: p.caption = m.text[:2200]
            elif p.account_id: p.status, p.due, p.attempts = "scheduled", due, 0
            db.commit()
    await state.clear()
    text, rows = post_view(uid, f"post:{pid}")
    await send(m, (text, kb(*rows, HOME, pairs=True)))

@router.message(Command("broadcast"))
async def broadcast(m: Message, command: CommandObject):
    if not is_admin(m.from_user.id): return
    if not command.args: return await m.answer("Use: /broadcast your message")
    with Session() as db:
        ids = [u.id for u in db.query(User).filter_by(banned=False)]
        db.add(Audit(action=f"broadcast to {len(ids)}")); db.commit()
    sent = 0
    for i in ids:
        try:
            await m.bot.send_message(i, command.args, reply_markup=kb(HOME)); sent += 1
        except TelegramAPIError: pass
        await asyncio.sleep(0.05)
    await m.answer(f"Sent to {sent} of {len(ids)}.")

async def saved_caption(state, uid):
    data = await state.get_data()
    if data.get("caption"): return data["caption"]
    aid = data.get("article")
    with Session() as db:
        a = db.query(Article).filter_by(id=aid or 0, user_id=uid).first()
    return a.caption if a else ""

@router.message(Upload.image, F.photo | F.document)
async def image_post(m: Message, state: FSMContext):
    uid = m.from_user.id
    with Session() as db:
        if plan_of(db.get(User, uid)) == "FREE": return
    f = m.photo[-1] if m.photo else m.document
    folder = DATA / "users" / str(uid); folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.jpg"
    try:
        if (f.file_size or 0) > 8 * 1024 * 1024: raise ValueError("too large")
        await m.bot.download(f, destination=path)
        prepare_image(path, path)
    except Exception:
        log.exception("Image upload failed")
        path.unlink(missing_ok=True)
        return await m.answer("That image couldn't be used. Send a JPG or PNG under 8 MB.", reply_markup=kb(HOME))
    pid = attach(uid, (await state.get_data()).get("post"), path, await saved_caption(state, uid))
    await state.clear()
    text, rows = post_view(uid, f"post:{pid}")
    await send(m, (text, kb(*rows, HOME, pairs=True)))

@router.message(F.video | F.animation | F.document.mime_type.startswith("video/"))
async def video(m: Message, state: FSMContext):
    v, uid = m.video or m.animation or m.document, m.from_user.id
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
    trim = re.search(r"trim\s+(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", m.caption or "", re.I)
    start, end = (float(trim[1]), float(trim[2])) if trim else (0.0, None)
    crop = "crop" in (m.caption or "").lower()
    key = uuid.uuid4().hex
    src, out, logo = folder / f"{key}.mp4", folder / f"{key}_out.mp4", folder / "logo.png"
    status = await m.answer("⏳ 1/3 Downloading video.")
    try:
        await asyncio.wait_for(m.bot.download(v, destination=src), 120)
        log.info("Stage 1 done: %d bytes downloaded", src.stat().st_size)
        total = await probe(src)
        if end is not None and not (start + 3 <= end <= total + 1):
            raise ValueError(f"Trim must keep at least 3 seconds inside the {total:.1f}s video.")
        await status.edit_text("⏳ 2/3 Editing and optimizing video.")
        length, shown = min((end or total) - start, 180), [0]
        async def report(done):
            percent = min(int(done / length * 100), 99)
            if percent >= shown[0] + 20:
                shown[0] = percent
                log.info("Stage 2: %d%%", percent)
                try: await status.edit_text(f"⏳ 2/3 Editing and optimizing video. {percent}%")
                except TelegramAPIError: pass
        custom = folder / "logo_custom.png"
        if custom.exists(): logo = custom
        else: watermark(brand, logo)
        await render(src, logo, out, start, end, crop, report)
        seconds = await probe(out)
        await status.edit_text("⏳ 3/3 Preparing video for publishing.")
        await m.answer_video(FSInputFile(out), caption=f"✅ Video edited: {seconds:.1f}s, 9:16, {out.stat().st_size / 1e6:.1f} MB, "
            f"{'cropped to fill' if crop else 'fitted'}, watermark added, audio levelled.", reply_markup=kb(
            [("📤 Publish or Schedule",
              f"post:{attach(uid, (await state.get_data()).get('post'), out, await saved_caption(state, uid))}")], HOME))
        log.info("Stage 3 done for user %s", uid)
        await state.clear()
    except Exception as e:
        log.exception("Video processing failed for user %s", uid)
        reason = str(e) if isinstance(e, ValueError) else "Processing failed."
        with Session() as db:
            db.get(User, uid).videos -= 1; db.commit()
        out.unlink(missing_ok=True)
        await m.answer(f"❌ {reason} Your quota was not charged.", reply_markup=kb(HOME))

@router.message()
async def other(m: Message):
    await send(m, screen(m.from_user.id, "menu"))
