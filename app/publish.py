import asyncio, logging, sqlite3
from datetime import timedelta
from pathlib import Path
import httpx
from urllib.parse import urlparse
from .config import DATA, env
from .core import decrypt, encrypt, plan_of
from .db import Session, Post, Account, User, engine, now
from .meta import version

GRAPH = "https://graph.facebook.com"

async def call(c, method, url, **kw):
    r = await c.request(method, url, **kw)
    body = r.json()
    if r.status_code != 200 or "error" in body:
        msg = body.get("error", body.get("debug_info", {})).get("message", r.status_code)
        raise RuntimeError(f"Meta: {str(msg)[:200]}")
    return body

def media_url(path):
    """Short-lived encrypted link so Instagram can download one image."""
    u = urlparse(env("META_REDIRECT_URI"))
    return f"{u.scheme}://{u.netloc}/media/{encrypt(str(path))}"

async def wait_for(c, url, token, read, good, bad):
    for _ in range(30):
        state = read(await call(c, "GET", url, params={"access_token": token}))
        if state == good: return
        if state in bad: raise RuntimeError(f"Meta processing {state}")
        await asyncio.sleep(10)
    raise RuntimeError("Meta is still processing")

async def upload(c, platform, ext, token, path, caption, sending):
    """sending() is called just before the step that can make the post public."""
    base = f"{GRAPH}/{version()}"
    if not path:
        if platform != "facebook": raise PermissionError("Instagram needs an image or video")
        sending()
        return (await call(c, "POST", f"{base}/{ext}/feed", data={"access_token": token, "message": caption}))["id"]
    if path.endswith(".jpg"):
        if platform == "facebook":
            sending()
            with open(path, "rb") as f:
                return (await call(c, "POST", f"{base}/{ext}/photos", files={"source": f},
                                   data={"access_token": token, "caption": caption}))["id"]
        box = (await call(c, "POST", f"{base}/{ext}/media", data={"access_token": token, "caption": caption,
                          "image_url": media_url(path)}))["id"]
        await wait_for(c, f"{base}/{box}?fields=status_code", token,
                       lambda b: b["status_code"], "FINISHED", {"ERROR", "EXPIRED"})
        sending()
        return (await call(c, "POST", f"{base}/{ext}/media_publish",
                           data={"access_token": token, "creation_id": box}))["id"]
    if platform == "facebook":
        sending()
        with open(path, "rb") as f:
            vid = (await call(c, "POST", f"{base}/{ext}/videos", files={"source": f},
                              data={"access_token": token, "description": caption}))["id"]
        await wait_for(c, f"{base}/{vid}?fields=status", token,
                       lambda b: b["status"]["video_status"], "ready", {"error", "expired"})
        return vid
    box = (await call(c, "POST", f"{base}/{ext}/media", data={"access_token": token, "caption": caption,
                      "media_type": "REELS", "upload_type": "resumable"}))["id"]
    data = Path(path).read_bytes()
    await call(c, "POST", f"https://rupload.facebook.com/ig-api-upload/{version()}/{box}", content=data,
               headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))})
    await wait_for(c, f"{base}/{box}?fields=status_code", token,
                   lambda b: b["status_code"], "FINISHED", {"ERROR", "EXPIRED"})
    sending()
    return (await call(c, "POST", f"{base}/{ext}/media_publish",
                       data={"access_token": token, "creation_id": box}))["id"]

async def publish(post_id):
    with Session() as db:
        # atomic claim: a post can only be picked up once
        if not db.query(Post).filter_by(id=post_id, status="scheduled").update({"status": "publishing"}):
            return None
        db.commit()
        p = db.get(Post, post_id)
        a = db.query(Account).filter_by(id=p.account_id, user_id=p.user_id).first()
        sent = []
        try:
            if not a or plan_of(db.get(User, p.user_id)) == "FREE":
                raise PermissionError("Account disconnected or subscription expired")
            async with httpx.AsyncClient(timeout=300) as c:
                p.external_id = await upload(c, a.platform, a.external_id, decrypt(a.token), p.file,
                                             p.caption, lambda: sent.append(1))
            p.status, note = "published", f"✅ Post #{p.id} published to {a.name}."
        except Exception as e:
            logging.warning("Publish %s failed: %s", p.id, type(e).__name__)
            reason = str(e) if isinstance(e, (RuntimeError, PermissionError)) else type(e).__name__
            p.attempts += 1
            if not sent and p.attempts < 3 and not isinstance(e, PermissionError):
                p.status, p.due = "scheduled", now() + timedelta(minutes=5 * p.attempts)
                note = f"⚠️ Post #{p.id}: {reason}. Retrying."
            else:
                p.status = "failed"
                note = f"❌ Post #{p.id}: {reason}." + (" Check the account before retrying." if sent else "")
        db.commit()
        return p.user_id, note

def recover():
    """After a restart, never auto-resend something that was mid-publish."""
    with Session() as db:
        db.query(Post).filter_by(status="publishing").update({"status": "failed"})
        db.commit()

def backup():
    if engine.url.get_backend_name() != "sqlite": return
    folder = DATA / "backups"; folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"app-{now():%Y%m%d}.db"
    if target.exists(): return
    src, dst = sqlite3.connect(engine.url.database), sqlite3.connect(target)
    with dst: src.backup(dst)
    src.close(); dst.close()
    for old in sorted(folder.glob("app-*.db"))[:-7]: old.unlink()

async def scheduler(bot):
    recover()
    while True:
        try:
            backup()
            with Session() as db:
                due = [p.id for p in db.query(Post).filter(Post.status == "scheduled", Post.due <= now())]
            for pid in due:
                if result := await publish(pid):
                    await bot.send_message(*result)
        except Exception:
            logging.exception("Scheduler error")
        await asyncio.sleep(30)
