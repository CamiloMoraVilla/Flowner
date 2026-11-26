// Opciones del cambio manual de estado (solo el líder). Es un mapa estático solo para ofrecer las
// opciones y explicar el efecto: la fuente de verdad es el backend (responde 409 si el cambio no
// existe) y quien calcula las fechas es el servidor.

import type { SetStatusTarget, TaskStatus } from '../types.ts'

export interface StatusChangeOption {
  to: SetStatusTarget
  /** Texto del radio: lo que hace el cambio («Sacar de pruebas»). */
  label: string
  /** Una línea con el efecto del cambio. */
  effect: string
}

const CLOSE_EFFECT =
  'La tarea pasa a Cerrada sin pasar por pruebas y libera su cupo en el Gantt.'

export const STATUS_CHANGES: Record<TaskStatus, StatusChangeOption[]> = {
  scheduled: [
    {
      to: 'in_progress',
      label: 'Iniciar ya',
      effect: 'El inicio pasa a la fecha indicada y el servidor recalcula la fecha de fin.',
    },
    { to: 'closed', label: 'Cerrar sin pruebas', effect: CLOSE_EFFECT },
  ],
  in_progress: [
    {
      to: 'testing',
      label: 'Pasar a pruebas',
      effect:
        'La tarea sale del Gantt y pasa al tablero de pruebas; el resultado lo registra el responsable.',
    },
    { to: 'closed', label: 'Cerrar sin pruebas', effect: CLOSE_EFFECT },
  ],
  paused: [
    {
      to: 'closed',
      label: 'Cerrar sin pruebas',
      effect: 'La pausa abierta termina y la tarea pasa a Cerrada, sin pasar por pruebas.',
    },
  ],
  testing: [
    {
      to: 'in_progress',
      label: 'Sacar de pruebas',
      effect:
        'La prueba abierta queda cancelada y la tarea vuelve al Gantt como En desarrollo, con las mismas fechas.',
    },
    {
      to: 'closed',
      label: 'Cerrar sin pruebas',
      effect: 'La prueba abierta queda cancelada y la tarea pasa a Cerrada.',
    },
  ],
  closed: [
    {
      to: 'in_progress',
      label: 'Reabrir como Fix',
      effect:
        'Vuelve al Gantt como Fix de reapertura con los días que indiques; pierde la categoría y las pausas anteriores, que quedan en la auditoría.',
    },
  ],
}

/** Destinos que se ofrecen para el estado actual de la tarea. */
export function statusChangeOptions(status: TaskStatus): StatusChangeOption[] {
  return STATUS_CHANGES[status]
}

/** Al reabrir una tarea cerrada el servidor exige los días del Fix. */
export function requiresDays(from: TaskStatus, to: SetStatusTarget | null): boolean {
  return from === 'closed' && to === 'in_progress'
}

export const REASON_MIN = 5
export const REASON_MAX = 500
export const DAYS_MIN = 1
export const DAYS_MAX = 3650
