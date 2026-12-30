"""Tool for querying the TrackFlow inventory management system.

Read-only: queries product stock via the inventory HTTP API.
Has explicit timeout and fallback response on failure.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Typed contract
# ---------------------------------------------------------------------------

TOOL_TIMEOUT_SECONDS = 5  # explicit numeric timeout

_INVENTORY_BASE_URL = os.getenv(
    "INVENTORY_API_BASE_URL",
    "http://127.0.0.1:8000/inventory",
)


class InventoryInput(BaseModel):
    """Input contract for the inventory query tool."""

    model_config = ConfigDict(extra="forbid")

    product_id: Optional[int] = Field(
        None,
        description="Specific product/SKU ID to query.",
    )
    name_search: Optional[str] = Field(
        None,
        description="Search products by name (case-insensitive partial match).",
    )
    category: Optional[str] = Field(
        None,
        description="Filter by category: fashion, electronics, cosmetics.",
    )
    warehouse: Optional[str] = Field(
        None,
        description="Filter by warehouse: LA or ZGZ.",
    )
    low_stock_only: bool = Field(
        False,
        description="If True, only return products where current_stock "
        "is below threshold_quantity.",
    )
    limit: int = Field(20, ge=1, le=100, description="Max results.")
    offset: int = Field(0, ge=0, description="Pagination offset.")


class ProductRecord(BaseModel):
    """A single product/SKU record returned by the tool."""

    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    sku: str
    client_name: str
    category: str
    warehouse: str
    current_stock: int
    threshold_quantity: Optional[int] = None


class InventoryOutput(BaseModel):
    """Output contract for the inventory query tool."""

    model_config = ConfigDict(extra="forbid")

    success: bool
    data: list[ProductRecord] = Field(default_factory=list)
    total: int = 0
    error: Optional[str] = None
    message: str = ""


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def _get_auth_token() -> str | None:
    """Retrieve a valid JWT for backend-to-backend auth.

    In production, this would use a service account or client credentials flow.
    For local development, reads from environment or returns None (no auth).
    """
    return os.getenv("AGENT_API_TOKEN") or None


def _make_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = _get_auth_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def query_product_stock(product_id: int) -> InventoryOutput:
    """Query stock for a single product by its SKU ID.

    Reads from the real inventory HTTP API — never simulated data.
    Has explicit timeout and fallback on failure.
    """
    logger.info(
        "[TOOL] query_product_stock: product_id=%d", product_id)

    try:
        with httpx.Client(timeout=TOOL_TIMEOUT_SECONDS) as client:
            url = f"{_INVENTORY_BASE_URL}/products/{product_id}"
            resp = client.get(url, headers=_make_headers())

        if resp.status_code == 404:
            return InventoryOutput(
                success=False,
                total=0,
                error="not_found",
                message=f"No se encontró el producto con ID {product_id}.",
            )
        if resp.status_code == 401:
            return InventoryOutput(
                success=False,
                total=0,
                error="auth_error",
                message="No pude autenticarme con el servicio de inventario.",
            )
        resp.raise_for_status()

        data = resp.json()
        product = ProductRecord(**data)
        return InventoryOutput(
            success=True,
            data=[product],
            total=1,
            message=f"Producto '{product.name}' encontrado. "
            f"Stock actual: {product.current_stock} "
            f"(almacén: {product.warehouse}).",
        )

    except httpx.TimeoutException:
        logger.error("[TOOL] query_product_stock TIMEOUT after %ds",
                     TOOL_TIMEOUT_SECONDS)
        return InventoryOutput(
            success=False,
            total=0,
            error="timeout",
            message="No pude consultar el inventario ahora mismo. "
            "El servicio no respondió a tiempo.",
        )
    except Exception as e:
        logger.exception("[TOOL] query_product_stock error")
        return InventoryOutput(
            success=False,
            total=0,
            error="unexpected_error",
            message="No pude consultar el inventario ahora mismo. "
            "Ocurrió un error inesperado.",
        )


def search_products(
    name_search: str | None = None,
    category: str | None = None,
    warehouse: str | None = None,
    low_stock_only: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> InventoryOutput:
    """Search products with optional filters.

    Reads from the real inventory HTTP API — never simulated data.
    Has explicit timeout and fallback on failure.
    """
    logger.info(
        "[TOOL] search_products: name=%s category=%s warehouse=%s "
        "low_stock=%s",
        name_search, category, warehouse, low_stock_only,
    )

    try:
        with httpx.Client(timeout=TOOL_TIMEOUT_SECONDS) as client:
            url = f"{_INVENTORY_BASE_URL}/products"
            resp = client.get(url, headers=_make_headers())

        if resp.status_code == 401:
            return InventoryOutput(
                success=False,
                total=0,
                error="auth_error",
                message="No pude autenticarme con el servicio de inventario.",
            )
        resp.raise_for_status()

        all_products = resp.json()

        # Apply filters client-side (the API returns all products)
        filtered = []
        for p in all_products:
            if name_search and name_search.lower() not in p.get("name", "").lower():
                continue
            if category and p.get("category", "").lower() != category.lower():
                continue
            if warehouse and p.get("warehouse", "").upper() != warehouse.upper():
                continue
            if low_stock_only:
                threshold = p.get("threshold_quantity")
                if threshold is None or p.get("current_stock", 0) >= threshold:
                    continue
            filtered.append(p)

        total = len(filtered)
        page = filtered[offset: offset + limit]
        records = [ProductRecord(**p) for p in page]

        msg = f"Se encontraron {total} productos"
        if low_stock_only:
            msg += " con stock bajo"
        msg += f" (mostrando {len(records)})."

        return InventoryOutput(
            success=True,
            data=records,
            total=total,
            message=msg,
        )

    except httpx.TimeoutException:
        logger.error("[TOOL] search_products TIMEOUT after %ds",
                     TOOL_TIMEOUT_SECONDS)
        return InventoryOutput(
            success=False,
            total=0,
            error="timeout",
            message="No pude consultar el inventario ahora mismo. "
            "El servicio no respondió a tiempo.",
        )
    except Exception as e:
        logger.exception("[TOOL] search_products error")
        return InventoryOutput(
            success=False,
            total=0,
            error="unexpected_error",
            message="No pude consultar el inventario ahora mismo. "
            "Ocurrió un error inesperado.",
        )