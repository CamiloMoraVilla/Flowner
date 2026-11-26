// Campana de avisos de la barra superior. Solo la monta la carcasa para el líder (y solo ella pide
// el estado de las copias de seguridad). Sin avisos no hay insignia. Con avisos, su contenido está
// siempre en la página como `role="alert"` (se anuncia al llegar, como el antiguo aviso de la
// cabecera) y el panel desplegable lo muestra a quien lo abre. Escape o un clic fuera lo cierran.

import { useEffect, useId, useRef, useState } from 'react'

import { IconBell } from '../shell/icons.tsx'
import './OpsWarningsBell.css'
import { useOpsWarnings } from './useOpsWarnings.ts'

export default function OpsWarningsBell() {
  const warnings = useOpsWarnings()
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const rootRef = useRef<HTMLDivElement>(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const count = warnings.length

  useEffect(() => {
    if (!open) return
    function onPointerDown(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      setOpen(false)
      buttonRef.current?.focus()
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  const label = count === 0 ? 'Avisos, sin pendientes' : `Avisos, ${count} ${count === 1 ? 'pendiente' : 'pendientes'}`

  return (
    <div className="ops-bell" ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className="topbar-icon-button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={count > 0 || open ? panelId : undefined}
        onClick={() => setOpen((was) => !was)}
      >
        <IconBell />
        {count > 0 && (
          <span className="ops-bell-badge" aria-hidden="true">
            {count}
          </span>
        )}
      </button>

      {count > 0 ? (
        <div id={panelId} role="alert" className={open ? 'ops-bell-panel' : 'visually-hidden'}>
          <strong className="ops-bell-title">Atención con las copias de seguridad</strong>
          <ul className="ops-bell-list">
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : (
        open && (
          <div id={panelId} role="status" className="ops-bell-panel">
            <p className="hint">No hay avisos pendientes.</p>
          </div>
        )
      )}
    </div>
  )
}
