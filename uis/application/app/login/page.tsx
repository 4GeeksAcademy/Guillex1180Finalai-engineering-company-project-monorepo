'use client';

import { FormEvent, useState } from 'react';
import { useRouter } from 'next/navigation';
import Feedback from '@/components/Feedback';
import { saveSession } from '@/lib/auth';
import { track } from '@/lib/telemetry';

const API_BASE = (process.env.NEXT_PUBLIC_INVENTORY_API_URL ?? '/trackflow-api').replace(/\/$/, '');

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail || !password) {
      setError('Introduce tu correo electrónico y contraseña.');
      return;
    }

    setError('');
    setIsSubmitting(true);
    try {
      const body = new URLSearchParams();
      body.set('username', normalizedEmail);
      body.set('password', password);

      const response = await fetch(`${API_BASE}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body,
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
      });

      if (!response.ok) {
        if (response.status === 401) {
          track('auth_login_failed', { failure_reason: 'invalid_credentials', client_version: '1.0.0' });
          throw new Error('Correo o contraseña incorrectos. Verifica tus credenciales e inténtalo de nuevo.');
        }
        if (response.status === 403) {
          track('auth_login_failed', { failure_reason: 'forbidden', client_version: '1.0.0' });
          throw new Error('No tienes permiso para acceder al backoffice. Contacta con el administrador.');
        }
        if (response.status >= 500) {
          track('auth_login_failed', { failure_reason: 'server_error', client_version: '1.0.0' });
          throw new Error('El servicio de autenticación no está disponible. Inténtalo de nuevo más tarde.');
        }
        track('auth_login_failed', { failure_reason: 'unknown', client_version: '1.0.0' });
        throw new Error('No se pudo iniciar sesión. Revisa los datos e inténtalo de nuevo.');
      }

      const data = await response.json();
      const token = data.access_token as string;
      const userUuid = data.user_uuid as string;

      if (!token || !userUuid) {
        throw new Error('El servidor no devolvió los datos de sesión esperados.');
      }

      try {
        saveSession(token, userUuid);
        track('auth_login_succeeded', { client_version: '1.0.0' });
      } catch {
        setError('No se pudo guardar la sesión en este navegador. Habilita el almacenamiento del sitio e inténtalo de nuevo.');
        return;
      }
      router.replace('/backoffice/inventory/products');
    } catch (cause) {
      setError(cause instanceof Error && cause.name === 'TimeoutError'
        ? 'El servicio de autenticación tardó demasiado en responder. Inténtalo de nuevo.'
        : cause instanceof Error && !(cause instanceof TypeError)
          ? cause.message
          : 'No se pudo conectar con el servicio de autenticación. Comprueba tu conexión e inténtalo de nuevo.');
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center px-5 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
        <p className="text-sm font-semibold uppercase tracking-wider text-blue-700">TrackFlow · Operaciones</p>
        <h1 className="mt-2 text-2xl font-bold">Acceso al backoffice</h1>
        <p className="mt-2 text-sm leading-6 text-slate-600">Inicia sesión con tu correo electrónico y contraseña de TrackFlow.</p>
        <form className="mt-6 space-y-4" onSubmit={submit}>
          <label className="block text-sm font-medium">Correo electrónico
            <input type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-100" placeholder="usuario@trackflow.com" />
          </label>
          <label className="block text-sm font-medium">Contraseña
            <input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-100" placeholder="••••••••" />
          </label>
          {error && <Feedback kind="error">{error}</Feedback>}
          <button disabled={isSubmitting} className="w-full rounded-lg bg-blue-700 px-4 py-3 font-semibold text-white hover:bg-blue-800 disabled:cursor-wait disabled:opacity-60">{isSubmitting ? 'Iniciando sesión…' : 'Continuar'}</button>
        </form>
        <p className="mt-5 text-xs leading-5 text-slate-500">La API debe estar configurada y en ejecución. Este formulario no sustituye un proveedor de autenticación externo.</p>
      </section>
    </main>
  );
}
