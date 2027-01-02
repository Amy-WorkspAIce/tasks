"""Capture from anywhere: shares, the bookmarklet, dictation and brain dumps (AMY-107)."""

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH


def test_shared_links_and_text_land_in_the_inbox(client):
    c = client
    r = c.post(
        "/api/capture", headers=AUTH, json={"title": "A good read", "url": "https://ex.com/a"}
    )
    assert r.status_code == 201
    t = r.json()
    assert t["project_key"] == "ME" and t["title"] == "A good read"
    assert t["links"][0]["url"] == "https://ex.com/a"
    t = c.post("/api/capture", headers=AUTH, json={"text": "Buy filters\nthe 20x25 ones"}).json()
    assert t["title"] == "Buy filters" and "20x25" in t["description"]
    t = c.post("/api/capture", headers=AUTH, json={"text": "https://ex.com/b"}).json()
    assert t["title"] == "https://ex.com/b" and t["links"][0]["url"] == "https://ex.com/b"
    assert c.post("/api/capture", headers=AUTH, json={}).status_code == 400


def test_brain_dump_and_dictation_go_through_the_ai_platform(tmp_path):
    seen: list[httpx.Request] = []

    def ai(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/audio/transcriptions":
            return httpx.Response(200, json={"text": " call the vet friday "})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        if request.url.path == "/v1/purposes":
            return httpx.Response(404, json={"detail": "Not Found"})
        body = (
            '[{"title": "Call the vet", "due": "2027-01-08", "project": "ME"},'
            ' {"title": "Fix bike", "project": "NOPE", "priority": "high"}]'
        )
        return httpx.Response(200, text="data: " + __import__("json").dumps(
            {"choices": [{"delta": {"content": body}}]}) + "\n\ndata: [DONE]\n\n",
            headers={"content-type": "text/event-stream"})  # fmt: skip

    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x",
                        ai_url="http://ai", ai_key="k")  # fmt: skip
    app = create_app(settings, http=httpx.AsyncClient(transport=httpx.MockTransport(ai)))
    with TestClient(app) as c:
        r = c.post("/api/transcribe", headers=AUTH,
                   files={"file": ("a.webm", b"\x00" * 10, "audio/webm")})  # fmt: skip
        assert r.status_code == 200 and r.json() == {"text": "call the vet friday"}
        r = c.post("/api/ai/brain-dump", headers=AUTH, json={"text": "vet, bike..."})
        assert r.status_code == 200, r.text
        got = r.json()["tasks"]
        assert got[0] == {"title": "Call the vet", "due": "2027-01-08", "project": "ME"}
        assert got[1] == {"title": "Fix bike", "priority": "high"}
