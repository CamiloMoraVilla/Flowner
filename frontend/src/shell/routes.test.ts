import { describe, expect, it } from 'vitest'

import { DEFAULT_ROUTE, ROUTES, parseRoute, routeHash } from './routes.ts'

describe('rutas por hash', () => {
  it('cada vista tiene su hash y vuelve a ella', () => {
    expect(ROUTES.map(routeHash)).toEqual([
      '#/dashboard',
      '#/gantt',
      '#/testing',
      '#/closed',
      '#/clients',
    ])
    for (const route of ROUTES) expect(parseRoute(routeHash(route), true)).toBe(route)
  })

  it('la vista por omisión es el Dashboard', () => {
    expect(DEFAULT_ROUTE).toBe('dashboard')
    expect(parseRoute('', true)).toBe('dashboard')
    expect(parseRoute('#', false)).toBe('dashboard')
  })

  it('una ruta desconocida cae en el Dashboard', () => {
    for (const hash of ['#/nada', '#gantt', '#/gantt/otra', '#/Gantt', '#/', '/gantt']) {
      expect(parseRoute(hash, true), hash).toBe('dashboard')
    }
  })

  it('Clientes solo es para el líder', () => {
    expect(parseRoute('#/clients', true)).toBe('clients')
    expect(parseRoute('#/clients', false)).toBe('dashboard')
  })

  it('admite una barra final', () => {
    expect(parseRoute('#/gantt/', false)).toBe('gantt')
  })
})
