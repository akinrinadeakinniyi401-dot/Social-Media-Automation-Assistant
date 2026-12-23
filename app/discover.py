import asyncio, json, logging, time
from datetime import timedelta, timezone
from difflib import SequenceMatcher
from urllib.parse import urlparse
import httpx
from .config import env
from .content import headlines, norm
from .db import Session, Feed, now

log = logging.getLogger(__name__)
QUERIES = {"nigeria": "sourcecountry:nigeria", "politics": "(tinubu OR senate OR election) sourcecountry:nigeria",
    "football": '(football OR "premier league" OR "super eagles")',
    "entertainment": "(nollywood OR afrobeats OR movie) sourcecountry:nigeria",
    "celebrity": '(davido OR "burna boy" OR wizkid OR celebrity) sourcecountry:nigeria',
    "world": "(election OR conflict OR summit)", "tech": '(technology OR smartphone OR "artificial intelligence")',
    "business": "(economy OR naira OR markets)",
    "trending": "(viral OR clash OR controversy OR breaking) sourcecountry:nigeria"}
BBC = "https://feeds.bbci.co.uk/"
NG = ["https://punchng.com/feed/", "https://www.vanguardngr.com/feed/", "https://dailypost.ng/feed/"]
BELLA, NJO = "https://www.bellanaija.com/feed/", "https://notjustok.com/feed/"
DEFAULTS = {"nigeria": NG, "politics": ["https://www.premiumtimesng.com/feed", "https://guardian.ng/category/politics/feed/"],
    "football": [BBC + "sport/football/rss.xml", "https://www.skysports.com/rss/12040"],
    "entertainment": [BELLA, NJO, BBC + "news/entertainment_and_arts/rss.xml"],
    "celebrity": [BELLA, NJO, "https://dailypost.ng/entertainment-news/feed/"],
    "world": [BBC + "news/world/rss.xml", "https://www.aljazeera.com/xml/rss/all.xml"],
    "tech": [BBC + "news/technology/rss.xml", "https://techpoint.africa/feed/"],
    "business": [BBC + "news/business/rss.xml", "https://nairametrics.com/feed/"]}
cache, lock, last = {}, asyncio.Lock(), [0.0]

async def gdelt(key):
    if key in cache and time.monotonic() - cache[key][0] < 900: return cache[key][1]
    params = {"query": QUERIES[key] + " sourcelang:english", "mode": "ArtList", "format": "json",
              "timespan": "1d", "maxrecords": 75, "sort": "datedesc"}
    async with lock:
        for attempt in (1, 2):
            await asyncio.sleep(max(0, 6 * attempt - (time.monotonic() - last[0])))
            try:
                async with httpx.AsyncClient(timeout=20) as c:
                    r = await c.get("https://api.gdeltproject.org/api/v2/doc/doc", params=params)
                last[0] = time.monotonic()
                data = json.loads(r.text, strict=False) if r.status_code == 200 else None
                if isinstance(data, dict): break
            except (httpx.HTTPError, ValueError) as e:
                last[0] = time.monotonic()
                data = None
                if not isinstance(e, ValueError):
                    log.warning("Provider B %s attempt=%d %s", key, attempt, type(e).__name__); continue
            log.warning("Provider B %s attempt=%d http=%s type=%s body=%r", key, attempt, r.status_code,
                        r.headers.get("content-type"), r.text[:200])
        else:
            return cache.get(key, (0, []))[1]
    items = [{"title": a["title"], "link": a["url"], "summary": "", "domain": a.get("domain", ""),
              "seen": a.get("seendate", "")} for a in data.get("articles", [])
             if isinstance(a, dict) and a.get("title") and str(a.get("url", "")).startswith("http")]
    cache[key] = (time.monotonic(), items)
    return items

def cluster(items):
    """Group matching headlines; rank by number of independent outlets, then recency."""
    groups = []
    for x in items:
        g = next((g for g in groups
                  if SequenceMatcher(None, norm(g[0]["title"]), norm(x["title"])).ratio() > 0.6), None)
        if g: g.append(x)
        else: groups.append([x])
    out = [dict(g[0], outlets=len({x.get("domain") or urlparse(x.get("link", "")).hostname for x in g}),
                seen=max(x.get("seen", "") for x in g)) for g in groups]
    return sorted(out, key=lambda x: (x["outlets"], x["seen"]), reverse=True)

async def collect(keys, query):
    with Session() as db:
        urls = [f.url for f in db.query(Feed).filter(Feed.category.in_(keys))]
    urls += [u for k in keys for u in DEFAULTS[k]]
    results = await asyncio.gather(headlines(list(dict.fromkeys(urls))), gdelt(query), return_exceptions=True)
    items = []
    for r in results:
        if isinstance(r, Exception): log.warning("A news provider failed: %s", type(r).__name__)
        else: items += r
    return cluster(items)

async def discover(category): return (await collect([category], category))[:8]

async def trending(): return (await collect(["celebrity", "football", "nigeria", "world"], "trending"))[:8]

async def videos():
    """Real video metadata; nothing is downloaded."""
    if not env("YOUTUBE_API_KEY"): return None
    since = (now() - timedelta(days=2)).replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get("https://www.googleapis.com/youtube/v3/search", headers={"X-Goog-Api-Key": env("YOUTUBE_API_KEY")},
                params={"part": "snippet", "type": "video", "order": "viewCount", "regionCode": "NG",
                        "q": "Nigeria celebrity|football|viral", "publishedAfter": since, "maxResults": 5})
        r.raise_for_status()
        return [{"title": v["snippet"]["title"], "creator": v["snippet"]["channelTitle"],
                 "date": v["snippet"]["publishedAt"][:10],
                 "link": "https://www.youtube.com/watch?v=" + v["id"]["videoId"]} for v in r.json()["items"]]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("Video search failed: %s", type(e).__name__)
        return []
