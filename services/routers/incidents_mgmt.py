"""REST endpoints for incident lifecycle management (create, update status).

Used by the MCP Server to manage tickets in the Incidents Manager.
Intentionally separate from the read-only ``incidents_store`` router
so auth requirements can differ per endpoint.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from services.api.security import CurrentUser
from services.incidents_store import (
    create_incident,
    get_incident,
    update_incident_status,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/incidents", tags=["incidents-mgmt"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class CreateIncidentRequest(BaseModel):
    """Payload for creating a new incident ticket."""

    model_config = ConfigDict(extra="forbid")

    date: str = Field(..., description="Date of the incident (YYYY-MM-DD)")
    country: str = Field(..., description="Country code: US or ES")
    customer_type: str = Field(..., description="Type of customer (e.g. INDIVIDUAL, BUSINESS)")
    tracking_number: str = Field(..., description="Tracking number of the parcel")
    carrier: str = Field(..., description="Carrier name")
    category: str = Field(
        ...,
        description="Incident category: LOST_PARCEL, DELAYED_DELIVERY, "
        "WRONG_ADDRESS, RETURN_REQUEST, or DAMAGE",
    )
    description: str = Field(..., description="Description of the incident")
    customer_email: Optional[str] = Field("", description="Customer email address")


class UpdateStatusRequest(BaseModel):
    """Payload for updating an incident's status."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(
        ...,
        description="New status: OPEN, CLOSED, or DISCARDED",
    )


class IncidentResponse(BaseModel):
    """A single incident record returned by the API."""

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
    customer_email: str = ""
    satisfaction_score: str = ""


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("", response_model=IncidentResponse, status_code=status.HTTP_201_CREATED)
def create_incident_endpoint(
    current_user: CurrentUser,
    body: CreateIncidentRequest,
) -> IncidentResponse:
    """Create a new incident ticket.

    Requires authentication. The incident ID is auto-generated (TRF-NNNNNNN).
    """
    record = create_incident(body.model_dump())
    logger.info(
        "Incident created by user %s: %s",
        current_user.get("sub", "unknown"),
        record["incident_id"],
    )
    return IncidentResponse(**record)


@router.patch("/{incident_id}/status", response_model=IncidentResponse)
def update_incident_status_endpoint(
    current_user: CurrentUser,
    incident_id: str,
    body: UpdateStatusRequest,
) -> IncidentResponse:
    """Update the status of an existing incident.

    Uses the lifecycle endpoint ``PATCH /api/incidents/{id}/status``.
    Valid statuses: OPEN, CLOSED, DISCARDED.
    """
    try:
        updated = update_incident_status(incident_id, body.status)
        logger.info(
            "Incident %s status updated to %s by user %s",
            incident_id,
            body.status,
            current_user.get("sub", "unknown"),
        )
        return IncidentResponse(**updated)
    except ValueError as e:
        # Distinguish between "not found" (404) and "invalid status" (422)
        msg = str(e)
        if "not found" in msg.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=msg,
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=msg,
        )