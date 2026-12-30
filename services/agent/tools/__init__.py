"""Agent tools for querying external services (incidents, inventory).

HITO 29:
  - incidents tools now use MCP Client (langchain-mcp-adapters) instead of direct TinyDB
  - The MCP client connects to TrackFlow MCP Server via SSE and calls tools over protocol

Each tool:
- Has a typed input/output contract (Pydantic models)
- HITO 29: incidents tools communicate via MCP Client (langchain-mcp-adapters)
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