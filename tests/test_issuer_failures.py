"""A token naming a key id the issuer does not publish is an auth failure.

That is an ordinary outcome -- a rotated key, or a client that makes a key id
up -- and it must reach the caller as an ``AuthenticationError`` (a 401), not
as an unhandled ``PyJWKClientError`` (a 500 with a traceback).
"""

import json
from unittest.mock import Mock, patch

import jwt
import pytest
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError
from starlette.authentication import AuthenticationError

from north_mcp_python_sdk.auth import NorthAuthBackend

ISSUER = "https://issuer.example"


def _token() -> str:
    return jwt.encode(
        {"email": "user@example.com", "iss": ISSUER},
        key="does-not-matter",
        headers={"kid": "test-key-id"},
    )


def _connection():
    conn = Mock()
    conn.headers = {"X-North-ID-Token": _token()}
    conn.client = Mock()
    conn.client.host = "127.0.0.1"
    conn.client.port = 12345
    return conn


class _ConfigResponse:
    """Just enough of an ``urlopen`` response for ``json.load``."""

    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self, *args):
        return self._body


def _backend() -> NorthAuthBackend:
    return NorthAuthBackend(trusted_issuers=[ISSUER])


@pytest.mark.asyncio
async def test_unknown_key_id_is_an_auth_error():
    backend = _backend()
    config = {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/jwks"}
    client = Mock()
    client.get_signing_key.side_effect = PyJWKClientError(
        "Unable to find a signing key that matches 'test-key-id'"
    )

    with (
        patch(
            "north_mcp_python_sdk.auth.urllib.request.urlopen",
            return_value=_ConfigResponse(config),
        ),
        patch("north_mcp_python_sdk.auth.PyJWKClient", return_value=client),
        pytest.raises(AuthenticationError),
    ):
        await backend.authenticate(_connection())


@pytest.mark.asyncio
async def test_unreachable_key_set_is_reported_as_a_fetch_failure(caplog):
    """An unreachable key set is not the caller's fault, and says so."""
    backend = _backend()
    config = {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/jwks"}
    client = Mock()
    client.get_signing_key.side_effect = PyJWKClientConnectionError(
        "Fail to fetch data from the url"
    )

    with (
        patch(
            "north_mcp_python_sdk.auth.urllib.request.urlopen",
            return_value=_ConfigResponse(config),
        ),
        patch("north_mcp_python_sdk.auth.PyJWKClient", return_value=client),
        pytest.raises(
            AuthenticationError, match="unable to fetch issuer signing keys"
        ),
    ):
        await backend.authenticate(_connection())

    # ...and it is logged by default, not only at debug level.
    assert "Failed to fetch signing keys" in caplog.text
