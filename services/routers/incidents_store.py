"""REST endpoints for querying the persistent incident store.

Used by the LangGraph agent tool to read live incident data (read-only).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from services.api.security import CurrentUser
from services.incidents_store import (
    count_incidents,
    get_incident,
    list_incidents,
)

router = APIRouter(prefix="/api/incidents", tags=["incidents-store"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class IncidentRecord(BaseModel):
    """A single incident record — no PII exposed beyond what the CSV already stores."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    date: str
    country: str
    customer_type: str
    tracking_number: str
    carrier: str
    category: str
    description: str
    status: str
    satisfaction_score: str = ""


class IncidentListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[IncidentRecord]
    total: int
    offset: int
    limit: int


# ---------------------------------------------------------------------------
# Endpoints (read-only)
# ---------------------------------------------------------------------------


@router.get("", response_model=IncidentListResponse)
def list_incidents_endpoint(
    current_user: CurrentUser,
    status: Optional[str] = Query(None, description="Filter by status (OPEN, CLOSED, DISCARDED)"),
    category: Optional[str] = Query(None, description="Filter by category"),
    country: Optional[str] = Query(None, description="Filter by country (US, ES)"),
    limit: int = Query(20, ge=1, le=100, description="Max results"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
) -> IncidentListResponse:
    """List incidents with optional filters. Read-only: never creates data."""
    items = list_incidents(
        status=status,
        category=category,
        country=country,
        limit=limit,
        offset=offset,
    )
    total = count_incidents(
        status=status,
        category=category,
        country=country,
    )
    return IncidentListResponse(
        items=[IncidentRecord(**i) for i in items],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/{incident_id}", response_model=IncidentRecord)
def get_incident_endpoint(
    current_user: CurrentUser,
    incident_id: str,
) -> IncidentRecord:
    """Get a single incident by its ID (e.g. ``TRF-0000001``).

    Returns 404 if the incident does not exist.
    """
    incident = get_incident(incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    return IncidentRecord(**incident)