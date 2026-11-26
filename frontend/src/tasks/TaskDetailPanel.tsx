// Panel lateral con el detalle de una tarea y sus acciones (editar, pausar, retomar, pruebas y,
// solo para el líder, cambiar el estado a mano).
// Las fechas se muestran tal cual las devuelve el backend; aquí no se calcula nada.

import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { api } from '../api/client.ts'
import OutcomeBadge from '../closed/OutcomeBadge.tsx'
import { formatDateLong, formatDateShort, formatRange } from '../format/dates.ts'
import { PRIORITY_LABEL, STATUS_BADGE_CLASS, STATUS_LABEL, businessDays, kindLong } from '../format/labels.ts'
import { useDialogBehavior } from '../shell/useDialogBehavior.ts'
import type { GanttTask, PreviousCycle, TaskOut, TestRunOut, UserOut } from '../types.ts'
import { taskActions } from './permissions.ts'
import StatusChangeDialog from './StatusChangeDialog.tsx'
import { describeTaskError } from './taskErrors.ts'
import './TaskDetailPanel.css'

export const REASSIGN_HINT = 'Si el responsable no está, puedes reasignar la tarea desde Editar.'

interface TaskDetailPanelProps {
  task: GanttTask | TaskOut
  user: UserOut
  onClose: () => void
  /** Se llama con la tarea que devolvió el servidor tras pausar o retomar. */
  onChanged: (task: TaskOut) => void
  onEdit: (task: TaskOut) => void
}

export default function TaskDetailPanel({
  task,
  user,
  onClose,
  onChanged,
  onEdit,
}: TaskDetailPanelProps) {
  const titleId = useId()
  const ref = useRef<HTMLElement>(null)
  const { onKeyDown } = useDialogBehavior(ref, { onClose, modal: false, initialFocus: 'root' })

  // Al elegir otra tarea con el panel abierto, el foco pasa al panel para leerla.
  useEffect(() => {
    ref.current?.focus()
  }, [task.id])

  const [statusOpenFor, setStatusOpenFor] = useState<number | null>(null)
  const actions = taskActions(user, task)

  function afterAction(updated: TaskOut) {
    onChanged(updated)
    ref.current?.focus()
  }

  const panel = (
    <aside
      ref={ref}
      role="dialog"
      aria-modal="false"
      aria-labelledby={titleId}
      tabIndex={-1}
      className="task-panel"
      onKeyDown={onKeyDown}
    >
      <header className="task-panel-header">
        <div className="task-panel-heading">
          <h2 id={titleId}>{task.title}</h2>
          <p className="task-panel-badges">
            <span className={STATUS_BADGE_CLASS[task.status]}>{STATUS_LABEL[task.status]}</span>
            {task.is_overdue && <span className="badge badge-overdue">Atrasada</span>}
          </p>
        </div>
        <button type="button" className="btn" onClick={onClose}>
          Cerrar
        </button>
      </header>

      <dl className="task-panel-details">
        <div>
          <dt>Cliente</dt>
          <dd>{task.client.name}</dd>
        </div>
        <div>
          <dt>Responsable</dt>
          <dd>{task.assignee.name}</dd>
        </div>
        <div>
          <dt>Tipo</dt>
          <dd>{kindLong(task)}</dd>
        </div>
        <div>
          <dt>Prioridad</dt>
          <dd>{PRIORITY_LABEL[task.priority]}</dd>
        </div>
        <div>
          <dt>Inicio</dt>
          <dd>{formatDateLong(task.start_date)}</dd>
        </div>
        <div>
          <dt>Fin</dt>
          <dd>{task.end_date ? formatDateLong(task.end_date) : 'Sin fecha de fin (pausada)'}</dd>
        </div>
        {task.status === 'closed' && task.closed_outcome && task.closed_on && (
          <>
            <div>
              <dt>Resultado</dt>
              <dd>
                <OutcomeBadge outcome={task.closed_outcome} />
              </dd>
            </div>
            <div>
              <dt>Cierre</dt>
              <dd>{formatDateLong(task.closed_on)}</dd>
            </div>
          </>
        )}
      </dl>

      <section aria-labelledby={`${titleId}-description`}>
        <h3 id={`${titleId}-description`}>Descripción</h3>
        {task.description.trim() ? (
          <p className="task-panel-description">{task.description}</p>
        ) : (
          <p className="hint">Sin descripción.</p>
        )}
      </section>

      <section aria-labelledby={`${titleId}-pauses`}>
        <h3 id={`${titleId}-pauses`}>Pausas</h3>
        {task.pauses.length === 0 ? (
          <p className="hint">Sin pausas.</p>
        ) : (
          <>
            <ul className="task-panel-pauses">
              {task.pauses.map((pause) => (
                <li key={pause.id}>
                  Desde {formatDateShort(pause.paused_on)}
                  {' · '}
                  {pause.resumed_on
                    ? `retomada el ${formatDateShort(pause.resumed_on)}`
                    : 'sigue pausada'}
                  {' · '}
                  {businessDays(pause.business_days)}
                </li>
              ))}
            </ul>
            <p>Total pausado: {businessDays(task.paused_business_days)}</p>
          </>
        )}
      </section>

      {task.tests.length > 0 && (
        <section aria-labelledby={`${titleId}-tests`}>
          <h3 id={`${titleId}-tests`}>Pruebas</h3>
          <ul className="task-panel-pauses">
            {task.tests.map((test) => (
              <li key={test.id}>
                {describeTestRun(test)}
                {test.previous_cycle && (
                  <span className="task-panel-previous">{describePreviousCycle(test.previous_cycle)}</span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {task.status === 'testing' && user.is_admin && task.assignee.id !== user.id && (
        <p className="hint">{REASSIGN_HINT}</p>
      )}

      {(actions.edit || actions.pause || actions.resume || actions.sendToTesting || user.is_admin) && (
        <section aria-label="Acciones" className="task-panel-actions">
          {actions.edit && (
            <button type="button" className="btn" onClick={() => onEdit(task)}>
              Editar
            </button>
          )}
          {(actions.pause || actions.resume) && (
            <DateActionForm
              key={`${task.id}-${task.status}-${actions.pause ? 'pause' : 'resume'}`}
              task={task}
              mode={actions.pause ? 'pause' : 'resume'}
              onChanged={afterAction}
            />
          )}
          {actions.sendToTesting && (
            <DateActionForm
              key={`${task.id}-${task.status}-testing`}
              task={task}
              mode="testing"
              onChanged={afterAction}
            />
          )}
          {user.is_admin && (
            <button type="button" className="btn" onClick={() => setStatusOpenFor(task.id)}>
              Cambiar estado
            </button>
          )}
        </section>
      )}
    </aside>
  )

  // El diálogo va junto al panel y no dentro de él: así Escape cierra solo el diálogo.
  return (
    <>
      {panel}
      {statusOpenFor === task.id && (
        <StatusChangeDialog
          task={task}
          onClose={() => setStatusOpenFor(null)}
          onChanged={afterAction}
        />
      )}
    </>
  )
}

/** «Antes de la falla: categoría 2, 11 nov – 20 nov, 3 días pausados», con los datos del backend. */
function describePreviousCycle(cycle: PreviousCycle): string {
  const kind = kindLong(cycle)
  const partes = [cycle.type === 'fix' ? kind : kind.replace('Categoría', 'categoría')]
  partes.push(
    cycle.end_date
      ? formatRange(cycle.start_date, cycle.end_date)
      : `desde ${formatDateShort(cycle.start_date)}, sin fin`,
  )
  if (cycle.paused_business_days > 0) {
    const n = cycle.paused_business_days
    partes.push(`${n} ${n === 1 ? 'día pausado' : 'días pausados'}`)
  }
  return `Antes de la falla: ${partes.join(', ')}`
}

/** Texto de una pasada por pruebas, con las fechas y los días tal como los devuelve el backend. */
function describeTestRun(test: TestRunOut): string {
  const partes = [`Ingresó ${formatDateShort(test.entered_on)}`]
  const enPruebas = `${businessDays(test.business_days)} en pruebas`
  if (test.result === 'passed' && test.resolved_on) {
    partes.push(`aprobada el ${formatDateShort(test.resolved_on)}`, enPruebas)
  } else if (test.result === 'failed' && test.resolved_on) {
    partes.push(`fallida el ${formatDateShort(test.resolved_on)}`, enPruebas)
    if (test.correction_days !== null) {
      partes.push(`${test.correction_days} ${test.correction_days === 1 ? 'día' : 'días'} de corrección`)
    }
  } else if (test.result === 'cancelled' && test.resolved_on) {
    partes.push(`cancelada el ${formatDateShort(test.resolved_on)}`, enPruebas)
  } else {
    partes.push('pendiente', enPruebas)
  }
  return partes.join(' · ')
}

type DateAction = 'pause' | 'resume' | 'testing'

const DATE_ACTION: Record<DateAction, { label: string; button: string }> = {
  pause: { label: 'Fecha de pausa', button: 'Pausar' },
  resume: { label: 'Fecha de retoma', button: 'Retomar' },
  testing: { label: 'Fecha de ingreso a pruebas', button: 'Pasar a pruebas' },
}

interface DateActionFormProps {
  task: GanttTask | TaskOut
  mode: DateAction
  onChanged: (task: TaskOut) => void
}

/** Pausar, retomar o pasar a pruebas: la fecha es opcional (vacío = hoy) y nunca se calcula aquí. */
function DateActionForm({ task, mode, onChanged }: DateActionFormProps) {
  const uid = useId()
  const [date, setDate] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const { label, button } = DATE_ACTION[mode]

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending) return
    setSending(true)
    setError(null)
    const body = date ? { date } : {}
    try {
      const updated =
        mode === 'pause'
          ? await api.pauseTask(task.id, body)
          : mode === 'resume'
            ? await api.resumeTask(task.id, body)
            : await api.sendToTesting(task.id, body)
      onChanged(updated)
    } catch (fallo) {
      setError(describeTaskError(fallo).general)
    } finally {
      setSending(false)
    }
  }

  return (
    <form className="task-panel-pause" onSubmit={submit} noValidate aria-busy={sending}>
      <div className="field">
        <label htmlFor={`${uid}-date`}>{label}</label>
        <input
          id={`${uid}-date`}
          className="input"
          type="date"
          min="2000-01-01"
          max="2100-12-31"
          value={date}
          onChange={(event) => setDate(event.target.value)}
          disabled={sending}
          aria-describedby={`${uid}-hint`}
        />
        <p id={`${uid}-hint`} className="hint">
          Vacío = hoy
        </p>
      </div>
      {error && (
        <p role="alert" className="error-text">
          {error}
        </p>
      )}
      <div className="task-panel-pause-actions">
        <button
          type="submit"
          className={mode === 'testing' ? 'btn' : 'btn btn-primary'}
          disabled={sending}
        >
          {button}
        </button>
        {sending && (
          <span role="status" className="hint">
            Guardando…
          </span>
        )}
      </div>
    </form>
  )
}
