// Cómo se muestran los errores del servidor al crear, editar, pausar o retomar una tarea.

import { ApiError } from '../api/client.ts'
import { formatDateLong } from '../format/dates.ts'
import { GENERIC_ERROR } from '../shell/errors.ts'

/** Campos del formulario de tarea que el servidor puede señalar en un 422. */
export const TASK_FIELDS = [
  'title',
  'description',
  'client_id',
  'assignee_id',
  'priority',
  'type',
  'category',
  'fix_days',
  'start_date',
] as const

export type TaskField = (typeof TASK_FIELDS)[number]

export interface TaskErrorView {
  /** Mensaje para el aviso general del formulario (o `null` si todo es por campo). */
  general: string | null
  /** Mensajes de un 422 que corresponden a un campo concreto. */
  fields: Partial<Record<string, string>>
  /** Día del conflicto del límite de 3 tareas (409), si lo hay. */
  conflictDay: string | null
}


/** Error que indica datos obsoletos (la tarea ya no está donde se creía): 404 o un 409 que no es el límite. */
export function isStaleError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 404 || (error.status === 409 && error.conflictDay === null))
  )
}

/** Mensaje del 409 del límite: el `detail` del servidor y, si no lo nombra, el día en conflicto. */
function conflictMessage(error: ApiError): string {
  if (!error.conflictDay) return error.message
  const dia = formatDateLong(error.conflictDay)
  return error.message.includes(dia) ? error.message : `${error.message} Día en conflicto: ${dia}.`
}

/**
 * Convierte cualquier error en lo que hay que mostrar: aviso general y mensajes por campo.
 * `knownFields` son los campos del formulario que pueden mostrar su propio mensaje.
 */
export function describeTaskError(
  error: unknown,
  knownFields: readonly string[] = TASK_FIELDS,
): TaskErrorView {
  if (!(error instanceof ApiError)) {
    return { general: GENERIC_ERROR, fields: {}, conflictDay: null }
  }
  if (error.status === 409 && error.conflictDay) {
    return { general: conflictMessage(error), fields: {}, conflictDay: error.conflictDay }
  }
  if (error.status === 422 && error.fieldErrors.length > 0) {
    const fields: Partial<Record<string, string>> = {}
    const general: string[] = []
    for (const { field, message } of error.fieldErrors) {
      if (knownFields.includes(field)) fields[field] = fields[field] ? `${fields[field]} ${message}` : message
      else general.push(message)
    }
    return { general: general.length > 0 ? general.join(' ') : null, fields, conflictDay: null }
  }
  return { general: error.message, fields: {}, conflictDay: null }
}
