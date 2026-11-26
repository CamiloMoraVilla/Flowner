// Diálogo para cambiar la contraseña de quien tiene la sesión abierta.

import { useId, useState } from 'react'
import type { FormEvent } from 'react'

import { ApiError, api } from '../api/client.ts'
import Dialog from '../shell/Dialog.tsx'
import { errorMessage } from '../shell/errors.ts'

interface ChangePasswordDialogProps {
  onClose: () => void
}

interface Problems {
  general: string | null
  current: string | null
  next: string | null
  repeat: string | null
}

const NO_PROBLEMS: Problems = { general: null, current: null, next: null, repeat: null }

/** Reparte los errores del servidor entre los campos y el aviso general. */
function problemsFromServer(error: unknown): Problems {
  if (!(error instanceof ApiError) || error.fieldErrors.length === 0) {
    return { ...NO_PROBLEMS, general: errorMessage(error) }
  }
  const problems = { ...NO_PROBLEMS }
  const general: string[] = []
  for (const { field, message } of error.fieldErrors) {
    if (field === 'current_password') problems.current = message
    else if (field === 'new_password') problems.next = message
    else general.push(message)
  }
  problems.general = general.length > 0 ? general.join(' ') : null
  return problems
}

export default function ChangePasswordDialog({ onClose }: ChangePasswordDialogProps) {
  const uid = useId()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const [problems, setProblems] = useState<Problems>(NO_PROBLEMS)
  const [sending, setSending] = useState(false)
  const [done, setDone] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (sending) return
    if (!current || !next || !repeat) {
      setProblems({ ...NO_PROBLEMS, general: 'Completa los tres campos.' })
      return
    }
    if (next !== repeat) {
      setProblems({ ...NO_PROBLEMS, repeat: 'Las contraseñas nuevas no coinciden.' })
      return
    }
    setSending(true)
    setProblems(NO_PROBLEMS)
    try {
      await api.changePassword(current, next)
      setDone(true)
    } catch (fallo) {
      setProblems(problemsFromServer(fallo))
    } finally {
      setSending(false)
    }
  }

  if (done) {
    return (
      <Dialog key="done" title="Cambiar contraseña" onClose={onClose}>
        <p role="status">Contraseña cambiada</p>
        <div className="shell-dialog-actions">
          <button type="button" className="btn btn-primary" onClick={onClose}>
            Cerrar
          </button>
        </div>
      </Dialog>
    )
  }

  return (
    <Dialog title="Cambiar contraseña" onClose={onClose} busy={sending}>
      <form onSubmit={submit} noValidate aria-busy={sending} className="shell-form">
        <div className="field">
          <label htmlFor={`${uid}-current`}>Contraseña actual</label>
          <input
            id={`${uid}-current`}
            className="input"
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
            disabled={sending}
            aria-invalid={problems.current ? true : undefined}
            aria-describedby={problems.current ? `${uid}-current-error` : undefined}
          />
          {problems.current && (
            <p id={`${uid}-current-error`} role="alert" className="error-text">
              {problems.current}
            </p>
          )}
        </div>
        <div className="field">
          <label htmlFor={`${uid}-next`}>Contraseña nueva</label>
          <input
            id={`${uid}-next`}
            className="input"
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(event) => setNext(event.target.value)}
            disabled={sending}
            aria-invalid={problems.next ? true : undefined}
            aria-describedby={`${uid}-next-hint${problems.next ? ` ${uid}-next-error` : ''}`}
          />
          <p id={`${uid}-next-hint`} className="hint">
            Mínimo 12 caracteres
          </p>
          {problems.next && (
            <p id={`${uid}-next-error`} role="alert" className="error-text">
              {problems.next}
            </p>
          )}
        </div>
        <div className="field">
          <label htmlFor={`${uid}-repeat`}>Repite la contraseña nueva</label>
          <input
            id={`${uid}-repeat`}
            className="input"
            type="password"
            autoComplete="new-password"
            value={repeat}
            onChange={(event) => setRepeat(event.target.value)}
            disabled={sending}
            aria-invalid={problems.repeat ? true : undefined}
            aria-describedby={problems.repeat ? `${uid}-repeat-error` : undefined}
          />
          {problems.repeat && (
            <p id={`${uid}-repeat-error`} role="alert" className="error-text">
              {problems.repeat}
            </p>
          )}
        </div>

        {problems.general && (
          <p role="alert" className="error-text">
            {problems.general}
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
            Cambiar contraseña
          </button>
        </div>
      </form>
    </Dialog>
  )
}
