// Aviso «Tareas por vencer», abajo a la derecha, una vez por ingreso (`useDueSoon`).
//
// - Muestra hasta 5 tareas (el backend ya las manda ordenadas: atrasadas primero) y «y N más».
// - El líder ve además el responsable de cada una; el desarrollador solo recibe las suyas del backend.
// - Se oculta solo a los 12 s; el ratón o el foco encima lo pausan y, al salir, la cuenta empieza de nuevo.
//   Si se pulsa una tecla mientras está a la vista, ya no se oculta solo (queda hasta cerrarlo).
// - La región `role="status"` está siempre en la página (vacía hasta que llega el aviso) para que los
//   lectores de pantalla anuncien el contenido al aparecer, sin robar el foco ni atraparlo.
// - Todo texto se pinta como texto (React): nada de HTML inyectado. El plazo sale de lo que manda el
//   backend (`dueSoonLabel`); aquí no se calculan fechas.

import { useEffect, useId, useRef, useState } from 'react'
import type { FocusEvent, KeyboardEvent } from 'react'

import { dueSoonLabel } from '../format/labels.ts'
import type { DueSoonResponse, UserOut } from '../types.ts'
import { IconClose } from './icons.tsx'
import './DueSoonToast.css'
import { useDueSoon } from './useDueSoon.ts'

/** Cuánto tarda en ocultarse solo (milisegundos). */
export const DUE_SOON_HIDE_MS = 12_000
/** Filas visibles; el resto se resume en «y N más». */
export const DUE_SOON_MAX_ROWS = 5

const MODIFIER_KEYS = new Set(['Shift', 'Control', 'Alt', 'Meta', 'AltGraph', 'CapsLock'])

interface DueSoonToastProps {
  user: UserOut
  /** «Ver en el Gantt». */
  onViewGantt: () => void
  /** Devuelve el foco a la vista cuando el aviso se cierra con el foco dentro (no queda en el <body>). */
  onRestoreFocus: () => void
  /** Hay un panel de detalle a la derecha: el aviso se corre para no taparlo. */
  panelOpen: boolean
}

export default function DueSoonToast(props: DueSoonToastProps) {
  const due = useDueSoon()
  return (
    <div role="status" aria-live="polite" className="due-soon-live">
      {due && <Toast due={due} {...props} />}
    </div>
  )
}

function Toast({ due, user, onViewGantt, onRestoreFocus, panelOpen }: DueSoonToastProps & { due: DueSoonResponse }) {
  const titleId = useId()
  const ref = useRef<HTMLElement>(null)
  const [open, setOpen] = useState(true)
  const [hovered, setHovered] = useState(false)
  const [focusedInside, setFocusedInside] = useState(false)
  const [keyboardUser, setKeyboardUser] = useState(false)
  const paused = hovered || focusedInside

  // Quien usa el teclado no puede llegar al aviso en 12 s (WCAG 2.2.1): la primera tecla que se pulsa
  // con el aviso a la vista (salvo las modificadoras solas) desactiva el ocultado automático de este
  // aviso; queda hasta que se cierre con su botón o con Escape.
  useEffect(() => {
    if (!open || keyboardUser) return
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (MODIFIER_KEYS.has(event.key)) return
      setKeyboardUser(true)
    }
    document.addEventListener('keydown', onKeyDown, true)
    return () => document.removeEventListener('keydown', onKeyDown, true)
  }, [open, keyboardUser])

  // La cuenta atrás corre solo si no hay ratón ni foco encima ni se usa el teclado; al soltar el ratón
  // o el foco vuelve a empezar completa.
  useEffect(() => {
    if (!open || paused || keyboardUser) return
    const timer = setTimeout(() => setOpen(false), DUE_SOON_HIDE_MS)
    return () => clearTimeout(timer)
  }, [open, paused, keyboardUser])

  if (!open) return null

  const rows = due.items.slice(0, DUE_SOON_MAX_ROWS)
  const more = Math.max(0, due.total - rows.length)
  const showAssignee = user.is_admin

  function close() {
    const hadFocus = ref.current?.contains(document.activeElement) ?? false
    setOpen(false)
    if (hadFocus) onRestoreFocus()
  }

  function viewGantt() {
    setOpen(false)
    onViewGantt()
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== 'Escape') return
    event.stopPropagation()
    close()
  }

  function onBlur(event: FocusEvent<HTMLElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocusedInside(false)
  }

  return (
    <section
      ref={ref}
      aria-labelledby={titleId}
      className={panelOpen ? 'due-soon due-soon--beside-panel' : 'due-soon'}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setFocusedInside(true)}
      onBlur={onBlur}
      onKeyDown={onKeyDown}
    >
      <header className="due-soon-header">
        <h2 id={titleId} className="due-soon-title">
          Tareas por vencer
        </h2>
        <button type="button" className="due-soon-close" aria-label="Cerrar aviso de tareas por vencer" onClick={close}>
          <IconClose />
        </button>
      </header>

      <ul className="due-soon-list">
        {rows.map((item) => (
          <li key={item.id} className="due-soon-row">
            <span className="due-soon-task" title={item.title}>
              {item.title}
            </span>
            <span className={`due-soon-tag due-soon-tag--${item.state}`}>{dueSoonLabel(item)}</span>
            <span className="due-soon-meta">
              {showAssignee ? `${item.client} · ${item.assignee}` : item.client}
            </span>
          </li>
        ))}
      </ul>

      {more > 0 && <p className="due-soon-more">y {more} más</p>}

      <footer className="due-soon-actions">
        <button type="button" className="btn due-soon-gantt" onClick={viewGantt}>
          Ver en el Gantt
        </button>
      </footer>
    </section>
  )
}
