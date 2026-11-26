// Diálogos para registrar el resultado de una prueba: «Aprobada» (confirmación) y «Fallida»
// (días de corrección obligatorios). Solo el responsable los ve; el servidor es quien decide.

import { useId, useState } from 'react'
import type { FormEvent } from 'react'

import { api } from '../api/client.ts'
import Dialog from '../shell/Dialog.tsx'
import { describeTaskError, isStaleError } from '../tasks/taskErrors.ts'
import type { TaskOut } from '../types.ts'

export const LIMIT_NOTE = 'Libera cupo o mueve fechas y vuelve a intentarlo.'

interface ResultDialogProps {
  task: TaskOut
  onClose: () => void
  /** Se llama con la tarea que devolvió el servidor, después de registrar el resultado. */
  onDone: (task: TaskOut) => void
  /** El servidor dice que la tarea ya no está En pruebas (datos obsoletos): hay que recargar. */
  onStale?: () => void
}

export function ApproveDialog({ task, onClose, onDone, onStale }: ResultDialogProps) {
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)

  async function confirm() {
    if (sending) return
    setSending(true)
    setError(null)
    try {
      onDone(await api.testResult(task.id, { result: 'passed' }))
    } catch (fallo) {
      setError(describeTaskError(fallo).general)
      if (isStaleError(fallo)) onStale?.()
    } finally {
      setSending(false)
    }
  }

  return (
    <Dialog title="Prueba aprobada" onClose={onClose} busy={sending}>
      <p>{`¿Marcar «${task.title}» como aprobada? La tarea se cerrará.`}</p>
      {error && (
        <p role="alert" className="error-text">
          {error}
        </p>
      )}
      <div className="shell-dialog-actions">
        {sending && (
          <span role="status" className="shell-busy-note">
            Guardando…
          </span>
        )}
        <button type="button" className="btn" onClick={onClose} disabled={sending}>
          Cancelar
        </button>
        <button type="button" className="btn btn-primary" onClick={confirm} disabled={sending}>
          Confirmar aprobación
        </button>
      </div>
    </Dialog>
  )
}

const FIELDS = ['correction_days', 'date'] as const

export const FAIL_HELP =
  'La tarea volverá al Gantt como un Fix de corrección con esos días hábiles. Empieza en la fecha del resultado (o el siguiente día hábil) y deja de tener categoría y pausas; la categoría y las pausas anteriores quedan en el historial de la tarea.'

export function FailDialog({ task, onClose, onDone, onStale }: ResultDialogProps) {
  const uid = useId()
  const [days, setDays] = useState('')
  const [date, setDate] = useState('')
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<string, string>>>({})
  const [general, setGeneral] = useState<string | null>(null)
  const [sending, setSending] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending) return
    if (!/^\d{1,4}$/.test(days) || Number(days) < 1 || Number(days) > 3650) {
      setFieldErrors({
        correction_days: 'Indica los días de corrección (un número entero entre 1 y 3650).',
      })
      setGeneral(null)
      document.getElementById(`${uid}-days`)?.focus()
      return
    }
    setSending(true)
    setFieldErrors({})
    setGeneral(null)
    try {
      onDone(
        await api.testResult(task.id, {
          result: 'failed',
          correction_days: Number(days),
          ...(date ? { date } : {}),
        }),
      )
    } catch (fallo) {
      const vista = describeTaskError(fallo, FIELDS)
      setFieldErrors(vista.fields)
      setGeneral(vista.conflictDay && vista.general ? `${vista.general} ${LIMIT_NOTE}` : vista.general)
      if (isStaleError(fallo)) onStale?.()
    } finally {
      setSending(false)
    }
  }

  return (
    <Dialog title="Prueba fallida" onClose={onClose} busy={sending}>
      <form className="shell-form" onSubmit={submit} noValidate aria-busy={sending}>
        <div className="field">
          <label htmlFor={`${uid}-days`}>Días de corrección</label>
          <input
            id={`${uid}-days`}
            className="input"
            type="number"
            inputMode="numeric"
            min={1}
            max={3650}
            step={1}
            value={days}
            onChange={(event) => setDays(event.target.value)}
            disabled={sending}
            aria-invalid={fieldErrors.correction_days ? true : undefined}
            aria-describedby={`${uid}-days-hint${fieldErrors.correction_days ? ` ${uid}-days-error` : ''}`}
          />
          <p id={`${uid}-days-hint`} className="hint">
            {FAIL_HELP}
          </p>
          {fieldErrors.correction_days && (
            <p id={`${uid}-days-error`} role="alert" className="error-text">
              {fieldErrors.correction_days}
            </p>
          )}
        </div>
        <div className="field">
          <label htmlFor={`${uid}-date`}>Fecha del resultado</label>
          <input
            id={`${uid}-date`}
            className="input"
            type="date"
            min="2000-01-01"
            max="2100-12-31"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            disabled={sending}
            aria-invalid={fieldErrors.date ? true : undefined}
            aria-describedby={`${uid}-date-hint${fieldErrors.date ? ` ${uid}-date-error` : ''}`}
          />
          <p id={`${uid}-date-hint`} className="hint">
            Vacío = hoy
          </p>
          {fieldErrors.date && (
            <p id={`${uid}-date-error`} role="alert" className="error-text">
              {fieldErrors.date}
            </p>
          )}
        </div>
        {general && (
          <p role="alert" className="error-text">
            {general}
          </p>
        )}
        <div className="shell-dialog-actions">
          {sending && (
            <span role="status" className="shell-busy-note">
              Guardando…
            </span>
          )}
          <button type="button" className="btn" onClick={onClose} disabled={sending}>
            Cancelar
          </button>
          <button type="submit" className="btn btn-danger" disabled={sending}>
            Registrar prueba fallida
          </button>
        </div>
      </form>
    </Dialog>
  )
}
