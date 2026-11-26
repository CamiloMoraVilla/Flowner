// Diálogo del cambio manual de estado (solo el líder). Ofrece los destinos del estado actual, la
// fecha opcional, el motivo obligatorio y, al reabrir, los días del Fix. Nada se calcula aquí: el
// servidor valida, recalcula las fechas y responde con la tarea nueva.

import { useId, useState } from 'react'
import type { FormEvent } from 'react'

import { api } from '../api/client.ts'
import { STATUS_LABEL } from '../format/labels.ts'
import Dialog from '../shell/Dialog.tsx'
import type { ClosedOutcome, GanttTask, SetStatusBody, SetStatusTarget, TaskOut } from '../types.ts'
import {
  DAYS_MAX,
  DAYS_MIN,
  REASON_MAX,
  REASON_MIN,
  requiresDays,
  statusChangeOptions,
} from './statusChanges.ts'
import { describeTaskError } from './taskErrors.ts'
import './StatusChangeDialog.css'

const FIELDS = ['to', 'reason', 'date', 'days'] as const

const OUTCOME_OPTIONS: { value: ClosedOutcome; label: string; effect: string }[] = [
  {
    value: 'delivered',
    label: 'Entregada sin pruebas',
    effect: 'Cuenta como entregada en el dashboard y en los totales.',
  },
  {
    value: 'cancelled',
    label: 'Cancelada',
    effect: 'No se entregó: las canceladas no cuentan como entregadas en ningún total.',
  },
]

interface StatusChangeDialogProps {
  task: GanttTask | TaskOut
  onClose: () => void
  /** Se llama con la tarea que devolvió el servidor, antes de cerrar el diálogo. */
  onChanged: (task: TaskOut) => void
}

export default function StatusChangeDialog({ task, onClose, onChanged }: StatusChangeDialogProps) {
  const uid = useId()
  const options = statusChangeOptions(task.status)
  const [target, setTarget] = useState<SetStatusTarget | ''>(options.length === 1 ? options[0].to : '')
  const [date, setDate] = useState('')
  const [reason, setReason] = useState('')
  const [days, setDays] = useState('')
  const [outcome, setOutcome] = useState<ClosedOutcome>('delivered')
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<string, string>>>({})
  const [general, setGeneral] = useState<string | null>(null)
  const [sending, setSending] = useState(false)

  const askDays = requiresDays(task.status, target || null)
  const askOutcome = target === 'closed'
  const trimmedLength = reason.trim().length

  function focusField(name: string) {
    document.getElementById(`${uid}-${name}`)?.focus()
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending) return

    const errors: Partial<Record<string, string>> = {}
    if (!target) errors.to = 'Elige el nuevo estado de la tarea.'
    if (trimmedLength < REASON_MIN || trimmedLength > REASON_MAX) {
      errors.reason = `El motivo es obligatorio y debe tener entre ${REASON_MIN} y ${REASON_MAX} caracteres.`
    }
    if (askDays && (!/^\d{1,4}$/.test(days) || Number(days) < DAYS_MIN || Number(days) > DAYS_MAX)) {
      errors.days = `Indica los días del Fix (un número entero entre ${DAYS_MIN} y ${DAYS_MAX}).`
    }
    const firstInvalid = (['to', 'reason', 'days'] as const).find((name) => errors[name])
    if (firstInvalid || !target) {
      setFieldErrors(errors)
      setGeneral(null)
      if (firstInvalid) focusField(firstInvalid === 'to' ? `to-${options[0].to}` : firstInvalid)
      return
    }

    const body: SetStatusBody = {
      to: target,
      reason: reason.trim(),
      ...(date ? { date } : {}),
      ...(askDays ? { days: Number(days) } : {}),
      ...(askOutcome ? { outcome } : {}),
    }
    setSending(true)
    setFieldErrors({})
    setGeneral(null)
    try {
      const updated = await api.setStatus(task.id, body)
      onChanged(updated)
      onClose()
    } catch (fallo) {
      const vista = describeTaskError(fallo, FIELDS)
      setFieldErrors(vista.fields)
      setGeneral(vista.general)
    } finally {
      setSending(false)
    }
  }

  const reasonDescribedBy = [`${uid}-reason-count`, fieldErrors.reason ? `${uid}-reason-error` : '']
    .filter(Boolean)
    .join(' ')

  return (
    <Dialog title="Cambiar estado" onClose={onClose} busy={sending}>
      <form className="shell-form status-change-form" onSubmit={submit} noValidate aria-busy={sending}>
        <p>
          {`«${task.title}» está ${STATUS_LABEL[task.status]}. Solo el líder cambia el estado a mano; el cambio queda en la auditoría.`}
        </p>

        <fieldset className="status-change-options" disabled={sending}>
          <legend>Nuevo estado</legend>
          {options.map((option) => {
            const id = `${uid}-to-${option.to}`
            return (
              <div key={option.to} className="status-change-option">
                <input
                  id={id}
                  type="radio"
                  name={`${uid}-to`}
                  value={option.to}
                  checked={target === option.to}
                  onChange={() => setTarget(option.to)}
                  aria-describedby={`${id}-effect`}
                />
                <label htmlFor={id}>{option.label}</label>
                <p id={`${id}-effect`} className="hint">
                  {option.effect}
                </p>
              </div>
            )
          })}
          {fieldErrors.to && (
            <p role="alert" className="error-text">
              {fieldErrors.to}
            </p>
          )}
        </fieldset>

        {askOutcome && (
          <fieldset className="status-change-options status-change-outcome" disabled={sending}>
            <legend>Resultado del cierre</legend>
            {OUTCOME_OPTIONS.map((option) => {
              const id = `${uid}-outcome-${option.value}`
              return (
                <div key={option.value} className="status-change-option">
                  <input
                    id={id}
                    type="radio"
                    name={`${uid}-outcome`}
                    value={option.value}
                    checked={outcome === option.value}
                    onChange={() => setOutcome(option.value)}
                    aria-describedby={`${id}-effect`}
                  />
                  <label htmlFor={id}>{option.label}</label>
                  <p id={`${id}-effect`} className="hint">
                    {option.effect}
                  </p>
                </div>
              )
            })}
          </fieldset>
        )}

        <div className="field">
          <label htmlFor={`${uid}-date`}>Fecha del cambio</label>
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

        {askDays && (
          <div className="field">
            <label htmlFor={`${uid}-days`}>Días del Fix</label>
            <input
              id={`${uid}-days`}
              className="input"
              type="number"
              inputMode="numeric"
              min={DAYS_MIN}
              max={DAYS_MAX}
              step={1}
              value={days}
              onChange={(event) => setDays(event.target.value)}
              disabled={sending}
              aria-invalid={fieldErrors.days ? true : undefined}
              aria-describedby={`${uid}-days-hint${fieldErrors.days ? ` ${uid}-days-error` : ''}`}
            />
            <p id={`${uid}-days-hint`} className="hint">
              Días hábiles de desarrollo del Fix de reapertura (1 a 3650).
            </p>
            {fieldErrors.days && (
              <p id={`${uid}-days-error`} role="alert" className="error-text">
                {fieldErrors.days}
              </p>
            )}
          </div>
        )}

        <div className="field">
          <label htmlFor={`${uid}-reason`}>Motivo</label>
          <textarea
            id={`${uid}-reason`}
            className="textarea"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={sending}
            aria-invalid={fieldErrors.reason ? true : undefined}
            aria-describedby={reasonDescribedBy}
          />
          <p id={`${uid}-reason-count`} className="hint status-change-counter">
            {`${trimmedLength} de ${REASON_MAX} caracteres (mínimo ${REASON_MIN})`}
          </p>
          {fieldErrors.reason && (
            <p id={`${uid}-reason-error`} role="alert" className="error-text">
              {fieldErrors.reason}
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
          <button type="submit" className="btn btn-primary" disabled={sending}>
            Aplicar cambio
          </button>
        </div>
      </form>
    </Dialog>
  )
}
