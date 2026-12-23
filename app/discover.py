import asyncio, logging, time
from difflib import SequenceMatcher
import httpx
from .content import headlines, norm
from .db import Session, Feed

log = logging.getLogger(__name__)
QUERIES = {"nigeria": "sourcecountry:nigeria", "football": '(football OR "premier league" OR "super eagles")',
    "entertainment": "(nollywood OR afrobeats OR movie) sourcecountry:nigeria",
    "celebrity": '(davido OR "burna boy" OR wizkid OR celebrity) sourcecountry:nigeria',
    "world": "(election OR conflict OR summit)", "tech": '(technology OR smartphone OR "artificial intelligence")',
    "business": "(economy OR naira OR markets)",
    "trending": "(viral OR clash OR controversy OR breaking) sourcecountry:nigeria"}
cache, lock, last = {}, asyncio.Lock(), [0.0]

async def gdelt(key):
    if key in cache and time.monotonic() - cache[key][0] < 900: return cache[key][1]
    async with lock:  # GDELT allows one request every 5 seconds
        await asyncio.sleep(max(0, 5.5 - (time.monotonic() - last[0])))
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.get("https://api.gdeltproject.org/api/v2/doc/doc", params={
                    "query": QUERIES[key] + " sourcelang:english", "mode": "ArtList", "format": "json",
                    "timespan": "1d", "maxrecords": 100, "sort": "datedesc"})
            rows = r.json().get("articles", [])
        except (httpx.HTTPError, ValueError) as e:
            log.warning("GDELT %s failed: %s", key, type(e).__name__)
            return cache.get(key, (0, []))[1]
        finally:
            last[0] = time.monotonic()
    items = [{"title": a["title"], "link": a["url"], "summary": "", "domain": a.get("domain", ""),
              "seen": a.get("seendate", "")} for a in rows if a.get("title") and a.get("url", "").startswith("http")]
    log.info("GDELT %s returned %d articles", key, len(items))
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
    out = [dict(g[0], outlets=len({x.get("domain") for x in g}), seen=max(x.get("seen", "") for x in g))
           for g in groups]
    return sorted(out, key=lambda x: (x["outlets"], x["seen"]), reverse=True)

async def discover(category):
    with Session() as db:
        urls = [f.url for f in db.query(Feed).filter_by(category=category)]
    mine = await headlines(urls)
    return (mine[:4] + cluster(await gdelt(category)))[:8]

async def trending():
    return cluster(await gdelt("trending"))[:8]
