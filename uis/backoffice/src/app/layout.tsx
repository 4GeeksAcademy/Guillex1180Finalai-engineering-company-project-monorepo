import type { Metadata } from 'next';
import NavigationTelemetry from '@/components/NavigationTelemetry';
import './globals.css';

export const metadata: Metadata = {
  title: 'TrackFlow | Backoffice de inventario',
  description: 'Gestión operativa de inventario de TrackFlow',
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="es"><body className="min-h-screen bg-slate-50 text-slate-900 antialiased"><NavigationTelemetry />{children}</body></html>;
}
