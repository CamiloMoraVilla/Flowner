// Gestión de clientes (solo el líder): lista, alta, renombrar en línea y activar o desactivar.

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'

import { api } from '../api/client.ts'
import { errorMessage } from '../shell/errors.ts'
import type { ClientOut } from '../types.ts'
import './ClientsPanel.css'

type Load =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready' }

function sorted(clients: ClientOut[]): ClientOut[] {
  return [...clients].sort((a, b) => a.name.localeCompare(b.name, 'es', { sensitivity: 'base' }))
}

export default function ClientsPanel() {
  const uid = useId()
  const [clients, setClients] = useState<ClientOut[]>([])
  const [load, setLoad] = useState<Load>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)

  const [newName, setNewName] = useState('')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)

  const [editingId, setEditingId] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [busyId, setBusyId] = useState<number | null>(null)
  const [rowError, setRowError] = useState<{ id: number; message: string } | null>(null)
  const renameButtons = useRef(new Map<number, HTMLButtonElement>())
  const renameInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let active = true
    api.clients().then(
      (lista) => {
        if (!active) return
        setClients(sorted(lista))
        setLoad({ status: 'ready' })
      },
      (fallo: unknown) => {
        if (active) setLoad({ status: 'error', message: errorMessage(fallo) })
      },
    )
    return () => {
      active = false
    }
  }, [attempt])

  const retry = useCallback(() => {
    setLoad({ status: 'loading' })
    setAttempt((n) => n + 1)
  }, [])

  // Al empezar a renombrar el foco va al campo; al terminar vuelve al botón «Renombrar» de la fila.
  const restoreFocusTo = useRef<number | null>(null)
  useEffect(() => {
    if (editingId !== null) {
      renameInput.current?.focus()
    } else if (restoreFocusTo.current !== null) {
      renameButtons.current.get(restoreFocusTo.current)?.focus()
      restoreFocusTo.current = null
    }
  }, [editingId])

  function replace(updated: ClientOut) {
    setClients((previo) => sorted(previo.map((c) => (c.id === updated.id ? updated : c))))
  }

  async function create(event: FormEvent) {
    event.preventDefault()
    if (creating) return
    const name = newName.trim()
    if (!name) {
      setCreateError('Escribe el nombre del cliente.')
      return
    }
    setCreating(true)
    setCreateError(null)
    try {
      const created = await api.createClient(name)
      setClients((previo) => sorted([...previo, created]))
      setNewName('')
    } catch (fallo) {
      setCreateError(errorMessage(fallo))
    } finally {
      setCreating(false)
    }
  }

  function startRename(client: ClientOut) {
    setRowError(null)
    setDraft(client.name)
    setEditingId(client.id)
  }

  function stopRename(client: ClientOut) {
    restoreFocusTo.current = client.id
    setEditingId(null)
  }

  async function saveRename(client: ClientOut, event?: FormEvent) {
    event?.preventDefault()
    if (busyId !== null) return
    const name = draft.trim()
    if (!name) {
      setRowError({ id: client.id, message: 'Escribe el nombre del cliente.' })
      return
    }
    if (name === client.name) {
      stopRename(client)
      return
    }
    setBusyId(client.id)
    setRowError(null)
    try {
      replace(await api.updateClient(client.id, { name }))
      stopRename(client)
    } catch (fallo) {
      setRowError({ id: client.id, message: errorMessage(fallo) })
    } finally {
      setBusyId(null)
    }
  }

  async function toggleActive(client: ClientOut) {
    if (busyId !== null) return
    setBusyId(client.id)
    setRowError(null)
    try {
      replace(await api.updateClient(client.id, { is_active: !client.is_active }))
    } catch (fallo) {
      setRowError({ id: client.id, message: errorMessage(fallo) })
    } finally {
      setBusyId(null)
    }
  }

  function onRenameKeyDown(client: ClientOut, event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      stopRename(client)
    }
  }

  return (
    <section className="clients-panel" aria-label="Clientes">
      <form className="card clients-new" onSubmit={create} noValidate aria-busy={creating}>
        <h2>Nuevo cliente</h2>
        <div className="clients-new-row">
          <div className="field clients-new-field">
            <label htmlFor={`${uid}-new`}>Nombre del cliente</label>
            <input
              id={`${uid}-new`}
              className="input"
              type="text"
              maxLength={200}
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              disabled={creating}
              aria-invalid={createError ? true : undefined}
              aria-describedby={createError ? `${uid}-new-error` : undefined}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={creating}>
            Crear cliente
          </button>
        </div>
        {createError && (
          <p id={`${uid}-new-error`} role="alert" className="error-text">
            {createError}
          </p>
        )}
      </form>

      {load.status === 'loading' && (
        <p role="status" className="hint">
          Cargando…
        </p>
      )}
      {load.status === 'error' && (
        <div role="alert" className="clients-load-error">
          <p className="error-text">{load.message}</p>
          <button type="button" className="btn" onClick={retry}>
            Reintentar
          </button>
        </div>
      )}

      {load.status === 'ready' &&
        (clients.length === 0 ? (
          <p className="hint">Todavía no hay clientes.</p>
        ) : (
          <table className="table clients-table">
            <caption className="visually-hidden">Lista de clientes</caption>
            <thead>
              <tr>
                <th scope="col">Nombre</th>
                <th scope="col">Estado</th>
                <th scope="col">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {clients.map((client) => {
                const editing = editingId === client.id
                const busy = busyId === client.id
                const error = rowError?.id === client.id ? rowError.message : null
                return (
                  <tr key={client.id}>
                    <th scope="row" className="clients-name">
                      {editing ? (
                        <form
                          className="clients-rename"
                          onSubmit={(event) => saveRename(client, event)}
                          noValidate
                        >
                          <label htmlFor={`${uid}-rename-${client.id}`} className="visually-hidden">
                            Nuevo nombre de {client.name}
                          </label>
                          <input
                            ref={renameInput}
                            id={`${uid}-rename-${client.id}`}
                            className="input"
                            type="text"
                            maxLength={200}
                            value={draft}
                            onChange={(event) => setDraft(event.target.value)}
                            onKeyDown={(event) => onRenameKeyDown(client, event)}
                            disabled={busy}
                            aria-invalid={error ? true : undefined}
                          />
                          <button type="submit" className="btn btn-primary" disabled={busy}>
                            Guardar
                          </button>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => stopRename(client)}
                            disabled={busy}
                          >
                            Cancelar
                          </button>
                        </form>
                      ) : (
                        client.name
                      )}
                      {error && (
                        <p role="alert" className="error-text">
                          {error}
                        </p>
                      )}
                    </th>
                    <td>
                      <span className={client.is_active ? 'badge clients-active' : 'badge clients-inactive'}>
                        {client.is_active ? 'Activo' : 'Inactivo'}
                      </span>
                    </td>
                    <td>
                      {!editing && (
                        <div className="clients-actions">
                          <button
                            type="button"
                            className="btn"
                            ref={(node) => {
                              if (node) renameButtons.current.set(client.id, node)
                              else renameButtons.current.delete(client.id)
                            }}
                            onClick={() => startRename(client)}
                            disabled={busyId !== null}
                            aria-label={`Renombrar ${client.name}`}
                          >
                            Renombrar
                          </button>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => toggleActive(client)}
                            disabled={busyId !== null}
                            aria-label={`${client.is_active ? 'Desactivar' : 'Activar'} ${client.name}`}
                          >
                            {client.is_active ? 'Desactivar' : 'Activar'}
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ))}
    </section>
  )
}
