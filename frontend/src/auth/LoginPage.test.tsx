import { render, screen, waitFor, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { ApiError } from '../api/client.ts'
import { authValue } from '../tasks/taskFixtures.ts'
import type { AuthValue } from './AuthContext.tsx'
import { AuthContext } from './AuthContext.tsx'
import LoginPage from './LoginPage.tsx'

function renderLogin(overrides: Partial<AuthValue> = {}) {
  const login = vi.fn().mockResolvedValue(undefined)
  render(
    <AuthContext.Provider value={authValue(null, { login, ...overrides })}>
      <LoginPage />
    </AuthContext.Provider>,
  )
  return { login }
}

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('LoginPage', () => {
  it('tiene título, campos con etiqueta y autocompletado correcto', () => {
    renderLogin()
    expect(screen.getByRole('heading', { name: 'Entrar a Flowner' })).toBeInTheDocument()
    expect(screen.getByLabelText('Correo')).toHaveAttribute('autocomplete', 'username')
    expect(screen.getByLabelText('Correo')).toHaveAttribute('type', 'email')
    expect(screen.getByLabelText('Contraseña')).toHaveAttribute('autocomplete', 'current-password')
    expect(screen.getByLabelText('Contraseña')).toHaveAttribute('type', 'password')
    expect(screen.getByRole('button', { name: 'Entrar' })).toBeInTheDocument()
  })

  it('el foco empieza en el correo', async () => {
    renderLogin()
    await waitFor(() => expect(screen.getByLabelText('Correo')).toHaveFocus(), { timeout: 4000 })
  })

  it('envía el correo y la contraseña (con Enter también)', async () => {
    const user = userEvent.setup()
    const { login } = renderLogin()
    await user.type(screen.getByLabelText('Correo'), ' ana@empresa.co ')
    await user.type(screen.getByLabelText('Contraseña'), 'clave-larga-123{Enter}')
    expect(login).toHaveBeenCalledWith('ana@empresa.co', 'clave-larga-123')
  })

  it('no envía si falta algo', async () => {
    const user = userEvent.setup()
    const { login } = renderLogin()
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(login).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('Escribe tu correo y tu contraseña.')
  })

  it('muestra el error del servidor tal cual y vuelve a habilitar el botón', async () => {
    const user = userEvent.setup()
    const login = vi.fn().mockRejectedValue(new ApiError(401, { detail: 'Correo o contraseña incorrectos.' }))
    renderLogin({ login })
    await user.type(screen.getByLabelText('Correo'), 'ana@empresa.co')
    await user.type(screen.getByLabelText('Contraseña'), 'mala')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Correo o contraseña incorrectos.')
    expect(screen.getByRole('button', { name: 'Entrar' })).toBeEnabled()
    expect(screen.getByLabelText('Contraseña')).toHaveValue('')
  })

  it('muestra el mensaje del 429', async () => {
    const user = userEvent.setup()
    const login = vi
      .fn()
      .mockRejectedValue(new ApiError(429, { detail: 'Demasiados intentos. Espera unos minutos.' }))
    renderLogin({ login })
    await user.type(screen.getByLabelText('Correo'), 'ana@empresa.co')
    await user.type(screen.getByLabelText('Contraseña'), 'x')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Demasiados intentos. Espera unos minutos.')
  })

  it('con credenciales incorrectas marca la contraseña como inválida, la enlaza al error y le devuelve el foco', async () => {
    const user = userEvent.setup()
    const login = vi.fn().mockRejectedValue(new ApiError(401, { detail: 'Correo o contraseña incorrectos.' }))
    renderLogin({ login })
    await user.type(screen.getByLabelText('Correo'), 'ana@empresa.co')
    await user.type(screen.getByLabelText('Contraseña'), 'mala')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    const alerta = await screen.findByRole('alert')
    const campo = screen.getByLabelText('Contraseña')
    expect(campo).toHaveAttribute('aria-invalid', 'true')
    expect(campo).toHaveAccessibleDescription(alerta.textContent ?? '')
    await waitFor(() => expect(campo).toHaveFocus())
  })

  it('si falta un campo, el foco va al primero que falta y queda marcado', async () => {
    const user = userEvent.setup()
    renderLogin({ login: vi.fn() })
    await user.type(screen.getByLabelText('Correo'), 'ana@empresa.co')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Escribe tu correo y tu contraseña.')
    expect(screen.getByLabelText('Contraseña')).toHaveFocus()
    expect(screen.getByLabelText('Contraseña')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByLabelText('Correo')).not.toHaveAttribute('aria-invalid')
  })

  it('mientras envía el botón queda inactivo y los campos de solo lectura, sin perder el foco', async () => {
    const user = userEvent.setup()
    let resolver!: () => void
    const login = vi.fn().mockReturnValue(
      new Promise<void>((resolve) => {
        resolver = resolve
      }),
    )
    renderLogin({ login })
    await user.type(screen.getByLabelText('Correo'), 'ana@empresa.co')
    await user.type(screen.getByLabelText('Contraseña'), 'x')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(screen.getByRole('button', { name: 'Entrar' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('button', { name: 'Entrar' })).toHaveFocus()
    expect(screen.getByLabelText('Correo')).toHaveAttribute('readonly')
    expect(screen.getByRole('status')).toHaveTextContent('Entrando…')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(login).toHaveBeenCalledTimes(1)
    resolver()
    await waitFor(() => expect(login).toHaveBeenCalledTimes(1))
  })

  it('muestra el aviso de sesión terminada', () => {
    renderLogin({ notice: 'Tu sesión terminó. Entra de nuevo.' })
    expect(screen.getByRole('alert')).toHaveTextContent('Tu sesión terminó. Entra de nuevo.')
  })
})
