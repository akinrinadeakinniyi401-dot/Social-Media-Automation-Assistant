import asyncio, httpx, pytest
from datetime import datetime
from app import discover, content, auto, core, publish
from app.db import Base, engine, Session, User, Account, Post

Base.metadata.create_all(engine)
OK = {"articles": [{"title": "Story", "url": "https://a.com/1", "domain": "a.com"}]}

@pytest.mark.parametrize("reply,count", [(httpx.Response(429, text="Please limit requests"), 0),
    (httpx.Response(200, text="Your query was too short"), 0), (httpx.Response(200, json=OK), 1)])
def test_gdelt_replies(monkeypatch, reply, count):
    real = httpx.AsyncClient
    monkeypatch.setattr(discover.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda r: reply), **kw))
    async def nosleep(_): pass
    monkeypatch.setattr(discover.asyncio, "sleep", nosleep)
    discover.cache.clear()
    assert len(asyncio.run(discover.gdelt("tech"))) == count

@pytest.mark.parametrize("category", content.CATEGORIES)
def test_category_survives_provider_failure(monkeypatch, category):
    async def bad(key): raise ValueError
    async def rss(urls): return [{"title": "T", "link": "https://a.com/x", "summary": "s"}]
    monkeypatch.setattr(discover, "gdelt", bad); monkeypatch.setattr(discover, "headlines", rss)
    assert asyncio.run(discover.discover(category))[0]["title"] == "T"

class Bot:
    async def send_message(self, *a, **k): pass

@pytest.mark.parametrize("uid,approve,outlets,status", [(1101, True, 3, "draft"), (1102, False, 2, "scheduled"),
                                                        (1103, False, 1, "draft")])
def test_auto(monkeypatch, uid, approve, outlets, status):
    async def found(c): return [{"title": "Big story", "link": "https://a.com", "summary": "s", "outlets": outlets}]
    async def art(link): return "text", ""
    async def write(*a): return 1, {"headline": "Big story", "caption": "cap"}
    for name, fn in (("discover", found), ("article", art), ("write", write)):
        monkeypatch.setattr(auto, name, fn)
    with Session() as db:
        db.add(User(id=uid, plan="FREE")); db.commit()
    assert "PRO" in auto.change(uid, "on")[0]
    with Session() as db:
        core.set_plan(db.get(User, uid), "PRO")
        a = Account(user_id=uid, platform="facebook", external_id="9", name="n", token="x"); db.add(a); db.commit()
    auto.change(uid, "on"); auto.change(uid, "acc", str(a.id)); auto.change(uid, "cat", "tech")
    if not approve: auto.change(uid, "mode")
    for _ in range(2):  # a restart within the same slot must not repeat it
        asyncio.run(auto.run_user(Bot(), uid, datetime(2026, 12, 23, 9, 5)))
    with Session() as db:
        rows = db.query(Post).filter_by(user_id=uid).all()
        assert [p.status for p in rows] == [status] and rows[0].file.endswith(".jpg")
