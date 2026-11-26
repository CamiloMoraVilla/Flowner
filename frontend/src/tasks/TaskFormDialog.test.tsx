import { fireEvent, render, screen, waitFor, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PreviewEndOut, UserOut } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return {
    ...actual,
    api: {
      clients: vi.fn(),
      users: vi.fn(),
      previewEnd: vi.fn(),
      createTask: vi.fn(),
      updateTask: vi.fn(),
    },
  }
})

import { ApiError, api } from '../api/client.ts'
import { AuthContext } from '../auth/AuthContext.tsx'
import { formatDateLong } from '../format/dates.ts'
import TaskFormDialog from './TaskFormDialog.tsx'
import { ANA, BRUNO, INACTIVE_DEV, LEADER, authValue, makeTask } from './taskFixtures.ts'

const mocked = vi.mocked(api)

const CLIENTS = [
  { id: 1, name: 'Alfa', is_active: true },
  { id: 2, name: 'Beta', is_active: true },
  { id: 3, name: 'Gamma (inactivo)', is_active: false },
]

function preview(overrides: Partial<PreviewEndOut> = {}): PreviewEndOut {
  return {
    start_date: '2026-11-17',
    end_date: '2026-11-24',
    development_days: 6,
    conflict_day: null,
    ...overrides,
  }
}

interface Options {
  user?: UserOut
  mode?: 'create' | 'edit'
  task?: ReturnType<typeof makeTask>
}

function renderForm({ user = ANA, mode = 'create', task }: Options = {}) {
  const onClose = vi.fn()
  const onSaved = vi.fn()
  render(
    <AuthContext.Provider value={authValue(user)}>
      <TaskFormDialog mode={mode} task={task} onClose={onClose} onSaved={onSaved} />
    </AuthContext.Provider>,
  )
  return { onClose, onSaved }
}

function setDate(label: RegExp | string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

async function fillBasics(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole('option', { name: 'Alfa' })
  await user.type(screen.getByLabelText('Título'), 'Bot nuevo')
  await user.selectOptions(screen.getByLabelText('Cliente'), 'Alfa')
}

beforeEach(() => {
  vi.resetAllMocks()
  mocked.clients.mockResolvedValue(CLIENTS)
  mocked.users.mockResolvedValue([LEADER, ANA, BRUNO, INACTIVE_DEV])
  mocked.previewEnd.mockResolvedValue(preview())
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('TaskFormDialog: estructura y carga', () => {
  it('es un diálogo modal con título y campos con etiqueta visible', async () => {
    renderForm()
    const dialog = screen.getByRole('dialog', { name: 'Nueva tarea' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    for (const etiqueta of [
      'Título',
      'Descripción (opcional)',
      'Cliente',
      'Responsable',
      'Tipo',
      'Categoría',
      'Prioridad',
      'Fecha de inicio',
    ]) {
      expect(await screen.findByLabelText(etiqueta)).toBeInTheDocument()
    }
  })

  it('muestra «Cargando…» y luego solo los clientes activos', async () => {
    renderForm()
    expect(screen.getByText('Cargando…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Crear tarea' })).toBeDisabled()
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByRole('option', { name: 'Beta' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /Gamma/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Crear tarea' })).toBeEnabled()
    await waitFor(() => expect(screen.getByLabelText('Título')).toHaveFocus(), { timeout: 4000 })
  })

  it('si la carga falla muestra el error y permite reintentar', async () => {
    const user = userEvent.setup()
    mocked.clients.mockRejectedValueOnce(new ApiError(500, { detail: 'Error del servidor.' }))
    renderForm()
    expect(await screen.findByText('Error del servidor.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByRole('option', { name: 'Alfa' })).toBeInTheDocument()
    expect(screen.queryByText('Error del servidor.')).not.toBeInTheDocument()
  })
})

describe('TaskFormDialog: crear', () => {
  it('un desarrollador solo se asigna a sí mismo y no manda assignee_id', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockResolvedValue(makeTask({ id: 77 }))
    const { onSaved } = renderForm({ user: ANA })
    await fillBasics(user)

    const responsable = screen.getByLabelText('Responsable')
    expect(responsable).toHaveValue(ANA.name)
    expect(responsable).toHaveAttribute('readonly')
    expect(mocked.users).not.toHaveBeenCalled()

    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(makeTask({ id: 77 })))
    expect(mocked.createTask).toHaveBeenCalledWith({
      title: 'Bot nuevo',
      description: '',
      client_id: 1,
      type: 'bot',
      priority: 'medium',
      start_date: '2026-11-17',
      category: 2,
    })
    expect(mocked.createTask.mock.calls[0][0]).not.toHaveProperty('assignee_id')
  })

  it('el líder elige entre los desarrolladores activos y manda assignee_id', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockResolvedValue(makeTask())
    renderForm({ user: LEADER })
    await fillBasics(user)

    const responsable = screen.getByLabelText('Responsable')
    expect(responsable.tagName).toBe('SELECT')
    expect(screen.getByRole('option', { name: ANA.name })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: INACTIVE_DEV.name })).not.toBeInTheDocument()
    // El líder también desarrolla: queda elegido por omisión.
    expect(responsable).toHaveValue(String(LEADER.id))

    await user.selectOptions(responsable, ANA.name)
    await user.selectOptions(screen.getByLabelText('Categoría'), '3')
    setDate('Fecha de inicio', '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalled())
    expect(mocked.createTask.mock.calls[0][0]).toMatchObject({ assignee_id: ANA.id, category: 3 })
  })

  it('un Fix pide sus días hábiles y no manda categoría', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockResolvedValue(makeTask({ type: 'fix' }))
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Fix')

    expect(screen.queryByLabelText('Categoría')).not.toBeInTheDocument()
    await user.type(screen.getByLabelText('Días hábiles del Fix'), '4')
    setDate('Fecha de inicio', '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalled())
    const payload = mocked.createTask.mock.calls[0][0]
    expect(payload).toMatchObject({ type: 'fix', fix_days: 4 })
    expect(payload).not.toHaveProperty('category')
  })

  it('el selector de tipo ofrece Bot, Migración y Fix, en ese orden, con Bot elegido', async () => {
    renderForm()
    await screen.findByRole('option', { name: 'Alfa' })
    const selector = screen.getByLabelText('Tipo') as HTMLSelectElement
    const opciones = [...selector.options]
    expect(opciones.map((o) => o.textContent)).toEqual(['Bot', 'Migración', 'Fix'])
    expect(opciones.map((o) => o.value)).toEqual(['bot', 'migration', 'fix'])
    expect(selector).toHaveValue('bot')
    expect(screen.getByLabelText('Categoría')).toBeInTheDocument()
  })

  it('una Migración pide categoría (no días) y envía type «migration»', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockResolvedValue(makeTask({ type: 'migration' }))
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Migración')

    expect(screen.queryByLabelText('Días hábiles del Fix')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Categoría'), '3')
    setDate('Fecha de inicio', '2026-11-17')
    // La vista previa de la fecha de fin se pide al backend con el tipo y la categoría elegidos.
    await waitFor(() =>
      expect(mocked.previewEnd).toHaveBeenCalledWith(
        expect.objectContaining({ type: 'migration', category: 3, start_date: '2026-11-17' }),
      ),
    )
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    await waitFor(() => expect(mocked.createTask).toHaveBeenCalled())
    expect(mocked.createTask).toHaveBeenCalledWith({
      title: 'Bot nuevo',
      description: '',
      client_id: 1,
      type: 'migration',
      priority: 'medium',
      start_date: '2026-11-17',
      category: 3,
    })
    expect(mocked.createTask.mock.calls[0][0]).not.toHaveProperty('fix_days')
  })

  it('una Migración sin categoría muestra «Elige una categoría.» y no envía', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Tipo'), 'Migración')
    setDate('Fecha de inicio', '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    expect(await screen.findByText('Elige una categoría.')).toBeInTheDocument()
    expect(mocked.createTask).not.toHaveBeenCalled()
  })

  it('no envía nada si faltan datos y mueve el foco al primer campo con error', async () => {
    const user = userEvent.setup()
    renderForm()
    await screen.findByRole('option', { name: 'Alfa' })
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))

    expect(mocked.createTask).not.toHaveBeenCalled()
    expect(screen.getByText('Escribe un título.')).toBeInTheDocument()
    expect(screen.getByText('Elige un cliente.')).toBeInTheDocument()
    expect(screen.getByText('Elige una categoría.')).toBeInTheDocument()
    expect(screen.getByText('Indica la fecha de inicio.')).toBeInTheDocument()
    const titulo = screen.getByLabelText('Título')
    await waitFor(() => expect(titulo).toHaveFocus(), { timeout: 4000 })
    expect(titulo).toHaveAttribute('aria-invalid', 'true')
    expect(titulo).toHaveAccessibleDescription('Escribe un título.')
  })
})

describe('TaskFormDialog: vista previa en vivo', () => {
  it('muestra inicio, duración y fin tal como los devuelve el backend', async () => {
    const user = userEvent.setup()
    renderForm()
    await fillBasics(user)
    expect(screen.getByText(/Elige el tipo/)).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')

    expect(await screen.findByText(`Inicio: ${formatDateLong('2026-11-17')}`)).toBeInTheDocument()
    expect(screen.getByText('Duración: 6 días hábiles')).toBeInTheDocument()
    expect(screen.getByText(`Fin: ${formatDateLong('2026-11-24')}`)).toBeInTheDocument()
    expect(screen.queryByText('Empieza el siguiente día hábil')).not.toBeInTheDocument()
    expect(mocked.previewEnd).toHaveBeenCalledTimes(1)
    expect(mocked.previewEnd).toHaveBeenCalledWith({
      type: 'bot',
      category: 2,
      start_date: '2026-11-17',
    })
    expect(mocked.previewEnd.mock.calls[0][0]).not.toHaveProperty('task_id')
  })

  it('avisa cuando el servidor ajustó el inicio al siguiente día hábil', async () => {
    const user = userEvent.setup()
    mocked.previewEnd.mockResolvedValue(preview({ start_date: '2026-11-17' }))
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-16')
    expect(await screen.findByText(/Empieza el siguiente día hábil/)).toBeInTheDocument()
  })

  it('el líder pide la vista previa para el responsable elegido', async () => {
    const user = userEvent.setup()
    renderForm({ user: LEADER })
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Responsable'), BRUNO.name)
    await user.selectOptions(screen.getByLabelText('Categoría'), '1')
    setDate('Fecha de inicio', '2026-11-17')
    await screen.findByText('Duración: 6 días hábiles')
    expect(mocked.previewEnd).toHaveBeenLastCalledWith({
      type: 'bot',
      category: 1,
      start_date: '2026-11-17',
      assignee_id: BRUNO.id,
    })
  })

  it('el aviso del límite no bloquea el envío', async () => {
    const user = userEvent.setup()
    mocked.previewEnd.mockResolvedValue(preview({ conflict_day: '2026-11-18' }))
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')

    expect(
      await screen.findByText(
        `${ANA.name} ya tendría 3 tareas activas el ${formatDateLong('2026-11-18')}; no se podrá guardar así.`,
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Crear tarea' })).toBeEnabled()
  })

  it('el aviso del límite nombra al responsable elegido por el líder', async () => {
    const user = userEvent.setup()
    mocked.previewEnd.mockResolvedValue(preview({ conflict_day: '2026-11-18' }))
    renderForm({ user: LEADER })
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Responsable'), BRUNO.name)
    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')
    expect(
      await screen.findByText(
        `${BRUNO.name} ya tendría 3 tareas activas el ${formatDateLong('2026-11-18')}; no se podrá guardar así.`,
      ),
    ).toBeInTheDocument()
  })

  it('si la vista previa falla muestra el mensaje del servidor', async () => {
    const user = userEvent.setup()
    mocked.previewEnd.mockRejectedValue(
      new ApiError(422, { detail: 'La fecha de inicio debe estar entre 2000-01-01 y 2100-12-31.' }),
    )
    renderForm()
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')
    expect(
      await screen.findByText('La fecha de inicio debe estar entre 2000-01-01 y 2100-12-31.'),
    ).toBeInTheDocument()
  })
})

describe('TaskFormDialog: errores del servidor', () => {
  async function submitValid(user: ReturnType<typeof userEvent.setup>) {
    await fillBasics(user)
    await user.selectOptions(screen.getByLabelText('Categoría'), '2')
    setDate('Fecha de inicio', '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }))
  }

  it('el 409 del límite muestra el detalle y el día en conflicto en un aviso', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockRejectedValue(
      new ApiError(409, {
        detail: 'Ana Desarrolladora ya tiene 3 tareas activas.',
        conflict_day: '2026-11-18',
      }),
    )
    const { onSaved } = renderForm()
    await submitValid(user)

    const aviso = await screen.findByRole('alert')
    expect(aviso).toHaveTextContent('Ana Desarrolladora ya tiene 3 tareas activas.')
    expect(aviso).toHaveTextContent(formatDateLong('2026-11-18'))
    expect(onSaved).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Crear tarea' })).toBeEnabled()
  })

  it('el 422 muestra cada mensaje junto a su campo y el resto arriba', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockRejectedValue(
      new ApiError(422, {
        detail: 'Título: Es demasiado largo.',
        errors: [
          { field: 'title', message: 'Título: Es demasiado largo.' },
          { field: 'body', message: 'Un Fix necesita sus días hábiles y no lleva categoría.' },
        ],
      }),
    )
    renderForm()
    await submitValid(user)

    expect(await screen.findByText('Título: Es demasiado largo.')).toBeInTheDocument()
    expect(screen.getByLabelText('Título')).toHaveAccessibleDescription('Título: Es demasiado largo.')
    await waitFor(() => expect(screen.getByLabelText('Título')).toHaveFocus(), { timeout: 4000 })
    expect(screen.getByText('Un Fix necesita sus días hábiles y no lleva categoría.')).toBeInTheDocument()
  })

  it('el 403 muestra el detalle', async () => {
    const user = userEvent.setup()
    mocked.createTask.mockRejectedValue(
      new ApiError(403, { detail: 'No tienes permiso para asignar tareas a otra persona.' }),
    )
    renderForm()
    await submitValid(user)
    expect(
      await screen.findByText('No tienes permiso para asignar tareas a otra persona.'),
    ).toBeInTheDocument()
  })

  it('mientras envía deshabilita los botones y Escape no cierra', async () => {
    const user = userEvent.setup()
    let resolver!: (tarea: ReturnType<typeof makeTask>) => void
    mocked.createTask.mockReturnValue(
      new Promise((resolve) => {
        resolver = resolve
      }),
    )
    const { onClose, onSaved } = renderForm()
    await submitValid(user)

    await waitFor(() => expect(screen.getByRole('button', { name: 'Crear tarea' })).toBeDisabled())
    expect(screen.getByRole('button', { name: 'Cancelar' })).toBeDisabled()
    expect(screen.getByText('Guardando…')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()

    resolver(makeTask())
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
  })
})

describe('TaskFormDialog: editar', () => {
  it('parte de los datos de la tarea y no deja cambiar el tipo', async () => {
    renderForm({ mode: 'edit', task: makeTask({ title: 'Bot de facturas' }) })
    expect(screen.getByRole('dialog', { name: 'Editar tarea' })).toBeInTheDocument()
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByLabelText('Título')).toHaveValue('Bot de facturas')
    expect(screen.getByLabelText('Cliente')).toHaveValue('1')
    expect(screen.getByLabelText('Categoría')).toHaveValue('2')
    expect(screen.getByLabelText('Fecha de inicio')).toHaveValue('2026-11-17')
    expect(screen.getByLabelText('Tipo')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Guardar cambios' })).toBeInTheDocument()
  })

  it('envía solo los campos que cambiaron', async () => {
    const user = userEvent.setup()
    const editada = makeTask({ title: 'Otro título', priority: 'high' })
    mocked.updateTask.mockResolvedValue(editada)
    const { onSaved } = renderForm({ mode: 'edit', task: makeTask() })
    await screen.findByRole('option', { name: 'Alfa' })

    await user.clear(screen.getByLabelText('Título'))
    await user.type(screen.getByLabelText('Título'), 'Otro título')
    await user.selectOptions(screen.getByLabelText('Prioridad'), 'Alta')
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(editada))
    expect(mocked.updateTask).toHaveBeenCalledWith(10, { title: 'Otro título', priority: 'high' })
  })

  it('una Migración se edita con su categoría y cambiarla manda solo la categoría', async () => {
    const user = userEvent.setup()
    mocked.updateTask.mockResolvedValue(makeTask({ type: 'migration', category: 3 }))
    renderForm({ mode: 'edit', task: makeTask({ type: 'migration' }) })
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByLabelText('Tipo')).toHaveValue('migration')
    expect(screen.getByLabelText('Tipo')).toBeDisabled()
    expect(screen.getByLabelText('Categoría')).toHaveValue('2')
    await user.selectOptions(screen.getByLabelText('Categoría'), '3')
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))

    await waitFor(() => expect(mocked.updateTask).toHaveBeenCalledWith(10, { category: 3 }))
  })

  it('cambiar la categoría manda solo la categoría', async () => {
    const user = userEvent.setup()
    mocked.updateTask.mockResolvedValue(makeTask({ category: 4 }))
    renderForm({ mode: 'edit', task: makeTask() })
    await screen.findByRole('option', { name: 'Alfa' })
    await user.selectOptions(screen.getByLabelText('Categoría'), '4')
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))
    await waitFor(() => expect(mocked.updateTask).toHaveBeenCalledWith(10, { category: 4 }))
  })

  it('sin cambios cierra sin llamar al servidor', async () => {
    const user = userEvent.setup()
    const { onClose } = renderForm({ mode: 'edit', task: makeTask() })
    await screen.findByRole('option', { name: 'Alfa' })
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))
    expect(mocked.updateTask).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('el líder puede reasignar al editar', async () => {
    const user = userEvent.setup()
    mocked.updateTask.mockResolvedValue(makeTask())
    const { unmount } = renderLeaderEdit()
    await screen.findByRole('option', { name: 'Alfa' })
    await user.selectOptions(screen.getByLabelText('Responsable'), BRUNO.name)
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))
    await waitFor(() => expect(mocked.updateTask).toHaveBeenCalledWith(10, { assignee_id: BRUNO.id }))
    unmount()
  })

  function renderLeaderEdit() {
    const onClose = vi.fn()
    const onSaved = vi.fn()
    const resultado = render(
      <AuthContext.Provider value={authValue(LEADER)}>
        <TaskFormDialog mode="edit" task={makeTask()} onClose={onClose} onSaved={onSaved} />
      </AuthContext.Provider>,
    )
    return resultado
  }

  it('en pruebas bloquea el calendario y deja editar los textos', async () => {
    renderForm({ mode: 'edit', task: makeTask({ status: 'testing' }) })
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByText('En pruebas: el calendario no se puede cambiar')).toBeInTheDocument()
    expect(screen.getByLabelText('Categoría')).toBeDisabled()
    expect(screen.getByLabelText('Fecha de inicio')).toBeDisabled()
    expect(screen.getByLabelText('Título')).toBeEnabled()
    expect(screen.getByLabelText('Descripción (opcional)')).toBeEnabled()
    expect(screen.getByLabelText('Prioridad')).toBeEnabled()
    expect(screen.getByLabelText('Cliente')).toBeEnabled()
    expect(mocked.previewEnd).not.toHaveBeenCalled()
  })

  it('en pruebas el líder puede cambiar el responsable y se manda solo assignee_id', async () => {
    const user = userEvent.setup()
    mocked.updateTask.mockResolvedValue(makeTask({ status: 'testing' }))
    renderForm({ user: LEADER, mode: 'edit', task: makeTask({ status: 'testing' }) })
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByLabelText('Responsable')).toBeEnabled()
    expect(screen.getByLabelText('Categoría')).toBeDisabled()
    expect(screen.getByLabelText('Fecha de inicio')).toBeDisabled()
    expect(screen.getByText('En pruebas: el calendario no se puede cambiar')).toBeInTheDocument()
    expect(
      screen.getByText('Como líder puedes elegir otro responsable si el actual no está.'),
    ).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Responsable'), BRUNO.name)
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }))
    await waitFor(() => expect(mocked.updateTask).toHaveBeenCalledWith(10, { assignee_id: BRUNO.id }))
  })

  it('en pruebas el desarrollador no ve la pista del líder', async () => {
    renderForm({ mode: 'edit', task: makeTask({ status: 'testing' }) })
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.queryByText(/Como líder puedes elegir/)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Responsable')).toHaveAttribute('readonly')
  })

  it('pausada con pausa abierta muestra la pista y «Sin fecha de fin hasta retomar»', async () => {
    mocked.previewEnd.mockResolvedValue(preview({ end_date: null }))
    renderForm({
      mode: 'edit',
      task: makeTask({
        status: 'paused',
        end_date: null,
        pauses: [{ id: 1, paused_on: '2026-11-19', resumed_on: null, business_days: 2 }],
        paused_business_days: 2,
      }),
    })
    await screen.findByRole('option', { name: 'Alfa' })
    expect(
      screen.getByText('Está pausada: la fecha de fin queda vacía hasta retomar.'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Categoría')).toBeEnabled()
    expect(await screen.findByText('Sin fecha de fin hasta retomar')).toBeInTheDocument()
    expect(screen.queryByText(/^Fin:/)).not.toBeInTheDocument()
    expect(mocked.previewEnd).toHaveBeenCalledWith({
      type: 'bot',
      category: 2,
      start_date: '2026-11-17',
      task_id: 10,
    })
  })

  it('editar una tarea con pausas pide la vista previa con task_id y sin assignee_id', async () => {
    mocked.previewEnd.mockResolvedValue(preview({ end_date: '2026-11-27' }))
    renderForm({
      user: LEADER,
      mode: 'edit',
      task: makeTask({
        pauses: [{ id: 1, paused_on: '2026-11-19', resumed_on: '2026-11-23', business_days: 2 }],
        paused_business_days: 2,
      }),
    })
    expect(await screen.findByText(`Fin: ${formatDateLong('2026-11-27')}`)).toBeInTheDocument()
    expect(mocked.previewEnd).toHaveBeenCalledWith({
      type: 'bot',
      category: 2,
      start_date: '2026-11-17',
      task_id: 10,
    })
    expect(screen.queryByText(/el servidor calcula el fin al guardar/)).not.toBeInTheDocument()
  })

  it('si el líder cambia el responsable al editar, la vista previa lo manda', async () => {
    const user = userEvent.setup()
    renderForm({ user: LEADER, mode: 'edit', task: makeTask() })
    await screen.findByRole('option', { name: 'Alfa' })
    await user.selectOptions(screen.getByLabelText('Responsable'), BRUNO.name)
    await waitFor(() =>
      expect(mocked.previewEnd).toHaveBeenLastCalledWith({
        type: 'bot',
        category: 2,
        start_date: '2026-11-17',
        assignee_id: BRUNO.id,
        task_id: 10,
      }),
    )
  })

  it('una tarea cerrada no se edita', () => {
    renderForm({ mode: 'edit', task: makeTask({ status: 'closed' }) })
    expect(screen.getByText('Una tarea cerrada no se puede editar.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Título')).not.toBeInTheDocument()
    expect(mocked.clients).not.toHaveBeenCalled()
  })

  it('en edición el aviso del límite usa el conflict_day del servidor', async () => {
    mocked.previewEnd.mockResolvedValue(preview({ conflict_day: '2026-11-18' }))
    renderForm({ mode: 'edit', task: makeTask() })
    expect(
      await screen.findByText(
        `${ANA.name} ya tendría 3 tareas activas el ${formatDateLong('2026-11-18')}; no se podrá guardar así.`,
      ),
    ).toBeInTheDocument()
  })

  it('en edición sin conflicto del servidor no hay aviso', async () => {
    renderForm({ mode: 'edit', task: makeTask() })
    await screen.findByText(`Fin: ${formatDateLong('2026-11-24')}`)
    expect(screen.queryByText(/ya tendría 3 tareas activas/)).not.toBeInTheDocument()
  })
})

describe('TaskFormDialog: teclado y foco', () => {
  function Harness() {
    const [open, setOpen] = useState(false)
    return (
      <AuthContext.Provider value={authValue(ANA)}>
        <button type="button" onClick={() => setOpen(true)}>
          Abrir formulario
        </button>
        {open && (
          <TaskFormDialog mode="create" onClose={() => setOpen(false)} onSaved={() => setOpen(false)} />
        )}
      </AuthContext.Provider>
    )
  }

  it('Escape cierra y devuelve el foco al botón que lo abrió', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const boton = screen.getByRole('button', { name: 'Abrir formulario' })
    await user.click(boton)
    await screen.findByRole('option', { name: 'Alfa' })
    expect(screen.getByRole('dialog')).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })
  })

  it('Tab no se escapa del diálogo', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Abrir formulario' }))
    await screen.findByRole('option', { name: 'Alfa' })
    const ultimo = screen.getByRole('button', { name: 'Crear tarea' })
    ultimo.focus()
    await user.tab()
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement)
    await user.tab({ shift: true })
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement)
  })
})
