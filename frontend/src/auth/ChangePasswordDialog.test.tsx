import { render, screen, waitFor, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { changePassword: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import ChangePasswordDialog from './ChangePasswordDialog.tsx'

const mocked = vi.mocked(api)

beforeEach(() => {
  vi.resetAllMocks()
})

async function fill(user: ReturnType<typeof userEvent.setup>, actual: string, nueva: string, repite: string) {
  await user.type(screen.getByLabelText('Contraseña actual'), actual)
  await user.type(screen.getByLabelText('Contraseña nueva'), nueva)
  await user.type(screen.getByLabelText('Repite la contraseña nueva'), repite)
}

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('ChangePasswordDialog', () => {
  it('es un diálogo modal con los tres campos y la pista de longitud', async () => {
    render(<ChangePasswordDialog onClose={vi.fn()} />)
    expect(screen.getByRole('dialog', { name: 'Cambiar contraseña' })).toHaveAttribute('aria-modal', 'true')
    expect(screen.getByLabelText('Contraseña actual')).toHaveAttribute('autocomplete', 'current-password')
    expect(screen.getByLabelText('Contraseña nueva')).toHaveAttribute('autocomplete', 'new-password')
    expect(screen.getByLabelText('Contraseña nueva')).toHaveAccessibleDescription('Mínimo 12 caracteres')
    await waitFor(() => expect(screen.getByLabelText('Contraseña actual')).toHaveFocus(), { timeout: 4000 })
  })

  it('no envía si las contraseñas nuevas no coinciden', async () => {
    const user = userEvent.setup()
    render(<ChangePasswordDialog onClose={vi.fn()} />)
    await fill(user, 'actual-123', 'nueva-clave-segura', 'otra-distinta')
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }))
    expect(mocked.changePassword).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('Las contraseñas nuevas no coinciden.')
  })

  it('al éxito muestra «Contraseña cambiada» y se puede cerrar', async () => {
    const user = userEvent.setup()
    mocked.changePassword.mockResolvedValue(undefined)
    const onClose = vi.fn()
    render(<ChangePasswordDialog onClose={onClose} />)
    await fill(user, 'actual-123', 'nueva-clave-segura', 'nueva-clave-segura')
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }))

    expect(await screen.findByText('Contraseña cambiada')).toBeInTheDocument()
    expect(mocked.changePassword).toHaveBeenCalledWith('actual-123', 'nueva-clave-segura')
    const cerrar = screen.getByRole('button', { name: 'Cerrar' })
    await waitFor(() => expect(cerrar).toHaveFocus(), { timeout: 4000 })
    await user.click(cerrar)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('muestra los mensajes del servidor junto al campo', async () => {
    const user = userEvent.setup()
    mocked.changePassword.mockRejectedValue(
      new ApiError(422, {
        detail: 'La contraseña nueva debe tener al menos 12 caracteres.',
        errors: [
          { field: 'new_password', message: 'La contraseña nueva debe tener al menos 12 caracteres.' },
        ],
      }),
    )
    render(<ChangePasswordDialog onClose={vi.fn()} />)
    await fill(user, 'actual-123', 'corta', 'corta')
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'La contraseña nueva debe tener al menos 12 caracteres.',
    )
    expect(screen.getByLabelText('Contraseña nueva')).toHaveAccessibleDescription(
      /al menos 12 caracteres/,
    )
  })

  it('muestra el error general (contraseña actual incorrecta)', async () => {
    const user = userEvent.setup()
    mocked.changePassword.mockRejectedValue(
      new ApiError(400, { detail: 'La contraseña actual no es correcta.' }),
    )
    render(<ChangePasswordDialog onClose={vi.fn()} />)
    await fill(user, 'mala', 'nueva-clave-segura', 'nueva-clave-segura')
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('La contraseña actual no es correcta.')
    expect(screen.getByRole('button', { name: 'Cambiar contraseña' })).toBeEnabled()
  })

  it('deshabilita los botones mientras envía', async () => {
    const user = userEvent.setup()
    let resolver!: () => void
    mocked.changePassword.mockReturnValue(
      new Promise<void>((resolve) => {
        resolver = resolve
      }),
    )
    render(<ChangePasswordDialog onClose={vi.fn()} />)
    await fill(user, 'actual-123', 'nueva-clave-segura', 'nueva-clave-segura')
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }))
    expect(screen.getByRole('button', { name: 'Cambiar contraseña' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancelar' })).toBeDisabled()
    resolver()
    await screen.findByText('Contraseña cambiada')
  })

  it('Escape cierra y devuelve el foco al botón que lo abrió', async () => {
    const user = userEvent.setup()
    function Harness() {
      const [abierto, setAbierto] = useState(false)
      return (
        <>
          <button type="button" onClick={() => setAbierto(true)}>
            Abrir
          </button>
          {abierto && <ChangePasswordDialog onClose={() => setAbierto(false)} />}
        </>
      )
    }
    render(<Harness />)
    const boton = screen.getByRole('button', { name: 'Abrir' })
    await user.click(boton)
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })
  })
})
