import asyncio, pytest
from app import publish, posts, core
from app.db import Base, engine, Session, User, Account, Post

Base.metadata.create_all(engine)

def setup(uid, platform, tmp_path):
    f = tmp_path / "v.mp4"; f.write_bytes(b"x")
    with Session() as db:
        u = User(id=uid, plan="FREE"); db.add(u); core.set_plan(u, "PRO")
        a = Account(user_id=uid, platform=platform, external_id="9", name="n", token=core.encrypt("t"))
        db.add(a); db.commit()
    pid = posts.new_draft(uid, f)
    posts.view(uid, f"to:{pid}:{a.id}"); posts.view(uid, f"now:{pid}")
    return pid

@pytest.mark.parametrize("uid,platform", [(501, "facebook"), (502, "instagram")])
def test_publish_once(monkeypatch, tmp_path, uid, platform):
    async def call(c, method, url, *stage, **kw):
        return {"id": "55", "data": {"scopes": ["instagram_content_publish"]}, "status": {"video_status": "ready"}, "status_code": "FINISHED"}
    monkeypatch.setattr(publish, "call", call)
    pid = setup(uid, platform, tmp_path)
    assert "published" in asyncio.run(publish.publish(pid))[1]
    assert asyncio.run(publish.publish(pid)) is None
    assert posts.view(999 if False else uid, f"del:{pid}")[0] != "Deleted."

def test_failure_and_isolation(monkeypatch, tmp_path):
    async def call(*a, **k): raise RuntimeError("Meta: down")
    monkeypatch.setattr(publish, "call", call)
    pid = setup(503, "instagram", tmp_path)
    asyncio.run(publish.publish(pid))
    with Session() as db:
        assert db.get(Post, pid).status == "scheduled"  # safe to retry: nothing was made public
        db.add(User(id=504, plan="FREE")); core.set_plan(db.get(User, 504), "PRO"); db.commit()
    assert posts.view(504, f"post:{pid}")[0] == "Post not found."
    with pytest.raises(ValueError): posts.to_utc("2020-01-01 10:00")
    publish.backup()
