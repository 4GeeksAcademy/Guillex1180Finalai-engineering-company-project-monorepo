# Nightly telemetry export

The nightly job is a separate Python process (`scripts/nightly_export.py`), not a FastAPI lifespan/background task. Docker Compose includes a `nightly-scheduler` service that runs `scripts/nightly_scheduler.py` in a dedicated container and launches the job as a subprocess. Start it with `docker compose up -d nightly-scheduler backend`. It shares the development SQLite volume with the backend, and therefore is configured only for this local stack; production should use the same external database URL as the API.

The Compose scheduler runs at 02:15 UTC daily by default. Override `NIGHTLY_EXPORT_HOUR_UTC` and `NIGHTLY_EXPORT_MINUTE_UTC` to change the UTC schedule. Alternatively, a host crontab can be used (set the deployment timezone to UTC):

```cron
15 2 * * * cd /app && /app/.venv/bin/python scripts/nightly_export.py >> /var/log/trackflow-nightly-export.log 2>&1
```

`TARGET_DATE=YYYY-MM-DD` optionally overrides yesterday UTC for an operator-triggered run. The job exports `data/raw/telemetry_YYYY-MM-DD.csv` only when absent, then invokes `services.reporting.pipeline_v2` as a child Python process. That pipeline stores weekly KPIs, so the job recomputes from Monday 00:00 UTC through the day after `TARGET_DATE` (week-to-date), preventing one day's data from overwriting the existing weekly aggregate with a partial result. The CSV is an audit snapshot; the reporting pipeline queries `telemetry_events` itself.

`job_runs` is orchestration state and is separate from the ETL's `pipeline_run_log`. A partial unique index on `job_name` where status is `processing` is the database-enforced lock, so distinct scheduler processes cannot both claim a run. Completed dates are skipped; failed dates may be retried. A concurrent/duplicate invocation logs a skip and exits successfully. An abrupt process/container termination (for example `SIGKILL` or host loss) cannot execute Python cleanup and may leave a `processing` row. Because `processing` is the required lock, inspect the row and confirm the old process is no longer running before an operator changes it to `failed`; never expire the lock automatically based only on age, since a valid long-running ETL could otherwise overlap. The job doesn't persist a separate cancellation status because the specified state machine has no such status.

Compose keeps the API and scheduler separate, but uses a **single SQLite database file** for local development. For production, set the same PostgreSQL `SUPABASE_DATABASE_URL` on both services and provision shared durable storage for the audit CSV if it must survive container replacement. Scheduling is configured in Compose; it is not enabled inside FastAPI or Railway's API process.

This repository's `services/Dockerfile` copies the monorepo root `scripts/` directory into the image. If rebuilding with a standalone service build context that does not provide that root build context, add the scripts copy to that image before starting the scheduler.

Example log lines:

```text
2026-02-04 02:15:00,000 [INFO] job=nightly_export status=processing target_date=2026-02-03 run_id=...
2026-02-04 02:15:04,000 [INFO] job=nightly_export status=completed target_date=2026-02-03 run_id=...
2026-02-04 02:15:00,000 [INFO] job=nightly_export status=skipped_locked target_date=2026-02-03
2026-02-04 02:15:04,000 [ERROR] job=nightly_export status=failed target_date=2026-02-03 run_id=...
```
