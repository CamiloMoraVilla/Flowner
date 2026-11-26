// Cliente de la API. Es el único lugar que habla con el backend.
//
// - Las llamadas van a `/api/...` (el proxy de Vite las manda al backend como `/...`).
// - La sesión es una cookie HttpOnly que el navegador envía sola; aquí no se toca.
// - El token CSRF vive solo en memoria y se manda en `X-CSRF-Token` en POST, PATCH y DELETE.
// - Si el servidor responde 401 se avisa a quien escuche (para volver a la pantalla de acceso).

import type {
  ApiErrorBody,
  ClientOut,
  ClosedFilters,
  ClosedPage,
  DashboardRangeKey,
  DashboardResponse,
  DueSoonResponse,
  GanttResponse,
  GanttWeeks,
  Holiday,
  OpsStatus,
  PauseBody,
  PreviewEndIn,
  PreviewEndOut,
  SendToTestingBody,
  SetStatusBody,
  SessionOut,
  TaskCreate,
  TaskOut,
  TaskUpdate,
  TestingItem,
  TestResultBody,
  UserOut,
} from '../types.ts'

const BASE = '/api'
const MENSAJE_RED = 'No se pudo conectar con el servidor. Revisa tu conexión e inténtalo de nuevo.'
const MENSAJE_GENERICO = 'Ocurrió un error inesperado. Inténtalo de nuevo.'

/** Error de la API con el mensaje en español que se muestra tal cual. */
export class ApiError extends Error {
  readonly status: number
  readonly conflictDay: string | null
  readonly fieldErrors: { field: string; message: string }[]

  constructor(status: number, body: Partial<ApiErrorBody> | null, fallback = MENSAJE_GENERICO) {
    super(typeof body?.detail === 'string' && body.detail ? body.detail : fallback)
    this.name = 'ApiError'
    this.status = status
    this.conflictDay = body?.conflict_day ?? null
    this.fieldErrors = body?.errors ?? []
  }
}

let csrfToken: string | null = null
let onUnauthorized: (() => void) | null = null

/** Guarda (o borra) el token CSRF de la sesión actual. Solo en memoria. */
export function setCsrfToken(token: string | null): void {
  csrfToken = token
}

/** Registra qué hacer cuando el servidor dice que no hay sesión (401). Devuelve cómo quitarlo. */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler
}

const METODOS_SEGUROS = new Set(['GET', 'HEAD', 'OPTIONS'])

interface Opciones {
  method?: string
  body?: unknown
  /** El 401 de estas llamadas es esperado (por ejemplo el login) y no debe cerrar la sesión. */
  silent401?: boolean
}

async function request<T>(ruta: string, { method = 'GET', body, silent401 = false }: Opciones = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (!METODOS_SEGUROS.has(method) && csrfToken) headers['X-CSRF-Token'] = csrfToken

  let respuesta: Response
  try {
    respuesta = await fetch(`${BASE}${ruta}`, {
      method,
      headers,
      credentials: 'same-origin',
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, null, MENSAJE_RED)
  }

  if (respuesta.status === 204) return undefined as T

  let cuerpo: unknown = null
  try {
    cuerpo = await respuesta.json()
  } catch {
    cuerpo = null
  }

  if (!respuesta.ok) {
    if (respuesta.status === 401 && !silent401) {
      csrfToken = null
      onUnauthorized?.()
    }
    throw new ApiError(respuesta.status, cuerpo as Partial<ApiErrorBody> | null)
  }
  return cuerpo as T
}

function consulta(parametros: Record<string, string | number | undefined>): string {
  const partes = Object.entries(parametros)
    .filter((par): par is [string, string | number] => par[1] !== undefined)
    .map(([clave, valor]) => `${encodeURIComponent(clave)}=${encodeURIComponent(String(valor))}`)
  return partes.length ? `?${partes.join('&')}` : ''
}

export const api = {
  // Acceso
  login: async (email: string, password: string): Promise<SessionOut> => {
    const sesion = await request<SessionOut>('/auth/login', {
      method: 'POST',
      body: { email, password },
      silent401: true,
    })
    csrfToken = sesion.csrf_token
    return sesion
  },
  logout: async (): Promise<void> => {
    try {
      await request<void>('/auth/logout', { method: 'POST', silent401: true })
    } finally {
      csrfToken = null
    }
  },
  /** Recupera la sesión al recargar la página; sin sesión responde 401 (no es un error visible). */
  me: async (): Promise<SessionOut> => {
    const sesion = await request<SessionOut>('/auth/me', { silent401: true })
    csrfToken = sesion.csrf_token
    return sesion
  },
  changePassword: (current_password: string, new_password: string) =>
    request<void>('/auth/change-password', { method: 'POST', body: { current_password, new_password } }),

  // Gantt y calendario
  gantt: (from?: string, weeks?: GanttWeeks) =>
    request<GanttResponse>(`/gantt${consulta({ from, weeks })}`),
  holidays: (year: number) => request<Holiday[]>(`/calendar/holidays${consulta({ year })}`),

  // Tareas
  tasks: (filtros: { developer_id?: number; client_id?: number } = {}) =>
    request<TaskOut[]>(`/tasks${consulta(filtros)}`),
  createTask: (datos: TaskCreate) => request<TaskOut>('/tasks', { method: 'POST', body: datos }),
  updateTask: (id: number, cambios: TaskUpdate) =>
    request<TaskOut>(`/tasks/${id}`, { method: 'PATCH', body: cambios }),
  previewEnd: (datos: PreviewEndIn) =>
    request<PreviewEndOut>('/tasks/preview-end', { method: 'POST', body: datos }),
  pauseTask: (id: number, cuerpo: PauseBody = {}) =>
    request<TaskOut>(`/tasks/${id}/pause`, { method: 'POST', body: cuerpo }),
  resumeTask: (id: number, cuerpo: PauseBody = {}) =>
    request<TaskOut>(`/tasks/${id}/resume`, { method: 'POST', body: cuerpo }),

  // Tareas cerradas y dashboard (cualquier usuario con sesión)
  closedTasks: (filtros: ClosedFilters = {}) =>
    request<ClosedPage>(`/tasks/closed${consulta({ ...filtros })}`),
  dashboard: (range: DashboardRangeKey = '90d', developer_id?: number) =>
    request<DashboardResponse>(`/dashboard${consulta({ range, developer_id })}`),
  /** Tareas por vencer (y atrasadas) para el aviso al ingresar; el líder recibe las de todos. */
  dueSoon: () => request<DueSoonResponse>('/dashboard/due-soon'),

  // Cambio manual de estado (solo el líder)
  setStatus: (id: number, cuerpo: SetStatusBody) =>
    request<TaskOut>(`/tasks/${id}/set-status`, { method: 'POST', body: cuerpo }),

  // Pruebas
  sendToTesting: (id: number, cuerpo: SendToTestingBody = {}) =>
    request<TaskOut>(`/tasks/${id}/send-to-testing`, { method: 'POST', body: cuerpo }),
  testResult: (id: number, cuerpo: TestResultBody) =>
    request<TaskOut>(`/tasks/${id}/test-result`, { method: 'POST', body: cuerpo }),
  testing: () => request<TestingItem[]>('/testing'),

  // Usuarios (solo el líder): para elegir responsable al crear una tarea
  users: () => request<UserOut[]>('/users'),

  // Estado de las copias de seguridad (solo el líder)
  opsStatus: () => request<OpsStatus>('/ops/status'),

  // Clientes
  clients: () => request<ClientOut[]>('/clients'),
  createClient: (name: string) => request<ClientOut>('/clients', { method: 'POST', body: { name } }),
  updateClient: (id: number, cambios: { name?: string; is_active?: boolean }) =>
    request<ClientOut>(`/clients/${id}`, { method: 'PATCH', body: cambios }),
}
