"""Tool for querying the TrackFlow incident management system.

Read-only: queries incident data via TinyDB (in-process) or HTTP.
Has explicit timeout and fallback response on failure.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from services.incidents_store import get_incident, list_incidents

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Typed contract
# ---------------------------------------------------------------------------

TOOL_TIMEOUT_SECONDS = 5  # explicit numeric timeout


class IncidentInput(BaseModel):
    """Input contract for the incident query tool."""

    model_config = ConfigDict(extra="forbid")

    incident_id: Optional[str] = Field(
        None,
        description="Specific incident ID to query (e.g. TRF-0000001). "
        "If provided, other filters are ignored.",
    )
    status: Optional[str] = Field(
        None,
        description="Filter by status: OPEN, CLOSED, or DISCARDED.",
    )
    category: Optional[str] = Field(
        None,
        description="Filter by category: LOST_PARCEL, DELAYED_DELIVERY, "
        "WRONG_ADDRESS, RETURN_REQUEST, or DAMAGE.",
    )
    country: Optional[str] = Field(
        None,
        description="Filter by country: US or ES.",
    )
    limit: int = Field(10, ge=1, le=50, description="Max results to return.")
    offset: int = Field(0, ge=0, description="Pagination offset.")


class IncidentRecord(BaseModel):
    """A single incident record returned by the tool."""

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


class IncidentOutput(BaseModel):
    """Output contract for the incident query tool."""

    model_config = ConfigDict(extra="forbid")

    success: bool
    data: list[IncidentRecord] = Field(default_factory=list)
    total: int = 0
    error: Optional[str] = None
    message: str = ""


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def query_incident_by_id(incident_id: str) -> IncidentOutput:
    """Query a single incident by its ID.

    Reads from the real TinyDB incident store — never simulated data.
    Has explicit timeout and fallback on failure.
    """
    logger.info(
        "[TOOL] query_incident_by_id: incident_id='%s'", incident_id)

    import signal

    class TimeoutError_(Exception):
        pass

    def _handler(signum, frame):
        raise TimeoutError_("Incident query timed out")

    original_handler = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(TOOL_TIMEOUT_SECONDS)

    try:
        incident = get_incident(incident_id)
        signal.alarm(0)

        if incident is None:
            return IncidentOutput(
                success=False,
                total=0,
                error="not_found",
                message=f"No se encontró el incidente {incident_id}.",
            )

        record = IncidentRecord(**incident)
        return IncidentOutput(
            success=True,
            data=[record],
            total=1,
            message=f"Incidente {incident_id} encontrado.",
        )

    except TimeoutError_:
        logger.error("[TOOL] query_incident_by_id TIMEOUT after %ds",
                     TOOL_TIMEOUT_SECONDS)
        return IncidentOutput(
            success=False,
            total=0,
            error="timeout",
            message="No pude confirmar el estado del ticket ahora mismo. "
            "El servicio de incidentes no respondió a tiempo.",
        )
    except Exception as e:
        logger.exception("[TOOL] query_incident_by_id error")
        return IncidentOutput(
            success=False,
            total=0,
            error="unexpected_error",
            message="No pude confirmar el estado de ese ticket ahora mismo. "
            "Ocurrió un error inesperado al consultar el sistema de incidentes.",
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, original_handler)


def search_incidents(
    status: str | None = None,
    category: str | None = None,
    country: str | None = None,
    limit: int = 10,
    offset: int = 0,
) -> IncidentOutput:
    """Search incidents with optional filters.

    Reads from the real TinyDB incident store — never simulated data.
    Has explicit timeout and fallback on failure.
    """
    logger.info(
        "[TOOL] search_incidents: status=%s category=%s country=%s",
        status, category, country,
    )

    import signal

    class TimeoutError_(Exception):
        pass

    def _handler(signum, frame):
        raise TimeoutError_("Incident search timed out")

    original_handler = signal.signal(signal.SIGALRM, _handler)
    signal.alarm(TOOL_TIMEOUT_SECONDS)

    try:
        items = list_incidents(
            status=status,
            category=category,
            country=country,
            limit=limit,
            offset=offset,
        )
        total = len(items)  # approximate, from the filtered list
        signal.alarm(0)

        # Use count_incidents for accurate total
        from services.incidents_store import count_incidents
        actual_total = count_incidents(
            status=status,
            category=category,
            country=country,
        )

        records = [IncidentRecord(**i) for i in items]

        return IncidentOutput(
            success=True,
            data=records,
            total=actual_total,
            message=f"Se encontraron {actual_total} incidentes "
            f"(mostrando {len(records)}).",
        )

    except TimeoutError_:
        logger.error("[TOOL] search_incidents TIMEOUT after %ds",
                     TOOL_TIMEOUT_SECONDS)
        return IncidentOutput(
            success=False,
            total=0,
            error="timeout",
            message="No pude consultar los incidentes ahora mismo. "
            "El servicio de incidentes no respondió a tiempo.",
        )
    except Exception as e:
        logger.exception("[TOOL] search_incidents error")
        return IncidentOutput(
            success=False,
            total=0,
            error="unexpected_error",
            message="No pude consultar los incidentes ahora mismo. "
            "Ocurrió un error inesperado.",
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, original_handler)