// Tablero de pruebas: tareas que esperan resultado, de la que más espera a la que menos.
// Los días hábiles en pruebas y las fechas vienen del backend; aquí solo se les da formato.

import { useCallback, useEffect, useId, useRef, useState } from 'react'

import { api } from '../api/client.ts'
import { formatDateShort } from '../format/dates.ts'
import { businessDays, kindLong, kindShort } from '../format/labels.ts'
import { errorMessage } from '../shell/errors.ts'
import { canRegisterTestResult } from '../tasks/permissions.ts'
import { REASSIGN_HINT } from '../tasks/TaskDetailPanel.tsx'
import type { TaskOut, TestingItem, UserOut } from '../types.ts'
import { ApproveDialog, FailDialog } from './TestResultDialogs.tsx'
import './TestingBoard.css'

interface TestingBoardProps {
  user: UserOut
  /** Cambia cuando hay que volver a pedir el tablero (después de cualquier acción sobre tareas). */
  refreshKey: number
  /** Se llama con la tarea que devolvió el servidor tras registrar un resultado. */
  onChanged: (task: TaskOut) => void
  /** Abre el detalle de la tarea. */
  onSelectTask?: (task: TaskOut) => void
  /** Cuántas tareas esperan, para el contador de la pestaña. */
  onCountChange?: (count: number) => void
  /** Los datos estaban obsoletos (409 o 404): hay que recargar Gantt, tablero y contador. */
  onStale?: () => void
}

type Load =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; items: TestingItem[] }

/** Aviso de lo que se acaba de registrar; se reemplaza con la siguiente acción. */
function resultNotice(kind: 'approve' | 'fail', task: TaskOut): string {
  if (kind === 'approve') return `«${task.title}» aprobada y cerrada.`
  return `«${task.title}» volvió al Gantt como ${kindLong(task)} desde el ${formatDateShort(task.start_date)}.`
}

type OpenDialog = { kind: 'approve' | 'fail'; task: TaskOut } | null

export default function TestingBoard({
  user,
  refreshKey,
  onChanged,
  onSelectTask,
  onCountChange,
  onStale,
}: TestingBoardProps) {
  const uid = useId()
  const [load, setLoad] = useState<Load>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [dialog, setDialog] = useState<OpenDialog>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const regionRef = useRef<HTMLElement>(null)
  // Tras registrar un resultado la fila desaparece al recargar: el foco pasa a la región.
  const focusAfterReload = useRef(false)
  const countRef = useRef(onCountChange)
  useEffect(() => {
    countRef.current = onCountChange
  })

  useEffect(() => {
    let active = true
    // Se conserva el tablero anterior mientras llega el nuevo (sin parpadeo).
    api.testing().then(
      (items) => {
        if (!active) return
        setLoad({ status: 'ready', items })
        countRef.current?.(items.length)
      },
      (fallo: unknown) => {
        if (active) setLoad({ status: 'error', message: errorMessage(fallo) })
      },
    )
    return () => {
      active = false
    }
  }, [refreshKey, attempt])

  useEffect(() => {
    if (load.status !== 'ready' || !focusAfterReload.current) return
    focusAfterReload.current = false
    const activo = document.activeElement
    if (!activo || activo === document.body) regionRef.current?.focus()
  }, [load])

  const retry = useCallback(() => {
    setLoad({ status: 'loading' })
    setAttempt((n) => n + 1)
  }, [])

  function done(kind: 'approve' | 'fail', task: TaskOut) {
    focusAfterReload.current = true
    setDialog(null)
    setNotice(resultNotice(kind, task))
    onChanged(task)
  }

  function stale() {
    setAttempt((n) => n + 1)
    onStale?.()
  }

  // El título de la vista («Pruebas») y su orden están en la barra superior.
  return (
    <section ref={regionRef} tabIndex={-1} aria-label="Tablero de pruebas" className="testing-board">
      <div role="status" aria-live="polite" className="testing-notice-slot">
        {notice && (
          <div className="testing-notice">
            <p>{notice}</p>
            <button type="button" className="btn btn-ghost" onClick={() => setNotice(null)}>
              Cerrar aviso
            </button>
          </div>
        )}
      </div>

      {load.status === 'loading' && (
        <p role="status" className="hint">
          Cargando…
        </p>
      )}
      {load.status === 'error' && (
        <div role="alert" className="testing-load-error">
          <p className="error-text">{load.message}</p>
          <button type="button" className="btn" onClick={retry}>
            Reintentar
          </button>
        </div>
      )}
      {load.status === 'ready' &&
        (load.items.length === 0 ? (
          <p className="hint">No hay Bots esperando prueba.</p>
        ) : (
          <table className="table testing-table">
            <caption className="visually-hidden">Tareas esperando resultado de prueba</caption>
            <thead>
              <tr>
                <th scope="col">Bot</th>
                <th scope="col">Cliente</th>
                <th scope="col">Responsable</th>
                <th scope="col">Ingresó a pruebas</th>
                <th scope="col">Días hábiles en pruebas</th>
                <th scope="col">Acción</th>
              </tr>
            </thead>
            <tbody>
              {load.items.map(({ task, entered_on, business_days_in_testing }) => {
                const nameId = `${uid}-bot-${task.id}`
                return (
                  <tr key={task.id}>
                    <th scope="row" className="testing-bot">
                      <button
                        type="button"
                        id={nameId}
                        className="testing-bot-button"
                        data-task-id={task.id}
                        onClick={() => onSelectTask?.(task)}
                      >
                        {task.title} <span className="hint">{kindShort(task)}</span>
                      </button>
                    </th>
                    <td>{task.client.name}</td>
                    <td>{task.assignee.name}</td>
                    <td>{formatDateShort(entered_on)}</td>
                    <td>{businessDays(business_days_in_testing)}</td>
                    <td>
                      {canRegisterTestResult(user, task) ? (
                        <div className="testing-actions">
                          <button
                            type="button"
                            className="btn btn-primary"
                            aria-describedby={nameId}
                            onClick={() => setDialog({ kind: 'approve', task })}
                          >
                            Aprobada
                          </button>
                          <button
                            type="button"
                            className="btn"
                            aria-describedby={nameId}
                            onClick={() => setDialog({ kind: 'fail', task })}
                          >
                            Fallida
                          </button>
                        </div>
                      ) : (
                        <>
                          <span className="hint">Solo el responsable registra el resultado.</span>
                          {user.is_admin && <span className="hint testing-hint">{REASSIGN_HINT}</span>}
                        </>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ))}

      {dialog?.kind === 'approve' && (
        <ApproveDialog
          task={dialog.task}
          onClose={() => setDialog(null)}
          onDone={(task) => done('approve', task)}
          onStale={stale}
        />
      )}
      {dialog?.kind === 'fail' && (
        <FailDialog
          task={dialog.task}
          onClose={() => setDialog(null)}
          onDone={(task) => done('fail', task)}
          onStale={stale}
        />
      )}
    </section>
  )
}
