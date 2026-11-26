// Formulario para crear y editar tareas, con vista previa en vivo del calendario (la calcula el
// backend; aquí solo se muestra).

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { api } from '../api/client.ts'
import { useAuth } from '../auth/AuthContext.tsx'
import { PRIORITY_LABEL, TYPE_LABEL } from '../format/labels.ts'
import Dialog from '../shell/Dialog.tsx'
import { errorMessage } from '../shell/errors.ts'
import type {
  ClientOut,
  TaskCreate,
  TaskOut,
  TaskPriority,
  TaskType,
  TaskUpdate,
  UserOut,
} from '../types.ts'
import { describeTaskError } from './taskErrors.ts'
import type { TaskField } from './taskErrors.ts'
import TaskPreviewSummary from './TaskPreviewSummary.tsx'
import { toPreviewInput, useTaskPreview } from './useTaskPreview.ts'
import './TaskFormDialog.css'

interface TaskFormDialogProps {
  mode: 'create' | 'edit'
  /** Obligatoria al editar. */
  task?: TaskOut
  onClose: () => void
  onSaved: (task: TaskOut) => void
}

interface Values {
  title: string
  description: string
  clientId: string
  type: TaskType
  category: string
  fixDays: string
  assigneeId: string
  priority: TaskPriority
  startDate: string
}

type FieldErrors = Partial<Record<TaskField, string>>

interface Person {
  id: number
  name: string
}

type Catalog =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; clients: ClientOut[]; developers: Person[] }

const MIN_DATE = '2000-01-01'
const MAX_DATE = '2100-12-31'

function initialValues(mode: 'create' | 'edit', task: TaskOut | undefined, ownId: number, isDeveloper: boolean): Values {
  if (mode === 'edit' && task) {
    return {
      title: task.title,
      description: task.description,
      clientId: String(task.client.id),
      type: task.type,
      category: task.category === null ? '' : String(task.category),
      fixDays: task.fix_days === null ? '' : String(task.fix_days),
      assigneeId: String(task.assignee.id),
      priority: task.priority,
      startDate: task.start_date,
    }
  }
  return {
    title: '',
    description: '',
    clientId: '',
    type: 'bot',
    category: '',
    fixDays: '',
    // Un desarrollador siempre se asigna a sí mismo; el líder elige (por omisión, él si desarrolla).
    assigneeId: isDeveloper ? String(ownId) : '',
    priority: 'medium',
    startDate: '',
  }
}

/** Revisa lo mínimo antes de enviar; el servidor sigue siendo quien decide. */
function validate(values: Values, needsAssignee: boolean, calendarLocked: boolean): FieldErrors {
  const errors: FieldErrors = {}
  if (!values.title.trim()) errors.title = 'Escribe un título.'
  if (!values.clientId) errors.client_id = 'Elige un cliente.'
  if (calendarLocked) return errors
  if (needsAssignee && !values.assigneeId) errors.assignee_id = 'Elige un responsable.'
  if (values.type !== 'fix') {
    if (!/^[1-4]$/.test(values.category)) errors.category = 'Elige una categoría.'
  } else if (!/^\d{1,4}$/.test(values.fixDays) || Number(values.fixDays) < 1 || Number(values.fixDays) > 3650) {
    errors.fix_days = 'Indica los días hábiles del Fix (un número entre 1 y 3650).'
  }
  if (!values.startDate) errors.start_date = 'Indica la fecha de inicio.'
  return errors
}

/** Solo los campos que cambiaron respecto de la tarea. */
function changesFrom(values: Values, task: TaskOut, isAdmin: boolean): TaskUpdate {
  const changes: TaskUpdate = {}
  if (values.title.trim() !== task.title) changes.title = values.title.trim()
  if (values.description !== task.description) changes.description = values.description
  if (Number(values.clientId) !== task.client.id) changes.client_id = Number(values.clientId)
  if (values.priority !== task.priority) changes.priority = values.priority
  if (isAdmin && values.assigneeId && Number(values.assigneeId) !== task.assignee.id) {
    changes.assignee_id = Number(values.assigneeId)
  }
  if (values.startDate && values.startDate !== task.start_date) changes.start_date = values.startDate
  if (task.type !== 'fix' && values.category && Number(values.category) !== task.category) {
    changes.category = Number(values.category)
  }
  if (task.type === 'fix' && values.fixDays && Number(values.fixDays) !== task.fix_days) {
    changes.fix_days = Number(values.fixDays)
  }
  return changes
}

export default function TaskFormDialog({ mode, task, onClose, onSaved }: TaskFormDialogProps) {
  const { user } = useAuth()
  if (!user) return null
  if (mode === 'edit' && !task) return null
  if (mode === 'edit' && task?.status === 'closed') {
    return (
      <Dialog title="Editar tarea" onClose={onClose}>
        <p>Una tarea cerrada no se puede editar.</p>
        <div className="shell-dialog-actions">
          <button type="button" className="btn btn-primary" onClick={onClose}>
            Cerrar
          </button>
        </div>
      </Dialog>
    )
  }
  return <TaskForm mode={mode} task={task} user={user} onClose={onClose} onSaved={onSaved} />
}

interface TaskFormProps extends TaskFormDialogProps {
  user: NonNullable<ReturnType<typeof useAuth>['user']>
}

function TaskForm({ mode, task, user, onClose, onSaved }: TaskFormProps) {
  const uid = useId()
  const fid = (field: string) => `${uid}-${field}`
  const isAdmin = user.is_admin
  const editing = mode === 'edit' && task !== undefined

  const [values, setValues] = useState<Values>(() =>
    initialValues(mode, task, user.id, user.is_developer),
  )
  const [catalog, setCatalog] = useState<Catalog>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [general, setGeneral] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  // Campo al que mover el foco cuando termine el envío (mientras envía los campos están deshabilitados).
  const pendingFocus = useRef<string | null>(null)

  useEffect(() => {
    if (!sending && pendingFocus.current) {
      document.getElementById(`${uid}-${pendingFocus.current}`)?.focus()
      pendingFocus.current = null
    }
  }, [sending, uid])

  useEffect(() => {
    let active = true
    Promise.all([api.clients(), isAdmin ? api.users() : Promise.resolve<UserOut[]>([])]).then(
      ([clients, users]) => {
        if (!active) return
        const developers = users
          .filter((candidate) => candidate.is_developer && candidate.is_active)
          .map(({ id, name }) => ({ id, name }))
        setCatalog({ status: 'ready', clients, developers })
      },
      (fallo: unknown) => {
        if (active) setCatalog({ status: 'error', message: errorMessage(fallo) })
      },
    )
    return () => {
      active = false
    }
  }, [attempt, isAdmin])

  const ready = catalog.status === 'ready'
  useEffect(() => {
    if (ready) document.getElementById(`${uid}-title`)?.focus()
  }, [ready, uid])

  const retry = useCallback(() => {
    setCatalog({ status: 'loading' })
    setAttempt((n) => n + 1)
  }, [])

  const status = editing ? task.status : null
  const calendarLocked = status === 'testing'
  const previewEnabled = ready && !calendarLocked

  // Opciones de cliente y responsable: solo activos, más el actual si ya no lo es.
  const clientOptions: Person[] =
    catalog.status === 'ready'
      ? [
          ...catalog.clients.filter((c) => c.is_active).map(({ id, name }) => ({ id, name })),
          ...(editing && !catalog.clients.some((c) => c.is_active && c.id === task.client.id)
            ? [{ id: task.client.id, name: task.client.name }]
            : []),
        ]
      : []
  const assigneeOptions: Person[] =
    catalog.status === 'ready'
      ? [
          ...catalog.developers,
          ...(editing && !catalog.developers.some((d) => d.id === task.assignee.id)
            ? [{ id: task.assignee.id, name: task.assignee.name }]
            : []),
        ]
      : []
  const ownName = editing ? task.assignee.name : user.name

  const chosenAssignee = isAdmin && values.assigneeId ? Number(values.assigneeId) : null
  const previewAssignee = editing && chosenAssignee === task.assignee.id ? null : chosenAssignee

  const previewInput = previewEnabled
    ? toPreviewInput({
        type: values.type,
        category: values.category,
        fixDays: values.fixDays,
        startDate: values.startDate,
        // Al editar solo se manda el responsable si el líder lo cambió: si no, el servidor usa el actual.
        assigneeId: previewAssignee,
        taskId: editing ? task.id : null,
      })
    : null
  const previewState = useTaskPreview(previewInput)

  function setValue<K extends keyof Values>(key: K, value: Values[K]) {
    setValues((previo) => ({ ...previo, [key]: value }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending || !ready) return
    const found = validate(values, isAdmin, calendarLocked)
    setErrors(found)
    setGeneral(null)
    const first = Object.keys(found)[0]
    if (first) {
      document.getElementById(fid(first))?.focus()
      return
    }

    if (editing) {
      const changes = changesFrom(values, task, isAdmin)
      if (Object.keys(changes).length === 0) {
        onClose()
        return
      }
      await send(() => api.updateTask(task.id, changes))
      return
    }
    const payload: TaskCreate = {
      title: values.title.trim(),
      description: values.description,
      client_id: Number(values.clientId),
      type: values.type,
      priority: values.priority,
      start_date: values.startDate,
      ...(values.type !== 'fix'
        ? { category: Number(values.category) }
        : { fix_days: Number(values.fixDays) }),
      // Un desarrollador no manda responsable: el servidor usa a quien llama.
      ...(isAdmin ? { assignee_id: Number(values.assigneeId) } : {}),
    }
    await send(() => api.createTask(payload))
  }

  async function send(action: () => Promise<TaskOut>) {
    setSending(true)
    try {
      const saved = await action()
      onSaved(saved)
    } catch (fallo) {
      const vista = describeTaskError(fallo)
      setErrors(vista.fields)
      setGeneral(vista.general)
      pendingFocus.current = Object.keys(vista.fields)[0] ?? null
    } finally {
      setSending(false)
    }
  }

  function fieldError(field: TaskField) {
    const message = errors[field]
    return message ? (
      <p id={fid(`${field}-error`)} role="alert" className="error-text">
        {message}
      </p>
    ) : null
  }

  function describedBy(field: TaskField, extra?: string) {
    const ids = [errors[field] ? fid(`${field}-error`) : null, extra ?? null].filter(Boolean)
    return ids.length > 0 ? ids.join(' ') : undefined
  }

  const disabled = sending || !ready
  const title = mode === 'create' ? 'Nueva tarea' : 'Editar tarea'

  return (
    <Dialog title={title} onClose={onClose} busy={sending} wide initialFocus="button">
      <form className="shell-form task-form" onSubmit={submit} noValidate aria-busy={sending || !ready}>
        {catalog.status === 'loading' && (
          <p role="status" className="hint">
            Cargando…
          </p>
        )}
        {catalog.status === 'error' && (
          <div role="alert" className="task-form-load-error">
            <p className="error-text">{catalog.message}</p>
            <button type="button" className="btn" onClick={retry}>
              Reintentar
            </button>
          </div>
        )}

        <div className="field task-form-wide">
          <label htmlFor={fid('title')}>Título</label>
          <input
            id={fid('title')}
            className="input"
            type="text"
            maxLength={200}
            value={values.title}
            onChange={(event) => setValue('title', event.target.value)}
            disabled={disabled}
            aria-invalid={errors.title ? true : undefined}
            aria-describedby={describedBy('title')}
          />
          {fieldError('title')}
        </div>

        <div className="field task-form-wide">
          <label htmlFor={fid('description')}>Descripción (opcional)</label>
          <textarea
            id={fid('description')}
            className="textarea"
            maxLength={5000}
            value={values.description}
            onChange={(event) => setValue('description', event.target.value)}
            disabled={disabled}
            aria-invalid={errors.description ? true : undefined}
            aria-describedby={describedBy('description')}
          />
          {fieldError('description')}
        </div>

        <div className="field">
          <label htmlFor={fid('client_id')}>Cliente</label>
          <select
            id={fid('client_id')}
            className="select"
            value={values.clientId}
            onChange={(event) => setValue('clientId', event.target.value)}
            disabled={disabled}
            aria-invalid={errors.client_id ? true : undefined}
            aria-describedby={describedBy('client_id')}
          >
            <option value="">Elige un cliente</option>
            {clientOptions.map((client) => (
              <option key={client.id} value={client.id}>
                {client.name}
              </option>
            ))}
          </select>
          {fieldError('client_id')}
        </div>

        <div className="field">
          <label htmlFor={fid('assignee_id')}>Responsable</label>
          {isAdmin ? (
            <select
              id={fid('assignee_id')}
              className="select"
              value={values.assigneeId}
              onChange={(event) => setValue('assigneeId', event.target.value)}
              disabled={disabled}
              aria-invalid={errors.assignee_id ? true : undefined}
              aria-describedby={describedBy('assignee_id')}
            >
              <option value="">Elige un responsable</option>
              {assigneeOptions.map((person) => (
                <option key={person.id} value={person.id}>
                  {person.name}
                </option>
              ))}
            </select>
          ) : (
            <input
              id={fid('assignee_id')}
              className="input"
              type="text"
              value={ownName}
              readOnly
              aria-describedby={describedBy('assignee_id')}
            />
          )}
          {fieldError('assignee_id')}
        </div>

        <div className="field">
          <label htmlFor={fid('type')}>Tipo</label>
          <select
            id={fid('type')}
            className="select"
            value={values.type}
            onChange={(event) => setValue('type', event.target.value as TaskType)}
            disabled={disabled || editing}
            aria-describedby={describedBy('type')}
          >
            <option value="bot">{TYPE_LABEL.bot}</option>
            <option value="migration">{TYPE_LABEL.migration}</option>
            <option value="fix">{TYPE_LABEL.fix}</option>
          </select>
          {fieldError('type')}
        </div>

        {values.type !== 'fix' ? (
          <div className="field">
            <label htmlFor={fid('category')}>Categoría</label>
            <select
              id={fid('category')}
              className="select"
              value={values.category}
              onChange={(event) => setValue('category', event.target.value)}
              disabled={disabled || calendarLocked}
              aria-invalid={errors.category ? true : undefined}
              aria-describedby={describedBy('category')}
            >
              <option value="">Elige una categoría</option>
              {[1, 2, 3, 4].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
            {fieldError('category')}
          </div>
        ) : (
          <div className="field">
            <label htmlFor={fid('fix_days')}>Días hábiles del Fix</label>
            <input
              id={fid('fix_days')}
              className="input"
              type="number"
              inputMode="numeric"
              min={1}
              max={3650}
              step={1}
              value={values.fixDays}
              onChange={(event) => setValue('fixDays', event.target.value)}
              disabled={disabled || calendarLocked}
              aria-invalid={errors.fix_days ? true : undefined}
              aria-describedby={describedBy('fix_days')}
            />
            {fieldError('fix_days')}
          </div>
        )}

        <div className="field">
          <label htmlFor={fid('priority')}>Prioridad</label>
          <select
            id={fid('priority')}
            className="select"
            value={values.priority}
            onChange={(event) => setValue('priority', event.target.value as TaskPriority)}
            disabled={disabled}
            aria-describedby={describedBy('priority')}
          >
            {(Object.keys(PRIORITY_LABEL) as TaskPriority[]).map((key) => (
              <option key={key} value={key}>
                {PRIORITY_LABEL[key]}
              </option>
            ))}
          </select>
          {fieldError('priority')}
        </div>

        <div className="field">
          <label htmlFor={fid('start_date')}>Fecha de inicio</label>
          <input
            id={fid('start_date')}
            className="input"
            type="date"
            min={MIN_DATE}
            max={MAX_DATE}
            value={values.startDate}
            onChange={(event) => setValue('startDate', event.target.value)}
            disabled={disabled || calendarLocked}
            aria-invalid={errors.start_date ? true : undefined}
            aria-describedby={describedBy('start_date')}
          />
          {fieldError('start_date')}
        </div>

        <div className="task-form-wide task-form-calendar">
          {calendarLocked && <p className="hint">En pruebas: el calendario no se puede cambiar</p>}
          {calendarLocked && isAdmin && (
            <p className="hint">Como líder puedes elegir otro responsable si el actual no está.</p>
          )}
          {status === 'paused' && (
            <p className="hint">Está pausada: la fecha de fin queda vacía hasta retomar.</p>
          )}
          {previewEnabled && (
            <TaskPreviewSummary
              state={previewState}
              typedStart={values.startDate}
              assigneeName={
                isAdmin
                  ? assigneeOptions.find((person) => String(person.id) === values.assigneeId)?.name
                  : ownName
              }
            />
          )}
        </div>

        {general && (
          <p role="alert" className="error-text task-form-wide task-form-general">
            {general}
          </p>
        )}

        <div className="shell-dialog-actions task-form-wide">
          {sending && (
            <span role="status" className="shell-busy-note">
              Guardando…
            </span>
          )}
          <button type="button" className="btn" onClick={onClose} disabled={sending}>
            Cancelar
          </button>
          <button type="submit" className="btn btn-primary" disabled={disabled}>
            {mode === 'create' ? 'Crear tarea' : 'Guardar cambios'}
          </button>
        </div>
      </form>
    </Dialog>
  )
}
