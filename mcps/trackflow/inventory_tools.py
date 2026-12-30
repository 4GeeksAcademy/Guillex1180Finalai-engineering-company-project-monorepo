"""MCP tools for inventory queries (read-only).

These tools are explicitly READ-ONLY. Any attempt to modify inventory data
is rejected with a clear error message.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

_API_BASE_URL = os.getenv("TRACKFLOW_API_URL", "http://127.0.0.1:8000")


def _api_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = os.getenv("MCP_API_TOKEN", os.getenv("AGENT_API_TOKEN", ""))
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# ---------------------------------------------------------------------------
# Tool implementations (READ-ONLY)
# ---------------------------------------------------------------------------


def get_product(product_id: int, api_base: str = _API_BASE_URL) -> dict[str, Any]:
    """Get a single product by its ID (read-only).

    Calls ``GET /inventory/products/{id}``.

    Args:
        product_id: The product ID.
        api_base: Base URL of the TrackFlow API.

    Returns:
        The product record as a dict.

    Raises:
        httpx.HTTPError: If the API call fails.
        ValueError: If the product is not found.
    """
    url = f"{api_base}/inventory/products/{product_id}"
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, headers=_api_headers())
        if resp.status_code == 404:
            raise ValueError(f"Product {product_id} not found.")
        resp.raise_for_status()
        return resp.json()


def search_products(
    name_search: Optional[str] = None,
    category: Optional[str] = None,
    warehouse: Optional[str] = None,
    low_stock_only: bool = False,
    api_base: str = _API_BASE_URL,
) -> list[dict[str, Any]]:
    """Search products by name, category, warehouse, or stock level (read-only).

    Calls ``GET /inventory/products``.

    Args:
        name_search: Search term for product name.
        category: Filter by category.
        warehouse: Filter by warehouse location.
        low_stock_only: If True, only return products below stock threshold.
        api_base: Base URL of the TrackFlow API.

    Returns:
        List of matching product records.
    """
    params: dict[str, Any] = {}
    if name_search:
        params["name"] = name_search
    if category:
        params["category"] = category
    if warehouse:
        params["warehouse"] = warehouse

    url = f"{api_base}/inventory/products"
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, params=params, headers=_api_headers())
        resp.raise_for_status()
        products: list[dict[str, Any]] = resp.json()

    # Client-side filtering for low stock
    if low_stock_only:
        products = [p for p in products if p.get("quantity", 0) <= p.get("threshold", 0)]

    return products


# ---------------------------------------------------------------------------
# Explicit rejection for write operations
# ---------------------------------------------------------------------------


def reject_write_operation(operation: str = "write") -> str:
    """Explicitly reject any attempt to modify inventory data.

    The inventory tool is READ-ONLY by design. This function is called
    when a client attempts to modify inventory data, returning a clear
    and explicit error message.

    Args:
        operation: The attempted operation description.

    Returns:
        A string describing why the operation was rejected.
    """
    msg = (
        f"ACCESS DENIED: The operation '{operation}' on inventory data is not allowed. "
        "The inventory tool is READ-ONLY by design. "
        "If you need to update inventory, contact the warehouse management system directly."
    )
    logger.warning("Rejected write operation on inventory: %s", operation)
    return msg