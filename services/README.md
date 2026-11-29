# `services` folder

This folder contains **all the backend services** (APIs and background workers) related to the company for the cross-functional AI Engineering project.

Each subfolder inside `services/` must correspond to **one specific service** (for example: `admin-api`, `data-processor-worker`) and include its own technical and functional documentation.

- **Main purpose**: to centralize all the backend logic, APIs, and queue consumers that support the company's use cases.
- **Recommendation**: document in this file (or in sub-READMEs) the services you add, their objective, the technology used, and how to run them.

> _Spanish version: [README.es.md](./README.es.md)._

## Services in this monorepo

| Service               | Description                                                                  | How to run                                                                                  |
| --------------------- | ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| **FastAPI API**       | Main REST API (TrackFlow inventory, telemetry, reporting, auth)              | `uvicorn services.api.main:app` or via `docker-compose up backend`                          |
| **Celery Worker**     | Async task queue — runs heavy operations (ETL pipeline) via Celery + Redis   | `celery -A services.celery_app worker --loglevel=info` or `docker-compose up celery-worker` |
| **Nightly Scheduler** | Standalone scheduler that triggers the nightly telemetry export at 02:15 UTC | `python scripts/nightly_scheduler.py` or `docker-compose up nightly-scheduler`              |

### Celery (HITO 23)

The async task system uses **Celery** with **Redis** as broker and result backend.

#### Task: `run_reporting_pipeline`

- **File**: `services/celery_app.py`
- **Purpose**: Executes the Prefect ETL pipeline (extract → transform → load) asynchronously.
- **Triggered by**: `POST /reporting/pipeline-runs` (returns `202 Accepted` with `task_id`).
- **Status polling**: `GET /tasks/{task_id}` returns `pending` / `started` / `success` / `failure`.
- **Retry policy**: 3 retries with exponential backoff (30s → 60s → 120s + jitter).
- **Dead Letter Queue (DLQ)**: After 3 failed attempts, the task is recorded in `dead_letter_entry` table with `task_id`, attempt number, and error message.

#### How to start the worker

```bash
# Standalone (needs Redis running)
celery -A services.celery_app worker --loglevel=info

# With Docker Compose (recommended)
docker-compose up celery-worker
```

#### How to start Flower (monitoring dashboard)

```bash
# Standalone (needs Redis running)
celery -A services.celery_app flower --port=5555

# With Docker Compose (recommended)
docker-compose up flower
# → Open http://localhost:5555
```
