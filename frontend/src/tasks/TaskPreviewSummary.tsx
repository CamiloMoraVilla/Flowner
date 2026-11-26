// Resumen de la vista previa del calendario: solo muestra lo que devuelve el backend.

import { formatDateLong } from '../format/dates.ts'
import { businessDays } from '../format/labels.ts'
import type { PreviewState } from './useTaskPreview.ts'
import './TaskPreviewSummary.css'

interface TaskPreviewSummaryProps {
  state: PreviewState
  /** Fecha de inicio tal como la escribió la persona, para saber si el servidor la ajustó. */
  typedStart: string
  /** Nombre del responsable elegido, para el aviso del límite. */
  assigneeName?: string
}

export default function TaskPreviewSummary({
  state,
  typedStart,
  assigneeName,
}: TaskPreviewSummaryProps) {
  return (
    <section className="task-preview" aria-label="Vista previa del calendario" aria-live="polite">
      {state.status === 'idle' && (
        <p className="hint">Elige el tipo, la categoría o los días y la fecha de inicio para ver el fin.</p>
      )}
      {state.status === 'loading' && <p className="hint">Calculando…</p>}
      {state.status === 'error' && <p className="error-text">{state.message}</p>}
      {state.status === 'ready' && (
        <>
          <p>
            Inicio: {formatDateLong(state.data.start_date)}
            {state.data.start_date !== typedStart && (
              <span className="hint task-preview-note"> Empieza el siguiente día hábil</span>
            )}
          </p>
          <p>
            Duración: {businessDays(state.data.development_days)}
          </p>
          <p>
            {state.data.end_date
              ? `Fin: ${formatDateLong(state.data.end_date)}`
              : 'Sin fecha de fin hasta retomar'}
          </p>
          {state.data.conflict_day && (
            <p className="task-preview-warning">
              {assigneeName || 'El responsable'} ya tendría 3 tareas activas el{' '}
              {formatDateLong(state.data.conflict_day)}; no se podrá guardar así.
            </p>
          )}
        </>
      )}
    </section>
  )
}
