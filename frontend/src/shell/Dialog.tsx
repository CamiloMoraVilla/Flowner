// Diálogo modal accesible: título enlazado, foco atrapado, Escape cierra y devuelve el foco.

import { useId, useRef } from 'react'
import type { ReactNode } from 'react'

import './Dialog.css'
import { useDialogBehavior } from './useDialogBehavior.ts'

interface DialogProps {
  title: string
  onClose: () => void
  /** Mientras se envía no se cierra con Escape. */
  busy?: boolean
  wide?: boolean
  /** Selector del control que recibe el foco al abrir. */
  initialFocus?: string
  children: ReactNode
}

export default function Dialog({
  title,
  onClose,
  busy = false,
  wide = false,
  initialFocus,
  children,
}: DialogProps) {
  const titleId = useId()
  const ref = useRef<HTMLDivElement>(null)
  const { onKeyDown } = useDialogBehavior(ref, { onClose, closeDisabled: busy, initialFocus })

  return (
    // Un clic en el fondo no cierra el diálogo ni le quita el foco.
    <div
      className="backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) event.preventDefault()
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={wide ? 'dialog shell-dialog shell-dialog-wide' : 'dialog shell-dialog'}
        onKeyDown={onKeyDown}
      >
        <h2 id={titleId} className="shell-dialog-title">
          {title}
        </h2>
        {children}
      </div>
    </div>
  )
}
