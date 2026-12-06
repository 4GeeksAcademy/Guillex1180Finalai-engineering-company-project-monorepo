'use client';

import { useEffect, useState } from 'react';
import ProtectedPage from '@/components/ProtectedPage';
import Feedback from '@/components/Feedback';
import {
  getTelemetryReport,
  type TelemetryReport,
} from '@/lib/telemetry-report';

function formatPeriod(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('es-ES', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

export default function TelemetryReportPage() {
  const [report, setReport] = useState<TelemetryReport | null>(null);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  async function loadReport() {
    setLoading(true);
    setError('');
    try {
      setReport(await getTelemetryReport(startDate || undefined, endDate || undefined));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo cargar el reporte de telemetría.');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadReport();
  }, []);

  const volumeRows = report?.metrics.volume_by_type_and_day ?? [];
  const errorRows = report?.metrics.error_rate_by_day ?? [];
  const latencyRows = report?.metrics.api_latency_stats ?? [];
  const authRows = report?.metrics.auth_failure_rate ?? [];
  const maxVolume = Math.max(...volumeRows.map((row) => row.count), 1);

  return (
    <ProtectedPage>
      <div>
        <p className="text-sm font-semibold uppercase tracking-wider text-blue-700">TrackFlow · Ingeniería</p>
        <h1 className="mt-1 text-3xl font-bold">Reporte técnico de telemetría</h1>
        <p className="mt-2 max-w-3xl text-slate-600">
          Visibilidad operacional sobre volumen de eventos, errores, latencia y fallos de autenticación.
        </p>
      </div>

      <section className="mt-6 border-y border-slate-200 py-5" aria-label="Filtros del reporte">
        <div className="flex flex-wrap items-end gap-4">
          <label className="flex flex-col gap-1 text-sm font-medium text-slate-700">
            Fecha inicial
            <input
              type="date"
              value={startDate}
              onChange={(event) => setStartDate(event.target.value)}
              className="rounded-lg border border-slate-300 px-3 py-2 text-slate-900"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm font-medium text-slate-700">
            Fecha final
            <input
              type="date"
              value={endDate}
              onChange={(event) => setEndDate(event.target.value)}
              className="rounded-lg border border-slate-300 px-3 py-2 text-slate-900"
            />
          </label>
          <button
            type="button"
            onClick={() => void loadReport()}
            disabled={loading}
            className="rounded-lg bg-blue-700 px-5 py-2.5 font-semibold text-white hover:bg-blue-800 disabled:bg-slate-400"
          >
            {loading ? 'Cargando…' : 'Actualizar reporte'}
          </button>
        </div>
      </section>

      {loading && <p className="mt-6 text-sm text-slate-500" role="status">Preparando métricas…</p>}
      {error && <div className="mt-6"><Feedback kind="error">{error}</Feedback></div>}

      {!loading && report && (
        <>
          <p className="mt-5 text-sm text-slate-600">
            Período: <span className="font-medium text-slate-900">{formatPeriod(report.period.from)} – {formatPeriod(report.period.to)}</span>
          </p>

          <section className="mt-5 grid gap-5 lg:grid-cols-2" aria-label="Métricas de telemetría">
            <article className="border border-slate-200 bg-white p-5">
              <h2 className="text-lg font-semibold">Eventos por tipo y día</h2>
              {volumeRows.length === 0 ? (
                <p className="mt-4 text-sm text-slate-500">No hay eventos en el período.</p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr><th className="py-2">Tipo</th><th>Fecha</th><th>Volumen</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {volumeRows.map((row) => (
                        <tr key={`${row.event_type}-${row.date}`}>
                          <td className="py-3 font-medium">{row.event_type}</td>
                          <td>{row.date}</td>
                          <td>
                            <div className="flex items-center gap-2">
                              <div className="h-2 min-w-16 max-w-32 flex-1 bg-slate-100">
                                <div className="h-2 bg-blue-600" style={{ width: `${(row.count / maxVolume) * 100}%` }} />
                              </div>
                              <span className="w-10 text-right tabular-nums">{row.count}</span>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </article>

            <article className="border border-slate-200 bg-white p-5">
              <h2 className="text-lg font-semibold">Tasa de error diaria</h2>
              {errorRows.length === 0 ? (
                <p className="mt-4 text-sm text-slate-500">No hay datos de error en el período.</p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr><th className="py-2">Fecha</th><th>Errores</th><th>Total</th><th>Tasa</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {errorRows.map((row) => (
                        <tr key={row.date}><td className="py-3 font-medium">{row.date}</td><td>{row.errors}</td><td>{row.total_events}</td><td>{row.error_rate_pct}%</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </article>

            <article className="border border-slate-200 bg-white p-5">
              <h2 className="text-lg font-semibold">Latencia de API</h2>
              {latencyRows.length === 0 ? (
                <p className="mt-4 text-sm text-slate-500">No hay muestras de latencia en el período.</p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr><th className="py-2">Fecha</th><th>Media</th><th>P95</th><th>P99</th><th>Muestras</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {latencyRows.map((row) => (
                        <tr key={row.date}><td className="py-3 font-medium">{row.date}</td><td>{row.avg_ms} ms</td><td>{row.p95_ms} ms</td><td>{row.p99_ms} ms</td><td>{row.samples}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </article>

            <article className="border border-slate-200 bg-white p-5">
              <h2 className="text-lg font-semibold">Fallos de autenticación</h2>
              {authRows.length === 0 ? (
                <p className="mt-4 text-sm text-slate-500">No hay intentos de acceso en el período.</p>
              ) : (
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                      <tr><th className="py-2">Fecha</th><th>Intentos</th><th>Fallos</th><th>Tasa</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {authRows.map((row) => (
                        <tr key={row.date}><td className="py-3 font-medium">{row.date}</td><td>{row.attempts}</td><td>{row.failures}</td><td>{row.failure_rate_pct}%</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </article>
          </section>
        </>
      )}
    </ProtectedPage>
  );
}
