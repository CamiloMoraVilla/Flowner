// Regla de plegado: la elección guardada manda en pantallas anchas; por debajo de 1200 px la barra
// se pliega sola sin tocar esa elección, y al volver a haber espacio se recupera.

import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { NARROW_QUERY, SIDEBAR_KEY, useSidebarCollapsed } from './useSidebarCollapsed.ts'

type Listener = () => void

let narrow = false
const listeners = new Set<Listener>()

function setNarrow(value: boolean) {
  narrow = value
  act(() => listeners.forEach((listener) => listener()))
}

beforeEach(() => {
  narrow = false
  listeners.clear()
  window.localStorage.clear()
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      get matches() {
        return query === NARROW_QUERY && narrow
      },
      media: query,
      addEventListener: (_: string, listener: Listener) => listeners.add(listener),
      removeEventListener: (_: string, listener: Listener) => listeners.delete(listener),
    })),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useSidebarCollapsed', () => {
  it('ancha: sigue la elección guardada y la guarda al cambiarla', () => {
    window.localStorage.setItem(SIDEBAR_KEY, 'collapsed')
    const { result } = renderHook(() => useSidebarCollapsed())
    expect(result.current[0]).toBe(true)
    act(() => result.current[1]())
    expect(result.current[0]).toBe(false)
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBe('expanded')
  })

  it('estrecha (< 1200 px): se pliega sola aunque la elección guardada sea «desplegada», sin pisarla', () => {
    window.localStorage.setItem(SIDEBAR_KEY, 'expanded')
    narrow = true
    const { result } = renderHook(() => useSidebarCollapsed())
    expect(result.current[0]).toBe(true)
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBe('expanded')
  })

  it('al ensancharse recupera lo que la persona había elegido', () => {
    window.localStorage.setItem(SIDEBAR_KEY, 'expanded')
    const { result } = renderHook(() => useSidebarCollapsed())
    expect(result.current[0]).toBe(false)
    setNarrow(true)
    expect(result.current[0]).toBe(true)
    setNarrow(false)
    expect(result.current[0]).toBe(false)
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBe('expanded')
  })

  it('estrecha, el botón la despliega solo mientras dure la estrechez y no guarda nada', () => {
    const { result } = renderHook(() => useSidebarCollapsed())
    setNarrow(true)
    expect(result.current[0]).toBe(true)
    act(() => result.current[1]())
    expect(result.current[0]).toBe(false)
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBeNull()
    // Al ensancharse y volver a estrecharse se pliega otra vez.
    setNarrow(false)
    setNarrow(true)
    expect(result.current[0]).toBe(true)
  })

  it('sin matchMedia (o sin almacenamiento) funciona igual', () => {
    vi.stubGlobal('matchMedia', undefined)
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    const { result } = renderHook(() => useSidebarCollapsed())
    expect(result.current[0]).toBe(false)
  })
})
