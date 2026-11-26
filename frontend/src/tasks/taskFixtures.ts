// Datos de ejemplo para las pruebas de las pantallas (usuarios, tareas y una sesión de prueba).

import type { AuthValue } from '../auth/AuthContext.tsx'
import type { GanttTask, TaskOut, TestingItem, TestRunOut, UserOut } from '../types.ts'

export const LEADER: UserOut = {
  id: 1,
  name: 'Lucía Líder',
  email: 'lider@empresa.co',
  is_admin: true,
  is_developer: true,
  is_active: true,
  created_at: '2026-01-05T12:00:00Z',
}

export const ANA: UserOut = {
  id: 2,
  name: 'Ana Desarrolladora',
  email: 'ana@empresa.co',
  is_admin: false,
  is_developer: true,
  is_active: true,
  created_at: '2026-01-05T12:00:00Z',
}

export const BRUNO: UserOut = {
  id: 3,
  name: 'Bruno Desarrollador',
  email: 'bruno@empresa.co',
  is_admin: false,
  is_developer: true,
  is_active: true,
  created_at: '2026-01-05T12:00:00Z',
}

export const INACTIVE_DEV: UserOut = {
  id: 4,
  name: 'Carla Inactiva',
  email: 'carla@empresa.co',
  is_admin: false,
  is_developer: true,
  is_active: false,
  created_at: '2026-01-05T12:00:00Z',
}

export function makeTask(overrides: Partial<TaskOut> = {}): TaskOut {
  return {
    id: 10,
    title: 'Bot de facturas',
    description: 'Automatiza la lectura de facturas.',
    type: 'bot',
    category: 2,
    fix_days: null,
    development_days: 6,
    priority: 'medium',
    status: 'in_progress',
    start_date: '2026-11-17',
    end_date: '2026-11-24',
    is_overdue: false,
    created_at: '2026-11-10T12:00:00Z',
    client: { id: 1, name: 'Alfa' },
    assignee: { id: ANA.id, name: ANA.name },
    pauses: [],
    paused_business_days: 0,
    tests: [],
    closed_on: null,
    closed_outcome: null,
    ...overrides,
  }
}

export function makeGanttTask(overrides: Partial<GanttTask> = {}): GanttTask {
  return {
    ...makeTask(),
    lane: 0,
    segments: [{ kind: 'work', from: '2026-11-17', to: '2026-11-24' }],
    ...overrides,
  }
}

/** Valor del contexto de sesión para probar componentes sin pasar por `AuthProvider`. */
export function authValue(user: UserOut | null, overrides: Partial<AuthValue> = {}): AuthValue {
  return {
    user,
    status: user ? 'authenticated' : 'anonymous',
    notice: null,
    loadError: null,
    retry: () => undefined,
    login: async () => undefined,
    logout: async () => undefined,
    ...overrides,
  }
}

export function makeTestRun(overrides: Partial<TestRunOut> = {}): TestRunOut {
  return {
    id: 1,
    entered_on: '2026-11-12',
    resolved_on: null,
    result: null,
    correction_days: null,
    previous_cycle: null,
    business_days: 2,
    ...overrides,
  }
}

/** Fila del tablero de pruebas: una tarea En pruebas con su prueba abierta. */
export function makeTestingItem(
  overrides: Partial<TaskOut> = {},
  item: Partial<Omit<TestingItem, 'task'>> = {},
): TestingItem {
  return {
    task: makeTask({
      status: 'testing',
      tests: [makeTestRun({ entered_on: item.entered_on ?? '2026-11-12' })],
      ...overrides,
    }),
    entered_on: '2026-11-12',
    business_days_in_testing: 3,
    ...item,
  }
}
