"""
Tests for a NorthMCPServer mounted under a sub-path of a parent app.

Starlette's ``Mount`` keeps the full path in ``scope["path"]`` and puts the
prefix in ``scope["root_path"]``, so the auth middleware must match protected
paths relative to the mount.
"""

import jwt
import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from starlette.applications import Starlette
from starlette.routing import Mount

from north_mcp_python_sdk import NorthMCPServer
from north_mcp_python_sdk.auth import NorthAuthBackend, _route_path

PREFIX = "/sharepoint/one"
ISSUER = "https://example.okta.com"

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def create_server(trusted_issuers: list[str] | None = None) -> NorthMCPServer:
    server = NorthMCPServer("Mounted", trusted_issuers=trusted_issuers)

    @server.tool()
    def echo(message: str) -> str:
        return message

    return server


def mount(server: NorthMCPServer, transport: str = "streamable-http"):
    child = server.http_app(transport=transport)
    return Starlette(
        routes=[Mount(PREFIX, app=child)],
        lifespan=child.lifespan,
    )


@pytest_asyncio.fixture
async def make_client():
    managers: list[LifespanManager] = []
    clients: list[httpx.AsyncClient] = []

    async def _make(app) -> httpx.AsyncClient:
        manager = LifespanManager(app)
        await manager.__aenter__()
        managers.append(manager)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app),
            base_url="http://test",
        )
        clients.append(client)
        return client

    yield _make

    for client in clients:
        await client.aclose()
    for manager in reversed(managers):
        await manager.__aexit__(None, None, None)


def x_north_headers(issuer: str = ISSUER) -> dict[str, str]:
    token = jwt.encode(
        payload={"email": "test@company.com", "iss": issuer},
        key="does-not-matter",
        headers={"kid": "test-key-id"},
    )
    return {"X-North-ID-Token": token}


@pytest.mark.parametrize(
    ("path", "root_path", "expected"),
    [
        ("/mcp", "", "/mcp"),
        ("/prefix/mcp", "/prefix", "/mcp"),
        ("/prefix/mcp/", "/prefix", "/mcp/"),
        ("/prefix", "/prefix", "/"),
        ("/prefix/mcpx", "/prefix", "/mcpx"),
        # Path not under root_path (e.g. a proxy already stripped it).
        ("/mcp", "/prefix", "/mcp"),
        # A sibling path that merely shares the prefix's characters.
        ("/prefixmcp", "/prefix", "/prefixmcp"),
    ],
)
def test_route_path(path: str, root_path: str, expected: str):
    assert _route_path({"path": path, "root_path": root_path}) == expected


@pytest.mark.asyncio
async def test_mounted_without_issuers_allows_anonymous_mcp(make_client):
    client = await make_client(mount(create_server()))

    response = await client.post(
        f"{PREFIX}/mcp", json=INITIALIZE, headers=MCP_HEADERS
    )
    assert response.status_code == 200, response.text
    session_id = response.headers["mcp-session-id"]

    headers = {**MCP_HEADERS, "mcp-session-id": session_id}
    await client.post(
        f"{PREFIX}/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=headers,
    )
    response = await client.post(
        f"{PREFIX}/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"message": "hi"}},
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert "hi" in response.text


@pytest.mark.asyncio
async def test_mounted_without_issuers_parses_x_north_headers(make_client):
    client = await make_client(mount(create_server()))

    response = await client.post(
        f"{PREFIX}/mcp",
        json=INITIALIZE,
        headers={**MCP_HEADERS, **x_north_headers()},
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_mounted_with_issuers_rejects_missing_token(make_client):
    client = await make_client(mount(create_server([ISSUER])))

    response = await client.post(
        f"{PREFIX}/mcp", json=INITIALIZE, headers=MCP_HEADERS
    )
    assert response.status_code == 401
    assert response.json() == {"error": "invalid authorization header"}


@pytest.mark.asyncio
async def test_mounted_with_issuers_rejects_untrusted_token(make_client):
    client = await make_client(mount(create_server([ISSUER])))

    response = await client.post(
        f"{PREFIX}/mcp",
        json=INITIALIZE,
        headers={
            **MCP_HEADERS,
            **x_north_headers("https://untrusted.example.com"),
        },
    )
    assert response.status_code == 401
    assert response.json() == {
        "error": "Untrusted issuer: https://untrusted.example.com"
    }


@pytest.mark.asyncio
async def test_mounted_with_issuers_accepts_verified_token(
    make_client, monkeypatch
):
    monkeypatch.setattr(
        NorthAuthBackend,
        "_verify_token_signature",
        lambda self, raw_token, decoded_token: None,
    )
    client = await make_client(mount(create_server([ISSUER])))

    response = await client.post(
        f"{PREFIX}/mcp",
        json=INITIALIZE,
        headers={**MCP_HEADERS, **x_north_headers()},
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_mounted_custom_routes_stay_public(make_client):
    client = await make_client(mount(create_server([ISSUER])))

    response = await client.get(f"{PREFIX}/health")
    assert response.status_code == 200
    assert response.text == "OK"


@pytest.mark.asyncio
async def test_mounted_lookalike_path_is_not_protected(make_client):
    client = await make_client(mount(create_server([ISSUER])))

    # Not an MCP route, so the middleware passes it on unauthenticated
    # and the router answers 404 rather than the middleware's 401.
    response = await client.post(f"{PREFIX}/mcpx", json=INITIALIZE)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_mounted_sse_with_issuers_requires_auth(make_client):
    client = await make_client(mount(create_server([ISSUER]), "sse"))

    response = await client.get(f"{PREFIX}/sse")
    assert response.status_code == 401
    assert response.json() == {"error": "invalid authorization header"}

    response = await client.post(
        f"{PREFIX}/messages/?session_id=unknown", json=INITIALIZE
    )
    assert response.status_code == 401
    assert response.json() == {"error": "invalid authorization header"}


@pytest.mark.asyncio
async def test_mounted_sse_without_issuers_allows_anonymous(make_client):
    client = await make_client(mount(create_server(), "sse"))

    # An unknown session gets past auth and is rejected by the SSE
    # transport itself.
    response = await client.post(
        f"{PREFIX}/messages/?session_id=0123456789abcdef0123456789abcdef",
        json=INITIALIZE,
    )
    assert response.status_code == 404, response.text
