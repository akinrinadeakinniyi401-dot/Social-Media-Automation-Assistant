import asyncio, logging, re, textwrap, uuid
from datetime import datetime
from difflib import SequenceMatcher
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from PIL import Image, ImageDraw, ImageFont
from .bot import Register, kb, HOME
from .config import env, DATA
from .content import CATEGORIES, write, norm
from .core import plan_of
from .db import Session, User, Account, Post, AutoSetting, Seen, now
from .discover import discover
from .posts import zone
from .web import article

log = logging.getLogger(__name__)
router = Router()
router.message.filter(F.chat.type == "private")
router.message.outer_middleware(Register())
router.callback_query.outer_middleware(Register())

class Times(StatesGroup):
    value = State()

def max_daily(plan): return {"PRO": int(env("AUTO_PRO", "3")), "BUSINESS": int(env("AUTO_BUSINESS", "10"))}.get(plan, 0)

def settings(db, uid):
    s = db.get(AutoSetting, uid)
    if not s:
        s = AutoSetting(user_id=uid, enabled=False, accounts="", categories="", times="09:00,18:00",
                        daily=2, approve=True)
        db.add(s); db.commit()
    return s

def toggle(csv, item):
    items = [x for x in csv.split(",") if x]
    items.remove(item) if item in items else items.append(item)
    return ",".join(items)

def change(uid, action, value=""):
    """Apply a setting and return (text, buttons)."""
    with Session() as db:
        limit = max_daily(plan_of(db.get(User, uid)))
        if not limit: return "🔒 Automatic Posting is for PRO and BUSINESS.", [[("💎 View plans", "sub")]]
        s = settings(db, uid)
        accounts = db.query(Account).filter_by(user_id=uid).all()
        if action == "on": s.enabled = not s.enabled
        elif action == "mode": s.approve = not s.approve
        elif action == "acc" and value in {str(a.id) for a in accounts}: s.accounts = toggle(s.accounts, value)
        elif action == "cat" and value in CATEGORIES: s.categories = toggle(s.categories, value)
        elif action == "daily": s.daily = s.daily % limit + 1
        db.commit()
        ready = s.accounts and s.categories
        mode = "waits for your approval" if s.approve else "publishes automatically"
        status = ("Paused" if not s.enabled else "Active" if ready else
                  "Active, but choose an account and a category") + f" · {mode}"
        rows = [[("⏸ Pause" if s.enabled else "▶️ Enable", "auto:on")],
                [(("✋ Approval mode" if s.approve else "⚡ Automatic mode"), "auto:mode")]]
        rows += [[(f"{'✅' if str(a.id) in s.accounts.split(',') else '⬜'} {a.platform}: {a.name[:20]}",
                   f"auto:acc:{a.id}")] for a in accounts]
        chosen = s.categories.split(",")
        rows += [[(f"{'✅' if c in chosen else '⬜'} {c.title()}", f"auto:cat:{c}")] for c in CATEGORIES]
        rows += [[(f"🔢 Daily limit: {min(s.daily, limit)}", "auto:daily"), ("🕒 Times", "auto:times")],
                 [("📋 History and approvals", "list")]]
        return (f"🤖 <b>Automatic Posting</b>\n\nStatus: <b>{status}</b>\nTimes (Lagos): {s.times}\n\n"
                "Automatic mode publishes only stories carried by 2 or more outlets; others wait for you. "
                "Posts use a headline graphic made for you.", rows)

def card(headline, brand, path):
    img = Image.new("RGB", (1080, 1080), (12, 24, 48))
    d = ImageDraw.Draw(img)
    d.rectangle((70, 90, 230, 104), fill=(0, 190, 110))
    d.multiline_text((70, 180), "\n".join(textwrap.wrap(headline, 26)[:9]), font=ImageFont.load_default(size=70),
                     fill="white", spacing=18)
    d.text((70, 990), brand[:40], font=ImageFont.load_default(size=40), fill=(0, 190, 110))
    img.save(path, "JPEG", quality=92)

def due_slot(times, local):
    """The latest slot passed in the last hour, so a restart can catch up once."""
    for t in sorted(times.split(","), reverse=True):
        h, m = map(int, t.split(":"))
        if 0 <= (local.hour * 60 + local.minute) - (h * 60 + m) < 60: return t

def claim(uid, key):
    with Session() as db:
        if db.get(Seen, (uid, key)): return False
        db.add(Seen(user_id=uid, key=key)); db.commit()
        return True

async def run_user(bot, uid, local):
    with Session() as db:
        s, u = db.get(AutoSetting, uid), db.get(User, uid)
        limit = min(s.daily, max_daily(plan_of(u)))
        targets = [a for a in db.query(Account).filter_by(user_id=uid) if str(a.id) in s.accounts.split(",")]
        done = db.query(Seen).filter(Seen.user_id == uid, Seen.key.like(f"slot:{local:%Y-%m-%d}%")).count()
        seen = [r.key for r in db.query(Seen).filter(Seen.user_id == uid, ~Seen.key.like("slot:%"))]
        brand = u.brand or u.username or "News"
    slot = due_slot(s.times, local)
    cats = [c for c in s.categories.split(",") if c]
    if not (slot and targets and cats and done < limit and claim(uid, f"slot:{local:%Y-%m-%d} {slot}")): return
    for x in await discover(cats[done % len(cats)]):
        key = norm(x["title"])[:200]
        if any(SequenceMatcher(None, key, old).ratio() > 0.6 for old in seen): continue
        text, _ = await article(x["link"])
        if not (text or x["summary"]) or not claim(uid, key): continue
        _, draft = await write(uid, f"{x['title']}\n{x['summary']}\n{text}", x["link"])
        folder = DATA / "users" / str(uid); folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.jpg"
        card(draft["headline"], brand, path)
        auto = not s.approve and x.get("outlets", 1) >= 2
        with Session() as db:
            posts = [Post(user_id=uid, account_id=a.id, file=str(path), caption=draft["caption"],
                          status="scheduled" if auto else "draft", due=now() if auto else None) for a in targets]
            db.add_all(posts); db.commit()
        rows = [] if auto else [[(f"👁 Review #{p.id}", f"post:{p.id}")] for p in posts]
        await bot.send_message(uid, ("🤖 Publishing: " if auto else "🕓 Awaiting your approval: ") + draft["headline"][:200],
                               reply_markup=kb(*rows, HOME))
        return
    log.info("Auto posting: no suitable new story for %s", uid)

async def loop(bot):
    while True:
        with Session() as db:
            ids = [s.user_id for s in db.query(AutoSetting).filter_by(enabled=True)]
        for uid in ids:
            try:
                await run_user(bot, uid, datetime.now(zone()))
            except Exception:
                log.exception("Auto posting failed for %s", uid)
        await asyncio.sleep(60)

@router.callback_query(F.data.startswith("auto:"))
async def click(q, state: FSMContext):
    parts = q.data.split(":")
    await state.set_state(None)
    await q.answer()
    text, rows = change(q.from_user.id, parts[1], parts[2] if len(parts) > 2 else "")
    if parts[1] == "times" and not text.startswith("🔒"):
        await state.set_state(Times.value)
        text, rows = "Type posting times, Lagos, e.g. <code>09:00, 14:30, 19:00</code>", []
    markup = kb(*rows, HOME)
    if parts[1] == "home" or parts[1] == "times":
        await q.message.answer(text, reply_markup=markup, parse_mode="HTML")
    else:
        await q.message.edit_text(text, reply_markup=markup, parse_mode="HTML")

@router.message(Times.value, F.text, ~F.text.startswith("/"))
async def set_times(m, state: FSMContext):
    found = [x.strip() for x in m.text.split(",")]
    if not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", x) for x in found) or len(found) > 10:
        return await m.answer("Use 24-hour times like 09:00, 18:30", reply_markup=kb(HOME))
    with Session() as db:
        settings(db, m.from_user.id).times = ",".join(sorted(set(found))); db.commit()
    await state.set_state(None)
    text, rows = change(m.from_user.id, "home")
    await m.answer(text, reply_markup=kb(*rows, HOME), parse_mode="HTML")
