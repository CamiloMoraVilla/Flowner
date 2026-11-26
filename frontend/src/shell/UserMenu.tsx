// Menú de la persona: su avatar (iniciales) abre «Cambiar contraseña» y «Cerrar sesión».
// Teclado: Enter, Espacio o flecha abajo abren; flechas, Inicio y Fin mueven; Escape cierra y
// devuelve el foco al botón.

import { useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import type { UserOut } from '../types.ts'
import Avatar from './Avatar.tsx'
import { IconKey, IconLogout } from './icons.tsx'
import './UserMenu.css'

interface UserMenuProps {
  user: UserOut
  onChangePassword: () => void
  onLogout: () => void
}

export default function UserMenu({ user, onChangePassword, onLogout }: UserMenuProps) {
  const menuId = useId()
  const [open, setOpen] = useState(false)
  const [focusLast, setFocusLast] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLUListElement>(null)

  function items(): HTMLElement[] {
    return Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
  }

  // Al abrir, el foco pasa a la primera (o última) opción.
  useEffect(() => {
    if (!open) return
    const lista = items()
    ;(focusLast ? lista[lista.length - 1] : lista[0])?.focus()
  }, [open, focusLast])

  // Clic fuera del menú lo cierra.
  useEffect(() => {
    if (!open) return
    function onPointerDown(event: MouseEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => document.removeEventListener('mousedown', onPointerDown)
  }, [open])

  function close(returnFocus: boolean) {
    setOpen(false)
    if (returnFocus) triggerRef.current?.focus()
  }

  function choose(action: () => void) {
    // El foco vuelve al botón antes de actuar: así los diálogos lo devuelven a un elemento vivo.
    close(true)
    action()
  }

  function onTriggerKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape' && open) {
      event.preventDefault()
      close(true)
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setFocusLast(event.key === 'ArrowUp')
      setOpen(true)
    }
  }

  function onMenuKeyDown(event: KeyboardEvent) {
    const lista = items()
    const actual = lista.indexOf(document.activeElement as HTMLElement)
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault()
        lista[(actual + 1) % lista.length]?.focus()
        break
      case 'ArrowUp':
        event.preventDefault()
        lista[(actual - 1 + lista.length) % lista.length]?.focus()
        break
      case 'Home':
        event.preventDefault()
        lista[0]?.focus()
        break
      case 'End':
        event.preventDefault()
        lista[lista.length - 1]?.focus()
        break
      case 'Escape':
        event.preventDefault()
        event.stopPropagation()
        close(true)
        break
      case 'Tab':
        close(false)
        break
    }
  }

  return (
    <div className="shell-user-menu" ref={rootRef}>
      <button
        ref={triggerRef}
        type="button"
        className="shell-user-button"
        aria-label={user.name}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => {
          setFocusLast(false)
          setOpen((estaba) => !estaba)
        }}
        onKeyDown={onTriggerKeyDown}
      >
        <Avatar name={user.name} />
      </button>
      {open && (
        <ul
          id={menuId}
          ref={menuRef}
          role="menu"
          aria-label="Menú de usuario"
          className="card shell-menu"
          onKeyDown={onMenuKeyDown}
        >
          <li role="none">
            <button
              type="button"
              role="menuitem"
              className="shell-menu-item"
              onClick={() => choose(onChangePassword)}
            >
              <IconKey width={18} height={18} />
              Cambiar contraseña
            </button>
          </li>
          <li role="none">
            <button
              type="button"
              role="menuitem"
              className="shell-menu-item"
              onClick={() => choose(onLogout)}
            >
              <IconLogout width={18} height={18} />
              Cerrar sesión
            </button>
          </li>
        </ul>
      )}
    </div>
  )
}
