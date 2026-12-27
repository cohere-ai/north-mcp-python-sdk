from unittest.mock import Mock

import jwt
import pytest
from starlette.authentication import AuthenticationError

from examples import server_with_email_allowlist as example
from north_mcp_python_sdk.auth import NorthAuthBackend


@pytest.fixture
def sign_in(monkeypatch):
    """Authenticate a request the way the server does, then expose its token.

    Only the signature check, which needs the issuer's keys, is stubbed.
    """
    monkeypatch.setattr(
        NorthAuthBackend,
        "_verify_token_signature_from_issuer",
        lambda self, *, raw_token, issuer: None,
    )

    async def _sign_in(
        claims: dict[str, str], extra_headers: dict[str, str] | None = None
    ) -> None:
        id_token = jwt.encode(
            {"iss": example.TRUSTED_ISSUERS[0], **claims},
            key="test-key-that-is-long-enough-for-hs256",
        )
        conn = Mock(
            headers={"X-North-ID-Token": id_token, **(extra_headers or {})}
        )
        backend = NorthAuthBackend(trusted_issuers=example.TRUSTED_ISSUERS)
        result = await backend.authenticate(conn)
        assert result is not None
        access_token = result[1].access_token
        monkeypatch.setattr(example, "get_access_token", lambda: access_token)

    return _sign_in


@pytest.mark.asyncio
async def test_approved_email_is_allowed(sign_in):
    await sign_in({"email": "admin@example.com"})

    assert "admin@example.com" in example.approved_only_operation()


@pytest.mark.asyncio
async def test_unapproved_email_is_denied(sign_in):
    await sign_in({"email": "someone@example.com"})

    assert "someone@example.com" in example.greet_user()
    with pytest.raises(PermissionError, match="approved users"):
        example.approved_only_operation()


@pytest.mark.asyncio
async def test_token_without_email_is_denied(sign_in):
    await sign_in({"sub": "user-1"})

    with pytest.raises(PermissionError):
        example.greet_user()
    with pytest.raises(PermissionError):
        example.approved_only_operation()


@pytest.mark.asyncio
async def test_unsigned_email_header_is_not_trusted(sign_in):
    await sign_in(
        {"sub": "user-1"}, {"X-North-User-Email": "admin@example.com"}
    )

    with pytest.raises(PermissionError):
        example.greet_user()
    with pytest.raises(PermissionError):
        example.approved_only_operation()


def test_missing_token_is_denied(monkeypatch):
    monkeypatch.setattr(example, "get_access_token", lambda: None)

    with pytest.raises(PermissionError):
        example.greet_user()
    with pytest.raises(PermissionError):
        example.approved_only_operation()


@pytest.mark.asyncio
async def test_server_rejects_requests_without_auth_headers():
    with pytest.raises(AuthenticationError):
        await example.mcp.auth.backend.authenticate(Mock(headers={}))
