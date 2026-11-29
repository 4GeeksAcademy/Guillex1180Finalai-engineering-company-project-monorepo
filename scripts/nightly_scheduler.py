"""UTC scheduler for the standalone nightly export job.

This process is intended to run in a dedicated container, separate from the
FastAPI process. It starts the job once per UTC day at the configured hour and
minute, then waits for the next scheduled run.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
JOB_SCRIPT = PROJECT_ROOT / "scripts" / "nightly_export.py"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] job=nightly_scheduler %(message)s",
)
logger = logging.getLogger("nightly_scheduler")


def next_run(now: datetime, *, hour: int, minute: int) -> datetime:
    """Return the next scheduled time in UTC, requiring an aware datetime."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("schedule hour/minute is outside the valid range")
    current = now.astimezone(timezone.utc)
    scheduled = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if scheduled <= current:
        scheduled += timedelta(days=1)
    return scheduled


def serve() -> None:
    """Wait between executions and run the nightly job in a child process."""
    hour = int(os.getenv("NIGHTLY_EXPORT_HOUR_UTC", "2"))
    minute = int(os.getenv("NIGHTLY_EXPORT_MINUTE_UTC", "15"))
    # Validate configuration before entering the long-running loop.
    next_run(datetime.now(timezone.utc), hour=hour, minute=minute)
    logger.info("status=started schedule=%02d:%02d_utc", hour, minute)

    while True:
        scheduled = next_run(datetime.now(timezone.utc), hour=hour, minute=minute)
        delay = max(0.0, (scheduled - datetime.now(timezone.utc)).total_seconds())
        logger.info("status=waiting next_run=%s", scheduled.isoformat())
        time.sleep(delay)
        logger.info("status=starting target=previous_utc_day")
        try:
            result = subprocess.run(
                [sys.executable, str(JOB_SCRIPT)],
                cwd=PROJECT_ROOT,
                check=False,
            )
            if result.returncode != 0:
                logger.error("status=failed exit_code=%d", result.returncode)
            else:
                logger.info("status=finished exit_code=0")
        except Exception:
            logger.exception("status=failed to launch nightly job")


if __name__ == "__main__":
    serve()
