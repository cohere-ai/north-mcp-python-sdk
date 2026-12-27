"""
Example: Restricting a Tool to an Email Allowlist

The tool denies by default: callers are refused when their ID token has no
email, or when the email is not in `APPROVED_EMAILS`.

This relies on `trusted_issuers`. Without it, ID tokens are decoded but their
signatures aren't verified, so callers could claim any email.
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


def get_verified_email() -> str | None:
    """Get the email from the caller's verified ID token."""
    token = get_access_token()

    if token is None:
        return None

    # token.claims["email"] can come from the unsigned X-North-User-Email
    # header, so read the ID token. Its signature was already verified.
    id_token = jwt.decode(token.token, options={"verify_signature": False})
    return id_token.get("email")


@mcp.tool()
def restricted_operation() -> str:
    """Perform an operation that only approved users can call."""
    email = get_verified_email()

    if email not in APPROVED_EMAILS:
        raise PermissionError("This tool is restricted to approved users")

    return f"Operation completed for {email}"


if __name__ == "__main__":
    mcp.run(transport="streamable-http", port=5222)
