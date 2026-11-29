from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import DateTime
from sqlalchemy.dialects import postgresql

from services.reporting import pipeline_v2


def test_parse_utc_datetime_normalizes_offsets_and_naive_values():
    assert pipeline_v2._parse_utc_datetime("2026-01-02T03:00:00+03:00") == datetime(
        2026, 1, 2, 0, 0, tzinfo=timezone.utc
    )
    assert pipeline_v2._parse_utc_datetime("2026-01-02T00:00:00") == datetime(
        2026, 1, 2, 0, 0, tzinfo=timezone.utc
    )


def test_extract_binds_aware_datetime_parameters_for_postgresql(monkeypatch):
    captured: dict = {}

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(pipeline_v2.engine, "connect", lambda: Connection())

    def fake_read_sql(statement, _connection, *, params):
        captured["statement"] = statement
        captured["params"] = params
        return pipeline_v2.pd.DataFrame()

    monkeypatch.setattr(pipeline_v2.pd, "read_sql", fake_read_sql)
    pipeline_v2.extract_business_events.fn(
        "2026-01-01T03:00:00+03:00", "2026-01-02T00:00:00+00:00"
    )

    statement = captured["statement"]
    assert isinstance(statement._bindparams["start_date"].type, DateTime)
    assert statement._bindparams["start_date"].type.timezone is True
    assert isinstance(statement._bindparams["end_date"].type, DateTime)
    assert statement._bindparams["end_date"].type.timezone is True
    assert captured["params"] == {
        "start_date": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "end_date": datetime(2026, 1, 2, tzinfo=timezone.utc),
    }
    # Compile against the target dialect to ensure SQLAlchemy resolves typed
    # binds for PostgreSQL instead of leaving them as untyped VARCHAR values.
    statement.compile(dialect=postgresql.dialect())


def test_pipeline_run_log_uses_datetime_typed_bind_parameters(monkeypatch):
    captured: dict = {}

    class FakeSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement):
            captured["statement"] = statement

        def commit(self):
            pass

    monkeypatch.setattr(pipeline_v2, "Session", FakeSession)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 2, tzinfo=timezone.utc)
    pipeline_v2.log_pipeline_run.fn(start, end, 1, "success")

    statement = captured["statement"]
    for name in ("start_time", "end_time", "created_at"):
        bind_type = statement._bindparams[name].type
        assert isinstance(bind_type, DateTime)
        assert bind_type.timezone is True
    assert isinstance(statement._bindparams["created_at"].value, datetime)
    statement.compile(dialect=postgresql.dialect())
