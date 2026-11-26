// Sesión de la persona que usa la aplicación.
//
// - Al montar recupera la sesión con `api.me()`; si no hay (401) queda «anonymous» sin error visible.
// - Si cualquier llamada posterior recibe 401, vuelve a «anonymous» con el aviso de sesión terminada.
// - El token CSRF lo guarda `api` solo en memoria.

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError, api, setUnauthorizedHandler } from '../api/client.ts'
import { clearDueSoonSeen } from '../shell/dueSoonSeen.ts'
import { errorMessage } from '../shell/errors.ts'
import { clearRouteHash } from '../shell/routes.ts'
import type { UserOut } from '../types.ts'

export const SESSION_ENDED_NOTICE = 'Tu sesión terminó. Entra de nuevo.'

export type AuthStatus = 'loading' | 'anonymous' | 'authenticated'

export interface AuthValue {
  user: UserOut | null
  status: AuthStatus
  /** Aviso para la pantalla de acceso (por ejemplo, que la sesión terminó). */
  notice: string | null
  /** Error al recuperar la sesión por un fallo que no es el 401 (por ejemplo, sin conexión). */
  loadError: string | null
  /** Vuelve a intentar recuperar la sesión. */
  retry: () => void
  /** Entra con correo y contraseña. Rechaza con `ApiError` si el servidor no acepta el acceso. */
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

interface AuthState {
  user: UserOut | null
  status: AuthStatus
  notice: string | null
  loadError: string | null
}

// oxlint-disable-next-line react/only-export-components
export const AuthContext = createContext<AuthValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({
    user: null,
    status: 'loading',
    notice: null,
    loadError: null,
  })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    api
      .me()
      .then((sesion) => {
        if (active) setState({ user: sesion.user, status: 'authenticated', notice: null, loadError: null })
      })
      .catch((fallo: unknown) => {
        if (!active) return
        // Sin sesión (401): se muestra el acceso sin error. Otro fallo (red, servidor) se avisa.
        const sinSesion = fallo instanceof ApiError && fallo.status === 401
        setState({
          user: null,
          status: 'anonymous',
          notice: null,
          loadError: sinSesion ? null : errorMessage(fallo),
        })
      })
    return () => {
      active = false
    }
  }, [attempt])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setState((previo) =>
        previo.status === 'authenticated'
          ? { user: null, status: 'anonymous', notice: SESSION_ENDED_NOTICE, loadError: null }
          : previo,
      )
    })
    return () => setUnauthorizedHandler(null)
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    const sesion = await api.login(email, password)
    // Cada ingreso vuelve a mostrar el aviso de tareas por vencer.
    clearDueSoonSeen()
    setState({ user: sesion.user, status: 'authenticated', notice: null, loadError: null })
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.logout()
    } catch {
      // Si el servidor no responde igual se sale de la pantalla: el token ya se borró en memoria.
    }
    setState({ user: null, status: 'anonymous', notice: null, loadError: null })
    clearDueSoonSeen()
    // La siguiente persona que entre en este equipo empieza en el Dashboard, no en la vista de la anterior.
    clearRouteHash()
  }, [])

  const retry = useCallback(() => {
    setState({ user: null, status: 'loading', notice: null, loadError: null })
    setAttempt((n) => n + 1)
  }, [])

  const value = useMemo<AuthValue>(
    () => ({ ...state, login, logout, retry }),
    [state, login, logout, retry],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// oxlint-disable-next-line react/only-export-components
export function useAuth(): AuthValue {
  const valor = useContext(AuthContext)
  if (!valor) throw new Error('useAuth debe usarse dentro de AuthProvider.')
  return valor
}
