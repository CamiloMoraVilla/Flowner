// Tipos de la API del backend. Las fechas llegan como texto ISO «AAAA-MM-DD».
// Regla del proyecto: el frontend nunca calcula fechas; solo las muestra y las pide al backend.

export type TaskType = 'bot' | 'migration' | 'fix'
export type TaskStatus = 'scheduled' | 'in_progress' | 'paused' | 'testing' | 'closed'
export type TaskPriority = 'low' | 'medium' | 'high'

/** Vistas de la aplicación; la ruta se guarda en el hash (`#/dashboard`, `#/gantt`…). */
export type AppRoute = 'dashboard' | 'gantt' | 'testing' | 'closed' | 'clients'

/** Cómo terminó una tarea Cerrada: entregada (aprobada en pruebas o sin pruebas) o cancelada. */
export type ClosedOutcome = 'delivered' | 'cancelled'

export interface UserOut {
  id: number
  name: string
  email: string
  is_admin: boolean
  is_developer: boolean
  is_active: boolean
  created_at: string
}

/** Respuesta de /auth/login y /auth/me. El token CSRF se guarda solo en memoria. */
export interface SessionOut {
  user: UserOut
  csrf_token: string
}

export interface ClientOut {
  id: number
  name: string
  is_active: boolean
}

export interface PauseOut {
  id: number
  paused_on: string
  /** `null` mientras la pausa sigue abierta. */
  resumed_on: string | null
  business_days: number
}

/** `cancelled`: el líder sacó la tarea de pruebas o la cerró a mano con la prueba abierta. */
export type TestResult = 'passed' | 'failed' | 'cancelled'

/** Resumen de la vuelta de trabajo que terminó en una prueba fallida (sin la lista de pausas). */
export interface PreviousCycle {
  type: TaskType
  category: number | null
  fix_days: number | null
  start_date: string
  end_date: string | null
  paused_business_days: number
}

/** Una pasada de la tarea por pruebas. */
export interface TestRunOut {
  id: number
  entered_on: string
  /** `null` mientras la prueba sigue pendiente. */
  resolved_on: string | null
  result: TestResult | null
  /** Solo en pruebas fallidas: los días de corrección que indicó el desarrollador. */
  correction_days: number | null
  /** Solo en pruebas fallidas: cómo era la tarea antes de volver como Fix de corrección. */
  previous_cycle: PreviousCycle | null
  /** Días hábiles en pruebas (hasta el resultado, o hasta hoy si sigue pendiente). */
  business_days: number
}

export interface TaskOut {
  id: number
  title: string
  description: string
  type: TaskType
  category: number | null
  fix_days: number | null
  development_days: number
  priority: TaskPriority
  status: TaskStatus
  start_date: string
  /** `null` solo si la tarea está pausada. */
  end_date: string | null
  is_overdue: boolean
  created_at: string
  client: { id: number; name: string }
  assignee: { id: number; name: string }
  pauses: PauseOut[]
  paused_business_days: number
  /** Historial de pruebas, de la más antigua a la más reciente. */
  tests: TestRunOut[]
  /** Fecha y resultado del cierre: solo en tareas Cerradas, `null` en las demás. */
  closed_on: string | null
  closed_outcome: ClosedOutcome | null
}

export interface TaskCreate {
  title: string
  description?: string
  client_id: number
  /** Vacío = quien llama. Solo el líder puede indicar a otra persona. */
  assignee_id?: number | null
  type: TaskType
  category?: number | null
  fix_days?: number | null
  priority?: TaskPriority
  start_date: string
}

export interface TaskUpdate {
  title?: string
  description?: string
  client_id?: number
  priority?: TaskPriority
  assignee_id?: number
  start_date?: string
  category?: number
  fix_days?: number
}

export interface PreviewEndIn {
  type: TaskType
  category?: number | null
  fix_days?: number | null
  start_date: string
  assignee_id?: number | null
  /**
   * Al editar una tarea existente: el servidor usa sus pausas registradas y no cuenta la propia
   * tarea contra el límite de 3. Solo el responsable o el líder pueden pedirlo.
   */
  task_id?: number | null
}

export interface PreviewEndOut {
  /** Inicio ya ajustado al primer día hábil. */
  start_date: string
  end_date: string | null
  development_days: number
  /** Primer día en que el responsable ya tiene 3 tareas activas, o `null`. */
  conflict_day: string | null
}

/** Cuerpo opcional de pausar y retomar; sin fecha = hoy en Bogotá. */
export interface PauseBody {
  date?: string | null
}

// --- Pruebas -------------------------------------------------------------------------------

/** Cuerpo opcional de «pasar a pruebas»; sin fecha = hoy en Bogotá. */
export interface SendToTestingBody {
  date?: string | null
}

/** Destinos del cambio manual de estado (solo el líder). */
export type SetStatusTarget = 'in_progress' | 'testing' | 'closed'

/** Cuerpo de `POST /tasks/{id}/set-status`. `days` solo al reabrir una tarea cerrada (1 a 3650). */
export interface SetStatusBody {
  to: SetStatusTarget
  /** Motivo obligatorio, de 5 a 500 caracteres. */
  reason: string
  /** Sin fecha = hoy en Bogotá. */
  date?: string | null
  days?: number | null
  /** Solo al cerrar a mano: entregada sin pruebas (por omisión) o cancelada. */
  outcome?: ClosedOutcome | null
}

/** Resultado de la prueba. Si falla, `correction_days` es obligatorio (1 a 3650). */
export interface TestResultBody {
  result: Exclude<TestResult, 'cancelled'>
  date?: string | null
  correction_days?: number | null
}

/** Fila del tablero de pruebas (`GET /testing`), de la que más espera a la que menos. */
export interface TestingItem {
  task: TaskOut
  entered_on: string
  /** Días hábiles desde el ingreso hasta hoy, sin contar el día de ingreso (hoy = 0). */
  business_days_in_testing: number
}

// --- Gantt ---------------------------------------------------------------------------------

export type GanttWeeks = 2 | 4 | 8

export interface GanttDay {
  date: string
  /** 0 = lunes … 6 = domingo. */
  weekday: number
  /** Verdadero si es día hábil (lunes a viernes sin festivos de Colombia). */
  business: boolean
  /** Nombre del festivo en español, o `null`. */
  holiday: string | null
}

export interface GanttSegment {
  /**
   * `work` trabajo, `pause` tramo pausado y `overdue` el tramo atrasado: desde el día siguiente al
   * fin previsto hasta hoy, mientras la tarea sigue En desarrollo.
   */
  kind: 'work' | 'pause' | 'overdue'
  from: string
  to: string
}

export interface GanttTask extends TaskOut {
  /** Carril (0, 1, 2…) dentro de la fila del desarrollador. */
  lane: number
  segments: GanttSegment[]
}

export interface GanttRow {
  developer: { id: number; name: string; is_admin: boolean }
  /** Cuántos carriles necesita la fila (mínimo 1). */
  lanes: number
  tasks: GanttTask[]
}

export interface GanttResponse {
  range: { from: string; to: string; weeks: GanttWeeks }
  today: string
  /** Valores de `from` que se piden al pulsar anterior, siguiente y hoy. */
  navigation: { previous: string; next: string; today: string }
  days: GanttDay[]
  rows: GanttRow[]
}

export interface Holiday {
  date: string
  name: string
}

// --- Errores -------------------------------------------------------------------------------

/** Cuerpo de error de la API: `detail` ya viene en español y se muestra tal cual. */
export interface ApiErrorBody {
  detail: string
  /** Presente en el 409 del límite de 3 tareas. */
  conflict_day?: string
  errors?: { field: string; message: string }[]
}

// --- Estado de las copias de seguridad (solo el líder) -------------------------------------

export interface OpsBackupStatus {
  last_at: string | null
  age_hours: number | null
  ok: boolean
  stale: boolean
  message: string
}

export interface OpsRestoreTestStatus {
  last_at: string | null
  age_days: number | null
  ok: boolean
  stale: boolean
  message: string
}

/** Respuesta de GET /ops/status: `warnings` ya viene en español y se muestra tal cual. */
export interface OpsStatus {
  backup: OpsBackupStatus
  restore_test: OpsRestoreTestStatus
  warnings: string[]
}

// --- Tareas cerradas y dashboard -----------------------------------------------------------

/** Filtros de `GET /tasks/closed`; todos opcionales. Las fechas son «AAAA-MM-DD». */
export interface ClosedFilters {
  q?: string
  client_id?: number
  developer_id?: number
  type?: TaskType
  outcome?: ClosedOutcome
  closed_from?: string
  closed_to?: string
  limit?: number
  offset?: number
}

/** Página de tareas cerradas, de la más reciente a la más antigua. `facets` es de todas las cerradas. */
export interface ClosedPage {
  items: TaskOut[]
  total: number
  limit: number
  offset: number
  facets: {
    clients: { id: number; name: string }[]
    assignees: { id: number; name: string }[]
  }
}

export type DashboardRangeKey = '30d' | '90d' | 'year' | 'all'

/** Reparto de un grupo (cliente o responsable) por estado, con su porcentaje del total. */
export interface DashboardGroup {
  id: number
  name: string
  total: number
  delivered: number
  scheduled: number
  in_progress: number
  paused: number
  testing: number
  overdue: number
  share_pct: number
}

export interface DashboardResponse {
  range: {
    key: DashboardRangeKey
    /** `null` en «todo». */
    from: string | null
    to: string
    granularity: 'week' | 'month'
  }
  generated_on: string
  /** Estado actual (no depende del periodo). `all` no incluye las canceladas. */
  totals: {
    all: number
    scheduled: number
    in_progress: number
    paused: number
    testing: number
    delivered: number
    cancelled: number
    overdue: number
    active_today: number
  }
  /** Tareas abiertas (programadas, en desarrollo, pausadas y en pruebas) por tipo. */
  by_type: { bot: number; migration: number; fix: number }
  /** Dentro del periodo elegido. */
  range_totals: { delivered: number; cancelled: number; created: number }
  by_client: DashboardGroup[]
  by_user: DashboardGroup[]
  series: { start: string; end: string; label: string; delivered: number; created: number }[]
  quality: {
    avg_cycle_business_days: number | null
    avg_testing_business_days: number | null
    tests_passed: number
    tests_failed: number
    first_pass_pct: number | null
  }
  workload: { id: number; name: string; active_today: number; limit: number }[]
  upcoming: { id: number; title: string; client: string; assignee: string; end_date: string; status: TaskStatus }[]
  overdue: {
    id: number
    title: string
    client: string
    assignee: string
    end_date: string
    overdue_business_days: number
  }[]
  recent: {
    id: number
    title: string
    client: string
    assignee: string
    closed_on: string
    outcome: ClosedOutcome
  }[]
}

/** Una tarea del aviso «Tareas por vencer» (`GET /dashboard/due-soon`). Solo nombres, sin correos. */
export interface DueSoonItem {
  id: number
  title: string
  client: string
  assignee: string
  end_date: string
  /** `overdue`: ya pasó su fecha de fin; `due`: vence hoy o dentro de la ventana de días hábiles. */
  state: 'overdue' | 'due'
  /** 0 = vence hoy. `null` si está atrasada. */
  business_days_left: number | null
  /** Días hábiles de atraso. `null` si no está atrasada. */
  overdue_business_days: number | null
}

/** Respuesta de `GET /dashboard/due-soon`: el backend ya la ordena (atrasadas primero) y la recorta. */
export interface DueSoonResponse {
  today: string
  window_business_days: number
  /** Total real, antes de recortar `items`. */
  total: number
  items: DueSoonItem[]
}
