"""OAuth authentication for the TrackFlow MCP Server using MCP Auth (mcpauth).

Uses MCP Auth as a resource server — validates JWT bearer tokens issued
by the TrackFlow API's own auth system (same SECRET_KEY + HS256 algorithm).

In production, this can be swapped for any OIDC-compliant provider without
changing the middleware layer.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from dotenv import load_dotenv
from jose import JWTError, jwt
from mcpauth import AuthServerConfig, BearerAuthConfig, MCPAuth
from mcpauth.middleware.create_bearer_auth import create_bearer_auth
from mcpauth.types import AuthInfo
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

load_dotenv()

# ---------------------------------------------------------------------------
# Token verification
# ---------------------------------------------------------------------------


def _jwt_secret() -> str:
    secret = os.getenv("SECRET_KEY", os.getenv("JWT_SECRET_KEY", "")).strip()
    if len(secret) < 32:
        raise RuntimeError(
            "SECRET_KEY must be configured with at least 32 characters for MCP auth"
        )
    return secret


def _jwt_algorithm() -> str:
    return os.getenv("ALGORITHM", "HS256").strip()


SCOPE_DESCRIPTIONS = {
    "incidents:read": "Read incident tickets (list, get by ID)",
    "incidents:write": "Create and update incident tickets",
    "inventory:read": "Read product inventory (read-only)",
}


async def verify_access_token(token: str) -> Optional[AuthInfo]:
    """Verify a JWT bearer token and return auth info.

    This is the ``VerifyAccessTokenFunction`` callback for MCP Auth.
    It validates the token against the same SECRET_KEY used by the
    TrackFlow API auth system.

    Returns ``None`` if the token is invalid, or an ``AuthInfo`` dict
    with at minimum ``sub`` and optionally ``scopes``.
    """
    try:
        payload = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[_jwt_algorithm()],
            options={"verify_exp": True},
        )
        sub = payload.get("sub", "")
        if not sub:
            logger.warning("MCP auth: token missing 'sub' claim")
            return None

        # Extract scopes from token (if present) or default to basic read
        scopes = payload.get("scopes", [])
        if isinstance(scopes, str):
            scopes = [s.strip() for s in scopes.split(",") if s.strip()]

        auth_info = AuthInfo(sub=sub, scopes=scopes)
        logger.info("MCP auth: token verified for user '%s' with scopes %s", sub, scopes)
        return auth_info

    except JWTError as e:
        logger.warning("MCP auth: invalid token — %s", str(e))
        return None
    except Exception as e:
        logger.exception("MCP auth: unexpected error during token verification")
        return None


# ---------------------------------------------------------------------------
# Build MCP Auth middleware
# ---------------------------------------------------------------------------


def build_mcp_auth_middleware(
    required_scopes: Optional[list[str]] = None,
) -> type[BaseHTTPMiddleware]:
    """Create an MCP Auth middleware instance for the TrackFlow MCP Server.

    Args:
        required_scopes: Optional list of scopes to require globally.
                         Individual tools can override with their own scopes.

    Returns:
        A Starlette ``BaseHTTPMiddleware`` subclass configured with MCP Auth.
    """
    bearer_config = BearerAuthConfig(
        issuer="trackflow-api",
        audience="trackflow-mcp-server",
        required_scopes=required_scopes,
    )

    middleware_class = create_bearer_auth(
        verify_access_token=verify_access_token,
        config=bearer_config,
    )
    return middleware_class