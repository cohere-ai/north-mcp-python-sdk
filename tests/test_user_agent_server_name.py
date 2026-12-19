"""Tests that the User-Agent identifies the server built on the SDK."""

import http.server
import json
import threading
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import algorithms

from north_mcp_python_sdk.auth import (
    NorthAuthBackend,
    NorthTokenVerifier,
    _user_agent,
)

_KID = "test-key"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def issuer():
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("User-Agent", ""))
            if self.path == "/.well-known/openid-configuration":
                body = {"issuer": url, "jwks_uri": f"{url}/keys"}
            elif self.path == "/keys":
                jwk = json.loads(
                    algorithms.RSAAlgorithm.to_jwk(_KEY.public_key())
                )
                body = {"keys": [{**jwk, "kid": _KID, "alg": "RS256"}]}
            else:
                self.send_error(404)
                return
            payload = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield url, seen
    server.shutdown()
    server.server_close()


def _verify(issuer_url: str, **kwargs) -> None:
    token = jwt.encode(
        {"iss": issuer_url, "sub": "u1", "exp": time.time() + 300},
        _KEY,
        algorithm="RS256",
        headers={"kid": _KID},
    )
    NorthAuthBackend(
        trusted_issuers=[issuer_url], **kwargs
    )._verify_token_signature_from_issuer(raw_token=token, issuer=issuer_url)


def test_server_name_is_sent_as_user_agent_comment(issuer):
    url, seen = issuer
    _verify(url, server_name="pharma")
    assert seen
    assert all(ua == _user_agent("pharma") for ua in seen)
    assert _user_agent("pharma").endswith(" (pharma)")


def test_no_server_name_keeps_plain_user_agent(issuer):
    url, seen = issuer
    _verify(url)
    assert seen
    assert all(ua == _user_agent() for ua in seen)


def test_verifier_passes_server_name_to_backend():
    verifier = NorthTokenVerifier(
        trusted_issuers=["https://issuer.test"], server_name="pharma"
    )
    assert verifier.backend._user_agent == _user_agent("pharma")


@pytest.mark.parametrize(
    ("name", "comment"),
    [
        ("pharma", " (pharma)"),
        ("(pharma)", " (pharma)"),
        ("far\\m(", " (farm)"),
        ("far\nm", " (farm)"),
        ("far\rm", " (farm)"),
    ],
)
def test_server_name_is_sanitized(name: str, comment: str):
    assert _user_agent(name).endswith(comment)


@pytest.mark.parametrize("name", [None, "", "()", "\\\n"])
def test_empty_server_name_adds_no_comment(name: str | None):
    assert _user_agent(name) == _user_agent()


@pytest.mark.parametrize(
    ("name", "comment"),
    [
        ("caf\u00e9", " (cafe)"),
        ("Caf\u00e9 M\u00fcnster", " (Cafe Munster)"),
        ("pharma\u4e2d\u6587", " (pharma)"),
        ("\u4e2d\u6587\u670d\u52a1", ""),
        # NFKD expands fullwidth/compatibility characters, so delimiters can
        # reappear after folding; they must be stripped after the fold.
        ("\uff08pharma\uff09", " (pharma)"),
        ("pharma\uff3c", " (pharma)"),
        ("\uff08pharma\uff09\u4e2d\u6587", " (pharma)"),
    ],
)
def test_non_ascii_server_name_is_folded_to_ascii(name: str, comment: str):
    user_agent = _user_agent(name)
    # http.client encodes header values as latin-1; this must not raise.
    user_agent.encode("latin-1")
    if comment:
        assert user_agent.endswith(comment)
    else:
        assert user_agent == _user_agent()


def test_non_ascii_server_name_still_verifies(issuer):
    url, seen = issuer
    _verify(url, server_name="\u4e2d\u6587\u670d\u52a1")
    assert seen
    assert all(ua == _user_agent() for ua in seen)
