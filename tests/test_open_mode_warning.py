"""
Without trusted_issuers the server accepts unauthenticated callers and
unverified ID tokens (see #60). Creating the auth backend logs a warning
so this mode is never on by accident.
"""

import logging

import pytest

from north_mcp_python_sdk import NorthMCPServer
from north_mcp_python_sdk.auth import NorthAuthBackend, NorthTokenVerifier

OPEN_MODE_WARNING = "trusted_issuers is not set"


def open_mode_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and OPEN_MODE_WARNING in record.getMessage()
    ]


@pytest.mark.parametrize("trusted_issuers", [None, []])
def test_server_without_trusted_issuers_warns_once(
    caplog: pytest.LogCaptureFixture, trusted_issuers: list[str] | None
):
    with caplog.at_level(logging.WARNING):
        NorthMCPServer("Open", trusted_issuers=trusted_issuers)

    assert len(open_mode_warnings(caplog)) == 1


def test_server_with_trusted_issuers_does_not_warn(
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.WARNING):
        NorthMCPServer(
            "Verified", trusted_issuers=["https://example.okta.com"]
        )

    assert open_mode_warnings(caplog) == []


def test_verifier_used_directly_without_trusted_issuers_warns(
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.WARNING):
        NorthTokenVerifier()

    assert len(open_mode_warnings(caplog)) == 1


def test_backend_used_directly_without_trusted_issuers_warns(
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.WARNING):
        NorthAuthBackend()

    assert len(open_mode_warnings(caplog)) == 1
