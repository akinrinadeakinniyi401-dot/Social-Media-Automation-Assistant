import json, logging
from datetime import timedelta
from urllib.parse import urlencode
import httpx
from .config import env, PLANS
from .core import encrypt, box, plan_of
from .db import Account, User, UserToken, Pending, InstagramGrant, now

log = logging.getLogger(__name__)

REQUIRED = {"facebook": {"pages_show_list", "pages_read_engagement", "pages_manage_posts"},
            "instagram": {"instagram_basic", "instagram_content_publish"}}

class ConnectError(Exception):
    """Message is safe to show to the user."""

def version(): return env("META_GRAPH_VERSION", "v26.0")

def config_id(platform):
    instagram = env("META_CONFIGURATION_ID_INSTAGRAM") or env("META_CONFIGURATION_ID")
    if platform == "instagram":
        return instagram
    facebook = env("META_CONFIGURATION_ID_FACEBOOK")  # never fall back to Instagram
    return "" if facebook == instagram else facebook

def login_url(state, platform):
    q = dict(client_id=env("META_APP_ID"), redirect_uri=env("META_REDIRECT_URI"), state=state,
             config_id=config_id(platform), response_type="code")
    if platform == "instagram":  # system-user token configuration
        q.update(override_default_response_type="true", prompt="login")
    return f"https://www.facebook.com/{version()}/dialog/oauth?{urlencode(q)}"

async def get(path, **params):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"https://graph.facebook.com/{version()}/{path}", params=params)
    if r.status_code != 200:
        try: err = r.json()["error"]
        except (ValueError, KeyError): err = {}
        raise ConnectError(f"Meta error {err.get('code', r.status_code)}: {str(err.get('message', ''))[:200]}")
    return r.json()

def app_credentials():
    return dict(client_id=env("META_APP_ID"), client_secret=env("META_APP_SECRET"))

async def exchange(code):
    return await get("oauth/access_token", code=code, redirect_uri=env("META_REDIRECT_URI"), **app_credentials())

async def fetch(code, platform):
    if platform == "instagram":
        return await fetch_instagram(code)
    if platform == "facebook":
        return await fetch_facebook(code)
    raise ConnectError("Unknown connection type.")

async def fetch_instagram(code):
    """Unified Login: the code yields a Business Integration System User token."""
    grant = await exchange(code)
    token = grant["access_token"]
    app_token = f"{env('META_APP_ID')}|{env('META_APP_SECRET')}"
    info = (await get("debug_token", input_token=token, access_token=app_token)).get("data", {})
    if not info.get("is_valid") or str(info.get("app_id")) != env("META_APP_ID"):
        raise ConnectError("Meta returned an invalid token.")
    perms = set(info.get("scopes", []))
    if missing := REQUIRED["instagram"] - perms:
        raise ConnectError("Missing permissions: " + ", ".join(sorted(missing)))
    business = (await get("me", fields="client_business_id", access_token=token)).get("client_business_id")
    if not business:
        raise ConnectError("Not a business system-user token. Check the Instagram configuration.")
    items, page = [], {"limit": 100}
    while True:
        r = await get("me/assigned_instagram_accounts", fields="id,username", access_token=token, **page)
        items += [{"id": a["id"], "name": a.get("username", a["id"]), "token": token,
                   "business": business, "config": config_id("instagram")} for a in r.get("data", [])]
        paging = r.get("paging", {})
        if not paging.get("next"):
            break
        page["after"] = paging["cursors"]["after"]
    if not items:
        raise ConnectError("Your business shared no Instagram account. Reconnect and select one.")
    return items, sorted(perms), grant.get("expires_in"), token

async def fetch_facebook(code):
    short = await exchange(code)
    long = await get("oauth/access_token", grant_type="fb_exchange_token",
                     fb_exchange_token=short["access_token"], **app_credentials())
    token = long["access_token"]
    perms = {p["permission"] for p in (await get("me/permissions", access_token=token)).get("data", [])
             if p["status"] == "granted"}
    if missing := REQUIRED["facebook"] - perms:
        raise ConnectError("Missing permissions: " + ", ".join(sorted(missing)))
    items = await discover_pages(token)
    return items, sorted(perms), long.get("expires_in"), token

async def discover_pages(token):
    """Union of /me/accounts and the Page ids granted on the consent screen."""
    app_token = f"{env('META_APP_ID')}|{env('META_APP_SECRET')}"
    info = (await get("debug_token", input_token=token, access_token=app_token)).get("data", {})
    granted = {i for g in info.get("granular_scopes", []) if g.get("scope") == "pages_show_list"
               for i in g.get("target_ids", [])}
    found, page = {}, {"limit": 100}
    while True:
        r = await get("me/accounts", access_token=token, fields="id,name,access_token", **page)
        found.update({p["id"]: p for p in r.get("data", [])})
        paging = r.get("paging", {})
        if not paging.get("next"):
            break
        page["after"] = paging["cursors"]["after"]
    listed, failed = len(found), []
    for pid in granted - set(found):
        try:
            found[pid] = await get(pid, fields="id,name,access_token", access_token=token)
        except ConnectError as e:
            failed.append(str(e))
    items = [{"id": p["id"], "name": p["name"], "token": p["access_token"]} for p in found.values()
             if p.get("access_token") and (not granted or p["id"] in granted)]
    log.info("Facebook discovery: token_type=%s listed=%d granted=%d usable=%d errors=%s",
             info.get("type"), listed, len(granted), len(items), failed[:3])
    if not items:
        raise ConnectError(f"No usable Page (listed {listed}, selected {len(granted)}). If the Page belongs to a "
                           "business portfolio, add business_management to the Facebook configuration.")
    return items

def save_pending(db, uid, platform, result):
    db.merge(Pending(user_id=uid, platform=platform, data=encrypt(json.dumps(result))))
    db.commit()

def pending(db, uid, platform):
    row = db.get(Pending, (uid, platform))
    if not row:
        raise ConnectError("Nothing to select. Start the connection again.")
    try:
        return row, json.loads(box().decrypt(row.data.encode(), ttl=900))
    except Exception:
        raise ConnectError("Selection expired. Start the connection again.")

async def confirm(db, uid, platform, ext):
    row, (items, perms, expires_in, user_token) = pending(db, uid, platform)
    item = next((i for i in items if i["id"] == ext), None)
    user = db.get(User, uid)
    if not item or plan_of(user) == "FREE":
        raise ConnectError("That account can't be connected.")
    if (await get(ext, fields="id", access_token=item["token"])).get("id") != ext:
        raise ConnectError("Meta could not verify that account.")
    mine = db.query(Account).filter_by(user_id=uid)
    a = mine.filter_by(platform=platform, external_id=ext).first()
    if not a:
        if mine.count() >= PLANS[plan_of(user)][0]:
            raise ConnectError("Your plan's account limit is reached.")
        a = Account(user_id=uid, platform=platform, external_id=ext); db.add(a)
    expires = now() + timedelta(seconds=expires_in) if expires_in else None
    a.name, a.token, a.permissions = item["name"], encrypt(item["token"]), ",".join(perms)
    a.expires, a.status, a.checked = expires, "connected", now()
    db.merge(UserToken(user_id=uid, platform=platform, token=encrypt(user_token), expires=expires))
    if platform == "instagram":
        db.merge(InstagramGrant(user_id=uid, external_id=ext, business_id=item["business"],
                                config_id=item["config"]))
    db.delete(row); db.commit()
    return item["name"]
