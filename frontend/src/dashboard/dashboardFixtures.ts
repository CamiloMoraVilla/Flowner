// Datos de ejemplo del dashboard para las pruebas (forma de `DashboardResponse`).

import type { DashboardGroup, DashboardResponse } from '../types.ts'

export function makeGroup(overrides: Partial<DashboardGroup> = {}): DashboardGroup {
  return {
    id: 1,
    name: 'Alfa',
    total: 10,
    delivered: 4,
    scheduled: 1,
    in_progress: 3,
    paused: 1,
    testing: 1,
    overdue: 1,
    share_pct: 50,
    ...overrides,
  }
}

export function makeDashboard(overrides: Partial<DashboardResponse> = {}): DashboardResponse {
  return {
    range: { key: '90d', from: '2026-08-26', to: '2026-11-24', granularity: 'week' },
    generated_on: '2026-11-24',
    totals: {
      all: 20,
      scheduled: 2,
      in_progress: 6,
      paused: 1,
      testing: 3,
      delivered: 8,
      cancelled: 2,
      overdue: 2,
      active_today: 6,
    },
    // Abiertas por tipo: suman programadas + en desarrollo + pausadas + en pruebas (2 + 6 + 1 + 3).
    by_type: { bot: 7, migration: 3, fix: 2 },
    range_totals: { delivered: 5, cancelled: 1, created: 9 },
    by_client: [
      makeGroup({ id: 1, name: 'Alfa', total: 8, share_pct: 40 }),
      makeGroup({ id: 2, name: 'Beta', total: 6, share_pct: 30 }),
      makeGroup({ id: 3, name: 'Gamma', total: 3, share_pct: 15 }),
      makeGroup({ id: 4, name: 'Delta', total: 2, share_pct: 10 }),
      makeGroup({ id: 5, name: 'Épsilon', total: 1, share_pct: 5 }),
    ],
    by_user: [
      makeGroup({ id: 2, name: 'Ana Desarrolladora', total: 9, share_pct: 45, delivered: 4, scheduled: 0, in_progress: 3, paused: 1, testing: 1 }),
      makeGroup({ id: 3, name: 'Bruno Desarrollador', total: 7, share_pct: 35, delivered: 3, scheduled: 1, in_progress: 2, paused: 0, testing: 1 }),
      makeGroup({ id: 1, name: 'Lucía Líder', total: 4, share_pct: 20, delivered: 1, scheduled: 1, in_progress: 1, paused: 0, testing: 1 }),
    ],
    series: [
      { start: '2026-10-27', end: '2026-11-02', label: '27 oct', delivered: 1, created: 2 },
      { start: '2026-11-03', end: '2026-11-09', label: '3 nov', delivered: 0, created: 1 },
      { start: '2026-11-10', end: '2026-11-16', label: '10 nov', delivered: 3, created: 4 },
      { start: '2026-11-17', end: '2026-11-23', label: '17 nov', delivered: 1, created: 2 },
    ],
    quality: {
      avg_cycle_business_days: 7.5,
      avg_testing_business_days: 1.2,
      tests_passed: 6,
      tests_failed: 2,
      first_pass_pct: 75,
    },
    workload: [
      { id: 2, name: 'Ana Desarrolladora', active_today: 3, limit: 3 },
      { id: 3, name: 'Bruno Desarrollador', active_today: 2, limit: 3 },
      { id: 1, name: 'Lucía Líder', active_today: 1, limit: 3 },
    ],
    upcoming: [
      { id: 11, title: 'Bot de conciliación', client: 'Alfa', assignee: 'Ana Desarrolladora', end_date: '2026-11-26', status: 'in_progress' },
      { id: 12, title: 'Bot de nómina', client: 'Beta', assignee: 'Bruno Desarrollador', end_date: '2026-11-30', status: 'in_progress' },
    ],
    overdue: [
      { id: 21, title: 'Bot de facturas', client: 'Alfa', assignee: 'Ana Desarrolladora', end_date: '2026-11-18', overdue_business_days: 4 },
      { id: 22, title: 'Bot de pedidos', client: 'Gamma', assignee: 'Lucía Líder', end_date: '2026-11-23', overdue_business_days: 1 },
    ],
    recent: [
      { id: 31, title: 'Bot de cartera', client: 'Beta', assignee: 'Bruno Desarrollador', closed_on: '2026-11-20', outcome: 'delivered' },
      { id: 32, title: 'Bot de inventario', client: 'Alfa', assignee: 'Ana Desarrolladora', closed_on: '2026-11-12', outcome: 'cancelled' },
    ],
    ...overrides,
  }
}
