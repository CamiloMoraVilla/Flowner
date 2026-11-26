import { act, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import ThemeToggle from './ThemeToggle.tsx'
import { THEME_KEY, initTheme, readStoredTheme, useTheme } from './theme.ts'

function html() {
  return document.documentElement.getAttribute('data-theme')
}

beforeEach(() => {
  window.localStorage.clear()
  document.documentElement.removeAttribute('data-theme')
})

describe('tema', () => {
  it('por omisión es el oscuro, también sin nada guardado', () => {
    expect(readStoredTheme()).toBe('dark')
    expect(initTheme()).toBe('dark')
    expect(html()).toBe('dark')
  })

  it('initTheme aplica el tema guardado antes de pintar', () => {
    window.localStorage.setItem(THEME_KEY, 'light')
    expect(initTheme()).toBe('light')
    expect(html()).toBe('light')
  })

  it('un valor guardado que no es un tema se ignora', () => {
    window.localStorage.setItem(THEME_KEY, 'azul')
    expect(readStoredTheme()).toBe('dark')
  })

  it('sin almacenamiento (lectura y escritura fallan) todo funciona', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    expect(initTheme()).toBe('dark')
    const { result } = renderHook(() => useTheme())
    act(() => result.current.setTheme('light'))
    expect(result.current.theme).toBe('light')
    expect(html()).toBe('light')
  })

  it('useTheme cambia el atributo, avisa a quien lo usa y guarda la preferencia', () => {
    initTheme()
    const { result } = renderHook(() => useTheme())
    expect(result.current.theme).toBe('dark')
    act(() => result.current.toggleTheme())
    expect(result.current.theme).toBe('light')
    expect(html()).toBe('light')
    expect(window.localStorage.getItem(THEME_KEY)).toBe('light')
    act(() => result.current.toggleTheme())
    expect(html()).toBe('dark')
    expect(window.localStorage.getItem(THEME_KEY)).toBe('dark')
  })
})

describe('ThemeToggle', () => {
  it('es un botón con nombre y aria-pressed según el tema claro', async () => {
    const user = userEvent.setup()
    initTheme()
    render(<ThemeToggle />)
    const boton = screen.getByRole('button', { name: 'Tema claro' })
    expect(boton).toHaveAttribute('aria-pressed', 'false')

    await user.click(boton)
    expect(boton).toHaveAttribute('aria-pressed', 'true')
    expect(html()).toBe('light')

    await user.click(boton)
    expect(boton).toHaveAttribute('aria-pressed', 'false')
    expect(html()).toBe('dark')
  })

  it('arranca con el tema claro si es el que está aplicado', () => {
    window.localStorage.setItem(THEME_KEY, 'light')
    initTheme()
    render(<ThemeToggle />)
    expect(screen.getByRole('button', { name: 'Tema claro' })).toHaveAttribute('aria-pressed', 'true')
  })
})
