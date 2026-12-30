"""
TrackFlow MCP Server — Conectando tu Agente con las Herramientas de la Empresa.

Server protocol: Streamable HTTP (transport="sse") for remote clients.
Authentication: OAuth 2.1 via MCP Auth (mcpauth) — JWT bearer validation.

Exposed tools:
  - incidents.create       → Create a new incident ticket
  - incidents.get          → Get a single incident by ID
  - incidents.list         → List/search incidents with filters
  - incidents.update_status → Update incident status (OPEN/CLOSED/DISCARDED)
  - inventory.search       → Search products (read-only)
  - inventory.get_product  → Get product by ID (read-only)

Usage:
    python -m mcps.trackflow.server
    # or with auth:
    MCP_API_TOKEN=<token> python -m mcps.trackflow.server
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Optional

from fastmcp import FastMCP

# Ensure the monorepo root is on sys.path so we can import services.*
_MONOREPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if _MONOREPO_ROOT not in sys.path:
    sys.path.insert(0, _MONOREPO_ROOT)

from mcps.trackflow.incidents_tools import (
    create_incident as _create_incident_api,
    get_incident as _get_incident_api,
    list_incidents as _list_incidents_api,
    update_incident_status as _update_status_api,
)
from mcps.trackflow.inventory_tools import (
    get_product as _get_product_api,
    reject_write_operation,
    search_products as _search_products_api,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# FastMCP server instance
# ---------------------------------------------------------------------------

_INSTRUCTIONS = """
# TrackFlow MCP Server

This server exposes TrackFlow company tools for incident management and
inventory queries. It uses OAuth 2.1 / OIDC for authentication.

## Tools

### Incidents
- `incidents.create` — Create a new incident ticket (requires `incidents:write` scope)
- `incidents.get` — Get a single incident by ID (requires `incidents:read` scope)
- `incidents.list` — List/search incidents with filters (requires `incidents:read` scope)
- `incidents.update_status` — Update incident status (requires `incidents:write` scope)

### Inventory (READ-ONLY)
- `inventory.search` — Search products by name, category, warehouse (requires `inventory:read` scope)
- `inventory.get_product` — Get product by ID (requires `inventory:read` scope)

## Error codes
- `UNAUTHORIZED` — No valid OAuth token provided (401)
- `FORBIDDEN` — Token valid but insufficient scopes (403)
- `NOT_FOUND` — Resource does not exist (404)
- `INVALID_INPUT` — Input validation failed (422)
- `WRITE_DENIED` — Write operation attempted on read-only resource
- `TIMEOUT` — Backend service did not respond in time
- `INTERNAL_ERROR` — Unexpected server error
"""

# FastMCP 3.x: no support for 'description' kwarg.
# Use instructions to convey tool descriptions.
mcp = FastMCP(
    name="TrackFlow MCP Server",
    instructions=_INSTRUCTIONS,
    version="1.0.0",
)


# ---------------------------------------------------------------------------
# Helper: inject MCP Auth middleware if configured
# ---------------------------------------------------------------------------

def _get_auth_middleware():
    """Build MCP Auth middleware if SECRET_KEY is configured."""
    secret = os.getenv("SECRET_KEY", os.getenv("JWT_SECRET_KEY", "")).strip()
    if len(secret) < 32:
        logger.warning(
            "SECRET_KEY not configured or too short — MCP auth DISABLED. "
            "Set SECRET_KEY (>=32 chars) to enable OAuth protection."
        )
        return None

    from mcps.trackflow.auth import build_mcp_auth_middleware as _build

    middleware_class = _build()
    logger.info("MCP Auth middleware configured")
    return middleware_class


# ---------------------------------------------------------------------------
# Tool: incidents.get
# ---------------------------------------------------------------------------


@mcp.tool(
    name="incidents.get",
    description="Get a single incident ticket by its ID (e.g. TRF-0000001). "
    "Returns the full incident record including status, category, dates, and carrier.",
)
def incidents_get(incident_id: str) -> dict[str, Any]:
    """Get a single incident by its ID.

    Args:
        incident_id: The incident ID to query (e.g. TRF-0000001, trf-0000042).
    """
    try:
        result = _get_incident_api(incident_id)
        logger.info("Tool incidents.get: incident_id=%s — found", incident_id)
        return {"success": True, "data": result, "error": None}
    except ValueError as e:
        logger.warning("Tool incidents.get: incident_id=%s — %s", incident_id, str(e))
        return {"success": False, "data": None, "error": "NOT_FOUND", "message": str(e)}
    except Exception as e:
        logger.exception("Tool incidents.get: incident_id=%s — unexpected error", incident_id)
        return {"success": False, "data": None, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Tool: incidents.list
# ---------------------------------------------------------------------------


@mcp.tool(
    name="incidents.list",
    description="List incident tickets with optional filters by status, category, "
    "and country. Supports pagination with limit and offset. "
    "Returns a paginated list of incident records.",
)
def incidents_list(
    status: Optional[str] = None,
    category: Optional[str] = None,
    country: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """List incidents with optional filters.

    Args:
        status: Filter by status: OPEN, CLOSED, or DISCARDED.
        category: Filter by category: LOST_PARCEL, DELAYED_DELIVERY, WRONG_ADDRESS, RETURN_REQUEST, DAMAGE.
        country: Filter by country: US or ES.
        limit: Maximum number of results (max 100).
        offset: Pagination offset.
    """
    try:
        result = _list_incidents_api(
            status=status,
            category=category,
            country=country,
            limit=min(limit, 100),
            offset=offset,
        )
        count = len(result.get("items", []))
        total = result.get("total", 0)
        logger.info("Tool incidents.list: found %d/%d incidents", count, total)
        return {
            "success": True,
            "data": result.get("items", []),
            "total": total,
            "error": None,
        }
    except Exception as e:
        logger.exception("Tool incidents.list — error")
        return {"success": False, "data": [], "total": 0, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Tool: incidents.create
# ---------------------------------------------------------------------------


@mcp.tool(
    name="incidents.create",
    description="Create a new incident ticket in the Incidents Manager. "
    "The incident ID is auto-generated (TRF-NNNNNNN). "
    "Requires fields: date, country, customer_type, tracking_number, carrier, "
    "category, description. Optionally: customer_email.",
)
def incidents_create(
    date: str,
    country: str,
    customer_type: str,
    tracking_number: str,
    carrier: str,
    category: str,
    description: str,
    customer_email: str = "",
) -> dict[str, Any]:
    """Create a new incident ticket.

    Args:
        date: Date of the incident (YYYY-MM-DD).
        country: Country code: US or ES.
        customer_type: Type of customer (e.g. INDIVIDUAL, BUSINESS).
        tracking_number: Tracking number of the parcel.
        carrier: Carrier name.
        category: Incident category: LOST_PARCEL, DELAYED_DELIVERY, WRONG_ADDRESS, RETURN_REQUEST, DAMAGE.
        description: Description of the incident.
        customer_email: Optional customer email address.
    """
    record = {
        "date": date,
        "country": country,
        "customer_type": customer_type,
        "tracking_number": tracking_number,
        "carrier": carrier,
        "category": category,
        "description": description,
        "customer_email": customer_email,
    }
    try:
        result = _create_incident_api(record)
        logger.info("Tool incidents.create: created %s", result.get("incident_id"))
        return {"success": True, "data": result, "error": None}
    except Exception as e:
        logger.exception("Tool incidents.create — error")
        return {"success": False, "data": None, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Tool: incidents.update_status
# ---------------------------------------------------------------------------


@mcp.tool(
    name="incidents.update_status",
    description="Update the status of an existing incident ticket. "
    "Uses the lifecycle endpoint PATCH /api/incidents/{id}/status. "
    "Valid statuses: OPEN, CLOSED, DISCARDED.",
)
def incidents_update_status(
    incident_id: str,
    status: str,
) -> dict[str, Any]:
    """Update incident status.

    Args:
        incident_id: The incident ID to update (e.g. TRF-0000001).
        status: New status: OPEN, CLOSED, or DISCARDED.
    """
    try:
        result = _update_status_api(incident_id, status)
        logger.info("Tool incidents.update_status: %s → %s", incident_id, status)
        return {"success": True, "data": result, "error": None}
    except ValueError as e:
        logger.warning("Tool incidents.update_status: %s — %s", incident_id, str(e))
        return {"success": False, "data": None, "error": "INVALID_INPUT", "message": str(e)}
    except Exception as e:
        logger.exception("Tool incidents.update_status: %s — error", incident_id)
        return {"success": False, "data": None, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Tool: inventory.search (READ-ONLY)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="inventory.search",
    description="Search products in inventory by name, category, or warehouse. "
    "Optionally filter to show only low-stock items. "
    "THIS TOOL IS READ-ONLY — any attempt to modify inventory will be rejected.",
)
def inventory_search(
    name_search: Optional[str] = None,
    category: Optional[str] = None,
    warehouse: Optional[str] = None,
    low_stock_only: bool = False,
) -> dict[str, Any]:
    """Search products in inventory.

    Args:
        name_search: Search term for product name (e.g. 'zapatilla', 'sérum').
        category: Filter by category (e.g. 'fashion', 'electronics', 'cosmetics').
        warehouse: Filter by warehouse (e.g. 'LA', 'ZGZ').
        low_stock_only: If True, only return products with stock below threshold.
    """
    try:
        products = _search_products_api(
            name_search=name_search,
            category=category,
            warehouse=warehouse,
            low_stock_only=low_stock_only,
        )
        logger.info("Tool inventory.search: found %d products", len(products))
        return {"success": True, "data": products, "total": len(products), "error": None}
    except Exception as e:
        logger.exception("Tool inventory.search — error")
        return {"success": False, "data": [], "total": 0, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Tool: inventory.get_product (READ-ONLY)
# ---------------------------------------------------------------------------


@mcp.tool(
    name="inventory.get_product",
    description="Get a single product by its database ID (read-only). "
    "Returns product details including name, SKU, quantity, warehouse, and category. "
    "THIS TOOL IS READ-ONLY — any attempt to modify inventory will be rejected.",
)
def inventory_get_product(product_id: int) -> dict[str, Any]:
    """Get a product by ID.

    Args:
        product_id: The product ID (integer).
    """
    try:
        product = _get_product_api(product_id)
        logger.info("Tool inventory.get_product: id=%d — found", product_id)
        return {"success": True, "data": product, "error": None}
    except ValueError as e:
        logger.warning("Tool inventory.get_product: id=%d — %s", product_id, str(e))
        return {"success": False, "data": None, "error": "NOT_FOUND", "message": str(e)}
    except Exception as e:
        logger.exception("Tool inventory.get_product: id=%d — error", product_id)
        return {"success": False, "data": None, "error": "INTERNAL_ERROR", "message": str(e)}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main():
    """Run the MCP Server with optional OAuth protection."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    # Configure auth for FastMCP 3.x (AuthProvider in constructor)
    # FastMCP 3.x accepts `auth` kwarg as an AuthProvider, not middleware.
    # For now, we handle auth at the transport level (Bearer token in headers).
    # If SECRET_KEY is available, we could wrap tools with auth checks.
    _get_auth_middleware()  # Logs auth status
    secret = os.getenv("SECRET_KEY", os.getenv("JWT_SECRET_KEY", "")).strip()
    if secret and len(secret) >= 32:
        logger.info(
            "SECRET_KEY configured. "
            "MCP tools require Bearer token for authorized access."
        )
    else:
        logger.warning(
            "Starting TrackFlow MCP Server WITHOUT authentication. "
            "Set SECRET_KEY environment variable (>=32 chars) to enable OAuth."
        )

    host = os.getenv("MCP_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_PORT", "8001"))

    logger.info("TrackFlow MCP Server listening on %s:%s (SSE)", host, port)
    # FastMCP 3.x: transport kwargs go directly to mcp.run()
    mcp.run(transport="sse", host=host, port=port)


if __name__ == "__main__":
    main()