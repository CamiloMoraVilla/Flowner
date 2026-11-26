import { cleanup, fireEvent, render, screen, waitFor, within, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { TaskOut, UserOut } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { pauseTask: vi.fn(), resumeTask: vi.fn(), sendToTesting: vi.fn(), setStatus: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { formatDateLong, formatDateShort, formatRange } from '../format/dates.ts'
import { STATUS_LABEL } from '../format/labels.ts'
import TaskDetailPanel, { REASSIGN_HINT } from './TaskDetailPanel.tsx'
import { ANA, BRUNO, LEADER, makeGanttTask, makeTask, makeTestRun } from './taskFixtures.ts'

const mocked = vi.mocked(api)

function renderPanel(task: TaskOut = makeTask(), user: UserOut = ANA) {
  const onClose = vi.fn()
  const onChanged = vi.fn()
  const onEdit = vi.fn()
  render(
    <TaskDetailPanel task={task} user={user} onClose={onClose} onChanged={onChanged} onEdit={onEdit} />,
  )
  return { onClose, onChanged, onEdit }
}

beforeEach(() => {
  vi.resetAllMocks()
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('TaskDetailPanel: contenido', () => {
  it('muestra los datos de la tarea con las fechas del backend', () => {
    renderPanel(makeTask({ priority: 'high' }))
    const panel = screen.getByRole('dialog', { name: 'Bot de facturas' })
    expect(panel).toHaveAttribute('aria-modal', 'false')
    expect(within(panel).getByText('En desarrollo')).toBeInTheDocument()
    expect(within(panel).getByText('Alfa')).toBeInTheDocument()
    expect(within(panel).getByText('Ana Desarrolladora')).toBeInTheDocument()
    expect(within(panel).getByText('Bot · Categoría 2')).toBeInTheDocument()
    expect(within(panel).getByText('Alta')).toBeInTheDocument()
    expect(within(panel).getByText(formatDateLong('2026-11-17'))).toBeInTheDocument()
    expect(within(panel).getByText(formatDateLong('2026-11-24'))).toBeInTheDocument()
    expect(within(panel).getByText('Automatiza la lectura de facturas.')).toBeInTheDocument()
    expect(within(panel).getByText('Sin pausas.')).toBeInTheDocument()
    expect(within(panel).queryByText('Atrasada')).not.toBeInTheDocument()
  })

  it('un Fix se describe con sus días y una tarea atrasada lo dice con texto', () => {
    renderPanel(makeTask({ type: 'fix', category: null, fix_days: 4, is_overdue: true }))
    expect(screen.getByText('Fix de 4 días hábiles')).toBeInTheDocument()
    expect(screen.getByText('Atrasada')).toBeInTheDocument()
  })

  it('una tarea pausada no tiene fecha de fin y lista sus pausas con el total', () => {
    renderPanel(
      makeTask({
        status: 'paused',
        end_date: null,
        pauses: [
          { id: 1, paused_on: '2026-11-12', resumed_on: '2026-11-16', business_days: 1 },
          { id: 2, paused_on: '2026-11-20', resumed_on: null, business_days: 3 },
        ],
        paused_business_days: 4,
      }),
    )
    expect(screen.getByText('Sin fecha de fin (pausada)')).toBeInTheDocument()
    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent(
      `Desde ${formatDateShort('2026-11-12')} · retomada el ${formatDateShort('2026-11-16')} · 1 día hábil`,
    )
    expect(items[1]).toHaveTextContent(
      `Desde ${formatDateShort('2026-11-20')} · sigue pausada · 3 días hábiles`,
    )
    expect(screen.getByText('Total pausado: 4 días hábiles')).toBeInTheDocument()
  })

  it('acepta una tarea del Gantt (con carril y tramos)', () => {
    renderPanel(makeGanttTask({ title: 'Desde el Gantt' }))
    expect(screen.getByRole('dialog', { name: 'Desde el Gantt' })).toBeInTheDocument()
  })

  it('la insignia de estado usa la clase de la paleta de estados (no la ámbar de pausa)', () => {
    const clases: [TaskOut['status'], string][] = [
      ['scheduled', 'badge--scheduled'],
      ['in_progress', 'badge--in-progress'],
      ['paused', 'badge--paused'],
      ['testing', 'badge--testing'],
    ]
    for (const [status, clase] of clases) {
      renderPanel(makeTask({ status }))
      const insignia = screen.getByText(STATUS_LABEL[status], { selector: '.task-panel-badges .badge' })
      expect(insignia, status).toHaveClass('badge', clase)
      expect(insignia, status).not.toHaveClass('badge-pause')
      cleanup()
    }
  })

  it('una descripción vacía dice «Sin descripción.» y el texto nunca se interpreta como HTML', () => {
    const { unmount } = render(
      <TaskDetailPanel
        task={makeTask({ description: '<b>negrita</b>' })}
        user={ANA}
        onClose={vi.fn()}
        onChanged={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.getByText('<b>negrita</b>')).toBeInTheDocument()
    unmount()
    renderPanel(makeTask({ description: '' }))
    expect(screen.getByText('Sin descripción.')).toBeInTheDocument()
  })
})

describe('TaskDetailPanel: permisos en pantalla', () => {
  it('el responsable ve Editar y Pausar', () => {
    renderPanel(makeTask({ status: 'in_progress' }), ANA)
    expect(screen.getByRole('button', { name: 'Editar' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pausar' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retomar' })).not.toBeInTheDocument()
  })

  it('el líder ve las acciones sobre la tarea de cualquiera', () => {
    renderPanel(makeTask({ status: 'paused', end_date: null }), LEADER)
    expect(screen.getByRole('button', { name: 'Editar' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retomar' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pausar' })).not.toBeInTheDocument()
  })

  it('otro desarrollador no ve acciones', () => {
    renderPanel(makeTask(), BRUNO)
    expect(screen.queryByRole('button', { name: 'Editar' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pausar' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Acciones' })).not.toBeInTheDocument()
  })

  it('una tarea cerrada no ofrece acciones', () => {
    renderPanel(makeTask({ status: 'closed' }), LEADER)
    expect(screen.queryByRole('button', { name: 'Editar' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pausar' })).not.toBeInTheDocument()
  })

  it('una tarea programada se edita pero no se pausa', () => {
    renderPanel(makeTask({ status: 'scheduled' }), ANA)
    expect(screen.getByRole('button', { name: 'Editar' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Pausar' })).not.toBeInTheDocument()
  })

  it('Editar entrega la tarea a quien abre el formulario', async () => {
    const user = userEvent.setup()
    const tarea = makeTask()
    const { onEdit } = renderPanel(tarea)
    await user.click(screen.getByRole('button', { name: 'Editar' }))
    expect(onEdit).toHaveBeenCalledWith(tarea)
  })
})

describe('TaskDetailPanel: pausar y retomar', () => {
  it('pausar sin fecha manda un cuerpo vacío (hoy lo decide el servidor)', async () => {
    const user = userEvent.setup()
    const pausada = makeTask({ status: 'paused', end_date: null })
    mocked.pauseTask.mockResolvedValue(pausada)
    const { onChanged } = renderPanel()
    expect(screen.getAllByText('Vacío = hoy').length).toBeGreaterThan(0)

    await user.click(screen.getByRole('button', { name: 'Pausar' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(pausada))
    expect(mocked.pauseTask).toHaveBeenCalledWith(10, {})
  })

  it('pausar con fecha la manda tal cual', async () => {
    const user = userEvent.setup()
    mocked.pauseTask.mockResolvedValue(makeTask({ status: 'paused', end_date: null }))
    renderPanel()
    fireEvent.change(screen.getByLabelText('Fecha de pausa'), { target: { value: '2026-11-19' } })
    await user.click(screen.getByRole('button', { name: 'Pausar' }))
    await waitFor(() => expect(mocked.pauseTask).toHaveBeenCalledWith(10, { date: '2026-11-19' }))
  })

  it('retomar manda la fecha opcional', async () => {
    const user = userEvent.setup()
    const retomada = makeTask({ status: 'in_progress' })
    mocked.resumeTask.mockResolvedValue(retomada)
    const { onChanged } = renderPanel(makeTask({ status: 'paused', end_date: null }))
    fireEvent.change(screen.getByLabelText('Fecha de retoma'), { target: { value: '2026-11-23' } })
    await user.click(screen.getByRole('button', { name: 'Retomar' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(retomada))
    expect(mocked.resumeTask).toHaveBeenCalledWith(10, { date: '2026-11-23' })
  })

  it('el 409 del límite al retomar muestra el mensaje con su día', async () => {
    const user = userEvent.setup()
    mocked.resumeTask.mockRejectedValue(
      new ApiError(409, {
        detail: 'Ana Desarrolladora ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026.',
        conflict_day: '2026-11-18',
      }),
    )
    const { onChanged } = renderPanel(makeTask({ status: 'paused', end_date: null }))
    await user.click(screen.getByRole('button', { name: 'Retomar' }))
    const aviso = await screen.findByRole('alert')
    expect(aviso).toHaveTextContent('ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026.')
    expect(onChanged).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Retomar' })).toBeEnabled()
  })

  it('otros errores del servidor se muestran en un aviso', async () => {
    const user = userEvent.setup()
    mocked.pauseTask.mockRejectedValue(
      new ApiError(422, {
        detail: 'La fecha de pausa no puede ser futura.',
        errors: [{ field: 'date', message: 'La fecha de pausa no puede ser futura.' }],
      }),
    )
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Pausar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('La fecha de pausa no puede ser futura.')
  })

  it('mientras envía el botón queda deshabilitado', async () => {
    const user = userEvent.setup()
    let resolver!: (tarea: TaskOut) => void
    mocked.pauseTask.mockReturnValue(
      new Promise((resolve) => {
        resolver = resolve
      }),
    )
    renderPanel()
    await user.click(screen.getByRole('button', { name: 'Pausar' }))
    expect(screen.getByRole('button', { name: 'Pausar' })).toBeDisabled()
    expect(screen.getByText('Guardando…')).toBeInTheDocument()
    resolver(makeTask({ status: 'paused', end_date: null }))
    await waitFor(() => expect(screen.queryByText('Guardando…')).not.toBeInTheDocument())
  })
})

describe('TaskDetailPanel: pruebas', () => {
  it('el responsable de una tarea En desarrollo ve «Pasar a pruebas»', () => {
    renderPanel(makeTask({ status: 'in_progress' }), ANA)
    expect(screen.getByRole('button', { name: 'Pasar a pruebas' })).toBeInTheDocument()
    expect(screen.getByLabelText('Fecha de ingreso a pruebas')).toBeInTheDocument()
  })

  it('el líder no lo ve en la tarea de otra persona (sí ve Pausar)', () => {
    renderPanel(makeTask({ status: 'in_progress' }), LEADER)
    expect(screen.queryByRole('button', { name: 'Pasar a pruebas' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pausar' })).toBeInTheDocument()
  })

  it('el líder que es el responsable sí lo ve', () => {
    renderPanel(makeTask({ assignee: { id: LEADER.id, name: LEADER.name } }), LEADER)
    expect(screen.getByRole('button', { name: 'Pasar a pruebas' })).toBeInTheDocument()
  })

  it.each(['scheduled', 'paused', 'testing', 'closed'] as const)(
    'no se ofrece con la tarea en estado %s',
    (status) => {
      renderPanel(makeTask({ status }), ANA)
      expect(screen.queryByRole('button', { name: 'Pasar a pruebas' })).not.toBeInTheDocument()
    },
  )

  it('sin fecha manda un cuerpo vacío y entrega la tarea devuelta', async () => {
    const user = userEvent.setup()
    const enPruebas = makeTask({ status: 'testing' })
    mocked.sendToTesting.mockResolvedValue(enPruebas)
    const { onChanged } = renderPanel()
    await user.click(screen.getByRole('button', { name: 'Pasar a pruebas' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(enPruebas))
    expect(mocked.sendToTesting).toHaveBeenCalledWith(10, {})
  })

  it('con fecha la manda tal cual', async () => {
    const user = userEvent.setup()
    mocked.sendToTesting.mockResolvedValue(makeTask({ status: 'testing' }))
    renderPanel()
    fireEvent.change(screen.getByLabelText('Fecha de ingreso a pruebas'), {
      target: { value: '2026-11-13' },
    })
    await user.click(screen.getByRole('button', { name: 'Pasar a pruebas' }))
    await waitFor(() => expect(mocked.sendToTesting).toHaveBeenCalledWith(10, { date: '2026-11-13' }))
  })

  it('muestra el error del servidor en un aviso', async () => {
    const user = userEvent.setup()
    mocked.sendToTesting.mockRejectedValue(
      new ApiError(403, { detail: 'Solo el responsable puede pasar la tarea a pruebas.' }),
    )
    const { onChanged } = renderPanel()
    await user.click(screen.getByRole('button', { name: 'Pasar a pruebas' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Solo el responsable puede pasar la tarea a pruebas.',
    )
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('sin pruebas no muestra la sección', () => {
    renderPanel(makeTask({ tests: [] }))
    expect(screen.queryByRole('heading', { name: 'Pruebas' })).not.toBeInTheDocument()
  })

  it('el historial distingue aprobada, fallida y pendiente con los datos del backend', () => {
    renderPanel(
      makeTask({
        status: 'testing',
        tests: [
          makeTestRun({
            id: 1,
            entered_on: '2026-11-12',
            resolved_on: '2026-11-17',
            result: 'failed',
            correction_days: 4,
            business_days: 3,
          }),
          makeTestRun({
            id: 2,
            entered_on: '2026-11-20',
            resolved_on: '2026-11-25',
            result: 'passed',
            business_days: 3,
          }),
          makeTestRun({ id: 3, entered_on: '2026-11-26', business_days: 2 }),
        ],
      }),
    )
    const seccion = screen.getByRole('heading', { name: 'Pruebas' }).closest('section')!
    const items = within(seccion).getAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveTextContent(
      `Ingresó ${formatDateShort('2026-11-12')} · fallida el ${formatDateShort('2026-11-17')} · 3 días hábiles en pruebas · 4 días de corrección`,
    )
    expect(items[1]).toHaveTextContent(
      `Ingresó ${formatDateShort('2026-11-20')} · aprobada el ${formatDateShort('2026-11-25')} · 3 días hábiles en pruebas`,
    )
    expect(items[2]).toHaveTextContent(
      `Ingresó ${formatDateShort('2026-11-26')} · pendiente · 2 días hábiles en pruebas`,
    )
  })

  it('un día de corrección y un día hábil van en singular', () => {
    renderPanel(
      makeTask({
        status: 'in_progress',
        tests: [
          makeTestRun({
            resolved_on: '2026-11-17',
            result: 'failed',
            correction_days: 1,
            business_days: 1,
          }),
        ],
      }),
    )
    expect(screen.getByText(/1 día hábil en pruebas · 1 día de corrección/)).toBeInTheDocument()
  })
})

describe('TaskDetailPanel: primera vuelta y reasignación', () => {
  const fallida = {
    resolved_on: '2026-11-17',
    result: 'failed' as const,
    correction_days: 3,
    business_days: 3,
  }

  it('una prueba fallida muestra cómo era la tarea antes de la falla', () => {
    renderPanel(
      makeTask({
        tests: [
          makeTestRun({
            ...fallida,
            previous_cycle: {
              type: 'bot',
              category: 2,
              fix_days: null,
              start_date: '2026-11-11',
              end_date: '2026-11-20',
              paused_business_days: 3,
            },
          }),
        ],
      }),
    )
    expect(
      screen.getByText(
        `Antes de la falla: Bot · categoría 2, ${formatRange('2026-11-11', '2026-11-20')}, 3 días pausados`,
      ),
    ).toBeInTheDocument()
  })

  it('un Fix anterior se describe con sus días y sin pausas no menciona pausas', () => {
    renderPanel(
      makeTask({
        tests: [
          makeTestRun({
            ...fallida,
            previous_cycle: {
              type: 'fix',
              category: null,
              fix_days: 4,
              start_date: '2026-11-11',
              end_date: '2026-11-17',
              paused_business_days: 0,
            },
          }),
        ],
      }),
    )
    expect(
      screen.getByText(
        `Antes de la falla: Fix de 4 días hábiles, ${formatRange('2026-11-11', '2026-11-17')}`,
      ),
    ).toBeInTheDocument()
  })

  it('sin fin lo dice y un día pausado va en singular', () => {
    renderPanel(
      makeTask({
        tests: [
          makeTestRun({
            ...fallida,
            previous_cycle: {
              type: 'bot',
              category: 3,
              fix_days: null,
              start_date: '2026-11-11',
              end_date: null,
              paused_business_days: 1,
            },
          }),
        ],
      }),
    )
    expect(
      screen.getByText(
        `Antes de la falla: Bot · categoría 3, desde ${formatDateShort('2026-11-11')}, sin fin, 1 día pausado`,
      ),
    ).toBeInTheDocument()
  })

  it('las pruebas aprobadas y pendientes no muestran primera vuelta', () => {
    renderPanel(
      makeTask({
        tests: [
          makeTestRun({ id: 1, resolved_on: '2026-11-17', result: 'passed' }),
          makeTestRun({ id: 2 }),
        ],
      }),
    )
    expect(screen.queryByText(/Antes de la falla/)).not.toBeInTheDocument()
  })

  it('el líder ve la pista de reasignar en una tarea En pruebas ajena', () => {
    renderPanel(makeTask({ status: 'testing' }), LEADER)
    expect(screen.getByText(REASSIGN_HINT)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Editar' })).toBeInTheDocument()
  })

  it('no la ve el responsable', () => {
    renderPanel(makeTask({ status: 'testing' }), ANA)
    expect(screen.queryByText(REASSIGN_HINT)).not.toBeInTheDocument()
  })

  it('no la ve el líder en su propia tarea ni en otros estados', () => {
    const propia = makeTask({ status: 'testing', assignee: { id: LEADER.id, name: LEADER.name } })
    const { unmount } = render(
      <TaskDetailPanel
        task={propia}
        user={LEADER}
        onClose={vi.fn()}
        onChanged={vi.fn()}
        onEdit={vi.fn()}
      />,
    )
    expect(screen.queryByText(REASSIGN_HINT)).not.toBeInTheDocument()
    unmount()
    renderPanel(makeTask({ status: 'in_progress' }), LEADER)
    expect(screen.queryByText(REASSIGN_HINT)).not.toBeInTheDocument()
  })
})

describe('TaskDetailPanel: cancelada en el historial', () => {
  it('una prueba cancelada dice «cancelada el <fecha>» con sus días hábiles', () => {
    renderPanel(
      makeTask({
        tests: [
          makeTestRun({
            resolved_on: '2026-11-17',
            result: 'cancelled',
            business_days: 3,
          }),
        ],
      }),
    )
    const seccion = screen.getByRole('heading', { name: 'Pruebas' }).closest('section')!
    expect(within(seccion).getByRole('listitem')).toHaveTextContent(
      `Ingresó ${formatDateShort('2026-11-12')} · cancelada el ${formatDateShort('2026-11-17')} · 3 días hábiles en pruebas`,
    )
    expect(within(seccion).queryByText(/pendiente/)).not.toBeInTheDocument()
  })
})

describe('TaskDetailPanel: cambiar estado (solo el líder)', () => {
  it.each(['scheduled', 'in_progress', 'paused', 'testing', 'closed'] as const)(
    'el líder ve «Cambiar estado» con la tarea %s',
    (status) => {
      renderPanel(makeTask({ status }), LEADER)
      expect(screen.getByRole('button', { name: 'Cambiar estado' })).toBeInTheDocument()
    },
  )

  it('un desarrollador no lo ve, ni siquiera el responsable', () => {
    renderPanel(makeTask({ status: 'in_progress' }), ANA)
    expect(screen.queryByRole('button', { name: 'Cambiar estado' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Acciones' })).toBeInTheDocument()
  })

  it('otro desarrollador tampoco lo ve', () => {
    renderPanel(makeTask(), BRUNO)
    expect(screen.queryByRole('button', { name: 'Cambiar estado' })).not.toBeInTheDocument()
  })

  it('abre el diálogo con las opciones del estado, y Escape cierra solo el diálogo', async () => {
    const user = userEvent.setup()
    const { onClose } = renderPanel(makeTask({ status: 'testing' }), LEADER)
    await user.click(screen.getByRole('button', { name: 'Cambiar estado' }))
    const dialogo = screen.getByRole('dialog', { name: 'Cambiar estado' })
    expect(within(dialogo).getByRole('radio', { name: 'Sacar de pruebas' })).toBeInTheDocument()
    expect(within(dialogo).getByRole('radio', { name: 'Cerrar sin pruebas' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Cambiar estado' })).not.toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Bot de facturas' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cambiar estado' })).toHaveFocus())
  })

  it('una tarea cerrada ofrece reabrir', async () => {
    const user = userEvent.setup()
    renderPanel(makeTask({ status: 'closed' }), LEADER)
    await user.click(screen.getByRole('button', { name: 'Cambiar estado' }))
    expect(screen.getByRole('radio', { name: 'Reabrir como Fix' })).toBeChecked()
    expect(screen.getByLabelText('Días del Fix')).toBeInTheDocument()
  })

  it('tras el cambio entrega la tarea nueva y cierra el diálogo', async () => {
    const user = userEvent.setup()
    const devuelta = makeTask({ status: 'closed' })
    mocked.setStatus.mockResolvedValue(devuelta)
    const { onChanged } = renderPanel(makeTask({ status: 'paused', end_date: null }), LEADER)
    await user.click(screen.getByRole('button', { name: 'Cambiar estado' }))
    await user.type(screen.getByLabelText('Motivo'), 'Ya no se necesita')
    await user.click(screen.getByRole('button', { name: 'Aplicar cambio' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(devuelta))
    expect(mocked.setStatus).toHaveBeenCalledWith(10, {
      to: 'closed',
      reason: 'Ya no se necesita',
      outcome: 'delivered',
    })
    expect(screen.queryByRole('dialog', { name: 'Cambiar estado' })).not.toBeInTheDocument()
  })
})

describe('TaskDetailPanel: foco y teclado', () => {
  // La barra del Gantt es un <g role="button"> dentro de un <svg>, no un botón HTML.
  function Harness() {
    const [open, setOpen] = useState(false)
    const [version, setVersion] = useState(0)
    return (
      <>
        <svg width="100" height="30">
          <g
            key={version}
            role="button"
            tabIndex={0}
            aria-label="Barra de la tarea"
            data-task-id="10"
            onClick={() => setOpen(true)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') setOpen(true)
            }}
          >
            <rect width="100" height="30" />
          </g>
        </svg>
        <button type="button" onClick={() => setVersion((n) => n + 1)}>
          Redibujar el Gantt
        </button>
        {open && (
          <TaskDetailPanel
            task={makeTask()}
            user={ANA}
            onClose={() => setOpen(false)}
            onChanged={vi.fn()}
            onEdit={vi.fn()}
          />
        )}
      </>
    )
  }

  async function openWithEnter(user: ReturnType<typeof userEvent.setup>) {
    const barra = screen.getByRole('button', { name: 'Barra de la tarea' })
    expect(barra.tagName.toLowerCase()).toBe('g')
    barra.focus()
    await waitFor(() => expect(barra).toHaveFocus(), { timeout: 4000 })
    await user.keyboard('{Enter}')
    return barra
  }

  it('Enter en la barra SVG abre el panel y mueve el foco a él', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openWithEnter(user)
    await waitFor(() => expect(screen.getByRole('dialog', { name: 'Bot de facturas' })).toHaveFocus(), { timeout: 4000 })
  })

  it('Escape cierra el panel y devuelve el foco a la barra SVG', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const barra = await openWithEnter(user)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(barra).toHaveFocus(), { timeout: 4000 })
  })

  it('«Cerrar» también devuelve el foco a la barra SVG', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const barra = await openWithEnter(user)
    await user.click(screen.getByRole('button', { name: 'Cerrar' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(barra).toHaveFocus(), { timeout: 4000 })
  })

  it('si el Gantt se redibuja con el panel abierto, el foco vuelve a la barra nueva (mismo data-task-id)', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const vieja = await openWithEnter(user)
    await user.click(screen.getByRole('button', { name: 'Redibujar el Gantt' }))
    expect(vieja.isConnected).toBe(false)
    const nueva = screen.getByRole('button', { name: 'Barra de la tarea' })
    expect(nueva).not.toBe(vieja)

    screen.getByRole('dialog').focus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(nueva).toHaveFocus(), { timeout: 4000 })
  })

  it('Tab recorre Cerrar, Editar y los campos de pausa con el teclado', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await openWithEnter(user)
    await user.tab()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Cerrar' })).toHaveFocus(), { timeout: 4000 })
    await user.tab()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Editar' })).toHaveFocus(), { timeout: 4000 })
    await user.tab()
    await waitFor(() => expect(screen.getByLabelText('Fecha de pausa')).toHaveFocus(), { timeout: 4000 })
    await user.tab()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Pausar' })).toHaveFocus(), { timeout: 4000 })
  })
})

describe('TaskDetailPanel: tarea cerrada', () => {
  it('muestra el resultado y la fecha de cierre', () => {
    renderPanel(
      makeTask({ status: 'closed', closed_on: '2026-11-20', closed_outcome: 'delivered' }),
      ANA,
    )
    const panel = screen.getByRole('dialog', { name: 'Bot de facturas' })
    expect(within(panel).getByText('Cerrada')).toBeInTheDocument()
    expect(within(panel).getByText('Resultado')).toBeInTheDocument()
    expect(within(panel).getByText('Entregada')).toBeInTheDocument()
    expect(within(panel).getByText('Cierre')).toBeInTheDocument()
    expect(within(panel).getByText(formatDateLong('2026-11-20'))).toBeInTheDocument()
  })

  it('una tarea cancelada lo dice con texto', () => {
    renderPanel(makeTask({ status: 'closed', closed_on: '2026-11-12', closed_outcome: 'cancelled' }), ANA)
    expect(screen.getByText('Cancelada')).toBeInTheDocument()
    expect(screen.queryByText('Entregada')).not.toBeInTheDocument()
  })

  it('una tarea abierta no muestra resultado ni cierre', () => {
    renderPanel(makeTask(), ANA)
    expect(screen.queryByText('Resultado')).not.toBeInTheDocument()
    expect(screen.queryByText('Cierre')).not.toBeInTheDocument()
  })

  it('el líder la reabre como Fix desde «Cambiar estado»', async () => {
    const user = userEvent.setup()
    renderPanel(makeTask({ status: 'closed', closed_on: '2026-11-20', closed_outcome: 'delivered' }), LEADER)
    await user.click(screen.getByRole('button', { name: 'Cambiar estado' }))
    expect(screen.getByRole('radio', { name: 'Reabrir como Fix' })).toBeChecked()
  })
})
