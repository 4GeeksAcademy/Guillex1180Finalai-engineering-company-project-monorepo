import { getAccessToken } from './auth';

const API_BASE = (process.env.NEXT_PUBLIC_INVENTORY_API_URL ?? '/trackflow-api').replace(/\/$/, '');

export type VolumeRow = {
  event_type: string;
  date: string;
  count: number;
};

export type ErrorRateRow = {
  date: string;
  total_events: number;
  errors: number;
  error_rate_pct: number;
};

export type LatencyRow = {
  date: string;
  avg_ms: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  samples: number;
};

export type AuthFailureRow = {
  date: string;
  attempts: number;
  failures: number;
  failure_rate_pct: number;
};

export type TelemetryReport = {
  period: {
    from: string;
    to: string;
  };
  metrics: {
    volume_by_type_and_day: VolumeRow[];
    error_rate_by_day: ErrorRateRow[];
    api_latency_stats: LatencyRow[];
    auth_failure_rate: AuthFailureRow[];
  };
};

export class TelemetryReportError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
    this.name = 'TelemetryReportError';
  }
}

export async function getTelemetryReport(startDate?: string, endDate?: string): Promise<TelemetryReport> {
  const params = new URLSearchParams();
  if (startDate) params.set('start_date', startDate);
  if (endDate) params.set('end_date', endDate);

  const token = getAccessToken();
  const headers = new Headers({ Accept: 'application/json' });
  if (token) headers.set('Authorization', `Bearer ${token}`);

  let response: Response;
  try {
    const query = params.toString();
    response = await fetch(`${API_BASE}/telemetry/report${query ? `?${query}` : ''}`, {
      headers,
      cache: 'no-store',
    });
  } catch {
    throw new TelemetryReportError(0, 'No se pudo conectar con el servicio de telemetría.');
  }

  if (!response.ok) {
    throw new TelemetryReportError(
      response.status,
      response.status === 401
        ? 'Tu sesión ha caducado. Inicia sesión nuevamente.'
        : 'No se pudo cargar el reporte técnico de telemetría.',
    );
  }

  return await response.json() as TelemetryReport;
}
