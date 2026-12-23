import re
from html import escape
from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, FSInputFile
from .bot import Register, Upload, kb, HOME, screen, is_admin
from .config import DATA
from .media import prepare_image
from .posts import new_draft
from .web import article, news_image
from .discover import discover, trending, videos
from .sources import source_url, delete_article, clean
from .content import CATEGORIES, write
from .db import Session, Article, Style, Feed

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
               f"{escape(d['hashtags'])}\n\n⚠️ Check the facts before publishing."
               + "",
               *post_types(aid), BACK)

def post_types(aid):
    return [[("📝 Text post", f"ai:make:{aid}:text"), ("🖼 Image post", f"ai:make:{aid}:image")],
            [("🎬 Video post", f"ai:make:{aid}:video"), ("📰 News image", f"ai:pic:{aid}")]]

async def list_saved(m, uid):
    with Session() as db:
        rows = db.query(Article).filter_by(user_id=uid).order_by(Article.id.desc()).limit(8)
        buttons = [[(a.headline[:28], f"ai:open:{a.id}"), ("🗑 Delete", f"ai:ask:{a.id}")] for a in rows]
    await show(m, "📚 <b>Saved articles</b>" + ("" if buttons else "\n\nNone."), *buttons, BACK)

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
                   [("📚 Saved articles", "ai:saved")],
                   *[[(c.title(), f"ai:cat:{c}")] for c in CATEGORIES])
    elif action in ("text", "style"):
        await state.set_state(AI.source if action == "text" else AI.style)
        await show(m, "Paste your article or notes." if action == "text" else
                   "Describe your writing style, audience and blog category.", BACK)
    elif action in ("cat", "trend"):
        await m.answer("🔎 Searching the news...")
        items = await (discover(parts[2]) if action == "cat" else trending())
        await state.update_data(items=items)
        lines = []
        for n, x in enumerate(items, 1):
            proof = "" if "outlets" not in x else (f"\n   {x['outlets']} outlets reporting" if x["outlets"] > 1
                                                   else "\n   ⚠️ One outlet only, unconfirmed")
            lines.append(f"{n}. {escape(x['title'][:140])}{proof}")
        text = "\n\n".join(lines) or "No stories could be fetched. Try again in a minute."
        if action == "trend": text = "🔥 <b>Trending Now</b> (📰 articles)\n\n" + text
        await show(m, text + "",
                   *([[(str(i + 1), f"ai:news:{i}") for i in range(len(items))]] if items else []),
                   *([[("🎬 Viral videos", "ai:vid")]] if action == "trend" else []), BACK)
    elif action == "vid":
        found = await videos()
        if not found:
            return await show(m, "Video discovery isn't available yet." if found is None else "No videos found right now.", BACK)
        for v in found:
            await m.answer(f"🎬 {escape(v['title'][:200])}\n{escape(v['creator'])} · {v['date']}\n{v['link']}", parse_mode="HTML")
        await show(m, "Watch on YouTube using the links above. These videos belong to their creators and can't "
                   "be downloaded or reposted here.", BACK)
    elif action == "news":
        items = data.get("items", [])
        if int(parts[2]) < len(items):
            x = items[int(parts[2])]
            text, _ = await article(x["link"])
            if not (text or x["summary"]):
                return await show(m, "That article couldn't be read, so I won't write from a headline alone. "
                                  "Pick another story.", BACK)
            await produce(m, uid, x["title"] + "\n" + x["summary"] + "\n" + text, x["link"])
    elif action in ("ask", "del"):
        aid = int(parts[2])
        if action == "ask":
            return await show(m, "Delete this article? This can't be undone.",
                              [("🗑 Yes, delete", f"ai:del:{aid}"), ("Cancel", "ai:saved")])
        delete_article(uid, aid)
        return await list_saved(m, uid)
    elif action == "saved":
        await list_saved(m, uid)
    else:
        with Session() as db:
            a = db.query(Article).filter_by(id=int(parts[2]), user_id=uid).first()
        if not a: return
        link = source_url(uid, a.id)
        folder = DATA / "users" / str(uid); folder.mkdir(parents=True, exist_ok=True)
        if action == "open":
            await show(m, escape(clean(a.caption)[:3500]), *post_types(a.id), [("🗑 Delete", f"ai:ask:{a.id}")], BACK)
        elif action == "pic":
            path = folder / f"news_{a.id}.jpg"
            if not link or not await news_image(link, path):
                return await show(m, "No usable image was found for this story. Upload your own with Image post.",
                                  *post_types(a.id))
            await m.answer_photo(FSInputFile(path), caption="⚠️ Copyright status unverified – do not publish automatically. "
                "Use it only if you have the publisher's permission.",
                reply_markup=kb([("✅ I have permission, use it", f"ai:usepic:{a.id}")], HOME))
        elif action == "usepic":
            path = folder / f"news_{a.id}.jpg"
            if path.exists():
                prepare_image(path, path)
                await show(m, "Image post saved.", [("📝 Open post", f"post:{new_draft(uid, path, a.caption)}")])
        elif parts[3] == "text":
            await show(m, "Text post saved (Facebook only).",
                       [("📝 Open post", f"post:{new_draft(uid, '', a.caption)}")])
        else:
            await state.set_state(Upload.image if parts[3] == "image" else None)
            await state.update_data(article=a.id)
            await show(m, f"Send the {'photo' if parts[3] == 'image' else 'video (3 seconds or more)'} now.", BACK)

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
