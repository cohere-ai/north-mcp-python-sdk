"""Constructing the verifier leaves the application's log level alone."""

import logging

from north_mcp_python_sdk.auth import NorthTokenVerifier

LOGGER_NAME = "north_mcp_python_sdk.auth"


def _level() -> int:
    return logging.getLogger(LOGGER_NAME).getEffectiveLevel()


def test_constructing_the_verifier_keeps_the_configured_level():
    logger = logging.getLogger(LOGGER_NAME)
    original = logger.level
    logger.setLevel(logging.WARNING)
    try:
        NorthTokenVerifier(trusted_issuers=["https://issuer.example"])
        assert _level() == logging.WARNING
    finally:
        logger.setLevel(original)


def test_debug_still_turns_the_verifier_logger_up():
    logger = logging.getLogger(LOGGER_NAME)
    original = logger.level
    logger.setLevel(logging.WARNING)
    try:
        NorthTokenVerifier(
            trusted_issuers=["https://issuer.example"], debug=True
        )
        assert _level() == logging.DEBUG
    finally:
        logger.setLevel(original)
