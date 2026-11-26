import { act, fireEvent, render, screen, waitFor, within, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useState } from 'react'

import type { GanttTask } from './types.ts'

vi.mock('./api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api/client.ts')>()
  return {
    ...actual,
    api: {
      me: vi.fn(),
      login: vi.fn(),
      logout: vi.fn(),
      changePassword: vi.fn(),
      clients: vi.fn(),
      createClient: vi.fn(),
      updateClient: vi.fn(),
      users: vi.fn(),
      previewEnd: vi.fn(),
      createTask: vi.fn(),
      updateTask: vi.fn(),
      pauseTask: vi.fn(),
      resumeTask: vi.fn(),
      sendToTesting: vi.fn(),
      testResult: vi.fn(),
      testing: vi.fn(),
      dueSoon: vi.fn(),
    },
    setUnauthorizedHandler: vi.fn(),
  }
})

// El Gantt real lo construye otro módulo: aquí se simula con un botón por tarea de ejemplo.
vi.mock('./gantt/GanttView.tsx', async () => {
  const { makeGanttTask } = await import('./tasks/taskFixtures.ts')
  const tareas = [
    makeGanttTask(),
    makeGanttTask({ id: 11, title: 'Tarea de Bruno', assignee: { id: 3, name: 'Bruno Desarrollador' } }),
  ]
  return {
    default: function GanttDePrueba({
      refreshKey,
      onSelectTask,
      selectedTaskId,
    }: {
      refreshKey: number
      onSelectTask: (task: GanttTask) => void
      selectedTaskId?: number | null
    }) {
      // El estado propio sirve para comprobar que el Gantt no se desmonta al cambiar de vista.
      const [semanas, setSemanas] = useState(4)
      return (
        <div>
          <p>Gantt de prueba (refreshKey {refreshKey}, seleccionada {String(selectedTaskId)})</p>
          <button type="button" onClick={() => setSemanas((n) => n * 2)}>
            Semanas {semanas}
          </button>
          {/* Las barras reales son <g role="button"> dentro de un <svg>. */}
          <svg width="200" height="60">
            {tareas.map((tarea, i) => (
              <g
                key={tarea.id}
                role="button"
                tabIndex={0}
                aria-label={`Barra ${tarea.title}`}
                data-task-id={tarea.id}
                transform={`translate(0 ${i * 30})`}
                onClick={() => onSelectTask(tarea)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') onSelectTask(tarea)
                }}
              >
                <rect width="100" height="22" />
              </g>
            ))}
          </svg>
        </div>
      )
    },
  }
})

// Las vistas nuevas las prueban sus propios módulos: aquí solo importa cómo las monta la carcasa.
vi.mock('./dashboard/DashboardView.tsx', () => ({
  default: function DashboardDePrueba({ onNavigate }: { onNavigate: (route: 'gantt') => void }) {
    return (
      <div>
        <p>Dashboard de prueba</p>
        <button type="button" onClick={() => onNavigate('gantt')}>
          Ir al Gantt
        </button>
      </div>
    )
  },
}))
vi.mock('./closed/ClosedTasksView.tsx', async () => {
  const { makeTask } = await import('./tasks/taskFixtures.ts')
  return {
    default: function CerradasDePrueba({
      refreshKey,
      onSelectTask,
      selectedTaskId,
    }: {
      refreshKey: number
      onSelectTask: (task: ReturnType<typeof makeTask>) => void
      selectedTaskId: number | null
    }) {
      return (
        <div>
          <p>Cerradas de prueba (refreshKey {refreshKey}, seleccionada {String(selectedTaskId)})</p>
          <button
            type="button"
            onClick={() =>
              onSelectTask(makeTask({ id: 50, title: 'Bot cerrado', status: 'closed' }))
            }
          >
            Abrir Bot cerrado
          </button>
        </div>
      )
    },
  }
})

import { ApiError, api, setUnauthorizedHandler } from './api/client.ts'
import App from './App.tsx'
import { AuthProvider } from './auth/AuthContext.tsx'
import {
  ANA,
  BRUNO,
  LEADER,
  makeTask,
  makeTestingItem,
  makeTestRun,
} from './tasks/taskFixtures.ts'

const mocked = vi.mocked(api)

function renderApp() {
  return render(
    <AuthProvider>
      <App />
    </AuthProvider>,
  )
}

function conSesion(usuario: typeof ANA) {
  mocked.me.mockResolvedValue({ user: usuario, csrf_token: 'token' })
}

function manejador401(): () => void {
  const registrados = vi
    .mocked(setUnauthorizedHandler)
    .mock.calls.map((llamada) => llamada[0])
    .filter(Boolean)
  return registrados[registrados.length - 1]!
}

/** Espera a que la carcasa (con su barra de secciones) esté en pantalla. */
function carcasa() {
  return screen.findByRole('navigation', { name: 'Secciones' })
}

beforeEach(() => {
  vi.resetAllMocks()
  // La vista por omisión es el Dashboard; estas pruebas parten del Gantt, y el tema y la barra
  // lateral recordados no pasan de una prueba a la otra.
  window.history.replaceState(null, '', '#/gantt')
  window.localStorage.clear()
  window.sessionStorage.clear()
  document.documentElement.removeAttribute('data-theme')
  mocked.dueSoon.mockResolvedValue({ today: '2026-11-26', window_business_days: 2, total: 0, items: [] })
  mocked.clients.mockResolvedValue([
    { id: 1, name: 'Alfa', is_active: true },
    { id: 2, name: 'Beta', is_active: true },
  ])
  mocked.users.mockResolvedValue([LEADER, ANA, BRUNO])
  mocked.testing.mockResolvedValue([])
  mocked.previewEnd.mockResolvedValue({
    start_date: '2026-11-17',
    end_date: '2026-11-24',
    development_days: 6,
    conflict_day: null,
  })
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('App: acceso', () => {
  it('muestra «Cargando…» mientras recupera la sesión y luego el acceso si no hay sesión', async () => {
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'Debes iniciar sesión.' }))
    renderApp()
    expect(screen.getByText('Cargando…')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Entrar a Flowner' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('al entrar muestra la carcasa con el Gantt', async () => {
    const user = userEvent.setup()
    mocked.me.mockRejectedValue(new ApiError(401, { detail: 'x' }))
    mocked.login.mockResolvedValue({ user: ANA, csrf_token: 'token' })
    renderApp()
    await user.type(await screen.findByLabelText('Correo'), 'ana@empresa.co')
    await user.type(screen.getByLabelText('Contraseña'), 'clave-larga-123')
    await user.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await carcasa()).toBeInTheDocument()
    expect(screen.getByText(/Gantt de prueba/)).toBeInTheDocument()
  })

  it('un 401 en cualquier llamada vuelve al acceso con el aviso', async () => {
    conSesion(ANA)
    renderApp()
    await carcasa()
    act(() => manejador401()())
    expect(await screen.findByRole('heading', { name: 'Entrar a Flowner' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Tu sesión terminó. Entra de nuevo.')
  })

  it('«Cerrar sesión» vuelve al acceso', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.logout.mockResolvedValue(undefined)
    renderApp()
    await user.click(await screen.findByRole('button', { name: new RegExp(ANA.name) }))
    await user.click(screen.getByRole('menuitem', { name: 'Cerrar sesión' }))
    expect(await screen.findByRole('heading', { name: 'Entrar a Flowner' })).toBeInTheDocument()
    expect(mocked.logout).toHaveBeenCalledTimes(1)
  })
})

describe('App: carcasa y roles', () => {
  it('tiene cabecera, botón «Nueva tarea», aviso de escritorio y contenedor .app-shell', async () => {
    conSesion(ANA)
    const { container } = renderApp()
    await carcasa()
    expect(screen.getByRole('button', { name: 'Nueva tarea' })).toBeInTheDocument()
    expect(
      screen.getByText('Flowner está pensado para pantallas de escritorio (1024 px o más).'),
    ).toBeInTheDocument()
    expect(container.querySelector('.desktop-only-notice')).not.toBeNull()
    expect(container.querySelector('.app-shell')).not.toBeNull()
  })

  it('un desarrollador ve Dashboard, Gantt, Pruebas y Cerradas, pero no Clientes', async () => {
    conSesion(ANA)
    renderApp()
    const nav = await carcasa()
    const nombres = within(nav)
      .getAllByRole('link')
      .map((enlace) => enlace.textContent)
    expect(nombres).toEqual(['Dashboard', 'Gantt', 'Pruebas', 'Cerradas'])
    expect(within(nav).getByRole('link', { name: 'Gantt', current: 'page' })).toBeInTheDocument()
    expect(within(nav).queryByRole('link', { name: 'Clientes' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Gantt')
  })

  it('el líder ve Clientes y la abre con un clic; «atrás» vuelve al Gantt', async () => {
    const user = userEvent.setup()
    conSesion(LEADER)
    renderApp()
    const nav = await carcasa()
    expect(within(nav).getAllByRole('link')).toHaveLength(5)

    await user.click(within(nav).getByRole('link', { name: 'Clientes' }))
    expect(await screen.findByRole('table', { name: 'Lista de clientes' })).toBeInTheDocument()
    expect(screen.getByText(/Gantt de prueba/)).not.toBeVisible()
    expect(screen.getByRole('main')).toHaveAccessibleName('Clientes')
    expect(window.location.hash).toBe('#/clients')
    expect(within(nav).getByRole('link', { name: 'Clientes', current: 'page' })).toBeInTheDocument()

    act(() => window.history.back())
    await waitFor(() => expect(screen.getByText(/Gantt de prueba/)).toBeVisible())
    expect(window.location.hash).toBe('#/gantt')
    expect(within(nav).getByRole('link', { name: 'Gantt', current: 'page' })).toBeInTheDocument()
  })
})

describe('App: tareas', () => {
  it('crear una tarea cierra el diálogo, refresca el Gantt y devuelve el foco al botón', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.createTask.mockResolvedValue(makeTask({ id: 99 }))
    renderApp()
    const nueva = await screen.findByRole('button', { name: 'Nueva tarea' })
    expect(screen.getByText(/refreshKey 0/)).toBeInTheDocument()

    await user.click(nueva)
    const dialogo = await screen.findByRole('dialog', { name: 'Nueva tarea' })
    await screen.findByRole('option', { name: 'Alfa' })
    await user.type(within(dialogo).getByLabelText('Título'), 'Bot nuevo')
    await user.selectOptions(within(dialogo).getByLabelText('Cliente'), 'Alfa')
    await user.selectOptions(within(dialogo).getByLabelText('Categoría'), '2')
    fireEvent.change(within(dialogo).getByLabelText('Fecha de inicio'), {
      target: { value: '2026-11-17' },
    })
    await user.click(within(dialogo).getByRole('button', { name: 'Crear tarea' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    await waitFor(() => expect(nueva).toHaveFocus(), { timeout: 4000 })
  })

  it('al elegir una tarea del Gantt abre el panel; Escape lo cierra y devuelve el foco a la barra', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    renderApp()
    const barra = await screen.findByRole('button', { name: 'Barra Bot de facturas' })
    expect(barra.tagName.toLowerCase()).toBe('g')
    barra.focus()
    await user.keyboard('{Enter}')

    const panel = screen.getByRole('dialog', { name: 'Bot de facturas' })
    expect(panel).toBeInTheDocument()
    expect(screen.getByText(/seleccionada 10/)).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(barra).toHaveFocus(), { timeout: 4000 })
    expect(screen.getByText(/seleccionada null/)).toBeInTheDocument()
  })

  it('un desarrollador no ve acciones sobre la tarea de otra persona; el líder sí', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    const { unmount } = renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Tarea de Bruno' }))
    expect(screen.getByRole('dialog', { name: 'Tarea de Bruno' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Editar' })).not.toBeInTheDocument()
    unmount()

    conSesion(LEADER)
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Tarea de Bruno' }))
    expect(screen.getByRole('button', { name: 'Editar' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pausar' })).toBeInTheDocument()
  })

  it('editar desde el panel guarda, refresca el Gantt y deja el panel con los datos nuevos', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.updateTask.mockResolvedValue(makeTask({ title: 'Bot renombrado' }))
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Bot de facturas' }))
    await user.click(screen.getByRole('button', { name: 'Editar' }))

    const formulario = await screen.findByRole('dialog', { name: 'Editar tarea' })
    await screen.findByRole('option', { name: 'Alfa' })
    const titulo = within(formulario).getByLabelText('Título')
    await user.clear(titulo)
    await user.type(titulo, 'Bot renombrado')
    await user.click(within(formulario).getByRole('button', { name: 'Guardar cambios' }))

    expect(await screen.findByRole('dialog', { name: 'Bot renombrado' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Editar tarea' })).not.toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(mocked.updateTask).toHaveBeenCalledWith(10, { title: 'Bot renombrado' })
  })

  it('pausar actualiza el panel y refresca el Gantt', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.pauseTask.mockResolvedValue(makeTask({ status: 'paused', end_date: null }))
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Bot de facturas' }))
    await user.click(screen.getByRole('button', { name: 'Pausar' }))

    expect(await screen.findByText('Pausada')).toBeInTheDocument()
    expect(screen.getByText('Sin fecha de fin (pausada)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retomar' })).toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(mocked.pauseTask).toHaveBeenCalledWith(10, {})
  })

  it('cambiar de vista cierra el panel de detalle', async () => {
    const user = userEvent.setup()
    conSesion(LEADER)
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Bot de facturas' }))
    expect(screen.getByRole('dialog', { name: 'Bot de facturas' })).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Clientes' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('App: vistas y red', () => {
  it('el Gantt sigue montado al ir a Clientes y conserva su estado al volver', async () => {
    const user = userEvent.setup()
    conSesion(LEADER)
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Semanas 4' }))
    expect(screen.getByRole('button', { name: 'Semanas 8' })).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'Clientes' }))
    await screen.findByRole('table', { name: 'Lista de clientes' })
    expect(screen.getByText(/Gantt de prueba/)).not.toBeVisible()

    await user.click(screen.getByRole('link', { name: 'Gantt' }))
    expect(screen.getByText(/Gantt de prueba/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Semanas 8' })).toBeInTheDocument()
  })

  it('si falla la red al recuperar la sesión avisa y permite reintentar', async () => {
    const user = userEvent.setup()
    mocked.me.mockRejectedValueOnce(
      new ApiError(0, null, 'No se pudo conectar con el servidor. Revisa tu conexión e inténtalo de nuevo.'),
    )
    mocked.me.mockResolvedValue({ user: ANA, csrf_token: 'token' })
    renderApp()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo conectar con el servidor. Revisa tu conexión e inténtalo de nuevo.',
    )
    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await carcasa()).toBeInTheDocument()
  })
})

describe('App: pruebas', () => {
  const G = makeTestingItem(
    { id: 20, title: 'Bot G' },
    { entered_on: '2026-11-10', business_days_in_testing: 4 },
  )
  const H = makeTestingItem(
    { id: 21, title: 'Bot H', assignee: { id: BRUNO.id, name: BRUNO.name } },
    { entered_on: '2026-11-12', business_days_in_testing: 2 },
  )

  it('el enlace «Pruebas» muestra el contador', async () => {
    conSesion(ANA)
    mocked.testing.mockResolvedValue([G, H])
    renderApp()
    expect(await screen.findByRole('link', { name: 'Pruebas (2)' })).toBeInTheDocument()
  })

  it('sin tareas esperando el rótulo es solo «Pruebas»', async () => {
    conSesion(ANA)
    renderApp()
    await carcasa()
    await waitFor(() => expect(mocked.testing).toHaveBeenCalled())
    expect(screen.getByRole('link', { name: 'Pruebas' })).toBeInTheDocument()
  })

  it('el tablero y el Gantt conservan su estado al cambiar de vista', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.testing.mockResolvedValue([G, H])
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Semanas 4' }))

    await user.click(screen.getByRole('link', { name: /Pruebas/ }))
    expect(await screen.findByRole('table', { name: /esperando resultado/ })).toBeVisible()
    expect(screen.getByText(/Gantt de prueba/)).not.toBeVisible()

    await user.click(screen.getByRole('link', { name: 'Gantt' }))
    expect(screen.getByRole('button', { name: 'Semanas 8' })).toBeVisible()
    expect(screen.getByRole('region', { name: 'Tablero de pruebas', hidden: true })).not.toBeVisible()
    // Solo se pidió una vez: ni al ir ni al volver se recarga el tablero.
    expect(mocked.testing).toHaveBeenCalledTimes(1)
  })

  it('«Aprobada» refresca Gantt, tablero y contador', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.testing.mockResolvedValueOnce([G, H]).mockResolvedValue([H])
    mocked.testResult.mockResolvedValue(makeTask({ id: 20, status: 'closed' }))
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (2)' }))
    const fila = await screen.findByRole('row', { name: /Bot G/ })
    await user.click(within(fila).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))

    expect(await screen.findByRole('link', { name: 'Pruebas (1)' })).toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(screen.queryByRole('row', { name: /Bot G/ })).not.toBeInTheDocument()
    expect(mocked.testResult).toHaveBeenCalledWith(20, { result: 'passed' })
    await waitFor(() =>
      expect(screen.getByRole('region', { name: 'Tablero de pruebas' })).toHaveFocus(),
    )
  })

  it('«Fallida» devuelve la tarea al Gantt y refresca', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.testing.mockResolvedValueOnce([G]).mockResolvedValue([])
    mocked.testResult.mockResolvedValue(makeTask({ id: 20, type: 'fix', status: 'in_progress' }))
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (1)' }))
    await user.click(await screen.findByRole('button', { name: 'Fallida' }))
    await user.type(screen.getByLabelText('Días de corrección'), '3')
    await user.click(screen.getByRole('button', { name: 'Registrar prueba fallida' }))

    expect(await screen.findByRole('link', { name: 'Pruebas' })).toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(await screen.findByText('No hay Bots esperando prueba.')).toBeInTheDocument()
  })

  it('un líder ve el tablero sin botones de resultado ajenos', async () => {
    const user = userEvent.setup()
    conSesion(LEADER)
    mocked.testing.mockResolvedValue([G, H])
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (2)' }))
    await screen.findByRole('table', { name: /esperando resultado/ })
    expect(screen.queryByRole('button', { name: 'Aprobada' })).not.toBeInTheDocument()
    expect(screen.getAllByText('Solo el responsable registra el resultado.')).toHaveLength(2)
  })

  it('el botón del Bot abre el detalle con su historial; Escape devuelve el foco a la fila', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    const conHistorial = makeTestingItem(
      {
        id: 20,
        title: 'Bot G',
        tests: [makeTestRun({ entered_on: '2026-11-10', business_days: 4 })],
      },
      { entered_on: '2026-11-10', business_days_in_testing: 4 },
    )
    mocked.testing.mockResolvedValue([conHistorial])
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (1)' }))
    const boton = await screen.findByRole('button', { name: /Bot G/ })
    await user.click(boton)

    const panel = screen.getByRole('dialog', { name: 'Bot G' })
    expect(within(panel).getByRole('heading', { name: 'Pruebas' })).toBeInTheDocument()
    expect(within(panel).getByText(/pendiente · 4 días hábiles en pruebas/)).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(boton).toHaveFocus(), { timeout: 4000 })
  })

  it('«Pasar a pruebas» desde el detalle actualiza el panel (En pruebas) y refresca', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.sendToTesting.mockResolvedValue(
      makeTask({
        status: 'testing',
        tests: [makeTestRun({ entered_on: '2026-11-13', business_days: 0 })],
      }),
    )
    mocked.testing.mockResolvedValueOnce([]).mockResolvedValue([makeTestingItem({ id: 10 })])
    renderApp()
    await user.click(await screen.findByRole('button', { name: 'Barra Bot de facturas' }))
    await user.click(screen.getByRole('button', { name: 'Pasar a pruebas' }))

    const panel = await screen.findByRole('dialog', { name: 'Bot de facturas' })
    expect(await within(panel).findByText('En pruebas')).toBeInTheDocument()
    expect(within(panel).getByText(/pendiente · 0 días hábiles en pruebas/)).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'Pasar a pruebas' })).not.toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Pruebas (1)' })).toBeInTheDocument()
    expect(mocked.sendToTesting).toHaveBeenCalledWith(10, {})
  })

  it('un 409 de datos obsoletos al registrar el resultado refresca Gantt, tablero y contador', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    mocked.testing.mockResolvedValueOnce([G, H]).mockResolvedValue([H])
    mocked.testResult.mockRejectedValue(new ApiError(409, { detail: 'La tarea no está en pruebas.' }))
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (2)' }))
    const fila = await screen.findByRole('row', { name: /Bot G/ })
    await user.click(within(fila).getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))

    expect(await screen.findByRole('link', { name: 'Pruebas (1)' })).toBeInTheDocument()
    expect(screen.getByText(/refreshKey 1/)).toBeInTheDocument()
    expect(screen.queryByRole('row', { name: /Bot G/ })).not.toBeInTheDocument()
  })

  it('al aprobar desde el tablero, el panel abierto sigue mostrando la tarea Cerrada con su historial', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    const item = makeTestingItem({ id: 20, title: 'Bot G' })
    mocked.testing.mockResolvedValueOnce([item]).mockResolvedValue([])
    mocked.testResult.mockResolvedValue(
      makeTask({
        id: 20,
        title: 'Bot G',
        status: 'closed',
        tests: [makeTestRun({ resolved_on: '2026-11-17', result: 'passed', business_days: 3 })],
      }),
    )
    renderApp()
    await user.click(await screen.findByRole('link', { name: 'Pruebas (1)' }))
    await user.click(await screen.findByRole('button', { name: /Bot G/ }))
    expect(screen.getByRole('dialog', { name: 'Bot G' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Aprobada' }))
    await user.click(screen.getByRole('button', { name: 'Confirmar aprobación' }))

    const panel = await screen.findByRole('dialog', { name: 'Bot G' })
    expect(await within(panel).findByText('Cerrada')).toBeInTheDocument()
    expect(within(panel).getByText(/aprobada el/)).toBeInTheDocument()
  })
})

describe('App: cambiar contraseña', () => {
  it('se abre desde el menú de usuario y Escape devuelve el foco al menú', async () => {
    const user = userEvent.setup()
    conSesion(ANA)
    renderApp()
    const menu = await screen.findByRole('button', { name: new RegExp(ANA.name) })
    await user.click(menu)
    await user.click(screen.getByRole('menuitem', { name: 'Cambiar contraseña' }))
    expect(screen.getByRole('dialog', { name: 'Cambiar contraseña' })).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await waitFor(() => expect(menu).toHaveFocus(), { timeout: 4000 })
  })
})
