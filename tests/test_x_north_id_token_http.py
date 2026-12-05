"""
End-to-end auth checks through http_app.

fastmcp >= 3.4.3 rejects any request without an `Authorization` header in
its RequireAuthMiddleware, which used to break X-North-ID-Token auth.
"""

import json
from base64 import b64encode
from unittest.mock import patch

import httpx
import jwt
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from fastmcp import FastMCP
import fastmcp.server.http
from fastmcp.server.auth import AccessToken, AuthProvider
from fastmcp.server.auth.middleware import RequireAuthMiddleware
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from starlette.authentication import (
    AuthCredentials,
    AuthenticationBackend,
    AuthenticationError,
)
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware

from north_mcp_python_sdk import NorthMCPServer
from north_mcp_python_sdk.auth import NorthAuthBackend, NorthTokenVerifier

TRUSTED_ISSUER = "https://example.okta.com"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1.0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def make_id_token(issuer: str = TRUSTED_ISSUER) -> str:
    return jwt.encode(
        payload={"email": "test@example.com", "iss": issuer},
        key="test-secret",
        algorithm="HS256",
        headers={"kid": "test-key-id"},
    )


def make_bearer(id_token: str) -> str:
    bundle = json.dumps({"user_id_token": id_token})
    return f"Bearer {b64encode(bundle.encode()).decode()}"


def north_server() -> FastMCP:
    return NorthMCPServer(name="test", trusted_issuers=[TRUSTED_ISSUER])


def fastmcp_server() -> FastMCP:
    return FastMCP(
        "test", auth=NorthTokenVerifier(trusted_issuers=[TRUSTED_ISSUER])
    )


@pytest.fixture
def signature_check():
    # Signature verification against the issuer's JWKS is covered in
    # test_issuer_user_agent.py; here it only needs to pass or fail.
    with patch.object(
        NorthAuthBackend, "_verify_token_signature_from_issuer"
    ) as check:
        yield check


@pytest_asyncio.fixture(params=[north_server, fastmcp_server])
async def client(request, signature_check):
    app = request.param().http_app(transport="streamable-http")
    async with LifespanManager(app) as manager:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app),
            base_url="http://localhost",
        ) as client:
            yield client


async def initialize(client: httpx.AsyncClient, **headers: str) -> int:
    response = await client.post(
        "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, **headers}
    )
    return response.status_code


@pytest.mark.asyncio
async def test_x_north_id_token_is_accepted(client):
    status = await initialize(client, **{"X-North-ID-Token": make_id_token()})
    assert status == 200


@pytest.mark.asyncio
async def test_legacy_bearer_is_accepted(client):
    status = await initialize(
        client, Authorization=make_bearer(make_id_token())
    )
    assert status == 200


@pytest.mark.asyncio
async def test_missing_credentials_are_rejected(client):
    assert await initialize(client) == 401


@pytest.mark.asyncio
async def test_untrusted_issuer_is_rejected(client):
    token = make_id_token(issuer="https://untrusted.example.com")
    status = await initialize(client, **{"X-North-ID-Token": token})
    assert status == 401


@pytest.mark.asyncio
async def test_malformed_id_token_is_rejected(client):
    status = await initialize(client, **{"X-North-ID-Token": "not-a-jwt"})
    assert status == 401


@pytest.mark.asyncio
async def test_bad_signature_is_rejected(client, signature_check):
    signature_check.side_effect = AuthenticationError("bad signature")
    status = await initialize(client, **{"X-North-ID-Token": make_id_token()})
    assert status == 401


@pytest.mark.asyncio
async def test_email_header_without_id_token_is_rejected(client):
    status = await initialize(
        client, **{"X-North-User-Email": "test@example.com"}
    )
    assert status == 401


@pytest.mark.asyncio
async def test_sse_without_credentials_is_rejected(signature_check):
    app = north_server().http_app(transport="sse")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        sse = await client.get("/sse", headers={"Accept": "text/event-stream"})
        post = await client.post("/messages/?session_id=x", json={})
    assert (sse.status_code, post.status_code) == (401, 401)


@pytest.mark.asyncio
async def test_open_server_accepts_request_without_headers():
    server = NorthMCPServer(name="test")  # no trusted issuers: auth is open
    app = server.http_app(transport="streamable-http")
    async with LifespanManager(app) as manager:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app),
            base_url="http://localhost",
        ) as client:
            assert await initialize(client) == 200


class _ApiKeyBackend(AuthenticationBackend):
    """Another provider's backend: authenticates without an Authorization header."""

    async def authenticate(self, conn):
        if conn.headers.get("x-api-key") == "secret":
            token = AccessToken(token="k", client_id="svc", scopes=[])
            return AuthCredentials(), AuthenticatedUser(token)
        return None


class _ApiKeyProvider(AuthProvider):
    async def verify_token(self, token):
        return None

    def get_middleware(self):
        return [Middleware(AuthenticationMiddleware, backend=_ApiKeyBackend())]


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"x-api-key": "secret"}])
async def test_other_providers_are_unaffected_by_the_patch(
    headers, monkeypatch
):
    """North's class swap must not change what other providers' requests get."""

    async def status() -> int:
        app = FastMCP("other", auth=_ApiKeyProvider()).http_app(
            transport="streamable-http"
        )
        async with LifespanManager(app) as manager:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=manager.app),
                base_url="http://localhost",
            ) as client:
                return await initialize(client, **headers)

    NorthTokenVerifier()  # applies the patch
    with monkeypatch.context() as m:
        m.setattr(
            fastmcp.server.http, "RequireAuthMiddleware", RequireAuthMiddleware
        )
        stock = await status()
    patched = await status()

    assert patched == stock
    if not headers:
        assert patched == 401


def test_patch_is_applied_once():
    NorthTokenVerifier()
    first = fastmcp.server.http.RequireAuthMiddleware
    NorthTokenVerifier()
    assert fastmcp.server.http.RequireAuthMiddleware is first
