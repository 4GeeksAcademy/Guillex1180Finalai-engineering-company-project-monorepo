"""Agent tools for querying external services (incidents, inventory).

Each tool:
- Has a typed input/output contract (Pydantic models)
- Reads from real backend services (never simulated data)
- Is read-only (only GET operations)
- Has an explicit numeric timeout
- Has a fallback path when the service is unavailable
"""

from services.agent.tools.incidents import (
    IncidentInput,
    IncidentOutput,
    query_incident_by_id,
    search_incidents,
)
from services.agent.tools.inventory import (
    InventoryInput,
    InventoryOutput,
    query_product_stock,
    search_products,
)

__all__ = [
    "IncidentInput",
    "IncidentOutput",
    "query_incident_by_id",
    "search_incidents",
    "InventoryInput",
    "InventoryOutput",
    "query_product_stock",
    "search_products",
]