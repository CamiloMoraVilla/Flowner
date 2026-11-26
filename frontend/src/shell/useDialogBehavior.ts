// Comportamiento común de diálogos y paneles: foco inicial, Escape para cerrar, Tab y foco que no
// se escapan del diálogo (si es modal) y devolución del foco a quien lo tenía al abrirlo.

import { useCallback, useEffect, useRef } from 'react'
import type { KeyboardEvent, RefObject } from 'react'

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

function isFocusable(element: Element | null): element is HTMLElement | SVGElement {
  return (
    element !== null &&
    element !== document.body &&
    (element instanceof HTMLElement || element instanceof SVGElement) &&
    typeof element.focus === 'function'
  )
}

/**
 * Diálogos modales abiertos, del más antiguo al más reciente: solo el último atiende Escape y
 * defiende el foco (hay diálogos que se abren desde otro).
 */
const openModals: object[] = []

interface Options {
  onClose: () => void
  /** Modal: Tab y Mayús+Tab giran dentro del contenedor. Un panel lateral no es modal. */
  modal?: boolean
  /** Mientras se envía un formulario no se puede cerrar con Escape. */
  closeDisabled?: boolean
  /** Selector del elemento que recibe el foco al abrir; «root» = el propio contenedor; por
   *  omisión, el primer control. */
  initialFocus?: string
}

export function useDialogBehavior<T extends HTMLElement>(
  ref: RefObject<T | null>,
  { onClose, modal = true, closeDisabled = false, initialFocus }: Options,
) {
  const latest = useRef({ onClose, closeDisabled })
  useEffect(() => {
    latest.current = { onClose, closeDisabled }
  })
  const initialSelector = useRef(initialFocus)

  // Modal: Escape se escucha en `document` (no en el diálogo) y el foco no puede salir de él, aunque
  // se haga clic fuera o el diálogo esté dentro de un elemento que acepte foco. Se declara antes del
  // efecto de foco inicial para que sus limpiezas se ejecuten primero al cerrar.
  useEffect(() => {
    if (!modal) return
    const root = ref.current
    if (!root) return
    const token = {}
    openModals.push(token)
    const isTop = () => openModals[openModals.length - 1] === token
    let lastInside: HTMLElement | null = null

    function onFocusIn(event: FocusEvent) {
      if (!isTop() || !root) return
      const target = event.target
      if (target instanceof Node && root.contains(target)) {
        if (target instanceof HTMLElement) lastInside = target
        return
      }
      const usable =
        lastInside && lastInside.isConnected && !(lastInside as HTMLButtonElement).disabled
          ? lastInside
          : null
      ;(usable ?? root.querySelector<HTMLElement>(FOCUSABLE) ?? root).focus()
    }

    function onEscape(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape' || !isTop()) return
      event.preventDefault()
      if (!latest.current.closeDisabled) latest.current.onClose()
    }

    document.addEventListener('focusin', onFocusIn)
    document.addEventListener('keydown', onEscape)
    return () => {
      document.removeEventListener('focusin', onFocusIn)
      document.removeEventListener('keydown', onEscape)
      openModals.splice(openModals.indexOf(token), 1)
    }
  }, [modal, ref])

  useEffect(() => {
    // Puede ser un HTMLElement o un SVGElement (las barras del Gantt son `<g>`).
    const active = document.activeElement
    const previous = isFocusable(active) ? active : null
    // Si el elemento se vuelve a dibujar mientras el panel está abierto (el Gantt se recarga),
    // se vuelve a buscar por su `data-task-id`.
    const taskId = previous?.getAttribute('data-task-id') ?? null
    const root = ref.current
    const selector = initialSelector.current
    const target =
      selector === 'root'
        ? root
        : (selector && root?.querySelector<HTMLElement>(selector)) ||
          root?.querySelector<HTMLElement>(FOCUSABLE) ||
          root
    target?.focus()
    return () => {
      if (previous?.isConnected) {
        previous.focus()
      } else if (taskId !== null) {
        const again = Array.from(document.querySelectorAll<HTMLElement | SVGElement>('[data-task-id]'))
        // Hay barras ocultas (otra pestaña) con el mismo id: se busca la que está visible.
        again
          .find(
            (element) => element.getAttribute('data-task-id') === taskId && !element.closest('[hidden]'),
          )
          ?.focus()
      }
    }
  }, [ref])

  const onKeyDown = useCallback(
    (event: KeyboardEvent<T>) => {
      // En los modales Escape lo atiende `document`; el panel no modal lo atiende aquí.
      if (event.key === 'Escape' && !modal) {
        event.preventDefault()
        event.stopPropagation()
        if (!latest.current.closeDisabled) latest.current.onClose()
        return
      }
      if (event.key !== 'Tab' || !modal) return
      const root = ref.current
      if (!root) return
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE))
      if (items.length === 0) {
        event.preventDefault()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (event.shiftKey && (active === first || active === root)) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && active === last) {
        event.preventDefault()
        first.focus()
      }
    },
    [modal, ref],
  )

  return { onKeyDown }
}
