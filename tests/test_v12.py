import asyncio
from datetime import timedelta
from app import bot, core, publish, posts, discover
from app.db import Base, engine, Session, User, now

Base.metadata.create_all(engine)

class Msg:
    text = None  # like the finished-video message
    def __init__(self): self.sent = []
    async def edit_text(self, *a, **k): raise AssertionError("cannot edit a video message")
    async def answer(self, text, **k): self.sent.append(text)

class State:
    async def clear(self): pass

def press(uid, data):
    class Q:
        message = Msg(); notice = None
        from_user = type("U", (), {"id": uid})
        async def answer(self, text=None, **k): Q.notice = text
    Q.data = data
    asyncio.run(bot.click(Q(), State()))
    return Q.message.sent, Q.notice

def user(uid):
    with Session() as db:
        db.add(User(id=uid, plan="FREE")); core.set_plan(db.get(User, uid), "PRO"); db.commit()

def test_video_message_buttons():
    user(1001); user(1002)
    pid = posts.new_draft(1001, "/x/a_out.mp4")
    assert f"Video post #{pid}" in press(1001, f"post:{pid}")[0][0]
    assert "Naija Pulse" in press(1001, "menu")[0][0]
    assert "not found" in press(1002, f"post:{pid}")[0][0]

def test_subscription_rules():
    user(1003)
    assert "already have PRO" in press(1003, "req:BUSINESS")[1]
    with Session() as db: before = db.get(User, 1003).expires
    assert bot.admin_act(["set", "1003", "PRO"]) is None
    with Session() as db:
        u = db.get(User, 1003); assert u.expires == before
        u.expires = now() - timedelta(minutes=1); db.commit()
    assert 1003 in publish.expire() and 1003 not in publish.expire()

def test_trending_ranks_by_outlets():
    items = [{"title": "Minor local story", "domain": "a.com", "seen": "2"},
             {"title": "Davido and Burna Boy clash in Lagos", "domain": "b.com", "seen": "1"},
             {"title": "Davido, Burna Boy clash in Lagos", "domain": "c.com", "seen": "1"}]
    assert discover.cluster(items)[0]["outlets"] == 2
