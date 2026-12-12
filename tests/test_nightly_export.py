"""Tests for the independent nightly telemetry orchestration job."""

from __future__ import annotations

import csv
import json
import logging
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session, SQLModel, select

from scripts import nightly_export
from scripts import nightly_scheduler
from services.api.models import TelemetryRecord  # noqa: F401 - register table metadata
from services.job_runner import JobRun, has_completed_for_date, has_processing_lock


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'jobs.db'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _runs(engine):
    with Session(engine) as session:
        return list(session.exec(select(JobRun)).all())


def test_resolve_target_date_uses_environment_and_utc_yesterday(monkeypatch):
    monkeypatch.setenv("TARGET_DATE", "2026-02-03")
    assert nightly_export.resolve_target_date() == date(2026, 2, 3)
    assert nightly_export.resolve_target_date("2026-02-04") == date(2026, 2, 4)
    monkeypatch.delenv("TARGET_DATE")
    assert nightly_export.resolve_target_date() == (
        datetime.now(timezone.utc).date() - timedelta(days=1)
    )


def test_export_csv_is_date_filtered_and_not_overwritten(tmp_path, db_engine, monkeypatch):
    raw_dir = tmp_path / "raw"
    monkeypatch.setattr(nightly_export, "RAW_DIR", raw_dir)
    target = date(2026, 2, 3)
    start = datetime.combine(target, time.min, tzinfo=timezone.utc)
    with db_engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO telemetry_events (id, timestamp, service, event_type, level, tags)
                VALUES (:id, :timestamp, 'api', 'test', 'info', '{}')
            """),
            {"id": "inside", "timestamp": start + timedelta(hours=8)},
        )
        connection.execute(
            text("""
                INSERT INTO telemetry_events (id, timestamp, service, event_type, level, tags)
                VALUES (:id, :timestamp, 'api', 'test', 'info', '{}')
            """),
            {"id": "outside", "timestamp": start + timedelta(days=1)},
        )

    path = nightly_export.export_telemetry_csv(target, db_engine=db_engine)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert path.name == "telemetry_2026-02-03.csv"
    assert [row["id"] for row in rows] == ["inside"]
    path.write_text("preserve snapshot", encoding="utf-8")
    nightly_export.export_telemetry_csv(target, db_engine=db_engine)
    assert path.read_text(encoding="utf-8") == "preserve snapshot"


def test_success_and_duplicate_are_idempotent(db_engine, monkeypatch):
    target = date(2026, 2, 3)
    monkeypatch.setattr(
        nightly_export, "ensure_reporting_tables", lambda: None)
    exports: list[date] = []
    pipelines: list[date] = []
    monkeypatch.setattr(
        nightly_export, "export_telemetry_csv", lambda d, **kw: exports.append(
            d)
    )
    monkeypatch.setattr(
        nightly_export, "run_pipeline", lambda d: pipelines.append(d)
    )

    assert nightly_export.run(target, db_engine=db_engine) is True
    assert nightly_export.run(target, db_engine=db_engine) is False
    rows = _runs(db_engine)
    assert [row.status for row in rows] == ["completed"]
    assert rows[0].target_date == target
    assert rows[0].started_at is not None and rows[0].finished_at is not None
    assert exports == pipelines == [target]
    assert has_completed_for_date(
        nightly_export.JOB_NAME, target, db_engine=db_engine
    )


def test_pipeline_failure_transitions_to_failed_and_can_retry(db_engine, monkeypatch):
    target = date(2026, 2, 3)
    monkeypatch.setattr(
        nightly_export, "ensure_reporting_tables", lambda: None)
    monkeypatch.setattr(
        nightly_export, "export_telemetry_csv", lambda *args, **kwargs: None
    )

    def fail_pipeline(_target):
        raise RuntimeError("etl boom")

    monkeypatch.setattr(nightly_export, "run_pipeline", fail_pipeline)
    with pytest.raises(RuntimeError, match="etl boom"):
        nightly_export.run(target, db_engine=db_engine)
    row = _runs(db_engine)[0]
    assert row.status == "failed"
    assert row.error_message == "etl boom"
    assert row.finished_at is not None
    assert not has_processing_lock(
        nightly_export.JOB_NAME, db_engine=db_engine)

    monkeypatch.setattr(nightly_export, "run_pipeline", lambda _target: None)
    assert nightly_export.run(target, db_engine=db_engine) is True
    assert sorted(row.status for row in _runs(
        db_engine)) == ["completed", "failed"]


def test_success_state_persistence_failure_is_recorded_as_failed(
    db_engine, monkeypatch
):
    target = date(2026, 2, 3)
    monkeypatch.setattr(
        nightly_export, "ensure_reporting_tables", lambda: None)
    monkeypatch.setattr(
        nightly_export, "export_telemetry_csv", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(nightly_export, "run_pipeline", lambda _target: None)
    persist = nightly_export.finish_run

    def fail_completed(run_id, status, **kwargs):
        if status == "completed":
            raise RuntimeError("completed commit failed")
        return persist(run_id, status, **kwargs)

    monkeypatch.setattr(nightly_export, "finish_run", fail_completed)
    with pytest.raises(RuntimeError, match="completed commit failed"):
        nightly_export.run(target, db_engine=db_engine)

    row = _runs(db_engine)[0]
    assert row.status == "failed"
    assert row.error_message == "completed commit failed"
    assert row.finished_at is not None


def test_pipeline_uses_week_to_date_utc_range(monkeypatch):
    captured = {}
    monkeypatch.setattr(nightly_export, "PROJECT_ROOT",
                        nightly_export.PROJECT_ROOT)

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"status": "success"}),
            stderr="",
        )

    monkeypatch.setattr(nightly_export.subprocess, "run", fake_run)
    nightly_export.run_pipeline(date(2026, 2, 4))  # Wednesday

    command = captured["command"]
    start_arg = command[command.index("--start-date") + 1]
    end_arg = command[command.index("--end-date") + 1]
    assert datetime.fromisoformat(start_arg) == datetime(
        2026, 2, 2, tzinfo=timezone.utc
    )
    assert datetime.fromisoformat(end_arg) == datetime(
        2026, 2, 5, tzinfo=timezone.utc
    )
    assert captured["kwargs"]["cwd"] == nightly_export.PROJECT_ROOT


def test_pipeline_rejects_error_json_even_when_subprocess_exits_zero(monkeypatch):
    monkeypatch.setattr(
        nightly_export.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"status": "error", "message": "etl failed"}),
            stderr="",
        ),
    )
    with pytest.raises(RuntimeError, match="Pipeline reported failure"):
        nightly_export.run_pipeline(date(2026, 2, 4))


def test_scheduler_next_run_uses_utc_and_rolls_over_after_scheduled_time():
    now = datetime(2026, 2, 4, 2, 15, tzinfo=timezone.utc)
    assert nightly_scheduler.next_run(now, hour=2, minute=15) == datetime(
        2026, 2, 5, 2, 15, tzinfo=timezone.utc
    )
    assert nightly_scheduler.next_run(
        datetime(2026, 2, 4, 2, 14, tzinfo=timezone.utc), hour=2, minute=15
    ) == datetime(2026, 2, 4, 2, 15, tzinfo=timezone.utc)


def test_failure_to_persist_terminal_state_is_critical(db_engine, monkeypatch, caplog):
    target = date(2026, 2, 3)
    monkeypatch.setattr(
        nightly_export, "ensure_reporting_tables", lambda: None)
    monkeypatch.setattr(
        nightly_export, "export_telemetry_csv", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(nightly_export, "run_pipeline", lambda _target: None)

    def fail_finish(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(nightly_export, "finish_run", fail_finish)
    with caplog.at_level(logging.CRITICAL, logger=nightly_export.JOB_NAME):
        with pytest.raises(RuntimeError, match="database unavailable"):
            nightly_export.run(target, db_engine=db_engine)

    assert "status=processing_lock_may_be_stale" in caplog.text


def test_main_interruption_signal_handler_records_failure(monkeypatch):
    handlers = {}

    def capture_signal(signum, handler):
        handlers[signum] = handler

    monkeypatch.setattr(signal, "signal", capture_signal)

    def fake_run():
        handlers[signal.SIGTERM](signal.SIGTERM, None)

    monkeypatch.setattr(nightly_export, "run", fake_run)
    assert nightly_export.main() == 1


def test_partial_unique_index_only_allows_one_processing_run(db_engine):
    from services.job_runner import create_pending_run, finish_run, start_run

    ids = [
        create_pending_run(
            nightly_export.JOB_NAME, date(2026, 2, day), db_engine=db_engine
        )
        for day in (3, 4)
    ]
    barrier = threading.Barrier(2)

    def claim(run_id):
        barrier.wait()
        return start_run(run_id, db_engine=db_engine)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, ids))
    assert sorted(results) == [False, True]
    assert has_processing_lock(nightly_export.JOB_NAME, db_engine=db_engine)

    processing = next(row for row in _runs(db_engine)
                      if row.status == "processing")
    finish_run(processing.id, "completed", db_engine=db_engine)
    assert not has_processing_lock(
        nightly_export.JOB_NAME, db_engine=db_engine)


def test_delayed_same_date_claim_cannot_rerun_completed_date(db_engine):
    from services.job_runner import create_pending_run, finish_run, start_run

    target = date(2026, 2, 3)
    first = create_pending_run(
        nightly_export.JOB_NAME, target, db_engine=db_engine
    )
    delayed_duplicate = create_pending_run(
        nightly_export.JOB_NAME, target, db_engine=db_engine
    )

    assert start_run(first, db_engine=db_engine)
    finish_run(first, "completed", db_engine=db_engine)
    assert not start_run(delayed_duplicate, db_engine=db_engine)
    assert has_completed_for_date(
        nightly_export.JOB_NAME, target, db_engine=db_engine
    )
    assert all(row.id != delayed_duplicate for row in _runs(db_engine))
