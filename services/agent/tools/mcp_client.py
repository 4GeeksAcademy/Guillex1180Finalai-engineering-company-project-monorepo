"""
services/agent/tools/mcp_client.py — MCP Client wrapper for TrackFlow Agent.

Proporciona una interfaz síncrona para conectarse al MCP Server de TrackFlow
usando langchain-mcp-adapters (MultiServerMCPClient) con transporte SSE.

HITO 29: El agente reemplaza sus llamadas directas a TinyDB por llamadas
al MCP Server a través de este cliente.

Uso:
    from services.agent.tools.mcp_client import call_mcp_tool

    result = call_mcp_tool("incidents.get", {"incident_id": "TRF-0000001"})
    result = call_mcp_tool("incidents.list", {"status": "OPEN", "limit": 5})
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Optional

from langchain_mcp_adapters.client import MultiServerMCPClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Connection configuration
# ---------------------------------------------------------------------------

# Default MCP Server URL (configurable via env var)
_MCP_SERVER_URL = os.getenv(
    "MCP_SERVER_URL",
    "http://127.0.0.1:8001/sse",
)

# API token for auth (reuses same token as incidents_tools)
_MCP_API_TOKEN = os.getenv("MCP_API_TOKEN", os.getenv("AGENT_API_TOKEN", "")).strip()

# Timeout for individual tool calls (seconds)
_MCP_CALL_TIMEOUT = float(os.getenv("MCP_CALL_TIMEOUT", "10"))

# ---------------------------------------------------------------------------
# Singleton: one client, one connection, reused across calls
# ---------------------------------------------------------------------------

_client_instance: Optional[Any] = None
_tools_cache: Optional[list[Any]] = None


def _build_connection_config() -> dict[str, Any]:
    """Build the SSE connection config for MultiServerMCPClient.

    Returns a dict with key='trackflow' and value=SSEConnection dict.
    """
    headers: dict[str, str] = {}
    if _MCP_API_TOKEN:
        headers["Authorization"] = f"Bearer {_MCP_API_TOKEN}"

    return {
        "trackflow": {
            "transport": "sse",
            "url": _MCP_SERVER_URL,
            "headers": headers,
            "timeout": _MCP_CALL_TIMEOUT,
            "sse_read_timeout": _MCP_CALL_TIMEOUT * 2,
        }
    }


def _get_client() -> MultiServerMCPClient:
    """Get or create the singleton MCP client.

    The client is lazy-initialized and reused across calls.
    """
    global _client_instance, _tools_cache
    if _client_instance is not None:
        return _client_instance

    connections = _build_connection_config()
    logger.info(
        "Creating MCP client: url=%s, auth=%s",
        _MCP_SERVER_URL,
        "yes" if _MCP_API_TOKEN else "no",
    )
    _client_instance = MultiServerMCPClient(connections=connections)
    # Tools are loaded lazily on first call
    _tools_cache = None
    return _client_instance


# ---------------------------------------------------------------------------
# Synchronous tool call wrapper
# ---------------------------------------------------------------------------


def call_mcp_tool(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call an MCP tool synchronously and return its result.

    This is the main entry point for the agent. It uses asyncio.run()
    to execute the async MultiServerMCPClient workflow under the hood.

    Args:
        tool_name: Name of the tool to call (e.g. "incidents.get",
                  "incidents.list", "incidents.create", "incidents.update_status",
                  "inventory.search", "inventory.get_product").
        args: Dictionary of arguments to pass to the tool.

    Returns:
        Dictionary with tool result. Always includes "success" key.
        On failure, includes "error" and "message" keys.

    Example:
        >>> call_mcp_tool("incidents.get", {"incident_id": "TRF-0000001"})
        {"success": True, "data": {...}, "error": None}
    """
    logger.info("call_mcp_tool: %s %s", tool_name, args)
    try:
        result = asyncio.run(
            _async_call_tool(tool_name, args)
        )
        return result
    except ConnectionRefusedError:
        logger.error("MCP Server connection refused at %s", _MCP_SERVER_URL)
        return {
            "success": False,
            "data": None,
            "error": "service_unavailable",
            "message": "El servicio MCP de TrackFlow no está disponible en este momento.",
        }
    except OSError as e:
        logger.error("MCP Server connection error: %s", e)
        return {
            "success": False,
            "data": None,
            "error": "connection_error",
            "message": f"No se pudo conectar con el servicio MCP: {e}",
        }
    except Exception as e:
        logger.exception("Unexpected error in call_mcp_tool: %s %s", tool_name, e)
        return {
            "success": False,
            "data": None,
            "error": "unexpected_error",
            "message": f"Error inesperado al llamar la herramienta {tool_name}: {e}",
        }


async def _async_call_tool(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Async implementation: get tools from MCP, find the right one, call it.

    Each call creates a fresh session (MultiServerMCPClient creates a new
    session per tool call automatically).
    """
    client = _get_client()
    tools = await client.get_tools(server_name="trackflow")
    if not tools:
        logger.warning("No tools returned from MCP server")
        return {
            "success": False,
            "data": None,
            "error": "no_tools",
            "message": "El servidor MCP no expuso ninguna herramienta.",
        }

    # Find the matching tool by name
    matched_tool = None
    for tool in tools:
        if tool.name == tool_name:
            matched_tool = tool
            break

    if matched_tool is None:
        available = [t.name for t in tools]
        logger.warning("Tool '%s' not found. Available: %s", tool_name, available)
        return {
            "success": False,
            "data": None,
            "error": "tool_not_found",
            "message": f"Herramienta '{tool_name}' no encontrada. "
                       f"Disponibles: {', '.join(available)}",
        }

    # Clean args: remove None values so the tool gets only provided params
    clean_args = {k: v for k, v in args.items() if v is not None}

    logger.info("Invoking MCP tool '%s' with args: %s", tool_name, clean_args)

    # LangChain BaseTool.invoke() runs synchronously under the hood,
    # but we're already in an async context — use .ainvoke() to be safe
    try:
        result = await matched_tool.ainvoke(clean_args)
        logger.info("MCP tool '%s' returned: %s", tool_name, _truncate(str(result), 200))
    except Exception as e:
        logger.exception("Error invoking MCP tool '%s'", tool_name)
        return {
            "success": False,
            "data": None,
            "error": "invocation_error",
            "message": f"Error al ejecutar la herramienta {tool_name}: {e}",
        }

    # Parse result if it's a string
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            return {"success": True, "data": result, "error": None}

    # Normalize result to dict
    if not isinstance(result, dict):
        result = {"success": True, "data": result, "error": None}
    elif "success" not in result:
        result["success"] = True

    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _truncate(text: str, max_len: int) -> str:
    """Truncate text to max_len, appending '...' if needed."""
    if len(text) <= max_len:
        return text
    return text[:max_len] + "..."


# ---------------------------------------------------------------------------
# Module-level convenience wrappers (same interface as old direct tools)
# ---------------------------------------------------------------------------

# Note: These are NOT imported by the graph directly anymore.
# The graph uses call_mcp_tool() or the wrapper functions in incidents.py.
# They are kept here as reference for migrating other consumers.

__all__ = [
    "call_mcp_tool",
    "_MCP_SERVER_URL",
]