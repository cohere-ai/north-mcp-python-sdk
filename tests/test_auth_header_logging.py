"""Debug authentication logging keeps header names and drops their values."""

import logging

import pytest
from test_x_north_auth_backend import (
    create_mock_connection,
    create_x_north_headers,
)

from north_mcp_python_sdk.auth import NorthAuthBackend


def _headers() -> dict[str, str]:
    headers = create_x_north_headers("test@company.com")
    headers["Authorization"] = "Bearer secret-bearer-token"
    headers["X-Custom-Secret"] = "secret-custom-value"
    return headers


@pytest.mark.asyncio
async def test_debug_log_names_headers_without_their_values(caplog):
    headers = _headers()
    backend = NorthAuthBackend(debug=True)
    conn = create_mock_connection(headers)

    with caplog.at_level(logging.DEBUG, logger="NorthMCP.AuthBackend"):
        await backend.authenticate(conn)

    logged = caplog.text
    # The names are still there, so the log keeps its diagnostic value.
    for name in ("X-North-ID-Token", "Authorization", "X-Custom-Secret"):
        assert name in logged
    # ...and no header value is copied into the log stream.
    for value in (
        headers["X-North-ID-Token"],
        headers["X-North-Connector-Tokens"],
        "secret-bearer-token",
        "secret-custom-value",
    ):
        assert value not in logged


@pytest.mark.asyncio
async def test_debug_log_keeps_the_rest_of_the_diagnostics(caplog):
    backend = NorthAuthBackend(debug=True)
    conn = create_mock_connection(_headers())

    with caplog.at_level(logging.DEBUG, logger="NorthMCP.AuthBackend"):
        await backend.authenticate(conn)

    # Authenticating still reports what it did, without the credentials.
    assert "Using X-North headers for authentication" in caplog.text
    assert "X-North authentication successful" in caplog.text
