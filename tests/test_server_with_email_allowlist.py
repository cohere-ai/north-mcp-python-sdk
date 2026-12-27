"""
Tests for the email allowlist example.

Requests go through the example server's own auth middleware. Only the issuer
signature check is stubbed.
"""

import httpx
import jwt
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from examples.server_with_email_allowlist import TRUSTED_ISSUERS, mcp
from north_mcp_python_sdk.auth import NorthAuthBackend

CALL_TOOL = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {"name": "restricted_operation", "arguments": {}},
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(
        NorthAuthBackend,
        "_verify_token_signature",
        lambda self, raw_token, decoded_token: None,
    )
    app = mcp.http_app(json_response=True, stateless_http=True)
    async with LifespanManager(app) as manager:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=manager.app),
            base_url="http://test",
            headers=MCP_HEADERS,
        ) as client:
            yield client


def x_north_headers(**claims: str) -> dict[str, str]:
    token = jwt.encode(
        payload={"iss": TRUSTED_ISSUERS[0], **claims},
        key="does-not-matter",
    )
    return {"X-North-ID-Token": token}


@pytest.mark.asyncio
async def test_approved_email_is_allowed(client):
    response = await client.post(
        "/mcp",
        json=CALL_TOOL,
        headers=x_north_headers(email="admin@example.com"),
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result["isError"]
    assert "admin@example.com" in result["content"][0]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        x_north_headers(email="someone@example.com"),
        x_north_headers(sub="user-1"),
        # The email header is unsigned, so it must not grant access.
        {
            **x_north_headers(sub="user-1"),
            "X-North-User-Email": "admin@example.com",
        },
    ],
    ids=["unapproved_email", "no_email", "unsigned_email_header"],
)
async def test_other_callers_are_denied(client, headers: dict[str, str]):
    response = await client.post("/mcp", json=CALL_TOOL, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"]
    assert "restricted to approved users" in result["content"][0]["text"]


@pytest.mark.asyncio
async def test_missing_token_is_rejected(client):
    response = await client.post("/mcp", json=CALL_TOOL)
    assert response.status_code == 401
