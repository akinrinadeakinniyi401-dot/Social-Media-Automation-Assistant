from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo
from aiogram.fsm.state import State, StatesGroup
from .config import env
from .core import plan_of
from .sources import clean
from .db import Session, Post, Account, User, now

class Edit(StatesGroup):
    caption = State()
    when = State()

def zone(): return ZoneInfo(env("TIMEZONE", "Africa/Lagos"))

def to_utc(text):
    local = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=zone())
    utc = local.astimezone(timezone.utc).replace(tzinfo=None)
    if utc <= now(): raise ValueError("past")
    return utc

def new_draft(uid, path, caption=""):
    with Session() as db:
        p = Post(user_id=uid, file=str(path), caption=caption[:2200]); db.add(p); db.commit()
        return p.id

def attach(uid, pid, path, caption=""):
    """Add media to an existing draft, keeping its caption and destination; else make a new draft."""
    with Session() as db:
        post = db.query(Post).filter_by(id=int(pid or 0), user_id=uid).first()
        if post and not post.file and post.status in ("draft", "failed"):
            post.file, post.status = str(path), "draft"; db.commit()
            return post.id
    return new_draft(uid, path, caption)

def view(uid, data):
    """data: list | post:ID | to:ID:ACCOUNT | now:ID | del:ID. Returns (text, button rows)."""
    action, *args = data.split(":")
    with Session() as db:
        if plan_of(db.get(User, uid)) == "FREE":
            return "🔒 Upgrade to PRO or BUSINESS to publish.", [[("💎 View plans", "sub")]]
        if action == "list":
            rows = db.query(Post).filter_by(user_id=uid).order_by(Post.id.desc()).limit(10)
            buttons = [[(f"#{p.id} · {'awaiting approval' if p.status == 'draft' and p.account_id else p.status}", f"post:{p.id}")] for p in rows]
            return "🗂 <b>My Posts</b>" + ("" if buttons else "\n\nSend a video to create one."), buttons
        p = db.query(Post).filter_by(id=int(args[0]), user_id=uid).first()
        if not p: return "Post not found.", []
        editable = p.status in ("draft", "scheduled", "failed")
        if action == "to" and editable:
            a = db.query(Account).filter_by(id=int(args[1]), user_id=uid).first()
            if a:
                if p.account_id and p.account_id != a.id:  # separate record per destination
                    p = Post(user_id=uid, file=p.file, caption=p.caption); db.add(p)
                p.account_id, p.status, p.due = a.id, "draft", None
        elif action == "now" and editable and p.account_id and (p.file or (
                p.caption and db.get(Account, p.account_id).platform == "facebook")):
            p.status, p.due, p.attempts = "scheduled", now(), 0
        elif action == "del" and editable:
            if db.query(Post).filter_by(file=p.file).count() == 1 and p.file: Path(p.file).unlink(missing_ok=True)
            db.delete(p); db.commit()
            return "Deleted.", [[("🗂 My Posts", "list")]]
        db.commit()
        a = db.get(Account, p.account_id) if p.account_id else None
        when = p.due.replace(tzinfo=timezone.utc).astimezone(zone()).strftime("%d %b %H:%M") if p.due else "not set"
        text = (f"📝 <b>{'Text' if not p.file else 'Image' if p.file.endswith('.jpg') else 'Video'} post #{p.id}</b> ({p.status})\n\nTo: {escape(a.platform + ': ' + a.name) if a else 'choose below'}"
                f"\nWhen: {when}\nCaption: {escape(clean(p.caption)[:3000]) or 'none'}")
        if p.status not in ("draft", "scheduled", "failed"):
            return text, [[("🔄 Refresh", f"post:{p.id}")]]
        buttons = [[(f"{'📘' if x.platform == 'facebook' else '📸'} {x.name[:30]}", f"to:{p.id}:{x.id}")]
                   for x in db.query(Account).filter_by(user_id=uid)]
        if not p.file:
            text += "\n\nInstagram needs an image or video. Add one to post there."
            buttons.append([("🖼 Add image", f"attach:{p.id}:image"), ("🎬 Add video", f"attach:{p.id}:video")])
        unverified = Path(p.file).name.startswith("news_")
        if unverified: text += "\n\n⚠️ Copyright status unverified – do not publish automatically."
        if p.file: buttons.append([("👁 Preview media", f"show:{p.id}")])
        buttons.append([("✏️ Edit caption", f"cap:{p.id}")])
        needs_media = a and a.platform == "instagram" and not p.file
        if needs_media: text += "\n\n❗ Add an image or video to publish this to Instagram."
        if a and not needs_media:
            label = "🚀 Publish now" if p.caption else "🚀 Publish WITHOUT caption"
            buttons.append([(label, f"now:{p.id}")] + ([] if unverified else [("🕒 Schedule", f"when:{p.id}")]))
        buttons.append([("🗑 Delete", f"del:{p.id}")])
        return text, buttons
