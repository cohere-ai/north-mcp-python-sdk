"""
Example: Restricting a Tool to an Email Allow-List

Tools here deny by default: a caller is refused when there is no email, or
when the email is not on the allow-list.

This is only safe with `trusted_issuers` set, because without it ID tokens are
not signature-verified. Replace the placeholder issuer below with your
identity provider before running this example.
"""

import jwt
from fastmcp.server.dependencies import get_access_token

from north_mcp_python_sdk import NorthMCPServer

TRUSTED_ISSUERS = ["https://your-idp.example.com"]
APPROVED_EMAILS = {"admin@example.com"}

mcp = NorthMCPServer(
    "Email Allowlist Demo",
    trusted_issuers=TRUSTED_ISSUERS,
)


def get_verified_email() -> str:
    """Return the email from the caller's ID token, or deny access.

    `token.claims["email"]` is not used because it falls back to the unsigned
    `X-North-User-Email` header when the ID token has no email.
    """
    token = get_access_token()
    if token is None or not token.token:
        raise PermissionError("A verified user identity is required")

    # The server already checked this token's signature against
    # TRUSTED_ISSUERS, so it only needs decoding here.
    id_token = jwt.decode(token.token, options={"verify_signature": False})
    email = id_token.get("email")
    if not email:
        raise PermissionError("A verified email address is required")
    return email


@mcp.tool()
def greet_user() -> str:
    """Greet any user with a verified email."""
    return f"Hello, {get_verified_email()}!"


@mcp.tool()
def approved_only_operation() -> str:
    """Run an operation that only approved users can call."""
    email = get_verified_email()
    if email not in APPROVED_EMAILS:
        raise PermissionError("This tool is restricted to approved users")
    return f"Operation completed for {email}."


if __name__ == "__main__":
    mcp.run(transport="streamable-http", port=5225)
