import { defineRailway, project, service, volume } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "trackflow-api";
export default defineRailway(() => {
  const dataVolume = volume("trackflow-api-volume", {
    sizeMB: 500,
    region: "iad",
  });
  const trackflowApi = service("trackflow-api", {
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile", buildEnvironment: "V3" },
    start: "sh -c 'exec uvicorn services.api.main:app --host 0.0.0.0 --port ${PORT}'",
    healthcheck: "/health",
    healthcheckTimeout: 300,
    preDeploy: "mkdir -p /data",
    replicas: { "iad": 1 },
    volumeMounts: { "/data": dataVolume },
  });

  const trackflowApplication = service("trackflow-application", {
    build: { builder: "DOCKERFILE", dockerfilePath: "uis/Dockerfile", buildEnvironment: "V3" },
    replicas: { "iad": 1 },
  });

  // Run exactly one scheduler process. Its CSV audit snapshots use a dedicated
  // persistent volume because Railway volumes are service-scoped.
  const nightlyVolume = volume("trackflow-nightly-volume", {
    sizeMB: 500,
    region: "iad",
  });
  const trackflowNightlyScheduler = service("trackflow-nightly-scheduler", {
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile", buildEnvironment: "V3" },
    start: "sh -c 'test -n \"$SUPABASE_DATABASE_URL\" || { echo \"SUPABASE_DATABASE_URL is required; refusing to run scheduler with local SQLite\"; exit 1; }; exec python scripts/nightly_scheduler.py'",
    replicas: { "iad": 1 },
    volumeMounts: { "/data": nightlyVolume },
  });

  // Redis — message broker for Celery (HITO 23)
  const redisService = service("Redis", {
    image: "redis:8.2",
    replicas: { "iad": 1 },
  });

  // Celery worker — async task execution (HITO 23)
  const celeryWorkerVolume = volume("trackflow-celery-worker-volume", {
    sizeMB: 500,
    region: "iad",
  });
  const trackflowCeleryWorker = service("trackflow-celery-worker", {
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile", buildEnvironment: "V3" },
    start: "sh -c 'exec python -m celery -A services.celery_app worker --loglevel=info --concurrency=2'",
    replicas: { "iad": 1 },
    volumeMounts: { "/data": celeryWorkerVolume },
  });

  return project("trackflow", {
    variables: { managed: false },
    resources: [
      trackflowApi,
      trackflowApplication,
      trackflowNightlyScheduler,
      redisService,
      trackflowCeleryWorker,
      dataVolume,
      nightlyVolume,
      celeryWorkerVolume,
    ],
  });
});
