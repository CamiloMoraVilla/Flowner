// Datos de ejemplo de `GET /dashboard/due-soon` para las pruebas (forma de `DueSoonResponse`).

import type { DueSoonItem, DueSoonResponse } from '../types.ts'

export function makeDueSoonItem(overrides: Partial<DueSoonItem> = {}): DueSoonItem {
  return {
    id: 12,
    title: 'Bot de nómina',
    client: 'Allianz',
    assignee: 'Ana Desarrolladora',
    end_date: '2026-11-27',
    state: 'due',
    business_days_left: 1,
    overdue_business_days: null,
    ...overrides,
  }
}

/** Una atrasada, una que vence hoy, una mañana y una en 2 días hábiles (el orden que manda el backend). */
export function makeDueSoon(overrides: Partial<DueSoonResponse> = {}): DueSoonResponse {
  const items = [
    makeDueSoonItem({
      id: 21,
      title: 'Bot de facturas',
      client: 'Alfa',
      end_date: '2026-11-23',
      state: 'overdue',
      business_days_left: null,
      overdue_business_days: 3,
    }),
    makeDueSoonItem({ id: 11, title: 'Bot de conciliación', client: 'Beta', end_date: '2026-11-26', business_days_left: 0 }),
    makeDueSoonItem({ id: 12, title: 'Bot de nómina', client: 'Allianz', end_date: '2026-11-27', business_days_left: 1 }),
    makeDueSoonItem({
      id: 13,
      title: 'Migración de pedidos',
      client: 'Gamma',
      assignee: 'Bruno Desarrollador',
      end_date: '2026-11-30',
      business_days_left: 2,
    }),
  ]
  return { today: '2026-11-26', window_business_days: 2, total: items.length, items, ...overrides }
}

/** `n` tareas por vencer con título «Tarea 1», «Tarea 2»… (para probar el recorte a 5 filas). */
export function makeManyDueSoon(n: number, total = n): DueSoonResponse {
  const items = Array.from({ length: n }, (_, index) =>
    makeDueSoonItem({ id: 100 + index, title: `Tarea ${index + 1}`, business_days_left: 2 }),
  )
  return { today: '2026-11-26', window_business_days: 2, total, items }
}
