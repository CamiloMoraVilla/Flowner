import { render, screen, waitFor, within, fireEvent, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { UserOut } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { testing: vi.fn(), testResult: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { formatDateShort } from '../format/dates.ts'
import { ANA, BRUNO, LEADER, makeTask, makeTestingItem } from '../tasks/taskFixtures.ts'
import { FAIL_HELP } from './TestResultDialogs.tsx'
import TestingBoard from './TestingBoard.tsx'
import { REASSIGN_HINT } from '../tasks/TaskDetailPanel.tsx'

const mocked = vi.mocked(api)

const ITEMS = [
  makeTestingItem(
    { id: 10, title: 'Bot G', assignee: { id: ANA.id, name: ANA.name } },
    { entered_on: '2026-11-10', business_days_in_testing: 4 },
  ),
  makeTestingItem(
    {
      id: 11,
      title: 'Bot H',
      type: 'fix',
      category: null,
      fix_days: 3,
      client: { id: 2, name: 'Beta' },
      assignee: { id: BRUNO.id, name: BRUNO.name },
    },
    { entered_on: '2026-11-12', business_days_in_testing: 1 },
  ),
]

interface Options {
  user?: UserOut
  refreshKey?: number
}

function renderBoard({ user = ANA, refreshKey = 0 }: Options = {}) {
  const onChanged = vi.fn()
  const onSelectTask = vi.fn()
  const onCountChange = vi.fn()
  const onStale = vi.fn()
  const view = render(
    <TestingBoard
      user={user}
      refreshKey={refreshKey}
      onChanged={onChanged}
      onSelectTask={onSelectTask}
      onCountChange={onCountChange}
      onStale={onStale}
    />,
  )
  const again = (next: Options) =>
    view.rerender(
      <TestingBoard
        user={next.user ?? user}
        refreshKey={next.refreshKey ?? refreshKey}
        onChanged={onChanged}
        onSelectTask={onSelectTask}
        onCountChange={onCountChange}
      />,
    )
  return { onChanged, onSelectTask, onCountChange, onStale, again }
}

function fila(titulo: string) {
  return screen.getByRole('row', { name: new RegExp(titulo) })
}

beforeEach(() => {
  vi.resetAllMocks()
  mocked.testing.mockResolvedValue(ITEMS)
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('TestingBoard: tabla y estados', () => {
  it('muestra «Cargando…» y luego la región y la tabla accesible (el título está en la barra superior)', async () => {
    renderBoard()
    expect(screen.getByText('Cargando…')).toBeInTheDocument()
    const tabla = await screen.findByRole('table', { name: 'Tareas esperando resultado de prueba' })
    expect(screen.getByRole('region', { name: 'Tablero de pruebas' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Tablero de pruebas' })).not.toBeInTheDocument()
    const columnas = within(tabla).getAllByRole('columnheader')
    expect(columnas.map((c) => c.textContent)).toEqual([
      'Bot',
      'Cliente',
      'Responsable',
      'Ingresó a pruebas',
      'Días hábiles en pruebas',
      'Acción',
    ])
    expect(columnas.every((c) => c.getAttribute('scope') === 'col')).toBe(true)
  })

  it('cada fila muestra los datos tal como los devuelve el backend, en su orden', async () => {
    renderBoard()
    await screen.findByRole('table')
    const filas = screen.getAllByRole('row')
    expect(filas).toHaveLength(3)
    const primera = within(filas[1])
    expect(primera.getByText('Bot G')).toBeInTheDocument()
    expect(primera.getByText('cat. 2')).toBeInTheDocument()
    expect(primera.getByText('Alfa')).toBeInTheDocument()
    expect(primera.getByText(ANA.name)).toBeInTheDocument()
    expect(primera.getByText(formatDateShort('2026-11-10'))).toBeInTheDocument()
    expect(primera.getByText('4 días hábiles')).toBeInTheDocument()
    const segunda = within(filas[2])
    expect(segunda.getByText('Fix · 3 d')).toBeInTheDocument()
    expect(segunda.getByText('1 día hábil')).toBeInTheDocument()
  })

  it('informa el número de tareas para el contador de la pestaña', async () => {
    const { onCountChange } = renderBoard()
    await waitFor(() => expect(onCountChange).toHaveBeenCalledWith(2))
  })

  it('sin tareas dice «No hay Bots esperando prueba.»', async () => {
    mocked.testing.mockResolvedValue([])
    const { onCountChange } = renderBoard()
    expect(await screen.findByText('No hay Bots esperando prueba.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(onCountChange).toHaveBeenCalledWith(0)
  })

  it('si falla la carga muestra el error y permite reintentar', async () => {
    const user = userEvent.setup()
    mocked.testing.mockRejectedValueOnce(new ApiError(500, { detail: 'Error del servidor.' }))
    renderBoard()
    expect(await screen.findByRole('alert')).toHaveTextContent('Error del servidor.')
    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('al cambiar refreshKey vuelve a pedir el tablero', async () => {
    const { again } = renderBoard()
    await screen.findByRole('table')
    expect(mocked.testing).toHaveBeenCalledTimes(1)
    mocked.testing.mockResolvedValue([ITEMS[0]])
    again({ refreshKey: 1 })
    await waitFor(() => expect(screen.getAllByRole('row')).toHaveLength(2))
    expect(mocked.testing).toHaveBeenCalledTimes(2)
  })

  it('el botón del Bot abre el detalle', async () => {
    const user = userEvent.setup()
    const { onSelectTask } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: /Bot G/ }))
    expect(onSelectTask).toHaveBeenCalledWith(ITEMS[0].task)
  })
})

describe('TestingBoard: permisos en pantalla', () => {
  it('el responsable ve Aprobada y Fallida solo en sus filas', async () => {
    renderBoard({ user: ANA })
    await screen.findByRole('table')
    const suya = within(fila('Bot G'))
    expect(suya.getByRole('button', { name: 'Aprobada' })).toBeInTheDocument()
    expect(suya.getByRole('button', { name: 'Fallida' })).toBeInTheDocument()
    const ajena = within(fila('Bot H'))
    expect(ajena.queryByRole('button', { name: 'Aprobada' })).not.toBeInTheDocument()
    expect(ajena.getByText('Solo el responsable registra el resultado.')).toBeInTheDocument()
  })

  it('el líder no ve botones de resultado en tareas ajenas', async () => {
    renderBoard({ user: LEADER })
    await screen.findByRole('table')
    expect(screen.queryByRole('button', { name: 'Aprobada' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fallida' })).not.toBeInTheDocument()
    expect(screen.getAllByText('Solo el responsable registra el resultado.')).toHaveLength(2)
  })

  it('el líder ve la pista de reasignar en las filas ajenas', async () => {
    renderBoard({ user: LEADER })
    await screen.findByRole('table')
    expect(screen.getAllByText(REASSIGN_HINT)).toHaveLength(2)
  })

  it('el desarrollador no ve la pista de reasignar', async () => {
    renderBoard({ user: ANA })
    await screen.findByRole('table')
    expect(screen.queryByText(REASSIGN_HINT)).not.toBeInTheDocument()
  })
})

describe('TestingBoard: Aprobada', () => {
  it('pide confirmación y no llama al servidor hasta confirmar', async () => {
    const user = userEvent.setup()
    renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    const dialogo = screen.getByRole('dialog', { name: 'Prueba aprobada' })
    expect(dialogo).toHaveAttribute('aria-modal', 'true')
    expect(
      within(dialogo).getByText('¿Marcar «Bot G» como aprobada? La tarea se cerrará.'),
    ).toBeInTheDocument()
    expect(mocked.testResult).not.toHaveBeenCalled()
  })

  it('al confirmar registra el resultado, cierra y avisa con la tarea devuelta', async () => {
    const user = userEvent.setup()
    const cerrada = makeTask({ id: 10, status: 'closed' })
    mocked.testResult.mockResolvedValue(cerrada)
    const { onChanged } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(cerrada))
    expect(mocked.testResult).toHaveBeenCalledWith(10, { result: 'passed' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('Escape y Cancelar cierran sin registrar y devuelven el foco al botón de la fila', async () => {
    const user = userEvent.setup()
    renderBoard()
    await screen.findByRole('table')
    const boton = within(fila('Bot G')).getByRole('button', { name: 'Aprobada' })

    await user.click(boton)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })

    await user.click(boton)
    await user.click(screen.getByRole('button', { name: 'Cancelar' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })
    expect(mocked.testResult).not.toHaveBeenCalled()
  })

  it('muestra el error del servidor en un aviso dentro del diálogo', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(
      new ApiError(403, { detail: 'Solo el responsable puede registrar el resultado de la prueba.' }),
    )
    const { onChanged } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))
    const aviso = await within(screen.getByRole('dialog')).findByRole('alert')
    expect(aviso).toHaveTextContent('Solo el responsable puede registrar el resultado de la prueba.')
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('mientras envía deshabilita los botones y Escape no cierra', async () => {
    const user = userEvent.setup()
    let resolver!: (tarea: ReturnType<typeof makeTask>) => void
    mocked.testResult.mockReturnValue(
      new Promise((resolve) => {
        resolver = resolve
      }),
    )
    const { onChanged } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))
    expect(screen.getByRole('button', { name: 'Confirmar aprobación' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancelar' })).toBeDisabled()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    resolver(makeTask({ status: 'closed' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('tras el éxito y la recarga, si la fila desaparece el foco pasa a la región del tablero', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockResolvedValue(makeTask({ id: 10, status: 'closed' }))
    const { again } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

    mocked.testing.mockResolvedValue([ITEMS[1]])
    again({ refreshKey: 1 })
    await waitFor(() => expect(screen.getAllByRole('row')).toHaveLength(2))
    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Tablero de pruebas' })).toHaveFocus(),
    )
  })
})

describe('TestingBoard: Fallida', () => {
  async function openFail(user: ReturnType<typeof userEvent.setup>) {
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Fallida' }))
    return screen.getByRole('dialog', { name: 'Prueba fallida' })
  }

  it('pide los días de corrección con sus pistas y deja la fecha opcional', async () => {
    const user = userEvent.setup()
    renderBoard()
    const dialogo = await openFail(user)
    const dias = within(dialogo).getByLabelText('Días de corrección')
    await waitFor(() => expect(dias).toHaveFocus(), { timeout: 4000 })
    expect(dias).toHaveAccessibleDescription(FAIL_HELP)
    expect(FAIL_HELP).toContain('Fix de corrección con esos días hábiles')
    expect(FAIL_HELP).toContain('quedan en el historial de la tarea')
    expect(within(dialogo).getByLabelText('Fecha del resultado')).toHaveAccessibleDescription(
      'Vacío = hoy',
    )
    expect(
      within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }),
    ).toBeInTheDocument()
  })

  it.each([['', 'vacío'], ['0', 'cero'], ['3651', 'demasiado grande'], ['2.5', 'decimal']])(
    'no envía con días de corrección inválidos (%s: %s)',
    async (valor) => {
      const user = userEvent.setup()
      renderBoard()
      const dialogo = await openFail(user)
      const dias = within(dialogo).getByLabelText('Días de corrección')
      if (valor) fireEvent.change(dias, { target: { value: valor } })
      await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))
      expect(mocked.testResult).not.toHaveBeenCalled()
      expect(within(dialogo).getByRole('alert')).toHaveTextContent(
        'Indica los días de corrección (un número entero entre 1 y 3650).',
      )
      await waitFor(() => expect(dias).toHaveFocus(), { timeout: 4000 })
      expect(dias).toHaveAttribute('aria-invalid', 'true')
    },
  )

  it('envía los días sin fecha cuando se deja vacía (hoy lo decide el servidor)', async () => {
    const user = userEvent.setup()
    const vuelta = makeTask({ id: 10, type: 'fix', category: null, fix_days: 4, status: 'in_progress' })
    mocked.testResult.mockResolvedValue(vuelta)
    const { onChanged } = renderBoard()
    const dialogo = await openFail(user)
    await user.type(within(dialogo).getByLabelText('Días de corrección'), '4')
    await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(vuelta))
    expect(mocked.testResult).toHaveBeenCalledWith(10, { result: 'failed', correction_days: 4 })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('envía la fecha escrita tal cual', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockResolvedValue(makeTask({ status: 'in_progress' }))
    renderBoard()
    const dialogo = await openFail(user)
    await user.type(within(dialogo).getByLabelText('Días de corrección'), '3')
    fireEvent.change(within(dialogo).getByLabelText('Fecha del resultado'), {
      target: { value: '2026-11-17' },
    })
    await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))
    await waitFor(() =>
      expect(mocked.testResult).toHaveBeenCalledWith(10, {
        result: 'failed',
        correction_days: 3,
        date: '2026-11-17',
      }),
    )
  })

  it('el 409 del límite muestra el nombre, el día y la nota para liberar cupo', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(
      new ApiError(409, {
        detail: 'Ana Desarrolladora ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026.',
        conflict_day: '2026-11-18',
      }),
    )
    const { onChanged } = renderBoard()
    const dialogo = await openFail(user)
    await user.type(within(dialogo).getByLabelText('Días de corrección'), '3')
    await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))

    const aviso = await within(dialogo).findByRole('alert')
    expect(aviso).toHaveTextContent(
      'Ana Desarrolladora ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026. Libera cupo o mueve fechas y vuelve a intentarlo.',
    )
    expect(onChanged).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Prueba fallida' })).toBeInTheDocument()
    expect(
      within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }),
    ).toBeEnabled()
  })

  it('el 422 se muestra junto al campo que corresponde', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(
      new ApiError(422, {
        detail: 'La fecha del resultado no puede ser futura.',
        errors: [{ field: 'date', message: 'La fecha del resultado no puede ser futura.' }],
      }),
    )
    renderBoard()
    const dialogo = await openFail(user)
    await user.type(within(dialogo).getByLabelText('Días de corrección'), '3')
    await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))
    const campo = within(dialogo).getByLabelText('Fecha del resultado')
    await waitFor(() =>
      expect(campo).toHaveAccessibleDescription(/La fecha del resultado no puede ser futura/),
    )
  })

  it('Escape cierra y devuelve el foco al botón «Fallida» de la fila', async () => {
    const user = userEvent.setup()
    renderBoard()
    await openFail(user)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(within(fila('Bot G')).getByRole('button', { name: 'Fallida' })).toHaveFocus(), { timeout: 4000 })
  })

  it('con un error visible, un clic en la región del tablero no deja el foco fuera: Escape sigue cerrando', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(
      new ApiError(409, { detail: 'Ana ya tiene 3 tareas activas.', conflict_day: '2026-11-18' }),
    )
    renderBoard()
    const dialogo = await openFail(user)
    await user.type(within(dialogo).getByLabelText('Días de corrección'), '3')
    await user.click(within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }))
    await within(dialogo).findByRole('alert')

    // Clic fuera, sobre la región (<section tabIndex=-1>) que contiene al diálogo.
    await user.click(screen.getByRole('region', { name: 'Tablero de pruebas' }))
    await waitFor(() => expect(dialogo).toContainElement(document.activeElement as HTMLElement))

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() =>
      expect(within(fila('Bot G')).getByRole('button', { name: 'Fallida' })).toHaveFocus(),
    )
  })

  it('Tab no se escapa del diálogo', async () => {
    const user = userEvent.setup()
    renderBoard()
    const dialogo = await openFail(user)
    within(dialogo).getByRole('button', { name: 'Registrar prueba fallida' }).focus()
    await user.tab()
    expect(dialogo).toContainElement(document.activeElement as HTMLElement)
  })
})

describe('TestingBoard: aviso tras registrar el resultado', () => {
  async function approve(user: ReturnType<typeof userEvent.setup>, titulo: string) {
    await user.click(within(fila(titulo)).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))
  }

  it('al aprobar muestra «<título> aprobada y cerrada.» en una región de estado', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockResolvedValue(makeTask({ id: 10, title: 'Bot G', status: 'closed' }))
    renderBoard()
    await screen.findByRole('table')
    await approve(user, 'Bot G')
    const aviso = await screen.findByText('«Bot G» aprobada y cerrada.')
    expect(aviso.closest('[role="status"]')).toHaveAttribute('aria-live', 'polite')
  })

  it('al fallar dice que volvió al Gantt como Fix, con los días y la fecha de la tarea devuelta', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockResolvedValue(
      makeTask({
        id: 10,
        title: 'Bot G',
        type: 'fix',
        category: null,
        fix_days: 4,
        start_date: '2026-11-17',
        status: 'in_progress',
      }),
    )
    renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Fallida' }))
    await user.type(screen.getByLabelText('Días de corrección'), '4')
    await user.click(screen.getByRole('button', { name: 'Registrar prueba fallida' }))
    expect(
      await screen.findByText(
        `«Bot G» volvió al Gantt como Fix de 4 días hábiles desde el ${formatDateShort('2026-11-17')}.`,
      ),
    ).toBeInTheDocument()
  })

  it('«Cerrar aviso» lo quita y la siguiente acción lo reemplaza', async () => {
    const user = userEvent.setup()
    mocked.testResult
      .mockResolvedValueOnce(makeTask({ id: 10, title: 'Bot G', status: 'closed' }))
      .mockResolvedValueOnce(makeTask({ id: 10, title: 'Bot G', status: 'closed' }))
    renderBoard({ user: ANA })
    await screen.findByRole('table')
    await approve(user, 'Bot G')
    await screen.findByText('«Bot G» aprobada y cerrada.')
    await user.click(screen.getByRole('button', { name: 'Cerrar aviso' }))
    expect(screen.queryByText('«Bot G» aprobada y cerrada.')).not.toBeInTheDocument()

    await approve(user, 'Bot G')
    expect(await screen.findByText('«Bot G» aprobada y cerrada.')).toBeInTheDocument()
    expect(screen.getAllByText(/aprobada y cerrada/)).toHaveLength(1)
  })

  it('un aviso nuevo reemplaza al anterior (aprobada y luego fallida)', async () => {
    const user = userEvent.setup()
    mocked.testResult
      .mockResolvedValueOnce(makeTask({ id: 10, title: 'Bot G', status: 'closed' }))
      .mockResolvedValueOnce(
        makeTask({ id: 10, title: 'Bot G', type: 'fix', category: null, fix_days: 2, status: 'in_progress' }),
      )
    renderBoard({ user: ANA })
    await screen.findByRole('table')
    await approve(user, 'Bot G')
    await screen.findByText('«Bot G» aprobada y cerrada.')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Fallida' }))
    await user.type(screen.getByLabelText('Días de corrección'), '2')
    await user.click(screen.getByRole('button', { name: 'Registrar prueba fallida' }))
    expect(await screen.findByText(/volvió al Gantt como Fix de 2 días hábiles/)).toBeInTheDocument()
    expect(screen.queryByText(/aprobada y cerrada/)).not.toBeInTheDocument()
  })
})

describe('TestingBoard: datos obsoletos', () => {
  it('un 409 «no está en pruebas» recarga el tablero y avisa para refrescar el resto', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(new ApiError(409, { detail: 'La tarea no está en pruebas.' }))
    const { onStale } = renderBoard()
    await screen.findByRole('table')
    expect(mocked.testing).toHaveBeenCalledTimes(1)
    mocked.testing.mockResolvedValue([ITEMS[1]])
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))

    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent(
      'La tarea no está en pruebas.',
    )
    expect(onStale).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.queryByRole('row', { name: /Bot G/ })).not.toBeInTheDocument())
    expect(mocked.testing).toHaveBeenCalledTimes(2)
  })

  it('un 404 también recarga', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(new ApiError(404, { detail: 'Tarea no encontrada.' }))
    const { onStale } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Fallida' }))
    await user.type(screen.getByLabelText('Días de corrección'), '3')
    await user.click(screen.getByRole('button', { name: 'Registrar prueba fallida' }))
    await within(screen.getByRole('dialog')).findByRole('alert')
    expect(onStale).toHaveBeenCalledTimes(1)
  })

  it('el 409 del límite no recarga (los datos no están obsoletos)', async () => {
    const user = userEvent.setup()
    mocked.testResult.mockRejectedValue(
      new ApiError(409, { detail: 'Ana ya tiene 3 tareas activas.', conflict_day: '2026-11-18' }),
    )
    const { onStale } = renderBoard()
    await screen.findByRole('table')
    await user.click(within(fila('Bot G')).getByRole('button', { name: 'Fallida' }))
    await user.type(screen.getByLabelText('Días de corrección'), '3')
    await user.click(screen.getByRole('button', { name: 'Registrar prueba fallida' }))
    await within(screen.getByRole('dialog')).findByRole('alert')
    expect(onStale).not.toHaveBeenCalled()
    expect(mocked.testing).toHaveBeenCalledTimes(1)
  })
})
