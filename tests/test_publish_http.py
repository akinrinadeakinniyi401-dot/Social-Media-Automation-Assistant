import asyncio, httpx, pytest
from app import publish, sources, content, core
from app.db import Base, engine, Session, User, Article

Base.metadata.create_all(engine)

def meta(seen, fail=False):
    def handler(r):
        seen.append(r)
        path, q = r.url.path, r.url.params
        if fail and path.endswith("/media"):
            return httpx.Response(400, json={"error": {"code": 9004, "message": "bad media"}})
        if path.endswith("debug_token"):
            return httpx.Response(200, json={"data": {"scopes": ["instagram_content_publish"]}})
        if r.method == "GET":  # like Graph: the field is returned only when asked for
            extra = {"status_code": "FINISHED", "status": {"video_status": "ready"}}
            return httpx.Response(200, json={"id": "5", **{k: v for k, v in extra.items() if k == q.get("fields")}})
        return httpx.Response(200, json={"id": "5"})
    return httpx.MockTransport(handler)

def go(platform, path, seen, **kw):
    async def run():
        async with httpx.AsyncClient(transport=meta(seen, **kw)) as c:
            return await publish.upload(c, platform, "9", "tok", path, "hi", lambda: None)
    return asyncio.run(run())

@pytest.mark.parametrize("platform,name,last", [("facebook", "", "/feed"), ("facebook", "a.jpg", "/photos"),
    ("facebook", "a.mp4", "/videos"), ("instagram", "a.jpg", "/media_publish"),
    ("instagram", "a.mp4", "/media_publish")])
def test_flows(tmp_path, platform, name, last):
    path, seen = "", []
    if name:
        (tmp_path / name).write_bytes(b"x"); path = str(tmp_path / name)
    assert go(platform, path, seen) == "5"
    assert [r.url.path for r in seen if r.method == "POST"][-1].endswith(last)

def test_errors(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    with pytest.raises(PermissionError, match="image or video"): go("instagram", "", [])
    with pytest.raises(publish.MetaError, match="9004"): go("instagram", str(tmp_path / "a.jpg"), [], fail=True)

def test_links_and_delete():
    assert sources.clean("x\n\nSource: https://www.bbc.com/sport/a1") == "x\n\nSource: BBC Sport"
    with Session() as db:
        db.add(User(id=801, plan="FREE")); a = Article(user_id=801, headline="h", body="b", caption="c")
        db.add(a); db.commit()
    assert not sources.delete_article(802, a.id)
    assert sources.delete_article(801, a.id)
