// Tema de la interfaz: `data-theme="dark" | "light"` en <html>. El oscuro es el de omisión (no
// sigue al sistema). La preferencia se guarda en localStorage; si no hay almacenamiento (ventana
// privada, bloqueado) todo funciona igual, solo que no se recuerda.

import { useSyncExternalStore } from 'react'

export type Theme = 'dark' | 'light'

export const THEME_KEY = 'flowner-theme'
export const DEFAULT_THEME: Theme = 'dark'

function isTheme(value: unknown): value is Theme {
  return value === 'dark' || value === 'light'
}

export function readStoredTheme(): Theme {
  try {
    const stored = window.localStorage.getItem(THEME_KEY)
    return isTheme(stored) ? stored : DEFAULT_THEME
  } catch {
    return DEFAULT_THEME
  }
}

function currentTheme(): Theme {
  const attribute = document.documentElement.getAttribute('data-theme')
  return isTheme(attribute) ? attribute : DEFAULT_THEME
}

const listeners = new Set<() => void>()

/** Pone el tema en <html> (y avisa a quien lo muestra). No guarda nada. */
export function applyTheme(theme: Theme): void {
  document.documentElement.setAttribute('data-theme', theme)
  listeners.forEach((listener) => listener())
}

/** Aplica el tema guardado. Se llama desde main.tsx antes de pintar (la CSP no admite scripts en línea). */
export function initTheme(): Theme {
  const theme = readStoredTheme()
  applyTheme(theme)
  return theme
}

export function setTheme(theme: Theme): void {
  applyTheme(theme)
  try {
    window.localStorage.setItem(THEME_KEY, theme)
  } catch {
    // Sin almacenamiento: el tema vale para esta sesión.
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useTheme(): { theme: Theme; setTheme: (theme: Theme) => void; toggleTheme: () => void } {
  const theme = useSyncExternalStore(subscribe, currentTheme, () => DEFAULT_THEME)
  return {
    theme,
    setTheme,
    toggleTheme: () => setTheme(theme === 'dark' ? 'light' : 'dark'),
  }
}
