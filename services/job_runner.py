"""Persistence and state transitions for independently scheduled background jobs.

The ``processing`` state is also the distributed lock. A partial unique index
allows only one processing run per job name across SQLite and PostgreSQL.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal
from uuid import uuid4

from sqlalchemy import CheckConstraint, Index, exists, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from sqlmodel import Field, Session, SQLModel

from services.api.database import engine

JobStatus = Literal["pending", "processing", "completed", "failed"]


class JobRun(SQLModel, table=True):
    """One orchestration attempt for a scheduled job and target calendar date."""

    __tablename__ = "job_runs"  # type: ignore[assignment]
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name="ck_job_runs_status",
        ),
        Index("ix_job_runs_job_target_date", "job_name", "target_date"),
        Index(
            "uq_job_runs_one_processing_per_job",
            "job_name",
            unique=True,
            sqlite_where=text("status = 'processing'"),
            postgresql_where=text("status = 'processing'"),
        ),
    )

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    job_name: str = Field(nullable=False, index=True)
    target_date: date = Field(nullable=False)
    status: str = Field(default="pending", nullable=False, index=True)
    started_at: datetime | None = Field(default=None, nullable=True)
    finished_at: datetime | None = Field(default=None, nullable=True)
    error_message: str | None = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), nullable=False
    )


def has_processing_lock(job_name: str, *, db_engine=engine) -> bool:
    with Session(db_engine) as session:
        return session.exec(
            select(JobRun.id).where(
                JobRun.job_name == job_name,
                JobRun.status == "processing",
            ).limit(1)
        ).first() is not None


def has_completed_for_date(
    job_name: str, target_date: date, *, db_engine=engine
) -> bool:
    with Session(db_engine) as session:
        return session.exec(
            select(JobRun.id).where(
                JobRun.job_name == job_name,
                JobRun.target_date == target_date,
                JobRun.status == "completed",
            ).limit(1)
        ).first() is not None


def create_pending_run(
    job_name: str, target_date: date, *, db_engine=engine
) -> str:
    run = JobRun(job_name=job_name, target_date=target_date)
    with Session(db_engine) as session:
        session.add(run)
        session.commit()
        session.refresh(run)
    return run.id


def start_run(run_id: str, *, db_engine=engine) -> bool:
    """Atomically claim the processing lock; return False if another won."""
    try:
        with Session(db_engine) as session:
            completed_run = aliased(JobRun)
            result = session.execute(
                update(JobRun)
                .where(JobRun.id == run_id, JobRun.status == "pending")
                .where(
                    ~exists(
                        select(completed_run.id).where(
                            completed_run.job_name == JobRun.job_name,
                            completed_run.target_date == JobRun.target_date,
                            completed_run.status == "completed",
                        )
                    )
                )
                .values(
                    status="processing",
                    started_at=datetime.now(timezone.utc),
                )
            )
            if result.rowcount != 1:
                pending = session.get(JobRun, run_id)
                if pending is not None and pending.status == "pending":
                    session.delete(pending)
                    session.commit()
                else:
                    session.rollback()
                return False
            session.commit()
        return True
    except IntegrityError:
        # A competing process claimed the partial unique processing index.
        # Remove this attempt's pending row so aborted attempts do not linger.
        with Session(db_engine) as session:
            pending = session.get(JobRun, run_id)
            if pending is not None and pending.status == "pending":
                session.delete(pending)
                session.commit()
        return False


def finish_run(
    run_id: str,
    status: Literal["completed", "failed"],
    *,
    error_message: str | None = None,
    db_engine=engine,
) -> None:
    if status not in ("completed", "failed"):
        raise ValueError(f"Invalid terminal job status: {status}")
    with Session(db_engine) as session:
        run = session.get(JobRun, run_id)
        if run is None:
            raise LookupError(f"Job run {run_id} does not exist")
        if run.status != "processing":
            raise ValueError(f"Job run {run_id} is not processing")
        run.status = status
        run.finished_at = datetime.now(timezone.utc)
        run.error_message = error_message
        session.add(run)
        session.commit()
