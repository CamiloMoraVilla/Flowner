import { fireEvent, render, screen, waitFor, within, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { TaskOut, TaskStatus } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { setStatus: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { formatDateLong } from '../format/dates.ts'
import StatusChangeDialog from './StatusChangeDialog.tsx'
import { STATUS_CHANGES } from './statusChanges.ts'
import { makeTask } from './taskFixtures.ts'

const mocked = vi.mocked(api)

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

beforeEach(() => {
  vi.resetAllMocks()
})

function renderDialog(status: TaskStatus = 'in_progress') {
  const onClose = vi.fn()
  const onChanged = vi.fn()
  render(
    <StatusChangeDialog task={makeTask({ status })} onClose={onClose} onChanged={onChanged} />,
  )
  return { onClose, onChanged }
}

/** Solo las opciones de «Nuevo estado» (sin las del resultado del cierre). */
function radioNames(): string[] {
  return within(screen.getByRole('group', { name: 'Nuevo estado' }))
    .getAllByRole('radio')
    .map((radio) => (radio as HTMLInputElement).labels?.[0].textContent ?? '')
}

async function typeReason(user: ReturnType<typeof userEvent.setup>, text = 'Lo pidió el cliente') {
  await user.type(screen.getByLabelText('Motivo'), text)
}

describe('StatusChangeDialog: opciones por estado', () => {
  it.each([
    ['scheduled', ['Iniciar ya', 'Cerrar sin pruebas']],
    ['in_progress', ['Pasar a pruebas', 'Cerrar sin pruebas']],
    ['paused', ['Cerrar sin pruebas']],
    ['testing', ['Sacar de pruebas', 'Cerrar sin pruebas']],
    ['closed', ['Reabrir como Fix']],
  ] as const)('estado %s', (status, esperadas) => {
    renderDialog(status)
    expect(radioNames()).toEqual(esperadas)
  })

  it('cada opción explica su efecto', () => {
    renderDialog('testing')
    const sacar = screen.getByRole('radio', { name: 'Sacar de pruebas' })
    expect(sacar).toHaveAccessibleDescription(/La prueba abierta queda cancelada/)
    expect(STATUS_CHANGES.testing.every((opcion) => opcion.effect.length > 0)).toBe(true)
  })

  it('con una sola opción viene elegida; con varias no', () => {
    const { unmount } = render(
      <StatusChangeDialog task={makeTask({ status: 'paused' })} onClose={vi.fn()} onChanged={vi.fn()} />,
    )
    expect(screen.getByRole('radio', { name: 'Cerrar sin pruebas' })).toBeChecked()
    unmount()
    renderDialog('in_progress')
    for (const radio of screen.getAllByRole('radio')) expect(radio).not.toBeChecked()
  })

  it('es un diálogo modal con título y los días solo aparecen al reabrir', async () => {
    const user = userEvent.setup()
    renderDialog('in_progress')
    const dialogo = screen.getByRole('dialog', { name: 'Cambiar estado' })
    expect(dialogo).toHaveAttribute('aria-modal', 'true')
    expect(screen.getByText('Vacío = hoy')).toBeInTheDocument()
    expect(screen.queryByLabelText('Días del Fix')).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    expect(screen.queryByLabelText('Días del Fix')).not.toBeInTheDocument()
  })

  it('al reabrir una tarea cerrada pide los días', () => {
    renderDialog('closed')
    expect(screen.getByLabelText('Días del Fix')).toBeInTheDocument()
  })
})

describe('StatusChangeDialog: validación', () => {
  it('sin elegir destino ni motivo muestra los errores y no envía', async () => {
    const user = userEvent.setup()
    renderDialog('in_progress')
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(screen.getByText('Elige el nuevo estado de la tarea.')).toBeInTheDocument()
    expect(
      screen.getByText('El motivo es obligatorio y debe tener entre 5 y 500 caracteres.'),
    ).toBeInTheDocument()
    expect(mocked.setStatus).not.toHaveBeenCalled()
    expect(screen.getByRole('radio', { name: 'Pasar a pruebas' })).toHaveFocus()
  })

  it('un motivo de menos de 5 caracteres (con espacios alrededor) se rechaza', async () => {
    const user = userEvent.setup()
    renderDialog('paused')
    await typeReason(user, '  abc  ')
    expect(screen.getByText('3 de 500 caracteres (mínimo 5)')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(screen.getByLabelText('Motivo')).toBeInvalid()
    expect(screen.getByLabelText('Motivo')).toHaveFocus()
    expect(mocked.setStatus).not.toHaveBeenCalled()
  })

  it('un motivo de más de 500 caracteres se rechaza', async () => {
    const user = userEvent.setup()
    renderDialog('paused')
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'a'.repeat(501) } })
    expect(screen.getByText('501 de 500 caracteres (mínimo 5)')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(mocked.setStatus).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Motivo')).toBeInvalid()
  })

  it.each(['', '0', '3651', '2.5', '-1'])('al reabrir, los días «%s» no son válidos', async (valor) => {
    const user = userEvent.setup()
    renderDialog('closed')
    await typeReason(user)
    if (valor) fireEvent.change(screen.getByLabelText('Días del Fix'), { target: { value: valor } })
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(
      screen.getByText('Indica los días del Fix (un número entero entre 1 y 3650).'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Días del Fix')).toHaveFocus()
    expect(mocked.setStatus).not.toHaveBeenCalled()
  })
})

describe('StatusChangeDialog: envío', () => {
  it('manda destino, motivo recortado y sin fecha ni días, y entrega la tarea devuelta', async () => {
    const user = userEvent.setup()
    const devuelta = makeTask({ status: 'testing' })
    mocked.setStatus.mockResolvedValue(devuelta)
    const { onChanged, onClose } = renderDialog('in_progress')
    await user.click(screen.getByRole('radio', { name: 'Pasar a pruebas' }))
    await typeReason(user, '  El responsable está de viaje  ')
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(devuelta))
    expect(mocked.setStatus).toHaveBeenCalledWith(10, {
      to: 'testing',
      reason: 'El responsable está de viaje',
    })
    expect(onClose).toHaveBeenCalled()
  })

  it('manda la fecha tal cual cuando se indica', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask({ status: 'closed' }))
    renderDialog('paused')
    fireEvent.change(screen.getByLabelText('Fecha del cambio'), { target: { value: '2026-11-19' } })
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, {
        to: 'closed',
        reason: 'Lo pidió el cliente',
        date: '2026-11-19',
        outcome: 'delivered',
      }),
    )
  })

  it('al reabrir manda los días como número', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask({ type: 'fix', category: null, fix_days: 4 }))
    renderDialog('closed')
    fireEvent.change(screen.getByLabelText('Días del Fix'), { target: { value: '4' } })
    await typeReason(user, 'El cliente encontró un error')
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, {
        to: 'in_progress',
        reason: 'El cliente encontró un error',
        days: 4,
      }),
    )
  })

  it('al sacar de pruebas no manda días', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask())
    renderDialog('testing')
    await user.click(screen.getByRole('radio', { name: 'Sacar de pruebas' }))
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, { to: 'in_progress', reason: 'Lo pidió el cliente' }),
    )
  })

  it('mientras envía todo queda deshabilitado y no se cierra con Escape', async () => {
    const user = userEvent.setup()
    let resolver!: (tarea: TaskOut) => void
    mocked.setStatus.mockReturnValue(
      new Promise((resolve) => {
        resolver = resolve
      }),
    )
    const { onClose, onChanged } = renderDialog('paused')
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(screen.getByRole('button', { name: 'Aplicar cambio' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancelar' })).toBeDisabled()
    expect(screen.getByText('Guardando…')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(mocked.setStatus).toHaveBeenCalledTimes(1)
    resolver(makeTask({ status: 'closed' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })
})

describe('StatusChangeDialog: errores del servidor', () => {
  it('el 409 del límite muestra el mensaje y el día en conflicto formateado', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockRejectedValue(
      new ApiError(409, {
        detail: 'Ana Desarrolladora ya tiene 3 tareas activas.',
        conflict_day: '2026-11-18',
      }),
    )
    const { onChanged, onClose } = renderDialog('scheduled')
    await user.click(screen.getByRole('radio', { name: 'Iniciar ya' }))
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    const aviso = await screen.findByRole('alert')
    expect(aviso).toHaveTextContent('ya tiene 3 tareas activas.')
    expect(aviso).toHaveTextContent(`Día en conflicto: ${formatDateLong('2026-11-18')}`)
    expect(onChanged).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Aplicar cambio' })).toBeEnabled()
  })

  it('un error genérico del servidor se muestra tal cual', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockRejectedValue(new ApiError(409, { detail: 'No se puede pasar de Cerrada a En pruebas.' }))
    renderDialog('paused')
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No se puede pasar de Cerrada a En pruebas.')
  })

  it('un 422 por campo se muestra junto al campo', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockRejectedValue(
      new ApiError(422, {
        detail: 'La fecha no puede ser futura.',
        errors: [{ field: 'date', message: 'La fecha no puede ser futura.' }],
      }),
    )
    renderDialog('paused')
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(await screen.findByText('La fecha no puede ser futura.')).toBeInTheDocument()
    expect(screen.getByLabelText('Fecha del cambio')).toBeInvalid()
  })

  it('un fallo que no es de la API muestra el mensaje genérico', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockRejectedValue(new Error('boom'))
    renderDialog('paused')
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ocurrió un error inesperado.')
  })
})

describe('StatusChangeDialog: foco y teclado', () => {
  it('al abrir el foco queda dentro y Escape lo cierra', async () => {
    const user = userEvent.setup()
    const { onClose } = renderDialog('in_progress')
    await waitFor(() => expect(screen.getByRole('dialog').contains(document.activeElement)).toBe(true))
    expect(screen.getByRole('radio', { name: 'Pasar a pruebas' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalled()
  })

  it('Cancelar cierra sin enviar', async () => {
    const user = userEvent.setup()
    const { onClose } = renderDialog('in_progress')
    await user.click(screen.getByRole('button', { name: 'Cancelar' }))
    expect(onClose).toHaveBeenCalled()
    expect(mocked.setStatus).not.toHaveBeenCalled()
  })
})

describe('StatusChangeDialog: resultado del cierre', () => {
  it('al elegir «Cerrar sin pruebas» aparece la elección, con «Entregada sin pruebas» por omisión', async () => {
    const user = userEvent.setup()
    renderDialog('in_progress')
    expect(screen.queryByRole('group', { name: 'Resultado del cierre' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    const grupo = screen.getByRole('group', { name: 'Resultado del cierre' })
    expect(within(grupo).getByRole('radio', { name: 'Entregada sin pruebas' })).toBeChecked()
    expect(within(grupo).getByRole('radio', { name: 'Cancelada' })).not.toBeChecked()
    expect(within(grupo).getByRole('radio', { name: 'Cancelada' })).toHaveAccessibleDescription(
      /no cuentan como entregadas/,
    )
  })

  it('desaparece al elegir otro destino', async () => {
    const user = userEvent.setup()
    renderDialog('in_progress')
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    await user.click(screen.getByRole('radio', { name: 'Pasar a pruebas' }))
    expect(screen.queryByRole('group', { name: 'Resultado del cierre' })).not.toBeInTheDocument()
  })

  it('envía outcome «cancelled» si se elige Cancelada', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask({ status: 'closed' }))
    renderDialog('in_progress')
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    await user.click(screen.getByRole('radio', { name: 'Cancelada' }))
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, {
        to: 'closed',
        reason: 'Lo pidió el cliente',
        outcome: 'cancelled',
      }),
    )
  })

  it('envía outcome «delivered» si se deja la elección por omisión', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask({ status: 'closed' }))
    renderDialog('testing')
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, {
        to: 'closed',
        reason: 'Lo pidió el cliente',
        outcome: 'delivered',
      }),
    )
  })

  it('desde Pausada (una sola opción, ya elegida) la elección se ve de inmediato', () => {
    renderDialog('paused')
    expect(screen.getByRole('radio', { name: 'Entregada sin pruebas' })).toBeChecked()
  })

  it('si se cambia de destino y se vuelve, no se manda outcome en los demás destinos', async () => {
    const user = userEvent.setup()
    mocked.setStatus.mockResolvedValue(makeTask({ status: 'testing' }))
    renderDialog('in_progress')
    await user.click(screen.getByRole('radio', { name: 'Cerrar sin pruebas' }))
    await user.click(screen.getByRole('radio', { name: 'Cancelada' }))
    await user.click(screen.getByRole('radio', { name: 'Pasar a pruebas' }))
    await typeReason(user)
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() =>
      expect(mocked.setStatus).toHaveBeenCalledWith(10, { to: 'testing', reason: 'Lo pidió el cliente' }),
    )
  })
})
