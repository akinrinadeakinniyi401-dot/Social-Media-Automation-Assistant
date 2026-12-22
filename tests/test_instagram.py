from flow import *

def fake(path, p):
    if path == "oauth/access_token": return {"access_token": "bisutok"}
    if path == "debug_token":
        return {"data": {"is_valid": True, "app_id": "1", "scopes": ["instagram_basic", "instagram_content_publish"]}}
    if path == "me": return {"client_business_id": "77"}
    if path == "me/assigned_instagram_accounts": return {"data": [{"id": "9", "username": "ig"}]}
    return {"id": path}

def test_instagram(monkeypatch):
    calls, token = run(monkeypatch, "instagram", 100, fake, "1821014925621267")
    assert token == "bisutok"
    assert calls[0][1]["code"] == "c" and calls[0][1]["redirect_uri"] == "https://x/cb"
    assert not any("grant_type" in p or path in ("me/accounts", "me/permissions") for path, p in calls)
    with Session() as db:
        assert db.get(InstagramGrant, (100, "9")).business_id == "77"
