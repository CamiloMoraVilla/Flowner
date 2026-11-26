// Respuesta de ejemplo de `GET /gantt` para pruebas (del Gantt y de otras pantallas).
//
// Escenario: 4 semanas desde el lunes 23 de nov de 2026, «hoy» es el jueves 26 de nov, el martes
// 8 de dic es festivo (Inmaculada Concepción) y hay cuatro fines de semana. Contiene:
//   Ana    tres tareas activas a la vez (3 carriles) y una programada después.
//   Bruno  una tarea con la pausa abierta y una programada.
//   Carla  una atrasada (con tramo overdue hasta hoy), una con pausa cerrada y un Fix.
//   Diego  (líder) una tarea programada.
// Las fechas están escritas a mano (los datos son del backend, aquí nada se calcula).

import type { GanttDay, GanttResponse, GanttSegment, GanttTask, PauseOut } from '../types.ts'

const DIAS: [string, number, boolean, string | null][] = [
  // [fecha, día de la semana (0 = lunes), hábil, festivo]
  ['2026-11-23', 0, true, null],
  ['2026-11-24', 1, true, null],
  ['2026-11-25', 2, true, null],
  ['2026-11-26', 3, true, null],
  ['2026-11-27', 4, true, null],
  ['2026-11-28', 5, false, null],
  ['2026-11-29', 6, false, null],
  ['2026-11-30', 0, true, null],
  ['2026-12-01', 1, true, null],
  ['2026-12-02', 2, true, null],
  ['2026-12-03', 3, true, null],
  ['2026-12-04', 4, true, null],
  ['2026-12-05', 5, false, null],
  ['2026-12-06', 6, false, null],
  ['2026-12-07', 0, true, null],
  ['2026-12-08', 1, false, 'Inmaculada Concepción'],
  ['2026-12-09', 2, true, null],
  ['2026-12-10', 3, true, null],
  ['2026-12-11', 4, true, null],
  ['2026-12-12', 5, false, null],
  ['2026-12-13', 6, false, null],
  ['2026-12-14', 0, true, null],
  ['2026-12-15', 1, true, null],
  ['2026-12-16', 2, true, null],
  ['2026-12-17', 3, true, null],
  ['2026-12-18', 4, true, null],
  ['2026-12-19', 5, false, null],
  ['2026-12-20', 6, false, null],
]

const ANA = { id: 2, name: 'Ana Rojas', is_admin: false }
const BRUNO = { id: 3, name: 'Bruno Salazar', is_admin: false }
const CARLA = { id: 4, name: 'Carla Mejía', is_admin: false }
const DIEGO = { id: 1, name: 'Diego Torres', is_admin: true }

const ALFA = { id: 1, name: 'Alfa Seguros' }
const BETA = { id: 2, name: 'Beta Retail' }
const GAMMA = { id: 3, name: 'Gamma Logística' }

type TaskInput = Partial<GanttTask> &
  Pick<GanttTask, 'id' | 'title' | 'status' | 'start_date' | 'lane' | 'segments' | 'assignee'>

function task(input: TaskInput): GanttTask {
  const base: GanttTask = {
    id: input.id,
    title: input.title,
    description: '',
    type: 'bot',
    category: 1,
    fix_days: null,
    development_days: 3,
    priority: 'medium',
    status: input.status,
    start_date: input.start_date,
    end_date: null,
    is_overdue: false,
    created_at: '2026-11-10T14:00:00Z',
    client: ALFA,
    assignee: input.assignee,
    pauses: [],
    paused_business_days: 0,
    tests: [],
    closed_on: null,
    closed_outcome: null,
    lane: input.lane,
    segments: input.segments,
  }
  return { ...base, ...input }
}

function work(from: string, to: string): GanttSegment {
  return { kind: 'work', from, to }
}

function overdue(from: string, to: string): GanttSegment {
  return { kind: 'overdue', from, to }
}

function pause(from: string, to: string): GanttSegment {
  return { kind: 'pause', from, to }
}

export function makeGanttFixture(): GanttResponse {
  const days: GanttDay[] = DIAS.map(([date, weekday, business, holiday]) => ({
    date,
    weekday,
    business,
    holiday,
  }))

  const pausaAbierta: PauseOut = {
    id: 1,
    paused_on: '2026-11-25',
    resumed_on: null,
    business_days: 2,
  }
  const pausaCerrada: PauseOut = {
    id: 2,
    paused_on: '2026-11-23',
    resumed_on: '2026-11-25',
    business_days: 2,
  }

  const respuesta: GanttResponse = {
    range: { from: '2026-11-23', to: '2026-12-20', weeks: 4 },
    today: '2026-11-26',
    navigation: { previous: '2026-10-26', next: '2026-12-21', today: '2026-11-23' },
    days,
    rows: [
      {
        developer: ANA,
        lanes: 3,
        tasks: [
          task({
            id: 101,
            title: 'Integración API de facturación',
            status: 'in_progress',
            category: 3,
            development_days: 9,
            client: ALFA,
            assignee: ANA,
            start_date: '2026-11-17',
            end_date: '2026-11-27',
            priority: 'high',
            lane: 0,
            segments: [work('2026-11-17', '2026-11-27')],
          }),
          task({
            id: 102,
            title: 'Reporte mensual de ventas',
            status: 'in_progress',
            category: 2,
            development_days: 6,
            client: BETA,
            assignee: ANA,
            start_date: '2026-11-24',
            end_date: '2026-12-01',
            lane: 1,
            segments: [work('2026-11-24', '2026-12-01')],
          }),
          task({
            id: 103,
            title: 'Ajuste de permisos',
            status: 'in_progress',
            category: 1,
            development_days: 3,
            client: GAMMA,
            assignee: ANA,
            start_date: '2026-11-25',
            end_date: '2026-11-27',
            lane: 2,
            segments: [work('2026-11-25', '2026-11-27')],
          }),
          task({
            id: 104,
            title: 'Migración de reportes',
            status: 'scheduled',
            category: 2,
            development_days: 6,
            client: ALFA,
            assignee: ANA,
            start_date: '2026-12-02',
            end_date: '2026-12-10',
            lane: 0,
            segments: [work('2026-12-02', '2026-12-10')],
          }),
        ],
      },
      {
        developer: BRUNO,
        lanes: 1,
        tasks: [
          task({
            id: 201,
            title: 'Portal de clientes',
            status: 'paused',
            category: 4,
            development_days: 12,
            client: BETA,
            assignee: BRUNO,
            start_date: '2026-11-23',
            end_date: null,
            priority: 'high',
            pauses: [pausaAbierta],
            paused_business_days: 2,
            lane: 0,
            segments: [work('2026-11-23', '2026-11-24'), pause('2026-11-25', '2026-11-26')],
          }),
          task({
            id: 202,
            title: 'Módulo de notificaciones',
            status: 'scheduled',
            category: 2,
            development_days: 6,
            client: ALFA,
            assignee: BRUNO,
            start_date: '2026-12-01',
            end_date: '2026-12-09',
            lane: 0,
            segments: [work('2026-12-01', '2026-12-09')],
          }),
        ],
      },
      {
        developer: CARLA,
        lanes: 2,
        tasks: [
          task({
            id: 301,
            title: 'Conciliación bancaria',
            status: 'in_progress',
            category: 3,
            development_days: 9,
            client: BETA,
            assignee: CARLA,
            start_date: '2026-11-19',
            end_date: '2026-12-03',
            pauses: [pausaCerrada],
            paused_business_days: 2,
            lane: 0,
            segments: [
              work('2026-11-19', '2026-11-20'),
              pause('2026-11-23', '2026-11-24'),
              work('2026-11-25', '2026-12-03'),
            ],
          }),
          task({
            id: 302,
            title: 'Bot de cobranzas',
            status: 'in_progress',
            category: 1,
            development_days: 3,
            client: GAMMA,
            assignee: CARLA,
            start_date: '2026-11-20',
            end_date: '2026-11-24',
            is_overdue: true,
            priority: 'high',
            lane: 1,
            // El tramo atrasado va desde el día siguiente al fin previsto hasta hoy.
            segments: [work('2026-11-20', '2026-11-24'), overdue('2026-11-25', '2026-11-26')],
          }),
          task({
            id: 303,
            title: 'Error en cierre contable',
            status: 'scheduled',
            type: 'fix',
            category: null,
            fix_days: 2,
            development_days: 2,
            client: ALFA,
            assignee: CARLA,
            start_date: '2026-11-30',
            end_date: '2026-12-01',
            lane: 1,
            segments: [work('2026-11-30', '2026-12-01')],
          }),
        ],
      },
      {
        developer: DIEGO,
        lanes: 1,
        tasks: [
          task({
            id: 401,
            title: 'Planeación del trimestre',
            status: 'scheduled',
            category: 1,
            development_days: 3,
            client: ALFA,
            assignee: DIEGO,
            start_date: '2026-12-10',
            end_date: '2026-12-14',
            priority: 'low',
            lane: 0,
            segments: [work('2026-12-10', '2026-12-14')],
          }),
        ],
      },
    ],
  }
  // Copia profunda: cada llamada devuelve objetos propios, así una prueba puede modificarlos.
  return structuredClone(respuesta)
}

export const ganttFixture: GanttResponse = makeGanttFixture()
