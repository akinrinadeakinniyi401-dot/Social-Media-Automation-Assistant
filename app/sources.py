import re
from urllib.parse import urlparse
from .config import env
from .db import Session, Article, Source

NAMES = {"bbc": "BBC News", "skysports": "Sky Sports", "punchng": "Punch", "vanguardngr": "Vanguard",
         "premiumtimesng": "Premium Times", "guardian": "The Guardian", "dailypost": "Daily Post"}

def publisher(link):
    u = urlparse(link)
    host = (u.hostname or "").split(".")
    for key, name in NAMES.items():
        if any(key in part for part in host):
            return "BBC Sport" if key == "bbc" and "/sport" in u.path else name
    return next((p for p in host if p not in ("www", "feeds", "m")), "").title()

def clean(caption):
    """No external links in anything published. WEBSITE_URL (your own blog) is added if set."""
    text = re.sub(r"Source:\s*(https?://\S+)", lambda m: "Source: " + publisher(m[1]), caption)
    if not env("SHOW_SOURCE"): text = re.sub(r"(?m)^Source:.*$\n?", "", text)
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"(https?://|www\.)\S+", "", text)).strip()
    site = env("WEBSITE_URL")
    return f"{text[:2199 - len(site)]}\n{site}" if site else text[:2200]

def source_url(uid, aid):
    with Session() as db:
        a = db.query(Article).filter_by(id=aid, user_id=uid).first()
        if not a: return ""
        row = db.get(Source, aid)
        if row: return row.url
        old = re.search(r"Source: (https?://\S+)", a.caption)  # articles saved before this version
        return old[1] if old else ""

def delete_article(uid, aid):
    with Session() as db:
        if not db.query(Article).filter_by(id=aid, user_id=uid).delete(): return False
        db.query(Source).filter_by(article_id=aid).delete()
        db.commit()
        return True
