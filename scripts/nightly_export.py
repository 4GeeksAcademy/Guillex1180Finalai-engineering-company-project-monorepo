"""Export yesterday's telemetry snapshot and run the reporting ETL independently.

Schedule this module with a dedicated cron/container scheduler, never from the
FastAPI process. The CSV is an audit backup; the pipeline reads from the DB.
"""

from __future__ import annotations
from services.job_runner import (
    create_pending_run,
    finish_run,
    has_completed_for_date,
    has_processing_lock,
    start_run,
)
from services.api.database import create_db_and_tables, engine
from sqlalchemy import text

import csv
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


JOB_NAME = "nightly_export"
RAW_DIR = Path(os.getenv("NIGHTLY_EXPORT_RAW_DIR",
               PROJECT_ROOT / "data" / "raw"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] job=%(name)s %(message)s",
)
logger = logging.getLogger(JOB_NAME)


def resolve_target_date(value: str | None = None) -> date:
    """Resolve explicit TARGET_DATE or yesterday's UTC calendar date."""
    raw_value = value if value is not None else os.getenv("TARGET_DATE")
    if raw_value:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_value) is None:
            raise ValueError("TARGET_DATE must use YYYY-MM-DD format")
        try:
            return date.fromisoformat(raw_value)
        except ValueError as exc:
            raise ValueError("TARGET_DATE must use YYYY-MM-DD format") from exc
    return datetime.now(timezone.utc).date() - timedelta(days=1)


def export_telemetry_csv(target_date: date, *, db_engine=engine) -> Path:
    """Write one complete day of telemetry to CSV if its snapshot is absent."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    destination = RAW_DIR / f"telemetry_{target_date.isoformat()}.csv"
    if destination.exists():
        logger.info("status=export_skipped csv_exists=%s", destination)
        return destination

    start = datetime.combine(target_date, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    # A same-directory temporary file makes the final rename atomic. If a write
    # fails, no partial snapshot is left at the canonical path.
    temp_path: Path | None = None
    row_count = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            dir=RAW_DIR,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            writer = csv.writer(handle)
            with db_engine.connect() as connection:
                result = connection.execution_options(
                    stream_results=True
                ).execute(
                    text(
                        "SELECT * FROM telemetry_events "
                        "WHERE timestamp >= :start AND timestamp < :end "
                        "ORDER BY timestamp"
                    ),
                    {"start": start, "end": end},
                )
                writer.writerow(result.keys())
                while batch := result.fetchmany(1000):
                    for row in batch:
                        writer.writerow(
                            [
                                json.dumps(value, default=str)
                                if isinstance(value, (dict, list))
                                else value
                                for value in row
                            ]
                        )
                    row_count += len(batch)
        # Avoid replacing a snapshot another process may have created meanwhile.
        try:
            os.link(temp_path, destination)
        except FileExistsError:
            logger.info("status=export_skipped csv_exists=%s", destination)
        else:
            logger.info(
                "status=exported rows=%d csv=%s", row_count, destination
            )
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    return destination


def run_pipeline(target_date: date) -> None:
    """Run the weekly reporting ETL through the target day's UTC boundary.

    The available pipeline persists weekly aggregates. Feeding it just one day
    would overwrite an existing week with a partial daily aggregate. Recompute
    from Monday through the day after target_date so the stored row remains a
    week-to-date snapshot.
    """
    week_start = target_date - timedelta(days=target_date.weekday())
    start = datetime.combine(week_start, time.min, tzinfo=timezone.utc)
    end = datetime.combine(
        target_date + timedelta(days=1), time.min, tzinfo=timezone.utc
    )
    command = [
        sys.executable,
        "-m",
        "services.reporting.pipeline_v2",
        "--start-date",
        start.isoformat(),
        "--end-date",
        end.isoformat(),
    ]
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Pipeline subprocess exited {completed.returncode}: "
            f"{completed.stderr.strip() or completed.stdout.strip()}"
        )

    # The current pipeline handles ETL exceptions and returns status=error while
    # exiting zero, so check the CLI's JSON result as well as the exit code.
    decoder = json.JSONDecoder()
    payload: Any = None
    for position, character in enumerate(completed.stdout):
        if character != "{":
            continue
        try:
            candidate, _ = decoder.raw_decode(completed.stdout[position:])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and "status" in candidate:
            payload = candidate
    if payload is None:
        raise RuntimeError(
            "Pipeline did not return valid JSON; "
            f"stdout={completed.stdout[-2000:]!r}; stderr={completed.stderr[-2000:]!r}"
        )
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise RuntimeError(f"Pipeline reported failure: {payload!r}")


def run(target_date: date | None = None, *, db_engine=engine) -> bool:
    """Run a date once; return False for duplicate or locked invocations."""
    target = target_date or resolve_target_date()
    create_db_and_tables()

    if has_completed_for_date(JOB_NAME, target, db_engine=db_engine):
        logger.info("status=skipped_duplicate target_date=%s", target)
        return False
    if has_processing_lock(JOB_NAME, db_engine=db_engine):
        logger.info("status=skipped_locked target_date=%s", target)
        return False

    run_id = create_pending_run(JOB_NAME, target, db_engine=db_engine)
    if not start_run(run_id, db_engine=db_engine):
        logger.info("status=skipped_locked target_date=%s", target)
        return False

    logger.info("status=processing target_date=%s run_id=%s", target, run_id)
    terminal_state_saved = False
    try:
        export_telemetry_csv(target, db_engine=db_engine)
        run_pipeline(target)
        finish_run(run_id, "completed", db_engine=db_engine)
        terminal_state_saved = True
    except Exception as exc:
        try:
            finish_run(
                run_id, "failed", error_message=str(exc), db_engine=db_engine
            )
            terminal_state_saved = True
        except Exception:
            logger.exception(
                "status=failed_to_persist_failure run_id=%s", run_id)
        logger.exception(
            "status=failed target_date=%s run_id=%s", target, run_id)
        raise
    finally:
        if not terminal_state_saved:
            # A failed terminal DB write cannot be repaired from this process,
            # but log it explicitly instead of silently leaving a stale lock.
            logger.critical(
                "status=processing_lock_may_be_stale target_date=%s run_id=%s",
                target,
                run_id,
            )
    logger.info("status=completed target_date=%s run_id=%s", target, run_id)
    return True


def main() -> int:
    def mark_interrupted(signum, _frame):
        raise RuntimeError(f"Nightly job interrupted by signal {signum}")

    signal.signal(signal.SIGTERM, mark_interrupted)
    signal.signal(signal.SIGINT, mark_interrupted)
    try:
        run()
    except Exception:
        logger.exception("status=failed job execution aborted")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
