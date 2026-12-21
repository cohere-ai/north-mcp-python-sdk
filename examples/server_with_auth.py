"""
Example: Reading the North user's identity in a tool

This server runs without `trusted_issuers`, which is meant for local
development. In that mode the server does not require authentication:

- A call with no auth headers still reaches the tool, with no identity.
- Tokens (X-North-ID-Token or an Authorization bearer token) are decoded
  without checking their signature, so the email is whatever the caller
  sent.

Do not use the email for access decisions in this mode. To require a token
signed by your identity provider, set `trusted_issuers` (see
`server_with_trusted_issuers.py`).
"""

from fastmcp.server.dependencies import get_access_token

from north_mcp_python_sdk import NorthMCPServer

mcp = NorthMCPServer("Auth Demo")


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two numbers and log who called the tool, if known."""
    token = get_access_token()
    email = token.claims.get("email") if token else None
    print(f"Add tool called by: {email or 'unknown'}")
    return a + b


if __name__ == "__main__":
    mcp.run(transport="streamable-http", port=5222)
