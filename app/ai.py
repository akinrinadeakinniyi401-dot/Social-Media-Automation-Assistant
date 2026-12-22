from html import escape
from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery
from .bot import Register, kb, HOME, screen, is_admin
from .content import CATEGORIES, write, headlines
from .db import Session, Article, Style, Feed, Post

router = Router()
router.message.filter(F.chat.type == "private")
router.message.outer_middleware(Register())
router.callback_query.outer_middleware(Register())
BACK = [("⬅️ AI Writer", "ai:home")]

class AI(StatesGroup):
    source = State()
    style = State()

async def show(m, text, *rows):
    await m.answer(text, reply_markup=kb(*rows, HOME, pairs=True), parse_mode="HTML")

async def produce(m, uid, source, link=""):
    await m.answer("⏳ Writing...")
    try:
        aid, d = await write(uid, source, link)
    except Exception as e:
        return await show(m, escape(str(e) if isinstance(e, RuntimeError) else "Writing failed. Try again."), BACK)
    await show(m, f"<b>{escape(d['headline'][:200])}</b>\n\n{escape(d['body'][:2800])}\n\n"
               f"🖼 Thumbnail text: {escape(d['thumbnail'][:100])}\n\n⚠️ Check the facts before publishing."
               + (f"\nSource: {escape(link)}" if link else ""),
               [("✅ Checked: use as caption", f"ai:use:{aid}")], BACK)

@router.callback_query(F.data.startswith("ai:"))
async def click(q: CallbackQuery, state: FSMContext):
    uid, m, parts = q.from_user.id, q.message, q.data.split(":")
    data = await state.get_data()
    await state.set_state(None)
    await q.answer()
    if screen(uid, "video")[0].startswith("🔒"):
        return await show(m, screen(uid, "video")[0], [("💎 View plans", "sub")])
    action = parts[1]
    if action == "home":
        await show(m, "✍️ <b>AI Writer</b>", [("📝 From my text", "ai:text"), ("🎯 My style", "ai:style")],
                   *[[(c.title(), f"ai:cat:{c}")] for c in CATEGORIES])
    elif action in ("text", "style"):
        await state.set_state(AI.source if action == "text" else AI.style)
        await show(m, "Paste your article or notes." if action == "text" else
                   "Describe your writing style, audience and blog category.", BACK)
    elif action == "cat":
        with Session() as db:
            urls = [f.url for f in db.query(Feed).filter_by(category=parts[2])]
        items = await headlines(urls)
        await state.update_data(items=items)
        text = "\n\n".join(f"{i + 1}. {escape(x['title'][:150])}" for i, x in enumerate(items))
        await show(m, text or "No news sources for this category yet.",
                   *([[(str(i + 1), f"ai:news:{i}") for i in range(len(items))]] if items else []), BACK)
    elif action == "news":
        items = data.get("items", [])
        if int(parts[2]) < len(items):
            x = items[int(parts[2])]
            await produce(m, uid, x["title"] + "\n" + x["summary"], x["link"])
    elif action == "use":
        with Session() as db:
            a = db.query(Article).filter_by(id=int(parts[2]), user_id=uid).first()
            p = db.query(Post).filter_by(user_id=uid, status="draft").order_by(Post.id.desc()).first()
            if a and p:
                p.caption = a.caption; db.commit()
                return await show(m, "Caption added. Preview it before publishing.", [("📝 Open post", f"post:{p.id}")])
        await show(m, "Send a video first to create a draft post, then tap this again.", BACK)

@router.message(AI.source, F.text, ~F.text.startswith("/"))
async def from_text(m: Message, state: FSMContext):
    await state.set_state(None)
    if screen(m.from_user.id, "video")[0].startswith("🔒"): return
    await produce(m, m.from_user.id, m.text)

@router.message(AI.style, F.text, ~F.text.startswith("/"))
async def set_style(m: Message, state: FSMContext):
    with Session() as db:
        db.merge(Style(user_id=m.from_user.id, text=m.text[:500])); db.commit()
    await state.set_state(None)
    await show(m, "✅ Style saved.", BACK)

@router.message(Command("addfeed"))
async def add_feed(m: Message, command: CommandObject):
    if not is_admin(m.from_user.id): return
    args = (command.args or "").split()
    if len(args) != 2 or args[0] not in CATEGORIES or not args[1].startswith("https://"):
        return await m.answer(f"Use: /addfeed CATEGORY https://...\nCategories: {', '.join(CATEGORIES)}")
    with Session() as db:
        db.merge(Feed(url=args[1], category=args[0])); db.commit()
    await m.answer("✅ News source added.", reply_markup=kb(HOME))
