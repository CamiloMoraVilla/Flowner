// Vista previa en vivo del calendario de una tarea.
//
// Pide al backend (`api.previewEnd`) el inicio ajustado, la duración y el fin. El frontend no calcula
// nada: espera 350 ms después del último cambio y descarta las respuestas de peticiones viejas.

import { useEffect, useState } from 'react'

import { api } from '../api/client.ts'
import { errorMessage } from '../shell/errors.ts'
import type { PreviewEndIn, PreviewEndOut, TaskType } from '../types.ts'

export const PREVIEW_DELAY_MS = 350

const MIN_DATE = '2000-01-01'
const MAX_DATE = '2100-12-31'

export type PreviewState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'ready'; data: PreviewEndOut }
  | { status: 'error'; message: string }

interface PreviewFields {
  type: TaskType
  /** Texto del selector de categoría («1» a «4») o vacío. */
  category: string
  /** Texto del campo de días del Fix. */
  fixDays: string
  /** Fecha escrita («AAAA-MM-DD») o vacío. */
  startDate: string
  /** Responsable elegido por el líder; `null` = quien llama (un desarrollador). */
  assigneeId: number | null
  /** Tarea que se edita (el servidor usa sus pausas y la excluye del límite); `null` al crear. */
  taskId?: number | null
}

/** Datos para la vista previa, o `null` mientras el formulario no tenga todo válido. */
export function toPreviewInput(fields: PreviewFields): PreviewEndIn | null {
  // Comparación de textos ISO: no se crean fechas.
  if (!/^\d{4}-\d{2}-\d{2}$/.test(fields.startDate)) return null
  if (fields.startDate < MIN_DATE || fields.startDate > MAX_DATE) return null

  const base = {
    start_date: fields.startDate,
    ...(fields.assigneeId === null ? {} : { assignee_id: fields.assigneeId }),
    ...(fields.taskId == null ? {} : { task_id: fields.taskId }),
  }
  if (fields.type !== 'fix') {
    if (!/^[1-4]$/.test(fields.category)) return null
    return { type: fields.type, category: Number(fields.category), ...base }
  }
  if (!/^\d{1,4}$/.test(fields.fixDays)) return null
  const days = Number(fields.fixDays)
  if (days < 1 || days > 3650) return null
  return { type: 'fix', fix_days: days, ...base }
}

type Settled = Extract<PreviewState, { status: 'ready' | 'error' }>

/**
 * `input` en `null` = todavía no hay datos válidos. Mientras espera el retraso o la respuesta
 * devuelve «loading»; una respuesta que llega tarde (de otros datos) nunca se muestra.
 */
export function useTaskPreview(input: PreviewEndIn | null, delayMs = PREVIEW_DELAY_MS): PreviewState {
  const key = input ? JSON.stringify(input) : null
  const [result, setResult] = useState<{ key: string; state: Settled } | null>(null)

  useEffect(() => {
    if (key === null) return
    let current = true
    const timer = setTimeout(() => {
      api
        .previewEnd(JSON.parse(key) as PreviewEndIn)
        .then(
          (data) => {
            if (current) setResult({ key, state: { status: 'ready', data } })
          },
          (fallo: unknown) => {
            if (current) setResult({ key, state: { status: 'error', message: errorMessage(fallo) } })
          },
        )
    }, delayMs)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [key, delayMs])

  if (key === null) return { status: 'idle' }
  if (result?.key === key) return result.state
  return { status: 'loading' }
}
