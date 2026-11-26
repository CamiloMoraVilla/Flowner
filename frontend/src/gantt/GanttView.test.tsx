/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api/client.ts'
import type { GanttResponse } from '../types.ts'
import { makeGanttFixture } from './fixtures.ts'
import GanttView from './GanttView.tsx'

vi.mock('../api/client.ts', () => ({
  api: { gantt: vi.fn() },
}))

const gantt = vi.mocked(api.gantt)
const css = readFileSync(join(process.cwd(), 'src', 'gantt', 'GanttView.css'), 'utf8')

/** Promesa que se resuelve o rechaza a mano, para ver el estado de carga. */
function diferida() {
  let resolver!: (valor: GanttResponse) => void
  let rechazador!: (error: Error) => void
  const promesa = new Promise<GanttResponse>((resolve, reject) => {
    resolver = resolve
    rechazador = reject
  })
  return { promesa, resolver, rechazador }
}

beforeEach(() => {
  gantt.mockReset()
})

describe('GanttView', () => {
  it('muestra «Cargando…» y luego el Gantt; la primera petición no lleva from y pide 4 semanas', async () => {
    const pendiente = diferida()
    gantt.mockReturnValueOnce(pendiente.promesa)
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    expect(screen.getByText('Cargando…')).toBeInTheDocument()
    expect(gantt).toHaveBeenCalledWith(undefined, 4)

    pendiente.resolver(makeGanttFixture())
    expect(await screen.findByRole('button', { name: /^Bot de cobranzas/ })).toBeInTheDocument()
    expect(screen.queryByText('Cargando…')).toBeNull()
    expect(screen.getByText('23 nov – 20 dic 2026')).toBeInTheDocument()
  })

  it('un error muestra el mensaje en un alert y «Reintentar» vuelve a pedir', async () => {
    const user = userEvent.setup()
    gantt.mockRejectedValueOnce(new Error('No se pudo conectar con el servidor.'))
    gantt.mockResolvedValueOnce(makeGanttFixture())
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo conectar con el servidor.')
    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByRole('button', { name: /^Bot de cobranzas/ })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(gantt).toHaveBeenCalledTimes(2)
  })

  it('si falla la navegación, la barra de herramientas sigue a la vista y «Reintentar» repite el mismo from', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValueOnce(makeGanttFixture())
    gantt.mockRejectedValueOnce(new Error('No se pudo conectar con el servidor.'))
    gantt.mockResolvedValue(makeGanttFixture())
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })

    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo conectar con el servidor.')
    // La barra de herramientas no desaparece: se puede volver a «Hoy» o cambiar las semanas.
    expect(screen.getByRole('button', { name: 'Anterior' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Hoy' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Siguiente' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Semanas' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-12-21', 4))
    expect(await screen.findByRole('button', { name: /^Bot de cobranzas/ })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('tras un error se puede volver a «Hoy» desde la barra de herramientas', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValueOnce(makeGanttFixture())
    gantt.mockRejectedValueOnce(new Error('Falló.'))
    gantt.mockResolvedValue(makeGanttFixture())
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })
    await user.click(screen.getByRole('button', { name: 'Anterior' }))
    await screen.findByRole('alert')
    await user.click(screen.getByRole('button', { name: 'Hoy' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-11-23', 4))
    expect(await screen.findByRole('button', { name: /^Bot de cobranzas/ })).toBeInTheDocument()
  })

  it('al recargar por refreshKey la barra conserva su nodo (el foco no se pierde)', async () => {
    gantt.mockImplementation(() => Promise.resolve(makeGanttFixture()))
    const { rerender } = render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    const barra = await screen.findByRole('button', { name: /^Ajuste de permisos/ })
    barra.focus()
    rerender(<GanttView refreshKey={1} onSelectTask={vi.fn()} />)
    await waitFor(() => expect(gantt).toHaveBeenCalledTimes(2))
    await screen.findByRole('button', { name: /^Ajuste de permisos/ })
    expect(screen.getByRole('button', { name: /^Ajuste de permisos/ })).toBe(barra)
    expect(barra).toHaveFocus()
  })

  it('la vista y sus estados llevan padding (CSS)', () => {
    expect(css.match(/\.gantt-view \{[^}]*\}/)?.[0]).toMatch(/padding: var\(--space-[45]\)/)
  })

  it('navega con los valores de navigation tal cual y conserva las semanas', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValue(makeGanttFixture())
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })

    await user.click(screen.getByRole('button', { name: 'Anterior' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-10-26', 4))
    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-12-21', 4))
    await user.click(screen.getByRole('button', { name: 'Hoy' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-11-23', 4))
  })

  it('al cambiar las semanas vuelve a pedir conservando from', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValue(makeGanttFixture())
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })

    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-12-21', 4))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Semanas' }), '8')
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-12-21', 8))
    expect(screen.getByRole('combobox', { name: 'Semanas' })).toHaveValue('8')
  })

  it('al cambiar refreshKey vuelve a pedir con el mismo from y las mismas semanas', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValue(makeGanttFixture())
    const { rerender } = render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Semanas' }), '2')
    await user.click(screen.getByRole('button', { name: 'Anterior' }))
    await waitFor(() => expect(gantt).toHaveBeenLastCalledWith('2026-10-26', 2))
    const llamadas = gantt.mock.calls.length

    rerender(<GanttView refreshKey={1} onSelectTask={vi.fn()} />)
    await waitFor(() => expect(gantt).toHaveBeenCalledTimes(llamadas + 1))
    expect(gantt).toHaveBeenLastCalledWith('2026-10-26', 2)
    // Mientras recarga conserva el dibujo anterior (no vuelve a «Cargando…»).
    expect(screen.queryByText('Cargando…')).toBeNull()
  })

  it('una respuesta vieja no pisa a la nueva', async () => {
    const user = userEvent.setup()
    const primera = makeGanttFixture()
    const lenta = diferida()
    gantt.mockResolvedValueOnce(primera)
    gantt.mockReturnValueOnce(lenta.promesa)
    gantt.mockResolvedValueOnce(primera)
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    await screen.findByRole('button', { name: /^Bot de cobranzas/ })

    await user.click(screen.getByRole('button', { name: 'Siguiente' })) // queda pendiente
    await user.click(screen.getByRole('button', { name: 'Hoy' })) // la reemplaza
    const vieja = makeGanttFixture()
    vieja.range = { from: '2030-01-07', to: '2030-02-03', weeks: 4 }
    lenta.resolver(vieja)
    await waitFor(() => expect(gantt).toHaveBeenCalledTimes(3))
    expect(screen.getByText('23 nov – 20 dic 2026')).toBeInTheDocument()
    expect(screen.queryByText(/2030/)).toBeNull()
  })

  it('al activar una barra llama onSelectTask con la tarea y resalta la seleccionada', async () => {
    const user = userEvent.setup()
    gantt.mockResolvedValue(makeGanttFixture())
    const onSelectTask = vi.fn()
    render(<GanttView refreshKey={0} onSelectTask={onSelectTask} selectedTaskId={302} />)
    const bot = await screen.findByRole('button', { name: /^Bot de cobranzas/ })
    expect(bot).toHaveClass('gantt-bar-selected')

    await user.click(screen.getByRole('button', { name: /^Ajuste de permisos/ }))
    expect(onSelectTask).toHaveBeenCalledWith(expect.objectContaining({ id: 103, lane: 2 }))
  })

  it('sin desarrolladores muestra un aviso en lugar del dibujo', async () => {
    const vacio = makeGanttFixture()
    vacio.rows = []
    gantt.mockResolvedValue(vacio)
    render(<GanttView refreshKey={0} onSelectTask={vi.fn()} />)
    expect(await screen.findByText('No hay desarrolladores para mostrar.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Bot/ })).toBeNull()
  })
})
