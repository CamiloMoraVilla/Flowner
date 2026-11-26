// Barra lateral plegada o desplegada.
//
// Regla: la elección de la persona (plegar o desplegar con el botón) se recuerda en localStorage
// (`flowner-sidebar`). Por debajo de NARROW_QUERY (menos de 1200 px de ancho) la barra se pliega
// sola a solo iconos para dejar sitio al Gantt y al panel de detalle, SIN tocar la elección
// guardada: al volver a haber espacio se recupera lo que la persona había elegido. Si en una
// pantalla estrecha la persona pulsa el botón, la barra se despliega solo mientras dure esa
// estrechez (no se guarda); al ensancharse se vuelve a la elección guardada. Sin almacenamiento
// ni `matchMedia` funciona igual: solo se pierde la preferencia o el plegado automático.

import { useState, useSyncExternalStore } from 'react'

export const SIDEBAR_KEY = 'flowner-sidebar'
export const NARROW_QUERY = '(max-width: 1199px)'

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_KEY) === 'collapsed'
  } catch {
    return false
  }
}

function matches(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia(NARROW_QUERY).matches
}

function subscribe(listener: () => void): () => void {
  if (typeof window.matchMedia !== 'function') return () => {}
  const query = window.matchMedia(NARROW_QUERY)
  query.addEventListener('change', listener)
  return () => query.removeEventListener('change', listener)
}

/** `true` mientras la ventana mide menos de 1200 px de ancho. */
export function useNarrowViewport(): boolean {
  return useSyncExternalStore(subscribe, matches, () => false)
}

export function useSidebarCollapsed(): [boolean, () => void] {
  const narrow = useNarrowViewport()
  const [preferred, setPreferred] = useState(readCollapsed)
  // Desplegada a mano en una pantalla estrecha: se olvida al ensancharse.
  const [openWhileNarrow, setOpenWhileNarrow] = useState(false)
  const [wasNarrow, setWasNarrow] = useState(narrow)
  if (narrow !== wasNarrow) {
    setWasNarrow(narrow)
    setOpenWhileNarrow(false)
  }

  const collapsed = narrow ? !openWhileNarrow : preferred

  function toggle() {
    if (narrow) {
      setOpenWhileNarrow(!openWhileNarrow)
      return
    }
    const next = !preferred
    setPreferred(next)
    try {
      window.localStorage.setItem(SIDEBAR_KEY, next ? 'collapsed' : 'expanded')
    } catch {
      // Sin almacenamiento: vale para esta sesión.
    }
  }

  return [collapsed, toggle]
}
