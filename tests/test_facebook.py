from flow import *

def fake(path, p):
    if path == "oauth/access_token":
        return {"access_token": "longtok" if "grant_type" in p else "shorttok", "expires_in": 100}
    if path == "me/permissions":
        return {"data": [{"permission": x, "status": "granted"} for x in meta.REQUIRED["facebook"]]}
    if path == "me/accounts": return {"data": [{"id": "9", "name": "Page", "access_token": "pagetok"}]}
    return {"id": path}

def test_facebook(monkeypatch):
    calls, token = run(monkeypatch, "facebook", 200, fake, "555")
    assert token == "pagetok" and calls[1][1]["grant_type"] == "fb_exchange_token"
    assert not any(path.startswith("me/assigned") for path, p in calls)
