import asyncio, pytest
from app import content, core
from app.db import Base, engine, Session, User

Base.metadata.create_all(engine)
D = {"headline": "Eagles win in Uyo", "body": "The national team won the match on Tuesday evening in Uyo.",
     "caption": "c", "hashtags": "#a", "thumbnail": "t"}

def test_unique_and_paid(monkeypatch):
    async def fake(prompt): return dict(D)
    monkeypatch.setattr(content, "gemini", fake)
    with Session() as db:
        db.add_all([User(id=601, plan="FREE"), User(id=602, plan="FREE")])
        core.set_plan(db.get(User, 601), "PRO"); db.commit()
    with pytest.raises(RuntimeError, match="paid"): asyncio.run(content.write(602, "x"))
    assert asyncio.run(content.write(601, "x", "https://s"))[1]["caption"].count("https://s") == 1
    with pytest.raises(RuntimeError, match="original"): asyncio.run(content.write(601, "x"))

def test_rss():
    xml = b"<rss><channel><item><title>T</title><link>https://a</link></item></channel></rss>"
    assert content.parse_rss(xml)[0]["title"] == "T"
    assert content.parse_rss(b"<!DOCTYPE x>" + xml) == []
