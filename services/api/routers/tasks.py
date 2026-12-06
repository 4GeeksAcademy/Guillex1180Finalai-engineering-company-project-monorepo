"""REST endpoint for async Celery task status polling (HITO 23).

Endpoints
---------
GET /tasks/{task_id}
    Return the current status and result of a Celery task.

The primary producer of Celery tasks is the reporting pipeline endpoint
(``POST /reporting/pipeline-runs``).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends

from services.api.security import get_current_user
from services.celery_app import celery_app

logger = logging.getLogger("uvicorn.error")

router = APIRouter(
    prefix="/tasks", tags=["tasks"], dependencies=[Depends(get_current_user)]
)


@router.get("/{task_id}")
async def get_task_status(task_id: str) -> dict:
    """Return the current status and result of an async Celery task.

    Status values follow Celery's lifecycle but are mapped to a stable set:
    - ``pending``  : task has not started yet (includes retry state)
    - ``started``  : task is currently being executed by a worker
    - ``success``  : task completed successfully
    - ``failure``  : task failed (all retries exhausted)

    On success, the ``result`` field contains the pipeline summary dict.
    On failure, the ``error`` field contains the error message.
    """
    result = celery_app.AsyncResult(task_id)

    status_map: dict[str, str] = {
        "PENDING": "pending",
        "RECEIVED": "pending",
        "STARTED": "started",
        "SUCCESS": "success",
        "FAILURE": "failure",
        "REVOKED": "failure",
        "RETRY": "pending",
    }

    status = status_map.get(result.state, "pending")

    payload: dict[str, Any] = {
        "task_id": task_id,
        "status": status,
    }

    if result.successful():
        payload["result"] = result.result
    elif result.failed():
        error = str(result.result) if result.result else "Unknown error"
        payload["error"] = error

    return payload
