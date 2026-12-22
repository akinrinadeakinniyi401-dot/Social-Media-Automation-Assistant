import asyncio, subprocess, imageio_ffmpeg, pytest
from PIL import Image
from app import media, web, posts, publish, content, core
from app.db import Base, engine, Session, User, Account

Base.metadata.create_all(engine)

@pytest.mark.parametrize("uid,platform,name", [(701, "facebook", ""), (702, "facebook", "a.jpg"),
                                               (703, "instagram", "a.jpg"), (704, "instagram", "")])
def test_post_types(monkeypatch, tmp_path, uid, platform, name):
    urls = []
    async def call(c, method, url, *stage, **kw):
        urls.append(url); return {"id": "1", "status_code": "FINISHED", "data": {"scopes": ["instagram_content_publish"]}}
    monkeypatch.setattr(publish, "call", call)
    f = tmp_path / name if name else ""
    if name: Image.new("RGB", (900, 300)).save(f)
    with Session() as db:
        u = User(id=uid, plan="FREE"); db.add(u); core.set_plan(u, "PRO")
        a = Account(user_id=uid, platform=platform, external_id="9", name="n", token=core.encrypt("t"))
        db.add(a); db.commit()
    pid = posts.new_draft(uid, f, "saved caption")
    posts.view(uid, f"to:{pid}:{a.id}"); posts.view(uid, f"now:{pid}")
    result = asyncio.run(publish.publish(pid))
    if platform == "instagram" and not name:
        assert result is None and not urls  # text is never sent to Instagram
    else:
        assert "published" in result[1]
        assert urls[-1].endswith(("/feed", "/photos", "/media_publish"))

def test_bad_videos(tmp_path):
    short, junk = tmp_path / "s.mp4", tmp_path / "j.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-f", "lavfi", "-i", "testsrc=d=0.22", str(short)],
                   check=True, capture_output=True)
    junk.write_bytes(b"nope")
    for path in (short, junk):
        with pytest.raises(ValueError): asyncio.run(media.probe(path))

def test_images_and_tags(monkeypatch, tmp_path):
    assert web.parse_article('<meta property="og:image" content="/i.jpg">', "https://a.com/x")[1] == "https://a.com/i.jpg"
    async def art(link): return "", "https://a.com/broken.jpg"
    async def broken(url, limit=0): raise ValueError("404")
    monkeypatch.setattr(web, "article", art)
    real = web.safe_get
    monkeypatch.setattr(web, "safe_get", broken)
    assert not asyncio.run(web.news_image("https://a.com", tmp_path / "x.jpg"))
    with pytest.raises(ValueError): asyncio.run(real("http://127.0.0.1/"))
    a = content.hashtags({"hashtags": "", "headline": "Arsenal sign striker"})
    assert "#Arsenal" in a and a != content.hashtags({"hashtags": "", "headline": "Davido releases album"})
