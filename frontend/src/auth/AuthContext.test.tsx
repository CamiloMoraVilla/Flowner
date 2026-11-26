import { act, render, screen, waitFor, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return {
    ...actual,
    api: { me: vi.fn(), login: vi.fn(), logout: vi.fn() },
    setUnauthorizedHandler: vi.fn(),
  }
})

import { ApiError, api, setUnauthorizedHandler } from '../api/client.ts'
import { DUE_SOON_SEEN_KEY } from '../shell/dueSoonSeen.ts'
import { ANA } from '../tasks/taskFixtures.ts'
import { AuthProvider, SESSION_ENDED_NOTICE, useAuth } from './AuthContext.tsx'

const mocked = vi.mocked(api)
const sesion = { user: ANA, csrf_token: 'token' }

function Sonda() {
  const { status, user, notice, login, logout } = useAuth()
  return (
    <div>
      <p>estado: {status}</p>
      <p>usuario: {user?.name ?? 'nadie'}</p>
      <p>aviso: {notice ?? 'ninguno'}</p>
      <button type="button" onClick={() => login('ana@empresa.co', 'clave').catch(() => undefined)}>
        entrar
      </button>
      <button type="button" onClick={() => void logout()}>
        salir
      </button>
    </div>
  )
}

function renderProvider() {
  return render(
    <AuthProvider>
      <Sonda />
    </AuthProvider>,
  )
}

/** Lo que `AuthProvider` registró para los 401 de cualquier llamada. */
function manejador401(): () => void {
  const llamadas = vi.mocked(setUnauthorizedHandler).mock.calls
  const registrado = llamadas.map((llamada) => llamada[0]).filter(Boolean)
  return registrado[registrado.length - 1]!
}

beforeEach(() => {
  vi.resetAllMocks()
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('AuthProvider', () => {
  it('empieza en «loading» y, con sesión abierta, queda autenticado', async () => {
    mocked.me.mockResolvedValue(sesion)
    renderProvider()
    expect(screen.getByText('estado: loading')).toBeInTheDocument()
    expect(await screen.findByText('estado: authenticated')).toBeInTheDocument()
    expect(screen.getByText(`usuario: ${ANA.name}`)).toBeInTheDocument()
  })

  it('sin sesión (401) queda anónimo y sin aviso', async () => {
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'Debes iniciar sesión.' }))
    renderProvider()
    expect(await screen.findByText('estado: anonymous')).toBeInTheDocument()
    expect(screen.getByText('aviso: ninguno')).toBeInTheDocument()
  })

  it('el acceso correcto deja la sesión abierta', async () => {
    const user = userEvent.setup()
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'x' }))
    mocked.login.mockResolvedValue(sesion)
    renderProvider()
    await screen.findByText('estado: anonymous')
    await user.click(screen.getByRole('button', { name: 'entrar' }))
    expect(await screen.findByText('estado: authenticated')).toBeInTheDocument()
    expect(mocked.login).toHaveBeenCalledWith('ana@empresa.co', 'clave')
  })

  it('entrar borra la marca del aviso de tareas por vencer: cada ingreso lo vuelve a mostrar', async () => {
    const user = userEvent.setup()
    window.sessionStorage.setItem(DUE_SOON_SEEN_KEY, '1')
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'x' }))
    mocked.login.mockResolvedValue(sesion)
    renderProvider()
    await screen.findByText('estado: anonymous')
    await user.click(screen.getByRole('button', { name: 'entrar' }))
    await screen.findByText('estado: authenticated')
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).toBeNull()
  })

  it('un acceso rechazado no toca la marca del aviso', async () => {
    const user = userEvent.setup()
    window.sessionStorage.setItem(DUE_SOON_SEEN_KEY, '1')
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'x' }))
    mocked.login.mockRejectedValue(new ApiError(401, { detail: 'Correo o contraseña incorrectos.' }))
    renderProvider()
    await screen.findByText('estado: anonymous')
    await user.click(screen.getByRole('button', { name: 'entrar' }))
    await waitFor(() => expect(mocked.login).toHaveBeenCalled())
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).toBe('1')
    window.sessionStorage.clear()
  })

  it('cerrar sesión borra la marca del aviso, también si el servidor falla', async () => {
    const user = userEvent.setup()
    window.sessionStorage.setItem(DUE_SOON_SEEN_KEY, '1')
    mocked.me.mockResolvedValue(sesion)
    mocked.logout.mockRejectedValue(new ApiError(0, null))
    renderProvider()
    await screen.findByText('estado: authenticated')
    await user.click(screen.getByRole('button', { name: 'salir' }))
    await screen.findByText('estado: anonymous')
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).toBeNull()
  })

  it('un acceso rechazado deja pasar el error y sigue anónimo', async () => {
    const user = userEvent.setup()
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'x' }))
    mocked.login.mockRejectedValue(new ApiError(401, { detail: 'Correo o contraseña incorrectos.' }))
    renderProvider()
    await screen.findByText('estado: anonymous')
    await user.click(screen.getByRole('button', { name: 'entrar' }))
    await waitFor(() => expect(mocked.login).toHaveBeenCalled())
    expect(screen.getByText('estado: anonymous')).toBeInTheDocument()
  })

  it('un 401 en cualquier llamada vuelve al acceso con el aviso de sesión terminada', async () => {
    mocked.me.mockResolvedValue(sesion)
    renderProvider()
    await screen.findByText('estado: authenticated')

    act(() => manejador401()())
    expect(screen.getByText('estado: anonymous')).toBeInTheDocument()
    expect(screen.getByText(`aviso: ${SESSION_ENDED_NOTICE}`)).toBeInTheDocument()
    expect(SESSION_ENDED_NOTICE).toBe('Tu sesión terminó. Entra de nuevo.')
  })

  it('cerrar sesión llama al servidor y no deja aviso', async () => {
    const user = userEvent.setup()
    mocked.me.mockResolvedValue(sesion)
    mocked.logout.mockResolvedValue(undefined)
    renderProvider()
    await screen.findByText('estado: authenticated')
    await user.click(screen.getByRole('button', { name: 'salir' }))
    expect(await screen.findByText('estado: anonymous')).toBeInTheDocument()
    expect(mocked.logout).toHaveBeenCalledTimes(1)
    expect(screen.getByText('aviso: ninguno')).toBeInTheDocument()
  })

  it('cerrar sesión limpia el hash: la siguiente persona entra en el Dashboard, no en la vista de la anterior', async () => {
    const user = userEvent.setup()
    window.history.replaceState(null, '', '#/closed')
    mocked.me.mockResolvedValue(sesion)
    mocked.logout.mockResolvedValue(undefined)
    renderProvider()
    await screen.findByText('estado: authenticated')
    expect(window.location.hash).toBe('#/closed')
    await user.click(screen.getByRole('button', { name: 'salir' }))
    expect(await screen.findByText('estado: anonymous')).toBeInTheDocument()
    expect(window.location.hash).toBe('')
  })

  it('si la sesión termina sola (401) el hash se conserva: la misma persona vuelve a su vista', async () => {
    window.history.replaceState(null, '', '#/gantt')
    mocked.me.mockResolvedValue(sesion)
    renderProvider()
    await screen.findByText('estado: authenticated')
    act(() => manejador401()())
    expect(window.location.hash).toBe('#/gantt')
    window.history.replaceState(null, '', window.location.pathname)
  })

  it('aunque el servidor falle al cerrar la sesión, se sale de la pantalla', async () => {
    const user = userEvent.setup()
    mocked.me.mockResolvedValue(sesion)
    mocked.logout.mockRejectedValue(new ApiError(0, null))
    renderProvider()
    await screen.findByText('estado: authenticated')
    await user.click(screen.getByRole('button', { name: 'salir' }))
    expect(await screen.findByText('estado: anonymous')).toBeInTheDocument()
  })

  it('useAuth fuera del proveedor da un error claro', () => {
    const espia = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => render(<Sonda />)).toThrow('useAuth debe usarse dentro de AuthProvider.')
    espia.mockRestore()
  })
})
