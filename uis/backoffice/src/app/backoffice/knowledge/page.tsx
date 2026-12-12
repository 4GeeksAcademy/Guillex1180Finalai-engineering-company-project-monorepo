'use client';

import { type FormEvent, useState } from 'react';
import Feedback from '@/components/Feedback';
import ProtectedPage from '@/components/ProtectedPage';

const API_BASE = (process.env.NEXT_PUBLIC_INVENTORY_API_URL ?? '/trackflow-api').replace(/\/$/, '');

type ChunkResult = {
  text: string;
  source: string;
  score: number;
};

type QueryResponse = {
  question: string;
  answer: string;
  sources: ChunkResult[];
  latency_ms: number;
};

export default function KnowledgePage() {
  const [question, setQuestion] = useState('');
  const [response, setResponse] = useState<QueryResponse | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const q = question.trim();
    if (!q) return;

    setLoading(true);
    setError('');
    setResponse(null);

    try {
      const res = await fetch(`${API_BASE}/knowledge/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: q, k: 5, min_score: 0.2 }),
      });

      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail ?? `Error ${res.status}: ${res.statusText}`);
      }

      const data: QueryResponse = await res.json();
      setResponse(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'No se pudo consultar la base de conocimiento.');
    } finally {
      setLoading(false);
    }
  }

  return (
    <ProtectedPage>
      <div>
        <p className="text-sm font-semibold uppercase tracking-wider text-blue-700">TrackFlow · Base de Conocimiento</p>
        <h1 className="mt-1 text-3xl font-bold">Consulta RAG</h1>
        <p className="mt-2 max-w-3xl text-slate-600">
          Haz preguntas en lenguaje natural sobre las políticas, procesos y operaciones de TrackFlow.
          El sistema buscará en la base de conocimiento y generará una respuesta con las fuentes utilizadas.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="mt-6">
        <div className="flex gap-3">
          <input
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ej: ¿Cuál es la política de devoluciones?"
            className="flex-1 rounded-lg border border-slate-300 px-4 py-3 text-sm shadow-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-200"
            disabled={loading}
          />
          <button
            type="submit"
            disabled={loading || !question.trim()}
            className="rounded-lg bg-blue-700 px-6 py-3 font-semibold text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:bg-slate-400"
          >
            {loading ? 'Consultando…' : 'Preguntar'}
          </button>
        </div>
      </form>

      {error && <div className="mt-5"><Feedback kind="error">{error}</Feedback></div>}

      {response && (
        <div className="mt-7 space-y-6" aria-live="polite">
          <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-lg font-semibold">Respuesta</h2>
            <p className="mt-3 whitespace-pre-wrap text-slate-700">{response.answer}</p>
            {response.latency_ms > 0 && (
              <p className="mt-3 text-xs text-slate-400">
                Tiempo de respuesta: {(response.latency_ms / 1000).toFixed(2)}s
              </p>
            )}
          </section>

          {response.sources.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-lg font-semibold">Fuentes consultadas ({response.sources.length})</h2>
              <p className="mt-1 text-sm text-slate-500">
                Fragmentos de documentos utilizados para generar la respuesta, ordenados por relevancia.
              </p>
              <ul className="mt-4 space-y-4">
                {response.sources.map((source, i) => (
                  <li key={i} className="border-t border-slate-100 pt-4">
                    <div className="flex items-baseline justify-between gap-4">
                      <span className="text-sm font-medium text-blue-800">{source.source}</span>
                      <span className="text-xs text-slate-400">{(source.score * 100).toFixed(0)}% relevancia</span>
                    </div>
                    <p className="mt-2 text-sm text-slate-600">{source.text}</p>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </ProtectedPage>
  );
}