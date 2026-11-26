// Lista de tareas cerradas (entregadas y canceladas) con filtros y paginación del servidor.
// Todo lo filtra y ordena el backend (`GET /tasks/closed`); las fechas de los filtros se envían tal
// cual, sin calcular nada con ellas.

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { api } from '../api/client.ts'
import { formatDateShort } from '../format/dates.ts'
import { TYPE_LABEL } from '../format/labels.ts'
import { errorMessage } from '../shell/errors.ts'
import type { ClosedFilters, ClosedOutcome, ClosedPage, TaskOut, TaskType, UserOut } from '../types.ts'
import OutcomeBadge from './OutcomeBadge.tsx'
import './closed.css'

export interface ClosedTasksViewProps {
  user: UserOut
  /** Cambia cuando una acción sobre una tarea obliga a recargar (por ejemplo, reabrirla). */
  refreshKey: number
  /** Abre el panel de detalle de la tarea. */
  onSelectTask: (task: TaskOut) => void
  selectedTaskId: number | null
}

export const PAGE_SIZE = 25
export const SEARCH_DELAY_MS = 300
export const EMPTY_MESSAGE = 'No hay tareas cerradas con esos filtros'

interface Filters {
  q: string
  clientId: string
  developerId: string
  type: '' | TaskType
  outcome: '' | ClosedOutcome
  from: string
  to: string
}

const NO_FILTERS: Filters = { q: '', clientId: '', developerId: '', type: '', outcome: '', from: '', to: '' }

function toQuery(filters: Filters, offset: number): ClosedFilters {
  return {
    limit: PAGE_SIZE,
    offset,
    ...(filters.q ? { q: filters.q } : {}),
    ...(filters.clientId ? { client_id: Number(filters.clientId) } : {}),
    ...(filters.developerId ? { developer_id: Number(filters.developerId) } : {}),
    ...(filters.type ? { type: filters.type } : {}),
    ...(filters.outcome ? { outcome: filters.outcome } : {}),
    ...(filters.from ? { closed_from: filters.from } : {}),
    ...(filters.to ? { closed_to: filters.to } : {}),
  }
}

export default function ClosedTasksView({ refreshKey, onSelectTask, selectedTaskId }: ClosedTasksViewProps) {
  const uid = useId()
  const sectionRef = useRef<HTMLElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  // `search` es lo que se escribe; `filters.q` es lo que se consulta (tras 300 ms sin teclear).
  const [search, setSearch] = useState('')
  const [filters, setFilters] = useState<Filters>(NO_FILTERS)
  const [offset, setOffset] = useState(0)
  const [attempt, setAttempt] = useState(0)
  const [page, setPage] = useState<ClosedPage | null>(null)
  const [facets, setFacets] = useState<ClosedPage['facets']>({ clients: [], assignees: [] })
  const [error, setError] = useState<string | null>(null)
  const [loadedKey, setLoadedKey] = useState<string | null>(null)

  const requestKey = JSON.stringify([filters, offset, refreshKey, attempt])
  const loading = loadedKey !== requestKey

  useEffect(() => {
    const text = search.trim()
    if (text === filters.q) return
    const timer = setTimeout(() => {
      setFilters((current) => ({ ...current, q: text }))
      setOffset(0)
    }, SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [search, filters.q])

  useEffect(() => {
    let active = true
    // Se conserva la página anterior mientras llega la nueva (sin parpadeo).
    api.closedTasks(toQuery(filters, offset)).then(
      (response) => {
        if (!active) return
        // Tras reabrir la última tarea de la última página, la página queda vacía: se retrocede.
        if (response.items.length === 0 && response.total > 0 && offset > 0) {
          setOffset(Math.floor((response.total - 1) / PAGE_SIZE) * PAGE_SIZE)
          return
        }
        setPage(response)
        setFacets(response.facets)
        setError(null)
        setLoadedKey(requestKey)
      },
      (fallo: unknown) => {
        if (!active) return
        setError(errorMessage(fallo))
        setLoadedKey(requestKey)
      },
    )
    return () => {
      active = false
    }
  }, [filters, offset, requestKey])

  const retry = useCallback(() => {
    setError(null)
    setAttempt((n) => n + 1)
    // «Reintentar» desaparece al pulsarlo: el foco pasa a la vista (si no, caería al <body>).
    sectionRef.current?.focus()
  }, [])

  function change(patch: Partial<Filters>) {
    setFilters((current) => ({ ...current, ...patch }))
    setOffset(0)
  }

  function clear() {
    setSearch('')
    setFilters(NO_FILTERS)
    setOffset(0)
    // «Limpiar filtros» queda deshabilitado al pulsarlo: el foco pasa al campo de búsqueda.
    searchRef.current?.focus()
  }

  function rowKeyDown(event: KeyboardEvent, task: TaskOut) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      onSelectTask(task)
    }
  }

  const hasFilters = search !== '' || JSON.stringify(filters) !== JSON.stringify(NO_FILTERS)
  const showSkeleton = page === null && error === null
  const first = page && page.items.length > 0 ? page.offset + 1 : 0
  const last = page ? page.offset + page.items.length : 0

  // El título de la vista («Tareas cerradas») y su explicación están en la barra superior.
  return (
    <section ref={sectionRef} tabIndex={-1} className="closed" aria-label="Tareas cerradas">
      <form className="closed-filters" role="search" aria-label="Filtros" onSubmit={(event) => event.preventDefault()}>
        <div className="field closed-field--search">
          <label htmlFor={`${uid}-q`}>Buscar por título</label>
          <input
            ref={searchRef}
            id={`${uid}-q`}
            className="input"
            type="search"
            maxLength={100}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor={`${uid}-client`}>Cliente</label>
          <select
            id={`${uid}-client`}
            className="select"
            value={filters.clientId}
            onChange={(event) => change({ clientId: event.target.value })}
          >
            <option value="">Todos</option>
            {facets.clients.map((client) => (
              <option key={client.id} value={client.id}>
                {client.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${uid}-developer`}>Responsable</label>
          <select
            id={`${uid}-developer`}
            className="select"
            value={filters.developerId}
            onChange={(event) => change({ developerId: event.target.value })}
          >
            <option value="">Todos</option>
            {facets.assignees.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${uid}-type`}>Tipo</label>
          <select
            id={`${uid}-type`}
            className="select"
            value={filters.type}
            onChange={(event) => change({ type: event.target.value as Filters['type'] })}
          >
            <option value="">Todos</option>
            <option value="bot">{TYPE_LABEL.bot}</option>
            <option value="migration">{TYPE_LABEL.migration}</option>
            <option value="fix">{TYPE_LABEL.fix}</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${uid}-outcome`}>Resultado</label>
          <select
            id={`${uid}-outcome`}
            className="select"
            value={filters.outcome}
            onChange={(event) => change({ outcome: event.target.value as Filters['outcome'] })}
          >
            <option value="">Todas</option>
            <option value="delivered">Entregadas</option>
            <option value="cancelled">Canceladas</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${uid}-from`}>Cerrada desde</label>
          <input
            id={`${uid}-from`}
            className="input"
            type="date"
            min="2000-01-01"
            max="2100-12-31"
            value={filters.from}
            onChange={(event) => change({ from: event.target.value })}
          />
        </div>
        <div className="field">
          <label htmlFor={`${uid}-to`}>Cerrada hasta</label>
          <input
            id={`${uid}-to`}
            className="input"
            type="date"
            min="2000-01-01"
            max="2100-12-31"
            value={filters.to}
            onChange={(event) => change({ to: event.target.value })}
          />
        </div>
        <button type="button" className="btn btn-ghost closed-clear" onClick={clear} disabled={!hasFilters}>
          Limpiar filtros
        </button>
      </form>

      {showSkeleton && (
        <p role="status" className="hint">
          Cargando tareas cerradas…
        </p>
      )}

      {error !== null && (
        <div role="alert" className="closed-error">
          <p className="error-text">{error}</p>
          <button type="button" className="btn" onClick={retry}>
            Reintentar
          </button>
        </div>
      )}

      {page && error === null && page.items.length === 0 && (
        <div className="closed-empty empty-state">
          <p>{EMPTY_MESSAGE}</p>
        </div>
      )}

      {page && error === null && page.items.length > 0 && (
        <>
          <div className={loading ? 'closed-table-wrap is-refreshing' : 'closed-table-wrap'} aria-busy={loading}>
            <table className="table closed-table">
              <caption className="visually-hidden closed-sr">Tareas cerradas</caption>
              <thead>
                <tr>
                  <th scope="col">Título</th>
                  <th scope="col">Cliente</th>
                  <th scope="col">Responsable</th>
                  <th scope="col">Cierre</th>
                  <th scope="col">Resultado</th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((task) => {
                  const selected = task.id === selectedTaskId
                  return (
                    <tr
                      key={task.id}
                      tabIndex={0}
                      className={selected ? 'closed-row is-selected' : 'closed-row'}
                      aria-current={selected ? 'true' : undefined}
                      onClick={() => onSelectTask(task)}
                      onKeyDown={(event) => rowKeyDown(event, task)}
                    >
                      <td>
                        <span className="closed-title">
                          <span className="closed-title-text" title={task.title}>
                            {task.title}
                          </span>
                          {task.type === 'fix' && <span className="badge badge--fix closed-fix">Fix</span>}
                          {task.type === 'migration' && (
                            <span className="badge badge--migration">{TYPE_LABEL.migration}</span>
                          )}
                        </span>
                      </td>
                      <td>{task.client.name}</td>
                      <td>{task.assignee.name}</td>
                      <td>{task.closed_on ? formatDateShort(task.closed_on) : '—'}</td>
                      <td>{task.closed_outcome ? <OutcomeBadge outcome={task.closed_outcome} /> : '—'}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <nav className="closed-pager" aria-label="Paginación">
            <p aria-live="polite">{`Mostrando ${first}–${last} de ${page.total}`}</p>
            <div className="closed-pager-buttons">
              <button
                type="button"
                className="btn"
                disabled={page.offset <= 0 || loading}
                onClick={() => setOffset(Math.max(0, page.offset - PAGE_SIZE))}
              >
                Anterior
              </button>
              <button
                type="button"
                className="btn"
                disabled={page.offset + page.items.length >= page.total || loading}
                onClick={() => setOffset(page.offset + PAGE_SIZE)}
              >
                Siguiente
              </button>
            </div>
          </nav>
        </>
      )}
    </section>
  )
}
