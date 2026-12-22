import asyncio, json, time
from urllib.parse import urlparse, parse_qs
import pytest
from fastapi.testclient import TestClient
from app import core, meta, main
from app.db import Base, engine, Session, User, Account, InstagramGrant

Base.metadata.create_all(engine)

class Bot:
    async def send_message(self, *a, **k): pass

def run(monkeypatch, platform, uid, fake, cid):
    calls = []
    async def get(path, **p):
        calls.append((path, p))
        return fake(path, p)
    monkeypatch.setattr(meta, "get", get)
    main.app.state.bot = Bot()
    client = TestClient(main.app)
    with Session() as db:
        u = User(id=uid, plan="FREE"); db.add(u); core.set_plan(u, "PRO"); db.commit()
    state = core.make_state(uid, platform)
    q = parse_qs(urlparse(meta.login_url(state, platform)).query)
    assert q["config_id"] == [cid] and q["response_type"] == ["code"]
    url = f"/oauth/meta/callback?code=c&state={state}"
    assert client.get(url).status_code == 200
    first = len(calls)
    assert "already used" in client.get(url).text and len(calls) == first
    with Session() as db:
        assert not db.query(Account).filter_by(user_id=uid).count()
        with pytest.raises(meta.ConnectError):
            asyncio.run(meta.confirm(db, uid + 1, platform, "9"))
        asyncio.run(meta.confirm(db, uid, platform, "9"))
        a = db.query(Account).filter_by(user_id=uid).one()
        assert a.platform == platform and "tok" not in a.token
        token = core.decrypt(a.token)
    old = core.box().encrypt_at_time(json.dumps({"u": uid, "p": platform, "n": "z"}).encode(),
                                     int(time.time()) - 700).decode()
    for bad in ("code=c&state=bad", f"code=c&state={old}",
                f"error=access_denied&state={core.make_state(uid, platform)}"):
        assert client.get("/oauth/meta/callback?" + bad).status_code == 400
    return calls, token
