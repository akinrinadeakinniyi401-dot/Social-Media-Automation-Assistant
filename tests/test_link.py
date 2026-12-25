import asyncio, subprocess, imageio_ffmpeg
from pathlib import Path
from app import link, publish, core, bot
from app.db import Base, engine, Session, User, Account, Post

Base.metadata.create_all(engine)

class Msg:
    async def answer(self, *a, **k): return self
    async def answer_video(self, *a, **k): pass
    async def edit_text(self, *a, **k): pass

def test_hosts():
    assert link.allowed("https://youtu.be/x") and link.allowed("https://www.tiktok.com/@a/video/1")
    for bad in ("http://youtube.com/x", "https://youtube.com.evil.com/x", "https://127.0.0.1/a"):
        assert not link.allowed(bad)

def test_link_to_publish_and_delete(monkeypatch):
    def fake(url, stem, progress):
        out = stem + ".mp4"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-f", "lavfi", "-i", "testsrc=d=4:s=640x360", out],
                       check=True, capture_output=True)
        return Path(out)
    monkeypatch.setattr(link, "download", fake)
    with Session() as db:
        db.add(User(id=1201, plan="FREE")); core.set_plan(db.get(User, 1201), "PRO")
        ids = []
        for p in ("facebook", "instagram"):
            a = Account(user_id=1201, platform=p, external_id="9", name=p, token=core.encrypt("t"))
            db.add(a); db.flush(); ids.append(a.id)
        db.commit()
    assert "Off" in str(bot.screen(1201, "menu")[1])
    asyncio.run(link.process(Msg(), 1201, "https://youtu.be/x"))
    with Session() as db:
        p = db.query(Post).filter_by(user_id=1201).one()
    data = {"chosen": ids}
    class State:
        async def get_data(self): return data
        async def update_data(self, **k): data.update(k)
    class Q:
        message = Msg(); from_user = type("U", (), {"id": 1201}); data = f"link:go:{p.id}"
        async def answer(self): pass
    asyncio.run(link.click(Q(), State()))
    async def upload(*a, **k): return "1"
    monkeypatch.setattr(publish, "upload", upload)
    with Session() as db:
        rows = [r.id for r in db.query(Post).filter_by(user_id=1201)]
    assert len(rows) == 2
    asyncio.run(publish.publish(rows[0])); assert Path(p.file).exists()
    asyncio.run(publish.publish(rows[1])); assert not Path(p.file).exists()

import httpx, pytest
from yt_dlp.extractor.facebook import FacebookIE, FacebookReelIE

SHARE = "https://www.facebook.com/share/r/1JXqEUGy8G/"
REEL = "https://www.facebook.com/reel/123456789"

@pytest.mark.parametrize("reply", [httpx.Response(302, headers={"location": REEL}),
    httpx.Response(302, headers={"location": "https://www.facebook.com/login/?next=" + REEL}),
    httpx.Response(200, text=f'<meta property="og:url" content="{REEL}" />')])
def test_share_link_resolves(monkeypatch, reply):
    real = httpx.AsyncClient
    monkeypatch.setattr(link.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda r: reply), **kw))
    assert asyncio.run(link.resolve(SHARE)) == REEL
    assert FacebookReelIE.suitable(REEL) and not FacebookIE.suitable(SHARE)

def test_share_link_refused(monkeypatch):
    real = httpx.AsyncClient
    bad = httpx.Response(302, headers={"location": "https://evil.example/x"})
    monkeypatch.setattr(link.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda r: bad), **kw))
    with pytest.raises(ValueError, match="full address"): asyncio.run(link.resolve(SHARE))
