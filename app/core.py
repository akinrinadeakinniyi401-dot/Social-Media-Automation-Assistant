import hashlib, json, logging, secrets
from datetime import timedelta
from cryptography.fernet import Fernet, InvalidToken
from .config import env, PLANS
from .db import User, UsedState, now

def box():
    return Fernet(env("ENCRYPTION_KEY").encode())

def encrypt(s): return box().encrypt(s.encode()).decode()
def decrypt(s): return box().decrypt(s.encode()).decode()

class StateUsed(ValueError): pass

def make_state(uid, platform):
    state = encrypt(json.dumps({"u": uid, "p": platform, "n": secrets.token_hex(16)}))
    logging.info("OAuth link issued platform=%s fp=%s", platform, fingerprint(state))
    return state

def fingerprint(state):
    """Safe to log: lets a callback be matched to the link that was issued."""
    return hashlib.sha256(state.encode()).hexdigest()[:10]

def why_rejected(state):
    if not state:
        return "missing"
    try:
        box().decrypt(state.encode())
    except InvalidToken:
        return "altered or signed with another key"
    return "expired"

def use_state(db, state):
    """Valid for 10 minutes, once."""
    d = json.loads(box().decrypt(state.encode(), ttl=600))
    if db.get(UsedState, d["n"]):
        raise StateUsed()
    db.add(UsedState(nonce=d["n"])); db.commit()
    return d["u"], d["p"]

def plan_of(u):
    if u.plan != "FREE" and (not u.expires or u.expires < now()):
        return "FREE"
    return u.plan

def set_plan(u, plan, days=30):
    if plan not in PLANS or not 0 < days <= 3650:
        raise ValueError("bad plan or days")
    start = u.expires if u.plan == plan and u.expires and u.expires > now() else now()
    u.plan, u.requested = plan, ""
    u.expires = None if plan == "FREE" else start + timedelta(days=days)

def take_video(u):
    month = now().strftime("%Y-%m")
    if u.month != month:
        u.month, u.videos = month, 0
    if u.videos >= PLANS[plan_of(u)][1]:
        return False
    u.videos += 1
    return True
