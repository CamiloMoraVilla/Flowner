// Ruta por hash, sin librería: `#/dashboard`, `#/gantt`, `#/testing`, `#/closed` y `#/clients`.
// Recargar conserva la vista, «atrás» funciona (cada cambio de hash es una entrada del historial) y
// una ruta desconocida, o `#/clients` sin ser líder, cae en el Dashboard.

import { useEffect, useSyncExternalStore } from 'react'

import type { AppRoute } from '../types.ts'

export const ROUTES: readonly AppRoute[] = ['dashboard', 'gantt', 'testing', 'closed', 'clients']
export const DEFAULT_ROUTE: AppRoute = 'dashboard'

/** Nombre corto de la vista (barra lateral). */
export const ROUTE_LABEL: Record<AppRoute, string> = {
  dashboard: 'Dashboard',
  gantt: 'Gantt',
  testing: 'Pruebas',
  closed: 'Cerradas',
  clients: 'Clientes',
}

/** Título y subtítulo de la vista (barra superior). */
export const ROUTE_HEADING: Record<AppRoute, { title: string; subtitle: string }> = {
  dashboard: { title: 'Dashboard', subtitle: 'Resumen del trabajo del equipo' },
  gantt: { title: 'Gantt', subtitle: 'Plan de trabajo por desarrollador' },
  testing: {
    title: 'Pruebas',
    subtitle: 'Tareas esperando el resultado de su prueba, de la que más espera a la que menos',
  },
  closed: {
    title: 'Tareas cerradas',
    subtitle: 'Entregadas y canceladas, de la que cerró más recientemente a la más antigua',
  },
  clients: { title: 'Clientes', subtitle: 'Clientes disponibles para las tareas' },
}

/** Título de la pestaña del navegador para una vista: «Dashboard · Flowner». */
export function routeDocumentTitle(route: AppRoute): string {
  return `${ROUTE_HEADING[route].title} · Flowner`
}

/** Quita el hash de la dirección (al cerrar sesión: la siguiente persona entra en el Dashboard). */
export function clearRouteHash(): void {
  try {
    if (window.location.hash) {
      window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
    }
  } catch {
    // Sin acceso al historial: el hash se queda y la ruta por omisión no cambia nada grave.
  }
}

export function routeHash(route: AppRoute): string {
  return `#/${route}`
}

/** Vista que corresponde a un hash; las que no existen o no se permiten caen en el Dashboard. */
export function parseRoute(hash: string, isAdmin: boolean): AppRoute {
  const name = /^#\/([a-z]+)\/?$/.exec(hash)?.[1]
  const route = ROUTES.find((candidate) => candidate === name)
  if (!route) return DEFAULT_ROUTE
  if (route === 'clients' && !isAdmin) return DEFAULT_ROUTE
  return route
}

const listeners = new Set<() => void>()

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  window.addEventListener('hashchange', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('hashchange', listener)
  }
}

function currentHash(): string {
  return window.location.hash
}

/** Cambia de vista: escribe el hash (queda en el historial) y avisa de inmediato a quien lo lee. */
export function navigateTo(route: AppRoute): void {
  const next = routeHash(route)
  if (window.location.hash !== next) window.location.hash = next
  listeners.forEach((listener) => listener())
}

/** Vista actual según el hash y la función para cambiarla. */
export function useRoute(isAdmin: boolean): [AppRoute, (route: AppRoute) => void] {
  const hash = useSyncExternalStore(subscribe, currentHash, () => '')
  const route = parseRoute(hash, isAdmin)

  // Deja la dirección en su forma canónica (entrada sin hash, ruta desconocida o no permitida)
  // sin añadir una entrada al historial.
  useEffect(() => {
    const canonical = routeHash(route)
    if (hash !== canonical && window.location.hash !== canonical) {
      window.history.replaceState(window.history.state, '', canonical)
    }
  }, [hash, route])

  return [route, navigateTo]
}
