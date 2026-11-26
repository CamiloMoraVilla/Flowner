import { act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { closedTasks: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { formatDateShort } from '../format/dates.ts'
import { ANA, LEADER } from '../tasks/taskFixtures.ts'
import ClosedTasksView, { EMPTY_MESSAGE, PAGE_SIZE, SEARCH_DELAY_MS } from './ClosedTasksView.tsx'
import { makeClosedPage, makeClosedTask, makeManyClosed } from './closedFixtures.ts'

const mocked = vi.mocked(api)

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

beforeEach(() => {
  vi.resetAllMocks()
})

afterEach(() => {
  vi.useRealTimers()
})

function renderView(props: { refreshKey?: number; selectedTaskId?: number | null } = {}) {
  const onSelectTask = vi.fn()
  const view = render(
    <ClosedTasksView
      user={LEADER}
      refreshKey={props.refreshKey ?? 0}
      onSelectTask={onSelectTask}
      selectedTaskId={props.selectedTaskId ?? null}
    />,
  )
  return { onSelectTask, ...view }
}

function lastQuery() {
  return mocked.closedTasks.mock.calls.at(-1)?.[0]
}

describe('ClosedTasksView: carga y tabla', () => {
  it('muestra el estado de carga y luego la tabla con sus columnas', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    expect(screen.getByRole('status')).toHaveTextContent('Cargando tareas cerradas…')
    const tabla = await screen.findByRole('table')
    expect(within(tabla).getAllByRole('columnheader').map((th) => th.textContent)).toEqual([
      'Título',
      'Cliente',
      'Responsable',
      'Cierre',
      'Resultado',
    ])
    expect(mocked.closedTasks).toHaveBeenCalledWith({ limit: PAGE_SIZE, offset: 0 })
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas).toHaveLength(2)
    expect(within(filas[0]).getByText('Bot de cartera')).toBeInTheDocument()
    expect(within(filas[0]).getByText('Alfa')).toBeInTheDocument()
    expect(within(filas[0]).getByText(ANA.name)).toBeInTheDocument()
    expect(within(filas[0]).getByText(formatDateShort('2026-11-20'))).toBeInTheDocument()
    expect(within(filas[0]).getByText('Entregada')).toHaveClass('badge--delivered')
    expect(within(filas[0]).queryByText('Fix')).not.toBeInTheDocument()
    expect(within(filas[1]).getByText('Fix')).toBeInTheDocument()
    expect(within(filas[1]).getByText('Cancelada')).toHaveClass('badge--cancelled')
    expect(screen.getByText('Mostrando 1–2 de 2')).toBeInTheDocument()
  })

  it('una Migración lleva su insignia y un Bot no lleva ninguna de tipo', async () => {
    mocked.closedTasks.mockResolvedValue(
      makeClosedPage({
        items: [
          makeClosedTask({ id: 41, title: 'Migración de nómina', type: 'migration' }),
          makeClosedTask({ id: 42, title: 'Bot de pedidos', type: 'bot' }),
          makeClosedTask({ id: 43, title: 'Arreglo de pedidos', type: 'fix', category: null, fix_days: 2 }),
        ],
      }),
    )
    renderView()
    const filas = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(within(filas[0]).getByText('Migración')).toHaveClass('badge', 'badge--migration')
    expect(within(filas[0]).queryByText('Fix')).not.toBeInTheDocument()
    expect(within(filas[1]).queryByText('Migración')).not.toBeInTheDocument()
    expect(within(filas[1]).queryByText('Fix')).not.toBeInTheDocument()
    expect(within(filas[2]).getByText('Fix')).toHaveClass('badge--fix')
    expect(within(filas[2]).queryByText('Migración')).not.toBeInTheDocument()
  })

  it('filtrar por Migración pide type=migration al backend', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    await screen.findByRole('table')
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Migración')
    await waitFor(() => expect(lastQuery()).toMatchObject({ type: 'migration' }))
  })

  it('sin resultados muestra el mensaje de vacío', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage({ items: [], total: 0 }))
    renderView()
    expect(await screen.findByText(EMPTY_MESSAGE)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('un error se avisa y «Reintentar» vuelve a consultar', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockRejectedValueOnce(new ApiError(500, { detail: 'No se pudo consultar.' }))
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    const alerta = await screen.findByRole('alert')
    expect(alerta).toHaveTextContent('No se pudo consultar.')
    await user.click(within(alerta).getByRole('button', { name: 'Reintentar' }))
    // El botón desaparece al pulsarlo: el foco pasa a la vista, no al <body>.
    expect(screen.getByRole('region', { name: 'Tareas cerradas' })).toHaveFocus()
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(mocked.closedTasks).toHaveBeenCalledTimes(2)
  })

  it('un fallo que no es de la API muestra el mensaje genérico', async () => {
    mocked.closedTasks.mockRejectedValue(new Error('boom'))
    renderView()
    expect(await screen.findByRole('alert')).toHaveTextContent('Ocurrió un error inesperado.')
  })

  it('se recarga cuando cambia refreshKey', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    const { rerender, onSelectTask } = renderView()
    await screen.findByRole('table')
    mocked.closedTasks.mockResolvedValue(
      makeClosedPage({ items: makeManyClosed(1, 500), total: 1 }),
    )
    rerender(<ClosedTasksView user={LEADER} refreshKey={1} onSelectTask={onSelectTask} selectedTaskId={null} />)
    expect(await screen.findByText('Bot 500')).toBeInTheDocument()
    expect(mocked.closedTasks).toHaveBeenCalledTimes(2)
  })
})

describe('ClosedTasksView: selección', () => {
  it('el clic en una fila llama a onSelectTask con la tarea', async () => {
    const user = userEvent.setup()
    const page = makeClosedPage()
    mocked.closedTasks.mockResolvedValue(page)
    const { onSelectTask } = renderView()
    await user.click(await screen.findByText('Bot de cartera'))
    expect(onSelectTask).toHaveBeenCalledWith(page.items[0])
  })

  it('Enter y Espacio también abren la tarea', async () => {
    const user = userEvent.setup()
    const page = makeClosedPage()
    mocked.closedTasks.mockResolvedValue(page)
    const { onSelectTask } = renderView()
    await screen.findByRole('table')
    const filas = screen.getAllByRole('row').slice(1)
    filas[0].focus()
    await user.keyboard('{Enter}')
    expect(onSelectTask).toHaveBeenLastCalledWith(page.items[0])
    filas[1].focus()
    await user.keyboard(' ')
    expect(onSelectTask).toHaveBeenLastCalledWith(page.items[1])
    expect(onSelectTask).toHaveBeenCalledTimes(2)
  })

  it('marca la fila de selectedTaskId', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView({ selectedTaskId: 32 })
    await screen.findByRole('table')
    const filas = screen.getAllByRole('row').slice(1)
    expect(filas[0]).not.toHaveAttribute('aria-current')
    expect(filas[1]).toHaveAttribute('aria-current', 'true')
    expect(filas[1]).toHaveClass('is-selected')
  })
})

describe('ClosedTasksView: filtros', () => {
  it('cliente, responsable, tipo, resultado y fechas se envían al backend', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    await screen.findByRole('table')

    await user.selectOptions(screen.getByLabelText('Cliente'), 'Beta')
    await waitFor(() => expect(lastQuery()).toMatchObject({ client_id: 2 }))
    await user.selectOptions(screen.getByLabelText('Responsable'), ANA.name)
    await waitFor(() => expect(lastQuery()).toMatchObject({ client_id: 2, developer_id: ANA.id }))
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Fix')
    await waitFor(() => expect(lastQuery()).toMatchObject({ type: 'fix' }))
    await user.selectOptions(screen.getByLabelText('Resultado'), 'Canceladas')
    await waitFor(() => expect(lastQuery()).toMatchObject({ outcome: 'cancelled' }))
    fireEvent.change(screen.getByLabelText('Cerrada desde'), { target: { value: '2026-11-01' } })
    await waitFor(() => expect(lastQuery()).toMatchObject({ closed_from: '2026-11-01' }))
    fireEvent.change(screen.getByLabelText('Cerrada hasta'), { target: { value: '2026-11-20' } })
    await waitFor(() =>
      expect(lastQuery()).toEqual({
        limit: PAGE_SIZE,
        offset: 0,
        client_id: 2,
        developer_id: ANA.id,
        type: 'fix',
        outcome: 'cancelled',
        closed_from: '2026-11-01',
        closed_to: '2026-11-20',
      }),
    )
  })

  it('los selectores ofrecen los facets del backend y los tipos Todos, Bot, Migración y Fix', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    await screen.findByRole('table')
    const nombres = (etiqueta: string) =>
      within(screen.getByLabelText(etiqueta)).getAllByRole('option').map((o) => o.textContent)
    expect(nombres('Cliente')).toEqual(['Todos', 'Alfa', 'Beta'])
    expect(nombres('Responsable')).toEqual(['Todos', ANA.name, 'Bruno Desarrollador'])
    expect(nombres('Tipo')).toEqual(['Todos', 'Bot', 'Migración', 'Fix'])
    expect(nombres('Resultado')).toEqual(['Todas', 'Entregadas', 'Canceladas'])
  })

  it('«Limpiar filtros» quita todo y está deshabilitado sin filtros', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    await screen.findByRole('table')
    const limpiar = screen.getByRole('button', { name: 'Limpiar filtros' })
    expect(limpiar).toBeDisabled()
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Fix')
    await waitFor(() => expect(lastQuery()).toMatchObject({ type: 'fix' }))
    expect(limpiar).toBeEnabled()
    await user.click(limpiar)
    await waitFor(() => expect(lastQuery()).toEqual({ limit: PAGE_SIZE, offset: 0 }))
    expect(screen.getByLabelText('Tipo')).toHaveValue('')
    expect(limpiar).toBeDisabled()
    // Al quedar deshabilitado el botón, el foco pasa al campo de búsqueda (no cae al <body>).
    expect(screen.getByLabelText('Buscar por título')).toHaveFocus()
  })

  it('no repite el título de la barra superior: la vista no trae su propio encabezado', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    await screen.findByRole('table')
    expect(screen.queryByRole('heading', { name: 'Tareas cerradas' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Tareas cerradas' })).toBeInTheDocument()
  })

  it('la celda del título sigue siendo una celda (el flex va en un span) y el texto largo lleva title', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    renderView()
    const tabla = await screen.findByRole('table')
    const celda = within(tabla).getAllByRole('cell')[0]
    expect(celda.tagName).toBe('TD')
    expect(celda.querySelector('span.closed-title')).toBeInTheDocument()
    expect(celda.querySelector('.closed-title-text')).toHaveAttribute('title', celda.textContent?.replace(/Fix$/, ''))
  })
})

describe('ClosedTasksView: búsqueda con espera', () => {
  it('espera 300 ms sin teclear antes de consultar y envía el texto recortado', async () => {
    mocked.closedTasks.mockResolvedValue(makeClosedPage())
    vi.useFakeTimers({ shouldAdvanceTime: true })
    renderView()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(mocked.closedTasks).toHaveBeenCalledTimes(1)

    fireEvent.change(screen.getByLabelText('Buscar por título'), { target: { value: ' fac' } })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SEARCH_DELAY_MS - 100)
    })
    fireEvent.change(screen.getByLabelText('Buscar por título'), { target: { value: ' factura ' } })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(SEARCH_DELAY_MS - 100)
    })
    // Aún no pasaron 300 ms desde la última tecla: no se consultó.
    expect(mocked.closedTasks).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(150)
    })
    expect(mocked.closedTasks).toHaveBeenCalledTimes(2)
    expect(lastQuery()).toEqual({ limit: PAGE_SIZE, offset: 0, q: 'factura' })
  })

  it('al buscar vuelve a la primera página', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockResolvedValue(
      makeClosedPage({ items: makeManyClosed(PAGE_SIZE), total: 60 }),
    )
    renderView()
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await waitFor(() => expect(lastQuery()).toMatchObject({ offset: PAGE_SIZE }))
    await user.type(screen.getByLabelText('Buscar por título'), 'x')
    await waitFor(() => expect(lastQuery()).toEqual({ limit: PAGE_SIZE, offset: 0, q: 'x' }), {
      timeout: 4000,
    })
  })
})

describe('ClosedTasksView: paginación', () => {
  it('muestra el rango y pide la página siguiente y la anterior', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockImplementation(async (filtros) =>
      makeClosedPage({
        items: makeManyClosed(filtros?.offset === 50 ? 10 : PAGE_SIZE, 100 + (filtros?.offset ?? 0)),
        total: 60,
        offset: filtros?.offset ?? 0,
      }),
    )
    renderView()
    await screen.findByText('Mostrando 1–25 de 60')
    const anterior = screen.getByRole('button', { name: 'Anterior' })
    const siguiente = screen.getByRole('button', { name: 'Siguiente' })
    expect(anterior).toBeDisabled()
    expect(siguiente).toBeEnabled()

    await user.click(siguiente)
    await screen.findByText('Mostrando 26–50 de 60')
    expect(lastQuery()).toMatchObject({ offset: 25 })
    expect(screen.getByRole('button', { name: 'Anterior' })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await screen.findByText('Mostrando 51–60 de 60')
    expect(screen.getByRole('button', { name: 'Siguiente' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Anterior' }))
    await screen.findByText('Mostrando 26–50 de 60')
    expect(lastQuery()).toMatchObject({ offset: 25 })
  })

  it('al cambiar un filtro vuelve a la primera página', async () => {
    const user = userEvent.setup()
    mocked.closedTasks.mockResolvedValue(makeClosedPage({ items: makeManyClosed(PAGE_SIZE), total: 60 }))
    renderView()
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await waitFor(() => expect(lastQuery()).toMatchObject({ offset: PAGE_SIZE }))
    await user.selectOptions(screen.getByLabelText('Resultado'), 'Entregadas')
    await waitFor(() => expect(lastQuery()).toMatchObject({ offset: 0, outcome: 'delivered' }))
  })

  it('si la página queda vacía tras recargar, retrocede a la última con datos', async () => {
    mocked.closedTasks.mockImplementation(async (filtros) =>
      makeClosedPage({
        items: filtros?.offset === 25 ? makeManyClosed(1, 200) : makeManyClosed(PAGE_SIZE),
        total: 26,
        offset: filtros?.offset ?? 0,
      }),
    )
    const user = userEvent.setup()
    const { rerender, onSelectTask } = renderView()
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    await screen.findByText('Mostrando 26–26 de 26')
    // El líder reabre esa tarea: la página 2 queda vacía pero aún hay 25.
    mocked.closedTasks.mockImplementation(async (filtros) =>
      filtros?.offset === 25
        ? makeClosedPage({ items: [], total: 25, offset: 25 })
        : makeClosedPage({ items: makeManyClosed(PAGE_SIZE), total: 25, offset: 0 }),
    )
    rerender(<ClosedTasksView user={LEADER} refreshKey={1} onSelectTask={onSelectTask} selectedTaskId={null} />)
    await screen.findByText('Mostrando 1–25 de 25')
    expect(lastQuery()).toMatchObject({ offset: 0 })
  })
})
