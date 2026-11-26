import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'

import Dialog from './Dialog.tsx'

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

/**
 * Patrón real del tablero de pruebas: el diálogo NO está en un portal, vive dentro de una región
 * que acepta foco (`tabIndex=-1`) y el botón que lo abre está en esa misma región.
 */
function Harness({ busy = false, nested = false }: { busy?: boolean; nested?: boolean }) {
  const [open, setOpen] = useState(false)
  const [inner, setInner] = useState(false)
  return (
    <section tabIndex={-1} aria-label="Región" data-testid="region">
      <button type="button" onClick={() => setOpen(true)}>
        Abrir
      </button>
      {open && (
        <Dialog title="Primero" onClose={() => setOpen(false)} busy={busy}>
          <label>
            Nombre
            <input type="text" />
          </label>
          {nested && (
            <button type="button" onClick={() => setInner(true)}>
              Abrir segundo
            </button>
          )}
          <button type="button">Guardar</button>
        </Dialog>
      )}
      {inner && (
        <Dialog title="Segundo" onClose={() => setInner(false)}>
          <button type="button">Aceptar</button>
        </Dialog>
      )}
    </section>
  )
}

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  const opener = screen.getByRole('button', { name: 'Abrir' })
  await user.click(opener)
  await screen.findByRole('dialog', { name: 'Primero' })
  return opener
}

describe('Dialog: clic fuera y foco', () => {
  it('el fondo oscuro no roba el foco: el mousedown se cancela y el diálogo sigue abierto', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openDialog(user)
    const fondo = screen.getByRole('dialog').parentElement!
    expect(fondo).toHaveClass('backdrop')
    const input = screen.getByLabelText('Nombre')
    input.focus()

    // fireEvent devuelve false si alguien llamó a preventDefault (el navegador no mueve el foco).
    expect(fireEvent.mouseDown(fondo)).toBe(false)
    await user.click(fondo)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await waitFor(() => expect(input).toHaveFocus())
  })

  it('un clic dentro del diálogo no se cancela', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openDialog(user)
    expect(fireEvent.mouseDown(screen.getByLabelText('Nombre'))).toBe(true)
  })

  it('si el foco pasa a un ancestro que acepta foco, vuelve al control que lo tenía', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openDialog(user)
    const input = screen.getByLabelText('Nombre')
    await user.click(input)
    expect(input).toHaveFocus()

    await user.click(screen.getByTestId('region'))
    await waitFor(() => expect(input).toHaveFocus())
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('tras ese clic fuera, Escape sigue cerrando y el foco vuelve al botón de origen', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const opener = await openDialog(user)
    await user.click(screen.getByTestId('region'))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(opener).toHaveFocus())
  })

  it('Escape cierra aunque el evento no pase por el diálogo (foco fuera, en el cuerpo)', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const opener = await openDialog(user)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(opener).toHaveFocus())
  })

  it('Tab sigue atrapado después de un clic fuera', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openDialog(user)
    await user.click(screen.getByTestId('region'))
    const dialogo = screen.getByRole('dialog')
    for (let i = 0; i < 4; i++) {
      await user.tab()
      expect(dialogo).toContainElement(document.activeElement as HTMLElement)
    }
    for (let i = 0; i < 4; i++) {
      await user.tab({ shift: true })
      expect(dialogo).toContainElement(document.activeElement as HTMLElement)
    }
  })

  it('el foco que intenta irse a un elemento cualquiera de fuera vuelve al diálogo', async () => {
    const user = userEvent.setup()
    render(
      <>
        <button type="button">Botón de fuera</button>
        <Harness />
      </>,
    )
    await openDialog(user)
    screen.getByRole('button', { name: 'Botón de fuera' }).focus()
    await waitFor(() =>
      expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement),
    )
  })

  it('mientras guarda, Escape no cierra aunque el foco esté fuera', async () => {
    const user = userEvent.setup()
    render(<Harness busy />)
    await openDialog(user)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    await user.keyboard('{Escape}')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('con dos diálogos abiertos, Escape cierra solo el de encima y devuelve el foco al primero', async () => {
    const user = userEvent.setup()
    render(<Harness nested />)
    await openDialog(user)
    const abrirSegundo = screen.getByRole('button', { name: 'Abrir segundo' })
    await user.click(abrirSegundo)
    await screen.findByRole('dialog', { name: 'Segundo' })

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Segundo' })).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Primero' })).toBeInTheDocument()
    await waitFor(() => expect(abrirSegundo).toHaveFocus())

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
