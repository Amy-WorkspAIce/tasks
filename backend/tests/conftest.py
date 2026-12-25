import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

AUTH = {"Authorization": "Bearer test-key"}
TEST_DOMAINS = (".example", ".test", ".bad", ".invalid")


@pytest.fixture(autouse=True)
def test_names_look_public(monkeypatch):
    """Made-up hosts in tests (ntfy.example) resolve to a public address for the safe fetch,
    so tests never need real DNS; other names resolve as usual."""
    import asyncio.base_events

    real = asyncio.base_events.BaseEventLoop.getaddrinfo

    async def resolve(self, host, port, *args, **kwargs):
        if isinstance(host, str) and host.rstrip(".").endswith(TEST_DOMAINS):
            return [(2, 1, 6, "", ("93.184.215.14", port or 0))]
        return await real(self, host, port, *args, **kwargs)

    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", resolve)


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "no-static")
    with TestClient(create_app(settings)) as c:
        yield c


class Mcp:
    """Calls the app's MCP endpoint the way the AI Platform does."""

    def __init__(self, client: TestClient):
        self.client = client
        self.next_id = 0

    def rpc(self, method: str, params: dict | None = None, headers: dict | None = None):
        self.next_id += 1
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        return self.client.post("/mcp", json=body, headers={**AUTH, **(headers or {})})

    def call(self, tool: str, **arguments) -> tuple[str, bool]:
        """A tool's text, and whether it reported an error."""
        resp = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        return result["content"][0]["text"], result["isError"]


@pytest.fixture
def mcp(client):
    return Mcp(client)


def dumps(value) -> str:
    return json.dumps(value)
