'use client';

import { useEffect } from 'react';
import { usePathname } from 'next/navigation';
import { track } from '@/lib/telemetry';

const VIEWS: Record<string, string> = {
  '/backoffice/inventory/products': 'inventory_products',
  '/backoffice/inventory/orders/inbound': 'inventory_inbound',
  '/backoffice/inventory/orders/outbound': 'inventory_outbound',
  '/backoffice/inventory/orders': 'inventory_history',
  '/backoffice/incidents': 'incidents',
  '/backoffice/telemetry': 'telemetry',
  '/login': 'login',
};

export default function NavigationTelemetry() {
  const pathname = usePathname();

  useEffect(() => {
    const view = VIEWS[pathname] ?? 'other_allowlisted';
    const timer = setTimeout(() => {
      track('backoffice_page_viewed', { view, client_version: '1.0.0' });
    }, 2000);
    return () => clearTimeout(timer);
  }, [pathname]);

  return null;
}