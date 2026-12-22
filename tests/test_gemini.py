import asyncio, httpx, pytest
from app import content

def run(monkeypatch, handler):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    real = httpx.AsyncClient
    monkeypatch.setattr(content.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    async def nosleep(_): pass
    monkeypatch.setattr(content.asyncio, "sleep", nosleep)
    return asyncio.run(content.request("p"))

def test_503_falls_back(monkeypatch):
    seen = []
    def handler(r):
        seen.append(r.url.path)
        if "3.8-flash" in r.url.path:
            return httpx.Response(503, json={"error": {"status": "UNAVAILABLE", "message": "busy"}})
        return httpx.Response(200, json={"ok": 1})
    assert run(monkeypatch, handler) == {"ok": 1}
    assert len(seen) == 3

@pytest.mark.parametrize("status,calls,text", [(503, 6, "busy"), (403, 1, "setup")])
def test_failures(monkeypatch, status, calls, text):
    seen = []
    def handler(r):
        seen.append(1); return httpx.Response(status, json={"error": {}})
    with pytest.raises(RuntimeError, match=text):
        run(monkeypatch, handler)
    assert len(seen) == calls
