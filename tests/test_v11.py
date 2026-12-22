import asyncio, subprocess, imageio_ffmpeg, pytest
from app import media, posts, publish, core
from app.db import Base, engine, Session, User, Account

Base.metadata.create_all(engine)
ARTICLE = "Headline\n\nFull body of the article.\n\nSource: BBC Sport\n\n#Football"

def clip(path, *extra):
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-f", "lavfi", "-i", "testsrc=d=8:s=1280x720",
                    *extra, str(path)], check=True, capture_output=True)

def test_render_trim_crop_timeout(tmp_path, monkeypatch):
    src, logo, out = tmp_path / "a.mp4", tmp_path / "l.png", tmp_path / "o.mp4"
    clip(src); media.watermark("A long brand name here", logo)
    seen = []
    async def report(t): seen.append(t)
    asyncio.run(media.render(src, logo, out, 1, 5, True, report))
    assert seen and 3.8 < asyncio.run(media.probe(out)) < 4.3
    monkeypatch.setenv("RENDER_TIMEOUT", "0.01")
    with pytest.raises(ValueError, match="timed out"): asyncio.run(media.render(src, logo, out))
    monkeypatch.setenv("RENDER_TIMEOUT", "60")
    (tmp_path / "bad.mp4").write_bytes(b"x")
    with pytest.raises(ValueError, match="could not edit"):
        asyncio.run(media.render(tmp_path / "bad.mp4", logo, out))

def test_instagram_text_then_media_keeps_caption(monkeypatch, tmp_path):
    sent = []
    async def call(c, method, url, *stage, **kw):
        sent.append(kw.get("data"))
        return {"id": "1", "status_code": "FINISHED", "data": {"scopes": ["instagram_content_publish"]}}
    monkeypatch.setattr(publish, "call", call)
    with Session() as db:
        db.add(User(id=901, plan="FREE")); core.set_plan(db.get(User, 901), "PRO")
        a = Account(user_id=901, platform="instagram", external_id="9", name="ig", token=core.encrypt("t"))
        db.add(a); db.commit()
    pid = posts.new_draft(901, "", ARTICLE)
    assert any(d == f"to:{pid}:{a.id}" for row in posts.view(901, f"post:{pid}")[1] for _, d in row)
    assert "Add an image or video" in posts.view(901, f"to:{pid}:{a.id}")[0]
    f = tmp_path / "p.jpg"; f.write_bytes(b"x")
    assert posts.attach(901, pid, f) == pid
    preview = posts.view(901, f"post:{pid}")[0]
    assert ARTICLE in preview and "To: instagram" in preview
    posts.view(901, f"now:{pid}")
    assert "published" in asyncio.run(publish.publish(pid))[1]
    assert any(d and d.get("caption") == ARTICLE for d in sent)
