from datetime import timedelta
from urllib.parse import urlencode
import httpx
from .config import env, PLANS
from .core import encrypt, plan_of
from .db import Account, User, UserToken, now

def version(): return env("META_GRAPH_VERSION", "v25.0")

def login_url(state, platform):
    q = dict(client_id=env("META_APP_ID"), redirect_uri=env("META_REDIRECT_URI"),
             config_id=env(f"META_CONFIGURATION_ID_{platform.upper()}") or env("META_CONFIGURATION_ID"), response_type="code", state=state)
    return f"https://www.facebook.com/{version()}/dialog/oauth?{urlencode(q)}"

async def get(client, path, **params):
    r = await client.get(f"https://graph.facebook.com/{version()}/{path}", params=params)
    if r.status_code != 200:  # never surface the URL: it holds secrets
        raise RuntimeError(f"Meta API error {r.status_code}")
    return r.json()

async def fetch_accounts(code):
    app = dict(client_id=env("META_APP_ID"), client_secret=env("META_APP_SECRET"))
    async with httpx.AsyncClient(timeout=30) as c:
        short = await get(c, "oauth/access_token", code=code, redirect_uri=env("META_REDIRECT_URI"), **app)
        long = await get(c, "oauth/access_token", grant_type="fb_exchange_token",
                         fb_exchange_token=short["access_token"], **app)
        token = long["access_token"]
        perms = await get(c, "me/permissions", access_token=token)
        pages = await get(c, "me/accounts", access_token=token, limit=100,
                          fields="id,name,access_token,instagram_business_account{id,username}")
    granted = ",".join(p["permission"] for p in perms.get("data", []) if p["status"] == "granted")
    return pages.get("data", []), granted, long.get("expires_in"), token

def save_accounts(db, uid, platform_wanted, pages, perms, expires_in, user_token):
    user = db.get(User, uid)
    if plan_of(user) == "FREE":
        return [], 0
    limit, saved, skipped = PLANS[plan_of(user)][0], [], 0
    expires = now() + timedelta(seconds=expires_in) if expires_in else None
    for p in pages:
        found = [("facebook", p["id"], p["name"])]
        if ig := p.get("instagram_business_account"):
            found.append(("instagram", ig["id"], ig.get("username", ig["id"])))
        for platform, ext, name in found:
            if platform != platform_wanted:
                continue
            mine = db.query(Account).filter_by(user_id=uid)
            a = mine.filter_by(platform=platform, external_id=ext).first()
            if not a:
                if mine.count() >= limit:
                    skipped += 1; continue
                a = Account(user_id=uid, platform=platform, external_id=ext); db.add(a)
            a.name, a.token, a.permissions = name, encrypt(p["access_token"]), perms
            a.expires, a.status, a.checked = expires, "connected", now()
            db.flush(); saved.append(f"{platform}: {name}")
    if saved:
        db.merge(UserToken(user_id=uid, platform=platform_wanted, token=encrypt(user_token), expires=expires))
    db.commit()
    return saved, skipped
