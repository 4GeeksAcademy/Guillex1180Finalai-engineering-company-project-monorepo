"""MCP tools for incident ticket management (create, read, update status).

All tools go through the Incidents Manager REST API (not TinyDB directly).
This ensures the MCP Server is decoupled from the storage implementation.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

# Default to localhost; override via env in production
_API_BASE_URL = os.getenv("TRACKFLOW_API_URL", "http://127.0.0.1:8000")


def _api_headers() -> dict[str, str]:
    """Build headers for API requests, including auth token if configured."""
    headers = {"Content-Type": "application/json"}
    token = os.getenv("MCP_API_TOKEN", os.getenv("AGENT_API_TOKEN", ""))
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def get_incident(incident_id: str, api_base: str = _API_BASE_URL) -> dict[str, Any]:
    """Get a single incident by its ID.

    Calls ``GET /api/incidents/{incident_id}`` on the Incidents Manager.

    Args:
        incident_id: The incident ID (e.g. TRF-0000001).
        api_base: Base URL of the TrackFlow API.

    Returns:
        The incident record as a dict.

    Raises:
        httpx.HTTPError: If the API call fails.
        ValueError: If the incident is not found.
    """
    url = f"{api_base}/api/incidents/{incident_id}"
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, headers=_api_headers())
        if resp.status_code == 404:
            raise ValueError(f"Incident {incident_id} not found.")
        resp.raise_for_status()
        return resp.json()


def list_incidents(
    status: Optional[str] = None,
    category: Optional[str] = None,
    country: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    api_base: str = _API_BASE_URL,
) -> dict[str, Any]:
    """List incidents with optional filters.

    Calls ``GET /api/incidents`` on the Incidents Manager.

    Args:
        status: Filter by status (OPEN, CLOSED, DISCARDED).
        category: Filter by category.
        country: Filter by country (US, ES).
        limit: Max results.
        offset: Pagination offset.
        api_base: Base URL of the TrackFlow API.

    Returns:
        Response dict with ``items``, ``total``, ``offset``, ``limit`` keys.
    """
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if status:
        params["status"] = status
    if category:
        params["category"] = category
    if country:
        params["country"] = country

    url = f"{api_base}/api/incidents"
    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, params=params, headers=_api_headers())
        resp.raise_for_status()
        return resp.json()


def create_incident(record: dict[str, Any], api_base: str = _API_BASE_URL) -> dict[str, Any]:
    """Create a new incident ticket.

    Calls ``POST /api/incidents`` on the Incidents Manager.
    The incident ID is auto-generated (TRF-NNNNNNN).

    Args:
        record: Dict with keys: date, country, customer_type, tracking_number,
                carrier, category, description, customer_email (optional).
        api_base: Base URL of the TrackFlow API.

    Returns:
        The created incident record with its assigned ``incident_id``.
    """
    url = f"{api_base}/api/incidents"
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(url, json=record, headers=_api_headers())
        resp.raise_for_status()
        return resp.json()


def update_incident_status(
    incident_id: str,
    new_status: str,
    api_base: str = _API_BASE_URL,
) -> dict[str, Any]:
    """Update the status of an incident ticket.

    Calls ``PATCH /api/incidents/{incident_id}/status`` on the Incidents Manager.
    Valid statuses: OPEN, CLOSED, DISCARDED.

    Args:
        incident_id: The incident ID (e.g. TRF-0000001).
        new_status: The new status value.
        api_base: Base URL of the TrackFlow API.

    Returns:
        The updated incident record.
    """
    url = f"{api_base}/api/incidents/{incident_id}/status"
    with httpx.Client(timeout=10.0) as client:
        resp = client.patch(url, json={"status": new_status}, headers=_api_headers())
        if resp.status_code == 404:
            raise ValueError(f"Incident {incident_id} not found.")
        if resp.status_code == 422:
            detail = resp.json().get("detail", "Invalid status value")
            raise ValueError(detail)
        resp.raise_for_status()
        return resp.json()