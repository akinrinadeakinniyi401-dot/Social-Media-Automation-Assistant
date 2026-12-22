from flow import *

def fake(path, p):
    if path == "oauth/access_token":
        return {"access_token": "longtok" if "grant_type" in p else "shorttok", "expires_in": 100}
    if path == "debug_token": return {"data": {"type": "USER", "granular_scopes": []}}
    if path == "me/permissions":
        return {"data": [{"permission": x, "status": "granted"} for x in meta.REQUIRED["facebook"]]}
    if path == "me/accounts": return {"data": [{"id": "9", "name": "Page", "access_token": "pagetok"}]}
    return {"id": path}

def test_facebook(monkeypatch):
    calls, token = run(monkeypatch, "facebook", 200, fake, "555")
    assert token == "pagetok" and calls[1][1]["grant_type"] == "fb_exchange_token"
    assert not any(path.startswith("me/assigned") for path, p in calls)

def portfolio(path, p):
    if path == "debug_token":
        return {"data": {"type": "USER", "granular_scopes": [{"scope": "pages_show_list", "target_ids": ["9"]}]}}
    if path == "me/accounts": return {"data": []}
    if path == "9": return {"id": "9", "name": "Page", "access_token": "pagetok"}
    return fake(path, p)

def test_selected_page_missing_from_me_accounts(monkeypatch):
    calls, token = run(monkeypatch, "facebook", 300, portfolio, "555")
    assert token == "pagetok"

def test_no_pages_saves_nothing(monkeypatch):
    async def get(path, **p):
        return {"data": []} if path in ("me/accounts", "debug_token") else fake(path, p)
    monkeypatch.setattr(meta, "get", get)
    main.app.state.bot = Bot()
    state = core.make_state(400, "facebook")
    assert TestClient(main.app).get(f"/oauth/meta/callback?code=c&state={state}").status_code == 400
    with Session() as db:
        assert not db.query(Account).filter_by(user_id=400).count()

def test_rejection_reasons():
    s = core.make_state(1, "facebook")
    assert core.why_rejected("") == "missing"
    assert core.why_rejected(s[:-5]).startswith("altered")
