import asyncio, logging, re, sqlite3, time
from datetime import timedelta
from pathlib import Path
import httpx
from urllib.parse import urlparse
from .config import DATA, env
from .core import decrypt, encrypt, plan_of
from .db import Session, Post, Account, User, Audit, engine, now
from .meta import version
from .sources import clean

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com"

class MetaError(RuntimeError): pass

async def call(c, method, url, stage="publish", **kw):
    r = await c.request(method, url, **kw)
    try: body = r.json()
    except ValueError: body = {}
    if r.status_code != 200 or "error" in body or "debug_info" in body:
        e = body.get("error") or body.get("debug_info") or {}
        log.warning("Meta stage=%s http=%s code=%s subcode=%s message=%s", stage, r.status_code,
                    e.get("code"), e.get("error_subcode"), str(e.get("message"))[:300])
        raise MetaError(f"Meta rejected the {stage} step ({e.get('code', r.status_code)}): "
                        f"{str(e.get('error_user_msg') or e.get('message', 'no details'))[:200]}")
    return body

def need(body, key, stage):
    if key not in body:
        log.warning("Meta stage=%s reply lacks '%s'; keys=%s", stage, key, sorted(body))
        raise MetaError(f"Meta's {stage} reply had no '{key}'.")
    return body[key]

def media_url(path):
    """Short-lived encrypted link so Instagram can download one image."""
    u = urlparse(env("META_REDIRECT_URI"))
    return f"{u.scheme}://{u.netloc}/media/{encrypt(str(path))}"

async def wait_for(c, url, token, field, good, bad):
    for _ in range(30):
        # fields must be in params: httpx replaces any query string already in the URL
        body = await call(c, "GET", url, "status check", params={"access_token": token, "fields": field})
        state = need(body, field, "status check")
        if field == "status": state = need(state, "video_status", "status check")
        if state == good: return
        if state in bad: raise MetaError(f"Meta could not process the media ({state}).")
        await asyncio.sleep(10)
    raise MetaError("Meta is still processing the media.")

async def upload(c, platform, ext, token, path, caption, sending, container=lambda i: None):
    """sending() is called just before the step that can make the post public."""
    base = f"{GRAPH}/{version()}"
    if not (ext.isdigit() and token): raise PermissionError("Account details are incomplete. Reconnect it")
    if path and not (path.endswith((".jpg", ".mp4")) and Path(path).is_file()):
        raise PermissionError("The media file is missing or unsupported")
    async def post(url, stage, key="id", **kw):
        return need(await call(c, "POST", url, stage, **kw), key, stage)
    auth = {"access_token": token}
    if platform == "facebook":
        sending()
        if not path:
            return await post(f"{base}/{ext}/feed", "text post", data={**auth, "message": caption})
        kind, field = ("photos", "caption") if path.endswith(".jpg") else ("videos", "description")
        with open(path, "rb") as f:
            vid = await post(f"{base}/{ext}/{kind}", "upload", files={"source": f}, data={**auth, field: caption})
        if kind == "videos":
            await wait_for(c, f"{base}/{vid}", token, "status", "ready", {"error", "expired"})
        return vid
    if not path: raise PermissionError("Instagram needs an image or video")
    if len(re.findall(r"#\w+", caption)) > 30: raise PermissionError("Instagram allows at most 30 hashtags")
    info = await call(c, "GET", f"{base}/debug_token", "permission check", params={
        "input_token": token, "access_token": f"{env('META_APP_ID')}|{env('META_APP_SECRET')}"})
    if "instagram_content_publish" not in info.get("data", {}).get("scopes", []):
        raise PermissionError("Missing instagram_content_publish. Reconnect Instagram")
    media = ({"image_url": media_url(path)} if path.endswith(".jpg") else
             {"media_type": "REELS", "upload_type": "resumable"})
    box = await post(f"{base}/{ext}/media", "container", data={**auth, "caption": caption, **media})
    container(box)
    if "upload_type" in media:
        data = Path(path).read_bytes()
        await call(c, "POST", f"https://rupload.facebook.com/ig-api-upload/{version()}/{box}", "video upload",
                   content=data, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                          "file_size": str(len(data))})
    await wait_for(c, f"{base}/{box}", token, "status_code", "FINISHED", {"ERROR", "EXPIRED"})
    sending()
    return await post(f"{base}/{ext}/media_publish", "publish", data={**auth, "creation_id": box})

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
                                             clean(p.caption), lambda: sent.append(1),
                                             lambda box: (setattr(p, "external_id", box), db.commit()))
            p.status, note = "published", f"✅ Post #{p.id} published to {a.name}."
            db.commit()
            # link videos are removed once every destination has confirmed
            if Path(p.file).name.startswith("link_") and not db.query(Post).filter(
                    Post.file == p.file, Post.status != "published").count():
                Path(p.file).unlink(missing_ok=True)
        except Exception as e:
            log.exception("Publish %s failed", p.id)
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

def expire():
    """Downgrade lapsed plans once; data is kept. Returns the user ids to notify."""
    done = []
    with Session() as db:
        for u in db.query(User).filter(User.plan != "FREE", User.expires < now()).all():
            u.plan, u.expires, u.requested = "FREE", None, ""
            db.add(Audit(action=f"expired:{u.id}")); done.append(u.id)
        db.commit()
    return done

def cleanup():
    """Remove week-old edited videos and news images no post uses, and day-old temp uploads."""
    with Session() as db:
        used = {p.file for p in db.query(Post)}
    for f in (DATA / "users").glob("*/*"):
        age = time.time() - f.stat().st_mtime
        temp = f.suffix == ".tmp" and age > 86400
        orphan = (f.name.endswith("_out.mp4") or f.name.startswith("news_")) and age > 604800
        if temp or (orphan and str(f) not in used): f.unlink(missing_ok=True)

async def scheduler(bot):
    recover()
    while True:
        try:
            backup()
            cleanup()
            for uid in expire():
                log.info("Subscription expired for %s", uid)
                try: await bot.send_message(uid, "Your subscription has expired. You're now on FREE. "
                                                 "Your drafts and history are kept. Send /start to renew.")
                except Exception as e: log.warning("Expiry notice failed: %s", type(e).__name__)
            with Session() as db:
                due = [p.id for p in db.query(Post).filter(Post.status == "scheduled", Post.due <= now())]
            for pid in due:
                if result := await publish(pid):
                    await bot.send_message(*result)
        except Exception:
            logging.exception("Scheduler error")
        await asyncio.sleep(30)
