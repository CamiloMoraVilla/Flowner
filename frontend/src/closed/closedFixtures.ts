// Datos de ejemplo de la lista de tareas cerradas para las pruebas.

import { ANA, BRUNO, makeTask } from '../tasks/taskFixtures.ts'
import type { ClosedPage, TaskOut } from '../types.ts'

export function makeClosedTask(overrides: Partial<TaskOut> = {}): TaskOut {
  return makeTask({
    status: 'closed',
    closed_on: '2026-11-20',
    closed_outcome: 'delivered',
    ...overrides,
  })
}

export function makeClosedPage(overrides: Partial<ClosedPage> = {}): ClosedPage {
  const items = overrides.items ?? [
    makeClosedTask({ id: 31, title: 'Bot de cartera', closed_on: '2026-11-20' }),
    makeClosedTask({
      id: 32,
      title: 'Bot de inventario',
      type: 'fix',
      category: null,
      fix_days: 3,
      closed_on: '2026-11-12',
      closed_outcome: 'cancelled',
      client: { id: 2, name: 'Beta' },
      assignee: { id: BRUNO.id, name: BRUNO.name },
    }),
  ]
  return {
    items,
    total: items.length,
    limit: 25,
    offset: 0,
    facets: {
      clients: [
        { id: 1, name: 'Alfa' },
        { id: 2, name: 'Beta' },
      ],
      assignees: [
        { id: ANA.id, name: ANA.name },
        { id: BRUNO.id, name: BRUNO.name },
      ],
    },
    ...overrides,
  }
}

/** `count` tareas cerradas con ids consecutivos desde `firstId`, para probar la paginación. */
export function makeManyClosed(count: number, firstId = 100): TaskOut[] {
  return Array.from({ length: count }, (_, index) =>
    makeClosedTask({ id: firstId + index, title: `Bot ${firstId + index}` }),
  )
}
