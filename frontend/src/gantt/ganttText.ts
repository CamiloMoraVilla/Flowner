// Textos del Gantt (etiqueta accesible y datos del tooltip). Solo da formato: las fechas salen tal
// cual de los datos del backend.

import { formatDateShort, formatRange } from '../format/dates.ts'
import { businessDays, kindLong, STATUS_LABEL } from '../format/labels.ts'
import type { GanttTask } from '../types.ts'

/** «18 nov – 25 nov 2026», o «desde 18 nov 2026 (sin fecha de fin)» si está pausada. */
export function taskRangeText(task: GanttTask): string {
  if (task.end_date === null) return `desde ${formatDateShort(task.start_date)} (sin fecha de fin)`
  return formatRange(task.start_date, task.end_date)
}

/** Primer día del tramo atrasado que manda el backend (`kind: 'overdue'`), si lo hay. */
export function overdueSince(task: GanttTask): string | null {
  return task.segments.find((segment) => segment.kind === 'overdue')?.from ?? null
}

/** «Bot A, Bot · Categoría 2, Ana, 18 nov – 25 nov 2026, En desarrollo, atrasada» (el tipo en texto: el glifo es decorativo) */
export function taskAriaLabel(task: GanttTask): string {
  const partes = [task.title, kindLong(task), task.assignee.name, taskRangeText(task), STATUS_LABEL[task.status]]
  if (task.is_overdue) {
    const desde = overdueSince(task)
    partes.push(desde ? `atrasada desde ${formatDateShort(desde)}` : 'atrasada')
  }
  return partes.join(', ')
}

/** Texto de la barra tras el título: «cat. 2» (Bot o Migración) o «2 d» para un Fix. El tipo lo dice el glifo. */
export function barKindText(task: GanttTask): string {
  return task.type === 'fix' ? `${task.fix_days ?? '?'} d` : `cat. ${task.category ?? '?'}`
}

/**
 * Una línea por pausa para el tooltip: «Pausa 11 nov – 16 nov 2026 (3 días hábiles)» o
 * «desde 11 nov 2026, sigue pausada (4 días hábiles)». El último día de una pausa cerrada es el `to`
 * de su tramo (el backend ya lo dio): aquí no se resta ningún día.
 */
export function pauseLines(task: GanttTask): string[] {
  return task.pauses.map((pause) => {
    const days = businessDays(pause.business_days)
    if (pause.resumed_on === null) {
      return `desde ${formatDateShort(pause.paused_on)}, sigue pausada (${days})`
    }
    const segment = task.segments.find((s) => s.kind === 'pause' && s.from === pause.paused_on)
    return `Pausa ${formatRange(pause.paused_on, segment?.to ?? pause.resumed_on)} (${days})`
  })
}
