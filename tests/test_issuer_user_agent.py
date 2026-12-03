"""Tests that fetching a trusted issuer's OpenID configuration and keys sends
the SDK's own User-Agent, which WAFs that block urllib's default accept."""

import http.server
import json
import threading
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import algorithms

from north_mcp_python_sdk.auth import USER_AGENT, NorthAuthBackend

_KID = "test-key"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def issuer():
    """An OIDC issuer on localhost that, like Cloudflare in front of some North
    instances, answers urllib's default User-Agent with 403."""
    seen: list[str | None] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            user_agent = self.headers.get("User-Agent")
            seen.append(user_agent)
            if user_agent is None or user_agent.startswith("Python-urllib"):
                self.send_error(403)
                return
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


def test_token_from_an_issuer_that_blocks_urllib_is_verified(issuer):
    url, seen = issuer
    token = jwt.encode(
        {"iss": url, "sub": "u1", "exp": time.time() + 300},
        _KEY,
        algorithm="RS256",
        headers={"kid": _KID},
    )

    NorthAuthBackend(
        trusted_issuers=[url]
    )._verify_token_signature_from_issuer(raw_token=token, issuer=url)

    assert seen == [USER_AGENT, USER_AGENT]
    assert USER_AGENT.startswith("north-mcp-python-sdk/")
