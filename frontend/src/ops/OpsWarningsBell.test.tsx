import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { opsStatus: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import type { OpsStatus } from '../types.ts'
import OpsWarningsBell from './OpsWarningsBell.tsx'
import { OPS_REFRESH_MS } from './useOpsWarnings.ts'

const mocked = vi.mocked(api)

function status(warnings: string[]): OpsStatus {
  return {
    backup: { last_at: null, age_hours: null, ok: false, stale: true, message: '' },
    restore_test: { last_at: null, age_days: null, ok: false, stale: true, message: '' },
    warnings,
  }
}

/** Deja que se resuelvan las promesas pendientes (la carga inicial o la de un ciclo). */
async function flush() {
  await act(async () => {})
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('OpsWarningsBell', () => {
  it('no muestra nada cuando no hay avisos', async () => {
    mocked.opsStatus.mockResolvedValue(status([]))
    render(<OpsWarningsBell />)
    await flush()
    expect(mocked.opsStatus).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('muestra cada aviso en una alerta accesible', async () => {
    mocked.opsStatus.mockResolvedValue(
      status(['La última copia tiene más de 36 horas.', 'El disco de copias no está conectado.']),
    )
    render(<OpsWarningsBell />)
    await flush()
    const alerta = screen.getByRole('alert')
    expect(alerta).toHaveTextContent('Atención con las copias de seguridad')
    const items = screen.getAllByRole('listitem').map((item) => item.textContent)
    expect(items).toEqual([
      'La última copia tiene más de 36 horas.',
      'El disco de copias no está conectado.',
    ])
  })

  it('no muestra nada y no se rompe si la carga falla por la red', async () => {
    mocked.opsStatus.mockRejectedValue(new ApiError(0, null, 'sin red'))
    render(<OpsWarningsBell />)
    await flush()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('no se rompe si la respuesta no tiene la forma esperada', async () => {
    mocked.opsStatus.mockResolvedValue({} as OpsStatus)
    render(<OpsWarningsBell />)
    await flush()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('vuelve a pedir el estado cada 30 minutos y muestra lo nuevo', async () => {
    mocked.opsStatus
      .mockResolvedValueOnce(status(['La prueba de restauración del mes no se ha hecho.']))
      .mockResolvedValueOnce(status([]))
    render(<OpsWarningsBell />)
    await flush()
    expect(screen.getByRole('alert')).toBeInTheDocument()

    await act(async () => {
      vi.advanceTimersByTime(OPS_REFRESH_MS - 1000)
    })
    expect(mocked.opsStatus).toHaveBeenCalledTimes(1)

    await act(async () => {
      vi.advanceTimersByTime(1000)
    })
    expect(mocked.opsStatus).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('conserva el último aviso si un ciclo posterior falla', async () => {
    mocked.opsStatus
      .mockResolvedValueOnce(status(['La última copia de seguridad falló.']))
      .mockRejectedValueOnce(new ApiError(0, null, 'sin red'))
    render(<OpsWarningsBell />)
    await flush()
    await act(async () => {
      vi.advanceTimersByTime(OPS_REFRESH_MS)
    })
    expect(mocked.opsStatus).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('alert')).toHaveTextContent('La última copia de seguridad falló.')
  })

  it('deja de pedir el estado al desmontarse', async () => {
    mocked.opsStatus.mockResolvedValue(status([]))
    const view = render(<OpsWarningsBell />)
    await flush()
    view.unmount()
    await act(async () => {
      vi.advanceTimersByTime(OPS_REFRESH_MS * 3)
    })
    expect(mocked.opsStatus).toHaveBeenCalledTimes(1)
  })

  it('sin avisos la campana no lleva insignia y su nombre dice que no hay pendientes', async () => {
    mocked.opsStatus.mockResolvedValue(status([]))
    render(<OpsWarningsBell />)
    await flush()
    const campana = screen.getByRole('button', { name: 'Avisos, sin pendientes' })
    expect(campana).toHaveAttribute('aria-expanded', 'false')
    expect(campana).not.toHaveTextContent(/\d/)
  })

  it('con avisos muestra la cantidad en la insignia y en el nombre accesible', async () => {
    mocked.opsStatus.mockResolvedValue(status(['Aviso uno.', 'Aviso dos.']))
    render(<OpsWarningsBell />)
    await flush()
    const campana = screen.getByRole('button', { name: 'Avisos, 2 pendientes' })
    expect(campana).toHaveTextContent('2')
    expect(campana).toHaveAttribute('aria-controls', screen.getByRole('alert').id)
  })

  it('abrir la campana muestra el panel; Escape lo cierra y devuelve el foco al botón', async () => {
    mocked.opsStatus.mockResolvedValue(status(['Aviso uno.']))
    render(<OpsWarningsBell />)
    await flush()
    const campana = screen.getByRole('button', { name: 'Avisos, 1 pendiente' })
    fireEvent.click(campana)
    expect(campana).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('alert')).toHaveClass('ops-bell-panel')

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(campana).toHaveAttribute('aria-expanded', 'false')
    expect(campana).toHaveFocus()
    expect(screen.getByRole('alert')).not.toHaveClass('ops-bell-panel')
    // Cerrado, el aviso sigue en la página para los lectores de pantalla.
    expect(screen.getByRole('alert')).toHaveTextContent('Aviso uno.')
  })

  it('un clic fuera cierra el panel', async () => {
    mocked.opsStatus.mockResolvedValue(status(['Aviso uno.']))
    render(<OpsWarningsBell />)
    await flush()
    const campana = screen.getByRole('button', { name: /Avisos/ })
    fireEvent.click(campana)
    fireEvent.mouseDown(document.body)
    expect(campana).toHaveAttribute('aria-expanded', 'false')
  })

  it('sin avisos, abrir la campana lo dice con un mensaje (sin alerta)', async () => {
    mocked.opsStatus.mockResolvedValue(status([]))
    render(<OpsWarningsBell />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: /Avisos/ }))
    expect(screen.getByRole('status')).toHaveTextContent('No hay avisos pendientes.')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
