import asyncio, logging, time, uuid
import re
from html import escape, unescape
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qs
import httpx, imageio_ffmpeg, yt_dlp
from aiogram import Router, F
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import FSInputFile
from .bot import Register, kb, HOME
from .config import DATA, PLANS
from .core import plan_of, take_video
from .db import Session, User, Account, Post, Audit, now
from .media import render, probe, watermark

log = logging.getLogger(__name__)
router = Router()
router.message.filter(F.chat.type == "private")
router.message.outer_middleware(Register())
router.callback_query.outer_middleware(Register())
HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "facebook.com", "fb.watch", "instagram.com", "x.com", "twitter.com")
busy = set()

class Link(StatesGroup):
    url = State()
    caption = State()

def allowed(url):
    u = urlparse(url)
    host = u.hostname or ""
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in HOSTS)

async def resolve(url):
    """Turn Facebook /share/ and fb.watch short links into the video's own address."""
    u = urlparse(url)
    if not (u.hostname == "fb.watch" or u.path.startswith("/share/")):
        return url
    async with httpx.AsyncClient(timeout=20) as c:
        for _ in range(5):
            r = await c.get(url)
            if r.is_redirect:
                target = urljoin(url, r.headers["location"])
                if urlparse(target).path.startswith("/login"):
                    target = parse_qs(urlparse(target).query).get("next", [""])[0]
            else:
                found = re.search(r'<meta property="og:url" content="([^"]+)"', r.text)
                target = unescape(found[1]) if found else ""
            if not allowed(target) or target == url:
                break
            url = target
            if not urlparse(url).path.startswith("/share/"):
                log.info("Short link resolved to %s", urlparse(url).path)
                return url
    log.warning("Short link not resolved: http=%s", r.status_code)
    raise ValueError("Facebook didn't reveal the video behind this share link. Open it in a browser and "
                     "send the full address (it contains /reel/, /watch or /videos/).")

def download(url, stem, progress):
    """Public videos only: no logins or cookies. Runs in a worker thread."""
    tool = DATA / "bin" / "ffmpeg"
    if not tool.exists():
        tool.parent.mkdir(parents=True, exist_ok=True)
        tool.unlink(missing_ok=True)
        tool.symlink_to(imageio_ffmpeg.get_ffmpeg_exe())
    started = time.monotonic()
    def hook(d):
        if time.monotonic() - started > 300: raise RuntimeError("Download took too long")
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if total: progress[0] = min(int(d.get("downloaded_bytes", 0) / total * 60), 60)
    opts = {"outtmpl": f"{stem}.%(ext)s", "noplaylist": True, "quiet": True, "socket_timeout": 30,
            "max_filesize": 100 * 1024 * 1024, "format": "bv*+ba/b", "format_sort": ["res:720"],
            "merge_output_format": "mp4", "ffmpeg_location": str(tool), "progress_hooks": [hook],
            "allowed_extractors": ["default", "-generic"],
            "match_filter": yt_dlp.utils.match_filter_func("!is_live & duration <=? 600")}
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    files = [f for f in Path(stem).parent.glob(Path(stem).name + ".*") if f.suffix in (".mp4", ".webm", ".mov", ".mkv")]
    if not files: raise ValueError("No video was downloaded. It may be private, live, over 10 minutes or over 100 MB.")
    return files[0]

def targets(db, uid, pid, chosen):
    rows = [[(f"{'✅' if a.id in chosen else '⬜'} {a.platform.title()}: {a.name[:25]}", f"link:pick:{pid}:{a.id}")]
            for a in db.query(Account).filter_by(user_id=uid)]
    if not rows: return "Connect a Facebook Page or Instagram account first.", [[("📘 Facebook", "fb"), ("📸 Instagram", "ig")]]
    return "Choose where to publish, then tap Publish.", rows + [[("🚀 Publish selected", f"link:go:{pid}")]]

async def say(m, text, rows=()):
    await m.answer(text, reply_markup=kb(*rows, HOME), parse_mode="HTML")

@router.callback_query(F.data.startswith("link:"))
async def click(q, state: FSMContext):
    uid, m, parts = q.from_user.id, q.message, q.data.split(":")
    data = await state.get_data()
    await q.answer()
    with Session() as db:
        paid = plan_of(db.get(User, uid)) != "FREE"
    if not paid: return await say(m, "🔒 Upgrade to PRO or BUSINESS to use this.", [[("💎 View plans", "sub")]])
    action = parts[1]
    if action == "start":
        await state.set_state(Link.url)
        return await say(m, "🔗 Send a video link (YouTube, TikTok, Facebook, Instagram or X). "
                            "Only use videos you own or have permission to repost.")
    if action == "ok":
        url = data.get("url")
        if not url or uid in busy: return
        await state.update_data(url=None)
        with Session() as db:
            db.add(Audit(action=f"rights-confirmed:{uid}:{url}"[:300])); db.commit()
        return await process(m, uid, url)
    pid = int(parts[2])
    with Session() as db:
        p = db.query(Post).filter_by(id=pid, user_id=uid).first()
        if not p or p.status != "draft": return await say(m, "This video was already sent or removed. See My Posts.")
        if action == "cap":
            await state.set_state(Link.caption); await state.update_data(post=pid)
            return await say(m, "✍️ Send the caption or article for this video.")
        chosen = set(data.get("chosen", []))
        if action == "skip": chosen = set()
        elif action == "pick":
            chosen ^= {int(parts[3])}
        elif action == "go":
            accounts = db.query(Account).filter(Account.user_id == uid, Account.id.in_(chosen)).all()
            if not accounts: return await say(m, "Select at least one destination first.", targets(db, uid, pid, chosen)[1])
            # every destination is saved before any can publish, so the file isn't deleted early
            for i, a in enumerate(accounts):
                row = p if i == 0 else Post(user_id=uid, file=p.file, caption=p.caption)
                row.account_id, row.status, row.due = a.id, "scheduled", now()
                db.add(row)
            db.commit()
            await state.update_data(chosen=[])
            return await say(m, "⏳ Publishing now. I'll message you with each result.", [[("🗂 My Posts", "list")]])
        await state.update_data(chosen=list(chosen))
        await say(m, *targets(db, uid, pid, chosen))

async def process(m, uid, url):
    with Session() as db:
        u = db.get(User, uid)
        folder = DATA / "users" / str(uid); folder.mkdir(parents=True, exist_ok=True)
        if sum(f.stat().st_size for f in folder.iterdir()) > PLANS[plan_of(u)][2] * 1024 * 1024:
            return await say(m, "Storage limit reached.")
        if not take_video(u): return await say(m, "Monthly video limit reached.")
        brand = u.brand or u.username or "Naija Pulse"
        db.commit()
    busy.add(uid)
    stem = folder / f"link_{uuid.uuid4().hex}"
    out, logo = Path(f"{stem}_out.mp4"), folder / "logo_custom.png"
    progress, status = [0], await m.answer("⏳ 0%")
    async def ticker():
        shown = 0
        while True:
            await asyncio.sleep(3)
            if progress[0] > shown:
                shown = progress[0]
                try: await status.edit_text(f"⏳ {shown}%")
                except TelegramAPIError: pass
    tick = asyncio.create_task(ticker())
    try:
        src = await asyncio.to_thread(download, await resolve(url), str(stem), progress)
        length = min(await probe(src), 180)
        if not logo.exists():
            logo = folder / "logo.png"; watermark(brand, logo)
        async def report(done): progress[0] = max(progress[0], min(60 + int(done / length * 39), 99))
        await render(src, logo, out, report=report)
        pid_rows = None
        with Session() as db:
            p = Post(user_id=uid, file=str(out)); db.add(p); db.commit()
            pid_rows = [[("✍️ Add caption", f"link:cap:{p.id}")], [("➡️ Continue without caption", f"link:skip:{p.id}")]]
        note = f"✅ Done. {length:.0f}s video with your logo."
        if out.stat().st_size < 50 * 1024 * 1024:
            await m.answer_video(FSInputFile(out), caption=note, reply_markup=kb(*pid_rows, HOME))
        else:
            await say(m, note + " It's too large to preview here.", pid_rows)
    except Exception as e:
        log.exception("Link video failed for user %s", uid)
        with Session() as db:
            db.get(User, uid).videos -= 1; db.commit()
        out.unlink(missing_ok=True)
        reason = str(e) if isinstance(e, ValueError) else "The site refused the download or the video is unavailable."
        await say(m, f"❌ {escape(reason)} Your quota was not charged.", [[("🔗 Try another link", "link:start")]])
    finally:
        tick.cancel(); busy.discard(uid)
        for f in folder.glob(stem.name + ".*"): f.unlink(missing_ok=True)  # the download itself

@router.message(Link.url, F.text, ~F.text.startswith("/"))
async def got_url(m, state: FSMContext):
    url = m.text.strip()
    if not allowed(url): return await say(m, "Send an https link from YouTube, TikTok, Facebook, Instagram or X.")
    await state.set_state(None); await state.update_data(url=url)
    await say(m, "Do you own this video, or have the creator's permission to edit and repost it?",
              [[("✅ Yes, I have the right", "link:ok")], [("✖️ No, cancel", "menu")]])

@router.message(Link.caption, F.text, ~F.text.startswith("/"))
async def got_caption(m, state: FSMContext):
    uid, data = m.from_user.id, await state.get_data()
    await state.set_state(None); await state.update_data(chosen=[])
    with Session() as db:
        p = db.query(Post).filter_by(id=data.get("post", 0), user_id=uid, status="draft").first()
        if not p: return await say(m, "That video is no longer available.")
        p.caption = m.text[:2200]; db.commit()
        text, rows = targets(db, uid, p.id, set())
        await say(m, f"✅ Caption added:\n\n{escape(p.caption[:3000])}\n\n{text}", rows)
