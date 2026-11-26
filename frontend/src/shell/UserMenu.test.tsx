import { render, screen, configure, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { ANA } from '../tasks/taskFixtures.ts'
import UserMenu from './UserMenu.tsx'

function renderMenu() {
  const onChangePassword = vi.fn()
  const onLogout = vi.fn()
  render(<UserMenu user={ANA} onChangePassword={onChangePassword} onLogout={onLogout} />)
  return { onChangePassword, onLogout }
}

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('UserMenu', () => {
  it('muestra el nombre y el menú cerrado', () => {
    renderMenu()
    const boton = screen.getByRole('button', { name: new RegExp(ANA.name) })
    expect(boton).toHaveAttribute('aria-haspopup', 'menu')
    expect(boton).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('al abrir lleva el foco a la primera opción', async () => {
    const user = userEvent.setup()
    renderMenu()
    await user.click(screen.getByRole('button', { name: new RegExp(ANA.name) }))
    expect(screen.getByRole('menu', { name: 'Menú de usuario' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Cambiar contraseña' })).toHaveFocus(), { timeout: 4000 })
  })

  it('las flechas mueven entre las opciones y dan la vuelta', async () => {
    const user = userEvent.setup()
    renderMenu()
    await user.click(screen.getByRole('button', { name: new RegExp(ANA.name) }))
    await user.keyboard('{ArrowDown}')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Cerrar sesión' })).toHaveFocus(), { timeout: 4000 })
    await user.keyboard('{ArrowDown}')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Cambiar contraseña' })).toHaveFocus(), { timeout: 4000 })
    await user.keyboard('{ArrowUp}')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Cerrar sesión' })).toHaveFocus(), { timeout: 4000 })
  })

  it('Escape cierra y devuelve el foco al botón', async () => {
    const user = userEvent.setup()
    renderMenu()
    const boton = screen.getByRole('button', { name: new RegExp(ANA.name) })
    await user.click(boton)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })
  })

  it('la flecha abajo abre el menú desde el botón', async () => {
    const user = userEvent.setup()
    renderMenu()
    screen.getByRole('button', { name: new RegExp(ANA.name) }).focus()
    await user.keyboard('{ArrowDown}')
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'Cambiar contraseña' })).toHaveFocus(), { timeout: 4000 })
  })

  it('elegir una opción cierra el menú, devuelve el foco y ejecuta la acción', async () => {
    const user = userEvent.setup()
    const { onChangePassword, onLogout } = renderMenu()
    const boton = screen.getByRole('button', { name: new RegExp(ANA.name) })

    await user.click(boton)
    await user.click(screen.getByRole('menuitem', { name: 'Cambiar contraseña' }))
    expect(onChangePassword).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })

    await user.click(boton)
    await user.keyboard('{ArrowDown}{Enter}')
    expect(onLogout).toHaveBeenCalledTimes(1)
  })

  it('un clic fuera lo cierra', async () => {
    const user = userEvent.setup()
    renderMenu()
    await user.click(screen.getByRole('button', { name: new RegExp(ANA.name) }))
    await user.click(document.body)
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })
})
